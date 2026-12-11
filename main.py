"""VoiceTyper — dyskretne dyktowanie dla Windows."""
from __future__ import annotations

import sys

if sys.platform != "win32":
    raise SystemExit("VoiceTyper działa na systemie Windows 10/11.")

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
        # Smoke mode only verifies that the GUI event loop starts; avoid shutdown
        # hooks that touch global input/audio devices on a CI runner.
        QTimer.singleShot(2500, app.quit)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
