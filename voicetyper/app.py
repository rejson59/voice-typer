"""Application orchestration: tray, hotkeys, capture, recognition and paste."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import winreg

from PySide6.QtCore import QObject, Signal, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .audio import AudioCapture
from .clipboard import ClipboardPaster
from .config import SettingsStore
from .hotkeys import GlobalHotkey
from .postprocess import clean_transcript
from .stt import SpeechEngine
from .ui import Pill, SettingsWindow, tray_icon


class Signals(QObject):
    key_pressed = Signal()
    key_released = Signal()
    escape = Signal()
    key_captured = Signal(str)
    level = Signal(float)
    model_ready = Signal(bool, str)
    transcript = Signal(str, str)
    paste_complete = Signal(str, str)


class VoiceTyperApp:
    def __init__(self, app: QApplication):
        self.app = app
        self.store = SettingsStore()
        self.signals = Signals()
        self.engine = SpeechEngine(self.store.get("model", "tiny"))
        self.audio: AudioCapture | None = None
        self.paster = ClipboardPaster()
        self.state = "idle"
        self._close_requested = False
        self._tray = QSystemTrayIcon(tray_icon(), app)
        self._tray.setToolTip("VoiceTyper — dyktowanie głosowe")
        self._menu = QMenu()
        open_action = QAction("⚙  Ustawienia i historia", self._menu)
        open_action.triggered.connect(self.open_settings)
        self._menu.addAction(open_action)
        self._menu.addSeparator()
        quit_action = QAction("Zamknij VoiceTyper", self._menu)
        quit_action.triggered.connect(self.quit)
        self._menu.addAction(quit_action)
        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(self._tray_activated)
        self._tray.show()

        position = self.store.get("pill_position")
        self.pill = Pill(position)
        self.pill.moved.connect(lambda x, y: self.store.set("pill_position", [x, y]))
        self.pill.hide()
        self._hide_timer = QTimer()
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.pill.dismiss)

        self.settings = SettingsWindow(
            hotkey=self.store.get("hotkey", "f9"),
            mode=self.store.get("mode", "push_to_talk"),
            language=self.store.get("language", "pl"),
            microphone=self.store.get("microphone"),
            autostart=self.store.get("autostart", False),
            history=self.store.get("history", []),
            devices=self._devices(),
        )
        self.settings.hotkey_requested.connect(self._start_hotkey_capture)
        self.settings.mode_changed.connect(self._set_mode)
        self.settings.language_changed.connect(self._set_language)
        self.settings.microphone_changed.connect(self._set_microphone)
        self.settings.autostart_changed.connect(self._set_autostart)
        self.settings.copy_requested.connect(self._copy_history)
        self.signals.key_pressed.connect(self._hotkey_pressed, Qt.ConnectionType.QueuedConnection)
        self.signals.key_released.connect(self._hotkey_released, Qt.ConnectionType.QueuedConnection)
        self.signals.escape.connect(self._escape, Qt.ConnectionType.QueuedConnection)
        self.signals.key_captured.connect(self._hotkey_captured, Qt.ConnectionType.QueuedConnection)
        self.signals.level.connect(self.pill.set_level, Qt.ConnectionType.QueuedConnection)
        self.signals.model_ready.connect(self._model_loaded, Qt.ConnectionType.QueuedConnection)
        self.signals.transcript.connect(self._transcript_ready, Qt.ConnectionType.QueuedConnection)
        self.signals.paste_complete.connect(self._paste_complete, Qt.ConnectionType.QueuedConnection)

        self.hotkeys = GlobalHotkey(
            self.store.get("hotkey", "f9"),
            lambda: self.store.get("mode", "push_to_talk"),
            self.signals.key_pressed.emit,
            self.signals.key_released.emit,
            self.signals.escape.emit,
            self.signals.key_captured.emit,
        )
        self._warm_model()
        # Reassert the selected autostart entry at launch; failed registry access
        # is non-fatal and leaves the app available from the tray.
        try:
            self._write_autostart(bool(self.store.get("autostart", False)), persist=False)
        except OSError:
            pass

    @staticmethod
    def _devices():
        try:
            return AudioCapture.input_devices()
        except Exception:
            return []

    def _warm_model(self):
        def worker():
            try:
                self.engine.load()
                self.signals.model_ready.emit(True, "")
            except Exception as exc:
                self.signals.model_ready.emit(False, str(exc))
        threading.Thread(target=worker, name="VoiceTyper-model-warmup", daemon=True).start()

    def _model_loaded(self, ready: bool, error: str):
        self.settings.set_model_status(ready, not ready)
        if not ready:
            self._show_error("Model mowy nie jest dostępny. Sprawdź połączenie i uruchom ponownie.")

    def _tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.open_settings()

    def open_settings(self):
        self.settings.set_history(self.store.get("history", []))
        self.settings.show()
        self.settings.raise_()
        self.settings.activateWindow()

    def _set_mode(self, mode: str):
        self.store.set("mode", mode)

    def _set_language(self, language: str):
        self.store.set("language", language)

    def _set_microphone(self, name):
        self.store.set("microphone", name)

    def _start_hotkey_capture(self):
        self.settings.set_capture_hint()
        self.hotkeys.capture_next()

    def _hotkey_captured(self, name: str):
        self.store.set("hotkey", name)
        self.hotkeys.set_hotkey(name)
        self.settings.set_hotkey(name)

    def _set_autostart(self, enabled: bool):
        try:
            self._write_autostart(enabled, persist=True)
        except OSError as exc:
            self.settings.autostart.blockSignals(True)
            self.settings.autostart.setChecked(not enabled)
            self.settings.autostart.blockSignals(False)
            self._show_error(f"Nie udało się zmienić autostartu: {exc}")

    def _write_autostart(self, enabled: bool, persist: bool):
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                if getattr(sys, "frozen", False):
                    command = subprocess.list2cmdline([sys.executable])
                else:
                    executable = sys.executable
                    if executable.lower().endswith("python.exe"):
                        candidate = executable[:-10] + "pythonw.exe"
                        if os.path.isfile(candidate):
                            executable = candidate
                    script = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main.py"))
                    command = subprocess.list2cmdline([executable, script])
                winreg.SetValueEx(key, "VoiceTyper", 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, "VoiceTyper")
                except FileNotFoundError:
                    pass
        if persist:
            self.store.set("autostart", enabled)

    def _hotkey_pressed(self):
        if self.store.get("mode", "push_to_talk") == "toggle":
            if self.state == "recording":
                self._finish_recording()
            elif self.state == "idle":
                self._begin_recording()
        elif self.state == "idle":
            self._begin_recording()

    def _hotkey_released(self):
        if self.store.get("mode", "push_to_talk") == "push_to_talk" and self.state == "recording":
            self._finish_recording()

    def _begin_recording(self):
        try:
            self._hide_timer.stop()
            self.audio = AudioCapture(self.store.get("microphone"), self.signals.level.emit)
            self.audio.start()
            self.state = "recording"
            self.pill.set_state("listening")
            self.pill.reveal()
        except Exception as exc:
            self.audio = None
            self.state = "idle"
            self._show_error(f"Mikrofon niedostępny: {exc}")

    def _finish_recording(self):
        if self.state != "recording" or self.audio is None:
            return
        try:
            samples = self.audio.stop()
        except Exception as exc:
            self.audio = None
            self.state = "idle"
            self._show_error(f"Błąd mikrofonu: {exc}")
            return
        self.audio = None
        self.state = "processing"
        self.pill.set_state("processing")
        language = self.store.get("language", "pl")
        threading.Thread(target=self._transcribe, args=(samples, language), name="VoiceTyper-transcription", daemon=True).start()

    def _transcribe(self, samples, language):
        try:
            text = self.engine.transcribe(samples, language)
            self.signals.transcript.emit(text, "")
        except Exception as exc:
            self.signals.transcript.emit("", str(exc))

    def _transcript_ready(self, raw: str, error: str):
        if error:
            self._show_error("Rozpoznawanie nie powiodło się. Sprawdź model i mikrofon.")
            return
        text = clean_transcript(raw)
        if not text:
            self.state = "idle"
            self.pill.set_state("done")
            self._hide_timer.start(500)
            return
        self.store.add_history(text)
        self.settings.set_history(self.store.get("history", []))
        self.pill.set_state("processing")
        threading.Thread(target=self._paste_worker, args=(text,), name="VoiceTyper-paste", daemon=True).start()

    def _paste_worker(self, text):
        try:
            self.paster.paste(text)
            self.signals.paste_complete.emit(text, "")
        except Exception as exc:
            self.signals.paste_complete.emit("", str(exc))

    def _paste_complete(self, text: str, error: str):
        self.state = "idle"
        if error:
            self._show_error("Nie udało się wkleić tekstu. Sprawdź schowek systemowy.")
            return
        self.pill.set_state("done")
        self._hide_timer.start(1100)

    def _escape(self):
        if self.state == "recording":
            try:
                if self.audio:
                    self.audio.discard()
            finally:
                self.audio = None
                self.state = "idle"
                self.pill.dismiss()
                self._hide_timer.stop()

    def _show_error(self, message: str):
        self.state = "idle"
        self.pill.set_state("error")
        self.pill.reveal()
        self._hide_timer.start(1700)
        # Error details are available unobtrusively in the tray tooltip, no sound.
        self._tray.setToolTip(f"VoiceTyper — {message}")
        QTimer.singleShot(3500, lambda: self._tray.setToolTip("VoiceTyper — dyktowanie głosowe"))

    def _copy_history(self, text: str):
        # Copy action in history deliberately leaves the copied value in clipboard.
        try:
            import win32clipboard
            import win32con
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            self._show_error("Schowek systemowy jest niedostępny.")

    def quit(self):
        self._close_requested = True
        self._hide_timer.stop()
        if self.audio:
            try:
                self.audio.discard()
            except Exception:
                pass
        self.hotkeys.stop()
        self._tray.hide()
        self.pill.hide()
        self.settings.close()
        self.app.quit()
