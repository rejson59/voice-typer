use crate::ai_polish::{
    self, ai_missing_hint, detect_app_category, is_ai_provider_configured,
};
use crate::audio::{self, CaptureHandle};
use crate::autocorrect;
use crate::clipboard;
use crate::config::{AiProvider, AppConfig, ConfigStore, DictationMode};
use crate::hotkeys::{GlobalHotkeyListener, HotkeyEvent};
use crate::hud::{HudHandle, HudMode, HudSnapshot};
use crate::logging;
use crate::media_transcribe::{self, TranscriptSegment};
use crate::postprocess::{postprocess_transcript, PostProcessOptions};
use crate::product;
use crate::snippets::apply_voice_snippets;
use crate::stt::{self, download_local_model, transcribe_samples};
use crate::updater::{
    self, UpdateCheckOutcome, UpdateManifest,
};
use crate::voice_commands::parse_voice_commands;
use crate::win_integration::{self, TrayAction, TrayHandle, TrayIconState};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RecordingState {
    Idle,
    Listening,
    ListeningAiEdit,
    Transcribing,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BannerKind {
    Info,
    Success,
    Warning,
    Error,
}

#[derive(Debug, Clone)]
pub struct StatusBanner {
    pub message: String,
    pub kind: BannerKind,
}

#[derive(Debug, Clone)]
pub enum UpdateState {
    Idle,
    Checking,
    UpToDate { latest: String },
    Available(UpdateManifest),
    Downloading {
        manifest: UpdateManifest,
        downloaded: u64,
        total: u64,
    },
    ReadyToInstall {
        manifest: UpdateManifest,
        installer_path: PathBuf,
    },
    Error(String),
}

pub enum WorkerEvent {
    TranscriptionDone {
        text: String,
        engine_label: String,
        latency_ms: u64,
        /// Length of the recorded audio and the per-stage timings, for the diagnostics panel.
        audio_ms: u64,
        stt_ms: u64,
        ai_ms: u64,
        /// The AI correction runs in the background and will rewrite this text when ready.
        awaits_ai: bool,
        press_enter: bool,
        delete_words: usize,
        delete_sentence: bool,
    },
    AiEditDone {
        rewritten: String,
        latency_ms: u64,
    },
    TranscriptionError(String),
    LiveDictationProgress {
        session_id: u64,
        words: u32,
        /// Tail of the text typed so far — shown in the HUD so the user can see recognition works.
        preview: String,
    },
    LiveDictationFinished {
        session_id: u64,
        inserted_text: String,
        words: u32,
        chunks: u32,
        latency_ms: u64,
        audio_ms: u64,
        stt_ms: u64,
        error: Option<String>,
    },
    /// Partial transcript of the phrase being spoken right now (HUD only, never typed).
    LivePartialPreview {
        session_id: u64,
        text: String,
    },
    /// The background AI correction finished and wants to replace the text it was given.
    AsyncPolishReady {
        original: String,
        polished: String,
        elapsed_ms: u64,
    },
    /// Result of the "Sprawdź wydajność" benchmark (local Whisper, 10 s of synthetic audio).
    BenchmarkFinished {
        rtf: f32,
        audio_ms: u64,
        stt_ms: u64,
        error: Option<String>,
    },
    MicCalibrated {
        ok: bool,
        floor_rms: f32,
        recommended_gate: f32,
        detail: String,
    },
    ModelDownloadProgress {
        model_id: String,
        downloaded: u64,
        total: u64,
    },
    ModelDownloadFinished {
        model_id: String,
        result: Result<String, String>,
    },
    AiModelsDiscovered {
        models: Vec<String>,
        status: String,
    },
    /// A background `ollama pull` finished (or failed) — surfaced as a banner.
    OllamaPullFinished {
        result: Result<String, String>,
    },
    FileTranscribeProgress {
        fraction: f32,
        status: String,
    },
    FileTranscribeFinished {
        file_name: String,
        result: Result<Vec<TranscriptSegment>, String>,
    },
    UpdateCheckFinished(Result<UpdateCheckOutcome, String>),
    UpdateDownloadProgress {
        downloaded: u64,
        total: u64,
    },
    UpdateDownloadFinished {
        manifest: UpdateManifest,
        result: Result<PathBuf, String>,
    },
}

pub struct AppController {
    pub store: ConfigStore,
    pub state: RecordingState,
    pub banner: Option<StatusBanner>,
    pub microphones: Vec<String>,
    pub mic_test_capture: Option<CaptureHandle>,
    pub active_capture: Option<CaptureHandle>,
    pub recording_started_at: Option<Instant>,
    pub hud_confirm_until: Option<(Instant, String)>,
    last_hud_push: Instant,
    last_hud_mode: HudMode,
    pub calibrating_mic: bool,
    /// A "Sprawdź wydajność" benchmark is running right now.
    pub benchmark_running: bool,
    /// Lighter model proposed after a slow benchmark (model id + ready-to-show message).
    pub model_suggestion: Option<(String, String)>,
    pub last_dictated_text: String,
    pub last_sentence_len: usize,
    /// Exactly what the last dictation put into the document, so the undo shortcut can take it back
    /// put it there again (also after the AI cleanup changed the wording).
    pub last_typed_text: String,
    /// Text taken back by the undo hotkey; `Some` means the next press restores it.
    pub undo_taken_back: Option<String>,
    /// Text the background AI correction is allowed to rewrite, if it comes back untouched.
    pending_ai_original: Option<String>,
    /// Separator that was prepended to the last insertion (smart spacing).
    last_insert_prefix: String,
    /// Value of `activity::keypress_seq()` at insertion time — any later key press cancels the
    /// background rewrite.
    last_insert_key_seq: u64,
    /// Foreground process the last insertion went to.
    last_insert_app: String,
    pub pending_ai_selection: Option<String>,
    pub pending_app_category: String,
    /// Executable of the window that was focused when recording started (per-app profiles).
    pub pending_app_process: String,

    // Live (incremental) dictation state
    pub live_words: u32,
    /// Last recognized phrase, mirrored in the HUD while dictating live.
    pub live_preview: String,
    /// Stops the live partial-transcript worker (HUD preview only).
    partial_preview_stop: Option<Arc<AtomicBool>>,
    live_session_id: u64,
    live_stop: Option<Arc<AtomicBool>>,
    transcribe_watchdog: Option<Instant>,

    // Model download state
    pub downloading_model_id: Option<String>,
    pub model_dl_bytes: u64,
    pub model_dl_total: u64,
    pub model_dl_cancel: Arc<AtomicBool>,
    /// `true` right after the user pressed "Usuń wszystkie lokalne modele" — the button flips
    /// into a confirmation state and the purge runs on the next click.
    pub model_purge_armed: bool,
    /// Timestamp (unix second) of the armed button click, used to expire stale confirms.
    pub model_purge_armed_ts: u64,

    // AI model discovery
    pub discovered_ai_models: Vec<String>,
    pub ai_discover_status: String,
    /// `true` while a background `ollama pull` runs (the UI disables the button).
    pub ollama_pull_in_flight: bool,

    // File transcription state
    pub file_transcribe_busy: bool,
    pub file_transcribe_progress: f32,
    pub file_transcribe_status: String,
    pub file_transcribe_name: String,
    pub file_transcribe_segments: Vec<TranscriptSegment>,
    pub file_transcribe_cancel: Arc<AtomicBool>,

    // Update state
    pub update_state: UpdateState,
    /// When the last update check started (shown in the System tab).
    pub last_update_check: Option<Instant>,
    /// When the next periodic check is due.
    update_next_check: Option<Instant>,
    pub update_dl_cancel: Arc<AtomicBool>,
    pub confirm_install_modal: bool,

    // Runtime handles
    pub tray_rx: Receiver<TrayAction>,
    pub _tray: TrayHandle,
    pub hud: HudHandle,
    pub hotkey_rx: Receiver<HotkeyEvent>,
    pub hotkeys: GlobalHotkeyListener,
    pub worker_tx: Sender<WorkerEvent>,
    pub worker_rx: Receiver<WorkerEvent>,
    #[cfg(feature = "local-whisper")]
    pub whisper_runtime: Arc<Mutex<Option<stt::LocalWhisperRuntime>>>,
    /// Model id that the background preloader already loaded (or is loading).
    preloaded_model: Option<String>,
}

impl AppController {
    pub fn new(store: ConfigStore) -> Self {
        let (tray_tx, tray_rx) = mpsc::channel();
        let tray = TrayHandle::start(tray_tx);
        let hud = HudHandle::start();

        let (hk_tx, hotkey_rx) = mpsc::channel();
        let hotkeys = GlobalHotkeyListener::start(
            &store.data.hotkey,
            &store.data.ai_edit_hotkey,
            &store.data.undo_hotkey,
            hk_tx,
        );

        #[cfg(feature = "local-whisper")]
        let whisper_runtime: Arc<Mutex<Option<stt::LocalWhisperRuntime>>> =
            Arc::new(Mutex::new(None));

        let (worker_tx, worker_rx) = mpsc::channel();
        let microphones = audio::list_input_devices();
        win_integration::set_close_to_tray_flag(store.data.close_to_tray);

        // Arm system-wide typing autocorrect and warm its dictionaries off the UI thread.
        autocorrect::update_settings(store.data.autocorrect_mode, &store.data.autocorrect_ignore);
        std::thread::Builder::new()
            .name("voicetyper-autocorrect-warmup".to_string())
            .spawn(autocorrect::preload)
            .ok();

        // Load the local AI model now rather than during the user's first dictation.
        ai_polish::warm_up_async(&store.data);

        Self {
            store,
            state: RecordingState::Idle,
            banner: None,
            microphones,
            mic_test_capture: None,
            active_capture: None,
            recording_started_at: None,
            hud_confirm_until: None,
            last_hud_push: Instant::now(),
            last_hud_mode: HudMode::Hidden,
            calibrating_mic: false,
            benchmark_running: false,
            model_suggestion: None,
            last_dictated_text: String::new(),
            last_sentence_len: 0,
            last_typed_text: String::new(),
            undo_taken_back: None,
            pending_ai_original: None,
            last_insert_prefix: String::new(),
            last_insert_key_seq: 0,
            last_insert_app: String::new(),
            pending_ai_selection: None,
            pending_app_category: "default".to_string(),
            pending_app_process: String::new(),
            live_words: 0,
            live_preview: String::new(),
            partial_preview_stop: None,
            live_session_id: 0,
            live_stop: None,
            transcribe_watchdog: None,
            downloading_model_id: None,
            model_dl_bytes: 0,
            model_dl_total: 0,
            model_dl_cancel: Arc::new(AtomicBool::new(false)),
            model_purge_armed: false,
            model_purge_armed_ts: 0,
            discovered_ai_models: Vec::new(),
            ai_discover_status: String::new(),
            ollama_pull_in_flight: false,
            file_transcribe_busy: false,
            file_transcribe_progress: 0.0,
            file_transcribe_status: String::new(),
            file_transcribe_name: String::new(),
            file_transcribe_segments: Vec::new(),
            file_transcribe_cancel: Arc::new(AtomicBool::new(false)),
            update_state: UpdateState::Idle,
            last_update_check: None,
            update_next_check: None,
            update_dl_cancel: Arc::new(AtomicBool::new(false)),
            confirm_install_modal: false,
            tray_rx,
            _tray: tray,
            hud,
            hotkey_rx,
            hotkeys,
            worker_tx,
            worker_rx,
            #[cfg(feature = "local-whisper")]
            whisper_runtime,
            preloaded_model: None,
        }
    }

    /// Load the selected GGML model in the background so the *first* dictation after launch is
    /// not the one that pays 2–5 s for reading the file from disk. Called at startup and whenever
    /// the user activates another model.
    pub fn ensure_model_preloaded(&mut self) {
        #[cfg(feature = "local-whisper")]
        {
            let model_id = self.store.data.local_model.clone();
            let prefer_gpu = self.store.data.prefer_gpu;
            // The key folds in the GPU preference so flipping the switch reloads the model once.
            let key = format!("{model_id}|gpu={prefer_gpu}");
            if self.store.data.stt_engine != "local_whisper"
                || self.preloaded_model.as_deref() == Some(key.as_str())
                || !stt::is_local_model_installed(&model_id)
            {
                return;
            }
            self.preloaded_model = Some(key);
            let slot = self.whisper_runtime.clone();
            let spawned = std::thread::Builder::new()
                .name("voicetyper-model-preload".to_string())
                .spawn(move || {
                    let started = Instant::now();
                    match stt::LocalWhisperRuntime::load_with_preference(&model_id, prefer_gpu) {
                        Ok(runtime) => {
                            if let Ok(mut guard) = slot.lock() {
                                *guard = Some(runtime);
                            }
                            logging::log_info(
                                "stt_preload",
                                &format!(
                                    "Model {model_id} wczytany w {} ms",
                                    started.elapsed().as_millis()
                                ),
                            );
                        }
                        Err(err) => logging::log_warn("stt_preload", &err),
                    }
                });
            if spawned.is_err() {
                self.preloaded_model = None;
            }
        }
        #[cfg(not(feature = "local-whisper"))]
        {
            let _ = &self.preloaded_model;
        }
    }

    pub fn recording_elapsed_secs(&self) -> u64 {
        self.recording_started_at
            .map(|t| t.elapsed().as_secs())
            .unwrap_or(0)
    }

    /// Periodic UI-frame tick: enforces VAD silence auto-stop in Toggle mode and updates
    /// the focus-safe floating HUD pill without blocking the UI thread.
    pub fn tick_runtime(&mut self, is_dark: bool) {
        self.maybe_check_updates_periodically();
        // Typing autocorrect feedback ("slowo" -> "słowo") in the focus-free HUD pill.
        if self.state == RecordingState::Idle {
            if let Some(msg) = autocorrect::take_notice() {
                self.hud_confirm_until = Some((
                    Instant::now() + Duration::from_millis(1900),
                    msg,
                ));
            }
            // Speech recognition feedback: fragments dropped because they were not Polish.
            if let Some(msg) = stt::take_notice() {
                self.set_banner(msg, BannerKind::Warning);
            }
        }

        // Safety watchdog: never leave the app stuck in "Transcribing" if a worker thread dies.
        if let Some(deadline) = self.transcribe_watchdog {
            if self.state != RecordingState::Transcribing {
                self.transcribe_watchdog = None;
            } else if Instant::now() >= deadline {
                self.transcribe_watchdog = None;
                self.live_stop = None;
                self.state = RecordingState::Idle;
                self.recording_started_at = None;
                self._tray.set_state(
                    TrayIconState::Idle,
                    &format!(
                        "{} — Gotowy ({})",
                        product::PRODUCT_NAME,
                        self.store.data.hotkey.to_uppercase()
                    ),
                );
                self.set_banner(
                    "Przetwarzanie trwało zbyt długo i zostało przerwane.",
                    BannerKind::Warning,
                );
            }
        }

        if self.state == RecordingState::Listening
            && self.store.data.mode == DictationMode::Toggle
            && self.store.data.auto_stop_silence
        {
            let limit_ms = (self.store.data.auto_stop_seconds * 1000.0).round() as u32;
            let should_stop = self
                .active_capture
                .as_ref()
                .map(|cap| cap.should_auto_stop(limit_ms))
                .unwrap_or(false);
            if should_stop {
                self.stop_dictation();
            }
        }

        let desired_mode = if !self.store.data.show_hud {
            HudMode::Hidden
        } else {
            match self.state {
                RecordingState::Listening => HudMode::Listening {
                    ai_edit: false,
                    elapsed_secs: self.recording_elapsed_secs(),
                    level: self.live_mic_level(),
                    live_words: self.live_words,
                    live_preview: self.live_preview.clone(),
                },
                RecordingState::ListeningAiEdit => HudMode::Listening {
                    ai_edit: true,
                    elapsed_secs: self.recording_elapsed_secs(),
                    level: self.live_mic_level(),
                    live_words: 0,
                    live_preview: String::new(),
                },
                RecordingState::Transcribing => HudMode::Processing,
                RecordingState::Idle => {
                    if let Some((until, ref msg)) = self.hud_confirm_until {
                        if Instant::now() < until {
                            HudMode::Confirmed {
                                summary: msg.clone(),
                            }
                        } else {
                            self.hud_confirm_until = None;
                            HudMode::Hidden
                        }
                    } else {
                        HudMode::Hidden
                    }
                }
            }
        };

        let is_listening = matches!(desired_mode, HudMode::Listening { .. });
        let mode_changed = desired_mode != self.last_hud_mode;
        if mode_changed && (!is_listening || self.last_hud_push.elapsed() >= Duration::from_millis(45))
        {
            self.last_hud_mode = desired_mode.clone();
            self.last_hud_push = Instant::now();
            self.hud.update(HudSnapshot {
                mode: desired_mode,
                is_dark,
            });
        }
    }

    pub fn save_config(&mut self) {
        // A newly activated model should be loaded right away, not on the next dictation.
        self.ensure_model_preloaded();
        // Personal dictionary words are protected from autocorrection and never suggested again.
        autocorrect::update_personal_words(&self.store.data.learned_words);
        let mut ignore = self.store.data.autocorrect_ignore.clone();
        ignore.extend(self.store.data.learned_words.iter().cloned());
        autocorrect::update_settings(self.store.data.autocorrect_mode, &ignore);
        ai_polish::warm_up_async(&self.store.data);
        if let Err(err) = self.store.save() {
            logging::log_error("config", &err);
            self.set_banner(err, BannerKind::Error);
        }
    }

    pub fn set_banner(&mut self, msg: impl Into<String>, kind: BannerKind) {
        self.banner = Some(StatusBanner {
            message: msg.into(),
            kind,
        });
    }

    pub fn refresh_microphones(&mut self) {
        self.microphones = audio::list_input_devices();
    }

    pub fn live_mic_level(&self) -> f32 {
        if let Some(ref c) = self.active_capture {
            return c.current_level();
        }
        if let Some(ref c) = self.mic_test_capture {
            return c.current_level();
        }
        0.0
    }

    pub fn toggle_mic_test(&mut self) {
        if self.mic_test_capture.is_some() {
            self.stop_mic_test();
            return;
        }
        match CaptureHandle::start(
            self.store.data.microphone.as_deref(),
            self.store.data.noise_gate,
            self.store.data.gain,
            self.store.data.auto_gain,
            false,
        ) {
            Ok(cap) => {
                self.mic_test_capture = Some(cap);
            }
            Err(err) => {
                logging::log_error("mic_test", &err);
                self.set_banner(err, BannerKind::Error);
            }
        }
    }

    pub fn stop_mic_test(&mut self) {
        if let Some(cap) = self.mic_test_capture.take() {
            let _ = cap.stop_and_take_samples();
        }
    }

    pub fn start_mic_calibration(&mut self) {
        if self.calibrating_mic {
            return;
        }
        self.stop_mic_test();
        self.calibrating_mic = true;
        self.set_banner("Zachowaj ciszę przez 2 sekundy — mierzę szum tła…", BannerKind::Info);
        let mic = self.store.data.microphone.clone();
        let tx = self.worker_tx.clone();
        std::thread::Builder::new()
            .name("voicetyper-calibrate".to_string())
            .spawn(move || match audio::calibrate_noise_floor(mic.as_deref()) {
                Ok((floor, gate)) => {
                    let _ = tx.send(WorkerEvent::MicCalibrated {
                        ok: true,
                        floor_rms: floor,
                        recommended_gate: gate,
                        detail: String::new(),
                    });
                }
                Err(err) => {
                    let _ = tx.send(WorkerEvent::MicCalibrated {
                        ok: false,
                        floor_rms: 0.0,
                        recommended_gate: 0.002,
                        detail: err,
                    });
                }
            })
            .ok();
    }

    pub fn handle_hotkey_event(&mut self, ev: HotkeyEvent) {
        match ev {
            HotkeyEvent::DictatePressed => match self.store.data.mode {
                DictationMode::PushToTalk => {
                    if self.state == RecordingState::Idle {
                        self.start_dictation(false);
                    }
                }
                DictationMode::Toggle => {
                    if self.state == RecordingState::Idle {
                        self.start_dictation(false);
                    } else if self.state == RecordingState::Listening {
                        self.stop_dictation();
                    }
                }
            },
            HotkeyEvent::DictateReleased => {
                if self.store.data.mode == DictationMode::PushToTalk
                    && self.state == RecordingState::Listening
                {
                    self.stop_dictation();
                }
            }
            HotkeyEvent::AiEditPressed => {
                if self.state == RecordingState::Idle {
                    self.start_dictation(true);
                }
            }
            HotkeyEvent::AiEditReleased => {
                if self.state == RecordingState::ListeningAiEdit {
                    self.stop_dictation();
                }
            }
            HotkeyEvent::UndoLast => self.undo_last_dictation(),
        }
    }

    /// First press erases the last dictation from the document, second press puts it
    /// back (verbatim, without running the AI cleanup again).
    pub fn undo_last_dictation(&mut self) {
        if let Some(text) = self.undo_taken_back.take() {
            if text.is_empty() {
                return;
            }
            clipboard::type_text_unicode(&text);
            crate::autocorrect::note_injection(&text);
            self.last_sentence_len = text.chars().count();
            self.last_typed_text = text;
            self.hud_confirm_until = Some((
                Instant::now() + Duration::from_millis(1600),
                "Przywrócono dyktowanie".to_string(),
            ));
            logging::log_info("undo_dictation", "Restored the last dictation");
            return;
        }

        let chars = self.last_sentence_len;
        if chars == 0 || self.last_typed_text.is_empty() {
            self.set_banner(
                "Nie ma czego cofnąć — nie ma jeszcze żadnego dyktowania.".to_string(),
                BannerKind::Info,
            );
            return;
        }
        let text = std::mem::take(&mut self.last_typed_text);
        clipboard::send_backspaces(chars);
        self.last_sentence_len = 0;
        self.last_dictated_text.clear();
        self.undo_taken_back = Some(text);
        self.hud_confirm_until = Some((
            Instant::now() + Duration::from_millis(2000),
            "Cofnięto · skrót przywróci".to_string(),
        ));
        logging::log_info(
            "undo_dictation",
            &format!("Removed the last dictation ({chars} chars)"),
        );
    }

    pub fn toggle_dictation_manual(&mut self) {
        match self.state {
            RecordingState::Idle => self.start_dictation(false),
            RecordingState::Listening | RecordingState::ListeningAiEdit => self.stop_dictation(),
            RecordingState::Transcribing => {}
        }
    }

    fn start_dictation(&mut self, ai_edit: bool) {
        self.stop_mic_test();

        if ai_edit {
            if !is_ai_provider_configured(&self.store.data) {
                self.set_banner(ai_missing_hint(&self.store.data), BannerKind::Warning);
                return;
            }
            let Some(selection) = clipboard::capture_selection_preserving_clipboard() else {
                self.set_banner(
                    "Najpierw zaznacz tekst w aktywnym oknie, a potem przytrzymaj klawisz edycji AI.",
                    BannerKind::Warning,
                );
                return;
            };
            self.pending_ai_selection = Some(selection);
        } else {
            self.pending_ai_selection = None;
        }

        let (proc_name, title) = win_integration::active_foreground_app();
        self.pending_app_category = detect_app_category(&proc_name, &title).to_string();
        self.pending_app_process = proc_name;

        match CaptureHandle::start(
            self.store.data.microphone.as_deref(),
            self.store.data.noise_gate,
            self.store.data.gain,
            self.store.data.auto_gain,
            true,
        ) {
            Ok(cap) => {
                self.recording_started_at = Some(Instant::now());
                self.hud_confirm_until = None;
                self.live_words = 0;
                self.live_preview.clear();
                self.live_stop = None;
                self.transcribe_watchdog = None;
                let live_started =
                    !ai_edit && self.store.data.live_dictation && self.spawn_live_worker(&cap);
                if live_started {
                    self.spawn_partial_preview(&cap);
                }
                self.active_capture = Some(cap);
                self.state = if ai_edit {
                    RecordingState::ListeningAiEdit
                } else {
                    RecordingState::Listening
                };
                self._tray.set_state(
                    TrayIconState::Recording,
                    &if live_started {
                        format!("{} — Dyktowanie na żywo…", product::PRODUCT_NAME)
                    } else {
                        format!("{} — Nagrywanie…", product::PRODUCT_NAME)
                    },
                );
            }
            Err(err) => {
                logging::log_error("dictation_start", &err);
                self.set_banner(err, BannerKind::Error);
            }
        }
    }

    fn stop_dictation(&mut self) {
        let Some(cap) = self.active_capture.take() else {
            self.state = RecordingState::Idle;
            self.recording_started_at = None;
            return;
        };
        self.recording_started_at = None;
        self.stop_partial_preview();
        let is_ai_edit = self.state == RecordingState::ListeningAiEdit;

        // Live session: stop the microphone, then let the already-running worker finish the tail
        // (strictly after every previously inserted chunk) and report completion.
        if !is_ai_edit {
            if let Some(flag) = self.live_stop.take() {
                cap.stop_capture();
                flag.store(true, Ordering::SeqCst);
                self.state = RecordingState::Transcribing;
                self.transcribe_watchdog = Some(Instant::now() + Duration::from_secs(180));
                self._tray.set_state(
                    TrayIconState::Processing,
                    &format!("{} — Dokańczam transkrypcję…", product::PRODUCT_NAME),
                );
                return;
            }
        }

        let selection = self.pending_ai_selection.take();
        let app_category = self.pending_app_category.clone();
        self.state = RecordingState::Transcribing;
        self.transcribe_watchdog = Some(Instant::now() + Duration::from_secs(600));
        self._tray.set_state(
            TrayIconState::Processing,
            &format!("{} — Przetwarzanie…", product::PRODUCT_NAME),
        );

        let samples = cap.stop_and_take_samples();
        if samples.len() < 1600 {
            self.transcribe_watchdog = None;
            self.state = RecordingState::Idle;
            self._tray.set_state(
                TrayIconState::Idle,
                &format!(
                    "{} — Gotowy ({})",
                    product::PRODUCT_NAME,
                    self.store.data.hotkey.to_uppercase()
                ),
            );
            return;
        }

        // Per-application profile (format mode, AI Polish, extra AI instruction).
        let cfg = self
            .store
            .data
            .with_profile_applied(&self.pending_app_process);
        let tx = self.worker_tx.clone();
        #[cfg(feature = "local-whisper")]
        let runtime_arc = self.whisper_runtime.clone();

        std::thread::Builder::new()
            .name("voicetyper-transcribe".to_string())
            .spawn(move || {
                let started = Instant::now();
                let mut ai_ms = 0u128;
                let terms: Vec<String> = cfg.stt_context_terms();
                let stt_started = Instant::now();
                let raw_result = {
                    #[cfg(feature = "local-whisper")]
                    {
                        let mut guard = runtime_arc.lock().unwrap_or_else(|e| e.into_inner());
                        transcribe_samples(&samples, &cfg, &mut guard, &terms)
                    }
                    #[cfg(not(feature = "local-whisper"))]
                    {
                        transcribe_samples(&samples, &cfg, &terms)
                    }
                };

                let audio_ms = ((samples.len() as u128 * 1000) / audio::TARGET_SAMPLE_RATE as u128)
                    .min(u64::MAX as u128) as u64;
                let stt_ms = stt_started.elapsed().as_millis().min(u64::MAX as u128) as u64;
                if audio_ms >= 1500 && stt_ms > audio_ms {
                    stt::report_slow_model(stt_ms as f32 / audio_ms as f32);
                }
                match raw_result {
                    Err(err) => {
                        logging::log_error("stt", &err);
                        let _ = tx.send(WorkerEvent::TranscriptionError(err));
                    }
                    Ok(raw_text) => {
                        let raw_trimmed = raw_text.trim();
                        if raw_trimmed.is_empty() {
                            let _ = tx.send(WorkerEvent::TranscriptionDone {
                                text: String::new(),
                                engine_label: cfg.stt_engine.clone(),
                                latency_ms: started.elapsed().as_millis() as u64,
                                audio_ms,
                                stt_ms,
                                ai_ms: ai_ms as u64,
                                awaits_ai: false,
                                press_enter: false,
                                delete_words: 0,
                                delete_sentence: false,
                            });
                            return;
                        }

                        if is_ai_edit {
                            if let Some(sel) = selection {
                                match ai_polish::rewrite_selection(
                                    &sel,
                                    raw_trimmed,
                                    &cfg,
                                    &app_category,
                                    &terms,
                                ) {
                                    Ok(rewritten) => {
                                        let _ = tx.send(WorkerEvent::AiEditDone {
                                            rewritten,
                                            latency_ms: started.elapsed().as_millis() as u64,
                                        });
                                    }
                                    Err(err) => {
                                        logging::log_error("ai_edit", &err);
                                        let _ = tx.send(WorkerEvent::TranscriptionError(err));
                                    }
                                }
                                return;
                            }
                        }

                        // Voice commands -> Snippets -> Postprocessing -> Optional AI Polish
                        let cmd = parse_voice_commands(
                            raw_trimmed,
                            cfg.voice_commands,
                            cfg.voice_send_command,
                        );
                        let (snip_text, matched_snippet) = apply_voice_snippets(
                            &cmd.text,
                            &cfg.snippets,
                            clipboard::read_clipboard_text,
                        );

                        let mut final_text = if matched_snippet {
                            snip_text
                        } else {
                            let opts = PostProcessOptions {
                                remove_fillers: cfg.remove_fillers,
                                smart_chat_punctuation: cfg.smart_chat_punctuation,
                                format_mode: cfg.format_mode,
                                app_category: &app_category,
                                replacements: &cfg.replacements,
                            };
                            postprocess_transcript(&cmd.text, &opts)
                        };

                        let wants_polish = cfg.ai_polish
                            && !matched_snippet
                            && !final_text.is_empty()
                            && is_ai_provider_configured(&cfg);
                        // Fast path: insert the transcript immediately and let the model polish it
                        // afterwards (the controller rewrites only if the caret is still there).
                        let mut awaits_ai = false;
                        if wants_polish && cfg.ai_polish_async {
                            awaits_ai = true;
                        } else if wants_polish {
                            let ai_started = Instant::now();
                            match ai_polish::polish_transcript(
                                &final_text,
                                &cfg,
                                &app_category,
                                &terms,
                            ) {
                                Ok(polished) if !polished.is_empty() => final_text = polished,
                                Ok(_) => {}
                                Err(err) => {
                                    logging::log_warn("ai_polish", &err);
                                }
                            }
                            ai_ms = ai_started.elapsed().as_millis();
                        }

                        logging::log_info(
                            "timing",
                            &format!(
                                "stt={stt_ms} ms, ai={ai_ms} ms, razem={} ms, audio={audio_ms} ms, RTF={:.2}",
                                started.elapsed().as_millis(),
                                (stt_ms + ai_ms as u64) as f32 / audio_ms.max(1) as f32
                            ),
                        );

                        let engine_label = if cfg.stt_engine == "local_whisper" {
                            format!("whisper:{}", cfg.local_model)
                        } else {
                            cfg.stt_engine.clone()
                        };

                        let _ = tx.send(WorkerEvent::TranscriptionDone {
                            text: final_text.clone(),
                            engine_label,
                            latency_ms: started.elapsed().as_millis() as u64,
                            audio_ms,
                            stt_ms,
                            ai_ms: ai_ms as u64,
                            awaits_ai,
                            press_enter: cmd.press_enter,
                            delete_words: cmd.delete_words,
                            delete_sentence: cmd.delete_sentence,
                        });

                        if awaits_ai {
                            let original = final_text;
                            let polish_cfg = cfg.clone();
                            let polish_terms = terms.clone();
                            let polish_category = app_category.clone();
                            let polish_tx = tx.clone();
                            std::thread::Builder::new()
                                .name("voicetyper-ai-async".to_string())
                                .spawn(move || {
                                    let ai_started = Instant::now();
                                    match ai_polish::polish_transcript(
                                        &original,
                                        &polish_cfg,
                                        &polish_category,
                                        &polish_terms,
                                    ) {
                                        Ok(polished)
                                            if !polished.is_empty() && polished != original =>
                                        {
                                            let _ = polish_tx.send(WorkerEvent::AsyncPolishReady {
                                                original,
                                                polished,
                                                elapsed_ms: ai_started
                                                    .elapsed()
                                                    .as_millis()
                                                    .min(u64::MAX as u128)
                                                    as u64,
                                            });
                                        }
                                        Ok(_) => {}
                                        Err(err) => logging::log_warn("ai_polish_async", &err),
                                    }
                                })
                                .ok();
                        }
                    }
                }
            })
            .ok();
    }

    /// Background worker that shows *what is being heard right now* in the HUD.
    ///
    /// It reads (never consumes) the tail of the current recording, transcribes it with the
    /// cheapest installed model on two threads and reports the text — the document is never
    /// touched here, so a wrong guess can never end up in an email.
    fn spawn_partial_preview(&mut self, cap: &CaptureHandle) {
        #[cfg(feature = "local-whisper")]
        {
            if !self.store.data.live_partial_preview
                || self.store.data.stt_engine != "local_whisper"
                || !self.store.data.show_hud
            {
                return;
            }
            let active_model = self.store.data.local_model.clone();
            let Some(preview_model) = stt::preview_model_id(&active_model) else {
                return;
            };
            let source = cap.live_source();
            let stop = Arc::new(AtomicBool::new(false));
            let stop_worker = stop.clone();
            let tx = self.worker_tx.clone();
            let session_id = self.live_session_id;
            let language = self.store.data.language.clone();
            self.partial_preview_stop = Some(stop);

            std::thread::Builder::new()
                .name("voicetyper-partial".to_string())
                .spawn(move || {
                    let runtime =
                        match stt::LocalWhisperRuntime::load_with_preference(preview_model, true) {
                        Ok(runtime) => runtime,
                        Err(err) => {
                            logging::log_warn("stt_partial", &err);
                            return;
                        }
                    };
                    // Adaptive pacing: a slow machine gets previews less often instead of having
                    // the recogniser fight itself for CPU.
                    let mut interval_ms: u64 = 900;
                    let mut last_sent = String::new();
                    while !stop_worker.load(Ordering::Relaxed) {
                        for _ in 0..10 {
                            if stop_worker.load(Ordering::Relaxed) {
                                break;
                            }
                            std::thread::sleep(Duration::from_millis(interval_ms / 10));
                        }
                        if stop_worker.load(Ordering::Relaxed) {
                            break;
                        }
                        let window = source.peek_recent(PARTIAL_PREVIEW_WINDOW_MS);
                        if window.len() < (PARTIAL_PREVIEW_MIN_MS as usize * 16) {
                            continue;
                        }
                        let started = Instant::now();
                        let text = runtime.transcribe_preview(&window, &language);
                        let elapsed = started.elapsed().as_millis().max(1) as u64;
                        let audio_ms = (window.len() as u64 * 1000) / audio::TARGET_SAMPLE_RATE as u64;
                        // Keep the preview honest: never let it eat the recogniser's time budget.
                        interval_ms = (elapsed * 2).clamp(800, 4000);
                        if elapsed * 3 > audio_ms.max(1) {
                            interval_ms = interval_ms.max(1600);
                        }
                        match text {
                            Ok(text) if !text.is_empty() && text != last_sent => {
                                last_sent = text.clone();
                                let _ = tx.send(WorkerEvent::LivePartialPreview {
                                    session_id,
                                    text: live_preview_tail(&text),
                                });
                            }
                            Ok(_) => {}
                            Err(err) => logging::log_warn("stt_partial", &err),
                        }
                    }
                })
                .ok();
        }
        #[cfg(not(feature = "local-whisper"))]
        {
            let _ = cap;
        }
    }

    fn stop_partial_preview(&mut self) {
        if let Some(flag) = self.partial_preview_stop.take() {
            flag.store(true, Ordering::Relaxed);
        }
    }

    /// Spawn the background worker that streams finished phrases to the focused window while the
    /// user is still speaking. Returns `false` when the thread could not be started so the caller
    /// falls back to the classic single-shot transcription.
    fn spawn_live_worker(&mut self, cap: &CaptureHandle) -> bool {
        let source = cap.live_source();
        let stop = Arc::new(AtomicBool::new(false));
        let stop_worker = stop.clone();
        let session_id = self.live_session_id + 1;
        let cfg = self
            .store
            .data
            .with_profile_applied(&self.pending_app_process);
        let app_category = self.pending_app_category.clone();
        let tx = self.worker_tx.clone();
        #[cfg(feature = "local-whisper")]
        let runtime_arc = self.whisper_runtime.clone();

        let spawned = std::thread::Builder::new()
            .name("voicetyper-live".to_string())
            .spawn(move || {
                #[cfg(feature = "local-whisper")]
                {
                    run_live_dictation_worker(
                        source,
                        stop_worker,
                        cfg,
                        app_category,
                        tx,
                        session_id,
                        runtime_arc,
                    );
                }
                #[cfg(not(feature = "local-whisper"))]
                {
                    run_live_dictation_worker(
                        source,
                        stop_worker,
                        cfg,
                        app_category,
                        tx,
                        session_id,
                    );
                }
            })
            .is_ok();
        if spawned {
            self.live_session_id = session_id;
            self.live_stop = Some(stop);
        }
        spawned
    }

    pub fn start_model_download(&mut self, model_id: &str) {
        if self.downloading_model_id.is_some() {
            return;
        }
        let id = model_id.to_string();
        self.downloading_model_id = Some(id.clone());
        self.model_dl_bytes = 0;
        self.model_dl_total = 0;
        self.model_dl_cancel = Arc::new(AtomicBool::new(false));
        let cancel = self.model_dl_cancel.clone();
        let tx = self.worker_tx.clone();

        std::thread::Builder::new()
            .name("voicetyper-model-dl".to_string())
            .spawn(move || {
                let id_prog = id.clone();
                let tx_prog = tx.clone();
                let res = download_local_model(&id, cancel, move |done, total| {
                    let _ = tx_prog.send(WorkerEvent::ModelDownloadProgress {
                        model_id: id_prog.clone(),
                        downloaded: done,
                        total,
                    });
                });
                let mapped = res.map(|(_p, sha)| sha);
                let _ = tx.send(WorkerEvent::ModelDownloadFinished {
                    model_id: id,
                    result: mapped,
                });
            })
            .ok();
    }

    pub fn cancel_model_download(&self) {
        self.model_dl_cancel.store(true, Ordering::Relaxed);
    }

    /// Saves the dictionary + profiles bundle (shareable, no keys) to a JSON file.
    pub fn export_settings_bundle(&mut self) {
        let Some(path) = rfd::FileDialog::new()
            .set_file_name("voicetyper-slownik-i-profile.json")
            .add_filter("Słownik i profile VoiceTyper (JSON)", &["json"])
            .save_file()
        else {
            return;
        };
        match self
            .store
            .data
            .export_settings_bundle_json()
            .and_then(|json| std::fs::write(&path, json).map_err(|e| e.to_string()))
        {
            Ok(()) => self.set_banner(
                format!("Zapisano słownik i profile: {}", path.display()),
                BannerKind::Success,
            ),
            Err(err) => self.set_banner(err, BannerKind::Error),
        }
    }

    /// Merges a bundle imported from a JSON file; existing entries are never removed.
    pub fn import_settings_bundle(&mut self) {
        let Some(path) = rfd::FileDialog::new()
            .add_filter("Słownik i profile VoiceTyper (JSON)", &["json"])
            .pick_file()
        else {
            return;
        };
        let result = std::fs::read_to_string(&path)
            .map_err(|e| format!("Błąd odczytu pliku: {e}"))
            .and_then(|raw| self.store.data.import_settings_bundle_json(&raw));
        match result {
            Ok((words, profiles)) => {
                self.save_config();
                self.set_banner(
                    format!("Dodano {words} słów i {profiles} profili z pliku {} (bez usuwania istniejących).", path.display()),
                    BannerKind::Success,
                );
            }
            Err(err) => self.set_banner(err, BannerKind::Error),
        }
    }

    /// Copies a compact support report (versions, engine, performance, log tail) to the clipboard.
    ///
    /// Nothing secret is included: the log writer already redacts API keys, and the report holds no
    /// recognised text, only counters and settings names.
    pub fn copy_diagnostics(&mut self) {
        let cfg = &self.store.data;
        let stats = &cfg.stats;
        let mut report = String::new();
        report.push_str(&format!(
            "VoiceTyper {} (build {}) — {}\n",
            crate::product::PRODUCT_VERSION,
            crate::product::PRODUCT_BUILD,
            crate::product::PRODUCT_NAME
        ));
        report.push_str(&format!(
            "System: {} {}\n",
            std::env::consts::OS,
            std::env::consts::ARCH
        ));
        report.push_str(&format!(
            "Silnik STT: {} | model: {} | slower-whisper: {} | GPU: {}\n",
            cfg.stt_engine,
            cfg.local_model,
            cfg.faster_whisper_url,
            if !stt::GPU_SUPPORT {
                "brak (CPU build)".to_string()
            } else if cfg.prefer_gpu {
                "wł. (Vulkan)".to_string()
            } else {
                "wył. w ustawieniach".to_string()
            }
        ));
        report.push_str(&format!(
            "AI: {:?} | model: {} | async: {} | podgląd HUD: {}\n",
            cfg.ai_provider, cfg.ai_polish_model, cfg.ai_polish_async, cfg.live_partial_preview
        ));
        report.push_str(&format!(
            "RTF: ostatnie {:?} | średnia {:?} | benchmark {:?}\n",
            stats.last_rtf(),
            stats.avg_rtf,
            stats.benchmark_rtf
        ));
        report.push_str(&format!(
            "Słownik: {} wpisów | profilów: {} | nauczone słowa: {}\n",
            cfg.replacements.len(),
            cfg.app_profiles.len(),
            cfg.learned_words.len()
        ));
        report.push_str(&format!(
            "Hotkeye: {} / {} / {}\n",
            cfg.hotkey, cfg.ai_edit_hotkey, cfg.undo_hotkey
        ));
        report.push_str("\n--- ostatnie wpisy logu ---\n");
        for line in logging::read_recent_log_lines(40) {
            report.push_str(&line);
            report.push('\n');
        }
        match crate::clipboard::copy_text_to_clipboard(&report) {
            Ok(()) => self.set_banner(
                "Diagnostyka skopiowana do schowka — wklej ją w zgłoszeniu.",
                BannerKind::Success,
            ),
            Err(err) => self.set_banner(format!("Nie udało się skopiować: {err}"), BannerKind::Error),
        }
    }

    /// Starts `ollama pull <model>` on a background thread: a 7B model is several gigabytes, so the
    /// window must stay usable while it downloads.
    pub fn pull_ollama_model(&mut self, model: String) {
        if self.ollama_pull_in_flight {
            return;
        }
        if model.trim().is_empty() {
            self.set_banner(
                "Podaj nazwę modelu, np. qwen2.5:7b, i spróbuj ponownie.",
                BannerKind::Warning,
            );
            return;
        }
        self.ollama_pull_in_flight = true;
        self.ai_discover_status = format!("Pobieram model {} przez Ollamę…", model.trim());
        let base_url = self.store.data.ai_base_url.clone();
        let tx = self.worker_tx.clone();
        let model_for_log = model.clone();
        let spawned = std::thread::Builder::new()
            .name("voicetyper-ollama-pull".to_string())
            .spawn(move || {
                let result = ai_polish::pull_ollama_model(&base_url, &model_for_log);
                match &result {
                    Ok(msg) => logging::log_info("ollama_pull", msg),
                    Err(err) => logging::log_warn("ollama_pull", err),
                }
                let _ = tx.send(WorkerEvent::OllamaPullFinished { result });
            });
        if spawned.is_err() {
            self.ollama_pull_in_flight = false;
            self.set_banner("Nie udało się uruchomić pobierania modelu.", BannerKind::Error);
        }
    }

    pub fn discover_ai_models(&mut self) {
        let provider = self.store.data.ai_provider;
        let base_url = self.store.data.ai_base_url.clone();
        let api_key = self.store.data.ai_api_key.clone();
        self.ai_discover_status = format!("Szukam modeli na {base_url}…");
        let tx = self.worker_tx.clone();

        std::thread::Builder::new()
            .name("voicetyper-ai-discover".to_string())
            .spawn(move || {
                let res = match provider {
                    AiProvider::Ollama => ai_polish::discover_ollama_models(&base_url),
                    AiProvider::OpenaiCompatible => {
                        ai_polish::discover_openai_models(&base_url, &api_key)
                    }
                    AiProvider::Groq => Ok(ai_polish::GROQ_POLISH_MODELS
                        .iter()
                        .map(|s| s.to_string())
                        .collect()),
                };
                match res {
                    Ok(models) if !models.is_empty() => {
                        let status = format!("Wykryto {} model(i) na {base_url}.", models.len());
                        let _ = tx.send(WorkerEvent::AiModelsDiscovered { models, status });
                    }
                    Ok(_) => {
                        let _ = tx.send(WorkerEvent::AiModelsDiscovered {
                            models: Vec::new(),
                            status: format!(
                                "Połączono z {base_url}, ale nie znaleziono zainstalowanych modeli (np. ollama pull qwen2.5:7b)."
                            ),
                        });
                    }
                    Err(err) => {
                        let _ = tx.send(WorkerEvent::AiModelsDiscovered {
                            models: Vec::new(),
                            status: err,
                        });
                    }
                }
            })
            .ok();
    }

    pub fn start_file_transcription(&mut self, path: PathBuf) {
        if self.file_transcribe_busy {
            return;
        }
        let file_name = path
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_else(|| "nagranie".to_string());
        self.file_transcribe_busy = true;
        self.file_transcribe_progress = 0.02;
        self.file_transcribe_name = file_name.clone();
        self.file_transcribe_status = format!("Przygotowanie pliku {file_name}…");
        self.file_transcribe_segments.clear();
        self.file_transcribe_cancel = Arc::new(AtomicBool::new(false));

        let cancel = self.file_transcribe_cancel.clone();
        let cfg = self.store.data.clone();
        let tx = self.worker_tx.clone();
        #[cfg(feature = "local-whisper")]
        let runtime_arc = self.whisper_runtime.clone();

        std::thread::Builder::new()
            .name("voicetyper-file-stt".to_string())
            .spawn(move || {
                let terms: Vec<String> = cfg.stt_context_terms();
                let tx_prog = tx.clone();
                let res = media_transcribe::transcribe_media_file(
                    &path,
                    |chunk| {
                        #[cfg(feature = "local-whisper")]
                        {
                            let mut guard = runtime_arc.lock().unwrap_or_else(|e| e.into_inner());
                            transcribe_samples(chunk, &cfg, &mut guard, &terms)
                        }
                        #[cfg(not(feature = "local-whisper"))]
                        {
                            transcribe_samples(chunk, &cfg, &terms)
                        }
                    },
                    |raw| {
                        let opts = PostProcessOptions {
                            remove_fillers: cfg.remove_fillers,
                            smart_chat_punctuation: false,
                            format_mode: cfg.format_mode,
                            app_category: "document",
                            replacements: &cfg.replacements,
                        };
                        postprocess_transcript(raw, &opts)
                    },
                    |fraction, status| {
                        let _ = tx_prog.send(WorkerEvent::FileTranscribeProgress {
                            fraction,
                            status,
                        });
                    },
                    cancel,
                );
                let _ = tx.send(WorkerEvent::FileTranscribeFinished {
                    file_name,
                    result: res,
                });
            })
            .ok();
    }

    pub fn cancel_file_transcription(&self) {
        self.file_transcribe_cancel.store(true, Ordering::Relaxed);
    }

    /// Rewrite the text that the background AI correction worked on — but only if it is still the
    /// last thing we typed, the caret has not moved (no key press in between) and the same window
    /// is focused. Otherwise the user's own typing wins and the polish is dropped.
    fn apply_async_polish(&mut self, original: &str, polished: &str, elapsed_ms: u64) {
        let still_ours = async_polish_is_safe(
            self.pending_ai_original.as_deref(),
            original,
            self.state == RecordingState::Idle,
            self.undo_taken_back.is_none(),
            crate::activity::keypress_seq() == self.last_insert_key_seq,
            win_integration::active_foreground_app()
                .0
                .eq_ignore_ascii_case(&self.last_insert_app),
        );
        if !still_ours {
            self.pending_ai_original = None;
            logging::log_info(
                "ai_polish_async",
                "Pominięto korektę w tle — kursor, okno lub tekst zmieniły się po wstawieniu.",
            );
            return;
        }
        self.pending_ai_original = None;
        let new_text = format!("{}{}", self.last_insert_prefix, polished);
        clipboard::send_backspaces(self.last_sentence_len);
        clipboard::type_text_unicode(&new_text);
        crate::autocorrect::note_injection(&new_text);
        self.last_sentence_len = new_text.chars().count();
        self.last_typed_text = new_text;
        self.last_dictated_text = polished.to_string();
        self.store.data.stats.last_ai_ms = Some(elapsed_ms);
        self.hud_confirm_until = Some((
            Instant::now() + Duration::from_millis(1800),
            "AI poprawiło w tle".to_string(),
        ));
        logging::log_info(
            "ai_polish_async",
            &format!("Poprawiono tekst w tle po {elapsed_ms} ms"),
        );
        self.save_config();
    }

    /// Run a 10-second synthetic benchmark through the local Whisper model and store the real-time
    /// factor, so the user can tell whether the machine or the network is the bottleneck.
    pub fn start_stt_benchmark(&mut self) {
        if self.benchmark_running {
            return;
        }
        #[cfg(feature = "local-whisper")]
        {
            let model_id = self.store.data.local_model.clone();
            if !stt::is_local_model_installed(&model_id) {
                self.set_banner(
                    format!(
                        "Model {} nie jest pobrany — pobierz go w zakładce Mowa i AI, aby zmierzyć wydajność.",
                        stt::find_model_spec(&model_id).display_name
                    ),
                    BannerKind::Warning,
                );
                return;
            }
            self.benchmark_running = true;
            let mut cfg = self.store.data.clone();
            cfg.stt_engine = "local_whisper".to_string();
            cfg.local_model = model_id;
            cfg.ai_polish = false;
            let runtime_arc = self.whisper_runtime.clone();
            let tx = self.worker_tx.clone();
            let terms: Vec<String> = cfg.stt_context_terms();
            std::thread::Builder::new()
                .name("voicetyper-benchmark".to_string())
                .spawn(move || {
                    let samples = synth_benchmark_audio();
                    let audio_ms = ((samples.len() as u128 * 1000)
                        / audio::TARGET_SAMPLE_RATE as u128) as u64;
                    let started = Instant::now();
                    let result = {
                        let mut guard = runtime_arc.lock().unwrap_or_else(|e| e.into_inner());
                        transcribe_samples(&samples, &cfg, &mut guard, &terms)
                    };
                    let stt_ms = started.elapsed().as_millis().min(u64::MAX as u128) as u64;
                    let rtf = stt_ms as f32 / audio_ms.max(1) as f32;
                    let error = match result {
                        Ok(_) => None,
                        Err(err) => Some(err),
                    };
                    logging::log_info(
                        "benchmark",
                        &format!(
                            "audio={audio_ms} ms, stt={stt_ms} ms, RTF={rtf:.2}{}",
                            error
                                .as_deref()
                                .map(|e| format!(" (błąd: {e})"))
                                .unwrap_or_default()
                        ),
                    );
                    let _ = tx.send(WorkerEvent::BenchmarkFinished {
                        rtf,
                        audio_ms,
                        stt_ms,
                        error,
                    });
                })
                .ok();
        }
        #[cfg(not(feature = "local-whisper"))]
        {
            self.set_banner(
                "Ta kompilacja nie zawiera lokalnego modelu Whisper, więc nie ma czego mierzyć.",
                BannerKind::Info,
            );
        }
    }

    pub fn start_update_check(&mut self) {
        if matches!(
            self.update_state,
            UpdateState::Checking | UpdateState::Downloading { .. }
        ) {
            return;
        }
        self.update_state = UpdateState::Checking;
        self.last_update_check = Some(Instant::now());
        self.update_next_check = Some(Instant::now() + UPDATE_CHECK_INTERVAL);
        let url = self.store.data.update_source_url.clone();
        let channel = self.store.data.release_channel.clone();
        let tx = self.worker_tx.clone();
        std::thread::Builder::new()
            .name("voicetyper-update-check".to_string())
            .spawn(move || {
                let res = updater::check_for_updates(
                    &url,
                    product::PRODUCT_VERSION,
                    product::PRODUCT_BUILD,
                    updater::ReleaseChannel::parse(&channel),
                );
                let _ = tx.send(WorkerEvent::UpdateCheckFinished(res));
            })
            .ok();
    }

    /// Long-running tray sessions must still notice new releases: re-check periodically (and
    /// shortly after a failed check) instead of only once at application start.
    pub fn maybe_check_updates_periodically(&mut self) {
        if !self.store.data.auto_check_updates {
            return;
        }
        if matches!(
            self.update_state,
            UpdateState::Checking
                | UpdateState::Downloading { .. }
                | UpdateState::ReadyToInstall { .. }
        ) {
            return;
        }
        let due = self
            .update_next_check
            .map(|deadline| Instant::now() >= deadline)
            .unwrap_or(true);
        if due {
            self.start_update_check();
        }
    }

    /// Force a check when the window is brought to the foreground, unless a recent one is fresh
    /// enough (the user opening the app expects a current answer, not a 30-minute-old one).
    pub fn check_updates_on_window_open(&mut self) {
        if !self.store.data.auto_check_updates {
            return;
        }
        let stale = self
            .last_update_check
            .map(|t| t.elapsed() >= Duration::from_secs(300))
            .unwrap_or(true);
        if stale {
            self.start_update_check();
        }
    }

    pub fn start_update_download(&mut self, manifest: UpdateManifest) {
        self.update_dl_cancel = Arc::new(AtomicBool::new(false));
        let cancel = self.update_dl_cancel.clone();
        let total_hint = manifest.size_bytes;
        self.update_state = UpdateState::Downloading {
            manifest: manifest.clone(),
            downloaded: 0,
            total: total_hint,
        };
        let tx = self.worker_tx.clone();
        std::thread::Builder::new()
            .name("voicetyper-update-dl".to_string())
            .spawn(move || {
                let tx_p = tx.clone();
                let res = updater::download_and_verify_update(&manifest, cancel, |done, total| {
                    let _ = tx_p.send(WorkerEvent::UpdateDownloadProgress {
                        downloaded: done,
                        total,
                    });
                });
                let _ = tx.send(WorkerEvent::UpdateDownloadFinished {
                    manifest,
                    result: res,
                });
            })
            .ok();
    }

    pub fn cancel_update_download(&self) {
        self.update_dl_cancel.store(true, Ordering::Relaxed);
    }

    /// Poll background worker events from the UI thread (non-blocking).
    pub fn poll_worker_events(&mut self) {
        while let Ok(ev) = self.worker_rx.try_recv() {
            match ev {
                WorkerEvent::TranscriptionDone {
                    text,
                    engine_label,
                    latency_ms,
                    audio_ms,
                    stt_ms,
                    ai_ms,
                    awaits_ai,
                    press_enter,
                    delete_words,
                    delete_sentence,
                } => {
                    if !text.is_empty() {
                        self.store.data.record_perf(audio_ms, stt_ms, ai_ms);
                    }
                    self.transcribe_watchdog = None;
                    self.state = RecordingState::Idle;
                    self._tray.set_state(
                        TrayIconState::Idle,
                        &format!(
                            "{} — Gotowy ({})",
                            product::PRODUCT_NAME,
                            self.store.data.hotkey.to_uppercase()
                        ),
                    );

                    if delete_sentence && self.last_sentence_len > 0 {
                        clipboard::send_backspaces(self.last_sentence_len);
                        self.last_sentence_len = 0;
                    } else if delete_words > 0 {
                        let chars_to_erase: usize = self
                            .last_dictated_text
                            .split_whitespace()
                            .rev()
                            .take(delete_words)
                            .map(|w| w.chars().count() + 1)
                            .sum();
                        clipboard::send_backspaces(chars_to_erase.max(1));
                    }

                    if !text.is_empty() {
                        let prefix = if self.store.data.smart_spacing
                            && !self.last_dictated_text.is_empty()
                            && !text.starts_with('\n')
                        {
                            " "
                        } else {
                            ""
                        };
                        let to_type = format!("{prefix}{text}");
                        clipboard::type_text_unicode(&to_type);
                        crate::autocorrect::note_injection(&to_type);
                        self.last_sentence_len = to_type.chars().count();
                        self.last_typed_text = to_type.clone();
                        self.undo_taken_back = None;
                        self.last_dictated_text = text.clone();
                        self.last_insert_prefix = prefix.to_string();
                        self.last_insert_key_seq = crate::activity::keypress_seq();
                        self.last_insert_app = win_integration::active_foreground_app().0;
                        self.pending_ai_original = if awaits_ai { Some(text.clone()) } else { None };
                        let words = text.split_whitespace().count();
                        self.hud_confirm_until = Some((
                            Instant::now() + Duration::from_millis(1600),
                            if awaits_ai {
                                format!("Wpisano · {words} sł. · AI poprawia w tle…")
                            } else {
                                format!("Wpisano · {words} sł.")
                            },
                        ));
                        self.store
                            .data
                            .record_dictation(&text, &engine_label, Some(latency_ms));
                        self.save_config();
                    }

                    if press_enter {
                        clipboard::press_enter();
                    }
                }
                WorkerEvent::AiEditDone {
                    rewritten,
                    latency_ms,
                } => {
                    self.transcribe_watchdog = None;
                    self.state = RecordingState::Idle;
                    self._tray.set_state(
                        TrayIconState::Idle,
                        &format!(
                            "{} — Gotowy ({})",
                            product::PRODUCT_NAME,
                            self.store.data.hotkey.to_uppercase()
                        ),
                    );
                    if !rewritten.is_empty() {
                        clipboard::type_text_unicode(&rewritten);
                        crate::autocorrect::note_injection(&rewritten);
                        self.last_typed_text = rewritten.clone();
                        self.undo_taken_back = None;
                        self.last_dictated_text = rewritten.clone();
                        self.hud_confirm_until = Some((
                            Instant::now() + Duration::from_millis(1600),
                            "AI przepisano".to_string(),
                        ));
                        self.store
                            .data
                            .record_dictation(&rewritten, "ai_edit", Some(latency_ms));
                        self.save_config();
                        self.set_banner(
                            format!("Zastosowano edycję AI ({latency_ms} ms)."),
                            BannerKind::Success,
                        );
                    }
                }
                WorkerEvent::LivePartialPreview { session_id, text } => {
                    if session_id == self.live_session_id
                        && matches!(self.state, RecordingState::Listening)
                    {
                        self.live_preview = text;
                    }
                }
                WorkerEvent::LiveDictationProgress {
                    session_id,
                    words,
                    preview,
                } => {
                    if session_id == self.live_session_id {
                        self.live_words = words;
                        self.live_preview = preview;
                    }
                }
                WorkerEvent::LiveDictationFinished {
                    session_id,
                    inserted_text,
                    words,
                    chunks,
                    latency_ms,
                    audio_ms,
                    stt_ms,
                    error,
                } => {
                    if session_id != self.live_session_id || self.state != RecordingState::Transcribing
                    {
                        continue;
                    }
                    self.transcribe_watchdog = None;
                    self.live_stop = None;
                    self.live_words = 0;
                    self.state = RecordingState::Idle;
                    self._tray.set_state(
                        TrayIconState::Idle,
                        &format!(
                            "{} — Gotowy ({})",
                            product::PRODUCT_NAME,
                            self.store.data.hotkey.to_uppercase()
                        ),
                    );

                    if !inserted_text.is_empty() {
                        self.store.data.record_perf(audio_ms, stt_ms, 0);
                        self.last_sentence_len = inserted_text.chars().count();
                        self.last_typed_text = inserted_text.clone();
                        self.undo_taken_back = None;
                        self.last_dictated_text = inserted_text.clone();
                        self.hud_confirm_until = Some((
                            Instant::now() + Duration::from_millis(1600),
                            format!("Wpisano na żywo · {words} sł."),
                        ));
                        let engine_label = if self.store.data.stt_engine == "local_whisper" {
                            format!("whisper:{} (live)", self.store.data.local_model)
                        } else {
                            format!("{} (live)", self.store.data.stt_engine)
                        };
                        self.store
                            .data
                            .record_dictation(&inserted_text, &engine_label, Some(latency_ms));
                        self.save_config();
                        logging::log_info(
                            "live_dictation",
                            &format!("Inserted {words} words from {chunks} live chunks in {latency_ms} ms"),
                        );
                    }
                    if let Some(err) = error {
                        self.set_banner(
                            format!("Dyktowanie na żywo: część fragmentów pominięta — {err}"),
                            BannerKind::Warning,
                        );
                    }
                }
                WorkerEvent::TranscriptionError(err) => {
                    self.transcribe_watchdog = None;
                    self.state = RecordingState::Idle;
                    self.hud_confirm_until = None;
                    self._tray.set_state(
                        TrayIconState::Idle,
                        &format!(
                            "{} — Gotowy ({})",
                            product::PRODUCT_NAME,
                            self.store.data.hotkey.to_uppercase()
                        ),
                    );
                    self.set_banner(err, BannerKind::Error);
                }
                WorkerEvent::AsyncPolishReady {
                    original,
                    polished,
                    elapsed_ms,
                } => {
                    self.apply_async_polish(&original, &polished, elapsed_ms);
                }
                WorkerEvent::BenchmarkFinished {
                    rtf,
                    audio_ms,
                    stt_ms,
                    error,
                } => {
                    self.benchmark_running = false;
                    match error {
                        Some(err) => self.set_banner(
                            format!("Benchmark nie powiódł się: {err}"),
                            BannerKind::Error,
                        ),
                        None => {
                            self.store.data.stats.benchmark_rtf = Some(rtf);
                            self.store.data.stats.benchmark_at = Some(chrono::Utc::now().timestamp());
                            self.store.data.stats.record_rtf(rtf);
                            let model = self.store.data.local_model.clone();
                            self.model_suggestion = recommend_preset(rtf, &model).map(|id| {
                                (
                                    id.to_string(),
                                    format!(
                                        "Twój komputer potrzebuje {rtf:.2} s pracy na sekundę mowy — model {} jest za ciężki. Proponowany preset: {}.",
                                        stt::find_model_spec(&model).display_name,
                                        stt::find_model_spec(id).display_name
                                    ),
                                )
                            });
                            self.save_config();
                            self.set_banner(
                                format!(
                                    "Wydajność: {:.2}× czasu mowy ({} ms dla {} s audio) — {}.",
                                    rtf,
                                    stt_ms,
                                    audio_ms / 1000,
                                    crate::config::UsageStats::rtf_verdict(rtf)
                                ),
                                BannerKind::Success,
                            );
                        }
                    }
                }
                WorkerEvent::MicCalibrated {
                    ok,
                    floor_rms,
                    recommended_gate,
                    detail,
                } => {
                    self.calibrating_mic = false;
                    if ok {
                        self.store.data.noise_gate = recommended_gate;
                        self.save_config();
                        self.set_banner(
                            format!(
                                "Skalibrowano mikrofon — szum tła: {floor_rms:.4}, bramka szumów: {recommended_gate:.3}."
                            ),
                            BannerKind::Success,
                        );
                    } else {
                        logging::log_warn("calibration", &detail);
                        self.set_banner(
                            format!("Kalibracja nie powiodła się: {detail}"),
                            BannerKind::Error,
                        );
                    }
                }
                WorkerEvent::ModelDownloadProgress {
                    model_id,
                    downloaded,
                    total,
                } => {
                    if self.downloading_model_id.as_deref() == Some(model_id.as_str()) {
                        self.model_dl_bytes = downloaded;
                        self.model_dl_total = total;
                    }
                }
                WorkerEvent::ModelDownloadFinished { model_id, result } => {
                    self.downloading_model_id = None;
                    match result {
                        Ok(sha) => {
                            self.store.data.stt_engine = "local_whisper".to_string();
                            self.store.data.local_model = model_id.clone();
                            self.save_config();
                            logging::log_info(
                                "model_download",
                                &format!("Downloaded {model_id} (SHA-256 {}...)", &sha[..12.min(sha.len())]),
                            );
                            self.set_banner(
                                format!("Pobrano i aktywowano lokalny model „{model_id}”."),
                                BannerKind::Success,
                            );
                        }
                        Err(err) => {
                            logging::log_warn("model_download", &err);
                            self.set_banner(err, BannerKind::Error);
                        }
                    }
                }
                WorkerEvent::AiModelsDiscovered { models, status } => {
                    self.discovered_ai_models = models.clone();
                    self.ai_discover_status = status;
                    if self.store.data.ai_custom_model.trim().is_empty() {
                        if let Some(first) = models.first() {
                            self.store.data.ai_custom_model = first.clone();
                            self.save_config();
                        }
                    }
                }
                WorkerEvent::OllamaPullFinished { result } => {
                    self.ollama_pull_in_flight = false;
                    match result {
                        Ok(message) => {
                            self.ai_discover_status = message.clone();
                            self.set_banner(message, BannerKind::Success);
                            // Refresh the list so the freshly downloaded model is selectable.
                            self.discover_ai_models();
                        }
                        Err(err) => {
                            self.ai_discover_status = err.clone();
                            self.set_banner(err, BannerKind::Error);
                        }
                    }
                }
                WorkerEvent::FileTranscribeProgress { fraction, status } => {
                    self.file_transcribe_progress = fraction.clamp(0.0, 1.0);
                    self.file_transcribe_status = status;
                }
                WorkerEvent::FileTranscribeFinished { file_name, result } => {
                    self.file_transcribe_busy = false;
                    match result {
                        Ok(segments) => {
                            self.file_transcribe_progress = 1.0;
                            self.file_transcribe_status = format!(
                                "Zakończono: {} ({} segmentów).",
                                file_name,
                                segments.len()
                            );
                            self.file_transcribe_segments = segments;
                        }
                        Err(err) => {
                            logging::log_warn("file_transcribe", &err);
                            self.file_transcribe_status = err.clone();
                            self.set_banner(err, BannerKind::Warning);
                        }
                    }
                }
                WorkerEvent::UpdateCheckFinished(result) => match result {
                    Ok(UpdateCheckOutcome::UpToDate { latest }) => {
                        self.update_next_check = Some(Instant::now() + UPDATE_CHECK_INTERVAL);
                        self.update_state = UpdateState::UpToDate { latest };
                    }
                    Ok(UpdateCheckOutcome::UpdateAvailable(manifest)) => {
                        self.update_next_check = Some(Instant::now() + UPDATE_CHECK_INTERVAL);
                        self.set_banner(
                            format!(
                                "Dostępna nowa wersja VoiceTyper {}! Otwórz zakładkę System, aby pobrać.",
                                manifest.version_label()
                            ),
                            BannerKind::Info,
                        );
                        self.hud_confirm_until = Some((
                            Instant::now() + Duration::from_millis(6000),
                            format!("Nowa wersja {} — otwórz VoiceTyper", manifest.version_label()),
                        ));
                        self.update_state = UpdateState::Available(manifest);
                    }
                    Err(err) => {
                        logging::log_warn("updater", &err);
                        // Retry sooner after a network hiccup, but never in a tight loop.
                        self.update_next_check = Some(Instant::now() + UPDATE_RETRY_INTERVAL);
                        self.update_state = UpdateState::Error(err);
                    }
                },
                WorkerEvent::UpdateDownloadProgress { downloaded, total } => {
                    if let UpdateState::Downloading {
                        downloaded: ref mut d,
                        total: ref mut t,
                        ..
                    } = self.update_state
                    {
                        *d = downloaded;
                        *t = total;
                    }
                }
                WorkerEvent::UpdateDownloadFinished { manifest, result } => match result {
                    Ok(path) => {
                        self.update_state = UpdateState::ReadyToInstall {
                            manifest,
                            installer_path: path,
                        };
                        self.confirm_install_modal = true;
                    }
                    Err(err) => {
                        self.update_state = UpdateState::Error(err);
                    }
                },
            }
        }
    }
}

/// How often a long-running tray session re-checks for updates.
const UPDATE_CHECK_INTERVAL: Duration = Duration::from_secs(30 * 60);
/// Retry delay after a failed check (offline, HTTP error, CDN hiccup).
const UPDATE_RETRY_INTERVAL: Duration = Duration::from_secs(5 * 60);

/// Maximum speech span handed to one transcription call during live dictation. Keeps every
/// request inside Whisper's optimal context window and bounds cloud STT latency.
const LIVE_MAX_CHUNK_MS: u32 = 9_000;
/// Below this many samples (~0.2 s) a segment is a click/noise blip, not speech.
const LIVE_MIN_CHUNK_SAMPLES: usize = 3_200;

fn live_join_prefix(inserted: &str, next: &str) -> &'static str {
    let Some(prev) = inserted.chars().last() else {
        return "";
    };
    let Some(nxt) = next.chars().next() else {
        return "";
    };
    if prev.is_whitespace() || nxt.is_whitespace() {
        return "";
    }
    if ".,!?;:%)]}\"'»”".contains(nxt) || "[({/„«".contains(prev) {
        return "";
    }
    " "
}

