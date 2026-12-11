"""VoiceTyper — dyskretne dyktowanie dla Windows."""
from __future__ import annotations

import sys

if sys.platform != "win32":
    raise SystemExit("VoiceTyper działa na systemie Windows 10/11.")

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon
from PySide6.QtCore import QTimer

from voicetyper.app import VoiceTyperApp


def main() -> int:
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
