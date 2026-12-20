"""First-run 3-step onboarding wizard (microphone calibration, Parakeet v3 setup, live test)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .icons import app_icon as tray_icon
from .theme import DARK_PALETTE, ThemePalette
from .window_chrome import CustomTitleBar, FramelessChromeHelper


class OnboardingWizardDialog(QDialog):
    """Guided 3-step welcome wizard for new VoiceTyper installations."""

    microphone_changed = Signal(object)
    microphone_test_requested = Signal(bool)
    calibrate_mic_requested = Signal()
    parakeet_requested = Signal()
    autostart_changed = Signal(bool)
    finished_onboarding = Signal()

    def __init__(
        self,
        settings: dict,
        devices: list[tuple[str, int]],
        parent=None,
        palette: ThemePalette | None = None,
    ):
        super().__init__(parent)
        self._palette = palette or (getattr(parent, "_palette", None) if parent else None) or DARK_PALETTE
        self._test_on = False
        self._devices = list(devices)
        self._step = 0
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle("VoiceTyper — Pierwsze kroki")
        self.setWindowIcon(tray_icon())
        self.setMinimumSize(580, 470)
        self.resize(620, 510)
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
            "Witaj w VoiceTyper",
            show_minimize=False,
            show_maximize=False,
            show_status=False,
            palette=self._palette,
        )
        self.title_bar.close_requested.connect(self._finish_and_close)
        shell_layout.addWidget(self.title_bar)

        body = QVBoxLayout()
        body.setContentsMargins(28, 18, 28, 22)
        body.setSpacing(14)

        self.step_label = QLabel("Krok 1 z 3 · Mikrofon i kalibracja")
        self.step_label.setObjectName("sectionTitle")
        self.step_label.setTextFormat(Qt.TextFormat.PlainText)
        body.addWidget(self.step_label)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_step_mic(settings))
        self.stack.addWidget(self._build_step_model(settings))
        self.stack.addWidget(self._build_step_try(settings))
        body.addWidget(self.stack, 1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        self.skip_button = QPushButton("Pomiń kreator")
        self.skip_button.setFixedHeight(34)
        self.skip_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.skip_button.clicked.connect(self._finish_and_close)
        footer.addWidget(self.skip_button)

        footer.addStretch(1)

        self.back_button = QPushButton("Wstecz")
        self.back_button.setFixedHeight(34)
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.clicked.connect(self._prev_step)
        footer.addWidget(self.back_button)

        self.next_button = QPushButton("Dalej")
        self.next_button.setObjectName("primaryButton")
        self.next_button.setFixedHeight(34)
        self.next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_button.clicked.connect(self._next_step)
        footer.addWidget(self.next_button)
        body.addLayout(footer)

        shell_layout.addLayout(body, 1)
        outer.addWidget(self._shell)

        self._chrome = FramelessChromeHelper(self, self.title_bar, resizable=False)
        self._sync_step_ui()
        self.apply_theme(self._palette)

    def _build_step_mic(self, settings: dict) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(14)

        title = QLabel("Sprawdź mikrofon i wycisz szum tła")
        title.setObjectName("pageTitle")
        title.setTextFormat(Qt.TextFormat.PlainText)
        sub = QLabel(
            "Wybierz mikrofon, którego używasz na co dzień. 2-sekundowa kalibracja "
            "zmierzy szum pokoju, aby VoiceTyper nie ucinał cichych końcówek słów."
        )
        sub.setObjectName("pageSubtitle")
        sub.setTextFormat(Qt.TextFormat.PlainText)
        sub.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(sub)

        card = QFrame()
        card.setObjectName("groupPanel")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(12)

        mic_row = QHBoxLayout()
        mic_row.setSpacing(10)
        mic_lbl = QLabel("Mikrofon:")
        self.mic_combo = QComboBox()
        self.mic_combo.addItem("Domyślny (systemowy)", None)
        selected_mic = settings.get("microphone")
        for name, _idx in self._devices:
            self.mic_combo.addItem(name, name)
        idx = self.mic_combo.findData(selected_mic)
        self.mic_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.mic_combo.currentIndexChanged.connect(
            lambda _i: self.microphone_changed.emit(self.mic_combo.currentData())
        )
        mic_row.addWidget(mic_lbl)
        mic_row.addWidget(self.mic_combo, 1)
        cl.addLayout(mic_row)

        self.level_bar = QProgressBar()
        self.level_bar.setRange(0, 100)
        self.level_bar.setValue(0)
        self.level_bar.setTextVisible(False)
        self.level_bar.setFixedHeight(8)
        cl.addWidget(self.level_bar)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.test_mic_btn = QPushButton("Testuj mikrofon")
        self.test_mic_btn.setFixedHeight(32)
        self.test_mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_mic_btn.clicked.connect(self._toggle_mic_test)
        self.calibrate_btn = QPushButton("Skalibruj szum tła (2 s)")
        self.calibrate_btn.setObjectName("primaryButton")
        self.calibrate_btn.setFixedHeight(32)
        self.calibrate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.calibrate_btn.clicked.connect(lambda _checked=False: self.calibrate_mic_requested.emit())
        btn_row.addWidget(self.test_mic_btn)
        btn_row.addWidget(self.calibrate_btn)
        btn_row.addStretch(1)
        cl.addLayout(btn_row)

        self.mic_status_label = QLabel("Kliknij „Testuj mikrofon” i powiedz kilka słów albo skalibruj ciszę w pokoju.")
        self.mic_status_label.setObjectName("hint")
        self.mic_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.mic_status_label.setWordWrap(True)
        cl.addWidget(self.mic_status_label)

        layout.addWidget(card)
        layout.addStretch(1)
        return page

    def _build_step_model(self, settings: dict) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(14)

        title = QLabel("Wybierz lokalny silnik mowy")
        title.setObjectName("pageTitle")
        title.setTextFormat(Qt.TextFormat.PlainText)
        sub = QLabel(
            "Instalator zawiera lekki model offline „tiny”. Dla najlepszej jakości po polsku "
            "i 4–10× szybszego pisania na żywo polecamy jednorazowe pobranie „parakeet-v3”."
        )
        sub.setObjectName("pageSubtitle")
        sub.setTextFormat(Qt.TextFormat.PlainText)
        sub.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(sub)

        rec_card = QFrame()
        rec_card.setObjectName("groupPanel")
        rl = QVBoxLayout(rec_card)
        rl.setContentsMargins(16, 14, 16, 14)
        rl.setSpacing(10)

        rec_title = QLabel("Polecany: parakeet-v3 (NVIDIA Parakeet TDT 0.6B v3 · ONNX INT8)")
        rec_title.setObjectName("sectionTitle")
        rec_title.setTextFormat(Qt.TextFormat.PlainText)
        rec_desc = QLabel(
            "100% offline po pobraniu (~640 MB). Świetna polska interpunkcja i odmiana, "
            "błyskawiczne działanie na samym CPU bez karty graficznej."
        )
        rec_desc.setObjectName("hint")
        rec_desc.setTextFormat(Qt.TextFormat.PlainText)
        rec_desc.setWordWrap(True)
        rl.addWidget(rec_title)
        rl.addWidget(rec_desc)

        self.parakeet_button = QPushButton("Pobierz i włącz parakeet-v3 (~640 MB)")
        self.parakeet_button.setObjectName("primaryButton")
        self.parakeet_button.setFixedHeight(36)
        self.parakeet_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.parakeet_button.clicked.connect(self._request_parakeet)
        rl.addWidget(self.parakeet_button)

        self.model_progress = QProgressBar()
        self.model_progress.setRange(0, 0)
        self.model_progress.setTextVisible(False)
        self.model_progress.setFixedHeight(6)
        self.model_progress.setVisible(False)
        rl.addWidget(self.model_progress)

        current_model = str(settings.get("model", "tiny"))
        initial_note = (
            "Model parakeet-v3 jest już aktywny!"
            if current_model == "parakeet-v3"
            else f"Aktualny model: {current_model} (możesz też pozostać przy nim i kliknąć Dalej)."
        )
        if current_model == "parakeet-v3":
            self.parakeet_button.setEnabled(False)
            self.parakeet_button.setText("parakeet-v3 jest już aktywny")

        self.model_status_label = QLabel(initial_note)
        self.model_status_label.setObjectName("hint")
        self.model_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.model_status_label.setWordWrap(True)
        rl.addWidget(self.model_status_label)

        layout.addWidget(rec_card)
        layout.addStretch(1)
        return page

    def _build_step_try(self, settings: dict) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(14)

        hotkey = str(settings.get("hotkey", "f9")).upper()
        title = QLabel("Wypróbuj dyktowanie na żywo")
        title.setObjectName("pageTitle")
        title.setTextFormat(Qt.TextFormat.PlainText)
        sub = QLabel(
            f"Kliknij w pole poniżej, przytrzymaj klawisz {hotkey}, powiedz jedno zdanie po polsku "
            f"i puść {hotkey}. Tekst wpisze się prosto w kursor."
        )
        sub.setObjectName("pageSubtitle")
        sub.setTextFormat(Qt.TextFormat.PlainText)
        sub.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(sub)

        self.sandbox_edit = QPlainTextEdit()
        self.sandbox_edit.setPlaceholderText(
            f"Kliknij tutaj, przytrzymaj {hotkey} i powiedz np.: „Cześć, testuję nowe dyktowanie w VoiceTyper.”"
        )
        self.sandbox_edit.setMinimumHeight(130)
        layout.addWidget(self.sandbox_edit, 1)

        self.autostart_check = QCheckBox("Uruchamiaj VoiceTyper automatycznie przy starcie Windows (w zasobniku)")
        self.autostart_check.setChecked(bool(settings.get("autostart", False)))
        self.autostart_check.toggled.connect(lambda v: self.autostart_changed.emit(bool(v)))
        layout.addWidget(self.autostart_check)
        return page

    def _toggle_mic_test(self) -> None:
        self._test_on = not self._test_on
        self.test_mic_btn.setText("Zatrzymaj test" if self._test_on else "Testuj mikrofon")
        self.microphone_test_requested.emit(self._test_on)

    def _request_parakeet(self) -> None:
        self.parakeet_button.setEnabled(False)
        self.parakeet_button.setText("Pobieranie i ładowanie parakeet-v3…")
        self.model_progress.setVisible(True)
        self.model_status_label.setText("Trwa jednorazowe pobieranie wag parakeet-v3 (~640 MB) w tle…")
        self.parakeet_requested.emit()

    def set_level(self, level: float) -> None:
        self.level_bar.setValue(max(0, min(100, int(round(level * 100)))))

    def set_microphone_testing(self, active: bool) -> None:
        self._test_on = active
        self.test_mic_btn.setText("Zatrzymaj test" if active else "Testuj mikrofon")
        if not active:
            self.level_bar.setValue(0)

    def set_calibration_status(self, message: str, busy: bool = False) -> None:
        self.calibrate_btn.setEnabled(not busy)
        self.mic_status_label.setText(message)

    def set_model_status(self, model_name: str, ready: bool, message: str = "") -> None:
        self.model_progress.setVisible(not ready and model_name == "parakeet-v3")
        if ready and model_name == "parakeet-v3":
            self.parakeet_button.setEnabled(False)
            self.parakeet_button.setText("parakeet-v3 gotowy do pracy")
            self.model_status_label.setText(message or "Model parakeet-v3 został pobrany i załadowany.")
        elif ready:
            self.parakeet_button.setEnabled(True)
            self.parakeet_button.setText("Pobierz i włącz parakeet-v3 (~640 MB)")
            self.model_status_label.setText(message or f"Aktywny model: {model_name}")
        elif message:
            self.parakeet_button.setEnabled(True)
            self.parakeet_button.setText("Spróbuj ponownie pobrać parakeet-v3")
            self.model_status_label.setText(message)

    def _sync_step_ui(self) -> None:
        titles = (
            "Krok 1 z 3 · Mikrofon i kalibracja",
            "Krok 2 z 3 · Silnik mowy",
            "Krok 3 z 3 · Wypróbuj dyktowanie",
        )
        self.step_label.setText(titles[self._step])
        self.stack.setCurrentIndex(self._step)
        self.back_button.setVisible(self._step > 0)
        self.next_button.setText("Zakończ" if self._step == 2 else "Dalej")

    def _prev_step(self) -> None:
        if self._step > 0:
            self._step -= 1
            self._sync_step_ui()

    def _next_step(self) -> None:
        if self._step == 0 and self._test_on:
            self._toggle_mic_test()
        if self._step < 2:
            self._step += 1
            self._sync_step_ui()
            if self._step == 2:
                self.sandbox_edit.setFocus()
            return
        self._finish_and_close()

    def _finish_and_close(self) -> None:
        if self._test_on:
            self._toggle_mic_test()
        self.finished_onboarding.emit()
        self.close()

    def closeEvent(self, event) -> None:
        if self._test_on:
            self._test_on = False
            self.microphone_test_requested.emit(False)
        super().closeEvent(event)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.title_bar.apply_theme(palette)
        self._chrome.apply_dwm(palette.is_dark)