/// Erase the last `words` words from the live accumulator, returning
/// `(characters_to_backspace, shortened_text)`.
fn erase_trailing_words(accumulated: &str, words: usize) -> (usize, String) {
    if words == 0 || accumulated.is_empty() {
        return (0, accumulated.to_string());
    }
    let mut chars: Vec<char> = accumulated.chars().collect();
    let mut removed = 0usize;
    while matches!(chars.last(), Some(c) if c.is_whitespace()) {
        chars.pop();
        removed += 1;
    }
    let mut done = 0usize;
    while done < words && !chars.is_empty() {
        while matches!(chars.last(), Some(c) if !c.is_whitespace()) {
            chars.pop();
            removed += 1;
        }
        done += 1;
        if done < words {
            while matches!(chars.last(), Some(c) if c.is_whitespace()) {
                chars.pop();
                removed += 1;
            }
        }
    }
    (removed, chars.into_iter().collect())
}

/// Suggests a lighter model when the benchmark shows the current one cannot keep up.
///
/// Only clearly-heavy models are downgraded: a fast `base-q5_1` on a slow CPU stays untouched, and
/// a model that comfortably beats real time is never questioned.
fn recommend_preset(rtf: f32, current_model: &str) -> Option<&'static str> {
    let heavy = matches!(current_model, "large-v3-turbo-q5" | "small" | "small-q5_1");
    if !heavy {
        return None;
    }
    if rtf > 1.2 {
        Some("base-q5_1")
    } else if rtf > 0.6 && current_model == "large-v3-turbo-q5" {
        Some("small-q5_1")
    } else {
        None
    }
}

