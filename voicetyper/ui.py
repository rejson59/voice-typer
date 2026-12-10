"""Compact tray companion UI: animated non-activating pill and settings/history."""
from __future__ import annotations

import math
from PySide6.QtCore import QEasingCurve, QPoint, QRect, QRectF, Qt, QPropertyAnimation, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QSystemTrayIcon, QVBoxLayout, QWidget,
)

BG = "#17191d"
PANEL = "#202328"
EDGE = "#30343a"
TEXT = "#e7e9ec"
MUTED = "#9299a3"
ACCENT = "#b5c5b7"


def tray_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#24282d"))
    p.setPen(QPen(QColor("#454b53"), 2))
    p.drawRoundedRect(3, 3, 58, 58, 18, 18)
    p.setPen(QPen(QColor("#d7ded8"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawRoundedRect(25, 15, 14, 24, 7, 7)
    p.drawArc(19, 21, 26, 25, 180 * 16, 180 * 16)
    p.drawLine(32, 46, 32, 51)
    p.drawLine(25, 52, 39, 52)
    p.end()
    return QIcon(pix)


class Pill(QWidget):
    moved = Signal(int, int)

    def __init__(self, initial_position=None):
        flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                 Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus |
                 Qt.WindowType.NoDropShadowWindowHint)
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self.setFixedSize(174, 58)
        self.state = "idle"
        self.level = 0.0
        self.phase = 0.0
        self._drag = None
        self._anim = None
        self._fade = None
        self._rest_position = None
        self._dismissing = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)
        self.setWindowOpacity(0.0)
        if initial_position and isinstance(initial_position, (list, tuple)) and len(initial_position) == 2:
            self.move(int(initial_position[0]), int(initial_position[1]))
            self._rest_position = QPoint(int(initial_position[0]), int(initial_position[1]))

    def _tick(self):
        self.phase += 0.18
        self.update()

    def set_state(self, state: str, level: float = 0.0):
        self.state = state
        self.level = max(0.0, min(1.0, level))
        self.update()

    def set_level(self, level: float):
        self.level = max(0.0, min(1.0, level))
        self.update()

    def reveal(self):
        if self.isVisible():
            if self._dismissing:
                self._dismissing = False
                if self._anim:
                    self._anim.stop()
                if self._fade:
                    self._fade.stop()
                if self._rest_position is not None:
                    self.move(self._rest_position)
                self.setWindowOpacity(1.0)
            return
        self._dismissing = False
        screen = self.screen() or __import__("PySide6.QtGui", fromlist=["QGuiApplication"]).QGuiApplication.primaryScreen()
        if self._rest_position is None and screen:
            area = screen.availableGeometry()
            self._rest_position = QPoint(area.center().x() - self.width() // 2, area.bottom() - 105)
        if screen and self._rest_position is not None:
            area = screen.availableGeometry()
            if (self._rest_position.x() < area.left() or self._rest_position.x() > area.right() - self.width()
                    or self._rest_position.y() < area.top() or self._rest_position.y() > area.bottom()):
                self._rest_position = QPoint(area.center().x() - self.width() // 2, area.bottom() - 105)
        self._target = self._rest_position or self.pos()
        self.move(self._target.x(), self._target.y() + 24)
        self.setWindowOpacity(0.0)
        self.show()
        # show() on a WindowDoesNotAcceptFocus tool keeps the edit control focused.
        self.raise_()
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(210)
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(getattr(self, "_target", self.pos()))
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.start()
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(180)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()

    def dismiss(self):
        if not self.isVisible() or self._dismissing:
            return
        self._dismissing = True
        start = self.pos()
        end = QPoint(start.x(), start.y() + 18)
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(170)
        self._anim.setStartValue(start)
        self._anim.setEndValue(end)
        self._anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._anim.start()
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(170)
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._finish_dismiss)
        self._fade.start()

    def _finish_dismiss(self):
        if not self._dismissing:
            return
        self._dismissing = False
        self.hide()
        if self._rest_position is not None:
            self.move(self._rest_position)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(24, 27, 31, 246))
        p.setPen(QPen(QColor(65, 71, 78, 230), 1))
        p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 27, 27)
        cx, cy = 30, 29
        color = QColor(184, 202, 188)
        if self.state == "processing":
            color = QColor(190, 197, 207)
            p.setPen(QPen(color, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(QRectF(cx - 9, cy - 9, 18, 18), int(self.phase * 40) * 16, 250 * 16)
        elif self.state == "done":
            p.setPen(QPen(color, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(cx - 7, cy, cx - 2, cy + 5)
            p.drawLine(cx - 2, cy + 5, cx + 8, cy - 6)
        elif self.state == "error":
            p.setPen(QPen(QColor("#d19a93"), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(cx - 5, cy - 5, cx + 5, cy + 5)
            p.drawLine(cx + 5, cy - 5, cx - 5, cy + 5)
        else:
            # Minimal microphone outline and a live, level-reactive waveform.
            p.setPen(QPen(color, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawRoundedRect(QRectF(cx - 4.5, cy - 11, 9, 18), 5, 5)
            p.drawArc(QRectF(cx - 9, cy - 3, 18, 17), 180 * 16, 180 * 16)
            p.drawLine(cx, cy + 14, cx, cy + 18)
            p.drawLine(cx - 5, cy + 18, cx + 5, cy + 18)
            for i in range(5):
                h = 2 + (self.level * 10 + abs(math.sin(self.phase + i * .9)) * 2.7) * (1 if self.state == "listening" else .2)
                x = 83 + i * 10
                p.setPen(QPen(QColor(153, 170, 157, 150 + int(90 * (i / 5))), 3,
                              Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(x, int(29 - h), x, int(29 + h))
        p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            pos = event.globalPosition().toPoint() - self._drag
            self.move(pos)
            event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag is not None:
            self._drag = None
            self._rest_position = self.pos()
            self.moved.emit(self.x(), self.y())


class SettingsWindow(QDialog):
    hotkey_requested = Signal()
    hotkey_changed = Signal(str)
    mode_changed = Signal(str)
    language_changed = Signal(str)
    microphone_changed = Signal(object)
    autostart_changed = Signal(bool)
    copy_requested = Signal(str)

    def __init__(self, hotkey: str, mode: str, language: str, microphone: str | None,
                 autostart: bool, history: list[dict], devices: list[tuple[str, int]], parent=None):
        super().__init__(parent)
        self.setWindowTitle("VoiceTyper")
        self.setWindowIcon(tray_icon())
        self.setFixedWidth(380)
        self.setMinimumHeight(350)
        self.setStyleSheet(f"""
            QDialog {{ background: {BG}; color: {TEXT}; }}
            QLabel {{ color: {TEXT}; }}
            QLabel#muted {{ color: {MUTED}; }}
            QFrame#card {{ background: {PANEL}; border: 1px solid {EDGE}; border-radius: 12px; }}
            QPushButton {{ background: #292d33; color: {TEXT}; border: 1px solid {EDGE}; border-radius: 9px; padding: 8px 11px; }}
            QPushButton:hover {{ background: #343941; }}
            QPushButton:checked {{ background: #39423c; border-color: #687b6b; color: #e2e9e3; }}
            QPushButton#icon {{ padding: 4px; min-width: 30px; max-width: 30px; }}
            QComboBox {{ background: #24282e; border: 1px solid {EDGE}; border-radius: 8px; padding: 7px; color: {TEXT}; }}
            QComboBox QAbstractItemView {{ background: #24282e; color: {TEXT}; selection-background-color: #3b4440; }}
            QCheckBox {{ spacing: 8px; color: {TEXT}; }}
            QCheckBox::indicator {{ width: 34px; height: 19px; border-radius: 9px; background: #41464d; }}
            QCheckBox::indicator:checked {{ background: #829486; }}
            QScrollArea {{ border: 0; background: transparent; }}
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(12)
        header = QHBoxLayout()
        mark = QLabel("◖")
        mark.setStyleSheet("font-size:25px; color:#c5d2c7")
        title = QLabel("VoiceTyper")
        title.setStyleSheet("font-size:18px; font-weight:600")
        header.addWidget(mark)
        header.addWidget(title)
        header.addStretch()
        self.model_badge = QLabel("◌")
        self.model_badge.setToolTip("Silnik mowy ładuje się w tle")
        self.model_badge.setStyleSheet("font-size:18px; color:#9da6af")
        header.addWidget(self.model_badge)
        outer.addLayout(header)

        card = self._card(outer)
        row = QHBoxLayout(card)
        row.addWidget(self._label("⌨", "Klawisz"))
        row.addStretch()
        self.hotkey_button = QPushButton(GlobalHotkeyLabel(hotkey))
        self.hotkey_button.clicked.connect(self.hotkey_requested.emit)
        row.addWidget(self.hotkey_button)

        card = self._card(outer)
        row = QHBoxLayout(card)
        row.addWidget(self._label("◉", "Tryb"))
        row.addStretch()
        self.ptt_button = QPushButton("Trzymaj")
        self.toggle_button = QPushButton("Przełącz")
        for button in (self.ptt_button, self.toggle_button):
            button.setCheckable(True)
        self.ptt_button.setChecked(mode != "toggle")
        self.toggle_button.setChecked(mode == "toggle")
        self.ptt_button.clicked.connect(lambda: self._choose_mode("push_to_talk"))
        self.toggle_button.clicked.connect(lambda: self._choose_mode("toggle"))
        row.addWidget(self.ptt_button)
        row.addWidget(self.toggle_button)

        card = self._card(outer)
        layout = QVBoxLayout(card)
        lang_row = QHBoxLayout()
        lang_row.addWidget(self._label("文", "Język"))
        lang_row.addStretch()
        self.pl_button = QPushButton("PL")
        self.en_button = QPushButton("EN")
        for button in (self.pl_button, self.en_button):
            button.setCheckable(True)
            button.setFixedWidth(50)
        self.pl_button.setChecked(language != "en")
        self.en_button.setChecked(language == "en")
        self.pl_button.clicked.connect(lambda: self._choose_language("pl"))
        self.en_button.clicked.connect(lambda: self._choose_language("en"))
        lang_row.addWidget(self.pl_button)
        lang_row.addWidget(self.en_button)
        layout.addLayout(lang_row)
        mic_row = QHBoxLayout()
        mic_row.addWidget(self._label("♩", "Mikrofon"))
        mic_row.addStretch()
        self.mic_combo = QComboBox()
        self.mic_combo.setMinimumWidth(190)
        self.mic_combo.addItem("Domyślny", None)
        for name, _idx in devices:
            self.mic_combo.addItem(name, name)
        selected_index = self.mic_combo.findData(microphone)
        self.mic_combo.setCurrentIndex(max(0, selected_index))
        self.mic_combo.currentIndexChanged.connect(lambda _i: self.microphone_changed.emit(self.mic_combo.currentData()))
        mic_row.addWidget(self.mic_combo)
        layout.addLayout(mic_row)

        card = self._card(outer)
        row = QHBoxLayout(card)
        row.addWidget(self._label("↻", "Autostart z Windowsem"))
        row.addStretch()
        self.autostart = QCheckBox()
        self.autostart.setChecked(autostart)
        self.autostart.toggled.connect(self.autostart_changed.emit)
        row.addWidget(self.autostart)

        history_header = QHBoxLayout()
        history_header.addWidget(self._label("◷", "Ostatnie"))
        history_header.addStretch()
        clear_note = QLabel("ostatnie 20")
        clear_note.setObjectName("muted")
        clear_note.setStyleSheet("font-size:11px")
        history_header.addWidget(clear_note)
        outer.addLayout(history_header)
        self.history_box = QVBoxLayout()
        self.history_box.setSpacing(5)
        content = QWidget()
        content.setLayout(self.history_box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMaximumHeight(180)
        scroll.setWidget(content)
        outer.addWidget(scroll)
        self.set_history(history)

    @staticmethod
    def _card(parent):
        frame = QFrame()
        frame.setObjectName("card")
        parent.addWidget(frame)
        return frame

    @staticmethod
    def _label(icon, text):
        label = QLabel(f"{icon}   {text}")
        label.setStyleSheet("font-size:13px")
        return label

    def _choose_mode(self, mode):
        self.ptt_button.setChecked(mode == "push_to_talk")
        self.toggle_button.setChecked(mode == "toggle")
        self.mode_changed.emit(mode)

    def _choose_language(self, language):
        self.pl_button.setChecked(language == "pl")
        self.en_button.setChecked(language == "en")
        self.language_changed.emit(language)

    def set_hotkey(self, name: str):
        self.hotkey_button.setText(GlobalHotkeyLabel(name))

    def set_capture_hint(self):
        self.hotkey_button.setText("Wciśnij…")

    def set_model_status(self, ready: bool, error: bool = False):
        self.model_badge.setText("●" if ready else ("!" if error else "◌"))
        self.model_badge.setToolTip("Model lokalny gotowy" if ready else ("Błąd ładowania modelu" if error else "Ładowanie lokalnego modelu tiny"))
        self.model_badge.setStyleSheet(f"font-size:16px; color:{'#8fae97' if ready else ('#cf928a' if error else '#9da6af')}")

    def set_history(self, history: list[dict]):
        while self.history_box.count():
            item = self.history_box.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        if not history:
            empty = QLabel("Pojawią się tu ostatnie dyktowania")
            empty.setObjectName("muted")
            empty.setStyleSheet("padding:8px")
            self.history_box.addWidget(empty)
            return
        for entry in history[:20]:
            text = entry.get("text", "") if isinstance(entry, dict) else str(entry)
            row = QFrame()
            row.setObjectName("card")
            layout = QHBoxLayout(row)
            layout.setContentsMargins(10, 6, 6, 6)
            label = QLabel(text)
            label.setWordWrap(True)
            label.setMaximumWidth(285)
            label.setStyleSheet("font-size:12px; color:#c8cbd0")
            copy = QPushButton("⧉")
            copy.setObjectName("icon")
            copy.setToolTip("Kopiuj")
            copy.clicked.connect(lambda checked=False, value=text: self.copy_requested.emit(value))
            layout.addWidget(label, 1)
            layout.addWidget(copy)
            self.history_box.addWidget(row)


def GlobalHotkeyLabel(name: str) -> str:
    labels = {"ctrl_r": "Right Ctrl", "ctrl_l": "Left Ctrl", "alt_r": "Right Alt", "alt_l": "Left Alt",
              "shift_r": "Right Shift", "shift_l": "Left Shift", "esc": "Esc", "space": "Space"}
    return labels.get(name, name.upper() if name.startswith("f") and name[1:].isdigit() else name)
