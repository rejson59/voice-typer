"""Modern, minimalist commercial desktop UI for VoiceTyper (Windows 10/11)."""
from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .hotkeys import format_hotkey_label
from .icons import app_icon, vector_icon
from .stats import format_model_latency_summary, format_saved_time, sanitize_stats
from .theme import DARK_PALETTE, ThemePalette, build_app_stylesheet, build_qpalette, get_palette
from .updater import DEFAULT_UPDATE_SOURCE_URL
from .window_chrome import (
    CustomTitleBar,
    FramelessChromeHelper,
    ToggleSwitch,
    available_screen_rects,
    clamp_window_rect,
)


def tray_icon() -> QIcon:
    return app_icon(64)


def _group_panel(title: str = "") -> tuple[QVBoxLayout, QFrame, QVBoxLayout]:
    """Create a calm, thin-bordered settings section with an uppercase muted heading."""
    wrapper = QVBoxLayout()
    wrapper.setContentsMargins(0, 0, 0, 0)
    wrapper.setSpacing(6)
    if title:
        heading = QLabel(title.upper())
        heading.setObjectName("groupHeading")
        wrapper.addWidget(heading)
    frame = QFrame()
    frame.setObjectName("groupPanel")
    inner = QVBoxLayout(frame)
    inner.setContentsMargins(16, 12, 16, 12)
    inner.setSpacing(10)
    wrapper.addWidget(frame)
    return wrapper, frame, inner


def _divider() -> QFrame:
    line = QFrame()
    line.setObjectName("rowDivider")
    line.setFrameShape(QFrame.Shape.HLine)
    return line


def _setting_row(
    title: str,
    control: QWidget,
    description: str = "",
) -> QHBoxLayout:
    """Create an aligned setting row with title, optional concise description, and right-aligned control."""
    row = QHBoxLayout()
    row.setContentsMargins(0, 2, 0, 2)
    row.setSpacing(14)
    text_col = QVBoxLayout()
    text_col.setContentsMargins(0, 0, 0, 0)
    text_col.setSpacing(1)
    title_label = QLabel(title)
    title_label.setObjectName("rowTitle")
    text_col.addWidget(title_label)
    if description:
        desc_label = QLabel(description)
        desc_label.setObjectName("rowDesc")
        desc_label.setWordWrap(True)
        text_col.addWidget(desc_label)
    row.addLayout(text_col, 1)
    row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
    return row