/// How much audio the HUD preview looks at, and the shortest window worth decoding.
const PARTIAL_PREVIEW_WINDOW_MS: u32 = 4_000;
const PARTIAL_PREVIEW_MIN_MS: u32 = 700;

/// Last ~60 characters of the text typed so far, flattened to one line for the HUD.
fn live_preview_tail(inserted: &str) -> String {
    let flat = inserted.split_whitespace().collect::<Vec<_>>().join(" ");
    let count = flat.chars().count();
    if count <= 60 {
        return flat;
    }
    let tail: String = flat.chars().skip(count - 60).collect();
    format!("…{tail}")
}

/// Decides whether the background AI correction may still rewrite the text it was given.
///
/// Every condition matters: the text must be the one we inserted, dictation must be idle (no new
/// recording), the user must not have undone it, no key may have been pressed since, and the same
/// window must still be focused — otherwise the caret is somewhere else and we would delete the
/// user's own characters.
fn async_polish_is_safe(
    pending: Option<&str>,
    original: &str,
    idle: bool,
    not_taken_back: bool,
    no_keypress_since: bool,
    same_window: bool,
) -> bool {
    pending == Some(original) && idle && not_taken_back && no_keypress_since && same_window
}

/// Ten seconds of speech-like synthetic audio (syllabic envelope + harmonics + a touch of noise).
///
/// The benchmark measures how long the model needs per second of audio; the exact words do not
/// matter, only that the audio is not digitally silent (silence is short-circuited by the VAD).
#[cfg(feature = "local-whisper")]
fn synth_benchmark_audio() -> Vec<f32> {
    let sr = audio::TARGET_SAMPLE_RATE as f32;
    let total = (audio::TARGET_SAMPLE_RATE as usize) * 10;
    let mut out = Vec::with_capacity(total);
    let mut seed: u32 = 0x1234_5678;
    for i in 0..total {
        let t = i as f32 / sr;
        // Four syllables per second, each with a soft attack/decay, like spoken Polish.
        let syllable = (t * 4.0).fract();
        let envelope = (std::f32::consts::PI * syllable).sin().max(0.0).powi(2);
        let f0 = 130.0 + 25.0 * (t * 0.7).sin();
        let mut tone = 0.0f32;
        for h in 1..=6 {
            tone += (std::f32::consts::TAU * f0 * h as f32 * t).sin() / h as f32;
        }
        seed = seed.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
        let noise = ((seed >> 8) as f32 / ((1u32 << 24) as f32) - 0.5) * 0.04;
        out.push(tone * 0.18 * envelope + noise);
    }
    out
}

