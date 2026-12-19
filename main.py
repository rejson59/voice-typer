"""VoiceTyper — dyskretne dyktowanie dla Windows."""
from __future__ import annotations

import ctypes
import importlib
import importlib.abc
import importlib.util
import json
import os
import re
import sys
import threading
from ctypes import wintypes
from pathlib import Path

_MUTEX_NAME = "Local\\VoiceTyper.Singleton.v1"
_SHOW_EVENT_NAME = "Local\\VoiceTyper.ShowSettings.v1"
_EVENT_MODIFY_STATE = 0x0002
_WAIT_OBJECT_0 = 0x00000000
_INFINITE = 0xFFFFFFFF
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


class _OverlayFinder(importlib.abc.MetaPathFinder):
    """Load updated voicetyper/*.py files ahead of PyInstaller's frozen archive."""

    def __init__(self, overlay_root: Path):
        self.overlay_root = Path(overlay_root)
        self.pkg_dir = self.overlay_root / "voicetyper"

    def find_spec(self, fullname: str, path=None, target=None):
        if fullname == "voicetyper":
            init_file = self.pkg_dir / "__init__.py"
            if init_file.is_file():
                return importlib.util.spec_from_file_location(
                    fullname,
                    init_file,
                    submodule_search_locations=[str(self.pkg_dir)],
                )
            return None
        if not fullname.startswith("voicetyper."):
            return None
        parts = fullname.split(".")[1:]
        rel = self.pkg_dir.joinpath(*parts)
        pkg_init = rel / "__init__.py"
        if pkg_init.is_file():
            return importlib.util.spec_from_file_location(
                fullname,
                pkg_init,
                submodule_search_locations=[str(rel)],
            )
        mod_file = rel.with_suffix(".py")
        if mod_file.is_file():
            return importlib.util.spec_from_file_location(fullname, mod_file)
        return None


def _is_valid_sha(value) -> bool:
    return isinstance(value, str) and bool(_SHA_RE.fullmatch(value))


def _default_updates_dir() -> Path:
    local_app_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return local_app_data / "VoiceTyper" / "code_updates"


def _read_base_build_number() -> int:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    candidates = [root / "assets" / "build_info.json", Path(sys.executable).resolve().parent / "build_info.json"]
    for path in candidates:
        try:
            return int(json.loads(path.read_text(encoding="utf-8")).get("run_number", 0))
        except Exception:
            pass
    return 0


def _read_state(updates_dir: Path) -> dict | None:
    state_file = Path(updates_dir) / "state.json"
    try:
        loaded = json.loads(state_file.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_state(updates_dir: Path, state: dict) -> None:
    updates_dir = Path(updates_dir)
    updates_dir.mkdir(parents=True, exist_ok=True)
    state_file = updates_dir / "state.json"
    temporary = state_file.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, state_file)


def _overlay_dir_for(updates_dir: Path, sha: str | None) -> Path | None:
    if not _is_valid_sha(sha):
        return None
    candidate = Path(updates_dir) / "versions" / sha
    if (candidate / "voicetyper" / "__init__.py").is_file():
        return candidate
    return None


def _rollback_code_overlay(updates_dir: Path, bad_sha: str) -> tuple[str | None, Path | None]:
    """Record a crashing code overlay and revert to the previous snapshot or built-in EXE."""
    state = _read_state(updates_dir) or {}
    failed = list(state.get("failed_shas") or [])
    if _is_valid_sha(bad_sha) and bad_sha not in failed:
        failed.append(bad_sha)
    previous_sha = state.get("previous_sha")
    fallback_dir = None
    fallback_sha = None
    if previous_sha != bad_sha and previous_sha not in failed:
        fallback_dir = _overlay_dir_for(updates_dir, previous_sha)
        if fallback_dir is not None:
            fallback_sha = previous_sha
    state.update({
        "active_sha": fallback_sha,
        "previous_sha": None,
        "pending_sha": None,
        "boot_attempts": 0,
        "failed_shas": failed[-20:],
    })
    try:
        _write_state(updates_dir, state)
    except OSError:
        pass
    return fallback_sha, fallback_dir


