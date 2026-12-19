"""Defensive runtime guards for frozen PyInstaller builds."""
from __future__ import annotations

import importlib.metadata as _metadata
import importlib.util as _importlib_util
import sys
import threading

_LOCK = threading.Lock()
_INSTALLED = False
_ORIG_VERSION = _metadata.version
_FALLBACK_VERSION = "0.0.0"


def _module_exists(dist_name: str) -> bool:
    """Return True only when an importable module matching ``dist_name`` actually exists."""
    raw = (dist_name or "").strip()
    if not raw:
        return False
    candidates = (
        raw,
        raw.replace("-", "_"),
        raw.lower(),
        raw.lower().replace("-", "_"),
    )
    seen: set[str] = set()
    for name in candidates:
        if not name or name in seen:
            continue
        seen.add(name)
        if name in sys.modules:
            return True
        try:
            if _importlib_util.find_spec(name) is not None:
                return True
        except (ImportError, ValueError, AttributeError):
            continue
    return False


def install_frozen_metadata_guard(*, force: bool = False) -> bool:
    """Prevent ``PackageNotFoundError`` when a bundled frozen module lacks ``.dist-info`` metadata.

    Truly uninstalled optional packages (such as ``torch``, ``tensorflow``, ``gradio``,
    or ``pydantic`` probed by ``huggingface_hub.utils._runtime``) still raise
    ``PackageNotFoundError`` because ``_module_exists`` returns ``False`` for them.
    """
    global _INSTALLED, _ORIG_VERSION
    if not force and not getattr(sys, "frozen", False):
        return False
    with _LOCK:
        if _INSTALLED:
            return False
        _ORIG_VERSION = _metadata.version

        def _safe_version(distribution_name: str) -> str:
            try:
                return _ORIG_VERSION(distribution_name)
            except _metadata.PackageNotFoundError:
                if _module_exists(distribution_name):
                    return _FALLBACK_VERSION
                raise

        _metadata.version = _safe_version
        _INSTALLED = True
        return True


def uninstall_frozen_metadata_guard() -> None:
    """Restore original ``importlib.metadata.version`` (intended for unit tests)."""
    global _INSTALLED
    with _LOCK:
        if not _INSTALLED:
            return
        _metadata.version = _ORIG_VERSION
        _INSTALLED = False