/// Sequential live dictation worker: waits for a finished phrase, transcribes it, types it into
/// the focused window, and repeats — so text always appears in the order it was spoken.
fn run_live_dictation_worker(
    source: audio::LiveChunkSource,
    stop: Arc<AtomicBool>,
    cfg: AppConfig,
    app_category: String,
    tx: Sender<WorkerEvent>,
    session_id: u64,
    #[cfg(feature = "local-whisper")] runtime_arc: Arc<
        Mutex<Option<stt::LocalWhisperRuntime>>,
    >,
) {
    let terms: Vec<String> = cfg.stt_context_terms();
    let pause_ms = (cfg.live_pause_seconds * 1000.0).round().clamp(350.0, 2500.0) as u32;
    let started = Instant::now();
    let mut inserted = String::new();
    let mut chunk_count = 0u32;
    let mut reported_words = 0u32;
    let mut slow_chunks = 0u32;
    let mut first_error: Option<String> = None;
    let mut total_audio_ms = 0u64;
    let mut total_stt_ms = 0u64;

    loop {
        let stopping = stop.load(Ordering::Relaxed);
        let chunk = match source.take_ready(pause_ms, LIVE_MAX_CHUNK_MS) {
            Some(c) => Some(c),
            None if stopping => source.take_remaining(),
            None => None,
        };
        let Some(samples) = chunk else {
            if stopping {
                break;
            }
            std::thread::sleep(Duration::from_millis(80));
            continue;
        };
        if samples.len() < LIVE_MIN_CHUNK_SAMPLES {
            if stopping {
                break;
            }
            continue;
        }

        let is_last_chunk = stopping && source.pending_samples() < LIVE_MIN_CHUNK_SAMPLES;
        let chunk_started = Instant::now();
        let chunk_audio_ms = (samples.len() as u128 * 1000) / audio::TARGET_SAMPLE_RATE as u128;
        total_audio_ms += chunk_audio_ms.min(u64::MAX as u128) as u64;
        let transcript = {
            #[cfg(feature = "local-whisper")]
            {
                let mut guard = runtime_arc.lock().unwrap_or_else(|e| e.into_inner());
                transcribe_samples(&samples, &cfg, &mut guard, &terms)
            }
            #[cfg(not(feature = "local-whisper"))]
            {
                transcribe_samples(&samples, &cfg, &terms)
            }
        };
        total_stt_ms += (chunk_started.elapsed().as_millis().min(u64::MAX as u128)) as u64;
        // Tell the user when the model simply cannot keep up with live speech, instead of
        // leaving them wondering why the text trails a minute behind.
        if chunk_audio_ms >= 800 {
            let compute_ms = chunk_started.elapsed().as_millis();
            if compute_ms > chunk_audio_ms + chunk_audio_ms / 2 {
                slow_chunks += 1;
                if slow_chunks >= 2 {
                    stt::report_slow_model(compute_ms as f32 / chunk_audio_ms as f32);
                }
            } else {
                slow_chunks = 0;
            }
        }
        match transcript {
            Err(err) => {
                logging::log_error("live_stt", &err);
                if first_error.is_none() {
                    first_error = Some(err);
                }
            }
            Ok(raw_text) => {
                let raw_trimmed = raw_text.trim();
                if !raw_trimmed.is_empty() {
                    // Only a single-chunk utterance gets sentence-level punctuation & AI polish;
                    // a fragment of a longer monologue must never be capitalized/terminated.
                    let single_chunk = chunk_count == 0 && is_last_chunk;
                    let inserted_chars = insert_live_phrase(
                        raw_trimmed,
                        single_chunk,
                        &cfg,
                        &app_category,
                        &terms,
                        &mut inserted,
                    );
                    if inserted_chars > 0 {
                        chunk_count += 1;
                        let words = inserted.split_whitespace().count() as u32;
                        if words != reported_words {
                            reported_words = words;
                            let preview = live_preview_tail(&inserted);
                            let _ = tx.send(WorkerEvent::LiveDictationProgress {
                                session_id,
                                words,
                                preview,
                            });
                        }
                    }
                }
            }
        }

        if is_last_chunk {
            break;
        }
    }

    let total_words = inserted.split_whitespace().count() as u32;
    let _ = tx.send(WorkerEvent::LiveDictationFinished {
        session_id,
        inserted_text: inserted.trim().to_string(),
        words: total_words,
        chunks: chunk_count,
        latency_ms: started.elapsed().as_millis() as u64,
        audio_ms: total_audio_ms,
        stt_ms: total_stt_ms,
        error: first_error,
    });
}