def _prepare_code_overlay(updates_dir: Path, base_build_number: int) -> tuple[str | None, Path | None]:
    """Select an active code overlay, invalidating stale ones and rolling back crash loops."""
    state = _read_state(updates_dir)
    if not state:
        return None, None
    recorded_base = int(state.get("base_build_number") or 0)
    if base_build_number > recorded_base:
        # A newer full EXE installer was installed; reset older overlays so the new EXE takes precedence.
        state.update({
            "active_sha": None,
            "previous_sha": None,
            "pending_sha": None,
            "boot_attempts": 0,
            "base_build_number": int(base_build_number),
        })
        try:
            _write_state(updates_dir, state)
        except OSError:
            pass
        return None, None

    active_sha = state.get("active_sha")
    active_dir = _overlay_dir_for(updates_dir, active_sha)
    if active_dir is None:
        return None, None

    if state.get("pending_sha") == active_sha:
        attempts = int(state.get("boot_attempts") or 0)
        if attempts >= 2:
            return _rollback_code_overlay(updates_dir, active_sha)
        state["boot_attempts"] = attempts + 1
        try:
            _write_state(updates_dir, state)
        except OSError:
            pass
    return active_sha, active_dir


def _purge_voicetyper_modules() -> None:
    for name in [key for key in sys.modules if key == "voicetyper" or key.startswith("voicetyper.")]:
        sys.modules.pop(name, None)
    importlib.invalidate_caches()


def _install_overlay_finder(overlay_dir: Path) -> _OverlayFinder:
    finder = _OverlayFinder(overlay_dir)
    sys.meta_path.insert(0, finder)
    _purge_voicetyper_modules()
    return finder


def _remove_overlay_finder(finder: _OverlayFinder | None) -> None:
    if finder is not None:
        try:
            sys.meta_path.remove(finder)
        except ValueError:
            pass
    _purge_voicetyper_modules()


def _acquire_single_instance():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_mutex = kernel32.CreateMutexW
    create_mutex.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create_mutex.restype = wintypes.HANDLE
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL
    handle = create_mutex(None, False, _MUTEX_NAME)
    error = ctypes.get_last_error()
    if not handle:
        raise OSError(error, "Could not create VoiceTyper instance mutex")
    if error == 183:  # ERROR_ALREADY_EXISTS: a second app copy would duplicate hotkeys and pastes.
        close_handle(handle)
        return None
    return kernel32, handle


def _signal_existing_instance() -> None:
    """Ask an already-running VoiceTyper instance to bring its settings window forward."""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        open_event = kernel32.OpenEventW
        open_event.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
        open_event.restype = wintypes.HANDLE
        set_event = kernel32.SetEvent
        set_event.argtypes = (wintypes.HANDLE,)
        set_event.restype = wintypes.BOOL
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = (wintypes.HANDLE,)
        close_handle.restype = wintypes.BOOL
        event_handle = open_event(_EVENT_MODIFY_STATE, False, _SHOW_EVENT_NAME)
        if event_handle:
            try:
                set_event(event_handle)
            finally:
                close_handle(event_handle)
    except Exception:
        pass


