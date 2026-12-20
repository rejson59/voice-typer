"""Drag-and-drop offline audio/video file transcription dialog (TXT, Markdown, SRT)."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .icons import app_icon as tray_icon
from .media_transcribe import (
    SUPPORTED_MEDIA_EXTENSIONS,
    TranscriptSegment,
    format_as_markdown,
    format_as_srt,
    format_as_txt,
    transcribe_media_file,
)
from .theme import DARK_PALETTE, ThemePalette
from .window_chrome import CustomTitleBar, FramelessChromeHelper


class FileTranscribeDialog(QDialog):
    """Transcribe local audio or video files offline and export to TXT, Markdown, or SRT."""

    _progress_signal = Signal(int, str)
    _finished_signal = Signal(object, str)

    def __init__(
        self,
        engine_provider,
        *,
        default_language: str = "pl",
        context_terms_provider=None,
        postprocess_fn=None,
        parent=None,
        palette: ThemePalette | None = None,
    ):
        super().__init__(parent)
        self._engine_provider = engine_provider
        self._context_terms_provider = context_terms_provider
        self._postprocess_fn = postprocess_fn
        self._palette = palette or (getattr(parent, "_palette", None) if parent else None) or DARK_PALETTE
        self._selected_path: Path | None = None
        self._segments: list[TranscriptSegment] = []
        self._busy = False
        self._cancel_event: threading.Event | None = None
        self._active_format = "txt"

        self.setAcceptDrops(True)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle("VoiceTyper — Transkrypcja pliku audio/wideo")
        self.setWindowIcon(tray_icon())
        self.setMinimumSize(640, 520)
        self.resize(700, 570)
        self.setAutoFillBackground(True)

        self._progress_signal.connect(self._on_progress, Qt.ConnectionType.QueuedConnection)
        self._finished_signal.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)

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
            "Transkrypcja pliku audio / wideo",
            show_minimize=False,
            show_maximize=True,
            show_status=False,
            palette=self._palette,
        )
        self.title_bar.close_requested.connect(self.close)
        shell_layout.addWidget(self.title_bar)

        body = QVBoxLayout()
        body.setContentsMargins(24, 16, 24, 20)
        body.setSpacing(12)

        drop_card = QFrame()
        drop_card.setObjectName("groupPanel")
        dl = QHBoxLayout(drop_card)
        dl.setContentsMargins(16, 12, 16, 12)
        dl.setSpacing(12)

        self.file_label = QLabel("Upuść tutaj plik MP3, WAV, M4A, OGG, MP4 lub MKV — albo wybierz z dysku.")
        self.file_label.setTextFormat(Qt.TextFormat.PlainText)
        self.file_label.setWordWrap(True)
        dl.addWidget(self.file_label, 1)

        self.browse_button = QPushButton("Wybierz plik…")
        self.browse_button.setFixedHeight(32)
        self.browse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_button.clicked.connect(self._choose_file)
        dl.addWidget(self.browse_button)
        body.addWidget(drop_card)

        controls = QHBoxLayout()
        controls.setSpacing(10)
        controls.addWidget(QLabel("Język:"))
        self.lang_combo = QComboBox()
        self.lang_combo.setFixedWidth(130)
        self.lang_combo.addItem("Polski", "pl")
        self.lang_combo.addItem("English", "en")
        self.lang_combo.addItem("Automatyczny", "auto")
        lang_idx = self.lang_combo.findData(default_language)
        self.lang_combo.setCurrentIndex(lang_idx if lang_idx >= 0 else 0)
        controls.addWidget(self.lang_combo)

        controls.addStretch(1)

        self.start_button = QPushButton("Transkrybuj plik")
        self.start_button.setObjectName("primaryButton")
        self.start_button.setFixedHeight(34)
        self.start_button.setEnabled(False)
        self.start_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_button.clicked.connect(self._start_or_cancel)
        controls.addWidget(self.start_button)
        body.addLayout(controls)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        body.addWidget(self.progress_bar)

        self.status_label = QLabel("Gotowy — rozpoznawanie odbywa się całkowicie lokalnie z aktywnym silnikiem mowy.")
        self.status_label.setObjectName("hint")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        body.addWidget(self.status_label)

        fmt_row = QHBoxLayout()
        fmt_row.setSpacing(6)
        self.format_buttons: dict[str, QPushButton] = {}
        for key, label in (("txt", "Tekst (.txt)"), ("md", "Markdown z czasami (.md)"), ("srt", "Napisy (.srt)")):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setFixedHeight(30)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, f=key: self._set_format(f))
            self.format_buttons[key] = btn
            fmt_row.addWidget(btn)
        fmt_row.addStretch(1)
        body.addLayout(fmt_row)

        self.output_edit = QPlainTextEdit()
        self.output_edit.setPlaceholderText("Tutaj pojawi się gotowa transkrypcja…")
        body.addWidget(self.output_edit, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.copy_button = QPushButton("Kopiuj wynik")
        self.copy_button.setFixedHeight(32)
        self.copy_button.setEnabled(False)
        self.copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_button.clicked.connect(self._copy_output)
        self.save_button = QPushButton("Zapisz jako…")
        self.save_button.setObjectName("primaryButton")
        self.save_button.setFixedHeight(32)
        self.save_button.setEnabled(False)
        self.save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_button.clicked.connect(self._save_output)
        footer.addWidget(self.copy_button)
        footer.addWidget(self.save_button)
        footer.addStretch(1)
        close_btn = QPushButton("Zamknij")
        close_btn.setFixedHeight(32)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close)
        footer.addWidget(close_btn)
        body.addLayout(footer)

        shell_layout.addLayout(body, 1)
        outer.addWidget(self._shell)

        self._chrome = FramelessChromeHelper(self, self.title_bar, resizable=True)
        self._set_format("txt")
        self.apply_theme(self._palette)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in SUPPORTED_MEDIA_EXTENSIONS:
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            if url.isLocalFile():
                candidate = Path(url.toLocalFile())
                if candidate.suffix.lower() in SUPPORTED_MEDIA_EXTENSIONS:
                    self._set_file(candidate)
                    event.acceptProposedAction()
                    return

    def _choose_file(self) -> None:
        exts = " ".join(f"*{ext}" for ext in SUPPORTED_MEDIA_EXTENSIONS)
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Wybierz plik audio lub wideo",
            "",
            f"Pliki audio i wideo ({exts});;Wszystkie pliki (*.*)",
        )
        if chosen:
            self._set_file(Path(chosen))

    def _set_file(self, path: Path) -> None:
        self._selected_path = path
        self.file_label.setText(f"Wybrany plik: {path.name} ({path.parent})")
        if not self._busy:
            self.start_button.setEnabled(True)
            self.status_label.setText("Kliknij „Transkrybuj plik”, aby rozpocząć rozpoznawanie offline.")

    def _set_format(self, fmt: str) -> None:
        self._active_format = fmt
        for key, btn in self.format_buttons.items():
            btn.setChecked(key == fmt)
        self._render_output()

    def _render_output(self) -> None:
        if not self._segments:
            return
        title = self._selected_path.stem if self._selected_path else "Transkrypcja"
        if self._active_format == "md":
            text = format_as_markdown(self._segments, title=title)
        elif self._active_format == "srt":
            text = format_as_srt(self._segments)
        else:
            text = format_as_txt(self._segments)
        self.output_edit.setPlainText(text)

    def _start_or_cancel(self) -> None:
        if self._busy:
            if self._cancel_event is not None:
                self._cancel_event.set()
            self.status_label.setText("Zatrzymywanie po bieżącym fragmencie…")
            return
        if self._selected_path is None:
            return
        engine = self._engine_provider()
        if engine is None:
            self.status_label.setText("Silnik mowy jeszcze się ładuje — spróbuj za chwilę.")
            return

        self._busy = True
        self._segments = []
        self._cancel_event = threading.Event()
        self.output_edit.clear()
        self.progress_bar.setValue(0)
        self.browse_button.setEnabled(False)
        self.lang_combo.setEnabled(False)
        self.copy_button.setEnabled(False)
        self.save_button.setEnabled(False)
        self.start_button.setText("Anuluj")

        file_path = self._selected_path
        language = self.lang_combo.currentData()
        context_terms = self._context_terms_provider() if callable(self._context_terms_provider) else None
        cancel_ev = self._cancel_event

        def worker():
            try:
                segments = transcribe_media_file(
                    file_path,
                    engine,
                    language=language,
                    context_terms=context_terms,
                    postprocess_fn=self._postprocess_fn,
                    progress_callback=lambda pct, msg: self._progress_signal.emit(pct, msg),
                    cancel_event=cancel_ev,
                )
                self._finished_signal.emit(segments, "")
            except Exception as exc:
                self._finished_signal.emit([], str(exc))

        threading.Thread(target=worker, name="VoiceTyper-file-transcribe", daemon=True).start()

    def _on_progress(self, percent: int, message: str) -> None:
        self.progress_bar.setValue(max(0, min(100, percent)))
        self.status_label.setText(message)

    def _on_finished(self, segments: list[TranscriptSegment], error: str) -> None:
        self._busy = False
        self.browse_button.setEnabled(True)
        self.lang_combo.setEnabled(True)
        self.start_button.setText("Transkrybuj plik")
        self.start_button.setEnabled(self._selected_path is not None)
        if error:
            self.status_label.setText(f"Błąd transkrypcji: {error}")
            return
        self._segments = list(segments or [])
        self._render_output()
        has_text = bool(self._segments)
        self.copy_button.setEnabled(has_text)
        self.save_button.setEnabled(has_text)
        if not has_text and not (self._cancel_event and self._cancel_event.is_set()):
            self.status_label.setText("Nie wykryto mowy w wybranym pliku.")

    def _copy_output(self) -> None:
        text = self.output_edit.toPlainText()
        if text:
            QApplication.clipboard().setText(text)
            self.status_label.setText("Skopiowano wynik do schowka.")

    def _save_output(self) -> None:
        text = self.output_edit.toPlainText()
        if not text:
            return
        stem = self._selected_path.stem if self._selected_path else "transkrypcja"
        filters = {
            "txt": ("Plik tekstowy (*.txt)", ".txt"),
            "md": ("Dokument Markdown (*.md)", ".md"),
            "srt": ("Napisy SubRip (*.srt)", ".srt"),
        }
        flt, ext = filters.get(self._active_format, ("Plik tekstowy (*.txt)", ".txt"))
        default_dir = str(self._selected_path.parent) if self._selected_path else ""
        target, _ = QFileDialog.getSaveFileName(
            self,
            "Zapisz transkrypcję",
            str(Path(default_dir) / f"{stem}{ext}") if default_dir else f"{stem}{ext}",
            f"{flt};;Wszystkie pliki (*.*)",
        )
        if not target:
            return
        try:
            Path(target).write_text(text, encoding="utf-8")
            self.status_label.setText(f"Zapisano do: {target}")
        except OSError as exc:
            self.status_label.setText(f"Nie udało się zapisać pliku: {exc}")

    def closeEvent(self, event) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
        super().closeEvent(event)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.title_bar.apply_theme(palette)
        self._chrome.apply_dwm(palette.is_dark)
