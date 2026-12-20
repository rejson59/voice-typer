"""VoiceTyper desktop orchestration: tray, audio, recognition, safety and updates."""
from __future__ import annotations

import ctypes
import gc
import json
import os
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
import platform
import subprocess
import sys
import threading
import time
from pathlib import Path

if sys.platform == "win32":
    import win32api
    import win32con
    import win32gui
    import win32process
    import winreg
else:
    win32api = None
    win32con = None
    win32gui = None
    win32process = None
    winreg = None

from PySide6.QtCore import QObject, Signal, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox, QSystemTrayIcon

from . import __version__
from .ai_polish import (
    DEFAULT_OLLAMA_URL,
    DEFAULT_OPENAI_COMPAT_URL,
    ai_provider_missing_hint,
    detect_app_category,
    discover_ollama_models,
    discover_openai_models,
    is_ai_provider_configured,
    polish_transcript,
    rewrite_selection,
    validate_ai_base_url,
)
from .audio import AudioCapture
from .audio_fx import AudioDucker, play_cue
from .clipboard import ClipboardPaster
from .code_sync import (
    CodeSyncPlan,
    apply_code_update,
    code_updates_root,
    collect_local_source_hashes,
    fetch_main_tree,
    load_active_overlay_manifest,
    load_overlay_state,
    mark_overlay_healthy,
    plan_code_sync,
)
from .config import DEFAULTS, SettingsStore, app_directory, resolve_capture_options
from .benchmark import word_error_rate
from .deepgram_stream import DeepgramLiveSession
from .file_transcribe_dialog import FileTranscribeDialog
from .hotkeys import GlobalHotkey
from .icons import app_icon, vector_icon
from .live_typing import (
    LocalAgreementStabilizer,
    RealtimeLiveSession,
    UnicodeTyper,
    compute_live_diff,
    format_live_segment,
)
from .logging_setup import (
    ensure_stdio_streams,
    get_log_file_path,
    get_logger,
    open_log_file,
    open_log_folder,
)
from .onboarding import OnboardingWizardDialog
from .postprocess import apply_customizations, apply_format, clean_transcript
from .snippets import SAMPLE_SNIPPETS, apply_voice_snippets
from .streaming import (
    SpeechChunker,
    StreamingTranscriber,
    format_incremental_paste,
    join_chunk_transcripts,
)
from .stt import DEEPGRAM_MODEL_ID, GROQ_MODEL_ID, PARAKEET_MODEL_ID, SpeechEngine
from .theme import apply_application_theme, get_palette, resolve_theme_name
from .voice_commands import apply_voice_commands
from .targeting import (
    focused_caret_bounds,
    focused_text_bounds,
    physical_point_to_logical,
    physical_rect_to_logical,
)
from .ui import ModelBenchmarkDialog, Pill, PreviewDialog, SettingsWindow
from .vad import SpeechActivityDetector, calibrate_noise_floor, vad_status_summary
from .updater import (
    DEFAULT_UPDATE_SOURCE_URL,
    download_installer,
    fetch_manifest_update,
    fetch_releases,
    format_update_error,
    schedule_app_restart,
    schedule_installer_after_exit,
    select_latest_release,
    validate_release_url,
)

LOGGER = get_logger("voicetyper.app")


class Signals(QObject):
    key_pressed = Signal()
    key_released = Signal()
    edit_key_pressed = Signal()
    edit_key_released = Signal()
    escape = Signal()
    key_captured = Signal(str)
    edit_key_captured = Signal(str)
    key_capture_cancelled = Signal()
    show_settings = Signal()
    level = Signal(float)
    model_ready = Signal(int, bool, str)
    model_switched = Signal(int, object, str, str)
    transcript = Signal(str, str)
    ai_edit_ready = Signal(int, str, str)
    live_polish_ready = Signal(int, str, int, bool, bool, int)
    partial_text = Signal(int, str)
    stream_chunk = Signal(int, int, str)
    stream_finished = Signal(int, str)
    live_partial = Signal(int, int, str)
    live_commit = Signal(int, int, str)
    live_reconcile = Signal(int, str)
    live_finished = Signal(int, str)
    silence_progress = Signal(int, float)
    auto_stop = Signal(int)
    mic_calibrated = Signal(bool, float, float, str)
    retranscribe_ready = Signal(str, str)
    vad_status_ready = Signal(bool, str)
    pill_reposition = Signal(int, int, int)
    paste_complete = Signal(str, str)
    update_check = Signal(str, str, str)
    update_progress = Signal(int)
    benchmark_progress = Signal(str)
    benchmark_finished = Signal(object, str, str)
    ai_models_discovered = Signal(object, str)


class _NoopHotkeys:
    """Disable OS-level keyboard hooks during a UI startup smoke test."""
    def __init__(self, *_args, **_kwargs):
        pass

    def set_hotkey(self, _hotkey):
        pass

    def set_edit_hotkey(self, _hotkey):
        pass

    def capture_next(self, _target: str = "hotkey"):
        pass

    def cancel_capture(self):
        return False

    def stop(self):
        pass