def _start_activation_listener(on_activate):
    """Wait on a named Windows event so re-launching the shortcut opens Settings."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_event = kernel32.CreateEventW
    create_event.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
    create_event.restype = wintypes.HANDLE
    wait_for_single_object = kernel32.WaitForSingleObject
    wait_for_single_object.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    wait_for_single_object.restype = wintypes.DWORD
    set_event = kernel32.SetEvent
    set_event.argtypes = (wintypes.HANDLE,)
    set_event.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    event_handle = create_event(None, False, False, _SHOW_EVENT_NAME)
    if not event_handle:
        return lambda: None
    stop_flag = threading.Event()

    def waiter():
        while not stop_flag.is_set():
            result = wait_for_single_object(event_handle, _INFINITE)
            if stop_flag.is_set():
                break
            if result == _WAIT_OBJECT_0:
                on_activate()

    thread = threading.Thread(target=waiter, name="VoiceTyper-activation", daemon=True)
    thread.start()

    def shutdown():
        stop_flag.set()
        set_event(event_handle)
        thread.join(timeout=1.0)
        close_handle(event_handle)

    return shutdown


def _transcription_smoke_test() -> int:
    """Load the packaged CPU model, verify ONNX ASR imports, and run one real inference pass."""
    try:
        import numpy as np
        import onnx_asr
        import onnxruntime as ort
        from voicetyper.stt import SpeechEngine

        if "CPUExecutionProvider" not in ort.get_available_providers():
            raise RuntimeError("ONNX Runtime CPUExecutionProvider is unavailable.")
        if not hasattr(onnx_asr, "load_model"):
            raise RuntimeError("onnx_asr.load_model is unavailable.")

        engine = SpeechEngine("tiny")
        engine.load()
        rng = np.random.default_rng(42)
        samples = rng.normal(0.0, 0.012, 2 * 16000).astype(np.float32)
        result = engine.transcribe(samples, language="pl", vad_filter=False)
        if not isinstance(result, str):
            raise RuntimeError("Recognizer returned an invalid result.")
        return 0
    except Exception as exc:
        log_path = os.environ.get("VOICETYPER_SMOKE_LOG")
        if log_path:
            try:
                import traceback
                Path(log_path).write_text(traceback.format_exc(), encoding="utf-8")
            except OSError:
                pass
        print(f"VoiceTyper transcription smoke test failed: {exc}", file=sys.stderr)
        return 3


def _frozen_deps_smoke_test() -> int:
    """Verify frozen package metadata, HuggingFace HTTP client, ONNX ASR, and Silero VAD without guards."""
    try:
        import importlib.metadata as ilm

        # Exercise lazy HuggingFace Hub, Whisper, ONNX ASR, and audio/input imports.
        import av  # noqa: F401
        import ctranslate2  # noqa: F401
        import faster_whisper  # noqa: F401
        import faster_whisper.utils  # noqa: F401
        import faster_whisper.vad as fw_vad
        import huggingface_hub
        from huggingface_hub import hf_hub_download, snapshot_download  # noqa: F401
        import huggingface_hub.utils as hf_utils
        import onnx_asr  # noqa: F401
        import onnx_asr.resolver  # noqa: F401
        import onnxruntime  # noqa: F401
        import pynput  # noqa: F401
        import sounddevice  # noqa: F401
        import tokenizers  # noqa: F401
        import tqdm  # noqa: F401

        if not callable(snapshot_download) or not callable(hf_hub_download):
            raise RuntimeError("huggingface_hub download entrypoints are unavailable.")

        # Instantiate the real HTTP client used by huggingface_hub (no network call)
        # so missing transport modules or metadata (e.g. httpx2 / httpcore2) fail CI immediately.
        transport_checked = False
        get_session = getattr(hf_utils, "get_session", None)
        if callable(get_session):
            session = get_session()
            if session is None:
                raise RuntimeError("huggingface_hub.utils.get_session() returned None.")
            client_root = type(session).__module__.split(".")[0]
            if client_root:
                client_ver = ilm.version(client_root)
                if not client_ver or client_ver == "0.0.0":
                    raise RuntimeError(f"Missing real package metadata for HTTP client '{client_root}'")
                transport_checked = True

        # Verify bundled Silero VAD ONNX model loads cleanly.
        vad_model = fw_vad.get_vad_model()
        if getattr(vad_model, "session", None) is None:
            raise RuntimeError("Bundled Silero VAD ONNX session failed to initialize.")

        required_dists = (
            "huggingface-hub",
            "faster-whisper",
            "onnx-asr",
            "onnxruntime",
            "ctranslate2",
            "tokenizers",
            "tqdm",
            "numpy",
            "sounddevice",
            "pynput",
        )
        for dist_name in required_dists:
            ver = ilm.version(dist_name)
            if not ver or ver == "0.0.0":
                raise RuntimeError(f"Missing real package metadata for required distribution: {dist_name}")

        optional_pairs = (
            ("httpx2", "httpx2"),
            ("httpcore2", "httpcore2"),
            ("httpx", "httpx"),
            ("httpcore", "httpcore"),
            ("hf_xet", "hf-xet"),
            ("truststore", "truststore"),
            ("certifi", "certifi"),
            ("anyio", "anyio"),
            ("filelock", "filelock"),
            ("fsspec", "fsspec"),
            ("packaging", "packaging"),
            ("yaml", "PyYAML"),
            ("click", "click"),
        )
        for mod_name, dist_name in optional_pairs:
            if importlib.util.find_spec(mod_name) is None:
                continue
            importlib.import_module(mod_name)
            ver = ilm.version(dist_name)
            if not ver or ver == "0.0.0":
                raise RuntimeError(f"Missing real package metadata for bundled module '{mod_name}' ({dist_name})")
            if mod_name in ("httpx2", "httpx"):
                transport_checked = True

        if not transport_checked and hasattr(huggingface_hub, "snapshot_download"):
            raise RuntimeError("No HTTP transport package was verified in the frozen bundle.")

        if getattr(sys, "frozen", False):
            tiny_found = any(
                (root / "assets" / "models" / "tiny" / "model.bin").is_file()
                for root in (
                    Path(getattr(sys, "_MEIPASS", "")),
                    Path(sys.executable).resolve().parent,
                    Path(sys.executable).resolve().parent / "_internal",
                )
                if str(root)
            )
            if not tiny_found:
                raise RuntimeError("Bundled offline tiny model (assets/models/tiny/model.bin) is missing.")

        return 0
    except Exception as exc:
        log_path = os.environ.get("VOICETYPER_SMOKE_LOG")
        if log_path:
            try:
                import traceback
                Path(log_path).write_text(traceback.format_exc(), encoding="utf-8")
            except OSError:
                pass
        print(f"VoiceTyper frozen-deps smoke test failed: {exc}", file=sys.stderr)
        return 9


def _install_qt_log_handler() -> None:
    """Forward Qt warnings/errors into the rotating file logger safely."""
    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler
        from voicetyper.logging_setup import get_logger

        qt_logger = get_logger("voicetyper.qt")

        def _handler(msg_type, _context, message):
            text = str(message or "").strip()
            if not text:
                return
            if msg_type in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
                qt_logger.error("Qt: %s", text)
            elif msg_type == QtMsgType.QtWarningMsg:
                qt_logger.warning("Qt: %s", text)

        qInstallMessageHandler(_handler)
    except Exception:
        pass


def _boot_runtime(app, smoke_test: bool, updates_dir: Path | None = None):
    """Instantiate VoiceTyperApp, rolling back to previous/built-in code if an overlay fails."""
    finder: _OverlayFinder | None = None
    active_sha: str | None = None
    if getattr(sys, "frozen", False) and not smoke_test:
        target_dir = updates_dir or _default_updates_dir()
        active_sha, overlay_dir = _prepare_code_overlay(target_dir, _read_base_build_number())
        if overlay_dir is not None:
            finder = _install_overlay_finder(overlay_dir)
    else:
        target_dir = None

    try:
        from voicetyper.app import VoiceTyperApp
        from voicetyper.icons import app_icon

        app.setWindowIcon(app_icon())
        return VoiceTyperApp(app, smoke_test=smoke_test)
    except Exception:
        if finder is None or active_sha is None or target_dir is None:
            raise
        _remove_overlay_finder(finder)
        fallback_sha, fallback_dir = _rollback_code_overlay(target_dir, active_sha)
        if fallback_dir is not None and fallback_sha is not None:
            fallback_finder = _install_overlay_finder(fallback_dir)
            try:
                from voicetyper.app import VoiceTyperApp
                from voicetyper.icons import app_icon

                app.setWindowIcon(app_icon())
                return VoiceTyperApp(app, smoke_test=smoke_test)
            except Exception:
                _remove_overlay_finder(fallback_finder)
                _rollback_code_overlay(target_dir, fallback_sha)
        # Final fallback: built-in code bundled inside VoiceTyper.exe.
        from voicetyper.app import VoiceTyperApp
        from voicetyper.icons import app_icon

        app.setWindowIcon(app_icon())
        return VoiceTyperApp(app, smoke_test=smoke_test)


def main() -> int:
    if sys.platform != "win32":
        raise SystemExit("VoiceTyper działa na systemie Windows 10/11.")
    if "--smoke-test-frozen-deps" in sys.argv:
        return _frozen_deps_smoke_test()
    try:
        from voicetyper.runtime_guards import install_frozen_metadata_guard

        install_frozen_metadata_guard()
    except Exception:
        pass
    if "--smoke-test-transcription" in sys.argv:
        return _transcription_smoke_test()
    if "--smoke-test-single-instance" in sys.argv:
        first = _acquire_single_instance()
        if first is None:
            return 4
        try:
            if _acquire_single_instance() is not None:
                return 5
            return 0
        finally:
            first[0].CloseHandle(first[1])

    instance = _acquire_single_instance()
    if instance is None:
        _signal_existing_instance()
        return 0
    stop_listener = None
    try:
        try:
            from voicetyper import __version__
            from voicetyper.logging_setup import get_logger, setup_logging

            setup_logging()
            get_logger("main").info(
                "VoiceTyper starting (version=%s, frozen=%s, smoke_test=%s)",
                __version__,
                bool(getattr(sys, "frozen", False)),
                "--smoke-test" in sys.argv,
            )
        except Exception:
            pass

        # Pre-import onnxruntime before PySide6 so Windows resolves the bundled
        # Microsoft C++ runtime for ONNX before Qt loads any DLLs.
        try:
            import onnxruntime  # noqa: F401
        except Exception:
            pass
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication

        smoke_test = "--smoke-test" in sys.argv
        app = QApplication(sys.argv)
        app.setApplicationName("VoiceTyper")
        app.setOrganizationName("VoiceTyper")
        app.setQuitOnLastWindowClosed(False)
        _install_qt_log_handler()
        runtime = _boot_runtime(app, smoke_test=smoke_test)
        # Keep runtime alive for the lifetime of QApplication.
        app._voicetyper_runtime = runtime
        if not smoke_test:
            stop_listener = _start_activation_listener(runtime.signals.show_settings.emit)
        if smoke_test:
            # Exercise the real tray/settings UI, icon resources, theme switching,
            # custom chrome, and preferred pill placement while avoiding global
            # input and physical audio/model access on the CI runner.
            from voicetyper.icons import app_icon, resolve_resource_path
            from voicetyper.ui import ModelBenchmarkDialog

            if app_icon().isNull():
                return 7
            ico_path = resolve_resource_path("assets", "voicetyper.ico")
            if getattr(sys, "frozen", False) and not ico_path.is_file():
                return 8

            runtime.open_settings()
            for tab_idx in range(5):
                runtime.settings.select_tab(tab_idx)
            runtime._apply_theme("dark")
            runtime._apply_theme("light")
            runtime._apply_theme("system")

            # Exercise lazy UI Automation initialization too; this is used to
            # anchor the pill to browser text inputs lacking a Win32 caret.
            runtime._uia_text_bounds(int(runtime.settings.winId()))

            benchmark_dialog = ModelBenchmarkDialog(runtime.settings, palette=runtime._palette)
            if set(benchmark_dialog.selected_models()) != {"parakeet-v3", "tiny", "small"}:
                return 6
            benchmark_dialog.close()
            runtime.pill.reveal((0, 0))
            QTimer.singleShot(2500, runtime.quit)
        return app.exec()
    finally:
        if stop_listener is not None:
            stop_listener()
        instance[0].CloseHandle(instance[1])


if __name__ == "__main__":
    raise SystemExit(main())