/// Post-process one live phrase, handle deletions/Enter, and type it. Returns the number of
/// characters sent to the target window (0 if nothing was typed).
fn insert_live_phrase(
    raw_text: &str,
    single_chunk: bool,
    cfg: &AppConfig,
    app_category: &str,
    terms: &[String],
    inserted: &mut String,
) -> usize {
    let cmd = parse_voice_commands(raw_text, cfg.voice_commands, cfg.voice_send_command);
    let (snippet_text, matched_snippet) = apply_voice_snippets(
        &cmd.text,
        &cfg.snippets,
        clipboard::read_clipboard_text,
    );

    let mut text = if matched_snippet {
        snippet_text
    } else {
        let opts = PostProcessOptions {
            remove_fillers: cfg.remove_fillers,
            smart_chat_punctuation: cfg.smart_chat_punctuation && single_chunk,
            format_mode: cfg.format_mode,
            app_category,
            replacements: &cfg.replacements,
        };
        postprocess_transcript(&cmd.text, &opts)
    };

    if single_chunk
        && cfg.ai_polish
        && !matched_snippet
        && !text.is_empty()
        && is_ai_provider_configured(cfg)
    {
        match ai_polish::polish_transcript(&text, cfg, app_category, terms) {
            Ok(polished) if !polished.is_empty() => text = polished,
            Ok(_) => {}
            Err(err) => logging::log_warn("ai_polish", &err),
        }
    }

    if cmd.delete_sentence {
        let to_erase = inserted.chars().count();
        if to_erase > 0 {
            clipboard::send_backspaces(to_erase);
            inserted.clear();
        }
    } else if cmd.delete_words > 0 {
        let (to_erase, shortened) = erase_trailing_words(inserted, cmd.delete_words);
        if to_erase > 0 {
            clipboard::send_backspaces(to_erase);
            *inserted = shortened;
        }
    }

    let mut typed = 0usize;
    if !text.is_empty() {
        let prefix = live_join_prefix(inserted, &text);
        let to_type = format!("{prefix}{text}");
        clipboard::type_text_unicode(&to_type);
        crate::autocorrect::note_injection(&to_type);
        typed = to_type.chars().count();
        inserted.push_str(&to_type);
    }
    if cmd.press_enter {
        clipboard::press_enter();
        inserted.push('\n');
    }
    typed
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn slow_benchmark_recommends_a_lighter_preset() {
        // Heavy model that cannot keep up → three times faster base.
        assert_eq!(recommend_preset(1.6, "large-v3-turbo-q5"), Some("base-q5_1"));
        // Heavy but usable → the balanced quantised small.
        assert_eq!(recommend_preset(0.8, "large-v3-turbo-q5"), Some("small-q5_1"));
        // Already fast enough → no nagging.
        assert_eq!(recommend_preset(0.4, "large-v3-turbo-q5"), None);
        assert_eq!(recommend_preset(0.9, "small-q5_1"), None);
        // The lightest presets are never downgraded further.
        assert_eq!(recommend_preset(3.0, "base-q5_1"), None);
        assert_eq!(recommend_preset(3.0, "tiny"), None);
    }

    #[test]
    fn async_polish_only_rewrites_untouched_text() {
        let ok = |pending, original| async_polish_is_safe(pending, original, true, true, true, true);
        assert!(ok(Some("Ala ma kota"), "Ala ma kota"));
        // Another dictation happened in the meantime.
        assert!(!ok(Some("Ala ma kota"), "Kot ma Ale"));
        // Nothing pending at all (polish already applied or cancelled).
        assert!(!ok(None, "Ala ma kota"));
        // The user typed, moved the caret, switched app, started recording or undid the text.
        assert!(!async_polish_is_safe(Some("x"), "x", false, true, true, true));
        assert!(!async_polish_is_safe(Some("x"), "x", true, false, true, true));
        assert!(!async_polish_is_safe(Some("x"), "x", true, true, false, true));
        assert!(!async_polish_is_safe(Some("x"), "x", true, true, true, false));
    }

    #[test]
    fn live_join_prefix_separates_phrases_but_not_punctuation() {
        assert_eq!(live_join_prefix("", "Ala ma kota"), "");
        assert_eq!(live_join_prefix("Ala ma", "kota"), " ");
        assert_eq!(live_join_prefix("Ala ma ", "kota"), "");
        assert_eq!(live_join_prefix("Ala ma kota", ", a kot ma Ale"), "");
        assert_eq!(live_join_prefix("Ala ma kota.", "Kot ma Ale"), " ");
    }

    #[test]
    fn erase_trailing_words_removes_exact_characters() {
        let (count, text) = erase_trailing_words("Ala ma kota", 1);
        assert_eq!(text, "Ala ma ");
        assert_eq!(count, 4);
        let (count, text) = erase_trailing_words("Ala ma kota ", 2);
        assert_eq!(text, "Ala ");
        assert_eq!(count, 8);
        assert_eq!(erase_trailing_words("", 3).0, 0);
    }
}
