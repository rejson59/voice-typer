"""Icon-first, compact tray UI with a non-activating animated pill."""
from __future__ import annotations

import math
from PySide6.QtCore import QEasingCurve, QPoint, QRectF, Qt, QPropertyAnimation, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QSlider, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from .hotkeys import format_hotkey_label
from .stats import format_model_latency_summary, format_saved_time, sanitize_stats

BG = "#f4f7fb"
PANEL = "#ffffff"
EDGE = "#e2e8f0"
TEXT = "#172033"
MUTED = "#64748b"
ACCENT = "#2563eb"


def tray_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    tile = QLinearGradient(4, 4, 60, 60)
    tile.setColorAt(0.0, QColor("#24526a"))
    tile.setColorAt(0.55, QColor("#283a58"))
    tile.setColorAt(1.0, QColor("#463568"))
    p.setBrush(tile)
    p.setPen(QPen(QColor("#68b9c5"), 2))
    p.drawRoundedRect(3, 3, 58, 58, 18, 18)
    p.setPen(QPen(QColor("#d7ded8"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawRoundedRect(25, 15, 14, 24, 7, 7)
    p.drawArc(19, 21, 26, 25, 180 * 16, 180 * 16)
    p.drawLine(32, 46, 32, 51)
    p.drawLine(25, 52, 39, 52)
    p.end()
    return QIcon(pix)


def icon_button(symbol: str, tooltip: str, checkable: bool = False) -> QToolButton:
    button = QToolButton()
    button.setText(symbol)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    button.setCheckable(checkable)
    button.setFixedSize(42, 38)
    button.setStyleSheet("font-size:14px; font-weight:650")
    return button


class Pill(QWidget):
    moved = Signal(int, int)

    def __init__(self, initial_position=None):
        flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                 Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus |
                 Qt.WindowType.NoDropShadowWindowHint)
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(244, 58)
        self.state, self.level, self.phase = "idle", 0.0, 0.0
        self.preview_text = ""
        self._drag = self._anim = self._fade = self._rest_position = None
        self._dismissing = False
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self.setWindowOpacity(0.0)
        if initial_position and len(initial_position) == 2:
            self.move(int(initial_position[0]), int(initial_position[1]))
            self._rest_position = QPoint(int(initial_position[0]), int(initial_position[1]))

    def _tick(self):
        self.phase += 0.18
        self.update()

    def set_state(self, state: str, level: float = 0.0):
        self.state, self.level = state, max(0.0, min(1.0, level))
        self.update()

    def set_level(self, level: float):
        self.level = max(0.0, min(1.0, level))
        self.update()

    def set_preview_text(self, text: str):
        self.preview_text = text.strip()
        self.update()

    @staticmethod
    def _clamp_position(position, area, width, height):
        max_x = max(area.left(), area.right() - width + 1)
        max_y = max(area.top(), area.bottom() - height + 1)
        return QPoint(max(area.left(), min(position.x(), max_x)),
                      max(area.top(), min(position.y(), max_y)))

    def reposition(self, preferred_position):
        if not preferred_position or not self.isVisible() or self._dismissing:
            return
        preferred = QPoint(int(preferred_position[0]), int(preferred_position[1]))
        target_screen = QApplication.screenAt(preferred) or self.screen() or QApplication.primaryScreen()
        area = target_screen.availableGeometry() if target_screen else None
        target = self._clamp_position(preferred, area, self.width(), self.height()) if area else preferred
        if self._anim:
            self._anim.stop()
        self.move(target)

    def reveal(self, preferred_position=None):
        preferred = QPoint(int(preferred_position[0]), int(preferred_position[1])) if preferred_position else None
        target_screen = QApplication.screenAt(preferred) if preferred else self.screen()
        target_screen = target_screen or self.screen() or QApplication.primaryScreen()
        area = target_screen.availableGeometry() if target_screen else None
        if preferred and area:
            target = self._clamp_position(preferred, area, self.width(), self.height())
        else:
            if area and (self._rest_position is None or not area.contains(self._rest_position)):
                self._rest_position = QPoint(area.center().x() - self.width() // 2, area.bottom() - 105)
            target = self._rest_position or self.pos()
            if area:
                target = self._clamp_position(target, area, self.width(), self.height())
                self._rest_position = target

        if self.isVisible():
            if self._dismissing:
                self._dismissing = False
                if self._anim:
                    self._anim.stop()
                if self._fade:
                    self._fade.stop()
                self.setWindowOpacity(1.0)
            if not self._timer.isActive():
                self._timer.start()
            if preferred:
                self.move(target)
            return

        self._dismissing = False
        self.move(target.x(), target.y() + 24)
        self.setWindowOpacity(0.0)
        if not self._timer.isActive():
            self._timer.start()
        self.show()
        self.raise_()
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(210)
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(target)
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
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(170)
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(QPoint(self.x(), self.y() + 18))
        self._anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._anim.start()
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(170)
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._finish_dismiss)
        self._fade.start()

    def _finish_dismiss(self):
        if self._dismissing:
            self._dismissing = False
            self._timer.stop()
            self.hide()
            if self._rest_position:
                self.move(self._rest_position)

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            pill_gradient = QLinearGradient(0, 0, self.width(), self.height())
            pill_gradient.setColorAt(0.0, QColor(25, 65, 79, 248))
            pill_gradient.setColorAt(0.55, QColor(34, 47, 73, 248))
            pill_gradient.setColorAt(1.0, QColor(58, 42, 80, 248))
            p.setBrush(pill_gradient)
            p.setPen(QPen(QColor(94, 152, 174, 230), 1))
            p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 27, 27)
            cx, cy = 30, 29
            color = QColor(126, 226, 207)
            if self.state == "processing":
                p.setPen(QPen(QColor(190, 197, 207), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawArc(QRectF(cx - 9, cy - 9, 18, 18), int(self.phase * 40) * 16, 250 * 16)
            elif self.state == "done":
                p.setPen(QPen(color, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(cx - 7, cy, cx - 2, cy + 5)
                p.drawLine(cx - 2, cy + 5, cx + 8, cy - 6)
            elif self.state == "error":
                p.setPen(QPen(QColor("#ffb4a9"), 2.2))
                p.setBrush(QColor(112, 42, 43, 220))
                p.drawEllipse(QRectF(cx - 10, cy - 10, 20, 20))
                p.setPen(QColor("#fff1ed"))
                p.setFont(QFont(p.font().family(), 12, QFont.Weight.Bold))
                p.drawText(QRectF(cx - 7, cy - 9, 14, 18), Qt.AlignmentFlag.AlignCenter, "!")
            else:
                p.setPen(QPen(color, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawRoundedRect(QRectF(cx - 4.5, cy - 11, 9, 18), 5, 5)
                p.drawArc(QRectF(cx - 9, cy - 3, 18, 17), 180 * 16, 180 * 16)
                p.drawLine(cx, cy + 14, cx, cy + 18)
                p.drawLine(cx - 5, cy + 18, cx + 5, cy + 18)
                for i in range(5):
                    h = 2 + (self.level * 10 + abs(math.sin(self.phase + i * .9)) * 2.7)
                    p.setPen(QPen(QColor(153, 170, 157, 150 + int(90 * i / 5)), 3,
                                  Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    p.drawLine(83 + i * 10, int(29 - h), 83 + i * 10, int(29 + h))
            if self.preview_text:
                p.setPen(QColor("#c8d0ca"))
                rect = QRectF(132, 8, self.width() - 145, self.height() - 16)
                elide = Qt.TextElideMode.ElideLeft if self.state == "listening" else Qt.TextElideMode.ElideRight
                snippet = QFontMetrics(p.font()).elidedText(self.preview_text, elide, int(rect.width()))
                p.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, snippet)
        finally:
            p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, event):
        if self._drag is not None:
            self._drag = None
            self._rest_position = self.pos()
            self.moved.emit(self.x(), self.y())


class PreviewDialog(QDialog):
    accepted_text = Signal(str)

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("VoiceTyper")
        self.setWindowIcon(tray_icon())
        self.setMinimumSize(460, 210)
        self.setStyleSheet(_dialog_style())
        layout = QVBoxLayout(self)
        self.editor = QPlainTextEdit(text)
        self.editor.setStyleSheet("font-size:14px; padding:6px")
        layout.addWidget(self.editor)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel_button = icon_button("×", "Anuluj wklejanie")
        self.accept_button = icon_button("✓", "Wklej tekst")
        self.cancel_button.clicked.connect(lambda _checked=False: self.reject())
        self.accept_button.clicked.connect(lambda _checked=False: self.accept_text())
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.accept_button)
        layout.addLayout(buttons)
        self.editor.setFocus()
        self.editor.selectAll()

    def accept_text(self):
        self.accepted_text.emit(self.editor.toPlainText().strip())
        self.accept()


def _dialog_style():
    return f"""
        QDialog {{ background:{BG}; color:{TEXT}; font-size:13px; }}
        QWidget {{ color:{TEXT}; }}
        QLabel {{ color:{TEXT}; font-size:13px; background:transparent; }}
        QLabel#brandTitle {{ color:#111827; font-size:25px; font-weight:750; }}
        QLabel#brandSubtitle {{ color:{MUTED}; font-size:10px; font-weight:650; letter-spacing:1px; }}
        QLabel#sectionLabel {{ color:#334155; font-size:13px; font-weight:700; }}
        QLabel#hint {{ color:{MUTED}; font-size:11px; }}
        QFrame#card {{ background:{PANEL}; border:1px solid {EDGE}; border-radius:16px; }}
        QToolButton, QPushButton {{ background:#ffffff; color:#233047; border:1px solid #d7e0ea; border-radius:10px; padding:8px 11px; }}
        QToolButton:hover, QPushButton:hover {{ background:#f1f6fd; border-color:#9bbcf4; }}
        QToolButton:pressed, QPushButton:pressed {{ background:#e8f0fc; }}
        QToolButton:checked {{ background:#eaf1ff; border-color:#91b5f5; color:#1746a2; }}
        QPushButton#navButton {{ background:transparent; color:#596579; border:1px solid transparent; border-radius:10px; padding:10px 12px; font-size:13px; font-weight:650; }}
        QPushButton#navButton:hover {{ background:#eaf0f8; color:#24344d; }}
        QPushButton#navButton:checked {{ background:#e8f0ff; color:#1d4ed8; border-color:#ccdcff; }}
        QComboBox, QLineEdit, QPlainTextEdit {{ background:#ffffff; border:1px solid #cfd9e5; border-radius:9px; padding:8px; color:#1f2937; selection-background-color:#cfe0ff; min-height:20px; }}
        QComboBox:focus, QLineEdit:focus, QPlainTextEdit:focus {{ border:1px solid #6d9ff0; }}
        QAbstractItemView {{ background:#ffffff; color:#1f2937; border:1px solid #d6deea; selection-background-color:#e8f0ff; selection-color:#1746a2; outline:0; }}
        QAbstractItemView::item {{ color:#1f2937; min-height:30px; padding:5px 9px; }}
        QAbstractItemView::item:selected {{ background:#e8f0ff; color:#1746a2; }}
        QScrollArea {{ border:0; background:transparent; }}
        QScrollArea::viewport, QStackedWidget {{ background:transparent; }}
        QProgressBar {{ border:0; border-radius:4px; background:#e8edf4; height:9px; }}
        QProgressBar::chunk {{ background:{ACCENT}; border-radius:4px; }}
        QSlider::groove:horizontal {{ height:5px; background:#d8e0eb; border-radius:3px; }}
        QSlider::handle:horizontal {{ background:#ffffff; border:2px solid {ACCENT}; width:15px; margin:-6px 0; border-radius:8px; }}
        QCheckBox {{ color:{TEXT}; spacing:9px; font-size:13px; }}
        QCheckBox::indicator {{ width:36px; height:20px; border:1px solid #bdc9d8; border-radius:10px; background:#e8edf4; }}
        QCheckBox::indicator:checked {{ background:{ACCENT}; border-color:{ACCENT}; }}
        QCheckBox::indicator:hover {{ border-color:#7da6e8; }}
    """


class ModelBenchmarkDialog(QDialog):
    start_recording_requested = Signal()
    stop_recording_requested = Signal()
    run_requested = Signal(str, object)
    cancel_requested = Signal()

    REFERENCE_TEXT = (
        "Dalej jest ten sam stary interfejs. W piątek o 8:45 spotkam się z Małgorzatą Żółć "
        "przy ulicy Krótkiej 27. Do torby spakuję 3 czerwone jabłka, 2 litry mleka i "
        "1,5 kg gruszek. Czy paczka dotrze przed 15:30? Jeśli nie, zadzwonię pod numer "
        "604 218 730. Na końcu dodam skrót itp."
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Test lokalnych modeli")
        self.setWindowIcon(tray_icon())
        self.setMinimumSize(580, 700)
        self.resize(640, 790)
        self.setStyleSheet(_dialog_style())
        self._audio_seconds = 0.0
        self._running = False
        self._results = []
        self._hardware = ""
        self._restore_error = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(12)
        title = QLabel("Porównaj modele na swoim laptopie")
        title.setObjectName("brandTitle")
        root.addWidget(title)
        note = QLabel(
            "Nagraj próbkę raz; każdy model rozpozna dokładnie to samo audio. Czytaj liczby naturalnie, a „itp.” jako „i te pe”. "
            "Porównamy czas i WER (odsetek błędnych słów); zapis liczb jest normalizowany. Audio pozostaje tylko w RAM-ie. "
            "Brakujące modele mogą się pobrać (czas pobrania pokażemy osobno)."
        )
        note.setWordWrap(True)
        note.setObjectName("hint")
        root.addWidget(note)

        card, box = self._card()
        box.addWidget(QLabel("Tekst do przeczytania i wzorzec porównania"))
        self.reference_edit = QPlainTextEdit(self.REFERENCE_TEXT)
        self.reference_edit.setMinimumHeight(112)
        box.addWidget(self.reference_edit)
        root.addWidget(card)

        card, box = self._card()
        box.addWidget(QLabel("Modele do porównania:"))
        models_grid = QGridLayout()
        models_grid.setHorizontalSpacing(10)
        models_grid.setVerticalSpacing(4)
        self.model_checks = {}
        model_options = (
            ("parakeet-v3", "Parakeet v3 · ultra-szybki (PL/EN)"),
            ("tiny", "Tiny · szybki"),
            ("base", "Base · balans"),
            ("small", "Small · dokładniejszy"),
            ("large-v3-turbo", "Large Turbo · duży"),
        )
        for idx, (name, label) in enumerate(model_options):
            check = QCheckBox(label)
            check.setChecked(name in ("parakeet-v3", "tiny", "small"))
            check.toggled.connect(self._update_run_enabled)
            self.model_checks[name] = check
            models_grid.addWidget(check, idx // 3, idx % 3)
        box.addLayout(models_grid)
        model_note = QLabel("Testy działają po kolei. Parakeet v3 pobiera ~640 MB i zwykle jest 4–10× szybszy od Whispera na CPU; Large Turbo pobiera >1,5 GB. Raportuje się tylko wynik testu, audio zostaje lokalnie.")
        model_note.setObjectName("hint")
        model_note.setWordWrap(True)
        box.addWidget(model_note)
        capture = QHBoxLayout()
        self.record_button = QPushButton("●  Nagraj próbkę")
        self.record_button.clicked.connect(lambda _checked=False: self.start_recording_requested.emit())
        self.stop_button = QPushButton("■  Zakończ nagranie")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(lambda _checked=False: self.stop_recording_requested.emit())
        self.audio_status = QLabel("Brak nagrania")
        self.audio_status.setObjectName("hint")
        capture.addWidget(self.record_button)
        capture.addWidget(self.stop_button)
        capture.addWidget(self.audio_status, 1)
        box.addLayout(capture)
        root.addWidget(card)

        self.status_label = QLabel("Wybierz modele, nagraj próbkę i uruchom porównanie.")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        self.results_edit = QPlainTextEdit()
        self.results_edit.setReadOnly(True)
        self.results_edit.setPlaceholderText("Wyniki czasu i dokładności pojawią się tutaj.")
        root.addWidget(self.results_edit, 1)

        actions = QHBoxLayout()
        self.include_transcripts = QCheckBox("Dołącz teksty rozpoznań do raportu do skopiowania")
        self.include_transcripts.toggled.connect(self._render_results)
        self.copy_report_button = QPushButton("Kopiuj raport")
        self.copy_report_button.setEnabled(False)
        self.copy_report_button.clicked.connect(self._copy_report)
        self.run_button = QPushButton("Porównaj modele")
        self.run_button.setEnabled(False)
        self.run_button.clicked.connect(self._run)
        close_button = QPushButton("Zamknij")
        close_button.clicked.connect(self.reject)
        actions.addWidget(self.include_transcripts, 1)
        actions.addWidget(self.copy_report_button)
        actions.addWidget(self.run_button)
        actions.addWidget(close_button)
        root.addLayout(actions)

    @staticmethod
    def _card():
        frame = QFrame()
        frame.setObjectName("card")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        return frame, layout

    def selected_models(self):
        return [name for name, check in self.model_checks.items() if check.isChecked()]

    def set_recording(self, active):
        self.record_button.setEnabled(not active)
        self.stop_button.setEnabled(active)
        if active:
            self.audio_status.setText("Nagrywam… naciśnij „Zakończ nagranie” po przeczytaniu.")
            self.run_button.setEnabled(False)

    def _update_run_enabled(self, *_args):
        if hasattr(self, "run_button"):
            self.run_button.setEnabled(
                not self._running and self._audio_seconds >= 1.0 and bool(self.selected_models()),
            )

    def set_audio_ready(self, seconds):
        self._audio_seconds = max(0.0, float(seconds))
        self.record_button.setEnabled(not self._running)
        self.stop_button.setEnabled(False)
        self.audio_status.setText(f"Próbka gotowa · {self._audio_seconds:.1f} s · tylko w pamięci")
        self._update_run_enabled()

    def set_status(self, message):
        self.status_label.setText(message)

    def set_running(self, active):
        self._running = bool(active)
        for check in self.model_checks.values():
            check.setEnabled(not active)
        self.reference_edit.setEnabled(not active)
        self.record_button.setEnabled(not active)
        self.stop_button.setEnabled(False)
        self._update_run_enabled()
        if active:
            self.copy_report_button.setEnabled(False)

    def reject(self):
        if self._running:
            self.cancel_requested.emit()
        super().reject()

    def set_results(self, results, hardware, restore_error=""):
        self._results = results
        self._hardware = hardware
        self._restore_error = restore_error
        self.set_running(False)
        self.copy_report_button.setEnabled(bool(results))
        self._update_run_enabled()
        self._render_results()

    def _render_results(self, *_args):
        if not self._results:
            return
        from .benchmark import format_benchmark_report
        report = format_benchmark_report(
            self._results, self._audio_seconds, self._hardware,
            include_transcripts=self.include_transcripts.isChecked(),
            restore_error=self._restore_error,
        )
        self.results_edit.setPlainText(report)
        self.status_label.setText("Test zakończony. Mniejszy czas i mniejszy WER są lepsze.")

    def _copy_report(self):
        QApplication.clipboard().setText(self.results_edit.toPlainText())
        self.status_label.setText("Raport skopiowano. Nie zawiera nagrania audio.")

    def _run(self):
        reference = self.reference_edit.toPlainText().strip()
        models = self.selected_models()
        if not self._audio_seconds or not reference or not models:
            self.status_label.setText("Dodaj wzorzec, wybierz model i nagraj próbkę.")
            return
        self.run_button.setEnabled(False)
        self.run_requested.emit(reference, models)


class SettingsWindow(QDialog):
    hotkey_requested = Signal()
    setting_changed = Signal(str, object)
    microphone_test_requested = Signal(bool)
    refresh_devices_requested = Signal()
    copy_requested = Signal(str)
    delete_history_requested = Signal(int)
    clear_history_requested = Signal()
    reset_stats_requested = Signal()
    edit_hotkey_requested = Signal()
    edit_hotkey_clear_requested = Signal()
    undo_requested = Signal()
    dictionary_added = Signal(str, str)
    dictionary_removed = Signal(str)
    diagnostics_requested = Signal()
    updates_requested = Signal()
    full_update_requested = Signal()
    reset_requested = Signal()
    profile_save_requested = Signal()
    profile_delete_requested = Signal()
    retry_model_requested = Signal()
    benchmark_requested = Signal()
    closed = Signal()

    def __init__(self, settings: dict, history: list[dict], devices: list[tuple[str, int]], parent=None):
        super().__init__(parent)
        self.settings = settings
        self.devices = devices
        self.setWindowTitle("VoiceTyper")
        self.setWindowIcon(tray_icon())
        self.setMinimumSize(520, 620)
        self.resize(580, 760)
        self.setStyleSheet(_dialog_style())
        self._history = history
        self._test_on = False
        self._model_ready = False
        self._undo_enabled = False
        self._pending_slider_settings: dict[str, object] = {}
        self._slider_timer = QTimer(self)
        self._slider_timer.setSingleShot(True)
        self._slider_timer.setInterval(180)
        self._slider_timer.timeout.connect(self._flush_slider_settings)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 20)
        root.setSpacing(14)
        head = QHBoxLayout()
        brand_stack = QVBoxLayout()
        brand_stack.setSpacing(2)
        brand = QLabel("VoiceTyper")
        brand.setObjectName("brandTitle")
        subtitle = QLabel("DYKTOWANIE GŁOSOWE  ·  USTAWIENIA")
        subtitle.setObjectName("brandSubtitle")
        brand_stack.addWidget(brand)
        brand_stack.addWidget(subtitle)
        head.addLayout(brand_stack)
        head.addStretch()
        self.status_button = icon_button("◌", "Ładowanie lokalnego modelu mowy")
        self.status_button.clicked.connect(lambda _checked=False: self.retry_model_requested.emit())
        head.addWidget(self.status_button)
        self.undo_button = icon_button("↶", "Cofnij ostatnie wklejenie")
        self.undo_button.setEnabled(False)
        self.undo_button.clicked.connect(lambda _checked=False: self.undo_requested.emit())
        self.close_button = icon_button("×", "Ukryj VoiceTyper")
        self.close_button.clicked.connect(lambda _checked=False: self.hide())
        head.addWidget(self.undo_button)
        head.addWidget(self.close_button)
        root.addLayout(head)

        nav = QHBoxLayout()
        nav.setSpacing(6)
        self.nav_buttons = []
        pages = (("⌂", "Dyktowanie", "Sterowanie dyktowaniem"),
                 ("◷", "Historia", "Historia transkrypcji"),
                 ("✎", "Słownik", "Słownik i zamiany"),
                 ("⚙", "Prywatność", "Prywatność i narzędzia"))
        for idx, (symbol, title, tip) in enumerate(pages):
            button = QPushButton(f"{symbol}  {title}")
            button.setObjectName("navButton")
            button.setToolTip(tip)
            button.setCheckable(True)
            button.setMinimumHeight(42)
            button.clicked.connect(lambda checked=False, page=idx: self._show_page(page))
            self.nav_buttons.append(button)
            nav.addWidget(button, 1)
        self.nav_buttons[0].setChecked(True)
        root.addLayout(nav)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._home_page())
        self.stack.addWidget(self._history_page())
        self.stack.addWidget(self._dictionary_page())
        self.stack.addWidget(self._privacy_page())
        root.addWidget(self.stack, 1)
        self.set_history(history)
        self._load_settings(settings)

    def _show_page(self, index: int):
        for i, button in enumerate(self.nav_buttons):
            button.setChecked(i == index)
        self.stack.setCurrentIndex(index)

    def _card(self):
        frame = QFrame()
        frame.setObjectName("card")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(11)
        return frame, layout

    def _section_label(self, symbol: str, tooltip: str):
        label = QLabel(f"{symbol}  {tooltip}")
        label.setObjectName("sectionLabel")
        return label

    def _home_page(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 5, 0, 0)
        outer.setSpacing(12)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setStyleSheet("background: transparent;")
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(1, 2, 10, 10)
        layout.setSpacing(12)

        card, box = self._card()
        keyrow = QHBoxLayout()
        keyrow.addWidget(self._section_label("⌨", "Skrót dyktowania"))
        keyrow.addStretch()
        self.hotkey_button = icon_button(
            GlobalHotkeyLabel(self.settings.get("hotkey", "f9")),
            "Kliknij, aby ustawić skrót (klawisz, kombinację np. Alt+Space lub boczny przycisk myszy)",
        )
        self.hotkey_button.setFixedWidth(116)
        self.hotkey_button.clicked.connect(lambda _checked=False: self.hotkey_requested.emit())
        keyrow.addWidget(self.hotkey_button)
        self.ptt_button = icon_button("⇧", "Push-to-Talk: przytrzymaj", True)
        self.toggle_button = icon_button("⇄", "Tryb przełączania", True)
        self.ptt_button.clicked.connect(lambda: self._set_mode("push_to_talk"))
        self.toggle_button.clicked.connect(lambda: self._set_mode("toggle"))
        keyrow.addWidget(self.ptt_button)
        keyrow.addWidget(self.toggle_button)
        box.addLayout(keyrow)

        editrow = QHBoxLayout()
        editrow.addWidget(self._section_label("✦", "Edycja AI zaznaczenia"))
        editrow.addStretch()
        self.edit_hotkey_button = icon_button(
            GlobalHotkeyLabel(self.settings.get("ai_edit_hotkey", "f10")),
            "Zaznacz tekst, wciśnij ten skrót i powiedz np. «przetłumacz na angielski» lub «skróć»",
        )
        self.edit_hotkey_button.setFixedWidth(116)
        self.edit_hotkey_button.clicked.connect(lambda _checked=False: self.edit_hotkey_requested.emit())
        editrow.addWidget(self.edit_hotkey_button)
        self.clear_edit_hotkey_button = icon_button("×", "Wyłącz skrót Edycji AI")
        self.clear_edit_hotkey_button.clicked.connect(lambda _checked=False: self.edit_hotkey_clear_requested.emit())
        editrow.addWidget(self.clear_edit_hotkey_button)
        box.addLayout(editrow)

        hotkey_hint = QLabel("Skrót obsługuje pojedyncze klawisze, kombinacje (np. Alt+Space, Ctrl+Win) oraz boczne przyciski myszy (X1/X2).")
        hotkey_hint.setObjectName("hint")
        hotkey_hint.setWordWrap(True)
        box.addWidget(hotkey_hint)

        langrow = QHBoxLayout()
        langrow.addWidget(self._section_label("文", "Język"))
        langrow.addStretch()
        self.language_buttons = {}
        for code, tip in (("pl", "Polski"), ("en", "English"), ("auto", "Wykryj automatycznie")):
            button = icon_button(code.upper(), tip, True)
            button.setFixedWidth(56)
            button.clicked.connect(lambda checked=False, value=code: self._set_language(value))
            self.language_buttons[code] = button
            langrow.addWidget(button)
        box.addLayout(langrow)
        language_hint = QLabel("Przy polskim dyktowaniu wybierz PL. AUTO może pomylić język przy krótkich nagraniach.")
        language_hint.setObjectName("hint")
        language_hint.setWordWrap(True)
        box.addWidget(language_hint)
        layout.addWidget(card)

        card, box = self._card()
        microw = QHBoxLayout()
        microw.addWidget(self._section_label("♩", "Mikrofon"))
        microw.addStretch()
        self.mic_combo = QComboBox()
        self.mic_combo.setMinimumWidth(170)
        self.mic_combo.currentIndexChanged.connect(lambda _i: self.setting_changed.emit("microphone", self.mic_combo.currentData()))
        microw.addWidget(self.mic_combo)
        self.refresh_mic_button = icon_button("⟳", "Odśwież urządzenia")
        self.refresh_mic_button.clicked.connect(lambda _checked=False: self.refresh_devices_requested.emit())
        microw.addWidget(self.refresh_mic_button)
        self.test_mic_button = icon_button("◉", "Rozpocznij test mikrofonu")
        self.test_mic_button.clicked.connect(lambda _checked=False: self._toggle_mic_test())
        microw.addWidget(self.test_mic_button)
        box.addLayout(microw)
        self.mic_meter = QProgressBar()
        self.mic_meter.setRange(0, 100)
        self.mic_meter.setTextVisible(False)
        self.mic_meter.setFixedHeight(8)
        box.addWidget(self.mic_meter)
        gainrow = QHBoxLayout()
        gainrow.addWidget(self._section_label("◖", "Wzmocnienie"))
        self.gain_slider = QSlider(Qt.Orientation.Horizontal)
        self.gain_slider.setRange(50, 300)
        self.gain_slider.valueChanged.connect(lambda value: self._queue_slider_setting("mic_gain", value / 100.0))
        gainrow.addWidget(self.gain_slider, 1)
        box.addLayout(gainrow)
        gaterow = QHBoxLayout()
        gaterow.addWidget(self._section_label("⏚", "Filtr ciszy"))
        self.gate_slider = QSlider(Qt.Orientation.Horizontal)
        self.gate_slider.setRange(0, 80)
        self.gate_slider.valueChanged.connect(lambda value: self._queue_slider_setting("noise_gate", value / 1000.0))
        gaterow.addWidget(self.gate_slider, 1)
        box.addLayout(gaterow)
        layout.addWidget(card)

        card, box = self._card()
        modelrow = QHBoxLayout()
        modelrow.addWidget(self._section_label("◌", "Model mowy"))
        modelrow.addStretch()
        self.model_combo = QComboBox()
        self.model_combo.addItem("⚡ Parakeet v3 · polecany offline (najszybszy · PL/EN)", "parakeet-v3")
        self.model_combo.addItem("🌊 Deepgram Nova-3 · WebSocket na żywo (~0,15 s)", "deepgram-nova3")
        self.model_combo.addItem("🚀 Groq Cloud · Large v3 Turbo (~0,15 s · klucz API)", "groq-turbo")
        self.model_combo.addItem("Tiny · wbudowany (lekki)", "tiny")
        self.model_combo.addItem("Base · zrównoważony (szybki)", "base")
        self.model_combo.addItem("✦ Small · dokładniejszy (szybki)", "small")
        self.model_combo.addItem("★ Large Turbo · najwyższa dokładność offline", "large-v3-turbo")
        self.model_combo.setItemData(0, "NVIDIA Parakeet TDT 0.6B v3 (INT8 ONNX): 4–10× szybszy na CPU niż Whisper Small i ponad 2× mniej błędów po polsku (~640 MB, 100% offline)", Qt.ItemDataRole.ToolTipRole)
        self.model_combo.setItemData(1, "Prawdziwy streaming WebSocket Deepgram Nova-3 (~150 ms słowo po słowie, dokładnie jak Gboard). Wymaga klucza z console.deepgram.com.", Qt.ItemDataRole.ToolTipRole)
        self.model_combo.setItemData(2, "Opcjonalna chmura Groq LPU (Whisper Large v3 Turbo): ~0,15 s end-to-end i najwyższa jakość po polsku. Wymaga darmowego klucza z console.groq.com.", Qt.ItemDataRole.ToolTipRole)
        self.model_combo.setItemData(3, "Wbudowany model offline — najmniejsze zużycie pamięci", Qt.ItemDataRole.ToolTipRole)
        self.model_combo.setItemData(4, "Szybkie dekodowanie (beam 1), dobry balans", Qt.ItemDataRole.ToolTipRole)
        self.model_combo.setItemData(5, "Szybkie dekodowanie (beam 1), wyraźnie wyższa dokładność niż Base", Qt.ItemDataRole.ToolTipRole)
        self.model_combo.setItemData(6, "Największy model Whisper; pierwsze pobranie >1,5 GB i wysokie zużycie pamięci", Qt.ItemDataRole.ToolTipRole)
        self.model_combo.setToolTip("Offline: Parakeet v3 (~640 MB, ONNX INT8). Chmura na żywo (~0,15 s): Deepgram Nova-3 lub Groq Cloud.")
        self.model_combo.view().setStyleSheet(
            "QListView { background:#ffffff; color:#172033; border:1px solid #d6deea; }"
            "QListView::item { color:#172033; min-height:30px; padding:6px 10px; }"
            "QListView::item:selected { background:#e8f0ff; color:#1746a2; }"
        )
        self.model_combo.currentIndexChanged.connect(self._on_model_combo_changed)
        modelrow.addWidget(self.model_combo)
        box.addLayout(modelrow)
        self.quick_parakeet_button = QPushButton("⚡  Przełącz na polecany offline: Parakeet v3 (~640 MB, 4–10× szybszy)")
        self.quick_parakeet_button.setMinimumHeight(34)
        self.quick_parakeet_button.clicked.connect(self._switch_to_parakeet)
        self.quick_parakeet_button.setVisible(False)
        box.addWidget(self.quick_parakeet_button)
        self.model_progress = QProgressBar()
        self.model_progress.setRange(0, 0)
        self.model_progress.setTextVisible(False)
        self.model_progress.setFixedHeight(6)
        self.model_progress.setVisible(False)
        box.addWidget(self.model_progress)
        self.groq_key_row = QWidget()
        groq_layout = QHBoxLayout(self.groq_key_row)
        groq_layout.setContentsMargins(0, 0, 0, 0)
        groq_layout.setSpacing(6)
        self.groq_key_edit = QLineEdit()
        self.groq_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.groq_key_edit.setPlaceholderText("Klucz Groq API (gsk_…) — dla Groq Cloud, Korekty AI i Edycji AI (DPAPI)")
        self.groq_save_button = QPushButton("Zapisz klucz")
        self.groq_save_button.setMinimumHeight(34)
        self.groq_save_button.clicked.connect(self._save_groq_key)
        groq_layout.addWidget(self.groq_key_edit, 1)
        groq_layout.addWidget(self.groq_save_button)
        self.groq_key_row.setVisible(False)
        box.addWidget(self.groq_key_row)
        self.deepgram_key_row = QWidget()
        dg_layout = QHBoxLayout(self.deepgram_key_row)
        dg_layout.setContentsMargins(0, 0, 0, 0)
        dg_layout.setSpacing(6)
        self.deepgram_key_edit = QLineEdit()
        self.deepgram_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.deepgram_key_edit.setPlaceholderText("Klucz Deepgram API — dla WebSocket streamingu Nova-3 (DPAPI)")
        self.deepgram_save_button = QPushButton("Zapisz klucz")
        self.deepgram_save_button.setMinimumHeight(34)
        self.deepgram_save_button.clicked.connect(self._save_deepgram_key)
        dg_layout.addWidget(self.deepgram_key_edit, 1)
        dg_layout.addWidget(self.deepgram_save_button)
        self.deepgram_key_row.setVisible(False)
        box.addWidget(self.deepgram_key_row)
        self.model_status_label = QLabel("Sprawdzam stan modelu…")
        self.model_status_label.setObjectName("hint")
        self.model_status_label.setWordWrap(True)
        box.addWidget(self.model_status_label)
        model_hint = QLabel("Wskazówka: Włącz pisanie na żywo poniżej + Parakeet v3 (100% offline, ~640 MB) lub opcjonalny Groq Cloud (~0,15 s z darmowym kluczem console.groq.com), aby uzyskać responsywność jak w Gboardzie na telefonie.")
        model_hint.setObjectName("hint")
        model_hint.setWordWrap(True)
        box.addWidget(model_hint)
        formatrow = QHBoxLayout()
        formatrow.addWidget(self._section_label("≡", "Format"))
        formatrow.addStretch()
        self.format_buttons = {}
        for name, symbol, tip in (("plain", "Aa", "Zwykły tekst"), ("bullets", "•", "Lista punktowana"), ("code", "</>", "Tekst do kodu")):
            button = icon_button(symbol, tip, True)
            button.clicked.connect(lambda checked=False, value=name: self._set_format(value))
            self.format_buttons[name] = button
            formatrow.addWidget(button)
        box.addLayout(formatrow)
        self.gboard_live_typing_check = QCheckBox("⚡  Pisanie na żywo słowo po słowie (jak Gboard)")
        self.gboard_live_typing_check.setToolTip(
            "Wpisuje słowa bezpośrednio do aktywnego okna w trakcie mówienia (bez schowka) ze stabilizacją LocalAgreement i nakładką na granicach zdań."
        )
        self.gboard_live_typing_check.toggled.connect(self._on_gboard_live_toggled)
        box.addWidget(self.gboard_live_typing_check)
        self.ai_polish_check = QCheckBox("✨  Korekta AI: usuwa zająknięcia i autokorekty (Groq Llama)")
        self.ai_polish_check.setToolTip(
            "Wymaga darmowego klucza Groq API. Usuwa zająknięcia („yyy”, „nie czekaj”) i dopasowuje styl do aktywnej aplikacji (czat / mail / kod)."
        )
        self.ai_polish_check.toggled.connect(self._on_ai_polish_toggled)
        box.addWidget(self.ai_polish_check)
        self.voice_commands_check = QCheckBox("🗣  Komendy głosowe („usuń ostatnie słowo/zdanie”, „nowy akapit”)")
        self.voice_commands_check.setToolTip(
            "Rozpoznaje polskie i angielskie polecenia edycji w trakcie dyktowania."
        )
        self.voice_commands_check.toggled.connect(self._on_voice_commands_toggled)
        box.addWidget(self.voice_commands_check)
        self.voice_send_check = QCheckBox("↵  Komenda „wyślij” naciska Enter (komunikatory / czaty)")
        self.voice_send_check.setToolTip(
            "Gdy powiesz na końcu wypowiedzi «wyślij» lub «wyślij wiadomość», VoiceTyper naciśnie Enter."
        )
        self.voice_send_check.toggled.connect(lambda value: self.setting_changed.emit("voice_send_command", value))
        box.addWidget(self.voice_send_check)
        self.sound_cues_check = QCheckBox("🔔  Subtelny dźwięk start / stop dyktowania")
        self.sound_cues_check.setToolTip(
            "Cichy impuls dźwiękowy przy rozpoczęciu i zakończeniu nagrywania (jak dyktowanie w telefonie)."
        )
        self.sound_cues_check.toggled.connect(lambda value: self.setting_changed.emit("sound_cues", value))
        box.addWidget(self.sound_cues_check)
        self.duck_audio_check = QCheckBox("🔉  Automatycznie ściszaj muzykę i YouTube podczas mówienia")
        self.duck_audio_check.setToolTip(
            "Na czas nagrywania obniża głośność Windows do ~25%, a po zakończeniu przywraca poprzedni poziom."
        )
        self.duck_audio_check.toggled.connect(lambda value: self.setting_changed.emit("duck_audio", value))
        box.addWidget(self.duck_audio_check)
        self.streaming_chunks_check = QCheckBox("⚡  Przetwarzaj w trakcie mówienia (po pauzach)")
        self.streaming_chunks_check.setToolTip(
            "Tryb klasyczny po pauzach (gdy pisanie słowo po słowie jest wyłączone): po krótkiej pauzie ukończony fragment rozpoznaje się w tle."
        )
        self.streaming_chunks_check.toggled.connect(self._on_streaming_chunks_toggled)
        box.addWidget(self.streaming_chunks_check)
        self.live_insert_check = QCheckBox("⤵  Wklejaj zdania na bieżąco podczas mówienia")
        self.live_insert_check.setToolTip(
            "Każdy ukończony fragment po pauzie wkleja się od razu do aktywnego okna (jak na klawiaturze w telefonie). Wymaga przetwarzania po pauzach i wyłączonego potwierdzania przed wklejeniem."
        )
        self.live_insert_check.toggled.connect(lambda value: self.setting_changed.emit("live_insert", value))
        box.addWidget(self.live_insert_check)
        self.auto_stop_check = QCheckBox("⏱  Zakończ automatycznie po ciszy (tryb przełączania)")
        self.auto_stop_check.setToolTip(
            "W trybie przełączania klikasz skrót raz, mówisz, a po ciszy nagranie samo się kończy i wkleja tekst."
        )
        self.auto_stop_check.toggled.connect(self._on_auto_stop_toggled)
        box.addWidget(self.auto_stop_check)
        autostop_row = QHBoxLayout()
        autostop_row.addWidget(self._section_label("…", "Cisza do auto-stop"))
        self.auto_stop_slider = QSlider(Qt.Orientation.Horizontal)
        self.auto_stop_slider.setRange(8, 40)
        self.auto_stop_slider.setToolTip("Czas ciszy po wypowiedzi kończący nagranie (0,8–4,0 s)")
        self.auto_stop_slider.valueChanged.connect(self._on_auto_stop_slider_changed)
        autostop_row.addWidget(self.auto_stop_slider, 1)
        self.auto_stop_value_label = QLabel("1.6 s")
        self.auto_stop_value_label.setObjectName("hint")
        self.auto_stop_value_label.setFixedWidth(38)
        self.auto_stop_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        autostop_row.addWidget(self.auto_stop_value_label)
        box.addLayout(autostop_row)
        self.preview_check = QCheckBox("✎  Potwierdź przed wklejeniem")
        self.preview_check.toggled.connect(self._on_preview_before_paste_toggled)
        box.addWidget(self.preview_check)
        self.live_preview_check = QCheckBox("◉  Pokazuj tekst podczas mówienia")
        self.live_preview_check.setToolTip(
            "Pokazuje rozpoznawany tekst w pigułce w trakcie mówienia (z aktywnego modelu przy przetwarzaniu po pauzach lub z roboczego Tiny)."
        )
        self.live_preview_check.toggled.connect(lambda value: self.setting_changed.emit("live_preview", value))
        box.addWidget(self.live_preview_check)
        self.pill_preview_check = QCheckBox("▤  Podgląd w pigułce")
        self.pill_preview_check.toggled.connect(lambda value: self.setting_changed.emit("pill_preview", value))
        box.addWidget(self.pill_preview_check)
        duration_row = QHBoxLayout()
        duration_row.addWidget(self._section_label("◷", "Czas pigułki"))
        self.pill_duration_slider = QSlider(Qt.Orientation.Horizontal)
        self.pill_duration_slider.setRange(3, 50)
        self.pill_duration_slider.setToolTip("Czas ukrycia po wklejeniu")
        self.pill_duration_slider.valueChanged.connect(
            lambda value: self._queue_slider_setting("pill_duration", value / 10.0),
        )
        duration_row.addWidget(self.pill_duration_slider, 1)
        box.addLayout(duration_row)
        layout.addWidget(card)
        layout.addStretch()
        scroll.setWidget(body)
        outer.addWidget(scroll)
        return page

    def _history_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 5, 0, 0)
        layout.setSpacing(8)
        stats_card, stats_box = self._card()
        stats_head = QHBoxLayout()
        stats_head.addWidget(self._section_label("▥", "Statystyki"))
        stats_head.addStretch()
        self.reset_stats_button = icon_button("↺", "Wyzeruj statystyki")
        self.reset_stats_button.clicked.connect(lambda _checked=False: self.reset_stats_requested.emit())
        stats_head.addWidget(self.reset_stats_button)
        stats_box.addLayout(stats_head)
        self.stats_summary_label = QLabel("Dyktowania: 0 · Słowa: 0 · Zaoszczędzony czas: 0 s")
        self.stats_summary_label.setTextFormat(Qt.TextFormat.PlainText)
        self.stats_summary_label.setWordWrap(True)
        stats_box.addWidget(self.stats_summary_label)
        self.stats_latency_label = QLabel("Brak pomiarów opóźnienia modeli.")
        self.stats_latency_label.setObjectName("hint")
        self.stats_latency_label.setTextFormat(Qt.TextFormat.PlainText)
        self.stats_latency_label.setWordWrap(True)
        stats_box.addWidget(self.stats_latency_label)
        layout.addWidget(stats_card)
        tools = QHBoxLayout()
        self.history_search = QLineEdit()
        self.history_search.setPlaceholderText("⌕")
        self.history_search.setToolTip("Szukaj w historii")
        self.history_search.textChanged.connect(self._filter_history)
        tools.addWidget(self.history_search, 1)
        self.clear_history_button = icon_button("⌫", "Wyczyść historię")
        self.clear_history_button.clicked.connect(lambda _checked=False: self.clear_history_requested.emit())
        tools.addWidget(self.clear_history_button)
        layout.addLayout(tools)
        self.history_scroll = QScrollArea()
        self.history_scroll.setWidgetResizable(True)
        self.history_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.history_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history_scroll.viewport().setStyleSheet("background: transparent;")
        self.history_content = QWidget()
        self.history_content.setStyleSheet("background: transparent;")
        self.history_rows = QVBoxLayout(self.history_content)
        self.history_rows.setContentsMargins(0, 0, 3, 0)
        self.history_rows.setSpacing(5)
        self.history_scroll.setWidget(self.history_content)
        layout.addWidget(self.history_scroll, 1)
        self.history_note = QLabel("20 wpisów · lokalnie")
        self.history_note.setStyleSheet(f"color:{MUTED}; font-size:10px")
        layout.addWidget(self.history_note)
        return page

    def _dictionary_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 5, 0, 0)
        card, box = self._card()
        self.from_edit = QLineEdit()
        self.from_edit.setPlaceholderText("Powiedz…")
        self.to_edit = QLineEdit()
        self.to_edit.setPlaceholderText("Zamień na…")
        row = QHBoxLayout()
        self.add_phrase_button = icon_button("＋", "Dodaj zamianę")
        self.add_phrase_button.clicked.connect(self._add_phrase)
        row.addWidget(self.from_edit, 1)
        row.addWidget(self.to_edit, 1)
        row.addWidget(self.add_phrase_button)
        box.addLayout(row)
        note = QLabel("Korekta rozpoznania lub skrót głosowy")
        note.setStyleSheet(f"color:{MUTED}; font-size:10px")
        box.addWidget(note)
        layout.addWidget(card)
        self.phrase_scroll = QScrollArea()
        self.phrase_scroll.setWidgetResizable(True)
        self.phrase_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.phrase_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.phrase_scroll.viewport().setStyleSheet("background: transparent;")
        self.phrase_content = QWidget()
        self.phrase_content.setStyleSheet("background: transparent;")
        self.phrase_rows = QVBoxLayout(self.phrase_content)
        self.phrase_rows.setContentsMargins(0, 0, 3, 0)
        self.phrase_rows.setSpacing(5)
        self.phrase_scroll.setWidget(self.phrase_content)
        layout.addWidget(self.phrase_scroll, 1)
        self._refresh_phrases()
        return page

    def _privacy_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 5, 0, 0)
        layout.setSpacing(8)
        card, box = self._card()
        self.history_enabled = QCheckBox("◷  Zapisuj historię")
        self.history_enabled.toggled.connect(lambda v: self.setting_changed.emit("history_enabled", v))
        box.addWidget(self.history_enabled)
        retention = QHBoxLayout()
        retention.addWidget(self._section_label("⌛", "Usuń po"))
        retention.addStretch()
        self.retention_combo = QComboBox()
        for label, days in (("Zawsze", 0), ("7 dni", 7), ("30 dni", 30), ("90 dni", 90)):
            self.retention_combo.addItem(label, days)
        self.retention_combo.currentIndexChanged.connect(lambda _i: self.setting_changed.emit("history_retention_days", self.retention_combo.currentData()))
        retention.addWidget(self.retention_combo)
        box.addLayout(retention)
        self.encrypt_check = QCheckBox("⛨  Szyfruj historię w Windows")
        self.encrypt_check.setToolTip("DPAPI: historię odszyfruje tylko to konto Windows na tym komputerze")
        self.encrypt_check.toggled.connect(lambda v: self.setting_changed.emit("encrypt_history", v))
        box.addWidget(self.encrypt_check)
        channel = QHBoxLayout()
        channel.addWidget(self._section_label("⬆", "Aktualizacje"))
        channel.addStretch()
        self.channel_combo = QComboBox()
        self.channel_combo.addItem("Stabilne", "stable")
        self.channel_combo.addItem("Testowe", "preview")
        self.channel_combo.currentIndexChanged.connect(lambda _i: self.setting_changed.emit("release_channel", self.channel_combo.currentData()))
        channel.addWidget(self.channel_combo)
        box.addLayout(channel)
        self.fast_updates_check = QCheckBox("⚡  Szybkie aktualizacje plików z main (bez instalatora)")
        self.fast_updates_check.setToolTip(
            "Pobiera wyłącznie zmienione pliki kodu z main (~kilka KB, restart w 1 s). "
            "Przy zmianie bibliotek lub problemach automatycznie korzysta z pełnego instalatora z wydania GitHub."
        )
        self.fast_updates_check.toggled.connect(lambda v: self.setting_changed.emit("fast_code_updates", v))
        box.addWidget(self.fast_updates_check)
        layout.addWidget(card)

        card, box = self._card()
        self.autostart_check = QCheckBox("↻  Uruchamiaj przy starcie Windows")
        self.autostart_check.toggled.connect(lambda v: self.setting_changed.emit("autostart", v))
        box.addWidget(self.autostart_check)
        layout.addWidget(card)

        card, box = self._card()
        self.benchmark_button = QPushButton("▥  Porównaj szybkość i dokładność modeli")
        self.benchmark_button.setMinimumHeight(44)
        self.benchmark_button.clicked.connect(lambda _checked=False: self.benchmark_requested.emit())
        box.addWidget(self.benchmark_button)

        tools = QGridLayout()
        tools.setHorizontalSpacing(8)
        tools.setVerticalSpacing(8)
        self.diagnostics_button = QPushButton("▤  Raport diagnostyczny")
        self.diagnostics_button.setToolTip("Zapisz raport bez treści dyktowań")
        self.diagnostics_button.clicked.connect(lambda _checked=False: self.diagnostics_requested.emit())
        self.update_button = QPushButton("⬆  Sprawdź aktualizacje")
        self.update_button.clicked.connect(lambda _checked=False: self.updates_requested.emit())
        self.full_update_button = QPushButton("⬇  Pełny instalator z wydania")
        self.full_update_button.setToolTip("Awaryjna pełna aktualizacja przez VoiceTyper-Setup.exe z GitHub Releases")
        self.full_update_button.clicked.connect(lambda _checked=False: self.full_update_requested.emit())
        self.reset_button = QPushButton("↺  Ustawienia domyślne")
        self.reset_button.clicked.connect(lambda _checked=False: self.reset_requested.emit())
        self.profile_save_button = QPushButton("▣  Zapisz profil aplikacji")
        self.profile_save_button.setToolTip("Zapisz formatowanie dla aktywnej aplikacji")
        self.profile_save_button.clicked.connect(lambda _checked=False: self.profile_save_requested.emit())
        self.profile_delete_button = QPushButton("▢  Usuń profil aplikacji")
        self.profile_delete_button.setToolTip("Usuń profil aktywnej aplikacji")
        self.profile_delete_button.clicked.connect(lambda _checked=False: self.profile_delete_requested.emit())
        for button in (self.diagnostics_button, self.update_button, self.full_update_button,
                       self.reset_button, self.profile_save_button, self.profile_delete_button):
            button.setMinimumHeight(42)
        tools.addWidget(self.diagnostics_button, 0, 0)
        tools.addWidget(self.update_button, 0, 1)
        tools.addWidget(self.full_update_button, 1, 0)
        tools.addWidget(self.reset_button, 1, 1)
        tools.addWidget(self.profile_save_button, 2, 0)
        tools.addWidget(self.profile_delete_button, 2, 1)
        box.addLayout(tools)
        self.update_status_label = QLabel("")
        self.update_status_label.setStyleSheet(f"color:{MUTED}; font-size:10px")
        box.addWidget(self.update_status_label)
        self.profile_label = QLabel("Profil globalny · bieżąca aplikacja")
        self.profile_label.setStyleSheet(f"color:{MUTED}; font-size:10px")
        box.addWidget(self.profile_label)
        layout.addWidget(card)
        layout.addStretch()
        return page

    def _queue_slider_setting(self, key: str, value):
        self._pending_slider_settings[key] = value
        self._slider_timer.start()

    def _flush_slider_settings(self):
        pending = dict(self._pending_slider_settings)
        self._pending_slider_settings.clear()
        for key, value in pending.items():
            self.setting_changed.emit(key, value)

    def hideEvent(self, event):
        if self._slider_timer.isActive():
            self._slider_timer.stop()
            self._flush_slider_settings()
        self.closed.emit()
        super().hideEvent(event)

    def load_settings(self, settings):
        self.settings = settings
        self._load_settings(settings)

    def _on_model_combo_changed(self, _index: int):
        model_id = self.model_combo.currentData()
        self._sync_model_helper_rows(model_id)
        self.setting_changed.emit("model", model_id)

    def _switch_to_parakeet(self):
        idx = self.model_combo.findData("parakeet-v3")
        if idx >= 0:
            self.model_combo.setCurrentIndex(idx)

    def _sync_model_helper_rows(self, model_id: str | None = None):
        current = model_id if model_id is not None else self.model_combo.currentData()
        wants_groq = current == "groq-turbo" or self.ai_polish_check.isChecked()
        self.groq_key_row.setVisible(wants_groq)
        self.deepgram_key_row.setVisible(current == "deepgram-nova3")
        self.quick_parakeet_button.setVisible(current in ("tiny", "base", "small"))

    def _save_groq_key(self):
        self.setting_changed.emit("groq_api_key", self.groq_key_edit.text().strip())

    def _save_deepgram_key(self):
        self.setting_changed.emit("deepgram_api_key", self.deepgram_key_edit.text().strip())

    def _on_ai_polish_toggled(self, value: bool):
        self._sync_model_helper_rows()
        self.setting_changed.emit("ai_polish", value)

    def _on_voice_commands_toggled(self, value: bool):
        self._sync_streaming_controls()
        self.setting_changed.emit("voice_commands", value)

    def _on_gboard_live_toggled(self, value: bool):
        self._sync_streaming_controls()
        self.setting_changed.emit("gboard_live_typing", value)

    def _on_streaming_chunks_toggled(self, value: bool):
        self._sync_streaming_controls()
        self.setting_changed.emit("streaming_chunks", value)

    def _on_preview_before_paste_toggled(self, value: bool):
        self._sync_streaming_controls()
        self.setting_changed.emit("preview_before_paste", value)

    def _on_auto_stop_toggled(self, value: bool):
        self._sync_streaming_controls()
        self.setting_changed.emit("auto_stop_silence", value)

    def _on_auto_stop_slider_changed(self, value: int):
        seconds = round(value / 10.0, 1)
        self.auto_stop_value_label.setText(f"{seconds:.1f} s")
        self._queue_slider_setting("auto_stop_seconds", seconds)

    def _sync_streaming_controls(self):
        no_confirm = not self.preview_check.isChecked()
        self.gboard_live_typing_check.setEnabled(no_confirm)
        gboard_active = self.gboard_live_typing_check.isChecked() and no_confirm
        self.streaming_chunks_check.setEnabled(not gboard_active)
        can_live_insert = (not gboard_active) and self.streaming_chunks_check.isChecked() and no_confirm
        self.live_insert_check.setEnabled(can_live_insert)
        self.auto_stop_slider.setEnabled(self.auto_stop_check.isChecked())
        self.voice_send_check.setEnabled(self.voice_commands_check.isChecked())

    def _load_settings(self, settings):
        self._slider_timer.stop()
        self._pending_slider_settings.clear()
        controls = (self.mic_combo, self.model_combo, self.groq_key_edit, self.deepgram_key_edit,
                    self.gain_slider, self.gate_slider, self.gboard_live_typing_check,
                    self.ai_polish_check, self.voice_commands_check, self.voice_send_check,
                    self.sound_cues_check, self.duck_audio_check,
                    self.streaming_chunks_check, self.live_insert_check,
                    self.auto_stop_check, self.auto_stop_slider, self.preview_check, self.live_preview_check,
                    self.pill_preview_check, self.history_enabled, self.encrypt_check,
                    self.autostart_check, self.fast_updates_check, self.retention_combo,
                    self.channel_combo, self.pill_duration_slider)
        old_states = [(control, control.blockSignals(True)) for control in controls]
        try:
            self._set_mode_buttons(settings.get("mode", "push_to_talk"))
            self._set_language_buttons(settings.get("language", "pl"))
            self._set_format_buttons(settings.get("format_mode", "plain"))
            self._fill_devices(settings.get("microphone"))
            selected_model = settings.get("model", "tiny")
            self.model_combo.setCurrentIndex(max(0, self.model_combo.findData(selected_model)))
            self.groq_key_edit.setText(str(settings.get("groq_api_key", "")))
            self.deepgram_key_edit.setText(str(settings.get("deepgram_api_key", "")))
            self.gain_slider.setValue(int(float(settings.get("mic_gain", 1.0)) * 100))
            self.gate_slider.setValue(int(float(settings.get("noise_gate", 0.002)) * 1000))
            self.gboard_live_typing_check.setChecked(settings.get("gboard_live_typing", True))
            self.ai_polish_check.setChecked(settings.get("ai_polish", False))
            self.voice_commands_check.setChecked(settings.get("voice_commands", True))
            self.voice_send_check.setChecked(settings.get("voice_send_command", False))
            self.sound_cues_check.setChecked(settings.get("sound_cues", True))
            self.duck_audio_check.setChecked(settings.get("duck_audio", False))
            self.streaming_chunks_check.setChecked(settings.get("streaming_chunks", True))
            self.live_insert_check.setChecked(settings.get("live_insert", False))
            self.auto_stop_check.setChecked(settings.get("auto_stop_silence", False))
            auto_stop_seconds = float(settings.get("auto_stop_seconds", 1.6))
            self.auto_stop_slider.setValue(int(round(auto_stop_seconds * 10)))
            self.auto_stop_value_label.setText(f"{auto_stop_seconds:.1f} s")
            self.preview_check.setChecked(settings.get("preview_before_paste", False))
            self.live_preview_check.setChecked(settings.get("live_preview", False))
            self.pill_preview_check.setChecked(settings.get("pill_preview", False))
            self.pill_duration_slider.setValue(int(float(settings.get("pill_duration", 1.1)) * 10))
            self.history_enabled.setChecked(settings.get("history_enabled", True))
            self.encrypt_check.setChecked(settings.get("encrypt_history", False))
            self.autostart_check.setChecked(settings.get("autostart", False))
            self.fast_updates_check.setChecked(settings.get("fast_code_updates", True))
            self.retention_combo.setCurrentIndex(max(0, self.retention_combo.findData(settings.get("history_retention_days", 30))))
            self.channel_combo.setCurrentIndex(max(0, self.channel_combo.findData(settings.get("release_channel", "preview"))))
            self.hotkey_button.setText(GlobalHotkeyLabel(settings.get("hotkey", "f9")))
            self.edit_hotkey_button.setText(GlobalHotkeyLabel(settings.get("ai_edit_hotkey", "f10")))
            self._sync_model_helper_rows(selected_model)
            self._sync_streaming_controls()
            self.set_stats(settings.get("stats", {}))
        finally:
            for control, old_state in old_states:
                control.blockSignals(old_state)
        self._refresh_phrases()

    def _fill_devices(self, selected):
        self.mic_combo.blockSignals(True)
        self.mic_combo.clear()
        self.mic_combo.addItem("Domyślny (systemowy)", None)
        for name, _idx in self.devices:
            self.mic_combo.addItem(name, name)
        idx = self.mic_combo.findData(selected)
        self.mic_combo.setCurrentIndex(max(0, idx))
        self.mic_combo.blockSignals(False)

    def refresh_devices(self, devices, selected=None):
        self.devices = devices
        self._fill_devices(selected)

    def _set_mode(self, mode):
        self._set_mode_buttons(mode)
        self.setting_changed.emit("mode", mode)

    def _set_mode_buttons(self, mode):
        self.ptt_button.setChecked(mode != "toggle")
        self.toggle_button.setChecked(mode == "toggle")

    def _set_language(self, language):
        self._set_language_buttons(language)
        self.setting_changed.emit("language", language)

    def _set_language_buttons(self, language):
        for code, button in self.language_buttons.items():
            button.setChecked(code == language)

    def _set_format(self, mode):
        self._set_format_buttons(mode)
        self.setting_changed.emit("format_mode", mode)

    def _set_format_buttons(self, mode):
        for key, button in self.format_buttons.items():
            button.setChecked(key == mode)

    def _toggle_mic_test(self):
        self._test_on = not self._test_on
        self.test_mic_button.setText("■" if self._test_on else "◉")
        self.test_mic_button.setToolTip("Zatrzymaj test mikrofonu" if self._test_on else "Rozpocznij test mikrofonu")
        self.microphone_test_requested.emit(self._test_on)

    def set_mic_test_active(self, active):
        self._test_on = active
        self.test_mic_button.setText("■" if active else "◉")
        self.mic_meter.setValue(0)

    def set_mic_level(self, level):
        self.mic_meter.setValue(int(max(0.0, min(1.0, level)) * 100))

    def _add_phrase(self):
        source, target = self.from_edit.text().strip(), self.to_edit.text().strip()
        if source and target:
            self.dictionary_added.emit(source, target)
            self.from_edit.clear()
            self.to_edit.clear()

    def set_phrases(self, dictionary: dict, replacements: dict):
        self.settings["dictionary"] = dict(dictionary)
        self.settings["replacements"] = dict(replacements)
        self._refresh_phrases()

    def _refresh_phrases(self):
        if not hasattr(self, "phrase_rows"):
            return
        while self.phrase_rows.count():
            item = self.phrase_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        mapping = dict(self.settings.get("dictionary", {}))
        mapping.update(self.settings.get("replacements", {}))
        for source, target in mapping.items():
            row = QFrame()
            row.setObjectName("card")
            line = QHBoxLayout(row)
            line.setContentsMargins(8, 4, 4, 4)
            label = QLabel(f"{source}  →  {target}")
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            remove = icon_button("×", "Usuń zamianę")
            remove.clicked.connect(lambda checked=False, value=source: self.dictionary_removed.emit(value))
            line.addWidget(label, 1)
            line.addWidget(remove)
            self.phrase_rows.addWidget(row)
        self.phrase_rows.addStretch()

    def set_history(self, history):
        self._history = history or []
        if not hasattr(self, "history_rows"):
            return
        while self.history_rows.count():
            item = self.history_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for index, entry in enumerate(self._history[:20]):
            text = entry.get("text", "") if isinstance(entry, dict) else str(entry)
            row = QFrame()
            row.setObjectName("card")
            line = QHBoxLayout(row)
            line.setContentsMargins(8, 5, 4, 5)
            label = QLabel(text)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            copy = icon_button("⧉", "Kopiuj")
            copy.clicked.connect(lambda checked=False, value=text: self.copy_requested.emit(value))
            delete = icon_button("×", "Usuń wpis")
            delete.clicked.connect(lambda checked=False, value=index: self.delete_history_requested.emit(value))
            line.addWidget(label, 1)
            line.addWidget(copy)
            line.addWidget(delete)
            row.setProperty("filter_text", text.casefold())
            self.history_rows.addWidget(row)
        if not self._history:
            empty = QLabel("◷")
            empty.setToolTip("Historia jest pusta")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(f"color:{MUTED}; font-size:32px; padding:25px")
            self.history_rows.addWidget(empty)
        self.history_rows.addStretch()
        self._filter_history(self.history_search.text())

    def _filter_history(self, query):
        query = query.casefold()
        for i in range(self.history_rows.count()):
            widget = self.history_rows.itemAt(i).widget()
            if widget and widget.property("filter_text") is not None:
                widget.setVisible(query in widget.property("filter_text"))

    def set_hotkey(self, name):
        self.hotkey_button.setText(GlobalHotkeyLabel(name))

    def set_edit_hotkey(self, name):
        self.edit_hotkey_button.setText(GlobalHotkeyLabel(name))

    def set_capture_hint(self):
        self.hotkey_button.setText("…")

    def set_edit_capture_hint(self):
        self.edit_hotkey_button.setText("…")

    def set_stats(self, stats: dict):
        if not hasattr(self, "stats_summary_label"):
            return
        clean = sanitize_stats(stats)
        self.stats_summary_label.setText(
            f"Dyktowania: {clean['total_dictations']} · Słowa: {clean['total_words']} · "
            f"Zaoszczędzony czas: {format_saved_time(clean['saved_seconds'])}"
        )
        self.stats_latency_label.setText(format_model_latency_summary(clean))

    def set_model_status(self, ready, error=False, detail: str = ""):
        self._model_ready = ready
        self.status_button.setText("●" if ready else ("!" if error else "◌"))
        self.status_button.setToolTip("Model gotowy" if ready else ("Błąd modelu — kliknij, aby ponowić" if error else "Ładowanie modelu w tle"))
        if hasattr(self, "model_progress"):
            self.model_progress.setVisible((not ready) and (not error))
        if hasattr(self, "model_status_label"):
            if ready:
                suffix = f" · {detail}" if detail else ""
                self.model_status_label.setText(f"✓  Model gotowy{suffix}")
            elif error:
                self.model_status_label.setText("!  Model nie jest gotowy — kliknij kółko u góry, aby ponowić ładowanie")
            else:
                self.model_status_label.setText("◌  Pobieranie lub ładowanie modelu… poczekaj przed dyktowaniem")

    def set_update_available(self, available):
        self.update_button.setText("⬆  Aktualizacja dostępna" if available else "⬆  Sprawdź aktualizacje")

    def set_update_busy(self, busy: bool, status_text: str | None = None):
        self.update_button.setEnabled(not busy)
        if hasattr(self, "full_update_button"):
            self.full_update_button.setEnabled(not busy)
        if status_text is not None:
            self.update_status_label.setText(status_text)

    def set_update_status(self, status_text: str):
        self.update_status_label.setText(status_text)

    def set_undo_available(self, available):
        self._undo_enabled = available
        self.undo_button.setEnabled(available)

    def set_profile_status(self, app_name: str, active: bool):
        self.profile_label.setText(f"Profil: {app_name}" if active else f"Profil global · {app_name}")
        self.profile_save_button.setEnabled(bool(app_name))
        self.profile_delete_button.setEnabled(active)


def GlobalHotkeyLabel(name: str) -> str:
    return format_hotkey_label(name)