class VoiceTyperApp:
    def __init__(self, app: QApplication, smoke_test: bool = False):
        ensure_stdio_streams()
        self.app = app
        self.smoke_test = smoke_test
        self.store = SettingsStore()
        self.signals = Signals()
        initial_model = self.store.get("model", "tiny")
        self.engine = SpeechEngine(
            initial_model,
            api_key=self._api_key_for_model(initial_model),
        )
        self.preview_engine: SpeechEngine | None = None
        self.audio: AudioCapture | None = None
        self.test_audio: AudioCapture | None = None
        self.paster = ClipboardPaster()
        self.typer = UnicodeTyper()
        self.ducker = AudioDucker()
        self.state = "idle"
        self._target_hwnd: int | None = None
        self._last_app_key = ""
        self._last_app_name = ""
        self._capture_app_category = "default"
        self._recording_mode = "dictate"  # "dictate" or "ai_edit"
        self._ai_edit_selection = ""
        self._last_paste_hwnd: int | None = None
        self._last_paste_at = 0.0
        self._last_spacing_hwnd: int | None = None
        self._last_spacing_at = 0.0
        self._last_dictated_text = ""
        self._last_audio_samples = None
        self._last_audio_language = "pl"
        self._last_audio_format = "plain"
        self._last_audio_category = "default"
        self._retranscribing = False
        self._live_prefix_space = ""
        self._vad_status_label = "Detektor mowy: gotowy"
        self._diag_frame_counter = 0
        self._pending_press_enter = False
        self._pending_dialog: PreviewDialog | None = None
        self._transcript_handled = False
        self._model_loading = False
        self._model_load_generation = 0
        self._recording_generation = 0
        self._partial_busy = threading.Lock()
        self._chunker: SpeechChunker | None = None
        self._stream_transcriber: StreamingTranscriber | None = None
        self._live_session: RealtimeLiveSession | DeepgramLiveSession | None = None
        self._live_stabilizer = LocalAgreementStabilizer()
        self._stream_raw_pieces: list[str] = []
        self._capture_live_insert = False
        self._capture_gboard_live = False
        self._live_inserted_text = ""
        self._live_committed_text = ""
        self._live_last_partial_text = ""
        self._live_reconciled_text = ""
        self._calibrating_mic = False
        # Physical on-screen state owned exclusively by _paste_executor (FIFO single thread).
        self._typed_generation = 0
        self._typed_committed = ""
        self._typed_segment = ""
        self._typed_seg_id = -1
        self._paste_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="VoiceTyper-paste")
        self._uia_query_lock = threading.Lock()
        self._benchmark_capture: AudioCapture | None = None
        self._benchmark_samples = None
        self._benchmark_dialog: ModelBenchmarkDialog | None = None
        self._onboarding_dialog: OnboardingWizardDialog | None = None
        self._file_transcribe_dialog: FileTranscribeDialog | None = None
        self._benchmark_elapsed = 0
        self._benchmark_cancel = threading.Event()
        self._update_check_in_progress = False
        self._update_download_in_progress = False
        self._silent_update_check = False
        self._pending_code_plan: CodeSyncPlan | None = None
        self._update_plan_lock = threading.Lock()
        self._processing_started_at: float | None = None
        self._last_latency_ms: int | None = None

        # Apply the configured/system theme to QApplication before any window is
        # constructed so Windows never shows an unstyled white flash on startup.
        self._palette = apply_application_theme(self.app, str(self.store.get("theme", "system")))
        self._effective_theme = self._palette.name

        self._tray = QSystemTrayIcon(app_icon(), app)
        self._tray.setToolTip("VoiceTyper · gotowy do dyktowania")
        self._menu = QMenu()
        self._open_action = QAction("Otwórz VoiceTyper", self._menu)
        self._open_action.triggered.connect(self.open_settings)
        self._menu.addAction(self._open_action)

        self._dictate_action = QAction("Rozpocznij dyktowanie", self._menu)
        self._dictate_action.triggered.connect(self._tray_toggle_dictation)
        self._menu.addAction(self._dictate_action)

        self._recent_menu = self._menu.addMenu("Ostatnie dyktowania")
        self._transcribe_file_action = QAction("Transkrybuj plik audio / wideo…", self._menu)
        self._transcribe_file_action.triggered.connect(self._open_file_transcribe)
        self._menu.addAction(self._transcribe_file_action)

        self._retranscribe_action = QAction("Przelicz ostatnie nagranie", self._menu)
        self._retranscribe_action.setEnabled(False)
        self._retranscribe_action.triggered.connect(self._retranscribe_last_audio)
        self._menu.addAction(self._retranscribe_action)

        self._undo_action = QAction("Cofnij ostatnie wklejenie", self._menu)
        self._undo_action.triggered.connect(self._undo_last_paste)
        self._menu.addAction(self._undo_action)

        self._menu.addSeparator()
        self._settings_action = QAction("Ustawienia", self._menu)
        self._settings_action.triggered.connect(self.open_settings)
        self._menu.addAction(self._settings_action)

        self._updates_action = QAction("Sprawdź aktualizacje", self._menu)
        self._updates_action.triggered.connect(self._tray_check_updates)
        self._menu.addAction(self._updates_action)

        self._menu.addSeparator()
        self._quit_action = QAction("Zamknij całkowicie", self._menu)
        self._quit_action.triggered.connect(self.quit)
        self._menu.addAction(self._quit_action)

        self._refresh_tray_icons()
        self._refresh_recent_tray_menu()
        self._menu.aboutToShow.connect(self._refresh_tray_icons)
        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(self._tray_activated)
        self._tray.show()

        self.pill = Pill(self.store.get("pill_position"), palette=self._palette)
        self.pill.moved.connect(lambda x, y: self.store.set("pill_position", [x, y]))
        self.pill.hide()
        self._hide_timer = QTimer()
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.pill.dismiss)
        self._undo_timer = QTimer()
        self._undo_timer.setSingleShot(True)
        self._undo_timer.timeout.connect(self._expire_undo)
        self._partial_timer = QTimer()
        self._partial_timer.setInterval(3000)
        self._partial_timer.timeout.connect(self._make_partial_preview)
        self._benchmark_record_timer = QTimer()
        self._benchmark_record_timer.setInterval(1000)
        self._benchmark_record_timer.timeout.connect(self._benchmark_record_tick)
        self._theme_watch_timer = QTimer()
        self._theme_watch_timer.setInterval(4000)
        self._theme_watch_timer.timeout.connect(self._sync_system_theme)

        devices = [] if self.smoke_test else self._devices()
        self.settings = SettingsWindow(
            self.store.data,
            self.store.get("history", []),
            devices,
            palette=self._palette,
        )
        self.settings.hotkey_requested.connect(self._start_hotkey_capture)
        self.settings.edit_hotkey_requested.connect(self._start_edit_hotkey_capture)
        self.settings.edit_hotkey_clear_requested.connect(self._clear_edit_hotkey)
        self.settings.setting_changed.connect(self._set_setting)
        self.settings.microphone_test_requested.connect(self._toggle_microphone_test)
        self.settings.calibrate_mic_requested.connect(self._calibrate_microphone)
        self.settings.retranscribe_last_requested.connect(self._retranscribe_last_audio)
        self.settings.refresh_devices_requested.connect(self._refresh_devices)
        self.settings.copy_requested.connect(self._copy_history)
        self.settings.delete_history_requested.connect(self._delete_history)
        self.settings.clear_history_requested.connect(self._clear_history)
        self.settings.reset_stats_requested.connect(self._reset_stats)
        self.settings.undo_requested.connect(self._undo_last_paste)
        self.settings.dictionary_added.connect(self._add_dictionary_entry)
        self.settings.dictionary_removed.connect(self._remove_dictionary_entry)
        self.settings.snippet_added.connect(self._add_snippet)
        self.settings.snippet_removed.connect(self._remove_snippet)
        self.settings.sample_snippets_requested.connect(self._add_sample_snippets)
        self.settings.ai_discover_models_requested.connect(self._discover_ai_models)
        self.settings.file_transcribe_requested.connect(self._open_file_transcribe)
        self.settings.onboarding_requested.connect(self._open_onboarding)
        self.settings.diagnostics_requested.connect(self._export_diagnostics)
        self.settings.updates_requested.connect(self._check_updates)
        self.settings.full_update_requested.connect(self._check_release_updates)
        self.settings.reset_requested.connect(self._reset_settings)
        self.settings.profile_save_requested.connect(self._save_profile)
        self.settings.profile_delete_requested.connect(self._delete_profile)
        self.settings.retry_model_requested.connect(self._retry_model)
        self.settings.benchmark_requested.connect(self._open_benchmark)
        self.settings.window_geometry_changed.connect(self._save_window_geometry)
        self.settings.quit_requested.connect(self.quit)
        self.settings.open_log_requested.connect(self._open_log_file)
        self.settings.open_log_folder_requested.connect(self._open_log_folder)
        self.settings.closed.connect(self._on_settings_closed)
        self.settings.set_version_info(f"v{__version__} · {self._version_summary()}", str(get_log_file_path()))

        self.signals.key_pressed.connect(self._hotkey_pressed, Qt.ConnectionType.QueuedConnection)
        self.signals.key_released.connect(self._hotkey_released, Qt.ConnectionType.QueuedConnection)
        self.signals.edit_key_pressed.connect(self._edit_hotkey_pressed, Qt.ConnectionType.QueuedConnection)
        self.signals.edit_key_released.connect(self._edit_hotkey_released, Qt.ConnectionType.QueuedConnection)
        self.signals.escape.connect(self._escape, Qt.ConnectionType.QueuedConnection)
        self.signals.key_captured.connect(self._hotkey_captured, Qt.ConnectionType.QueuedConnection)
        self.signals.edit_key_captured.connect(self._edit_hotkey_captured, Qt.ConnectionType.QueuedConnection)
        self.signals.key_capture_cancelled.connect(self._hotkey_capture_cancelled, Qt.ConnectionType.QueuedConnection)
        self.signals.show_settings.connect(self.open_settings, Qt.ConnectionType.QueuedConnection)
        self.signals.level.connect(self._set_live_level, Qt.ConnectionType.QueuedConnection)
        self.signals.model_ready.connect(self._model_loaded, Qt.ConnectionType.QueuedConnection)
        self.signals.model_switched.connect(self._model_switched, Qt.ConnectionType.QueuedConnection)
        self.signals.transcript.connect(self._transcript_ready, Qt.ConnectionType.QueuedConnection)
        self.signals.ai_edit_ready.connect(self._ai_edit_ready, Qt.ConnectionType.QueuedConnection)
        self.signals.live_polish_ready.connect(self._on_live_polish_ready, Qt.ConnectionType.QueuedConnection)
        self.signals.partial_text.connect(self._show_partial_preview, Qt.ConnectionType.QueuedConnection)
        self.signals.stream_chunk.connect(self._on_stream_chunk, Qt.ConnectionType.QueuedConnection)
        self.signals.stream_finished.connect(self._on_stream_finished, Qt.ConnectionType.QueuedConnection)
        self.signals.live_partial.connect(self._on_live_partial, Qt.ConnectionType.QueuedConnection)
        self.signals.live_commit.connect(self._on_live_commit, Qt.ConnectionType.QueuedConnection)
        self.signals.live_reconcile.connect(self._on_live_reconcile, Qt.ConnectionType.QueuedConnection)
        self.signals.live_finished.connect(self._on_live_finished, Qt.ConnectionType.QueuedConnection)
        self.signals.silence_progress.connect(self._on_silence_progress, Qt.ConnectionType.QueuedConnection)
        self.signals.auto_stop.connect(self._on_auto_stop, Qt.ConnectionType.QueuedConnection)
        self.signals.mic_calibrated.connect(self._on_mic_calibrated, Qt.ConnectionType.QueuedConnection)
        self.signals.retranscribe_ready.connect(self._on_retranscribe_ready, Qt.ConnectionType.QueuedConnection)
        self.signals.vad_status_ready.connect(self._on_vad_status_ready, Qt.ConnectionType.QueuedConnection)
        self.signals.pill_reposition.connect(self._on_pill_reposition, Qt.ConnectionType.QueuedConnection)
        self.signals.paste_complete.connect(self._paste_complete, Qt.ConnectionType.QueuedConnection)
        self.signals.update_check.connect(self._update_result, Qt.ConnectionType.QueuedConnection)
        self.signals.update_progress.connect(self._update_progress, Qt.ConnectionType.QueuedConnection)
        self.signals.benchmark_progress.connect(self._benchmark_progress, Qt.ConnectionType.QueuedConnection)
        self.signals.benchmark_finished.connect(self._benchmark_finished, Qt.ConnectionType.QueuedConnection)
        self.signals.ai_models_discovered.connect(self._on_ai_models_discovered, Qt.ConnectionType.QueuedConnection)

        hotkey_type = _NoopHotkeys if self.smoke_test else GlobalHotkey
        self.hotkeys = hotkey_type(
            self.store.get("hotkey", "f9"),
            self.signals.key_pressed.emit,
            self.signals.key_released.emit,
            self.signals.escape.emit,
            self.signals.key_captured.emit,
            self.signals.key_capture_cancelled.emit,
            edit_hotkey=self.store.get("ai_edit_hotkey", "f10"),
            edit_pressed=self.signals.edit_key_pressed.emit,
            edit_released=self.signals.edit_key_released.emit,
            edit_captured=self.signals.edit_key_captured.emit,
        )
        if not self.smoke_test:
            self._theme_watch_timer.start()
            self._warm_model()
            try:
                self._write_autostart(bool(self.store.get("autostart", False)), persist=False)
            except OSError as exc:
                LOGGER.warning("Could not sync Windows autostart entry: %s", exc)
            if not self.store.get("onboarded", False):
                QTimer.singleShot(250, self._open_onboarding)
            elif not bool(self.store.get("start_minimized", True)):
                self.open_settings()
            if getattr(sys, "frozen", False):
                QTimer.singleShot(1500, self._confirm_overlay_healthy)
                if bool(self.store.get("auto_check_updates", True)):
                    QTimer.singleShot(12000, lambda: self._check_updates(silent=True))
            self.settings.set_update_status(self._version_summary())

    def _refresh_tray_icons(self) -> None:
        if not hasattr(self, "_open_action"):
            return
        palette = self._palette
        color = palette.text_secondary
        self._open_action.setIcon(vector_icon("sliders", color, size=15))
        self._dictate_action.setIcon(vector_icon("mic", palette.accent, size=15))
        self._recent_menu.setIcon(vector_icon("history", color, size=15))
        self._transcribe_file_action.setIcon(vector_icon("file_text", color, size=15))
        self._undo_action.setIcon(vector_icon("undo", color, size=15))
        self._settings_action.setIcon(vector_icon("settings", color, size=15))
        self._updates_action.setIcon(vector_icon("download", color, size=15))
        self._quit_action.setIcon(vector_icon("power", palette.danger, size=15))
        hotkey_label = str(self.store.get("hotkey", "f9")).upper()
        if self.state == "recording":
            self._dictate_action.setText(f"Zatrzymaj dyktowanie ({hotkey_label})")
        else:
            self._dictate_action.setText(f"Rozpocznij dyktowanie ({hotkey_label})")
        self._dictate_action.setEnabled(self.state in ("idle", "recording"))
        can_undo = bool(self._last_paste_hwnd and (time.monotonic() - self._last_paste_at <= 7))
        self._undo_action.setEnabled(can_undo)
        if hasattr(self, "settings") and self.settings.isVisible() and not self.settings.isMinimized():
            self._open_action.setText("Pokaż na wierzchu")
        else:
            self._open_action.setText("Otwórz VoiceTyper")

    def _apply_theme(self, requested: str) -> None:
        palette = get_palette(requested)
        self._palette = palette
        self._effective_theme = palette.name
        apply_application_theme(self.app, palette)
        self.pill.apply_theme(palette)
        self.settings.apply_theme(palette)
        if self._pending_dialog is not None:
            self._pending_dialog.apply_theme(palette)
        if self._benchmark_dialog is not None:
            self._benchmark_dialog.apply_theme(palette)
        if self._onboarding_dialog is not None:
            self._onboarding_dialog.apply_theme(palette)
        if self._file_transcribe_dialog is not None:
            self._file_transcribe_dialog.apply_theme(palette)
        self._refresh_tray_icons()

    def _sync_system_theme(self) -> None:
        if str(self.store.get("theme", "system")) != "system":
            return
        current = resolve_theme_name("system")
        if current != self._effective_theme:
            self._apply_theme("system")

    def _save_window_geometry(self, geometry: dict) -> None:
        try:
            self.store.set("window_geometry", geometry)
        except Exception as exc:
            LOGGER.warning("Could not persist window geometry: %s", exc)

    def _open_log_file(self) -> None:
        if not open_log_file():
            self.settings.set_banner("Nie udało się otworzyć pliku logu.", "error")

    def _open_log_folder(self) -> None:
        if not open_log_folder():
            self.settings.set_banner("Nie udało się otworzyć folderu logów.", "error")

    def _tray_toggle_dictation(self) -> None:
        if self.state == "recording":
            self._finish_recording()
        elif self.state == "idle":
            self._begin_recording()
        self._refresh_tray_icons()

    def _tray_check_updates(self) -> None:
        self.open_settings()
        self.settings.select_tab(4)
        self._check_updates(silent=False)

    @staticmethod
    def _devices():
        try:
            return AudioCapture.input_devices()
        except Exception:
            return []

    def _api_key_for_model(self, model_name: str) -> str:
        if model_name == GROQ_MODEL_ID:
            return str(self.store.get("groq_api_key", "")).strip()
        if model_name == DEEPGRAM_MODEL_ID:
            return str(self.store.get("deepgram_api_key", "")).strip()
        return ""

    def _play_cue(self, kind: str) -> None:
        if self.store.get("sound_cues", True):
            play_cue(kind)

    def _duck_audio_async(self) -> None:
        if self.store.get("duck_audio", False):
            threading.Thread(target=self.ducker.duck, name="VoiceTyper-duck", daemon=True).start()

    def _restore_audio_async(self) -> None:
        threading.Thread(target=self.ducker.restore, name="VoiceTyper-unduck", daemon=True).start()

    def _refresh_recent_tray_menu(self) -> None:
        if not hasattr(self, "_recent_menu"):
            return
        self._recent_menu.clear()
        rows = self.store.get("history", [])[:5]
        if not rows:
            empty = QAction("Brak ostatnich dyktowań", self._recent_menu)
            empty.setEnabled(False)
            self._recent_menu.addAction(empty)
            return
        for entry in rows:
            text = entry.get("text", "") if isinstance(entry, dict) else str(entry)
            if not text.strip():
                continue
            compact = " ".join(text.split())
            label = (compact[:48] + "…") if len(compact) > 48 else compact
            action = QAction(label, self._recent_menu)
            action.triggered.connect(lambda _checked=False, value=text: self._copy_history(value))
            self._recent_menu.addAction(action)

    def _record_completed_dictation(self, text: str) -> None:
        cleaned = (text or "").strip()
        if not cleaned:
            return
        self._last_dictated_text = cleaned
        self.store.add_history(cleaned)
        self.settings.set_history(self.store.get("history", []))
        self._refresh_recent_tray_menu()
        stats = self.store.record_stats(cleaned, self.engine.model_name, self._last_latency_ms)
        self.settings.set_stats(stats)

    def _warm_model(self):
        self._model_loading = True
        self._model_load_generation += 1
        generation = self._model_load_generation
        engine = self.engine

        def worker():
            try:
                is_neural, label = vad_status_summary()
                self.signals.vad_status_ready.emit(is_neural, label)
            except Exception:
                pass
            try:
                engine.load()
                engine.warmup()
                self.signals.model_ready.emit(generation, True, "")
            except Exception as exc:
                self.signals.model_ready.emit(generation, False, str(exc))

        threading.Thread(target=worker, name="VoiceTyper-model-warmup", daemon=True).start()

    def _on_vad_status_ready(self, _is_neural: bool, label: str):
        self._vad_status_label = f"Detektor mowy: {label}"
        self.settings.set_audio_diagnostic(self._vad_status_label, is_warning=False)

    def _update_audio_health_diagnostic(self, capture: AudioCapture | None) -> None:
        if capture is None:
            return
        snapshot = capture.health_snapshot()
        if snapshot is None:
            return
        warning = snapshot.warning_message()
        if warning:
            self.settings.set_audio_diagnostic(f"{self._vad_status_label} · {warning}", is_warning=True)
        else:
            self.settings.set_audio_diagnostic(self._vad_status_label, is_warning=False)

    def _model_status_detail(self) -> str:
        parts = [self.engine.backend_label]
        if self._last_latency_ms is not None:
            parts.append(f"ostatnie: {self._last_latency_ms / 1000:.2f} s")
        return " · ".join(parts)

    def _record_processing_latency(self):
        if self._processing_started_at is None:
            return
        self._last_latency_ms = max(1, int((time.perf_counter() - self._processing_started_at) * 1000))
        self._processing_started_at = None
        if self.engine.ready:
            self.settings.set_model_status(True, False, self._model_status_detail())

    def _model_loaded(self, generation: int, ready: bool, error: str):
        if generation != self._model_load_generation:
            return
        self._model_loading = False
        self.settings.set_model_status(ready, not ready, self._model_status_detail() if ready else "")
        if self._onboarding_dialog is not None:
            self._onboarding_dialog.set_model_status(
                self.engine.model_name,
                ready,
                self._model_status_detail() if ready else "Model niedostępny. Sprawdź połączenie.",
            )
        if self.smoke_test:
            if ready:
                QTimer.singleShot(200, self.quit)
            else:
                self.app.exit(2)
            return
        if not ready:
            LOGGER.warning("Initial model '%s' load failed: %s", self.engine.model_name, error[:400])
            self._show_error("Model niedostępny. Sprawdź połączenie.")

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.open_settings()
        elif reason == QSystemTrayIcon.ActivationReason.Trigger:
            if (
                self.settings.isVisible()
                and not self.settings.isMinimized()
                and self.settings.isActiveWindow()
            ):
                self.settings.hide()
            else:
                self.open_settings()

    def open_settings(self):
        self.settings.set_history(self.store.get("history", []))
        self.settings.set_stats(self.store.get("stats", {}))
        self.settings.load_settings(self.store.data)
        self.settings.set_profile_status(
            self._last_app_name or "bieżąca aplikacja",
            self._last_app_key in self.store.get("profiles", {}),
        )
        self.settings.set_version_info(f"v{__version__} · {self._version_summary()}", str(get_log_file_path()))
        state = self.settings.windowState()
        if state & Qt.WindowState.WindowMinimized:
            self.settings.setWindowState(state & ~Qt.WindowState.WindowMinimized)
        self.settings.show()
        self.settings.raise_()
        self.settings.activateWindow()

    def _on_settings_closed(self):
        self._stop_microphone_test()
        if self.hotkeys.cancel_capture():
            self.settings.set_hotkey(self.store.get("hotkey", "f9"))
            self.settings.set_edit_hotkey(self.store.get("ai_edit_hotkey", "f10"))

    def _start_hotkey_capture(self):
        self.settings.set_capture_hint()
        self.hotkeys.capture_next("hotkey")

    def _start_edit_hotkey_capture(self):
        self.settings.set_edit_capture_hint()
        self.hotkeys.capture_next("edit_hotkey")

    def _clear_edit_hotkey(self):
        self.store.set("ai_edit_hotkey", "")
        self.hotkeys.set_edit_hotkey("")
        self.settings.set_edit_hotkey("")

    def _hotkey_captured(self, name: str):
        self.store.set("hotkey", name)
        self.hotkeys.set_hotkey(name)
        self.settings.set_hotkey(name)
        self._refresh_tray_icons()

    def _edit_hotkey_captured(self, name: str):
        self.store.set("ai_edit_hotkey", name)
        self.hotkeys.set_edit_hotkey(name)
        self.settings.set_edit_hotkey(name)

    def _hotkey_capture_cancelled(self):
        self.settings.set_hotkey(self.store.get("hotkey", "f9"))
        self.settings.set_edit_hotkey(self.store.get("ai_edit_hotkey", "f10"))

    def _hotkey_pressed(self):
        if self.store.get("mode", "push_to_talk") == "toggle":
            if self.state == "idle":
                self._begin_recording()
            elif self.state == "recording":
                self._finish_recording()
        else:
            self._begin_recording()

    def _hotkey_released(self):
        if self.store.get("mode", "push_to_talk") == "push_to_talk" and self._recording_mode == "dictate":
            self._finish_recording()

    def _edit_hotkey_pressed(self):
        if self.store.get("mode", "push_to_talk") == "toggle":
            if self.state == "idle":
                self._begin_ai_edit()
            elif self.state == "recording" and self._recording_mode == "ai_edit":
                self._finish_recording()
        else:
            self._begin_ai_edit()

    def _edit_hotkey_released(self):
        if self.store.get("mode", "push_to_talk") == "push_to_talk" and self._recording_mode == "ai_edit":
            self._finish_recording()

    def _unload_preview_engine(self):
        engine = self.preview_engine
        self.preview_engine = None
        if engine is not None:
            engine.unload()

    def _set_setting(self, key: str, value):
        if key == "autostart":
            try:
                self._write_autostart(bool(value), persist=True)
            except OSError as exc:
                LOGGER.warning("Autostart update failed: %s", exc)
                self.settings.load_settings(self.store.data)
                self._show_error(f"Autostart: {exc}")
            return
        if key == "model":
            self._switch_model(str(value))
            return
        if key == "theme":
            try:
                self.store.set("theme", str(value))
                self._apply_theme(str(self.store.get("theme", "system")))
            except Exception as exc:
                LOGGER.warning("Theme switch failed: %s", exc)
                self._show_error(f"Motyw: {exc}")
            return
        if key == "ai_base_url":
            raw_url = str(value or "").strip()
            try:
                validated = validate_ai_base_url(raw_url)
            except ValueError as exc:
                self.settings.load_settings(self.store.data)
                self.settings.set_banner(str(exc), "error")
                return
            self.store.set("ai_base_url", validated)
            self.settings.set_banner(f"Zapisano adres serwera AI: {validated}", "success")
            return
        if key == "update_source_url":
            raw_url = str(value or "").strip()
            previous = str(self.store.get("update_source_url", ""))
            self.store.set("update_source_url", raw_url)
            saved = str(self.store.get("update_source_url", ""))
            if raw_url and not saved:
                self.store.set("update_source_url", previous)
                self.settings.load_settings(self.store.data)
                self.settings.set_banner(
                    "Źródło aktualizacji musi zaczynać się od https:// (np. adres manifestu JSON).",
                    "error",
                )
            else:
                self.settings.set_banner(
                    "Zapisano źródło aktualizacji." if saved else "Przywrócono domyślne źródło GitHub Releases.",
                    "success",
                )
            return
        if key == "groq_api_key":
            cleaned_key = str(value or "").strip()
            try:
                self.store.set("groq_api_key", cleaned_key)
                if self.engine.model_name == GROQ_MODEL_ID:
                    self.engine.api_key = cleaned_key
                selected_in_ui = getattr(self.settings, "model_combo", None)
                wants_groq = self.store.get("model") == GROQ_MODEL_ID or (
                    selected_in_ui is not None and selected_in_ui.currentData() == GROQ_MODEL_ID
                )
                if wants_groq and cleaned_key:
                    self._switch_model(GROQ_MODEL_ID)
            except Exception as exc:
                LOGGER.warning("Groq API key save failed: %s", exc)
                self._show_error(f"Klucz Groq API: {exc}")
            return
        if key == "deepgram_api_key":
            cleaned_key = str(value or "").strip()
            try:
                self.store.set("deepgram_api_key", cleaned_key)
                if self.engine.model_name == DEEPGRAM_MODEL_ID:
                    self.engine.api_key = cleaned_key
                selected_in_ui = getattr(self.settings, "model_combo", None)
                wants_dg = self.store.get("model") == DEEPGRAM_MODEL_ID or (
                    selected_in_ui is not None and selected_in_ui.currentData() == DEEPGRAM_MODEL_ID
                )
                if wants_dg and cleaned_key:
                    self._switch_model(DEEPGRAM_MODEL_ID)
            except Exception as exc:
                LOGGER.warning("Deepgram API key save failed: %s", exc)
                self._show_error(f"Klucz Deepgram API: {exc}")
            return
        if key == "microphone":
            self._stop_microphone_test()
        try:
            self.store.set(key, value)
            if (
                (key == "live_preview" and not value)
                or (key == "streaming_chunks" and value)
                or (key == "gboard_live_typing" and value)
            ):
                self._unload_preview_engine()
            elif key == "history_enabled" and not value:
                self.store.clear_history()
                self.settings.set_history([])
                self._clear_last_audio()
                self._refresh_recent_tray_menu()
            elif key == "history_retention_days":
                self.settings.set_history(self.store.get("history", []))
        except Exception as exc:
            LOGGER.warning("Setting '%s' update failed: %s", key, exc)
            self._show_error(f"Ustawienie: {exc}")
            self.settings.load_settings(self.store.data)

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

    @staticmethod
    def _process_image_path(pid: int) -> str:
        """Query the executable path for a PID, including elevated and UWP apps."""
        kernel32 = ctypes.windll.kernel32
        limited_access = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
        handle = kernel32.OpenProcess(limited_access, False, int(pid))
        if handle:
            try:
                size = wintypes.DWORD(32768)
                buffer = ctypes.create_unicode_buffer(size.value)
                if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                    return buffer.value
            finally:
                kernel32.CloseHandle(handle)
        process = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ, False, pid)
        try:
            return win32process.GetModuleFileNameEx(process, 0)
        finally:
            win32api.CloseHandle(process)

    def _foreground_context(self):
        try:
            hwnd = int(win32gui.GetForegroundWindow())
        except Exception:
            return None, "", ""
        try:
            _thread_id, pid = win32process.GetWindowThreadProcessId(hwnd)
            path = self._process_image_path(pid)
            return hwnd, Path(path).name.casefold(), Path(path).stem
        except Exception:
            return hwnd, "", ""

    @staticmethod
    def _foreground_window_title(hwnd: int | None) -> str:
        """Read foreground window title in memory solely for browser tab style classification."""
        if not hwnd or win32gui is None:
            return ""
        try:
            return str(win32gui.GetWindowText(int(hwnd)) or "")
        except Exception:
            return ""

    def _should_prepend_smart_space(self, hwnd: int | None) -> bool:
        if not bool(self.store.get("smart_spacing", True)):
            return False
        if not hwnd or hwnd != self._last_spacing_hwnd:
            return False
        if (time.monotonic() - self._last_spacing_at) > 90.0:
            return False
        last = self._last_dictated_text
        if not last or last[-1].isspace():
            return False
        return True

    def _apply_smart_spacing(self, text: str, hwnd: int | None) -> str:
        if not text or not self._should_prepend_smart_space(hwnd):
            return text
        if text[0].isspace() or text[0] in ".,!?;:)]}":
            return text
        return " " + text

    def _uia_text_bounds(self, hwnd):
        """Ask Windows UI Automation for the focused editor bounds (useful in browsers)."""
        try:
            window_bounds = win32gui.GetWindowRect(hwnd)
        except Exception:
            return None

        if not self._uia_query_lock.acquire(blocking=False):
            return None
        result = []
        complete = threading.Event()

        def query():
            try:
                import uiautomation as auto
                with auto.UIAutomationInitializerInThread():
                    focused = auto.GetFocusedControl()
                    caret = focused_caret_bounds(focused, auto, window_bounds)
                    result.append(caret or focused_text_bounds(focused, window_bounds))
            except Exception:
                result.append(None)
            finally:
                complete.set()
                self._uia_query_lock.release()

        # Browser accessibility providers can be slow or unresponsive. Don't
        # delay hotkey/audio startup indefinitely; the legacy window fallback
        # remains available if the query doesn't return quickly.
        worker = threading.Thread(target=query, name="VoiceTyper-UIA-focus", daemon=True)
        try:
            worker.start()
        except RuntimeError:
            self._uia_query_lock.release()
            return None
        if complete.wait(0.35) and result:
            return result[0]
        return None

    @staticmethod
    def _monitor_coordinate_mapping(hwnd, point=None):
        """Return (monitor_physical_rect, screen_logical_rect) for DPI conversion."""
        try:
            if point is not None:
                hmon = win32api.MonitorFromPoint((int(point[0]), int(point[1])), win32con.MONITOR_DEFAULTTONEAREST)
            else:
                hmon = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
            info = win32api.GetMonitorInfo(hmon)
            monitor_physical = tuple(map(int, info["Monitor"]))
            device_name = str(info.get("Device", ""))
        except Exception:
            return None
        screens = QApplication.screens()
        screen = next((item for item in screens if item.name() == device_name), None)
        if screen is None:
            screen = QApplication.primaryScreen()
        if screen is None:
            return None
        geo = screen.geometry()
        screen_logical = (geo.left(), geo.top(), geo.left() + geo.width(), geo.top() + geo.height())
        return monitor_physical, screen_logical

    def _to_logical_point(self, hwnd, point):
        mapping = self._monitor_coordinate_mapping(hwnd, point=point)
        if not mapping:
            return int(point[0]), int(point[1])
        return physical_point_to_logical(point, mapping[0], mapping[1])

    def _to_logical_rect(self, hwnd, rect):
        center = ((int(rect[0]) + int(rect[2])) // 2, (int(rect[1]) + int(rect[3])) // 2)
        mapping = self._monitor_coordinate_mapping(hwnd, point=center)
        if not mapping:
            return tuple(map(int, rect))
        return physical_rect_to_logical(rect, mapping[0], mapping[1])

    def _pill_position_fast(self, hwnd) -> tuple[tuple[int, int] | None, bool]:
        """Compute an instant (<1 ms) pill position and whether UIA refinement is helpful."""
        if not hwnd:
            return None, False
        try:
            thread_id, _pid = win32process.GetWindowThreadProcessId(hwnd)

            class GuiThreadInfo(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                    ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                    ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
                    ("rcCaret", wintypes.RECT),
                ]

            info = GuiThreadInfo()
            info.cbSize = ctypes.sizeof(info)
            user32 = ctypes.windll.user32
            if user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)) and info.hwndCaret:
                point = wintypes.POINT(info.rcCaret.left, info.rcCaret.top)
                if user32.ClientToScreen(info.hwndCaret, ctypes.byref(point)):
                    logical_x, logical_y = self._to_logical_point(hwnd, (point.x, point.y))
                    return (logical_x - self.pill.width() // 2, logical_y - self.pill.height() - 14), False
        except Exception:
            pass

        # Fallback immediately to the target window edge; Chromium/Electron carets
        # are refined asynchronously so hotkey startup never blocks up to 350 ms.
        try:
            left, _top, right, bottom = self._to_logical_rect(hwnd, win32gui.GetWindowRect(hwnd))
            return ((left + right - self.pill.width()) // 2, bottom - self.pill.height() - 24), True
        except Exception:
            return None, False

    def _refine_pill_position_async(self, hwnd, generation: int):
        pill_w = self.pill.width()
        pill_h = self.pill.height()

        def worker():
            bounds = self._uia_text_bounds(hwnd)
            if not bounds:
                return
            try:
                left, top, right, _bottom = self._to_logical_rect(hwnd, bounds)
                x = (left + right - pill_w) // 2
                y = top - pill_h - 14
                self.signals.pill_reposition.emit(generation, x, y)
            except Exception:
                pass

        threading.Thread(target=worker, name="VoiceTyper-UIA-refine", daemon=True).start()

    def _on_pill_reposition(self, generation: int, x: int, y: int):
        if generation == self._recording_generation and self.state == "recording":
            self.pill.reposition((x, y))

    def _profile_for(self, app_key: str):
        return self.store.get("profiles", {}).get(app_key, {}) if app_key else {}

    def _pause_tolerance_seconds(self) -> tuple[float, float]:
        """Return ``(pause_commit_seconds, max_window_seconds)`` for the user's pause tolerance."""
        mode = str(self.store.get("pause_tolerance", "natural"))
        if mode == "short":
            return 0.65, 8.0
        if mode == "long":
            return 1.55, 16.0
        return 1.05, 12.0

    def _gboard_tuning(self) -> tuple[float, float, float, float]:
        """Return ``(step_interval, min_speech, pause_commit, max_window)`` tuned for the active engine."""
        model = self.engine.model_name
        pause_sec, max_win_sec = self._pause_tolerance_seconds()
        if model == PARAKEET_MODEL_ID:
            return 0.24, 0.36, pause_sec, max_win_sec
        if model == GROQ_MODEL_ID:
            return 0.55, 0.50, max(0.70, pause_sec), max(10.0, max_win_sec)
        if model in ("tiny", "base"):
            return 0.32, 0.42, pause_sec, min(14.0, max_win_sec)
        return 0.45, 0.55, max(0.85, pause_sec), min(14.0, max_win_sec)

    def _begin_ai_edit(self):
        if self.state != "idle":
            return
        if not is_ai_provider_configured(self.store.data):
            self._show_error(ai_provider_missing_hint(self.store.data))
            return
        self._stop_microphone_test()
        self._target_hwnd, self._last_app_key, self._last_app_name = self._foreground_context()
        self._capture_app_category = detect_app_category(
            self._last_app_key,
            self._foreground_window_title(self._target_hwnd),
        )
        selected = self.paster.read_selection(self._target_hwnd)
        if not selected:
            self._show_error("Zaznacz najpierw tekst, który chcesz przeredagować głosem.")
            return
        profile = self._profile_for(self._last_app_key)
        self._capture_language, self._capture_format = resolve_capture_options(self.store.data, profile)
        settings = self.store.data
        self._recording_mode = "ai_edit"
        self._ai_edit_selection = selected
        self._recording_generation += 1
        generation = self._recording_generation
        try:
            self._hide_timer.stop()
            self.audio = AudioCapture(
                settings.get("microphone"),
                self.signals.level.emit,
                settings.get("mic_gain", 1.0),
                settings.get("noise_gate", 0.002),
                store_chunks=True,
                auto_gain=bool(settings.get("auto_gain", True)),
                soft_gate=True,
                highpass=True,
            )
            self.audio.start()
            self._transcript_handled = False
            self.state = "recording"
            self._play_cue("start")
            self._duck_audio_async()
            self.pill.set_preview_text("✦ Powiedz polecenie edycji…")
            self.pill.set_state("listening")
            fast_pos, wants_uia = self._pill_position_fast(self._target_hwnd)
            self.pill.reveal(fast_pos)
            if wants_uia and self._target_hwnd:
                self._refine_pill_position_async(self._target_hwnd, generation)
        except Exception as exc:
            self._restore_audio_async()
            self._recording_mode = "dictate"
            self._ai_edit_selection = ""
            self.audio = None
            self.state = "idle"
            self._show_error(f"Mikrofon niedostępny: {exc}")

    def _begin_recording(self):
        if self.state != "idle":
            return
        self._stop_microphone_test()
        self._target_hwnd, self._last_app_key, self._last_app_name = self._foreground_context()
        self._capture_app_category = detect_app_category(
            self._last_app_key,
            self._foreground_window_title(self._target_hwnd),
        )
        profile = self._profile_for(self._last_app_key)
        self._capture_language, self._capture_format = resolve_capture_options(self.store.data, profile)
        if not profile and self._capture_app_category == "code" and self.store.get("format_mode") == "plain":
            self._capture_format = "code"
        settings = self.store.data
        self._recording_mode = "dictate"
        self._ai_edit_selection = ""
        use_auto_stop = (
            bool(settings.get("auto_stop_silence", False))
            and settings.get("mode", "push_to_talk") == "toggle"
        )
        auto_stop_sec = float(settings.get("auto_stop_seconds", 2.2)) if use_auto_stop else None
        use_gboard_live = (
            bool(settings.get("gboard_live_typing", True))
            and not bool(settings.get("preview_before_paste", False))
            and self._capture_format != "bullets"
        )
        use_streaming = (not use_gboard_live) and bool(settings.get("streaming_chunks", True))
        self._capture_gboard_live = use_gboard_live
        self._capture_live_insert = (
            use_streaming
            and bool(settings.get("live_insert", False))
            and not bool(settings.get("preview_before_paste", False))
        )
        self._stream_raw_pieces = []
        self._live_inserted_text = ""
        self._live_committed_text = ""
        self._live_last_partial_text = ""
        self._live_reconciled_text = ""
        self._live_prefix_space = " " if self._should_prepend_smart_space(self._target_hwnd) else ""
        self._live_stabilizer.reset()
        self._recording_generation += 1
        generation = self._recording_generation
        chunker: SpeechChunker | None = None
        transcriber: StreamingTranscriber | None = None
        live_session: RealtimeLiveSession | DeepgramLiveSession | None = None
        frame_callback = None

        try:
            self._hide_timer.stop()
            if use_gboard_live:
                self._paste_executor.submit(self._reset_typed_state, generation)
                if self.engine.is_streaming_websocket:
                    live_session = DeepgramLiveSession(
                        self._api_key_for_model(DEEPGRAM_MODEL_ID),
                        language=None if self._capture_language == "auto" else self._capture_language,
                        sample_rate=AudioCapture.sample_rate,
                        noise_gate=settings.get("noise_gate", 0.002),
                        auto_stop_silence_seconds=auto_stop_sec,
                        on_partial=lambda seg_id, text, gen=generation: self.signals.live_partial.emit(gen, seg_id, text),
                        on_commit=lambda seg_id, text, gen=generation: self.signals.live_commit.emit(gen, seg_id, text),
                        on_finished=lambda error, gen=generation: self.signals.live_finished.emit(gen, error),
                        on_auto_stop=lambda gen=generation: self.signals.auto_stop.emit(gen),
                    )
                else:
                    step_sec, min_speech_sec, pause_sec, max_win_sec = self._gboard_tuning()
                    live_session = RealtimeLiveSession(
                        self.engine,
                        language=None if self._capture_language == "auto" else self._capture_language,
                        context_terms=self._speech_context_terms(),
                        sample_rate=AudioCapture.sample_rate,
                        noise_gate=settings.get("noise_gate", 0.002),
                        step_interval=step_sec,
                        min_speech_seconds=min_speech_sec,
                        min_new_seconds=min(0.24, step_sec),
                        pause_commit_seconds=pause_sec,
                        max_window_seconds=max_win_sec,
                        pre_roll_seconds=0.30,
                        post_roll_seconds=0.26,
                        auto_stop_silence_seconds=auto_stop_sec,
                        use_neural_vad=True,
                        two_pass_finalize=bool(settings.get("two_pass_finalize", True)),
                        on_partial=lambda seg_id, text, gen=generation: self.signals.live_partial.emit(gen, seg_id, text),
                        on_commit=lambda seg_id, text, gen=generation: self.signals.live_commit.emit(gen, seg_id, text),
                        on_reconcile=lambda text, gen=generation: self.signals.live_reconcile.emit(gen, text),
                        on_finished=lambda error, gen=generation: self.signals.live_finished.emit(gen, error),
                        on_auto_stop=lambda gen=generation: self.signals.auto_stop.emit(gen),
                        on_silence_progress=lambda ratio, gen=generation: self.signals.silence_progress.emit(gen, ratio),
                    )
                frame_callback = live_session.feed
            elif use_streaming or use_auto_stop:
                # Linear-time encoders (Parakeet TDT / Groq / Deepgram) thrive on short chunks, whereas
                # Whisper always pads every pass to 30 s so slightly longer phrase chunks
                # avoid multiplying total CPU work on short sentences.
                tol_pause, tol_max = self._pause_tolerance_seconds()
                if self.engine.is_fast_linear_encoder:
                    pause_sec, min_chunk_sec, max_chunk_sec = tol_pause, 1.0, max(12.0, tol_max)
                else:
                    pause_sec, min_chunk_sec, max_chunk_sec = max(0.85, tol_pause), 2.5, max(16.0, tol_max)
                chunker_vad = SpeechActivityDetector(
                    sample_rate=AudioCapture.sample_rate,
                    noise_gate=settings.get("noise_gate", 0.002),
                    prefer_neural=False,
                )
                chunker = SpeechChunker(
                    sample_rate=AudioCapture.sample_rate,
                    noise_gate=settings.get("noise_gate", 0.002),
                    pause_seconds=pause_sec,
                    min_chunk_seconds=min_chunk_sec,
                    max_chunk_seconds=max_chunk_sec,
                    pre_roll_seconds=0.30,
                    post_roll_seconds=0.26,
                    auto_stop_silence_seconds=auto_stop_sec,
                    enable_chunking=use_streaming,
                    vad=chunker_vad,
                )
            if use_streaming:
                transcriber = StreamingTranscriber(
                    self.engine,
                    language=None if self._capture_language == "auto" else self._capture_language,
                    context_terms=self._speech_context_terms(),
                    on_chunk_ready=lambda idx, text, gen=generation: self.signals.stream_chunk.emit(gen, idx, text),
                    on_finished=lambda error, gen=generation: self.signals.stream_finished.emit(gen, error),
                )
            if chunker is not None:
                last_progress = [0.0]

                def _on_audio_frame(mono, active_chunker=chunker, active_transcriber=transcriber, gen=generation):
                    decision = active_chunker.feed(mono)
                    prog = decision.silence_progress
                    if abs(prog - last_progress[0]) >= 0.03 or (prog in (0.0, 1.0) and prog != last_progress[0]):
                        last_progress[0] = prog
                        self.signals.silence_progress.emit(gen, prog)
                    if decision.ready_chunk is not None and active_transcriber is not None:
                        active_transcriber.submit(decision.ready_chunk)
                    if decision.should_auto_stop:
                        self.signals.auto_stop.emit(gen)

                frame_callback = _on_audio_frame

            store_chunks = not (use_streaming or use_gboard_live)
            use_auto_gain = bool(settings.get("auto_gain", True))
            self.audio = AudioCapture(
                settings.get("microphone"),
                self.signals.level.emit,
                settings.get("mic_gain", 1.0),
                settings.get("noise_gate", 0.002),
                frame_callback=frame_callback,
                store_chunks=store_chunks,
                auto_gain=use_auto_gain,
                soft_gate=True,
                highpass=True,
            )
            try:
                self.audio.start()
            except Exception:
                if not settings.get("microphone"):
                    raise
                self.store.set("microphone", None)
                self.settings.refresh_devices(self._devices(), None)
                self.audio = AudioCapture(
                    None,
                    self.signals.level.emit,
                    settings.get("mic_gain", 1.0),
                    settings.get("noise_gate", 0.002),
                    frame_callback=frame_callback,
                    store_chunks=store_chunks,
                    auto_gain=use_auto_gain,
                    soft_gate=True,
                    highpass=True,
                )
                self.audio.start()
            self._chunker = chunker
            self._stream_transcriber = transcriber
            self._live_session = live_session
            self._transcript_handled = False
            self.state = "recording"
            self._play_cue("start")
            self._duck_audio_async()
            self.pill.set_preview_text("")
            self.pill.set_silence_progress(0.0)
            self.pill.set_state("listening")
            fast_pos, wants_uia = self._pill_position_fast(self._target_hwnd)
            self.pill.reveal(fast_pos)
            if wants_uia and self._target_hwnd:
                self._refine_pill_position_async(self._target_hwnd, generation)
            # In streaming/live modes, active decoding already drives live preview
            # without spinning up a competing second Whisper instance.
            if settings.get("live_preview", False) and not (use_streaming or use_gboard_live):
                self._partial_timer.start()
        except Exception as exc:
            self._restore_audio_async()
            if live_session is not None:
                live_session.cancel()
            if transcriber is not None:
                transcriber.cancel()
            self._chunker = None
            self._stream_transcriber = None
            self._live_session = None
            self.audio = None
            self.state = "idle"
            self._show_error(f"Mikrofon niedostępny: {exc}")

    def _on_auto_stop(self, generation: int):
        if generation == self._recording_generation and self.state == "recording":
            self._finish_recording()

    def _finish_recording(self):
        if self.state != "recording" or self.audio is None:
            return
        self._restore_audio_async()
        capture = self.audio
        try:
            samples = capture.stop()
        except Exception as exc:
            if self._live_session is not None:
                self._live_session.cancel()
                self._live_session = None
            if self._stream_transcriber is not None:
                self._stream_transcriber.cancel()
                self._stream_transcriber = None
            self._chunker = None
            self.audio = None
            self._recording_mode = "dictate"
            self._ai_edit_selection = ""
            self.state = "idle"
            self._show_error(f"Mikrofon: {exc}")
            return
        self._update_audio_health_diagnostic(capture)
        self.audio = None
        self._partial_timer.stop()
        self._play_cue("stop")
        self._processing_started_at = time.perf_counter()
        self.state = "processing"
        self.pill.set_state("processing")
        if self._recording_mode == "ai_edit":
            generation = self._recording_generation
            selected = self._ai_edit_selection
            self._ai_edit_selection = ""
            self._recording_mode = "dictate"
            threading.Thread(
                target=self._run_ai_edit_worker,
                args=(generation, self.engine, samples, selected, self._capture_language, self._capture_app_category),
                name="VoiceTyper-ai-edit",
                daemon=True,
            ).start()
            return
        if self._live_session is not None:
            session = self._live_session
            self._live_session = None
            if hasattr(session, "export_session_audio"):
                self._store_last_audio(session.export_session_audio())
            session.finish_async()
            return
        if self._stream_transcriber is not None:
            chunker = self._chunker
            transcriber = self._stream_transcriber
            self._chunker = None
            self._stream_transcriber = None
            if chunker is not None and hasattr(chunker, "export_session_audio"):
                self._store_last_audio(chunker.export_session_audio())
            tail = chunker.flush() if chunker is not None else None
            transcriber.finish_async(tail)
            return
        self._chunker = None
        self._store_last_audio(samples)
        language = self._capture_language
        engine = self.engine
        context_terms = self._speech_context_terms()
        threading.Thread(
            target=self._transcribe, args=(engine, samples, language, context_terms), daemon=True
        ).start()

    def _run_ai_edit_worker(self, generation: int, engine, samples, selected: str, language: str, app_category: str):
        try:
            with self._partial_busy:
                instruction = engine.transcribe(
                    samples,
                    None if language == "auto" else language,
                    context_terms=self._speech_context_terms(),
                ).strip()
            if not instruction:
                self.signals.ai_edit_ready.emit(generation, "", "Nie rozpoznano polecenia edycji.")
                return
            rewritten = rewrite_selection(
                selected,
                instruction,
                dict(self.store.data),
                app_category=app_category,
                context_terms=self._speech_context_terms(),
            )
            self.signals.ai_edit_ready.emit(generation, rewritten, "")
        except Exception as exc:
            self.signals.ai_edit_ready.emit(generation, "", str(exc))

    def _ai_edit_ready(self, generation: int, rewritten: str, error: str):
        if generation != self._recording_generation or self.state != "processing" or self._transcript_handled:
            return
        self._transcript_handled = True
        if error:
            self._processing_started_at = None
            self.state = "idle"
            self._show_error(error[:140])
            return
        self._record_processing_latency()
        press_enter = getattr(self, "_pending_press_enter", False)
        self._pending_press_enter = False
        self._deliver_final_text(rewritten, press_enter=press_enter)

    def _speech_context_terms(self):
        """Return the user's preferred spellings for local ASR context."""
        terms = []
        for mapping in (self.store.get("dictionary", {}), self.store.get("replacements", {})):
            for target in mapping.values():
                value = " ".join(str(target).split())
                if value and value.casefold() not in {term.casefold() for term in terms}:
                    terms.append(value)
        return terms[:12]

    def _make_partial_preview(self):
        if self.state != "recording" or self.audio is None or not self._partial_busy.acquire(blocking=False):
            return
        samples = self.audio.snapshot_tail(8.0)
        if len(samples) < 16000 * 2:
            self._partial_busy.release()
            return
        language = self._capture_language
        context_terms = self._speech_context_terms()
        generation = self._recording_generation
        if self.engine.model_name == "tiny":
            preview_engine = self.engine
        else:
            if self.preview_engine is None:
                self.preview_engine = SpeechEngine("tiny")
            preview_engine = self.preview_engine

        def worker():
            try:
                # A tiny int8 model supplies quick interim text; the selected model
                # still performs the final transcript after recording stops.
                preview_engine.load()
                text = preview_engine.transcribe(
                    samples, None if language == "auto" else language,
                    context_terms=context_terms,
                )
                self.signals.partial_text.emit(generation, text)
            except Exception:
                pass
            finally:
                self._partial_busy.release()

        threading.Thread(target=worker, name="VoiceTyper-live-preview", daemon=True).start()

    def _show_partial_preview(self, generation: int, raw: str):
        if self.state == "recording" and generation == self._recording_generation and raw.strip():
            self.pill.set_preview_text(clean_transcript(raw)[:120])

    def _transcribe(self, engine, samples, language, context_terms=None):
        try:
            # Do not let a preview decode compete with the final recognition pass.
            with self._partial_busy:
                text = engine.transcribe(
                    samples, None if language == "auto" else language,
                    context_terms=context_terms,
                )
            self.signals.transcript.emit(text, "")
        except Exception as exc:
            self.signals.transcript.emit("", str(exc))

    def _use_chat_style(self, app_category: str | None = None) -> bool:
        category = self._capture_app_category if app_category is None else app_category
        return bool(self.store.get("smart_chat_punctuation", True)) and category == "chat"

    def _use_remove_fillers(self) -> bool:
        return bool(self.store.get("remove_fillers", True))

    def _use_auto_question(self) -> bool:
        return bool(self.store.get("smart_chat_punctuation", True))

    def _read_clipboard_text(self) -> str:
        try:
            clip = QApplication.clipboard()
            return clip.text() if clip is not None else ""
        except Exception:
            return ""

    def _format_transcript(self, raw: str, *, fmt: str | None = None, app_category: str | None = None) -> str:
        active_fmt = getattr(self, "_capture_format", "plain") if fmt is None else fmt
        text = clean_transcript(
            raw,
            code_mode=active_fmt == "code",
            remove_fillers=self._use_remove_fillers(),
            auto_question_mark=self._use_auto_question(),
            chat_style=self._use_chat_style(app_category),
        )
        snippet_text, snippet_matched = apply_voice_snippets(
            text,
            self.store.get("snippets", {}),
            clipboard_reader=self._read_clipboard_text,
        )
        if snippet_matched:
            return snippet_text
        text = apply_customizations(
            text,
            self.store.get("dictionary", {}),
            self.store.get("replacements", {}),
            fuzzy=True,
        )
        return apply_format(text, active_fmt)

    def _apply_user_customizations(self, text: str) -> str:
        return apply_customizations(
            text,
            self.store.get("dictionary", {}),
            self.store.get("replacements", {}),
            fuzzy=True,
        )

    def _reset_typed_state(self, generation: int):
        self._typed_generation = generation
        self._typed_committed = ""
        self._typed_segment = ""
        self._typed_seg_id = -1

    def _live_type_partial_worker(self, generation: int, seg_id: int, target: str, hwnd):
        if generation != self._typed_generation:
            return
        if seg_id != self._typed_seg_id:
            if self._typed_segment:
                self._typed_committed += self._typed_segment
            self._typed_segment = ""
            self._typed_seg_id = seg_id
        backspaces, insertion = compute_live_diff(self._typed_segment, target)
        if backspaces == 0 and not insertion:
            return
        if self.typer.apply_diff(backspaces, insertion, hwnd):
            self._typed_segment = target

    def _live_type_commit_worker(self, generation: int, seg_id: int, final_seg: str, hwnd):
        if generation != self._typed_generation:
            return
        if seg_id != self._typed_seg_id:
            if self._typed_segment:
                self._typed_committed += self._typed_segment
            self._typed_segment = ""
            self._typed_seg_id = seg_id
        backspaces, insertion = compute_live_diff(self._typed_segment, final_seg)
        if backspaces == 0 and not insertion:
            self._typed_committed += self._typed_segment
        elif self.typer.apply_diff(backspaces, insertion, hwnd):
            self._typed_committed += final_seg
        else:
            # Modifier was held or window unfocused: keep only what actually reached the screen;
            # _live_type_finish_worker will deliver the remaining text after key release.
            self._typed_committed += self._typed_segment
        self._typed_segment = ""
        self._typed_seg_id = seg_id + 1

    def _live_type_finish_worker(
        self,
        generation: int,
        full_text: str,
        hwnd,
        *,
        delete_words: int = 0,
        delete_sentence: bool = False,
        press_enter: bool = False,
        allow_full_replace: bool = False,
        prev_sentence_len: int = 0,
    ):
        if generation != self._typed_generation:
            return
        on_screen = self._typed_committed + self._typed_segment
        try:
            if delete_sentence:
                total_backspaces = len(on_screen) + prev_sentence_len
                if total_backspaces > 0:
                    self.typer.apply_diff(total_backspaces, "", hwnd)
            elif delete_words > 0 and not full_text:
                if on_screen:
                    self.typer.apply_diff(len(on_screen), "", hwnd)
                self.typer.send_ctrl_backspace(delete_words, hwnd)
            elif on_screen != full_text:
                backspaces, insertion = compute_live_diff(on_screen, full_text)
                if backspaces == 0 and insertion:
                    if not self.typer.apply_diff(0, insertion, hwnd):
                        self.paster.paste(insertion, hwnd)
                elif 0 < backspaces <= (len(on_screen) if allow_full_replace else len(self._typed_segment)):
                    if not self.typer.apply_diff(backspaces, insertion, hwnd) and not on_screen and full_text:
                        self.paster.paste(full_text, hwnd)
                elif not on_screen and full_text:
                    self.paster.paste(full_text, hwnd)
            if press_enter:
                self.typer.send_enter(hwnd)
        except Exception:
            pass
        self._typed_committed = ""
        self._typed_segment = ""
        self._typed_seg_id = -1
        self.signals.paste_complete.emit(full_text, "")

    def _prefix_live_first(self, text: str) -> str:
        if not text or self._live_committed_text or not self._live_prefix_space:
            return text
        if text[0].isspace() or text[0] in ".,!?;:)]}":
            return text
        return self._live_prefix_space + text

    def _on_live_partial(self, generation: int, seg_id: int, raw: str):
        if generation != self._recording_generation or self.state not in ("recording", "processing"):
            return
        if not raw.strip():
            return
        stabilized = self._live_stabilizer.stabilize(seg_id, raw)
        fmt = getattr(self, "_capture_format", "plain")
        formatted = format_live_segment(
            stabilized,
            self._live_committed_text,
            is_final=False,
            code_mode=fmt == "code",
            customizer=self._apply_user_customizations,
            remove_fillers=self._use_remove_fillers(),
            chat_style=self._use_chat_style(),
            auto_question_mark=self._use_auto_question(),
        )
        if not formatted:
            return
        formatted = self._prefix_live_first(formatted)
        self._live_last_partial_text = formatted
        preview = (self._live_committed_text + formatted).strip()
        if preview:
            self.pill.set_preview_text(preview[-120:])
        hwnd = self._target_hwnd
        self._paste_executor.submit(self._live_type_partial_worker, generation, seg_id, formatted, hwnd)

    def _on_live_commit(self, generation: int, seg_id: int, raw: str):
        if generation != self._recording_generation or self.state not in ("recording", "processing"):
            return
        if not raw.strip():
            return
        fmt = getattr(self, "_capture_format", "plain")
        final_seg = format_live_segment(
            raw,
            self._live_committed_text,
            is_final=True,
            code_mode=fmt == "code",
            customizer=self._apply_user_customizations,
            remove_fillers=self._use_remove_fillers(),
            chat_style=self._use_chat_style(),
            auto_question_mark=self._use_auto_question(),
        )
        if not final_seg:
            return
        final_seg = self._prefix_live_first(final_seg)
        self._live_committed_text += final_seg
        self._live_last_partial_text = ""
        preview = self._live_committed_text.strip()
        if preview:
            self.pill.set_preview_text(preview[-120:])
        hwnd = self._target_hwnd
        self._paste_executor.submit(self._live_type_commit_worker, generation, seg_id, final_seg, hwnd)

    def _on_silence_progress(self, generation: int, ratio: float):
        if generation != self._recording_generation or self.state != "recording":
            return
        self.pill.set_silence_progress(ratio)

    def _on_live_reconcile(self, generation: int, raw: str):
        if generation != self._recording_generation or self.state not in ("recording", "processing"):
            return
        if not raw.strip():
            return
        fmt = getattr(self, "_capture_format", "plain")
        formatted = format_live_segment(
            raw,
            "",
            is_final=True,
            code_mode=fmt == "code",
            customizer=self._apply_user_customizations,
            remove_fillers=self._use_remove_fillers(),
            chat_style=self._use_chat_style(),
            auto_question_mark=self._use_auto_question(),
        )
        if not formatted:
            return
        self._live_reconciled_text = formatted
        preview = formatted.strip()
        if preview:
            self.pill.set_preview_text(preview[-120:])

    def _maybe_polish_text(
        self,
        text: str,
        *,
        language: str | None = None,
        app_category: str | None = None,
    ) -> str:
        if not text or not self.store.get("ai_polish", False):
            return text
        if not is_ai_provider_configured(self.store.data):
            return text
        try:
            return polish_transcript(
                text,
                dict(self.store.data),
                language=self._capture_language if language is None else language,
                app_category=self._capture_app_category if app_category is None else app_category,
                context_terms=self._speech_context_terms(),
            )
        except Exception as exc:
            LOGGER.warning("AI polish failed (%s): %s", self.store.get("ai_provider", "groq"), exc)
            return text

    def _on_live_finished(self, generation: int, error: str):
        if generation != self._recording_generation:
            return
        if self.state != "processing" or self._transcript_handled:
            return
        self._transcript_handled = True
        reconciled = self._live_reconciled_text.strip()
        raw_full = reconciled or self._live_committed_text.strip()
        prefix_space = self._live_prefix_space
        if error and not raw_full:
            self._processing_started_at = None
            self._live_prefix_space = ""
            self.state = "idle"
            self._show_error(
                error if ("Groq" in error or "Deepgram" in error) else "Rozpoznawanie nie powiodło się. Sprawdź model."
            )
            return
        self._live_committed_text = ""
        self._live_last_partial_text = ""
        self._live_reconciled_text = ""
        self.pill.set_silence_progress(0.0)
        if not raw_full:
            self._live_prefix_space = ""
            self._record_processing_latency()
            self.state = "idle"
            self.pill.set_state("done")
            self._hide_timer.start(450)
            return

        cmd = apply_voice_commands(
            raw_full,
            enabled=bool(self.store.get("voice_commands", True)),
            allow_send=bool(self.store.get("voice_send_command", False)),
        )
        hwnd = self._target_hwnd
        prev_sentence_len = (
            len(self._last_dictated_text)
            if (cmd.delete_sentence and self._last_paste_hwnd == hwnd and self._last_dictated_text)
            else 0
        )

        snippet_text, snippet_matched = apply_voice_snippets(
            cmd.text,
            self.store.get("snippets", {}),
            clipboard_reader=self._read_clipboard_text,
        )
        effective_text = snippet_text if snippet_matched else cmd.text

        needs_ai_polish = (
            bool(self.store.get("ai_polish", False))
            and is_ai_provider_configured(self.store.data)
            and bool(effective_text)
            and not snippet_matched
            and not cmd.delete_sentence
        )
        if needs_ai_polish:
            def polish_and_finish():
                polished = self._maybe_polish_text(effective_text)
                self.signals.live_polish_ready.emit(
                    generation,
                    polished,
                    cmd.delete_words,
                    cmd.delete_sentence,
                    cmd.press_enter,
                    prev_sentence_len,
                )

            threading.Thread(target=polish_and_finish, name="VoiceTyper-ai-polish", daemon=True).start()
            return

        self._record_processing_latency()
        self._live_prefix_space = ""
        final_text = effective_text
        if final_text:
            if self.store.get("pill_preview", False):
                self.pill.set_preview_text(final_text[-120:])
            else:
                self.pill.set_preview_text("")
            self._record_completed_dictation(final_text)
        else:
            self.pill.set_preview_text("")
        typed_text = (
            prefix_space + final_text
            if (final_text and prefix_space and not final_text[0].isspace() and final_text[0] not in ".,!?;:)]}")
            else final_text
        )
        changed_by_command = bool(reconciled) or (final_text != raw_full) or cmd.delete_words > 0 or cmd.delete_sentence
        self._paste_executor.submit(
            self._live_type_finish_worker,
            generation,
            typed_text,
            hwnd,
            delete_words=cmd.delete_words,
            delete_sentence=cmd.delete_sentence,
            press_enter=cmd.press_enter,
            allow_full_replace=changed_by_command,
            prev_sentence_len=prev_sentence_len,
        )

    def _on_live_polish_ready(
        self,
        generation: int,
        polished: str,
        delete_words: int,
        delete_sentence: bool,
        press_enter: bool,
        prev_sentence_len: int,
    ):
        if generation != self._recording_generation or self.state != "processing":
            return
        self._record_processing_latency()
        prefix_space = self._live_prefix_space
        self._live_prefix_space = ""
        if polished:
            if self.store.get("pill_preview", False):
                self.pill.set_preview_text(polished[-120:])
            else:
                self.pill.set_preview_text("")
            self._record_completed_dictation(polished)
        else:
            self.pill.set_preview_text("")
        typed_text = (
            prefix_space + polished
            if (polished and prefix_space and not polished[0].isspace() and polished[0] not in ".,!?;:)]}")
            else polished
        )
        hwnd = self._target_hwnd
        self._paste_executor.submit(
            self._live_type_finish_worker,
            generation,
            typed_text,
            hwnd,
            delete_words=delete_words,
            delete_sentence=delete_sentence,
            press_enter=press_enter,
            allow_full_replace=True,
            prev_sentence_len=prev_sentence_len,
        )

    def _on_stream_chunk(self, generation: int, _index: int, raw: str):
        if generation != self._recording_generation or self.state not in ("recording", "processing"):
            return
        if not raw.strip():
            return
        self._stream_raw_pieces.append(raw)
        if self._capture_live_insert:
            piece = self._format_transcript(raw)
            addition = format_incremental_paste(
                self._live_inserted_text, piece, getattr(self, "_capture_format", "plain"),
            )
            if addition:
                self._live_inserted_text += addition
                if self.store.get("live_preview", False) or self.store.get("pill_preview", False):
                    self.pill.set_preview_text(self._live_inserted_text[-120:])
                hwnd = self._target_hwnd
                self._paste_executor.submit(self._live_paste_worker, addition, hwnd)
        elif self.store.get("live_preview", False):
            combined = join_chunk_transcripts(self._stream_raw_pieces)
            self.pill.set_preview_text(self._format_transcript(combined)[-120:])

    def _on_stream_finished(self, generation: int, error: str):
        if generation != self._recording_generation:
            return
        if self.state != "processing" or self._transcript_handled:
            return
        self._transcript_handled = True
        if error and not self._stream_raw_pieces:
            self.state = "idle"
            self._show_error("Rozpoznawanie nie powiodło się. Sprawdź model.")
            return
        if self._capture_live_insert:
            self._record_processing_latency()
            full_text = self._live_inserted_text.strip()
            self._stream_raw_pieces = []
            self._live_inserted_text = ""
            if not full_text:
                self.state = "idle"
                self.pill.set_state("done")
                self._hide_timer.start(500)
                return
            if self.store.get("pill_preview", False):
                self.pill.set_preview_text(full_text[-120:])
            else:
                self.pill.set_preview_text("")
            self._record_completed_dictation(full_text)
            # Emit completion through the single-worker paste executor so the pill
            # flips to "done" strictly after the final live chunk has been pasted.
            self._paste_executor.submit(lambda text=full_text: self.signals.paste_complete.emit(text, ""))
            return
        self._record_processing_latency()
        combined = join_chunk_transcripts(self._stream_raw_pieces)
        self._stream_raw_pieces = []
        self._finalize_transcript(self._format_transcript(combined))

    def _transcript_ready(self, raw: str, error: str):
        if self.state != "processing" or self._transcript_handled:
            return
        self._transcript_handled = True
        if error:
            self._processing_started_at = None
            self.state = "idle"
            self._show_error("Rozpoznawanie nie powiodło się. Sprawdź model.")
            return
        self._record_processing_latency()
        self._finalize_transcript(self._format_transcript(raw))

    def _finalize_transcript(self, text: str):
        if not text.strip():
            self.state = "idle"
            self.pill.set_state("done")
            self._hide_timer.start(500)
            return
        cmd = apply_voice_commands(
            text,
            enabled=bool(self.store.get("voice_commands", True)),
            allow_send=bool(self.store.get("voice_send_command", False)),
        )
        if cmd.delete_sentence or (cmd.delete_words > 0 and not cmd.text):
            hwnd = self._target_hwnd
            prev_len = (
                len(self._last_dictated_text)
                if (cmd.delete_sentence and self._last_paste_hwnd == hwnd and self._last_dictated_text)
                else 0
            )
            def _do_delete():
                if cmd.delete_sentence and prev_len > 0:
                    self.typer.apply_diff(prev_len, "", hwnd)
                elif cmd.delete_words > 0:
                    self.typer.send_ctrl_backspace(cmd.delete_words, hwnd)
                self.signals.paste_complete.emit("", "")

            self._paste_executor.submit(_do_delete)
            return

        final_text = cmd.text
        if not final_text.strip():
            if cmd.press_enter:
                hwnd = self._target_hwnd
                self._paste_executor.submit(
                    lambda: (self.typer.send_enter(hwnd), self.signals.paste_complete.emit("", ""))
                )
                return
            self.state = "idle"
            self.pill.set_state("done")
            self._hide_timer.start(500)
            return

        if self.store.get("ai_polish", False) and is_ai_provider_configured(self.store.data):
            self._pending_press_enter = cmd.press_enter
            def polish_worker():
                polished = self._maybe_polish_text(final_text)
                self.signals.ai_edit_ready.emit(self._recording_generation, polished, "")

            # Reuse _ai_edit_ready handler safely on main thread after polishing.
            self._transcript_handled = False
            threading.Thread(target=polish_worker, name="VoiceTyper-ai-polish", daemon=True).start()
            return

        self._deliver_final_text(final_text, press_enter=cmd.press_enter)

    def _deliver_final_text(self, text: str, press_enter: bool = False):
        if self.store.get("pill_preview", False):
            self.pill.set_preview_text(text[:120])
        else:
            self.pill.set_preview_text("")
        if self.store.get("preview_before_paste", False):
            self._pending_dialog = PreviewDialog(
                text, self.settings, palette=self._palette
            )
            self._pending_dialog.accepted_text.connect(self._accept_preview)
            self._pending_dialog.rejected.connect(self._cancel_preview)
            self._pending_dialog.show()
            self._pending_dialog.raise_()
            self._pending_dialog.activateWindow()
            return
        self._commit_text(text, press_enter=press_enter)

    def _accept_preview(self, text: str):
        self._pending_dialog = None
        if text.strip():
            self._commit_text(text.strip())
        else:
            self._cancel_preview()

    def _cancel_preview(self):
        self._pending_dialog = None
        self.state = "idle"
        self.pill.set_state("done")
        self._hide_timer.start(450)

    def _commit_text(self, text: str, press_enter: bool = False):
        payload = self._apply_smart_spacing(text, self._target_hwnd)
        self._record_completed_dictation(text)
        self.pill.set_state("processing")
        self._paste_executor.submit(self._paste_worker, payload, self._target_hwnd, press_enter)

    def _live_paste_worker(self, text, hwnd):
        try:
            self.paster.paste(text, hwnd)
        except Exception:
            pass

    def _paste_worker(self, text, hwnd, press_enter: bool = False):
        try:
            self.paster.paste(text, hwnd)
            if press_enter:
                self.typer.send_enter(hwnd)
            self.signals.paste_complete.emit(text, "")
        except Exception as exc:
            self.signals.paste_complete.emit("", str(exc))

    def _paste_complete(self, text: str, error: str):
        self.state = "idle"
        if error:
            self._play_cue("error")
            self._show_error("Nie udało się wkleić tekstu.")
            return
        self._last_paste_hwnd = self._target_hwnd
        self._last_paste_at = time.monotonic()
        if text and self._target_hwnd:
            self._last_spacing_hwnd = self._target_hwnd
            self._last_spacing_at = self._last_paste_at
        self.settings.set_undo_available(True)
        self._undo_timer.start(7000)
        self._play_cue("done")
        self.pill.set_state("done")
        duration = int(float(self.store.get("pill_duration", 1.1)) * 1000)
        self._hide_timer.start(max(300, duration))
        self._target_hwnd = None

    def _undo_last_paste(self):
        if not self._last_paste_hwnd or time.monotonic() - self._last_paste_at > 7:
            self._expire_undo()
            return
        hwnd = self._last_paste_hwnd
        self._expire_undo()
        threading.Thread(target=self.paster.undo, args=(hwnd,), daemon=True).start()

    def _expire_undo(self):
        self._last_paste_hwnd = None
        self.settings.set_undo_available(False)

    def _escape(self):
        if self.state == "recording":
            self._partial_timer.stop()
            self._restore_audio_async()
            self._recording_generation += 1
            self._recording_mode = "dictate"
            self._ai_edit_selection = ""
            if self._live_session is not None:
                self._live_session.cancel()
                self._live_session = None
            if self._stream_transcriber is not None:
                self._stream_transcriber.cancel()
                self._stream_transcriber = None
            self._chunker = None
            self._stream_raw_pieces = []
            self._live_inserted_text = ""
            self._live_committed_text = ""
            self._live_last_partial_text = ""
            self._live_reconciled_text = ""
            try:
                if self.audio:
                    self.audio.discard()
            finally:
                self.audio = None
                self.state = "idle"
                self._target_hwnd = None
                self.pill.set_preview_text("")
                self.pill.set_silence_progress(0.0)
                self.pill.dismiss()
                self._hide_timer.stop()
        elif self._pending_dialog:
            self._pending_dialog.reject()

    def _toggle_microphone_test(self, enabled: bool):
        if enabled:
            if self._calibrating_mic:
                self.settings.set_mic_test_active(False)
                return
            try:
                config = self.store.data
                self.test_audio = AudioCapture(
                    config.get("microphone"),
                    self.signals.level.emit,
                    config.get("mic_gain", 1.0),
                    config.get("noise_gate", 0.002),
                    auto_gain=bool(config.get("auto_gain", True)),
                    soft_gate=True,
                    highpass=True,
                )
                self.test_audio.start()
            except Exception as exc:
                self.test_audio = None
                self.settings.set_mic_test_active(False)
                self._show_error(f"Test mikrofonu: {exc}")
        else:
            self._stop_microphone_test()

    def _stop_microphone_test(self):
        if self.test_audio:
            capture = self.test_audio
            try:
                capture.stop()
            except Exception:
                pass
            self._update_audio_health_diagnostic(capture)
            self.test_audio = None
            self.settings.set_mic_test_active(False)
            if self._onboarding_dialog is not None:
                self._onboarding_dialog.set_microphone_testing(False)

    def _store_last_audio(self, samples) -> None:
        if samples is None or len(samples) < int(AudioCapture.sample_rate * 0.2):
            return
        max_samples = AudioCapture.sample_rate * 60
        trimmed = samples[-max_samples:].copy() if len(samples) > max_samples else samples.copy()
        self._last_audio_samples = trimmed
        self._last_audio_language = self._capture_language
        self._last_audio_format = getattr(self, "_capture_format", "plain")
        self._last_audio_category = self._capture_app_category
        self._retranscribe_action.setEnabled(True)
        self.settings.set_retranscribe_available(True, busy=self._retranscribing)

    def _clear_last_audio(self) -> None:
        self._last_audio_samples = None
        self._retranscribe_action.setEnabled(False)
        self.settings.set_retranscribe_available(False, busy=False)

    def _retranscribe_last_audio(self):
        if self._retranscribing:
            return
        if self.state != "idle":
            self.settings.set_banner("Zakończ bieżące dyktowanie przed ponownym przeliczeniem.", "info")
            return
        if self._last_audio_samples is None or len(self._last_audio_samples) == 0:
            self.settings.set_banner("Brak ostatniego nagrania w pamięci RAM.", "info")
            return
        if not self.engine.ready:
            self.settings.set_banner("Poczekaj, aż aktywny model zakończy ładowanie.", "info")
            return
        self._retranscribing = True
        self._retranscribe_action.setEnabled(False)
        self.settings.set_retranscribe_available(True, busy=True)
        self.settings.set_banner(
            f"Przeliczam ostatnie nagranie modelem {self.engine.model_name}…",
            "info",
        )
        samples = self._last_audio_samples.copy()
        language = self._last_audio_language
        fmt = self._last_audio_format
        category = self._last_audio_category
        engine = self.engine
        context_terms = self._speech_context_terms()

        def worker():
            try:
                is_whisper = getattr(engine, "_engine_kind", "") in ("whisper", "faster_whisper")
                beam = 3 if is_whisper else None
                try:
                    raw = engine.transcribe(
                        samples,
                        None if language == "auto" else language,
                        vad_filter=True,
                        context_terms=context_terms,
                        beam_size=beam,
                    )
                except TypeError:
                    raw = engine.transcribe(
                        samples,
                        None if language == "auto" else language,
                        vad_filter=True,
                        context_terms=context_terms,
                    )
                formatted = self._format_transcript(raw, fmt=fmt, app_category=category)
                if formatted:
                    formatted = self._maybe_polish_text(formatted, language=language, app_category=category)
                self.signals.retranscribe_ready.emit(formatted, "")
            except Exception as exc:
                self.signals.retranscribe_ready.emit("", str(exc))

        threading.Thread(target=worker, name="VoiceTyper-retranscribe", daemon=True).start()

    def _on_retranscribe_ready(self, text: str, error: str):
        self._retranscribing = False
        has_audio = self._last_audio_samples is not None
        self._retranscribe_action.setEnabled(has_audio)
        self.settings.set_retranscribe_available(has_audio, busy=False)
        if error:
            self.settings.set_banner(f"Ponowne przeliczenie nie powiodło się: {error}", "error")
            return
        cleaned = (text or "").strip()
        if not cleaned:
            self.settings.set_banner("W ostatnim nagraniu nie rozpoznano mowy.", "info")
            return
        self._record_completed_dictation(cleaned)
        try:
            self.paster.copy_text(cleaned)
        except Exception:
            pass
        snippet = (cleaned[:110] + "…") if len(cleaned) > 110 else cleaned
        self.settings.set_banner(f"Przeliczono i skopiowano do schowka: {snippet}", "success")
        self._play_cue("done")

    def _calibrate_microphone(self):
        if self._calibrating_mic:
            return
        if self.state != "idle":
            self.settings.set_banner("Zakończ bieżące dyktowanie przed kalibracją mikrofonu.", "info")
            return
        self._stop_microphone_test()
        self._calibrating_mic = True
        self.settings.set_mic_calibration_state(True)
        self.settings.set_banner(
            "Zachowaj ciszę przez 3 sekundy — mierzę poziom szumu tła pokoju…",
            "info",
        )
        device_name = self.store.get("microphone")

        def worker():
            capture = AudioCapture(
                device_name,
                level_callback=self.signals.level.emit,
                gain=1.0,
                noise_gate=0.0,
                store_chunks=True,
                auto_gain=False,
                soft_gate=False,
                highpass=True,
            )
            try:
                capture.start()
                time.sleep(3.0)
                samples = capture.stop()
                result = calibrate_noise_floor(samples, sample_rate=AudioCapture.sample_rate)
                note = ""
                if result.peak_rms > 0.20:
                    note = " (wykryto głośny dźwięk w trakcie — w razie potrzeby powtórz w ciszy)"
                self.signals.mic_calibrated.emit(
                    True,
                    float(result.noise_floor_rms),
                    float(result.recommended_gate),
                    note,
                )
            except Exception as exc:
                try:
                    capture.discard()
                except Exception:
                    pass
                self.signals.mic_calibrated.emit(False, 0.0, 0.0, str(exc))

        threading.Thread(target=worker, name="VoiceTyper-mic-calibrate", daemon=True).start()

    def _on_mic_calibrated(self, ok: bool, floor_rms: float, recommended_gate: float, detail: str):
        self._calibrating_mic = False
        self.settings.set_mic_calibration_state(False)
        self.settings.set_mic_level(0.0)
        if not ok:
            msg = f"Kalibracja mikrofonu nie powiodła się: {detail}"
            self.settings.set_banner(msg, "error")
            if self._onboarding_dialog is not None:
                self._onboarding_dialog.set_calibration_status(msg, busy=False)
            return
        self.store.set("noise_gate", recommended_gate)
        self.settings.load_settings(self.store.data)
        msg = f"Skalibrowano mikrofon — szum tła: {floor_rms:.4f}, bramka szumów: {recommended_gate:.3f}{detail}."
        self.settings.set_banner(msg, "success")
        if self._onboarding_dialog is not None:
            self._onboarding_dialog.set_calibration_status(msg, busy=False)

    def _set_live_level(self, value: float):
        self.pill.set_level(value)
        self.settings.set_mic_level(value)
        if self._onboarding_dialog is not None and self._onboarding_dialog.isVisible():
            self._onboarding_dialog.set_level(value)
        if self.test_audio is not None:
            self._diag_frame_counter += 1
            if self._diag_frame_counter >= 16:
                self._diag_frame_counter = 0
                self._update_audio_health_diagnostic(self.test_audio)

    def _refresh_devices(self):
        devices = self._devices()
        selected = self.store.get("microphone")
        names = {name for name, _index in devices}
        if selected and selected not in names:
            selected = None
            self.store.set("microphone", None)
        self.settings.refresh_devices(devices, selected)

    def _open_benchmark(self):
        if self.state != "idle":
            self._show_error("Zakończ bieżące dyktowanie przed testem modeli.")
            return
        if not self.engine.ready:
            self._show_error("Poczekaj, aż bieżący model zakończy ładowanie.")
            return
        if self._benchmark_dialog is not None:
            self._benchmark_dialog.show()
            self._benchmark_dialog.raise_()
            self._benchmark_dialog.activateWindow()
            return
        dialog = ModelBenchmarkDialog(self.settings, palette=self._palette)
        dialog.start_recording_requested.connect(self._benchmark_start_recording)
        dialog.stop_recording_requested.connect(self._benchmark_stop_recording)
        dialog.run_requested.connect(self._run_model_benchmark)
        dialog.cancel_requested.connect(self._cancel_benchmark)
        dialog.finished.connect(lambda _result, current=dialog: self._benchmark_dialog_closed(current))
        self._benchmark_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _cancel_benchmark(self):
        self._benchmark_cancel.set()

    def _benchmark_dialog_closed(self, dialog):
        if self._benchmark_dialog is dialog:
            if self.state == "benchmark_recording":
                self._benchmark_stop_recording()
            elif self.state == "benchmarking":
                self._cancel_benchmark()
            self._benchmark_samples = None
            self._benchmark_dialog = None

    def _benchmark_start_recording(self):
        if self.state != "idle" or self._benchmark_dialog is None:
            return
        self._stop_microphone_test()
        self._benchmark_samples = None
        self._benchmark_elapsed = 0
        try:
            config = self.store.data
            capture = AudioCapture(
                config.get("microphone"),
                gain=config.get("mic_gain", 1.0),
                noise_gate=config.get("noise_gate", 0.002),
                auto_gain=bool(config.get("auto_gain", True)),
                soft_gate=True,
                highpass=True,
            )
            capture.start()
            self._benchmark_capture = capture
            self.state = "benchmark_recording"
            self._benchmark_dialog.set_recording(True)
            self._benchmark_dialog.set_status("Przeczytaj wzorzec naturalnym tempem; nagranie zatrzyma się po 30 sekundach.")
            self._benchmark_record_timer.start()
        except Exception as exc:
            self._benchmark_capture = None
            self.state = "idle"
            self._benchmark_dialog.set_status(f"Nie udało się uruchomić mikrofonu: {exc}")

    def _benchmark_record_tick(self):
        if self.state != "benchmark_recording":
            self._benchmark_record_timer.stop()
            return
        self._benchmark_elapsed += 1
        if self._benchmark_dialog is not None:
            self._benchmark_dialog.set_status(f"Nagrywam próbkę… {self._benchmark_elapsed}/30 s")
        if self._benchmark_elapsed >= 30:
            self._benchmark_stop_recording()

    def _benchmark_stop_recording(self):
        self._benchmark_record_timer.stop()
        capture = self._benchmark_capture
        self._benchmark_capture = None
        if self.state != "benchmark_recording" or capture is None:
            return
        try:
            samples = capture.stop()
            self._benchmark_samples = samples
            seconds = len(samples) / AudioCapture.sample_rate
            self.state = "idle"
            if self._benchmark_dialog is not None:
                self._benchmark_dialog.set_audio_ready(seconds)
                self._benchmark_dialog.set_status("Próbka gotowa. Ten sam dźwięk trafi kolejno do każdego modelu.")
        except Exception as exc:
            self.state = "idle"
            if self._benchmark_dialog is not None:
                self._benchmark_dialog.set_status(f"Błąd kończenia nagrania: {exc}")

    @staticmethod
    def _physical_memory_gb():
        try:
            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.ullTotalPhys / (1024 ** 3), status.ullAvailPhys / (1024 ** 3)
        except Exception:
            pass
        return None, None

    @staticmethod
    def _benchmark_hardware():
        cpu = os.environ.get("PROCESSOR_IDENTIFIER") or platform.processor() or platform.machine()
        cores = os.cpu_count() or 0
        total, available = VoiceTyperApp._physical_memory_gb()
        memory_text = (f"RAM: {total:.1f} GB łącznie, {available:.1f} GB wolne podczas testu"
                       if total is not None else "RAM: niedostępna")
        return f"CPU: {cpu}; wątki logiczne: {cores}; {memory_text}"

    def _run_model_benchmark(self, reference: str, models):
        if self.state != "idle" or self._benchmark_samples is None or self._benchmark_dialog is None:
            return
        if not self.engine.ready:
            self._benchmark_dialog.set_status("Bieżący model nie jest gotowy; ponów próbę po jego załadowaniu.")
            return
        _total_ram, available_ram = self._physical_memory_gb()
        if available_ram is not None:
            large_selected = "large-v3-turbo" in models
            medium_selected = any(name in models for name in ("small", "parakeet-v3"))
            if large_selected and available_ram < 5.0:
                warning = (f"Dostępne jest {available_ram:.1f} GB RAM-u, a Large Turbo może wymagać kilku GB więcej. "
                           "Test może mocno spowolnić komputer lub zakończyć się błędem pamięci. Kontynuować?")
            elif medium_selected and available_ram < 2.5:
                warning = (f"Windows zgłasza tylko {available_ram:.1f} GB wolnego RAM-u. "
                           "Test modeli Small / Parakeet v3 może spowolnić komputer. Kontynuować?")
            else:
                warning = ""
            if warning:
                answer = QMessageBox.question(
                    self._benchmark_dialog, "Mało wolnej pamięci", warning,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
        samples = self._benchmark_samples.copy()
        context_terms = self._speech_context_terms()
        selected_model = self.engine.model_name
        configured_language = self.store.get("language", "pl")
        benchmark_language = None if configured_language == "auto" else configured_language
        self._benchmark_cancel.clear()
        self.state = "benchmarking"
        self._benchmark_dialog.set_running(True)

        def worker():
            results = []
            restore_error = ""
            try:
                self._unload_preview_engine()
                self.engine.unload()
                gc.collect()
                for name in models:
                    if self._benchmark_cancel.is_set():
                        break
                    self.signals.benchmark_progress.emit(f"Ładowanie modelu {name}… pierwszy test może też pobrać wagi.")
                    candidate = SpeechEngine(name)
                    load_started = time.perf_counter()
                    try:
                        candidate.load()
                        if self._benchmark_cancel.is_set():
                            break
                        load_seconds = time.perf_counter() - load_started
                        self.signals.benchmark_progress.emit(f"{name}: rozpoznaję tę samą próbkę…")
                        inference_started = time.perf_counter()
                        raw = candidate.transcribe(
                            samples, language=benchmark_language, vad_filter=True, context_terms=context_terms,
                        )
                        inference_seconds = time.perf_counter() - inference_started
                        text = clean_transcript(raw)
                        results.append({
                            "model": name, "load_seconds": load_seconds,
                            "inference_seconds": inference_seconds,
                            "beam_size": candidate.beam_size,
                            "wer": word_error_rate(reference, text), "text": text,
                        })
                    except Exception as exc:
                        results.append({"model": name, "error": str(exc)[:300]})
                    finally:
                        candidate.unload()
                        del candidate
                        gc.collect()
            except Exception as exc:
                results.append({"model": "benchmark", "error": str(exc)[:300]})
            finally:
                self.signals.benchmark_progress.emit(f"Przywracam wybrany model: {selected_model}…")
                try:
                    self.engine.load()
                except Exception as exc:
                    restore_error = str(exc)[:300]
                self.signals.benchmark_finished.emit(results, self._benchmark_hardware(), restore_error)

        thread = threading.Thread(target=worker, name="VoiceTyper-model-benchmark", daemon=True)
        try:
            thread.start()
        except RuntimeError as exc:
            self.state = "idle"
            self._benchmark_dialog.set_running(False)
            self._benchmark_dialog.set_status(f"Nie udało się uruchomić testu: {exc}")

    def _benchmark_progress(self, message):
        if self._benchmark_dialog is not None:
            self._benchmark_dialog.set_status(message)

    def _benchmark_finished(self, results, hardware, restore_error):
        self.state = "idle"
        self.settings.set_model_status(
            self.engine.ready, not self.engine.ready, self._model_status_detail() if self.engine.ready else ""
        )
        if self._benchmark_dialog is not None:
            self._benchmark_dialog.set_results(results, hardware, restore_error)
        if restore_error:
            self._show_error("Test zakończony, ale nie udało się przywrócić modelu. Użyj przycisku ponownego ładowania.")

    def _retry_model(self):
        if self._model_loading:
            return
        self._switch_model(self.store.get("model", "tiny"))

    def _switch_model(self, name: str):
        if self.state != "idle" or self._model_loading:
            self.settings.load_settings(self.store.data)
            self._show_error("Zmień model po zakończeniu bieżącej operacji.")
            return
        if name == "parakeet-v3":
            _total_ram, available_ram = self._physical_memory_gb()
            if available_ram is not None and available_ram < 2.2:
                answer = QMessageBox.question(
                    self.settings, "Mało wolnej pamięci",
                    f"Dostępne jest tylko {available_ram:.1f} GB RAM-u. Parakeet v3 wymaga ok. 640 MB na dysku i ~1,5 GB RAM-u podczas ładowania. Kontynuować?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    self.settings.load_settings(self.store.data)
                    return
        if name == "large-v3-turbo":
            _total_ram, available_ram = self._physical_memory_gb()
            if available_ram is not None and available_ram < 5.0:
                answer = QMessageBox.question(
                    self.settings, "Duży model lokalny",
                    f"Dostępne jest tylko {available_ram:.1f} GB RAM-u. Large Turbo może wymagać kilku GB więcej i spowolnić lub zatrzymać system. Pobiera się tylko po wybraniu. Kontynuować?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    self.settings.load_settings(self.store.data)
                    return
        if name == GROQ_MODEL_ID and not self._api_key_for_model(GROQ_MODEL_ID):
            self.settings.set_model_status(
                self.engine.ready,
                False,
                f"wklej klucz Groq API poniżej · aktywny: {self.engine.model_name}",
            )
            return
        if name == DEEPGRAM_MODEL_ID and not self._api_key_for_model(DEEPGRAM_MODEL_ID):
            self.settings.set_model_status(
                self.engine.ready,
                False,
                f"wklej klucz Deepgram API poniżej · aktywny: {self.engine.model_name}",
            )
            return
        wanted_key = self._api_key_for_model(name)
        if name == self.engine.model_name and self.engine.ready and (
            not self.engine.is_cloud or self.engine.api_key == wanted_key
        ):
            self.store.set("model", name)
            return
        self.settings.set_model_status(False, False)
        self.state = "loading_model"
        self._model_loading = True
        self._model_load_generation += 1
        generation = self._model_load_generation
        previous_engine = self.engine
        candidate = SpeechEngine(name, api_key=wanted_key)

        def worker():
            try:
                # Avoid holding both sets of weights in RAM while switching to a large model.
                self._unload_preview_engine()
                previous_engine.unload()
                candidate.load()
                candidate.warmup()
                self.signals.model_switched.emit(generation, candidate, name, "")
            except Exception as exc:
                error = str(exc)
                fallback_engine = None
                try:
                    previous_engine.load()
                except Exception as restore_exc:
                    error += f"; nie udało się przywrócić poprzedniego modelu: {restore_exc}"
                    if previous_engine.model_name != "tiny":
                        try:
                            tiny_fallback = SpeechEngine("tiny")
                            tiny_fallback.load()
                            fallback_engine = tiny_fallback
                        except Exception:
                            fallback_engine = None
                self.signals.model_switched.emit(generation, fallback_engine or candidate, name, error)

        threading.Thread(target=worker, name="VoiceTyper-model-switch", daemon=True).start()

    def _model_switched(self, generation: int, engine, name: str, error: str):
        if generation != self._model_load_generation:
            return
        self._model_loading = False
        self.state = "idle"
        if error:
            LOGGER.warning("Model switch to '%s' failed: %s", name, error[:400])
            recovered_with_tiny = (
                not self.engine.ready
                and engine is not None
                and getattr(engine, "ready", False)
                and getattr(engine, "model_name", "") == "tiny"
            )
            if recovered_with_tiny:
                self.engine = engine
                self._last_latency_ms = None
                self.store.set("model", "tiny")
            self.settings.load_settings(self.store.data)
            self.settings.set_model_status(
                self.engine.ready, not self.engine.ready, self._model_status_detail() if self.engine.ready else ""
            )
            if recovered_with_tiny:
                summary = f"Nie udało się uruchomić modelu {name}; awaryjnie uruchomiono wbudowany model tiny."
            elif self.engine.ready:
                summary = f"Nie udało się uruchomić modelu {name}; pozostawiono poprzedni model."
            else:
                summary = f"Nie udało się uruchomić modelu {name}."
            message = f"{summary}\n\nSzczegóły: {error[:1200]}"
            if self._onboarding_dialog is not None:
                self._onboarding_dialog.set_model_status(self.engine.model_name, False, summary)
            if self.settings.isVisible():
                QMessageBox.warning(self.settings, "Nie udało się zmienić modelu", message)
            self._show_error(summary)
            return
        self.engine = engine
        self._last_latency_ms = None
        self.store.set("model", name)
        self.settings.set_model_status(True, False, self._model_status_detail())
        if self._onboarding_dialog is not None:
            self._onboarding_dialog.set_model_status(name, True, self._model_status_detail())

    def _add_dictionary_entry(self, source, target):
        mapping = dict(self.store.get("replacements", {}))
        mapping[source] = target
        self.store.set("replacements", mapping)
        self.settings.set_phrases(self.store.get("dictionary", {}), mapping)

    def _remove_dictionary_entry(self, source):
        mapping = dict(self.store.get("replacements", {}))
        mapping.pop(source, None)
        dictionary = dict(self.store.get("dictionary", {}))
        dictionary.pop(source, None)
        self.store.set("replacements", mapping)
        self.store.set("dictionary", dictionary)
        self.settings.set_phrases(dictionary, mapping)

    def _add_snippet(self, trigger: str, template: str):
        snippets = dict(self.store.get("snippets", {}))
        snippets[trigger.strip()] = template
        self.store.set("snippets", snippets)
        self.settings.set_snippets(self.store.get("snippets", {}))

    def _remove_snippet(self, trigger: str):
        snippets = dict(self.store.get("snippets", {}))
        snippets.pop(trigger, None)
        self.store.set("snippets", snippets)
        self.settings.set_snippets(self.store.get("snippets", {}))

    def _add_sample_snippets(self):
        snippets = dict(self.store.get("snippets", {}))
        for trigger, template in SAMPLE_SNIPPETS.items():
            snippets.setdefault(trigger, template)
        self.store.set("snippets", snippets)
        self.settings.set_snippets(self.store.get("snippets", {}))
        self.settings.set_banner("Dodano przykładowe szablony głosowe (np. „podpis formalny”, „notatka ze spotkania”).", "success")

    def _discover_ai_models(self):
        provider = str(self.store.get("ai_provider", "groq") or "groq").strip().lower()
        base_url = str(
            self.store.get("ai_base_url")
            or (DEFAULT_OLLAMA_URL if provider == "ollama" else DEFAULT_OPENAI_COMPAT_URL)
        ).strip()
        api_key = str(self.store.get("ai_api_key", "") or "").strip()
        self.settings.set_discovered_ai_models([], f"Szukam modeli na {base_url}…")

        def worker():
            try:
                if provider == "ollama":
                    models = discover_ollama_models(base_url)
                else:
                    models = discover_openai_models(base_url, api_key=api_key)
                if models:
                    self.signals.ai_models_discovered.emit(
                        models, f"Wykryto {len(models)} model(i) na {base_url}."
                    )
                else:
                    self.signals.ai_models_discovered.emit(
                        [],
                        f"Połączono z {base_url}, ale nie znaleziono zainstalowanych modeli (np. uruchom: ollama pull qwen2.5:7b).",
                    )
            except Exception as exc:
                self.signals.ai_models_discovered.emit([], f"Nie wykryto serwera AI ({exc}).")

        threading.Thread(target=worker, name="VoiceTyper-ai-discover", daemon=True).start()

    def _on_ai_models_discovered(self, models: list[str], status_text: str):
        self.settings.set_discovered_ai_models(list(models or []), status_text)

    def _open_file_transcribe(self):
        if self._file_transcribe_dialog is None:
            self._file_transcribe_dialog = FileTranscribeDialog(
                lambda: self.engine if self.engine.ready else None,
                default_language=str(self.store.get("language", "pl")),
                context_terms_provider=self._speech_context_terms,
                postprocess_fn=lambda raw: self._format_transcript(raw, fmt="plain", app_category="document"),
                parent=self.settings if self.settings.isVisible() else None,
                palette=self._palette,
            )
            self._file_transcribe_dialog.finished.connect(self._on_file_transcribe_closed)
        self._file_transcribe_dialog.apply_theme(self._palette)
        self._file_transcribe_dialog.show()
        self._file_transcribe_dialog.raise_()
        self._file_transcribe_dialog.activateWindow()

    def _on_file_transcribe_closed(self, _result: int = 0):
        self._file_transcribe_dialog = None

    def _open_onboarding(self):
        if self._onboarding_dialog is None:
            self._onboarding_dialog = OnboardingWizardDialog(
                self.store.data,
                self._devices(),
                parent=self.settings if self.settings.isVisible() else None,
                palette=self._palette,
            )
            self._onboarding_dialog.microphone_changed.connect(self._on_onboarding_microphone_changed)
            self._onboarding_dialog.microphone_test_requested.connect(self._toggle_microphone_test)
            self._onboarding_dialog.calibrate_mic_requested.connect(self._on_onboarding_calibrate_requested)
            self._onboarding_dialog.parakeet_requested.connect(self._on_onboarding_parakeet_requested)
            self._onboarding_dialog.autostart_changed.connect(self._on_onboarding_autostart_changed)
            self._onboarding_dialog.finished_onboarding.connect(self._on_onboarding_finished)
            self._onboarding_dialog.finished.connect(self._on_onboarding_closed)
        self._onboarding_dialog.apply_theme(self._palette)
        self._onboarding_dialog.show()
        self._onboarding_dialog.raise_()
        self._onboarding_dialog.activateWindow()

    def _on_onboarding_microphone_changed(self, device_name):
        self._set_setting("microphone", device_name)
        self.settings.load_settings(self.store.data)

    def _on_onboarding_calibrate_requested(self):
        if self._onboarding_dialog is not None:
            self._onboarding_dialog.set_calibration_status("Zachowaj ciszę przez 2 sekundy — mierzę szum tła…", busy=True)
        self._calibrate_microphone()

    def _on_onboarding_parakeet_requested(self):
        self._switch_model(PARAKEET_MODEL_ID)

    def _on_onboarding_autostart_changed(self, enabled: bool):
        self._set_setting("autostart", enabled)
        self.settings.load_settings(self.store.data)

    def _on_onboarding_finished(self):
        if not self.store.get("onboarded", False):
            self.store.set("onboarded", True)

    def _on_onboarding_closed(self, _result: int = 0):
        self._stop_microphone_test()
        if not self.store.get("onboarded", False):
            self.store.set("onboarded", True)
        self._onboarding_dialog = None

    def _delete_history(self, index):
        self.store.delete_history(index)
        self.settings.set_history(self.store.get("history", []))
        self._refresh_recent_tray_menu()

    def _clear_history(self):
        answer = QMessageBox.question(self.settings, "VoiceTyper", "Usunąć całą historię?",
                                      QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
                                      QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self.store.clear_history()
            self.settings.set_history([])
            self._clear_last_audio()
            self._refresh_recent_tray_menu()

    def _reset_stats(self):
        stats = self.store.reset_stats()
        self.settings.set_stats(stats)

    def _copy_history(self, text: str):
        try:
            self.paster.copy_text(text)
        except Exception:
            self._show_error("Schowek jest niedostępny.")

    def _save_profile(self):
        if not self._last_app_key:
            self._show_error("Otwórz aplikację i rozpocznij w niej dyktowanie.")
            return
        profiles = dict(self.store.get("profiles", {}))
        profiles[self._last_app_key] = {
            "format_mode": self.store.get("format_mode", "plain"),
        }
        self.store.set("profiles", profiles)
        self.settings.set_profile_status(self._last_app_name, True)

    def _delete_profile(self):
        profiles = dict(self.store.get("profiles", {}))
        profiles.pop(self._last_app_key, None)
        self.store.set("profiles", profiles)
        self.settings.set_profile_status(self._last_app_name or "bieżąca aplikacja", False)

    def _export_diagnostics(self):
        path, _ = QFileDialog.getSaveFileName(self.settings, "Raport diagnostyczny", "VoiceTyper-diagnostics.json", "JSON (*.json)")
        if not path:
            return
        try:
            report = {
                "app_version": __version__,
                "build_number": self._build_number(),
                "active_code_sha": self._active_code_sha(),
                "fast_code_updates": self.store.get("fast_code_updates"),
                "windows": platform.platform(),
                "python": platform.python_version(),
                "model": self.store.get("model"),
                "model_backend": self.engine.backend_label,
                "cpu_threads": self.engine.cpu_threads,
                "last_latency_ms": self._last_latency_ms,
                "model_ready": self.engine.ready,
                "model_error": str(self.engine.error)[:300] if self.engine.error else None,
                "language": self.store.get("language"),
                "mode": self.store.get("mode"),
                "hotkey": self.store.get("hotkey"),
                "format_mode": self.store.get("format_mode"),
                "live_preview": self.store.get("live_preview"),
                "streaming_chunks": self.store.get("streaming_chunks"),
                "live_insert": self.store.get("live_insert"),
                "auto_stop_silence": self.store.get("auto_stop_silence"),
                "auto_stop_seconds": self.store.get("auto_stop_seconds"),
                "release_channel": self.store.get("release_channel"),
                "theme": self.store.get("theme"),
                "close_to_tray": self.store.get("close_to_tray"),
                "minimize_to_tray": self.store.get("minimize_to_tray"),
                "start_minimized": self.store.get("start_minimized"),
                "auto_check_updates": self.store.get("auto_check_updates"),
                "autostart": self.store.get("autostart"),
                "history_enabled": self.store.get("history_enabled"),
                "encrypt_history": self.store.get("encrypt_history"),
                "log_file": str(get_log_file_path()),
                "audio_devices": [name for name, _ in self._devices()],
            }
            Path(path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            self.settings.set_banner("Raport diagnostyczny został zapisany.", "success")
        except OSError as exc:
            LOGGER.warning("Diagnostics export failed: %s", exc)
            self._show_error(f"Raport: {exc}")

    def _updates_dir(self) -> Path:
        return code_updates_root(app_directory())

    def _confirm_overlay_healthy(self):
        try:
            mark_overlay_healthy(self._updates_dir())
        except Exception:
            pass
        self.settings.set_version_info(f"v{__version__} · {self._version_summary()}", str(get_log_file_path()))
        self.settings.set_update_status(self._version_summary())

    def _active_code_sha(self) -> str | None:
        if not getattr(sys, "frozen", False):
            return None
        active_sha, _files = load_active_overlay_manifest(self._updates_dir())
        return active_sha

    def _version_summary(self) -> str:
        build = self._build_number()
        active_sha = self._active_code_sha()
        if active_sha:
            return f"Build {build} · kod main@{active_sha[:7]}"
        if build > 0:
            return f"Build {build} · wersja wbudowana"
        return f"Wersja {__version__} · tryb deweloperski"

    def _check_release_updates(self):
        self._check_updates(silent=False, force_release=True)

    def _check_updates(self, silent: bool = False, force_release: bool = False):
        if self._update_check_in_progress or self._update_download_in_progress:
            return
        self._update_check_in_progress = True
        self._silent_update_check = silent
        status_text = (
            "Sprawdzanie pełnych wydań…"
            if force_release
            else "Sprawdzanie aktualizacji…"
        )
        self.settings.set_update_progress(None)
        self.settings.set_update_busy(True, status_text if not silent else None)
        threading.Thread(target=self._update_worker, args=(force_release,), daemon=True).start()

    def _build_info(self) -> dict:
        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
        candidates = [root / "assets" / "build_info.json", Path(sys.executable).resolve().parent / "build_info.json"]
        for path in candidates:
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    return loaded
            except Exception:
                pass
        return {}

    def _build_number(self):
        try:
            return int(self._build_info().get("run_number", 0))
        except Exception:
            return 0

    def _local_code_hashes(self) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
        """Return (effective_py_files, native_boundary_files, reusable_overlay_files)."""
        if not getattr(sys, "frozen", False):
            repo_root = Path(__file__).resolve().parent.parent
            py_files, native_files = collect_local_source_hashes(repo_root)
            return py_files, native_files, {}
        build_info = self._build_info()
        base_py = build_info.get("files") if isinstance(build_info.get("files"), dict) else {}
        base_native = build_info.get("native_hashes") if isinstance(build_info.get("native_hashes"), dict) else {}
        active_sha, overlay_files = load_active_overlay_manifest(self._updates_dir())
        if active_sha and overlay_files:
            return overlay_files, base_native, overlay_files
        return base_py, base_native, {}

    def _custom_manifest_url(self) -> str:
        raw = str(self.store.get("update_source_url", "") or "").strip()
        if not raw or raw == DEFAULT_UPDATE_SOURCE_URL:
            return ""
        return raw

    def _check_github_releases(self, fallback_reason: str = ""):
        custom_manifest = self._custom_manifest_url()
        if custom_manifest:
            candidate = fetch_manifest_update(
                custom_manifest,
                current_version=__version__,
                current_build=self._build_number(),
            )
            if candidate:
                payload = json.dumps({
                    "digest": candidate.get("digest", ""),
                    "version": candidate.get("version") or candidate.get("tag", ""),
                    "notes": candidate.get("notes", ""),
                    "source": "manifest",
                })
                self.signals.update_check.emit(candidate["url"], "update", payload)
                return
            self.signals.update_check.emit("", "current", "manifest")
            return

        preview = self.store.get("release_channel", DEFAULTS["release_channel"]) == "preview"
        releases = fetch_releases(include_prerelease=preview)
        candidate = select_latest_release(releases, self._build_number(), include_prerelease=preview)
        if candidate:
            payload = json.dumps({
                "digest": candidate.get("digest", ""),
                "version": candidate.get("tag", ""),
                "notes": candidate.get("notes", ""),
                "source": "github",
            })
            self.signals.update_check.emit(candidate["url"], "update", payload)
            return
        if fallback_reason:
            self.signals.update_check.emit("", "release_pending", fallback_reason)
            return
        self.signals.update_check.emit("", "current", "")

    def _update_worker(self, force_release: bool = False):
        try:
            custom_manifest = self._custom_manifest_url()
            use_fast = (
                (not force_release)
                and (not custom_manifest)
                and bool(self.store.get("fast_code_updates", True))
            )
            if use_fast:
                try:
                    remote = fetch_main_tree()
                    local_py, local_native, reusable_overlay = self._local_code_hashes()
                    state = load_overlay_state(self._updates_dir()) if getattr(sys, "frozen", False) else {}
                    plan = plan_code_sync(
                        remote,
                        local_py,
                        local_native,
                        failed_shas=state.get("failed_shas") or [],
                        reusable_overlay_files=reusable_overlay,
                    )
                    if plan.status == "code_update":
                        with self._update_plan_lock:
                            self._pending_code_plan = plan
                        summary = json.dumps({
                            "changed": len(plan.changed_files),
                            "deleted": len(plan.deleted_files),
                            "bytes": plan.download_bytes,
                            "sha": plan.commit_sha[:7],
                        })
                        self.signals.update_check.emit(plan.commit_sha, "code_update", summary)
                        return
                    if plan.status == "up_to_date":
                        self.signals.update_check.emit("", "current", "main")
                        return
                    # plan.status == "needs_release": fall back cleanly to GitHub Releases.
                    self._check_github_releases(fallback_reason=plan.reason)
                    return
                except Exception as exc:
                    LOGGER.info("Fast code sync check fell back to releases: %s", exc)
                    self._check_github_releases()
                    return
            self._check_github_releases()
        except Exception as exc:
            friendly = format_update_error(exc)
            LOGGER.warning("Update check failed: %s (%s)", friendly, exc)
            self.signals.update_check.emit("", "error", friendly)

    def _update_result(self, url, status, detail=""):
        silent_check = self._silent_update_check
        if status in ("downloaded", "download_error", "code_applied", "code_error"):
            self._update_download_in_progress = False
        else:
            self._update_check_in_progress = False
            self._silent_update_check = False
        if status not in ("downloaded", "code_applied"):
            self.settings.set_update_busy(False)
            self.settings.set_update_progress(None)

        if status == "code_update":
            with self._update_plan_lock:
                plan = self._pending_code_plan
            self.settings.set_update_available(True)
            try:
                meta = json.loads(detail)
            except Exception:
                meta = {}
            changed_count = int(meta.get("changed", 0))
            deleted_count = int(meta.get("deleted", 0))
            kb = max(1, (int(meta.get("bytes", 0)) + 1023) // 1024)
            short_sha = str(meta.get("sha") or url[:7])
            parts = []
            if changed_count:
                parts.append(f"{changed_count} zm. plik(ów)")
            if deleted_count:
                parts.append(f"{deleted_count} usuniętych")
            delta_desc = ", ".join(parts) or "aktualizacja kodu"
            self.settings.set_update_status(f"Dostępna szybka aktualizacja z main@{short_sha} ({delta_desc}, ~{kb} KB)")
            if silent_check:
                # Never interrupt user work with an unsolicited popup on startup.
                return
            self.open_settings()
            self.settings.select_tab(4)
            if not getattr(sys, "frozen", False):
                self.settings.set_banner(
                    f"Nowszy kod na main ({short_sha}: {delta_desc}, ~{kb} KB). Uruchom git pull w trybie deweloperskim.",
                    "info",
                )
                return
            if plan is None:
                return
            answer = QMessageBox.question(
                self.settings, "Aktualizacja VoiceTyper",
                f"Dostępna szybka aktualizacja kodu z main ({short_sha}: {delta_desc}, ~{kb} KB).\n"
                "Pobrać zmienione pliki i uruchomić ponownie w kilka sekund?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer == QMessageBox.StandardButton.Yes:
                self._update_download_in_progress = True
                self.settings.set_update_busy(True, "Pobieranie plików z main…")
                self.settings.set_update_progress(0, "Pobieranie plików z main…")
                threading.Thread(target=self._download_code_update_worker, args=(plan,), daemon=True).start()
        elif status == "code_applied":
            self.settings.set_update_progress(100, "Uruchamianie ponownie z nową wersją…")
            self.settings.set_update_busy(True, "Uruchamianie ponownie z nową wersją…")
            try:
                schedule_app_restart(os.getpid(), Path(sys.executable))
                self.quit()
            except Exception as exc:
                LOGGER.error("Restart after code update failed: %s", exc)
                self.settings.set_update_progress(None)
                self.settings.set_update_busy(False, "Zaktualizowano — uruchom ponownie ręcznie")
                self.settings.set_banner(
                    f"Nowe pliki są gotowe, ale automatyczny restart nie wystartował: {exc}",
                    "error",
                )
        elif status == "code_error":
            LOGGER.warning("Fast code update failed: %s", detail)
            self.settings.set_update_busy(False, "Szybka aktualizacja nie powiodła się")
            answer = QMessageBox.question(
                self.settings, "Aktualizacja VoiceTyper",
                f"Szybka aktualizacja plików z main nie powiodła się:\n{detail}\n\n"
                "Czy spróbować awaryjnej aktualizacji przez pełny instalator z wydania GitHub?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer == QMessageBox.StandardButton.Yes:
                self._check_updates(silent=False, force_release=True)
        elif status == "release_pending":
            self.settings.set_update_available(False)
            self.settings.set_update_status("Wymagany pełny instalator (oczekiwanie na wydanie)")
            if not silent_check:
                self.settings.set_banner(
                    f"{detail} Pełny instalator w GitHub Releases nie jest jeszcze gotowy.",
                    "info",
                )
        elif status == "update" and url:
            meta: dict = {}
            try:
                loaded = json.loads(detail)
                if isinstance(loaded, dict):
                    meta = loaded
            except Exception:
                meta = {"digest": detail}
            digest = str(meta.get("digest", "")).strip()
            version_label = str(meta.get("version", "")).strip() or "nowa wersja"
            notes = str(meta.get("notes", "")).strip()

            self.settings.set_update_available(True)
            self.settings.set_update_status(f"Dostępna aktualizacja · {version_label}")
            if not digest:
                self.settings.set_update_status("Brak sumy kontrolnej aktualizacji")
                if not silent_check:
                    self.settings.set_banner(
                        "To wydanie nie publikuje sumy SHA-256 — pobieranie zostało zablokowane ze względów bezpieczeństwa.",
                        "error",
                    )
                return
            if silent_check:
                # Quietly highlight availability in Settings without stealing focus.
                return
            self.open_settings()
            self.settings.select_tab(4)
            if not getattr(sys, "frozen", False):
                try:
                    validate_release_url(url)
                except ValueError as exc:
                    self.settings.set_update_status("Nieprawidłowy adres aktualizacji")
                    self.settings.set_banner(str(exc), "error")
                    return
                self.settings.set_banner(f"Dostępna aktualizacja ({version_label}). Otwieranie instalatora…", "info")
                QDesktopServices.openUrl(QUrl(url))
                return
            prompt = f"Dostępna jest aktualizacja VoiceTyper ({version_label})."
            if notes:
                excerpt = notes[:500] + ("…" if len(notes) > 500 else "")
                prompt += f"\n\nCo nowego:\n{excerpt}"
            prompt += "\n\nPobrać i uruchomić instalator teraz?"
            answer = QMessageBox.question(
                self.settings,
                "Aktualizacja VoiceTyper",
                prompt,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer == QMessageBox.StandardButton.Yes:
                self._update_download_in_progress = True
                self.settings.set_update_busy(True, "Pobieranie instalatora…")
                self.settings.set_update_progress(0, "Pobieranie instalatora…")
                threading.Thread(target=self._download_update_worker, args=(url, digest), daemon=True).start()
        elif status == "downloaded":
            self.settings.set_update_progress(100, "Uruchamianie instalatora…")
            self.settings.set_update_busy(True, "Instalowanie aktualizacji…")
            try:
                schedule_installer_after_exit(Path(url), os.getpid(), Path(sys.executable))
                self.quit()
            except Exception as exc:
                LOGGER.error("Installer handoff failed: %s", exc)
                self.settings.set_update_progress(None)
                self.settings.set_update_busy(False, "Nie udało się uruchomić instalatora")
                self.settings.set_banner(f"Aktualizacja pobrana, ale instalacja nie wystartowała: {exc}", "error")
        elif status == "download_error":
            LOGGER.warning("Update download failed: %s", detail)
            self.settings.set_update_busy(False, "Pobieranie nie powiodło się")
            self.settings.set_banner(f"Nie udało się pobrać aktualizacji: {detail}", "error")
        elif status == "current":
            self.settings.set_update_available(False)
            self.settings.set_update_status(f"Aktualna · {self._version_summary()}")
            if not silent_check:
                message = (
                    "Wszystkie pliki aplikacji są zgodne z najnowszą wersją na main."
                    if detail == "main"
                    else "Masz już najnowszą dostępną wersję VoiceTyper."
                )
                self.settings.set_banner(message, "success")
        else:
            self.settings.set_update_status("Nie udało się sprawdzić aktualizacji")
            if not silent_check:
                self.settings.set_banner(detail or "Nie udało się sprawdzić aktualizacji.", "error")

    def _update_progress(self, percent):
        self.settings.set_update_progress(percent, f"Pobieranie aktualizacji · {percent}%")

    def _download_code_update_worker(self, plan: CodeSyncPlan):
        try:
            def on_progress(done: int, total: int):
                if total > 0:
                    self.signals.update_progress.emit(min(100, done * 100 // total))

            apply_code_update(plan, self._updates_dir(), self._build_number(), progress=on_progress)
            self.signals.update_check.emit(plan.commit_sha, "code_applied", "")
        except Exception as exc:
            self.signals.update_check.emit("", "code_error", format_update_error(exc))

    def _download_update_worker(self, url, digest):
        try:
            if not digest:
                raise ValueError("Brak sumy SHA-256 dla instalatora. Aktualizacja została zablokowana.")
            root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "VoiceTyper" / "Updates"
            installer = download_installer(url, digest, root / "VoiceTyper-Setup.exe", self.signals.update_progress.emit)
            self.signals.update_check.emit(str(installer), "downloaded", "")
        except Exception as exc:
            self.signals.update_check.emit("", "download_error", format_update_error(exc))

    def _reset_settings(self):
        answer = QMessageBox.question(self.settings, "VoiceTyper", "Przywrócić ustawienia domyślne?",
                                      QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
                                      QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._write_autostart(False, persist=False)
        except OSError:
            pass
        self._unload_preview_engine()
        self.store.reset(preserve_keys=("history", "model"))
        self.settings.load_settings(self.store.data)
        self._apply_theme(str(self.store.get("theme", "system")))
        self.hotkeys.set_hotkey(self.store.get("hotkey", "f9"))
        self.hotkeys.set_edit_hotkey(self.store.get("ai_edit_hotkey", "f10"))
        self._refresh_tray_icons()
        self._refresh_recent_tray_menu()
        if self.engine.model_name != DEFAULTS["model"]:
            self._switch_model(DEFAULTS["model"])
        elif self.store.get("model") != DEFAULTS["model"]:
            self.store.set("model", DEFAULTS["model"])
            self.settings.load_settings(self.store.data)
        self.settings.set_banner("Przywrócono ustawienia domyślne.", "info")

    def _show_error(self, message: str):
        # Never clobber self.state here: errors raised while busy (e.g. trying to
        # switch models during recording) must not corrupt the active state machine.
        LOGGER.warning("Application notice: %s", message)
        if hasattr(self, "settings") and self.settings.isVisible():
            self.settings.set_banner(message, "error")
        self.pill.set_preview_text("Błąd")
        self.pill.set_state("error")
        self.pill.reveal()
        self._hide_timer.start(1700)
        self._tray.setToolTip(f"VoiceTyper · {message}")
        QTimer.singleShot(3500, lambda: self._tray.setToolTip("VoiceTyper · gotowy do dyktowania"))

    def quit(self):
        self._hide_timer.stop()
        self._undo_timer.stop()
        self._partial_timer.stop()
        self._benchmark_record_timer.stop()
        self._theme_watch_timer.stop()
        self._benchmark_cancel.set()
        self.ducker.restore()
        self._recording_generation += 1
        if self._live_session is not None:
            self._live_session.cancel()
            self._live_session = None
        if self._stream_transcriber is not None:
            self._stream_transcriber.cancel()
            self._stream_transcriber = None
        self._chunker = None
        if self.audio:
            try:
                self.audio.discard()
            except Exception:
                pass
            self.audio = None
        if self._benchmark_capture:
            try:
                self._benchmark_capture.discard()
            except Exception:
                pass
            self._benchmark_capture = None
        self._stop_microphone_test()
        self._clear_last_audio()
        self._unload_preview_engine()
        self._paste_executor.shutdown(wait=False, cancel_futures=True)
        if self._pending_dialog:
            self._pending_dialog.close()
            self._pending_dialog = None
        if self._benchmark_dialog:
            self._benchmark_dialog.close()
            self._benchmark_dialog = None
        if self._onboarding_dialog:
            self._onboarding_dialog.close()
            self._onboarding_dialog = None
        if self._file_transcribe_dialog:
            self._file_transcribe_dialog.close()
            self._file_transcribe_dialog = None
        self.hotkeys.stop()
        self._tray.hide()
        self.pill.hide()
        self.settings.prepare_for_quit()
        self.settings.close()
        self.app.quit()
