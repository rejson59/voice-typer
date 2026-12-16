"""Safe rotating error/event logger with automatic secret redaction for VoiceTyper."""
from __future__ import annotations

import io
import logging
import os
import re
import subprocess
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_FILE_NAME = "voicetyper.log"
MAX_LOG_BYTES = 1_048_576  # 1 MiB per file
BACKUP_COUNT = 3


class _NullTextStream(io.TextIOBase):
    """Safe no-op text stream replacing None stdout/stderr in console=False Windows builds."""

    encoding = "utf-8"

    def writable(self) -> bool:
        return True

    def write(self, s: str) -> int:
        return len(s) if isinstance(s, str) else 0

    def writelines(self, lines) -> None:
        return None

    def flush(self) -> None:
        return None

    def isatty(self) -> bool:
        return False


def ensure_stdio_streams() -> None:
    """Guarantee writable sys.stdout and sys.stderr even under PyInstaller console=False."""
    if sys.stdout is None:
        sys.stdout = _NullTextStream()
    if sys.stderr is None:
        sys.stderr = _NullTextStream()
    if getattr(sys, "__stdout__", None) is None:
        sys.__stdout__ = sys.stdout
    if getattr(sys, "__stderr__", None) is None:
        sys.__stderr__ = sys.stderr

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bgsk_[A-Za-z0-9_-]{12,}\b"), "gsk_[REDACTED]"),
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._-]{12,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(Token\s+)[A-Za-z0-9._-]{12,}"), r"\1[REDACTED]"),
    (re.compile(r'(?i)("?(?:groq_api_key|deepgram_api_key|api_key|authorization)"?\s*[:=]\s*"?)[^"\s,;]{8,}'), r"\1[REDACTED]"),
)

_CONFIGURED_LOCK = threading.Lock()
_ACTIVE_LOG_PATH: Path | None = None
_ACTIVE_HANDLER: logging.Handler | None = None


def redact_sensitive(text: str) -> str:
    """Strip API keys and bearer tokens before anything reaches disk."""
    cleaned = str(text or "")
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def default_log_dir() -> Path:
    """Return the per-user log directory without relying on the current working directory."""
    if sys.platform == "win32":
        local_app_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return local_app_data / "VoiceTyper" / "logs"
    xdg_state = os.environ.get("XDG_STATE_HOME")
    if xdg_state:
        return Path(xdg_state) / "voicetyper" / "logs"
    return Path.home() / ".local" / "share" / "VoiceTyper" / "logs"


def get_log_file_path(log_dir: Path | None = None) -> Path:
    if log_dir is not None:
        return Path(log_dir) / LOG_FILE_NAME
    if _ACTIVE_LOG_PATH is not None:
        return _ACTIVE_LOG_PATH
    return default_log_dir() / LOG_FILE_NAME


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        formatted = super().format(record)
        return redact_sensitive(formatted)


class _SafeRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler that swallows filesystem write errors so logging never crashes the app."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            super().emit(record)
        except Exception:
            # Never allow disk-full, locked-file, or permission errors to interrupt dictation.
            pass

    def doRollover(self) -> None:
        try:
            super().doRollover()
        except Exception:
            pass


def setup_logging(
    log_dir: Path | None = None,
    *,
    max_bytes: int = MAX_LOG_BYTES,
    backup_count: int = BACKUP_COUNT,
    install_hooks: bool = True,
) -> Path | None:
    """Configure rotating file logging under the user's data directory.

    Returns the log file path on success, or ``None`` if the directory is unwritable.
    """
    global _ACTIVE_LOG_PATH, _ACTIVE_HANDLER
    ensure_stdio_streams()
    target_dir = Path(log_dir) if log_dir is not None else default_log_dir()
    target_file = target_dir / LOG_FILE_NAME

    with _CONFIGURED_LOCK:
        logger = logging.getLogger("voicetyper")
        logger.setLevel(logging.INFO)
        logger.propagate = False

        if _ACTIVE_HANDLER is not None:
            try:
                logger.removeHandler(_ACTIVE_HANDLER)
                _ACTIVE_HANDLER.close()
            except Exception:
                pass
            _ACTIVE_HANDLER = None

        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            handler = _SafeRotatingFileHandler(
                target_file,
                maxBytes=max(4096, int(max_bytes)),
                backupCount=max(1, int(backup_count)),
                encoding="utf-8",
                delay=False,
            )
            handler.setLevel(logging.INFO)
            handler.setFormatter(
                _RedactingFormatter(
                    "%(asctime)s.%(msecs)03d | %(levelname)-7s | %(name)s | %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S",
                )
            )
            logger.addHandler(handler)
            _ACTIVE_HANDLER = handler
            _ACTIVE_LOG_PATH = target_file
        except Exception:
            _ACTIVE_LOG_PATH = target_file
            return None

        if install_hooks:
            _install_exception_hooks(logger)

        return target_file


def _install_exception_hooks(logger: logging.Logger) -> None:
    previous_sys_hook = sys.excepthook

    def _sys_excepthook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            previous_sys_hook(exc_type, exc_value, exc_tb)
            return
        try:
            logger.critical("Unhandled main-thread exception", exc_info=(exc_type, exc_value, exc_tb))
        except Exception:
            pass
        previous_sys_hook(exc_type, exc_value, exc_tb)

    sys.excepthook = _sys_excepthook

    if hasattr(threading, "excepthook"):
        previous_thread_hook = threading.excepthook

        def _thread_excepthook(args):
            try:
                thread_name = getattr(args.thread, "name", "unknown")
                logger.error(
                    "Unhandled exception in thread %s",
                    thread_name,
                    exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
                )
            except Exception:
                pass
            if previous_thread_hook:
                previous_thread_hook(args)

        threading.excepthook = _thread_excepthook


def get_logger(context: str = "app") -> logging.Logger:
    name = f"voicetyper.{context}" if context and not context.startswith("voicetyper") else (context or "voicetyper")
    return logging.getLogger(name)


def open_log_file(log_path: Path | None = None) -> bool:
    """Open the log file in the user's default viewer without blocking UI."""
    target = Path(log_path) if log_path is not None else get_log_file_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_text("", encoding="utf-8")
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
            return True
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.Popen([opener, str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def open_log_folder(log_path: Path | None = None) -> bool:
    """Reveal the log file folder in Windows Explorer (or desktop file manager)."""
    target = Path(log_path) if log_path is not None else get_log_file_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            if target.exists():
                subprocess.Popen(
                    ["explorer.exe", f"/select,{target}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                os.startfile(str(target.parent))  # type: ignore[attr-defined]
            return True
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.Popen([opener, str(target.parent)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False
