use crate::ai_polish::{
    self, ai_missing_hint, detect_app_category, is_ai_provider_configured,
};
use crate::audio::{self, CaptureHandle};
use crate::clipboard;
use crate::config::{AiProvider, ConfigStore, DictationMode};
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
        press_enter: bool,
        delete_words: usize,
        delete_sentence: bool,
    },
    AiEditDone {
        rewritten: String,
        latency_ms: u64,
    },
    TranscriptionError(String),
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
    pub last_dictated_text: String,
    pub last_sentence_len: usize,
    pub pending_ai_selection: Option<String>,
    pub pending_app_category: String,

    // Model download state
    pub downloading_model_id: Option<String>,
    pub model_dl_bytes: u64,
    pub model_dl_total: u64,
    pub model_dl_cancel: Arc<AtomicBool>,

    // AI model discovery
    pub discovered_ai_models: Vec<String>,
    pub ai_discover_status: String,

    // File transcription state
    pub file_transcribe_busy: bool,
    pub file_transcribe_progress: f32,
    pub file_transcribe_status: String,
    pub file_transcribe_name: String,
    pub file_transcribe_segments: Vec<TranscriptSegment>,
    pub file_transcribe_cancel: Arc<AtomicBool>,

    // Update state
    pub update_state: UpdateState,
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
}

impl AppController {
    pub fn new(store: ConfigStore) -> Self {
        let (tray_tx, tray_rx) = mpsc::channel();
        let tray = TrayHandle::start(tray_tx);
        let hud = HudHandle::start();

        let (hk_tx, hotkey_rx) = mpsc::channel();
        let hotkeys =
            GlobalHotkeyListener::start(&store.data.hotkey, &store.data.ai_edit_hotkey, hk_tx);

        let (worker_tx, worker_rx) = mpsc::channel();
        let microphones = audio::list_input_devices();
        win_integration::set_close_to_tray_flag(store.data.close_to_tray);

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
            last_dictated_text: String::new(),
            last_sentence_len: 0,
            pending_ai_selection: None,
            pending_app_category: "default".to_string(),
            downloading_model_id: None,
            model_dl_bytes: 0,
            model_dl_total: 0,
            model_dl_cancel: Arc::new(AtomicBool::new(false)),
            discovered_ai_models: Vec::new(),
            ai_discover_status: String::new(),
            file_transcribe_busy: false,
            file_transcribe_progress: 0.0,
            file_transcribe_status: String::new(),
            file_transcribe_name: String::new(),
            file_transcribe_segments: Vec::new(),
            file_transcribe_cancel: Arc::new(AtomicBool::new(false)),
            update_state: UpdateState::Idle,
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
            whisper_runtime: Arc::new(Mutex::new(None)),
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
                },
                RecordingState::ListeningAiEdit => HudMode::Listening {
                    ai_edit: true,
                    elapsed_secs: self.recording_elapsed_secs(),
                    level: self.live_mic_level(),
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
        }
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

        match CaptureHandle::start(
            self.store.data.microphone.as_deref(),
            self.store.data.noise_gate,
            self.store.data.gain,
            self.store.data.auto_gain,
            true,
        ) {
            Ok(cap) => {
                self.active_capture = Some(cap);
                self.recording_started_at = Some(Instant::now());
                self.hud_confirm_until = None;
                self.state = if ai_edit {
                    RecordingState::ListeningAiEdit
                } else {
                    RecordingState::Listening
                };
                self._tray.set_state(
                    TrayIconState::Recording,
                    &format!("{} — Nagrywanie…", product::PRODUCT_NAME),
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
        let is_ai_edit = self.state == RecordingState::ListeningAiEdit;
        let selection = self.pending_ai_selection.take();
        let app_category = self.pending_app_category.clone();
        self.state = RecordingState::Transcribing;
        self._tray.set_state(
            TrayIconState::Processing,
            &format!("{} — Przetwarzanie…", product::PRODUCT_NAME),
        );

        let samples = cap.stop_and_take_samples();
        if samples.len() < 1600 {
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

        let cfg = self.store.data.clone();
        let tx = self.worker_tx.clone();
        #[cfg(feature = "local-whisper")]
        let runtime_arc = self.whisper_runtime.clone();

        std::thread::Builder::new()
            .name("voicetyper-transcribe".to_string())
            .spawn(move || {
                let started = Instant::now();
                let terms: Vec<String> = cfg.replacements.values().cloned().collect();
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

                        if cfg.ai_polish
                            && !matched_snippet
                            && !final_text.is_empty()
                            && is_ai_provider_configured(&cfg)
                        {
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
                        }

                        let engine_label = if cfg.stt_engine == "local_whisper" {
                            format!("whisper:{}", cfg.local_model)
                        } else {
                            cfg.stt_engine.clone()
                        };

                        let _ = tx.send(WorkerEvent::TranscriptionDone {
                            text: final_text,
                            engine_label,
                            latency_ms: started.elapsed().as_millis() as u64,
                            press_enter: cmd.press_enter,
                            delete_words: cmd.delete_words,
                            delete_sentence: cmd.delete_sentence,
                        });
                    }
                }
            })
            .ok();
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
                let terms: Vec<String> = cfg.replacements.values().cloned().collect();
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

    pub fn start_update_check(&mut self) {
        if matches!(
            self.update_state,
            UpdateState::Checking | UpdateState::Downloading { .. }
        ) {
            return;
        }
        self.update_state = UpdateState::Checking;
        let url = self.store.data.update_source_url.clone();
        let tx = self.worker_tx.clone();
        std::thread::Builder::new()
            .name("voicetyper-update-check".to_string())
            .spawn(move || {
                let res = updater::check_for_updates(&url, product::PRODUCT_VERSION);
                let _ = tx.send(WorkerEvent::UpdateCheckFinished(res));
            })
            .ok();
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
                    press_enter,
                    delete_words,
                    delete_sentence,
                } => {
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
                        self.last_sentence_len = to_type.chars().count();
                        self.last_dictated_text = text.clone();
                        let words = text.split_whitespace().count();
                        self.hud_confirm_until = Some((
                            Instant::now() + Duration::from_millis(1600),
                            format!("Wpisano · {words} sł."),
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
                WorkerEvent::TranscriptionError(err) => {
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
                    Ok(UpdateCheckOutcome::UpToDate { latest, .. }) => {
                        self.update_state = UpdateState::UpToDate { latest };
                    }
                    Ok(UpdateCheckOutcome::UpdateAvailable(manifest)) => {
                        self.set_banner(
                            format!("Dostępna nowa wersja VoiceTyper {}!", manifest.version),
                            BannerKind::Info,
                        );
                        self.update_state = UpdateState::Available(manifest);
                    }
                    Err(err) => {
                        logging::log_warn("updater", &err);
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