class Pill(QWidget):
    """Non-activating floating dictation capsule matched to the active light/dark theme."""

    moved = Signal(int, int)

    def __init__(self, initial_position=None, palette: ThemePalette = DARK_PALETTE):
        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint
        )
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(236, 48)
        self._palette = palette
        self.state, self.level, self.phase = "idle", 0.0, 0.0
        self.silence_progress = 0.0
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

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.update()

    def _tick(self):
        self.phase += 0.18
        self.update()

    def set_state(self, state: str, level: float = 0.0):
        self.state, self.level = state, max(0.0, min(1.0, level))
        if state != "listening":
            self.silence_progress = 0.0
        self.update()

    def set_level(self, level: float):
        self.level = max(0.0, min(1.0, level))
        self.update()

    def set_silence_progress(self, ratio: float):
        clamped = max(0.0, min(1.0, float(ratio)))
        if abs(clamped - self.silence_progress) >= 0.01 or clamped in (0.0, 1.0):
            self.silence_progress = clamped
            self.update()

    def set_preview_text(self, text: str):
        self.preview_text = text.strip()
        self.update()

    @staticmethod
    def _clamp_position(position, area, width, height):
        max_x = max(area.left(), area.right() - width + 1)
        max_y = max(area.top(), area.bottom() - height + 1)
        return QPoint(
            max(area.left(), min(position.x(), max_x)),
            max(area.top(), min(position.y(), max_y)),
        )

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
                self._rest_position = QPoint(area.center().x() - self.width() // 2, area.bottom() - 96)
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
        self.move(target.x(), target.y() + 18)
        self.setWindowOpacity(0.0)
        if not self._timer.isActive():
            self._timer.start()
        self.show()
        self.raise_()
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(190)
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(target)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.start()
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(160)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()

    def dismiss(self):
        if not self.isVisible() or self._dismissing:
            return
        self._dismissing = True
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(150)
        self._anim.setStartValue(self.pos())
        self._anim.setEndValue(QPoint(self.x(), self.y() + 14))
        self._anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._anim.start()
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(150)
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

    def paintEvent(self, _event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            pal = self._palette
            bg = QColor(pal.pill_bg)
            bg.setAlpha(246)
            border = QColor(pal.pill_border)
            accent = QColor(pal.pill_wave)
            p.setBrush(bg)
            p.setPen(QPen(border, 1.0))
            radius = (self.height() - 2) / 2.0
            p.drawRoundedRect(QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0), radius, radius)

            cx, cy = 26.0, self.height() / 2.0
            if self.state == "processing":
                p.setPen(QPen(accent, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawArc(QRectF(cx - 8, cy - 8, 16, 16), int(self.phase * 45) * 16, 240 * 16)
            elif self.state == "done":
                p.setPen(QPen(QColor(pal.success), 2.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(int(cx - 6), int(cy), int(cx - 1), int(cy + 5))
                p.drawLine(int(cx - 1), int(cy + 5), int(cx + 7), int(cy - 5))
            elif self.state == "error":
                err = QColor(pal.danger)
                p.setPen(QPen(err, 2.0))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QRectF(cx - 9, cy - 9, 18, 18))
                p.setFont(QFont(p.font().family(), 11, QFont.Weight.Bold))
                p.drawText(QRectF(cx - 6, cy - 8, 12, 16), Qt.AlignmentFlag.AlignCenter, "!")
            else:
                # Minimal geometric microphone glyph + calm 5-bar waveform
                p.setPen(QPen(accent, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(QRectF(cx - 3.5, cy - 9, 7, 13), 3.5, 3.5)
                p.drawArc(QRectF(cx - 7.5, cy - 2.5, 15, 13), 180 * 16, 180 * 16)
                p.drawLine(int(cx), int(cy + 10.5), int(cx), int(cy + 13.5))
                p.drawLine(int(cx - 4), int(cy + 13.5), int(cx + 4), int(cy + 13.5))
                for i in range(5):
                    bar_h = 2.0 + (self.level * 9.5 + abs(math.sin(self.phase + i * 0.85)) * 2.4)
                    bar_col = QColor(accent)
                    bar_col.setAlpha(135 + i * 24)
                    p.setPen(QPen(bar_col, 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    bx = 62 + i * 8
                    p.drawLine(bx, int(cy - bar_h), bx, int(cy + bar_h))

                if self.silence_progress > 0.02:
                    track_x = 24.0
                    track_w = float(self.width()) - 48.0
                    track_y = float(self.height()) - 4.5
                    track_bg = QColor(pal.pill_border)
                    track_bg.setAlpha(120)
                    p.setPen(QPen(track_bg, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    p.drawLine(QPointF(track_x, track_y), QPointF(track_x + track_w, track_y))
                    prog_col = QColor(accent)
                    prog_col.setAlpha(185)
                    p.setPen(QPen(prog_col, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    p.drawLine(
                        QPointF(track_x, track_y),
                        QPointF(track_x + track_w * self.silence_progress, track_y),
                    )

            if self.preview_text:
                p.setPen(QColor(pal.pill_text))
                font = QFont(p.font())
                font.setPointSize(9)
                p.setFont(font)
                rect = QRectF(110, 6, self.width() - 124, self.height() - 12)
                elide = Qt.TextElideMode.ElideLeft if self.state == "listening" else Qt.TextElideMode.ElideRight
                snippet = QFontMetrics(font).elidedText(self.preview_text, elide, int(rect.width()))
                p.drawText(rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, snippet)
            elif self.state == "processing":
                p.setPen(QColor(pal.text_muted))
                font = QFont(p.font())
                font.setPointSize(9)
                p.setFont(font)
                p.drawText(QRectF(52, 6, self.width() - 64, self.height() - 12), Qt.AlignmentFlag.AlignVCenter, "Przetwarzam…")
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
    """Minimal frameless preview dialog before pasting dictated text."""

    accepted_text = Signal(str)

    def __init__(self, text: str, parent=None, palette: ThemePalette | None = None):
        super().__init__(parent)
        self._palette = palette or (getattr(parent, "_palette", None) if parent else None) or DARK_PALETTE
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle("VoiceTyper — Podgląd")
        self.setWindowIcon(tray_icon())
        self.setMinimumSize(460, 240)
        self.resize(520, 270)
        self.setAutoFillBackground(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._shell = QWidget()
        self._shell.setObjectName("chromeShell")
        shell_layout = QVBoxLayout(self._shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        self.title_bar = CustomTitleBar(
            self,
            "Podgląd tekstu",
            show_minimize=False,
            show_maximize=False,
            on_close=self.reject,
        )
        shell_layout.addWidget(self.title_bar)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        self.editor = QPlainTextEdit(text)
        self.editor.setStyleSheet("font-size: 13.5px; padding: 10px;")
        layout.addWidget(self.editor, 1)

        buttons = QHBoxLayout()
        hint = QLabel("Ctrl+Enter wkleja · Esc anuluje")
        hint.setObjectName("hint")
        buttons.addWidget(hint)
        buttons.addStretch()
        self.cancel_button = QPushButton("Anuluj")
        self.cancel_button.clicked.connect(lambda _checked=False: self.reject())
        self.accept_button = QPushButton("Wklej tekst")
        self.accept_button.setObjectName("primaryButton")
        self.accept_button.clicked.connect(lambda _checked=False: self.accept_text())
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.accept_button)
        layout.addLayout(buttons)

        shell_layout.addWidget(body, 1)
        outer.addWidget(self._shell)

        self._chrome = FramelessChromeHelper(self, self.title_bar, resizable=True)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.accept_text)
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self.accept_text)
        QShortcut(QKeySequence("Escape"), self, activated=self.reject)

        self.apply_theme(self._palette)
        self.editor.setFocus()
        self.editor.selectAll()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.setPalette(build_qpalette(palette))
        self.setStyleSheet(build_app_stylesheet(palette))
        self.title_bar.apply_theme(palette)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._chrome.ensure_native_chrome(self._palette.is_dark)

    def nativeEvent(self, event_type, message):
        handled, result = self._chrome.handle_native_event(event_type, message)
        if handled:
            return True, result
        return super().nativeEvent(event_type, message)

    def accept_text(self):
        self.accepted_text.emit(self.editor.toPlainText().strip())
        self.accept()


class ModelBenchmarkDialog(QDialog):
    """Frameless themed dialog for comparing local STT model speed and WER."""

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

    def __init__(self, parent=None, palette: ThemePalette | None = None):
        super().__init__(parent)
        self._palette = palette or (getattr(parent, "_palette", None) if parent else None) or DARK_PALETTE
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle("VoiceTyper — Porównanie modeli")
        self.setWindowIcon(tray_icon())
        self.setMinimumSize(600, 620)
        self.resize(680, 740)
        self.setAutoFillBackground(True)
        self._audio_seconds = 0.0
        self._running = False
        self._results = []
        self._hardware = ""
        self._restore_error = ""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._shell = QWidget()
        self._shell.setObjectName("chromeShell")
        shell_layout = QVBoxLayout(self._shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        self.title_bar = CustomTitleBar(
            self,
            "Porównanie lokalnych modeli",
            show_minimize=False,
            show_maximize=True,
            on_close=self.reject,
        )
        shell_layout.addWidget(self.title_bar)

        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(14)

        header = QLabel("Benchmark szybkości i dokładności")
        header.setObjectName("pageTitle")
        root.addWidget(header)
        note = QLabel(
            "Nagraj próbkę raz — każdy model rozpozna dokładnie to samo audio w RAM-ie. "
            "Porównujemy czas rozpoznania i WER (odsetek błędnych słów)."
        )
        note.setWordWrap(True)
        note.setObjectName("pageSubtitle")
        root.addWidget(note)

        ref_wrap, _ref_frame, ref_box = _group_panel("Tekst wzorcowy")
        self.reference_edit = QPlainTextEdit(self.REFERENCE_TEXT)
        self.reference_edit.setMinimumHeight(96)
        self.reference_edit.setMaximumHeight(120)
        ref_box.addWidget(self.reference_edit)
        root.addLayout(ref_wrap)

        mod_wrap, _mod_frame, mod_box = _group_panel("Modele i próbka audio")
        models_grid = QGridLayout()
        models_grid.setHorizontalSpacing(14)
        models_grid.setVerticalSpacing(6)
        self.model_checks = {}
        model_options = (
            ("parakeet-v3", "Parakeet v3 (ONNX)"),
            ("tiny", "Whisper Tiny"),
            ("base", "Whisper Base"),
            ("small", "Whisper Small"),
            ("large-v3-turbo", "Whisper Large Turbo"),
        )
        for idx, (name, label) in enumerate(model_options):
            check = QCheckBox(label)
            check.setChecked(name in ("parakeet-v3", "tiny", "small"))
            check.toggled.connect(self._update_run_enabled)
            self.model_checks[name] = check
            models_grid.addWidget(check, idx // 3, idx % 3)
        mod_box.addLayout(models_grid)
        mod_box.addWidget(_divider())
        capture = QHBoxLayout()
        capture.setSpacing(8)
        self.record_button = QPushButton("Nagraj próbkę")
        self.record_button.clicked.connect(lambda _checked=False: self.start_recording_requested.emit())
        self.stop_button = QPushButton("Zakończ nagranie")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(lambda _checked=False: self.stop_recording_requested.emit())
        self.audio_status = QLabel("Brak nagrania")
        self.audio_status.setObjectName("hint")
        capture.addWidget(self.record_button)
        capture.addWidget(self.stop_button)
        capture.addWidget(self.audio_status, 1)
        mod_box.addLayout(capture)
        root.addLayout(mod_wrap)

        self.status_label = QLabel("Wybierz modele, nagraj próbkę i uruchom porównanie.")
        self.status_label.setObjectName("hint")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        self.results_edit = QPlainTextEdit()
        self.results_edit.setReadOnly(True)
        self.results_edit.setPlaceholderText("Wyniki czasu i dokładności pojawią się tutaj.")
        root.addWidget(self.results_edit, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.include_transcripts = QCheckBox("Dołącz transkrypcje do raportu")
        self.include_transcripts.toggled.connect(self._render_results)
        self.copy_report_button = QPushButton("Kopiuj raport")
        self.copy_report_button.setEnabled(False)
        self.copy_report_button.clicked.connect(self._copy_report)
        self.run_button = QPushButton("Porównaj modele")
        self.run_button.setObjectName("primaryButton")
        self.run_button.setEnabled(False)
        self.run_button.clicked.connect(self._run)
        close_button = QPushButton("Zamknij")
        close_button.clicked.connect(self.reject)
        actions.addWidget(self.include_transcripts, 1)
        actions.addWidget(self.copy_report_button)
        actions.addWidget(self.run_button)
        actions.addWidget(close_button)
        root.addLayout(actions)

        shell_layout.addWidget(body, 1)
        outer.addWidget(self._shell)

        self._chrome = FramelessChromeHelper(self, self.title_bar, resizable=True)
        QShortcut(QKeySequence("Escape"), self, activated=self.reject)
        self.apply_theme(self._palette)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.setPalette(build_qpalette(palette))
        self.setStyleSheet(build_app_stylesheet(palette))
        self.title_bar.apply_theme(palette)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._chrome.ensure_native_chrome(self._palette.is_dark)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.title_bar.sync_maximize_icon()

    def nativeEvent(self, event_type, message):
        handled, result = self._chrome.handle_native_event(event_type, message)
        if handled:
            return True, result
        return super().nativeEvent(event_type, message)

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
            self._results,
            self._audio_seconds,
            self._hardware,
            include_transcripts=self.include_transcripts.isChecked(),
            restore_error=self._restore_error,
        )
        self.results_edit.setPlainText(report)
        self.status_label.setText("Test zakończony. Mniejszy czas i niższy WER są lepsze.")

    def _copy_report(self):
        QApplication.clipboard().setText(self.results_edit.toPlainText())
        self.status_label.setText("Raport skopiowany (bez nagrania audio).")

    def _run(self):
        reference = self.reference_edit.toPlainText().strip()
        models = self.selected_models()
        if not self._audio_seconds or not reference or not models:
            self.status_label.setText("Dodaj wzorzec, wybierz modele i nagraj próbkę.")
            return
        self.run_button.setEnabled(False)
        self.run_requested.emit(reference, models)


class SettingsWindow(QDialog):
    """Main VoiceTyper desktop window with custom Windows chrome, sidebar navigation, and live theming."""

    hotkey_requested = Signal()
    setting_changed = Signal(str, object)
    microphone_test_requested = Signal(bool)
    calibrate_mic_requested = Signal()
    retranscribe_last_requested = Signal()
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
    snippet_added = Signal(str, str)
    snippet_removed = Signal(str)
    sample_snippets_requested = Signal()
    ai_discover_models_requested = Signal()
    file_transcribe_requested = Signal()
    onboarding_requested = Signal()
    diagnostics_requested = Signal()
    open_log_requested = Signal()
    open_log_folder_requested = Signal()
    updates_requested = Signal()
    full_update_requested = Signal()
    reset_requested = Signal()
    profile_save_requested = Signal()
    profile_delete_requested = Signal()
    retry_model_requested = Signal()
    benchmark_requested = Signal()
    window_geometry_changed = Signal(object)
    quit_requested = Signal()
    closed = Signal()

    def __init__(
        self,
        settings: dict,
        history: list[dict],
        devices: list[tuple[str, int]],
        parent=None,
        palette: ThemePalette | None = None,
    ):
        super().__init__(parent)
        self.settings = settings
        self.devices = devices
        self._palette = palette or get_palette(settings.get("theme", "system"))
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowSystemMenuHint
        )
        self.setWindowTitle("VoiceTyper")
        self.setWindowIcon(tray_icon())
        self.setMinimumSize(700, 520)
        self.setAutoFillBackground(True)

        self._history = history
        self._test_on = False
        self._model_ready = False
        self._model_error = False
        self._undo_enabled = False
        self._toggles: list[ToggleSwitch] = []
        self._themed_buttons: list[tuple[QToolButton | QPushButton, str, int]] = []
        self._nav_items: list[tuple[QPushButton, str]] = []
        self._normal_geometry: tuple[int, int, int, int] | None = None
        self._restoring_geometry = False
        self._quitting = False
        self._pending_slider_settings: dict[str, object] = {}

        self._slider_timer = QTimer(self)
        self._slider_timer.setSingleShot(True)
        self._slider_timer.setInterval(180)
        self._slider_timer.timeout.connect(self._flush_slider_settings)

        self._geometry_timer = QTimer(self)
        self._geometry_timer.setSingleShot(True)
        self._geometry_timer.setInterval(300)
        self._geometry_timer.timeout.connect(self._emit_geometry)

        # Root frameless shell
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._shell = QWidget()
        self._shell.setObjectName("chromeShell")
        shell_layout = QVBoxLayout(self._shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        self.title_bar = CustomTitleBar(
            self,
            "VoiceTyper",
            show_minimize=True,
            show_maximize=True,
            show_status=True,
            show_undo=True,
            on_close=self._handle_close_action,
            on_minimize=self._handle_minimize_action,
        )
        assert self.title_bar.status_button is not None
        assert self.title_bar.undo_button is not None
        self.status_button = self.title_bar.status_button
        self.status_button.clicked.connect(lambda _checked=False: self.retry_model_requested.emit())
        self.undo_button = self.title_bar.undo_button
        self.undo_button.clicked.connect(lambda _checked=False: self.undo_requested.emit())
        shell_layout.addWidget(self.title_bar)

        # Two-column workspace: left sidebar + right content area
        workspace = QHBoxLayout()
        workspace.setContentsMargins(0, 0, 0, 0)
        workspace.setSpacing(0)

        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(198)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(10, 14, 10, 12)
        sb_layout.setSpacing(3)

        pages = (
            ("mic", "Ogólne", "Skróty, język i mikrofon (Ctrl+1)"),
            ("sparkles", "Mowa i AI", "Model, pisanie na żywo i korekta AI (Ctrl+2)"),
            ("history", "Historia", "Statystyki i historia dyktowań (Ctrl+3)"),
            ("book", "Słownik", "Własne zamiany i skróty słowne (Ctrl+4)"),
            ("sliders", "System", "Wygląd, zasobnik, aktualizacje i logi (Ctrl+5)"),
        )
        self.nav_buttons: list[QPushButton] = []
        for idx, (icon_name, label, tip) in enumerate(pages):
            btn = QPushButton(f"  {label}")
            btn.setObjectName("navButton")
            btn.setToolTip(tip)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(36)
            btn.setIconSize(QSize(16, 16))
            btn.clicked.connect(lambda _checked=False, page=idx: self._show_page(page))
            self.nav_buttons.append(btn)
            self._nav_items.append((btn, icon_name))
            sb_layout.addWidget(btn)
        self.nav_buttons[0].setChecked(True)

        sb_layout.addStretch(1)

        footer = QHBoxLayout()
        footer.setContentsMargins(6, 4, 2, 0)
        footer.setSpacing(6)
        self.sidebar_version_label = QLabel("v1.0.0")
        self.sidebar_version_label.setObjectName("sidebarMeta")
        footer.addWidget(self.sidebar_version_label, 1)
        self.quick_theme_button = QToolButton()
        self.quick_theme_button.setObjectName("ghostButton")
        self.quick_theme_button.setToolTip("Przełącz motyw: Systemowy / Ciemny / Jasny")
        self.quick_theme_button.setFixedSize(28, 28)
        self.quick_theme_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quick_theme_button.clicked.connect(self._cycle_theme)
        footer.addWidget(self.quick_theme_button)
        sb_layout.addLayout(footer)

        workspace.addWidget(sidebar)

        # Right content container (optional inline status banner + stacked pages)
        content_col = QVBoxLayout()
        content_col.setContentsMargins(0, 0, 0, 0)
        content_col.setSpacing(0)

        self.banner_frame = QFrame()
        self.banner_frame.setObjectName("statusBanner")
        self.banner_frame.setVisible(False)
        banner_layout = QHBoxLayout(self.banner_frame)
        banner_layout.setContentsMargins(14, 8, 10, 8)
        banner_layout.setSpacing(10)
        self.banner_label = QLabel("")
        self.banner_label.setTextFormat(Qt.TextFormat.PlainText)
        self.banner_label.setWordWrap(True)
        banner_layout.addWidget(self.banner_label, 1)
        self.banner_close_btn = QToolButton()
        self.banner_close_btn.setObjectName("ghostButton")
        self.banner_close_btn.setFixedSize(24, 24)
        self.banner_close_btn.setToolTip("Zamknij komunikat")
        self.banner_close_btn.clicked.connect(lambda _checked=False: self.banner_frame.setVisible(False))
        self._themed_buttons.append((self.banner_close_btn, "x", 12))
        banner_layout.addWidget(self.banner_close_btn)

        banner_holder = QWidget()
        bh_layout = QVBoxLayout(banner_holder)
        bh_layout.setContentsMargins(24, 12, 24, 0)
        bh_layout.setSpacing(0)
        bh_layout.addWidget(self.banner_frame)
        self._banner_holder = banner_holder
        self._banner_holder.setVisible(False)
        content_col.addWidget(self._banner_holder)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._general_page())
        self.stack.addWidget(self._speech_ai_page())
        self.stack.addWidget(self._history_page())
        self.stack.addWidget(self._dictionary_page())
        self.stack.addWidget(self._system_page())
        content_col.addWidget(self.stack, 1)

        workspace.addLayout(content_col, 1)
        shell_layout.addLayout(workspace, 1)
        outer.addWidget(self._shell)

        self._chrome = FramelessChromeHelper(self, self.title_bar, resizable=True)
        self._setup_shortcuts()
        self.set_history(history)
        self._load_settings(settings)
        self.apply_theme(self._palette)
        self.restore_window_geometry(settings.get("window_geometry"))

    def _make_toggle(self) -> ToggleSwitch:
        toggle = ToggleSwitch()
        toggle.apply_theme(self._palette)
        self._toggles.append(toggle)
        return toggle

    def _make_icon_tool(self, icon_name: str, tooltip: str, size: int = 15, fixed: int = 32) -> QToolButton:
        btn = QToolButton()
        btn.setToolTip(tooltip)
        btn.setAccessibleName(tooltip)
        btn.setFixedSize(fixed, fixed)
        btn.setIconSize(QSize(size, size))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._themed_buttons.append((btn, icon_name, size))
        return btn

    def _setup_shortcuts(self) -> None:
        for idx in range(5):
            QShortcut(QKeySequence(f"Ctrl+{idx + 1}"), self, activated=lambda page=idx: self._show_page(page))
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_history_search)
        QShortcut(QKeySequence("Ctrl+R"), self, activated=self.refresh_devices_requested.emit)
        QShortcut(QKeySequence("F5"), self, activated=self.refresh_devices_requested.emit)
        QShortcut(QKeySequence("Ctrl+U"), self, activated=self.updates_requested.emit)
        QShortcut(QKeySequence("Ctrl+W"), self, activated=self._handle_close_action)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.quit_requested.emit)
        QShortcut(QKeySequence("Ctrl+Z"), self, activated=self._shortcut_undo)
        QShortcut(QKeySequence("Escape"), self, activated=self._handle_escape_key)

    def _focus_history_search(self) -> None:
        self._show_page(2)
        self.history_search.setFocus()
        self.history_search.selectAll()

    def _shortcut_undo(self) -> None:
        focused = QApplication.focusWidget()
        if isinstance(focused, (QLineEdit, QPlainTextEdit)):
            focused.undo()
            return
        if self._undo_enabled:
            self.undo_requested.emit()

    def _handle_escape_key(self) -> None:
        if self.stack.currentIndex() == 2 and self.history_search.text():
            self.history_search.clear()
            return
        self._handle_close_action()

    def select_tab(self, index: int) -> None:
        if 0 <= index < self.stack.count():
            self._show_page(index)

    def _show_page(self, index: int) -> None:
        for i, button in enumerate(self.nav_buttons):
            button.setChecked(i == index)
        self.stack.setCurrentIndex(index)
        self._refresh_nav_icons()

    def _scrollable_page(self, title: str, subtitle: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setStyleSheet("background: transparent;")

        body = QWidget()
        body.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(28, 22, 28, 28)
        layout.setSpacing(18)

        head = QVBoxLayout()
        head.setSpacing(3)
        lbl_title = QLabel(title)
        lbl_title.setObjectName("pageTitle")
        lbl_sub = QLabel(subtitle)
        lbl_sub.setObjectName("pageSubtitle")
        lbl_sub.setWordWrap(True)
        head.addWidget(lbl_title)
        head.addWidget(lbl_sub)
        layout.addLayout(head)

        scroll.setWidget(body)
        outer.addWidget(scroll)
        return page, layout

    # ------------------------------------------------------------------ Page 1: Ogólne
    def _general_page(self) -> QWidget:
        page, layout = self._scrollable_page(
            "Ogólne",
            "Skróty globalne, język rozpoznawania i konfiguracja mikrofonu.",
        )

        # Group 1: Shortcuts & Mode
        g1, _, box1 = _group_panel("Skróty i tryb dyktowania")

        hotkey_controls = QWidget()
        hc_layout = QHBoxLayout(hotkey_controls)
        hc_layout.setContentsMargins(0, 0, 0, 0)
        hc_layout.setSpacing(6)
        self.hotkey_button = QToolButton()
        self.hotkey_button.setObjectName("hotkeyBadge")
        self.hotkey_button.setText(GlobalHotkeyLabel(self.settings.get("hotkey", "f9")))
        self.hotkey_button.setToolTip("Kliknij, aby ustawić klawisz, kombinację (np. Alt+Space) lub boczny przycisk myszy")
        self.hotkey_button.setMinimumWidth(104)
        self.hotkey_button.setFixedHeight(32)
        self.hotkey_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hotkey_button.clicked.connect(lambda _checked=False: self.hotkey_requested.emit())
        hc_layout.addWidget(self.hotkey_button)
        box1.addLayout(_setting_row("Skrót dyktowania", hotkey_controls, "Obsługuje pojedyncze klawisze, kombinacje i przyciski myszy X1/X2."))
        box1.addWidget(_divider())

        mode_widget = QWidget()
        ml = QHBoxLayout(mode_widget)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(6)
        self.ptt_button = QPushButton("Przytrzymaj")
        self.ptt_button.setCheckable(True)
        self.ptt_button.setFixedHeight(30)
        self.ptt_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ptt_button.clicked.connect(lambda: self._set_mode("push_to_talk"))
        self.toggle_button = QPushButton("Przełącz")
        self.toggle_button.setCheckable(True)
        self.toggle_button.setFixedHeight(30)
        self.toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_button.clicked.connect(lambda: self._set_mode("toggle"))
        ml.addWidget(self.ptt_button)
        ml.addWidget(self.toggle_button)
        box1.addLayout(_setting_row("Tryb uruchamiania", mode_widget, "Push-to-Talk nagrywa podczas trzymania skrótu; Przełącz włącza i wyłącza kliknięciem."))
        box1.addWidget(_divider())

        edit_controls = QWidget()
        ec_layout = QHBoxLayout(edit_controls)
        ec_layout.setContentsMargins(0, 0, 0, 0)
        ec_layout.setSpacing(6)
        self.edit_hotkey_button = QToolButton()
        self.edit_hotkey_button.setObjectName("hotkeyBadge")
        self.edit_hotkey_button.setText(GlobalHotkeyLabel(self.settings.get("ai_edit_hotkey", "f10")))
        self.edit_hotkey_button.setToolTip("Zaznacz tekst, wciśnij skrót i wypowiedz polecenie edycji AI")
        self.edit_hotkey_button.setMinimumWidth(104)
        self.edit_hotkey_button.setFixedHeight(32)
        self.edit_hotkey_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_hotkey_button.clicked.connect(lambda _checked=False: self.edit_hotkey_requested.emit())
        self.clear_edit_hotkey_button = self._make_icon_tool("x", "Wyłącz skrót Edycji AI", size=13, fixed=32)
        self.clear_edit_hotkey_button.clicked.connect(lambda _checked=False: self.edit_hotkey_clear_requested.emit())
        ec_layout.addWidget(self.edit_hotkey_button)
        ec_layout.addWidget(self.clear_edit_hotkey_button)
        box1.addLayout(_setting_row("Edycja AI zaznaczenia", edit_controls, "Zaznacz tekst, przytrzymaj skrót i powiedz np. „skróć” lub „przetłumacz”."))
        box1.addWidget(_divider())

        lang_widget = QWidget()
        ll = QHBoxLayout(lang_widget)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        self.language_buttons: dict[str, QPushButton] = {}
        for code, title, tip in (("pl", "PL", "Polski"), ("en", "EN", "Angielski"), ("auto", "Auto", "Automatyczne wykrywanie")):
            btn = QPushButton(title)
            btn.setCheckable(True)
            btn.setToolTip(tip)
            btn.setFixedSize(56, 30)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, value=code: self._set_language(value))
            self.language_buttons[code] = btn
            ll.addWidget(btn)
        box1.addLayout(_setting_row("Język dyktowania", lang_widget, "Dla języka polskiego zalecamy stałe ustawienie PL."))
        layout.addLayout(g1)

        # Group 2: Microphone & Audio levels
        g2, _, box2 = _group_panel("Mikrofon i wejście audio")

        mic_controls = QWidget()
        mc_layout = QHBoxLayout(mic_controls)
        mc_layout.setContentsMargins(0, 0, 0, 0)
        mc_layout.setSpacing(6)
        self.mic_combo = QComboBox()
        self.mic_combo.setMinimumWidth(210)
        self.mic_combo.setMaximumWidth(280)
        self.mic_combo.currentIndexChanged.connect(lambda _i: self.setting_changed.emit("microphone", self.mic_combo.currentData()))
        self.refresh_mic_button = self._make_icon_tool("refresh", "Odśwież listę urządzeń (F5)", size=14, fixed=32)
        self.refresh_mic_button.clicked.connect(lambda _checked=False: self.refresh_devices_requested.emit())
        self.test_mic_button = QPushButton("Testuj")
        self.test_mic_button.setFixedHeight(32)
        self.test_mic_button.setIconSize(QSize(13, 13))
        self.test_mic_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_mic_button.clicked.connect(lambda _checked=False: self._toggle_mic_test())
        self.calibrate_mic_button = QPushButton("Kalibruj (3 s)")
        self.calibrate_mic_button.setFixedHeight(32)
        self.calibrate_mic_button.setToolTip(
            "Mierzy poziom szumu pokoju przez 3 sekundy ciszy i dobiera bezpieczną bramkę szumów."
        )
        self.calibrate_mic_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.calibrate_mic_button.clicked.connect(lambda _checked=False: self.calibrate_mic_requested.emit())
        mc_layout.addWidget(self.mic_combo)
        mc_layout.addWidget(self.refresh_mic_button)
        mc_layout.addWidget(self.test_mic_button)
        mc_layout.addWidget(self.calibrate_mic_button)
        box2.addLayout(_setting_row("Urządzenie wejściowe", mic_controls))

        self.mic_meter = QProgressBar()
        self.mic_meter.setRange(0, 100)
        self.mic_meter.setTextVisible(False)
        self.mic_meter.setFixedHeight(5)
        box2.addWidget(self.mic_meter)

        self._audio_diag_warning = False
        self.audio_diag_label = QLabel("Detektor mowy: gotowy")
        self.audio_diag_label.setObjectName("hint")
        self.audio_diag_label.setTextFormat(Qt.TextFormat.PlainText)
        self.audio_diag_label.setWordWrap(True)
        box2.addWidget(self.audio_diag_label)
        box2.addWidget(_divider())

        self.auto_gain_check = self._make_toggle()
        self.auto_gain_check.toggled.connect(lambda v: self.setting_changed.emit("auto_gain", v))
        box2.addLayout(_setting_row(
            "Automatyczny poziom głosu (AGC)",
            self.auto_gain_check,
            "Delikatnie wyrównuje cichszą mowę i chroni przed przesterowaniem bez podbijania szumu w ciszy.",
        ))
        box2.addWidget(_divider())

        gain_wrap = QWidget()
        gw = QHBoxLayout(gain_wrap)
        gw.setContentsMargins(0, 0, 0, 0)
        gw.setSpacing(10)
        self.gain_slider = QSlider(Qt.Orientation.Horizontal)
        self.gain_slider.setRange(50, 300)
        self.gain_slider.setFixedWidth(160)
        self.gain_value_label = QLabel("100%")
        self.gain_value_label.setObjectName("hint")
        self.gain_value_label.setFixedWidth(40)
        self.gain_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.gain_slider.valueChanged.connect(self._on_gain_changed)
        gw.addWidget(self.gain_slider)
        gw.addWidget(self.gain_value_label)
        box2.addLayout(_setting_row("Wzmocnienie mikrofonu", gain_wrap))
        box2.addWidget(_divider())

        gate_wrap = QWidget()
        gtw = QHBoxLayout(gate_wrap)
        gtw.setContentsMargins(0, 0, 0, 0)
        gtw.setSpacing(10)
        self.gate_slider = QSlider(Qt.Orientation.Horizontal)
        self.gate_slider.setRange(0, 80)
        self.gate_slider.setFixedWidth(160)
        self.gate_value_label = QLabel("0.002")
        self.gate_value_label.setObjectName("hint")
        self.gate_value_label.setFixedWidth(40)
        self.gate_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.gate_slider.valueChanged.connect(self._on_gate_changed)
        gtw.addWidget(self.gate_slider)
        gtw.addWidget(self.gate_value_label)
        box2.addLayout(_setting_row(
            "Bramka szumów",
            gate_wrap,
            "Miękki ekspander tłumi szum tła w ciszy bez ucinania cichych sylab i końcówek słów.",
        ))
        layout.addLayout(g2)

        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------ Page 2: Mowa i AI
    def _speech_ai_page(self) -> QWidget:
        page, layout = self._scrollable_page(
            "Mowa i AI",
            "Silnik rozpoznawania, pisanie na żywo, korekta AI i komendy głosowe.",
        )

        # Group 1: Model & API keys
        g1, _, box1 = _group_panel("Silnik rozpoznawania")

        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(265)
        self.model_combo.addItem("Parakeet v3 — polecany offline (PL/EN)", "parakeet-v3")
        self.model_combo.addItem("Deepgram Nova-3 — WebSocket (~150 ms)", "deepgram-nova3")
        self.model_combo.addItem("Groq Cloud — Whisper Large v3 Turbo", "groq-turbo")
        self.model_combo.addItem("Whisper Tiny — wbudowany (lekki)", "tiny")
        self.model_combo.addItem("Whisper Base — zrównoważony", "base")
        self.model_combo.addItem("Whisper Small — dokładniejszy", "small")
        self.model_combo.addItem("Whisper Large Turbo — najwyższa jakość", "large-v3-turbo")
        self.model_combo.currentIndexChanged.connect(self._on_model_combo_changed)
        box1.addLayout(_setting_row("Aktywny model", self.model_combo, "Parakeet v3 działa w 100% offline i jest 4–10× szybszy od Whispera na CPU."))

        self.model_progress = QProgressBar()
        self.model_progress.setRange(0, 0)
        self.model_progress.setTextVisible(False)
        self.model_progress.setFixedHeight(4)
        self.model_progress.setVisible(False)
        box1.addWidget(self.model_progress)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self.model_status_label = QLabel("Sprawdzam stan modelu…")
        self.model_status_label.setObjectName("hint")
        self.model_status_label.setWordWrap(True)
        status_row.addWidget(self.model_status_label, 1)
        self.quick_parakeet_button = QPushButton("Przełącz na Parakeet v3")
        self.quick_parakeet_button.setFixedHeight(28)
        self.quick_parakeet_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quick_parakeet_button.clicked.connect(self._switch_to_parakeet)
        self.quick_parakeet_button.setVisible(False)
        status_row.addWidget(self.quick_parakeet_button)
        box1.addLayout(status_row)

        self.groq_key_row = QWidget()
        gl = QHBoxLayout(self.groq_key_row)
        gl.setContentsMargins(0, 4, 0, 0)
        gl.setSpacing(8)
        self.groq_key_edit = QLineEdit()
        self.groq_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.groq_key_edit.setPlaceholderText("Klucz Groq API (gsk_…) — szyfrowany w Windows DPAPI")
        self.groq_save_button = QPushButton("Zapisz")
        self.groq_save_button.setFixedHeight(32)
        self.groq_save_button.clicked.connect(self._save_groq_key)
        gl.addWidget(self.groq_key_edit, 1)
        gl.addWidget(self.groq_save_button)
        self.groq_key_row.setVisible(False)
        box1.addWidget(self.groq_key_row)

        self.deepgram_key_row = QWidget()
        dgl = QHBoxLayout(self.deepgram_key_row)
        dgl.setContentsMargins(0, 4, 0, 0)
        dgl.setSpacing(8)
        self.deepgram_key_edit = QLineEdit()
        self.deepgram_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.deepgram_key_edit.setPlaceholderText("Klucz Deepgram API — szyfrowany w Windows DPAPI")
        self.deepgram_save_button = QPushButton("Zapisz")
        self.deepgram_save_button.setFixedHeight(32)
        self.deepgram_save_button.clicked.connect(self._save_deepgram_key)
        dgl.addWidget(self.deepgram_key_edit, 1)
        dgl.addWidget(self.deepgram_save_button)
        self.deepgram_key_row.setVisible(False)
        box1.addWidget(self.deepgram_key_row)
        layout.addLayout(g1)

        # Group 2: Live typing, AI polish & voice commands
        g2, _, box2 = _group_panel("Pisanie na żywo i inteligencja")

        self.gboard_live_typing_check = self._make_toggle()
        self.gboard_live_typing_check.toggled.connect(self._on_gboard_live_toggled)
        box2.addLayout(_setting_row(
            "Pisanie na żywo słowo po słowie",
            self.gboard_live_typing_check,
            "Wpisuje słowa bezpośrednio do aktywnego okna w trakcie mówienia ze stabilizacją LocalAgreement.",
        ))
        box2.addWidget(_divider())

        self.two_pass_check = self._make_toggle()
        self.two_pass_check.toggled.connect(lambda v: self.setting_changed.emit("two_pass_finalize", v))
        box2.addLayout(_setting_row(
            "Korekta całego zdania po zatrzymaniu (Two-Pass)",
            self.two_pass_check,
            "Po zakończeniu wypowiedzi analizuje całe zdanie jednym ciągiem dla lepszej polskiej odmiany i interpunkcji.",
        ))
        box2.addWidget(_divider())

        pause_widget = QWidget()
        pl = QHBoxLayout(pause_widget)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(6)
        self.pause_tolerance_buttons: dict[str, QPushButton] = {}
        for key, title, tip in (
            ("short", "Krótka", "Szybsze zatwierdzanie krótkich fraz (ok. 0,65 s pauzy)"),
            ("natural", "Naturalna", "Zalecana do swobodnej mowy po polsku (ok. 1,05 s pauzy)"),
            ("long", "Długa", "Pozwala dłużej się zastanowić w środku zdania (ok. 1,55 s pauzy)"),
        ):
            btn = QPushButton(title)
            btn.setCheckable(True)
            btn.setToolTip(tip)
            btn.setFixedHeight(30)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, value=key: self._set_pause_tolerance(value))
            self.pause_tolerance_buttons[key] = btn
            pl.addWidget(btn)
        box2.addLayout(_setting_row(
            "Tolerancja pauz w mowie",
            pause_widget,
            "Określa, jak długą przerwę na oddech lub namysł aplikacja traktuje jako część tego samego zdania.",
        ))
        box2.addWidget(_divider())

        self.ai_polish_check = self._make_toggle()
        self.ai_polish_check.toggled.connect(self._on_ai_polish_toggled)
        box2.addLayout(_setting_row(
            "Korekta AI (Groq / Ollama / OpenAI)",
            self.ai_polish_check,
            "Usuwa zająknięcia i autokorekty oraz dopasowuje styl do aktywnej aplikacji (czat, mail, kod).",
        ))

        self.ai_provider_combo = QComboBox()
        self.ai_provider_combo.setMinimumWidth(265)
        self.ai_provider_combo.addItem("Groq Cloud (szybka chmura)", "groq")
        self.ai_provider_combo.addItem("Ollama (100% lokalnie — offline)", "ollama")
        self.ai_provider_combo.addItem("Serwer OpenAI-compatible (LM Studio / własny)", "openai_compatible")
        self.ai_provider_combo.currentIndexChanged.connect(self._on_ai_provider_changed)
        box2.addLayout(_setting_row(
            "Dostawca AI (Korekta i F10)",
            self.ai_provider_combo,
            "Wybierz chmurę Groq, lokalną Ollamę bez internetu albo własny serwer zgodny z OpenAI.",
        ))

        self.ai_polish_model_combo = QComboBox()
        self.ai_polish_model_combo.setMinimumWidth(265)
        self.ai_polish_model_combo.addItem("Llama 3.1 8B — najszybsza (~0,2 s)", "llama-3.1-8b-instant")
        self.ai_polish_model_combo.addItem("Llama 3.3 70B — najlepsza polszczyzna (~0,6 s)", "llama-3.3-70b-versatile")
        self.ai_polish_model_combo.currentIndexChanged.connect(
            lambda _i: self.setting_changed.emit("ai_polish_model", self.ai_polish_model_combo.currentData())
        )
        self.ai_groq_model_row = QWidget()
        gm_layout = QVBoxLayout(self.ai_groq_model_row)
        gm_layout.setContentsMargins(0, 0, 0, 0)
        gm_layout.addLayout(_setting_row(
            "Model korekty AI (Groq)",
            self.ai_polish_model_combo,
            "Używany dla Korekty AI i Edycji AI zaznaczenia (wymaga klucza Groq API).",
        ))
        box2.addWidget(self.ai_groq_model_row)

        self.ai_custom_panel = QWidget()
        cp_layout = QVBoxLayout(self.ai_custom_panel)
        cp_layout.setContentsMargins(0, 4, 0, 0)
        cp_layout.setSpacing(8)

        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        self.ai_base_url_edit = QLineEdit()
        self.ai_base_url_edit.setPlaceholderText("http://127.0.0.1:11434 (Ollama) lub http://127.0.0.1:1234/v1")
        self.ai_base_url_save = QPushButton("Zapisz adres")
        self.ai_base_url_save.setFixedHeight(32)
        self.ai_base_url_save.clicked.connect(self._save_ai_base_url)
        url_row.addWidget(self.ai_base_url_edit, 1)
        url_row.addWidget(self.ai_base_url_save)
        cp_layout.addLayout(url_row)

        model_row = QHBoxLayout()
        model_row.setSpacing(8)
        self.ai_custom_model_edit = QLineEdit()
        self.ai_custom_model_edit.setPlaceholderText("Nazwa modelu, np. qwen2.5:7b lub llama3.2")
        self.ai_custom_model_save = QPushButton("Zapisz model")
        self.ai_custom_model_save.setFixedHeight(32)
        self.ai_custom_model_save.clicked.connect(self._save_ai_custom_model)
        self.ai_discover_button = QPushButton("Wykryj modele")
        self.ai_discover_button.setFixedHeight(32)
        self.ai_discover_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ai_discover_button.clicked.connect(lambda _checked=False: self.ai_discover_models_requested.emit())
        model_row.addWidget(self.ai_custom_model_edit, 1)
        model_row.addWidget(self.ai_custom_model_save)
        model_row.addWidget(self.ai_discover_button)
        cp_layout.addLayout(model_row)

        self.ai_detected_models_combo = QComboBox()
        self.ai_detected_models_combo.setVisible(False)
        self.ai_detected_models_combo.currentIndexChanged.connect(self._on_detected_ai_model_picked)
        cp_layout.addWidget(self.ai_detected_models_combo)

        self.ai_api_key_row = QWidget()
        ak_layout = QHBoxLayout(self.ai_api_key_row)
        ak_layout.setContentsMargins(0, 0, 0, 0)
        ak_layout.setSpacing(8)
        self.ai_api_key_edit = QLineEdit()
        self.ai_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_api_key_edit.setPlaceholderText("Opcjonalny klucz API (szyfrowany Windows DPAPI; niewymagany dla localhost)")
        self.ai_api_key_save = QPushButton("Zapisz klucz")
        self.ai_api_key_save.setFixedHeight(32)
        self.ai_api_key_save.clicked.connect(self._save_ai_api_key)
        ak_layout.addWidget(self.ai_api_key_edit, 1)
        ak_layout.addWidget(self.ai_api_key_save)
        cp_layout.addWidget(self.ai_api_key_row)

        self.ai_discover_status_label = QLabel(
            "Dla lokalnej Ollamy nie potrzeba klucza ani internetu (adres domyślny: http://127.0.0.1:11434)."
        )
        self.ai_discover_status_label.setObjectName("hint")
        self.ai_discover_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.ai_discover_status_label.setWordWrap(True)
        cp_layout.addWidget(self.ai_discover_status_label)
        box2.addWidget(self.ai_custom_panel)
        box2.addWidget(_divider())

        self.remove_fillers_check = self._make_toggle()
        self.remove_fillers_check.toggled.connect(lambda v: self.setting_changed.emit("remove_fillers", v))
        box2.addLayout(_setting_row(
            "Usuwaj zawahania i powtórzenia (offline)",
            self.remove_fillers_check,
            "Czyści wtrącenia „yyy”, „eee”, „hmm” i przypadkowe powtórzenia słów lokalnie, bez chmury.",
        ))
        box2.addWidget(_divider())

        self.smart_chat_punct_check = self._make_toggle()
        self.smart_chat_punct_check.toggled.connect(lambda v: self.setting_changed.emit("smart_chat_punctuation", v))
        box2.addLayout(_setting_row(
            "Inteligentne pytania i styl czatu",
            self.smart_chat_punct_check,
            "Stawia znak zapytania przy pytaniach i pomija kropkę w krótkich wiadomościach na czacie (Slack, Teams, Messenger).",
        ))
        box2.addWidget(_divider())

        self.smart_spacing_check = self._make_toggle()
        self.smart_spacing_check.toggled.connect(lambda v: self.setting_changed.emit("smart_spacing", v))
        box2.addLayout(_setting_row(
            "Automatyczna spacja między dyktowaniami",
            self.smart_spacing_check,
            "Wstawia spację przed kolejnym zdaniem dyktowanym do tego samego pola tekstowego.",
        ))
        box2.addWidget(_divider())

        self.voice_commands_check = self._make_toggle()
        self.voice_commands_check.toggled.connect(self._on_voice_commands_toggled)
        box2.addLayout(_setting_row(
            "Komendy głosowe edycji (PL / EN)",
            self.voice_commands_check,
            "Obsługuje polecenia „usuń ostatnie słowo”, „usuń ostatnie zdanie”, „nowy akapit” i „nowa linia”.",
        ))
        box2.addWidget(_divider())

        self.voice_send_check = self._make_toggle()
        self.voice_send_check.toggled.connect(lambda v: self.setting_changed.emit("voice_send_command", v))
        box2.addLayout(_setting_row(
            "Komenda „wyślij” naciska Enter",
            self.voice_send_check,
            "Wypowiedzenie „wyślij” lub „wyślij wiadomość” na końcu wysyła Enter.",
        ))
        box2.addWidget(_divider())

        fmt_widget = QWidget()
        fl = QHBoxLayout(fmt_widget)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(6)
        self.format_buttons: dict[str, QPushButton] = {}
        for name, label in (("plain", "Zwykły"), ("bullets", "Lista"), ("code", "Kod")):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setFixedHeight(30)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, value=name: self._set_format(value))
            self.format_buttons[name] = btn
            fl.addWidget(btn)
        box2.addLayout(_setting_row("Formatowanie tekstu", fmt_widget))
        layout.addLayout(g2)

        # Group 3: Audio ergonomics & advanced dictation
        g3, _, box3 = _group_panel("Ergonomia i zaawansowane")

        self.sound_cues_check = self._make_toggle()
        self.sound_cues_check.toggled.connect(lambda v: self.setting_changed.emit("sound_cues", v))
        box3.addLayout(_setting_row("Subtelne sygnały start / stop", self.sound_cues_check, "Cichy ton przy rozpoczęciu i zakończeniu nagrywania."))
        box3.addWidget(_divider())

        self.duck_audio_check = self._make_toggle()
        self.duck_audio_check.toggled.connect(lambda v: self.setting_changed.emit("duck_audio", v))
        box3.addLayout(_setting_row("Ściszaj multimedia podczas mówienia", self.duck_audio_check, "Obniża głośność Windows do ~25% na czas dyktowania i przywraca ją po zakończeniu."))
        box3.addWidget(_divider())

        self.auto_stop_check = self._make_toggle()
        self.auto_stop_check.toggled.connect(self._on_auto_stop_toggled)
        box3.addLayout(_setting_row("Auto-stop po ciszy (tryb przełączania)", self.auto_stop_check))

        as_wrap = QWidget()
        asw = QHBoxLayout(as_wrap)
        asw.setContentsMargins(0, 0, 0, 0)
        asw.setSpacing(10)
        self.auto_stop_slider = QSlider(Qt.Orientation.Horizontal)
        self.auto_stop_slider.setRange(8, 60)
        self.auto_stop_slider.setFixedWidth(160)
        self.auto_stop_slider.valueChanged.connect(self._on_auto_stop_slider_changed)
        self.auto_stop_value_label = QLabel("1.6 s")
        self.auto_stop_value_label.setObjectName("hint")
        self.auto_stop_value_label.setFixedWidth(36)
        self.auto_stop_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        asw.addWidget(self.auto_stop_slider)
        asw.addWidget(self.auto_stop_value_label)
        box3.addLayout(_setting_row("Próg ciszy dla auto-stop", as_wrap))
        box3.addWidget(_divider())

        self.streaming_chunks_check = self._make_toggle()
        self.streaming_chunks_check.toggled.connect(self._on_streaming_chunks_toggled)
        box3.addLayout(_setting_row("Przetwarzanie po pauzach", self.streaming_chunks_check, "Aktywne, gdy wyłączysz pisanie słowo po słowie."))
        box3.addWidget(_divider())

        self.live_insert_check = self._make_toggle()
        self.live_insert_check.toggled.connect(lambda v: self.setting_changed.emit("live_insert", v))
        box3.addLayout(_setting_row("Wklejaj zdania na bieżąco po pauzach", self.live_insert_check))
        box3.addWidget(_divider())

        self.preview_check = self._make_toggle()
        self.preview_check.toggled.connect(self._on_preview_before_paste_toggled)
        box3.addLayout(_setting_row("Potwierdź tekst przed wklejeniem", self.preview_check))
        box3.addWidget(_divider())

        self.live_preview_check = self._make_toggle()
        self.live_preview_check.toggled.connect(lambda v: self.setting_changed.emit("live_preview", v))
        box3.addLayout(_setting_row("Podgląd na żywo w pigułce podczas mówienia", self.live_preview_check))
        box3.addWidget(_divider())

        self.pill_preview_check = self._make_toggle()
        self.pill_preview_check.toggled.connect(lambda v: self.setting_changed.emit("pill_preview", v))
        box3.addLayout(_setting_row("Pokaż rozpoznany tekst w pigułce", self.pill_preview_check))
        box3.addWidget(_divider())

        pd_wrap = QWidget()
        pdw = QHBoxLayout(pd_wrap)
        pdw.setContentsMargins(0, 0, 0, 0)
        pdw.setSpacing(10)
        self.pill_duration_slider = QSlider(Qt.Orientation.Horizontal)
        self.pill_duration_slider.setRange(3, 50)
        self.pill_duration_slider.setFixedWidth(160)
        self.pill_duration_slider.valueChanged.connect(self._on_pill_duration_changed)
        self.pill_duration_value_label = QLabel("1.1 s")
        self.pill_duration_value_label.setObjectName("hint")
        self.pill_duration_value_label.setFixedWidth(36)
        self.pill_duration_value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        pdw.addWidget(self.pill_duration_slider)
        pdw.addWidget(self.pill_duration_value_label)
        box3.addLayout(_setting_row("Czas wyświetlania pigułki", pd_wrap))
        layout.addLayout(g3)

        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------ Page 3: Historia
    def _history_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 22, 28, 22)
        layout.setSpacing(14)

        head = QVBoxLayout()
        head.setSpacing(3)
        t = QLabel("Historia i statystyki")
        t.setObjectName("pageTitle")
        s = QLabel("Ostatnie 20 dyktowań zapisywanych lokalnie oraz zbiorcze statystyki bez przechowywania treści.")
        s.setObjectName("pageSubtitle")
        s.setWordWrap(True)
        head.addWidget(t)
        head.addWidget(s)
        layout.addLayout(head)

        # Stats summary panel
        stats_frame = QFrame()
        stats_frame.setObjectName("groupPanel")
        sf_layout = QVBoxLayout(stats_frame)
        sf_layout.setContentsMargins(16, 12, 16, 12)
        sf_layout.setSpacing(8)

        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(18)
        self._stat_dictations_val = QLabel("0")
        self._stat_dictations_val.setObjectName("metricValue")
        self._stat_words_val = QLabel("0")
        self._stat_words_val.setObjectName("metricValue")
        self._stat_time_val = QLabel("0 s")
        self._stat_time_val.setObjectName("metricValue")
        for val_lbl, cap in (
            (self._stat_dictations_val, "Dyktowania"),
            (self._stat_words_val, "Słowa"),
            (self._stat_time_val, "Zaoszczędzony czas"),
        ):
            col = QVBoxLayout()
            col.setSpacing(1)
            col.addWidget(val_lbl)
            c = QLabel(cap)
            c.setObjectName("metricLabel")
            col.addWidget(c)
            metrics_row.addLayout(col)
        metrics_row.addStretch(1)
        self.reset_stats_button = QPushButton("Wyzeruj")
        self.reset_stats_button.setObjectName("ghostButton")
        self.reset_stats_button.setFixedHeight(28)
        self.reset_stats_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_stats_button.clicked.connect(lambda _checked=False: self.reset_stats_requested.emit())
        metrics_row.addWidget(self.reset_stats_button, 0, Qt.AlignmentFlag.AlignTop)
        sf_layout.addLayout(metrics_row)

        self.stats_summary_label = QLabel("Dyktowania: 0 · Słowa: 0 · Zaoszczędzony czas: 0 s")
        self.stats_summary_label.setTextFormat(Qt.TextFormat.PlainText)
        self.stats_summary_label.setVisible(False)
        self.stats_latency_label = QLabel("Brak pomiarów opóźnienia modeli.")
        self.stats_latency_label.setObjectName("hint")
        self.stats_latency_label.setTextFormat(Qt.TextFormat.PlainText)
        self.stats_latency_label.setWordWrap(True)
        sf_layout.addWidget(self.stats_latency_label)
        layout.addWidget(stats_frame)

        # Search + clear row
        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.history_search = QLineEdit()
        self.history_search.setPlaceholderText("Szukaj w historii (Ctrl+F)…")
        self.history_search.setClearButtonEnabled(True)
        self.history_search.textChanged.connect(self._filter_history)
        tools.addWidget(self.history_search, 1)
        self.retranscribe_button = QPushButton("Przelicz ostatnie nagranie")
        self.retranscribe_button.setFixedHeight(34)
        self.retranscribe_button.setEnabled(False)
        self.retranscribe_button.setToolTip(
            "Ponownie rozpoznaje ostatnią wypowiedź z pamięci RAM bieżącym modelem (np. po zmianie na dokładniejszy model)."
        )
        self.retranscribe_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.retranscribe_button.clicked.connect(lambda _checked=False: self.retranscribe_last_requested.emit())
        tools.addWidget(self.retranscribe_button)
        self.clear_history_button = QPushButton("Wyczyść")
        self.clear_history_button.setObjectName("dangerButton")
        self.clear_history_button.setFixedHeight(34)
        self.clear_history_button.setCursor(Qt.CursorShape.PointingHandCursor)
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
        self.history_rows.setContentsMargins(0, 0, 4, 0)
        self.history_rows.setSpacing(8)
        self.history_scroll.setWidget(self.history_content)
        layout.addWidget(self.history_scroll, 1)
        return page

    # ------------------------------------------------------------------ Page 4: Słownik i szablony
    def _dictionary_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 22, 28, 22)
        layout.setSpacing(14)

        head_row = QHBoxLayout()
        head_row.setSpacing(12)
        head = QVBoxLayout()
        head.setSpacing(3)
        t = QLabel("Słownik i szablony głosowe")
        t.setObjectName("pageTitle")
        s = QLabel("Zamiany nazw własnych oraz wieloliniowe szablony (Snippets) wywoływane głosem.")
        s.setObjectName("pageSubtitle")
        s.setWordWrap(True)
        head.addWidget(t)
        head.addWidget(s)
        head_row.addLayout(head, 1)

        seg_row = QHBoxLayout()
        seg_row.setSpacing(6)
        self.dict_tab_phrases_btn = QPushButton("Zamiany")
        self.dict_tab_phrases_btn.setCheckable(True)
        self.dict_tab_phrases_btn.setChecked(True)
        self.dict_tab_phrases_btn.setFixedHeight(30)
        self.dict_tab_phrases_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dict_tab_phrases_btn.clicked.connect(lambda _checked=False: self._switch_dictionary_subpage(0))
        self.dict_tab_snippets_btn = QPushButton("Szablony (Snippets)")
        self.dict_tab_snippets_btn.setCheckable(True)
        self.dict_tab_snippets_btn.setFixedHeight(30)
        self.dict_tab_snippets_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dict_tab_snippets_btn.clicked.connect(lambda _checked=False: self._switch_dictionary_subpage(1))
        seg_row.addWidget(self.dict_tab_phrases_btn)
        seg_row.addWidget(self.dict_tab_snippets_btn)
        head_row.addLayout(seg_row)
        layout.addLayout(head_row)

        self.dict_sub_stack = QStackedWidget()

        # Subpage 0: Word/phrase replacements
        phrases_page = QWidget()
        pl = QVBoxLayout(phrases_page)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(12)

        add_frame = QFrame()
        add_frame.setObjectName("groupPanel")
        af = QHBoxLayout(add_frame)
        af.setContentsMargins(14, 12, 14, 12)
        af.setSpacing(8)
        self.from_edit = QLineEdit()
        self.from_edit.setPlaceholderText("Gdy powiesz…")
        self.to_edit = QLineEdit()
        self.to_edit.setPlaceholderText("Zamień na…")
        self.to_edit.returnPressed.connect(self._add_phrase)
        self.add_phrase_button = QPushButton("Dodaj")
        self.add_phrase_button.setObjectName("primaryButton")
        self.add_phrase_button.setFixedHeight(34)
        self.add_phrase_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_phrase_button.clicked.connect(self._add_phrase)
        af.addWidget(self.from_edit, 1)
        af.addWidget(self.to_edit, 1)
        af.addWidget(self.add_phrase_button)
        pl.addWidget(add_frame)

        self.phrase_scroll = QScrollArea()
        self.phrase_scroll.setWidgetResizable(True)
        self.phrase_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.phrase_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.phrase_scroll.viewport().setStyleSheet("background: transparent;")
        self.phrase_content = QWidget()
        self.phrase_content.setStyleSheet("background: transparent;")
        self.phrase_rows = QVBoxLayout(self.phrase_content)
        self.phrase_rows.setContentsMargins(0, 0, 4, 0)
        self.phrase_rows.setSpacing(8)
        self.phrase_scroll.setWidget(self.phrase_content)
        pl.addWidget(self.phrase_scroll, 1)
        self.dict_sub_stack.addWidget(phrases_page)

        # Subpage 1: Multi-line Voice Snippets
        snippets_page = QWidget()
        sl = QVBoxLayout(snippets_page)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(12)

        snip_frame = QFrame()
        snip_frame.setObjectName("groupPanel")
        sf = QVBoxLayout(snip_frame)
        sf.setContentsMargins(14, 12, 14, 12)
        sf.setSpacing(8)

        trig_row = QHBoxLayout()
        trig_row.setSpacing(8)
        self.snippet_trigger_edit = QLineEdit()
        self.snippet_trigger_edit.setPlaceholderText("Hasło głosowe, np. podpis formalny")
        self.add_snippet_button = QPushButton("Dodaj szablon")
        self.add_snippet_button.setObjectName("primaryButton")
        self.add_snippet_button.setFixedHeight(32)
        self.add_snippet_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_snippet_button.clicked.connect(self._add_snippet)
        self.sample_snippets_button = QPushButton("Dodaj przykłady")
        self.sample_snippets_button.setFixedHeight(32)
        self.sample_snippets_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sample_snippets_button.clicked.connect(lambda _checked=False: self.sample_snippets_requested.emit())
        trig_row.addWidget(self.snippet_trigger_edit, 1)
        trig_row.addWidget(self.add_snippet_button)
        trig_row.addWidget(self.sample_snippets_button)
        sf.addLayout(trig_row)

        self.snippet_body_edit = QPlainTextEdit()
        self.snippet_body_edit.setFixedHeight(78)
        self.snippet_body_edit.setPlaceholderText(
            "Treść szablonu (może mieć wiele linii). Zmienne: {data}, {data_pl}, {godzina}, {rok}, {schowek}"
        )
        sf.addWidget(self.snippet_body_edit)
        sl.addWidget(snip_frame)

        self.snippet_scroll = QScrollArea()
        self.snippet_scroll.setWidgetResizable(True)
        self.snippet_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.snippet_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.snippet_scroll.viewport().setStyleSheet("background: transparent;")
        self.snippet_content = QWidget()
        self.snippet_content.setStyleSheet("background: transparent;")
        self.snippet_rows = QVBoxLayout(self.snippet_content)
        self.snippet_rows.setContentsMargins(0, 0, 4, 0)
        self.snippet_rows.setSpacing(8)
        self.snippet_scroll.setWidget(self.snippet_content)
        sl.addWidget(self.snippet_scroll, 1)
        self.dict_sub_stack.addWidget(snippets_page)

        layout.addWidget(self.dict_sub_stack, 1)
        self._refresh_phrases()
        self._refresh_snippets()
        return page

    # ------------------------------------------------------------------ Page 5: System
    def _system_page(self) -> QWidget:
        page, layout = self._scrollable_page(
            "System",
            "Wygląd aplikacji, zachowanie w zasobniku Windows, prywatność, aktualizacje i logi.",
        )

        # Group 1: Appearance
        g1, _, box1 = _group_panel("Wygląd")
        theme_widget = QWidget()
        tl = QHBoxLayout(theme_widget)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(6)
        self.theme_buttons: dict[str, QPushButton] = {}
        for mode, label in (("system", "Systemowy"), ("dark", "Ciemny"), ("light", "Jasny")):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setFixedHeight(30)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, m=mode: self._set_theme(m))
            self.theme_buttons[mode] = btn
            tl.addWidget(btn)
        box1.addLayout(_setting_row("Motyw aplikacji", theme_widget, "Tryb systemowy automatycznie podąża za ustawieniami Windows 10/11."))
        layout.addLayout(g1)

        # Group 2: Tray & Window Behavior
        g2, _, box2 = _group_panel("Zasobnik i zachowanie okna")
        self.close_to_tray_check = self._make_toggle()
        self.close_to_tray_check.toggled.connect(lambda v: self.setting_changed.emit("close_to_tray", v))
        box2.addLayout(_setting_row("Zamknięcie okna zwija do zasobnika", self.close_to_tray_check, "Przycisk × ukrywa okno w tle zamiast wyłączać dyktowanie."))
        box2.addWidget(_divider())

        self.minimize_to_tray_check = self._make_toggle()
        self.minimize_to_tray_check.toggled.connect(lambda v: self.setting_changed.emit("minimize_to_tray", v))
        box2.addLayout(_setting_row("Minimalizacja zwija do zasobnika", self.minimize_to_tray_check, "Ukrywa aplikację z paska zadań podczas minimalizacji."))
        box2.addWidget(_divider())

        self.start_minimized_check = self._make_toggle()
        self.start_minimized_check.toggled.connect(lambda v: self.setting_changed.emit("start_minimized", v))
        box2.addLayout(_setting_row("Uruchamiaj cicho w zasobniku", self.start_minimized_check, "Nie otwiera okna ustawień przy starcie systemu."))
        box2.addWidget(_divider())

        self.autostart_check = self._make_toggle()
        self.autostart_check.toggled.connect(lambda v: self.setting_changed.emit("autostart", v))
        box2.addLayout(_setting_row("Uruchamiaj przy starcie Windows", self.autostart_check))
        layout.addLayout(g2)

        # Group 3: Privacy, Profiles & Benchmark
        g3, _, box3 = _group_panel("Prywatność i profile aplikacji")
        self.history_enabled = self._make_toggle()
        self.history_enabled.toggled.connect(lambda v: self.setting_changed.emit("history_enabled", v))
        box3.addLayout(_setting_row("Zapisuj historię dyktowań lokalnie", self.history_enabled))
        box3.addWidget(_divider())

        self.retention_combo = QComboBox()
        self.retention_combo.setFixedWidth(130)
        for label, days in (("Bez limitu", 0), ("7 dni", 7), ("30 dni", 30), ("90 dni", 90)):
            self.retention_combo.addItem(label, days)
        self.retention_combo.currentIndexChanged.connect(
            lambda _i: self.setting_changed.emit("history_retention_days", self.retention_combo.currentData())
        )
        box3.addLayout(_setting_row("Automatyczne usuwanie wpisów po", self.retention_combo))
        box3.addWidget(_divider())

        self.encrypt_check = self._make_toggle()
        self.encrypt_check.toggled.connect(lambda v: self.setting_changed.emit("encrypt_history", v))
        box3.addLayout(_setting_row("Szyfruj historię przez Windows DPAPI", self.encrypt_check, "Odszyfrowanie możliwe wyłącznie na tym koncie Windows."))
        box3.addWidget(_divider())

        prof_controls = QWidget()
        pl = QHBoxLayout(prof_controls)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(6)
        self.profile_save_button = QPushButton("Zapisz profil")
        self.profile_save_button.setFixedHeight(30)
        self.profile_save_button.clicked.connect(lambda _checked=False: self.profile_save_requested.emit())
        self.profile_delete_button = QPushButton("Usuń")
        self.profile_delete_button.setFixedHeight(30)
        self.profile_delete_button.clicked.connect(lambda _checked=False: self.profile_delete_requested.emit())
        pl.addWidget(self.profile_save_button)
        pl.addWidget(self.profile_delete_button)
        box3.addLayout(_setting_row("Profil aktywnej aplikacji", prof_controls))
        self.profile_label = QLabel("Profil globalny · bieżąca aplikacja")
        self.profile_label.setObjectName("hint")
        box3.addWidget(self.profile_label)
        box3.addWidget(_divider())

        self.benchmark_button = QPushButton("Porównaj modele…")
        self.benchmark_button.setFixedHeight(32)
        self.benchmark_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.benchmark_button.clicked.connect(lambda _checked=False: self.benchmark_requested.emit())
        box3.addLayout(_setting_row("Test wydajności modeli", self.benchmark_button, "Porównuje czas rozpoznawania i WER na jednej próbce w RAM-ie."))
        box3.addWidget(_divider())

        self.file_transcribe_button = QPushButton("Transkrybuj plik…")
        self.file_transcribe_button.setFixedHeight(32)
        self.file_transcribe_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.file_transcribe_button.clicked.connect(lambda _checked=False: self.file_transcribe_requested.emit())
        box3.addLayout(_setting_row(
            "Transkrypcja plików audio / wideo",
            self.file_transcribe_button,
            "Przetwarza lokalne pliki MP3, WAV, M4A, MP4 i MKV offline z eksportem do TXT, Markdown i napisów SRT.",
        ))
        box3.addWidget(_divider())

        self.onboarding_button = QPushButton("Uruchom kreator…")
        self.onboarding_button.setFixedHeight(32)
        self.onboarding_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.onboarding_button.clicked.connect(lambda _checked=False: self.onboarding_requested.emit())
        box3.addLayout(_setting_row(
            "Kreator pierwszego uruchomienia",
            self.onboarding_button,
            "Kalibracja mikrofonu, szybkie włączenie modelu parakeet-v3 i pole testowe na żywo.",
        ))
        layout.addLayout(g3)

        # Group 4: Updates
        g4, _, box4 = _group_panel("Aktualizacje")

        self.version_label = QLabel("v1.0.0")
        self.version_label.setObjectName("hint")
        box4.addLayout(_setting_row("Zainstalowana wersja", self.version_label))
        box4.addWidget(_divider())

        self.auto_updates_check = self._make_toggle()
        self.auto_updates_check.toggled.connect(lambda v: self.setting_changed.emit("auto_check_updates", v))
        box4.addLayout(_setting_row("Sprawdzaj aktualizacje automatycznie", self.auto_updates_check, "Ciche sprawdzenie w tle kilka sekund po uruchomieniu."))
        box4.addWidget(_divider())

        self.channel_combo = QComboBox()
        self.channel_combo.setFixedWidth(130)
        self.channel_combo.addItem("Stabilne", "stable")
        self.channel_combo.addItem("Testowe", "preview")
        self.channel_combo.currentIndexChanged.connect(
            lambda _i: self.setting_changed.emit("release_channel", self.channel_combo.currentData())
        )
        box4.addLayout(_setting_row("Kanał wydań", self.channel_combo))
        box4.addWidget(_divider())

        self.fast_updates_check = self._make_toggle()
        self.fast_updates_check.toggled.connect(lambda v: self.setting_changed.emit("fast_code_updates", v))
        box4.addLayout(_setting_row(
            "Szybkie aktualizacje plików kodu",
            self.fast_updates_check,
            "Pobiera tylko zmienione moduły .py z main (~kilka KB) z automatycznym wycofaniem w razie błędu.",
        ))
        box4.addWidget(_divider())

        src_row = QHBoxLayout()
        src_row.setSpacing(8)
        self.update_source_edit = QLineEdit()
        self.update_source_edit.setPlaceholderText(f"Domyślne: {DEFAULT_UPDATE_SOURCE_URL}")
        self.update_source_edit.setToolTip("Pozostaw puste dla domyślnego GitHub Releases API lub wklej własny adres HTTPS manifestu JSON.")
        self.save_source_button = QPushButton("Zapisz źródło")
        self.save_source_button.setFixedHeight(32)
        self.save_source_button.clicked.connect(self._save_update_source)
        src_row.addWidget(self.update_source_edit, 1)
        src_row.addWidget(self.save_source_button)
        box4.addLayout(src_row)

        upd_actions = QHBoxLayout()
        upd_actions.setSpacing(8)
        self.update_button = QPushButton("Sprawdź aktualizacje")
        self.update_button.setObjectName("primaryButton")
        self.update_button.setFixedHeight(32)
        self.update_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_button.clicked.connect(lambda _checked=False: self.updates_requested.emit())
        self.full_update_button = QPushButton("Pełny instalator")
        self.full_update_button.setFixedHeight(32)
        self.full_update_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.full_update_button.clicked.connect(lambda _checked=False: self.full_update_requested.emit())
        upd_actions.addWidget(self.update_button)
        upd_actions.addWidget(self.full_update_button)
        upd_actions.addStretch(1)
        box4.addLayout(upd_actions)

        self.update_progress_bar = QProgressBar()
        self.update_progress_bar.setRange(0, 100)
        self.update_progress_bar.setTextVisible(False)
        self.update_progress_bar.setFixedHeight(5)
        self.update_progress_bar.setVisible(False)
        box4.addWidget(self.update_progress_bar)

        self.update_status_label = QLabel("")
        self.update_status_label.setObjectName("hint")
        self.update_status_label.setWordWrap(True)
        box4.addWidget(self.update_status_label)
        layout.addLayout(g4)

        # Group 5: Logs & Diagnostics
        g5, _, box5 = _group_panel("Logi błędów i diagnostyka")
        self.log_path_label = QLabel("")
        self.log_path_label.setObjectName("hint")
        self.log_path_label.setTextFormat(Qt.TextFormat.PlainText)
        self.log_path_label.setWordWrap(True)
        box5.addWidget(self.log_path_label)

        diag_actions = QHBoxLayout()
        diag_actions.setSpacing(8)
        self.open_log_button = QPushButton("Otwórz plik logu")
        self.open_log_button.setFixedHeight(32)
        self.open_log_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_log_button.clicked.connect(lambda _checked=False: self.open_log_requested.emit())
        self.open_log_folder_button = QPushButton("Folder logów")
        self.open_log_folder_button.setFixedHeight(32)
        self.open_log_folder_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_log_folder_button.clicked.connect(lambda _checked=False: self.open_log_folder_requested.emit())
        self.diagnostics_button = QPushButton("Raport diagnostyczny")
        self.diagnostics_button.setFixedHeight(32)
        self.diagnostics_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.diagnostics_button.clicked.connect(lambda _checked=False: self.diagnostics_requested.emit())
        self.reset_button = QPushButton("Domyślne")
        self.reset_button.setObjectName("dangerButton")
        self.reset_button.setFixedHeight(32)
        self.reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_button.clicked.connect(lambda _checked=False: self.reset_requested.emit())
        diag_actions.addWidget(self.open_log_button)
        diag_actions.addWidget(self.open_log_folder_button)
        diag_actions.addWidget(self.diagnostics_button)
        diag_actions.addStretch(1)
        diag_actions.addWidget(self.reset_button)
        box5.addLayout(diag_actions)
        layout.addLayout(g5)

        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------ Theming & Chrome
    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.setPalette(build_qpalette(palette))
        self.setStyleSheet(build_app_stylesheet(palette))
        self.title_bar.apply_theme(palette)
        for toggle in self._toggles:
            toggle.apply_theme(palette)
        for btn, icon_name, size in self._themed_buttons:
            btn.setIcon(vector_icon(icon_name, palette.text_secondary, size))
        self._refresh_nav_icons()
        self._refresh_theme_quick_icon()
        self._refresh_mic_test_icon()
        self._refresh_audio_diag_style()
        if self.isVisible():
            self._chrome.ensure_native_chrome(palette.is_dark)

    def _refresh_nav_icons(self) -> None:
        for btn, icon_name in self._nav_items:
            color = self._palette.accent if btn.isChecked() else self._palette.text_muted
            btn.setIcon(vector_icon(icon_name, color, 16))

    def _refresh_theme_quick_icon(self) -> None:
        mode = str(self.settings.get("theme", "system"))
        icon_name = "moon" if mode == "dark" else ("sun" if mode == "light" else "monitor")
        self.quick_theme_button.setIcon(vector_icon(icon_name, self._palette.text_secondary, 15))

    def _refresh_mic_test_icon(self) -> None:
        icon_name = "stop" if self._test_on else "play"
        color = self._palette.danger if self._test_on else self._palette.accent
        self.test_mic_button.setIcon(vector_icon(icon_name, color, 13))

    def _set_theme(self, mode: str) -> None:
        self.settings["theme"] = mode
        self._set_theme_buttons(mode)
        self._refresh_theme_quick_icon()
        self.setting_changed.emit("theme", mode)

    def _set_theme_buttons(self, mode: str) -> None:
        for key, btn in self.theme_buttons.items():
            btn.setChecked(key == mode)

    def _cycle_theme(self) -> None:
        order = ("system", "dark", "light")
        current = str(self.settings.get("theme", "system"))
        next_mode = order[(order.index(current) + 1) % len(order)] if current in order else "dark"
        self._set_theme(next_mode)

    # ------------------------------------------------------------------ Window geometry & lifecycle
    def restore_window_geometry(self, saved: dict[str, Any] | None) -> None:
        screens = available_screen_rects()
        x, y, w, h, maximized = clamp_window_rect(
            saved,
            screens,
            min_width=self.minimumWidth(),
            min_height=self.minimumHeight(),
            default_width=860,
            default_height=620,
        )
        self._restoring_geometry = True
        try:
            self._normal_geometry = (x, y, w, h)
            self.setGeometry(x, y, w, h)
            if maximized:
                self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)
        finally:
            self._restoring_geometry = False

    def current_window_geometry(self) -> dict[str, Any]:
        is_max = self.isMaximized()
        if not is_max:
            g = self.geometry()
            self._normal_geometry = (g.x(), g.y(), g.width(), g.height())
        x, y, w, h = self._normal_geometry or (self.x(), self.y(), self.width(), self.height())
        return {"x": int(x), "y": int(y), "w": int(w), "h": int(h), "maximized": bool(is_max)}

    def _schedule_geometry_save(self) -> None:
        if self._restoring_geometry or not self.isVisible():
            return
        if not self.isMaximized():
            g = self.geometry()
            self._normal_geometry = (g.x(), g.y(), g.width(), g.height())
        self._geometry_timer.start()

    def _emit_geometry(self) -> None:
        self.window_geometry_changed.emit(self.current_window_geometry())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._chrome.ensure_native_chrome(self._palette.is_dark)
        self.title_bar.sync_maximize_icon()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self._schedule_geometry_save()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._schedule_geometry_save()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.title_bar.sync_maximize_icon()
            self._schedule_geometry_save()
            if self.isMinimized() and self.settings.get("minimize_to_tray", False):
                QTimer.singleShot(0, self.hide)

    def nativeEvent(self, event_type, message):
        handled, result = self._chrome.handle_native_event(event_type, message)
        if handled:
            return True, result
        return super().nativeEvent(event_type, message)

    def _handle_minimize_action(self) -> None:
        if self.settings.get("minimize_to_tray", False):
            self.hide()
        else:
            self.showMinimized()

    def _handle_close_action(self) -> None:
        if self.settings.get("close_to_tray", True):
            self.hide()
        else:
            self.quit_requested.emit()

    def prepare_for_quit(self) -> None:
        self._quitting = True
        self._emit_geometry()

    def closeEvent(self, event) -> None:
        if self._quitting or not event.spontaneous():
            self._emit_geometry()
            event.accept()
            return
        event.ignore()
        self._handle_close_action()

    def hideEvent(self, event) -> None:
        if self._slider_timer.isActive():
            self._slider_timer.stop()
            self._flush_slider_settings()
        if self._geometry_timer.isActive():
            self._geometry_timer.stop()
        self._emit_geometry()
        self.closed.emit()
        super().hideEvent(event)

    # ------------------------------------------------------------------ Controls & Data Binding
    def _queue_slider_setting(self, key: str, value) -> None:
        self._pending_slider_settings[key] = value
        self._slider_timer.start()

    def _flush_slider_settings(self) -> None:
        pending = dict(self._pending_slider_settings)
        self._pending_slider_settings.clear()
        for key, value in pending.items():
            self.setting_changed.emit(key, value)

    def _on_gain_changed(self, value: int) -> None:
        self.gain_value_label.setText(f"{value}%")
        self._queue_slider_setting("mic_gain", value / 100.0)

    def _on_gate_changed(self, value: int) -> None:
        val = value / 1000.0
        self.gate_value_label.setText(f"{val:.3f}")
        self._queue_slider_setting("noise_gate", val)

    def _on_pill_duration_changed(self, value: int) -> None:
        sec = value / 10.0
        self.pill_duration_value_label.setText(f"{sec:.1f} s")
        self._queue_slider_setting("pill_duration", sec)

    def _on_model_combo_changed(self, _index: int) -> None:
        model_id = self.model_combo.currentData()
        self._sync_model_helper_rows(model_id)
        self.setting_changed.emit("model", model_id)

    def _switch_to_parakeet(self) -> None:
        idx = self.model_combo.findData("parakeet-v3")
        if idx >= 0:
            self.model_combo.setCurrentIndex(idx)

    def _sync_model_helper_rows(self, model_id: str | None = None) -> None:
        current = model_id if model_id is not None else self.model_combo.currentData()
        provider = self.ai_provider_combo.currentData() or "groq"
        wants_groq = current == "groq-turbo" or (self.ai_polish_check.isChecked() and provider == "groq")
        self.groq_key_row.setVisible(wants_groq)
        self.deepgram_key_row.setVisible(current == "deepgram-nova3")
        self.quick_parakeet_button.setVisible(current in ("tiny", "base", "small"))
        self.ai_groq_model_row.setVisible(provider == "groq")
        self.ai_custom_panel.setVisible(provider in ("ollama", "openai_compatible"))
        self.ai_api_key_row.setVisible(provider == "openai_compatible")

    def _on_ai_provider_changed(self, _index: int) -> None:
        provider = self.ai_provider_combo.currentData() or "groq"
        self._sync_model_helper_rows()
        if provider == "ollama" and not self.ai_base_url_edit.text().strip():
            self.ai_base_url_edit.setText("http://127.0.0.1:11434")
        elif provider == "openai_compatible" and self.ai_base_url_edit.text().strip() == "http://127.0.0.1:11434":
            self.ai_base_url_edit.setText("http://127.0.0.1:1234/v1")
        self.setting_changed.emit("ai_provider", provider)

    def _save_ai_base_url(self) -> None:
        url = self.ai_base_url_edit.text().strip()
        self.setting_changed.emit("ai_base_url", url)

    def _save_ai_custom_model(self) -> None:
        model = self.ai_custom_model_edit.text().strip()
        if model:
            self.setting_changed.emit("ai_custom_model", model)

    def _save_ai_api_key(self) -> None:
        self.setting_changed.emit("ai_api_key", self.ai_api_key_edit.text().strip())

    def _on_detected_ai_model_picked(self, index: int) -> None:
        if index < 0:
            return
        model = self.ai_detected_models_combo.itemData(index)
        if model:
            self.ai_custom_model_edit.setText(str(model))
            self.setting_changed.emit("ai_custom_model", str(model))

    def set_discovered_ai_models(self, models: list[str], status_text: str) -> None:
        self.ai_discover_status_label.setText(status_text)
        self.ai_detected_models_combo.blockSignals(True)
        try:
            self.ai_detected_models_combo.clear()
            for name in models:
                self.ai_detected_models_combo.addItem(f"Wykryty model: {name}", name)
            self.ai_detected_models_combo.setVisible(bool(models))
            if models:
                current = self.ai_custom_model_edit.text().strip()
                idx = self.ai_detected_models_combo.findData(current)
                if idx >= 0:
                    self.ai_detected_models_combo.setCurrentIndex(idx)
                else:
                    self.ai_detected_models_combo.setCurrentIndex(0)
                    self.ai_custom_model_edit.setText(models[0])
                    self.setting_changed.emit("ai_custom_model", models[0])
        finally:
            self.ai_detected_models_combo.blockSignals(False)

    def _save_groq_key(self) -> None:
        self.setting_changed.emit("groq_api_key", self.groq_key_edit.text().strip())

    def _save_deepgram_key(self) -> None:
        self.setting_changed.emit("deepgram_api_key", self.deepgram_key_edit.text().strip())

    def _save_update_source(self) -> None:
        url = self.update_source_edit.text().strip()
        if url and not url.lower().startswith("https://"):
            self.set_banner("Adres źródła aktualizacji musi zaczynać się od https://.", severity="error")
            return
        self.banner_frame.setVisible(False)
        self._banner_holder.setVisible(False)
        self.setting_changed.emit("update_source_url", url)

    def _on_ai_polish_toggled(self, value: bool) -> None:
        self._sync_model_helper_rows()
        self.setting_changed.emit("ai_polish", value)

    def _on_voice_commands_toggled(self, value: bool) -> None:
        self._sync_streaming_controls()
        self.setting_changed.emit("voice_commands", value)

    def _on_gboard_live_toggled(self, value: bool) -> None:
        self._sync_streaming_controls()
        self.setting_changed.emit("gboard_live_typing", value)

    def _on_streaming_chunks_toggled(self, value: bool) -> None:
        self._sync_streaming_controls()
        self.setting_changed.emit("streaming_chunks", value)

    def _on_preview_before_paste_toggled(self, value: bool) -> None:
        self._sync_streaming_controls()
        self.setting_changed.emit("preview_before_paste", value)

    def _on_auto_stop_toggled(self, value: bool) -> None:
        self._sync_streaming_controls()
        self.setting_changed.emit("auto_stop_silence", value)

    def _on_auto_stop_slider_changed(self, value: int) -> None:
        seconds = round(value / 10.0, 1)
        self.auto_stop_value_label.setText(f"{seconds:.1f} s")
        self._queue_slider_setting("auto_stop_seconds", seconds)

    def _sync_streaming_controls(self) -> None:
        no_confirm = not self.preview_check.isChecked()
        self.gboard_live_typing_check.setEnabled(no_confirm)
        gboard_active = self.gboard_live_typing_check.isChecked() and no_confirm
        self.two_pass_check.setEnabled(gboard_active)
        self.streaming_chunks_check.setEnabled(not gboard_active)
        can_live_insert = (not gboard_active) and self.streaming_chunks_check.isChecked() and no_confirm
        self.live_insert_check.setEnabled(can_live_insert)
        self.auto_stop_slider.setEnabled(self.auto_stop_check.isChecked())
        self.voice_send_check.setEnabled(self.voice_commands_check.isChecked())

    def load_settings(self, settings: dict) -> None:
        self.settings = settings
        self._load_settings(settings)

    def _load_settings(self, settings: dict) -> None:
        self._slider_timer.stop()
        self._pending_slider_settings.clear()
        controls = (
            self.mic_combo, self.model_combo, self.groq_key_edit, self.deepgram_key_edit,
            self.auto_gain_check, self.gain_slider, self.gate_slider,
            self.gboard_live_typing_check, self.two_pass_check,
            self.ai_polish_check, self.ai_provider_combo, self.ai_polish_model_combo,
            self.ai_base_url_edit, self.ai_custom_model_edit, self.ai_api_key_edit,
            self.remove_fillers_check, self.smart_chat_punct_check, self.smart_spacing_check,
            self.voice_commands_check, self.voice_send_check,
            self.sound_cues_check, self.duck_audio_check,
            self.streaming_chunks_check, self.live_insert_check,
            self.auto_stop_check, self.auto_stop_slider, self.preview_check, self.live_preview_check,
            self.pill_preview_check, self.history_enabled, self.encrypt_check,
            self.autostart_check, self.fast_updates_check, self.retention_combo,
            self.channel_combo, self.pill_duration_slider,
            self.close_to_tray_check, self.minimize_to_tray_check, self.start_minimized_check,
            self.auto_updates_check, self.update_source_edit,
        )
        old_states = [(control, control.blockSignals(True)) for control in controls]
        try:
            self._set_mode_buttons(settings.get("mode", "push_to_talk"))
            self._set_language_buttons(settings.get("language", "pl"))
            self._set_format_buttons(settings.get("format_mode", "plain"))
            self._set_pause_tolerance_buttons(settings.get("pause_tolerance", "natural"))
            self._set_theme_buttons(settings.get("theme", "system"))
            self._fill_devices(settings.get("microphone"))
            selected_model = settings.get("model", "tiny")
            self.model_combo.setCurrentIndex(max(0, self.model_combo.findData(selected_model)))
            self.groq_key_edit.setText(str(settings.get("groq_api_key", "")))
            self.deepgram_key_edit.setText(str(settings.get("deepgram_api_key", "")))

            self.auto_gain_check.setChecked(settings.get("auto_gain", True))
            gain_pct = int(round(float(settings.get("mic_gain", 1.0)) * 100))
            self.gain_slider.setValue(gain_pct)
            self.gain_value_label.setText(f"{gain_pct}%")

            gate_val = float(settings.get("noise_gate", 0.002))
            self.gate_slider.setValue(int(round(gate_val * 1000)))
            self.gate_value_label.setText(f"{gate_val:.3f}")

            self.gboard_live_typing_check.setChecked(settings.get("gboard_live_typing", True))
            self.two_pass_check.setChecked(settings.get("two_pass_finalize", True))
            self.ai_polish_check.setChecked(settings.get("ai_polish", False))
            provider = str(settings.get("ai_provider", "groq"))
            self.ai_provider_combo.setCurrentIndex(max(0, self.ai_provider_combo.findData(provider)))
            polish_model = str(settings.get("ai_polish_model", "llama-3.1-8b-instant"))
            self.ai_polish_model_combo.setCurrentIndex(max(0, self.ai_polish_model_combo.findData(polish_model)))
            self.ai_base_url_edit.setText(str(settings.get("ai_base_url", "http://127.0.0.1:11434")))
            self.ai_custom_model_edit.setText(str(settings.get("ai_custom_model", "qwen2.5:7b")))
            self.ai_api_key_edit.setText(str(settings.get("ai_api_key", "")))
            self.remove_fillers_check.setChecked(settings.get("remove_fillers", True))
            self.smart_chat_punct_check.setChecked(settings.get("smart_chat_punctuation", True))
            self.smart_spacing_check.setChecked(settings.get("smart_spacing", True))
            self.voice_commands_check.setChecked(settings.get("voice_commands", True))
            self.voice_send_check.setChecked(settings.get("voice_send_command", False))
            self.sound_cues_check.setChecked(settings.get("sound_cues", True))
            self.duck_audio_check.setChecked(settings.get("duck_audio", False))
            self.streaming_chunks_check.setChecked(settings.get("streaming_chunks", True))
            self.live_insert_check.setChecked(settings.get("live_insert", False))
            self.auto_stop_check.setChecked(settings.get("auto_stop_silence", False))
            auto_stop_seconds = float(settings.get("auto_stop_seconds", 2.2))
            self.auto_stop_slider.setValue(int(round(auto_stop_seconds * 10)))
            self.auto_stop_value_label.setText(f"{auto_stop_seconds:.1f} s")

            self.preview_check.setChecked(settings.get("preview_before_paste", False))
            self.live_preview_check.setChecked(settings.get("live_preview", False))
            self.pill_preview_check.setChecked(settings.get("pill_preview", False))
            pill_dur = float(settings.get("pill_duration", 1.1))
            self.pill_duration_slider.setValue(int(round(pill_dur * 10)))
            self.pill_duration_value_label.setText(f"{pill_dur:.1f} s")

            self.history_enabled.setChecked(settings.get("history_enabled", True))
            self.encrypt_check.setChecked(settings.get("encrypt_history", False))
            self.autostart_check.setChecked(settings.get("autostart", False))
            self.fast_updates_check.setChecked(settings.get("fast_code_updates", True))
            self.close_to_tray_check.setChecked(settings.get("close_to_tray", True))
            self.minimize_to_tray_check.setChecked(settings.get("minimize_to_tray", False))
            self.start_minimized_check.setChecked(settings.get("start_minimized", True))
            self.auto_updates_check.setChecked(settings.get("auto_check_updates", True))
            self.update_source_edit.setText(str(settings.get("update_source_url", "")))

            self.retention_combo.setCurrentIndex(max(0, self.retention_combo.findData(settings.get("history_retention_days", 30))))
            self.channel_combo.setCurrentIndex(max(0, self.channel_combo.findData(settings.get("release_channel", "stable"))))
            self.hotkey_button.setText(GlobalHotkeyLabel(settings.get("hotkey", "f9")))
            self.edit_hotkey_button.setText(GlobalHotkeyLabel(settings.get("ai_edit_hotkey", "f10")))
            self._sync_model_helper_rows(selected_model)
            self._sync_streaming_controls()
            self._refresh_theme_quick_icon()
            self.set_stats(settings.get("stats", {}))
        finally:
            for control, old_state in old_states:
                control.blockSignals(old_state)
        self._refresh_phrases()
        self._refresh_snippets()

    def _fill_devices(self, selected) -> None:
        self.mic_combo.blockSignals(True)
        self.mic_combo.clear()
        self.mic_combo.addItem("Domyślny (systemowy)", None)
        for name, _idx in self.devices:
            self.mic_combo.addItem(name, name)
        idx = self.mic_combo.findData(selected)
        self.mic_combo.setCurrentIndex(max(0, idx))
        self.mic_combo.blockSignals(False)

    def refresh_devices(self, devices, selected=None) -> None:
        self.devices = devices
        self._fill_devices(selected)

    def _set_mode(self, mode: str) -> None:
        self._set_mode_buttons(mode)
        self.setting_changed.emit("mode", mode)

    def _set_mode_buttons(self, mode: str) -> None:
        self.ptt_button.setChecked(mode != "toggle")
        self.toggle_button.setChecked(mode == "toggle")

    def _set_language(self, language: str) -> None:
        self._set_language_buttons(language)
        self.setting_changed.emit("language", language)

    def _set_language_buttons(self, language: str) -> None:
        for code, button in self.language_buttons.items():
            button.setChecked(code == language)

    def _set_format(self, mode: str) -> None:
        self._set_format_buttons(mode)
        self.setting_changed.emit("format_mode", mode)

    def _set_format_buttons(self, mode: str) -> None:
        for key, button in self.format_buttons.items():
            button.setChecked(key == mode)

    def _set_pause_tolerance(self, level: str) -> None:
        self._set_pause_tolerance_buttons(level)
        self.setting_changed.emit("pause_tolerance", level)

    def _set_pause_tolerance_buttons(self, level: str) -> None:
        for key, button in self.pause_tolerance_buttons.items():
            button.setChecked(key == level)

    def set_mic_calibration_state(self, running: bool) -> None:
        self.calibrate_mic_button.setEnabled(not running)
        self.test_mic_button.setEnabled(not running)
        self.calibrate_mic_button.setText("Mierzę ciszę…" if running else "Kalibruj (3 s)")

    def _refresh_audio_diag_style(self) -> None:
        if getattr(self, "_audio_diag_warning", False):
            self.audio_diag_label.setStyleSheet(f"color: {self._palette.warning};")
        else:
            self.audio_diag_label.setStyleSheet("")

    def set_audio_diagnostic(self, text: str, is_warning: bool = False) -> None:
        self._audio_diag_warning = bool(is_warning)
        self.audio_diag_label.setText(text)
        self._refresh_audio_diag_style()

    def set_retranscribe_available(self, available: bool, busy: bool = False) -> None:
        self.retranscribe_button.setEnabled(bool(available) and not busy)
        self.retranscribe_button.setText("Przeliczam…" if busy else "Przelicz ostatnie nagranie")

    def _toggle_mic_test(self) -> None:
        self._test_on = not self._test_on
        self.test_mic_button.setText("Zatrzymaj" if self._test_on else "Testuj")
        self._refresh_mic_test_icon()
        self.microphone_test_requested.emit(self._test_on)

    def set_mic_test_active(self, active: bool) -> None:
        self._test_on = active
        self.test_mic_button.setText("Zatrzymaj" if active else "Testuj")
        self._refresh_mic_test_icon()
        self.mic_meter.setValue(0)

    def set_mic_level(self, level: float) -> None:
        self.mic_meter.setValue(int(max(0.0, min(1.0, level)) * 100))

    def _add_phrase(self) -> None:
        source, target = self.from_edit.text().strip(), self.to_edit.text().strip()
        if source and target:
            self.dictionary_added.emit(source, target)
            self.from_edit.clear()
            self.to_edit.clear()
            self.from_edit.setFocus()

    def set_phrases(self, dictionary: dict, replacements: dict) -> None:
        self.settings["dictionary"] = dict(dictionary)
        self.settings["replacements"] = dict(replacements)
        self._refresh_phrases()

    def _switch_dictionary_subpage(self, index: int) -> None:
        self.dict_sub_stack.setCurrentIndex(index)
        self.dict_tab_phrases_btn.setChecked(index == 0)
        self.dict_tab_snippets_btn.setChecked(index == 1)

    def _add_snippet(self) -> None:
        trigger = self.snippet_trigger_edit.text().strip()
        body = self.snippet_body_edit.toPlainText().strip()
        if trigger and body:
            self.snippet_added.emit(trigger, body)
            self.snippet_trigger_edit.clear()
            self.snippet_body_edit.clear()
            self.snippet_trigger_edit.setFocus()

    def set_snippets(self, snippets: dict) -> None:
        self.settings["snippets"] = dict(snippets or {})
        self._refresh_snippets()

    def _refresh_snippets(self) -> None:
        if not hasattr(self, "snippet_rows"):
            return
        while self.snippet_rows.count():
            item = self.snippet_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        snippets = dict(self.settings.get("snippets", {}))
        if not snippets:
            self.snippet_rows.addWidget(
                self._empty_state(
                    "Brak szablonów głosowych",
                    "Dodaj własny szablon powyżej albo kliknij „Dodaj przykłady”. Powiedz hasło (lub „wstaw <hasło>”), aby rozwinąć wieloliniowy tekst.",
                )
            )
            self.snippet_rows.addStretch()
            return
        for trigger, template in snippets.items():
            row = QFrame()
            row.setObjectName("groupPanel")
            line = QHBoxLayout(row)
            line.setContentsMargins(14, 10, 8, 10)
            line.setSpacing(10)
            text_col = QVBoxLayout()
            text_col.setSpacing(3)
            trig_lbl = QLabel(trigger)
            trig_lbl.setObjectName("sectionTitle")
            trig_lbl.setTextFormat(Qt.TextFormat.PlainText)
            preview = template.replace("\n", " ↵ ")
            if len(preview) > 120:
                preview = preview[:117] + "…"
            body_lbl = QLabel(preview)
            body_lbl.setObjectName("hint")
            body_lbl.setTextFormat(Qt.TextFormat.PlainText)
            body_lbl.setWordWrap(True)
            text_col.addWidget(trig_lbl)
            text_col.addWidget(body_lbl)
            remove = QToolButton()
            remove.setObjectName("ghostButton")
            remove.setToolTip("Usuń szablon")
            remove.setFixedSize(28, 28)
            remove.setIcon(vector_icon("trash", self._palette.text_muted, 14))
            remove.setCursor(Qt.CursorShape.PointingHandCursor)
            remove.clicked.connect(lambda _checked=False, value=trigger: self.snippet_removed.emit(value))
            line.addLayout(text_col, 1)
            line.addWidget(remove)
            self.snippet_rows.addWidget(row)
        self.snippet_rows.addStretch()

    def _empty_state(self, title: str, subtitle: str) -> QFrame:
        box = QFrame()
        box.setObjectName("groupPanel")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(24, 34, 24, 34)
        layout.setSpacing(5)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_t = QLabel(title)
        lbl_t.setObjectName("emptyTitle")
        lbl_t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_s = QLabel(subtitle)
        lbl_s.setObjectName("emptySub")
        lbl_s.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_s.setWordWrap(True)
        layout.addWidget(lbl_t)
        layout.addWidget(lbl_s)
        return box

    def _refresh_phrases(self) -> None:
        if not hasattr(self, "phrase_rows"):
            return
        while self.phrase_rows.count():
            item = self.phrase_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        mapping = dict(self.settings.get("dictionary", {}))
        mapping.update(self.settings.get("replacements", {}))
        if not mapping:
            self.phrase_rows.addWidget(
                self._empty_state(
                    "Brak własnych zamian",
                    "Dodaj frazę powyżej, aby automatycznie poprawiać nazwy własne lub rozwijać skróty głosowe.",
                )
            )
            self.phrase_rows.addStretch()
            return
        for source, target in mapping.items():
            row = QFrame()
            row.setObjectName("groupPanel")
            line = QHBoxLayout(row)
            line.setContentsMargins(14, 8, 8, 8)
            line.setSpacing(10)
            label = QLabel(f"{source}  →  {target}")
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            remove = QToolButton()
            remove.setObjectName("ghostButton")
            remove.setToolTip("Usuń zamianę")
            remove.setFixedSize(28, 28)
            remove.setIcon(vector_icon("trash", self._palette.text_muted, 14))
            remove.setCursor(Qt.CursorShape.PointingHandCursor)
            remove.clicked.connect(lambda _checked=False, value=source: self.dictionary_removed.emit(value))
            line.addWidget(label, 1)
            line.addWidget(remove)
            self.phrase_rows.addWidget(row)
        self.phrase_rows.addStretch()

    def set_history(self, history) -> None:
        self._history = history or []
        if not hasattr(self, "history_rows"):
            return
        while self.history_rows.count():
            item = self.history_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if not self._history:
            self.history_rows.addWidget(
                self._empty_state(
                    "Historia jest pusta",
                    "Przytrzymaj skrót dyktowania i wypowiedz pierwsze zdanie — wpisy pojawią się tutaj.",
                )
            )
            self.history_rows.addStretch()
            self.clear_history_button.setEnabled(False)
            return

        self.clear_history_button.setEnabled(True)
        for index, entry in enumerate(self._history[:20]):
            text = entry.get("text", "") if isinstance(entry, dict) else str(entry)
            row = QFrame()
            row.setObjectName("groupPanel")
            line = QHBoxLayout(row)
            line.setContentsMargins(14, 10, 8, 10)
            line.setSpacing(6)
            label = QLabel(text)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            copy = QToolButton()
            copy.setObjectName("ghostButton")
            copy.setToolTip("Kopiuj do schowka")
            copy.setFixedSize(28, 28)
            copy.setIcon(vector_icon("copy", self._palette.text_secondary, 14))
            copy.setCursor(Qt.CursorShape.PointingHandCursor)
            copy.clicked.connect(lambda _checked=False, value=text: self.copy_requested.emit(value))
            delete = QToolButton()
            delete.setObjectName("ghostButton")
            delete.setToolTip("Usuń wpis")
            delete.setFixedSize(28, 28)
            delete.setIcon(vector_icon("trash", self._palette.text_muted, 14))
            delete.setCursor(Qt.CursorShape.PointingHandCursor)
            delete.clicked.connect(lambda _checked=False, value=index: self.delete_history_requested.emit(value))
            line.addWidget(label, 1)
            line.addWidget(copy)
            line.addWidget(delete)
            row.setProperty("filter_text", text.casefold())
            self.history_rows.addWidget(row)
        self.history_rows.addStretch()
        self._filter_history(self.history_search.text())

    def _filter_history(self, query: str) -> None:
        needle = query.casefold().strip()
        for i in range(self.history_rows.count()):
            widget = self.history_rows.itemAt(i).widget()
            if widget and widget.property("filter_text") is not None:
                widget.setVisible(needle in widget.property("filter_text"))

    def set_hotkey(self, name: str) -> None:
        self.hotkey_button.setText(GlobalHotkeyLabel(name))

    def set_edit_hotkey(self, name: str) -> None:
        self.edit_hotkey_button.setText(GlobalHotkeyLabel(name))

    def set_capture_hint(self) -> None:
        self.hotkey_button.setText("Naciśnij…")

    def set_edit_capture_hint(self) -> None:
        self.edit_hotkey_button.setText("Naciśnij…")

    def set_stats(self, stats: dict) -> None:
        if not hasattr(self, "stats_latency_label"):
            return
        clean = sanitize_stats(stats)
        self._stat_dictations_val.setText(str(clean["total_dictations"]))
        self._stat_words_val.setText(str(clean["total_words"]))
        self._stat_time_val.setText(format_saved_time(clean["saved_seconds"]))
        self.stats_summary_label.setText(
            f"Dyktowania: {clean['total_dictations']} · Słowa: {clean['total_words']} · "
            f"Zaoszczędzony czas: {format_saved_time(clean['saved_seconds'])}"
        )
        self.stats_latency_label.setText(format_model_latency_summary(clean))

    def set_model_status(self, ready: bool, error: bool = False, detail: str = "") -> None:
        self._model_ready = ready
        self._model_error = error
        if ready:
            self.status_button.setText("Gotowy")
            self.status_button.setToolTip(f"Model gotowy ({detail})" if detail else "Model gotowy")
        elif error:
            self.status_button.setText("Błąd modelu")
            self.status_button.setToolTip("Błąd ładowania modelu — kliknij, aby ponowić")
        else:
            self.status_button.setText("Ładowanie…")
            self.status_button.setToolTip("Pobieranie lub ładowanie modelu w tle")

        if hasattr(self, "model_progress"):
            self.model_progress.setVisible((not ready) and (not error))
        if hasattr(self, "model_status_label"):
            if ready:
                suffix = f" · {detail}" if detail else ""
                self.model_status_label.setText(f"Gotowy{suffix}")
            elif error:
                self.model_status_label.setText("Model niedostępny — kliknij status w pasku tytułu, aby ponowić.")
            else:
                self.model_status_label.setText("Pobieranie lub ładowanie modelu w tle…")

    def set_version_info(self, version_text: str, log_path_text: str = "") -> None:
        if hasattr(self, "version_label"):
            self.version_label.setText(version_text)
        if hasattr(self, "sidebar_version_label"):
            short = version_text.split("·")[0].strip()
            self.sidebar_version_label.setText(short)
        if log_path_text and hasattr(self, "log_path_label"):
            self.log_path_label.setText(f"Plik logu: {log_path_text}")

    def set_banner(self, message: str, severity: str = "info") -> None:
        text = (message or "").strip()
        if not text:
            self.banner_frame.setVisible(False)
            self._banner_holder.setVisible(False)
            return
        self.banner_label.setText(text)
        self.banner_frame.setProperty("severity", severity)
        self.banner_frame.style().unpolish(self.banner_frame)
        self.banner_frame.style().polish(self.banner_frame)
        self.banner_frame.setVisible(True)
        self._banner_holder.setVisible(True)

    def set_update_available(self, available: bool) -> None:
        self.update_button.setText("Zainstaluj aktualizację" if available else "Sprawdź aktualizacje")

    def set_update_busy(self, busy: bool, status_text: str | None = None) -> None:
        self.update_button.setEnabled(not busy)
        if hasattr(self, "full_update_button"):
            self.full_update_button.setEnabled(not busy)
        if not busy and hasattr(self, "update_progress_bar"):
            self.update_progress_bar.setVisible(False)
        if status_text is not None:
            self.update_status_label.setText(status_text)

    def set_update_progress(self, percent: int | None, status_text: str | None = None) -> None:
        if hasattr(self, "update_progress_bar"):
            if percent is None:
                self.update_progress_bar.setVisible(False)
                self.update_progress_bar.setValue(0)
            else:
                self.update_progress_bar.setVisible(True)
                self.update_progress_bar.setValue(max(0, min(100, int(percent))))
        if status_text is not None:
            self.update_status_label.setText(status_text)

    def set_update_status(self, status_text: str) -> None:
        self.update_status_label.setText(status_text)

    def set_undo_available(self, available: bool) -> None:
        self._undo_enabled = available
        self.undo_button.setEnabled(available)

    def set_profile_status(self, app_name: str, active: bool) -> None:
        self.profile_label.setText(f"Aktywny profil: {app_name}" if active else f"Profil globalny · {app_name}")
        self.profile_save_button.setEnabled(bool(app_name))
        self.profile_delete_button.setEnabled(active)


def GlobalHotkeyLabel(name: str) -> str:
    return format_hotkey_label(name)
