"""VoiceTyper — dyskretne dyktowanie dla Windows."""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

if sys.platform != "win32":
    raise SystemExit("VoiceTyper działa na systemie Windows 10/11.")


def _acquire_single_instance():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_mutex = kernel32.CreateMutexW
    create_mutex.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create_mutex.restype = wintypes.HANDLE
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL
    handle = create_mutex(None, False, "Local\\VoiceTyper.Singleton.v1")
    error = ctypes.get_last_error()
    if not handle:
        raise OSError(error, "Could not create VoiceTyper instance mutex")
    if error == 183:  # ERROR_ALREADY_EXISTS: a second app copy would duplicate hotkeys and pastes.
        close_handle(handle)
        return None
    return kernel32, handle


def _transcription_smoke_test() -> int:
    """Load the packaged CPU model and execute one real Whisper inference pass."""
    try:
        import numpy as np
        from voicetyper.stt import SpeechEngine

        engine = SpeechEngine("tiny")
        engine.load()
        rng = np.random.default_rng(42)
        samples = rng.normal(0.0, 0.012, 2 * 16000).astype(np.float32)
        result = engine.transcribe(samples, language="pl", vad_filter=False)
        if not isinstance(result, str):
            raise RuntimeError("Recognizer returned an invalid result.")
        return 0
    except Exception as exc:
        print(f"VoiceTyper transcription smoke test failed: {exc}", file=sys.stderr)
        return 3


def main() -> int:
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
        return 0
    try:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QIcon
        from PySide6.QtCore import QTimer
        from voicetyper.app import VoiceTyperApp

        smoke_test = "--smoke-test" in sys.argv
        app = QApplication(sys.argv)
        app.setApplicationName("VoiceTyper")
        app.setOrganizationName("VoiceTyper")
        app.setQuitOnLastWindowClosed(False)
        app.setWindowIcon(QIcon())
        runtime = VoiceTyperApp(app, smoke_test=smoke_test)
        # Keep runtime alive for the lifetime of QApplication.
        app._voicetyper_runtime = runtime
        if smoke_test:
            # Exercise the real tray/settings UI and preferred pill placement while
            # avoiding global input and physical audio/model access on the CI runner.
            # Exercise lazy UI Automation initialization too; this is used to
            # anchor the pill to browser text inputs lacking a Win32 caret.
            runtime._uia_text_bounds(int(runtime.settings.winId()))
            from voicetyper.ui import ModelBenchmarkDialog
            benchmark_dialog = ModelBenchmarkDialog(runtime.settings)
            if set(benchmark_dialog.selected_models()) != {"tiny", "base", "small"}:
                return 6
            benchmark_dialog.close()
            runtime.pill.reveal((0, 0))
            QTimer.singleShot(2500, app.quit)
        return app.exec()
    finally:
        instance[0].CloseHandle(instance[1])


if __name__ == "__main__":
    raise SystemExit(main())
