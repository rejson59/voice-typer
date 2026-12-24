use crate::ai_polish::{validate_ai_base_url, DEFAULT_OLLAMA_URL};
use crate::autocorrect::sanitize_ignore_words;
use crate::logging;
use crate::product;
use crate::snippets::sanitize_snippets;
use crate::win_integration;
use chrono::Local;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ThemeMode {
    System,
    Dark,
    Light,
}

impl Default for ThemeMode {
    fn default() -> Self {
        Self::System
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DictationMode {
    PushToTalk,
    Toggle,
}

impl Default for DictationMode {
    fn default() -> Self {
        Self::PushToTalk
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum FormatMode {
    Plain,
    Bullets,
    Code,
}

impl Default for FormatMode {
    fn default() -> Self {
        Self::Plain
    }
}

/// How aggressively VoiceTyper fixes typos typed in any Windows app.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum AutocorrectMode {
    /// Autocorrect is disabled.
    Off,
    /// Only restore missing Polish diacritics (ą ć ę ł ń ó ś ź ż).
    Diacritics,
    /// Diacritics + swapped adjacent letters ("neiodpowiedniej" -> "nieodpowiedniej").
    Standard,
    /// Standard + single missing/extra/wrong letters (experimental, more aggressive).
    Smart,
}

impl Default for AutocorrectMode {
    fn default() -> Self {
        Self::Standard
    }
}

impl AutocorrectMode {
    pub fn label(self) -> &'static str {
        match self {
            Self::Off => "Wyłączona",
            Self::Diacritics => "Polskie znaki",
            Self::Standard => "Standardowa",
            Self::Smart => "Inteligentna",
        }
    }

    pub fn description(self) -> &'static str {
        match self {
            Self::Off => "Autokorekta w ogóle nie ingeruje w pisanie.",
            Self::Diacritics => "Dodaje brakujące ogonki i kreski, np. „slowo” → „słowo”.",
            Self::Standard => "Polskie znaki oraz przestawione litery, np. „neiodpowiedniej” → „nieodpowiedniej”.",
            Self::Smart => "Standardowa oraz pojedyncze brakujące lub zbędne litery (więcej poprawek i większe ryzyko).",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum AiProvider {
    Groq,
    Ollama,
    OpenaiCompatible,
}

impl Default for AiProvider {
    fn default() -> Self {
        Self::Groq
    }
}

/// Per-ISO-week totals (dictations + words) for the "this week" summary on the dashboard.
///
/// Resets lazily when the local ISO week rolls over — no background task needed.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct WeeklyStats {
    /// ISO week id such as `2026-W50` (local timezone).
    pub week_id: String,
    pub dictations: u64,
    pub words: u64,
}

impl WeeklyStats {
    /// Local ISO week id, e.g. `2026-W50`.
    ///
    /// Forces an ISO-8601 week stamp: both tokens (`%G`/`%V`) are defined chrono-wide,
    /// unlike `WeekDate` (which this project's chrono build lacks) and unlike `%o`,
    /// which is not a chrono specifier.
    fn current_id() -> String {
        chrono::Local::now().format("%G-W%V").to_string()
    }

    /// Reset the counters when the current ISO week differs from the stored one.
    pub fn ensure_fresh(&mut self) {
        let id = Self::current_id();
        if self.week_id != id {
            self.week_id = id;
            self.dictations = 0;
            self.words = 0;
        }
    }

    /// Conservative time-saved estimate for this week (~130 WPM dictation vs ~40 WPM typing).
    pub fn estimated_saved_minutes(&self) -> f64 {
        let w = self.words as f64;
        (w / 40.0 - w / 130.0).max(0.0)
    }

    pub fn format_saved_time(&self) -> String {
        format_minutes_saved(self.estimated_saved_minutes())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct WindowGeometry {
    pub x: f32,
    pub y: f32,
    pub width: f32,
    pub height: f32,
    pub maximized: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HistoryItem {
    pub text: String,
    pub timestamp: i64,
    #[serde(default)]
    pub engine: String,
}

/// Shared minutes-saved formatting ("3 s", "1.5 min", "1 h 12 min").
fn format_minutes_saved(mins: f64) -> String {
    if mins < 1.0 {
        format!("{} s", (mins * 60.0).round() as u64)
    } else if mins < 60.0 {
        format!("{:.1} min", mins)
    } else {
        let total_m = mins.round() as u64;
        format!("{} h {} min", total_m / 60, total_m % 60)
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct UsageStats {
    pub total_dictations: u64,
    pub total_words: u64,
    pub total_chars: u64,
    pub last_latency_ms: Option<u64>,
    /// Diagnostics of the most recent dictation (audio length and per-stage timings).
    #[serde(default)]
    pub last_audio_ms: Option<u64>,
    #[serde(default)]
    pub last_stt_ms: Option<u64>,
    #[serde(default)]
    pub last_ai_ms: Option<u64>,
    /// Exponential moving average of processing seconds per audio second (lower is better).
    #[serde(default)]
    pub avg_rtf: Option<f32>,
    /// Result of the last 10-second benchmark, in real-time factor.
    #[serde(default)]
    pub benchmark_rtf: Option<f32>,
    #[serde(default)]
    pub benchmark_at: Option<i64>,
    /// Per-ISO-week rollup used by the "this week" summary on the dashboard.
    #[serde(default)]
    pub weekly: WeeklyStats,
}

impl UsageStats {
    /// Real-time factor: how long the pipeline needs per second of speech (0.3 = 3x faster than
    /// real time). Returns `None` until the first measured dictation.
    pub fn last_rtf(&self) -> Option<f32> {
        let audio = self.last_audio_ms? as f32;
        if audio <= 0.0 {
            return None;
        }
        let work = (self.last_stt_ms.unwrap_or(0) + self.last_ai_ms.unwrap_or(0)) as f32;
        Some(work / audio)
    }

    /// Folds one measurement into the moving average (weight 0.25 for the new sample).
    pub fn record_rtf(&mut self, rtf: f32) {
        if !rtf.is_finite() || rtf < 0.0 {
            return;
        }
        self.avg_rtf = Some(match self.avg_rtf {
            Some(prev) => prev * 0.75 + rtf * 0.25,
            None => rtf,
        });
    }

    /// Human-friendly verdict for the diagnostics card, in Polish.
    pub fn rtf_verdict(rtf: f32) -> &'static str {
        if rtf <= 0.25 {
            "błyskawicznie (4× szybciej niż mowa)"
        } else if rtf <= 0.5 {
            "bardzo szybko (2× szybciej niż mowa)"
        } else if rtf <= 1.0 {
            "w czasie rzeczywistym"
        } else if rtf <= 2.0 {
            "wolniej niż mowa — rozważ preset Szybkość"
        } else {
            "bardzo wolno — zmień model na Szybkość"
        }
    }

    /// Conservative time-saved estimate comparing dictation (~130 WPM) vs typing (~40 WPM).
    pub fn estimated_saved_minutes(&self) -> f64 {
        let w = self.total_words as f64;
        (w / 40.0 - w / 130.0).max(0.0)
    }

    pub fn format_saved_time(&self) -> String {
        format_minutes_saved(self.estimated_saved_minutes())
    }
}

/// Per-application overrides: „w Slacku pisz krótko i bez emoji, w VS Code zachowaj wcięcia”.
///
/// A profile is matched against the executable name of the foreground window, so the same
/// dictation behaves differently in a chat window and in a code editor.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct AppProfile {
    pub name: String,
    /// Comma-separated executable names, `*` wildcards allowed (e.g. `slack.exe, *teams*.exe`).
    pub processes: String,
    #[serde(default)]
    pub enabled: bool,
    /// `None` inherits the global setting.
    #[serde(default)]
    pub format_mode: Option<FormatMode>,
    #[serde(default)]
    pub ai_polish: Option<bool>,
    /// Extra instruction for the AI correction, e.g. „pisz zwięźle, bez emoji”.
    #[serde(default)]
    pub instruction: String,
    /// Comma-separated terms injected into the speech prompt (highest-priority hints) —
    /// e.g. `Slack, Teams, Discord` for a chat profile. Persisted with the profile.
    #[serde(default)]
    pub terms: String,
}

/// Case-insensitive glob match with `*` wildcards (no `?`, no character classes).
fn wildcard_match(pattern: &str, text: &str) -> bool {
    let pattern = pattern.trim().to_ascii_lowercase();
    let text = text.trim().to_ascii_lowercase();
    if pattern.is_empty() {
        return false;
    }
    let parts: Vec<&str> = pattern.split('*').collect();
    if parts.len() == 1 {
        return pattern == text;
    }
    let mut rest = text.as_str();
    // Anchor the first part unless the pattern starts with a wildcard.
    let first = parts[0];
    if !first.is_empty() {
        match rest.strip_prefix(first) {
            Some(tail) => rest = tail,
            None => return false,
        }
    }
    let last_index = parts.len() - 1;
    for (idx, part) in parts.iter().enumerate().skip(1) {
        if part.is_empty() {
            continue;
        }
        if idx == last_index {
            return rest.ends_with(part);
        }
        match rest.find(part) {
            Some(pos) => {
                let tail = &rest[pos + part.len()..];
                rest = tail;
            }
            None => return false,
        }
    }
    true
}

/// Shareable slice of the settings: personal dictionary + per-application profiles.
///
/// Deliberately *not* a full backup — it carries no keys, statistics, hotkeys or history, so it can
/// be committed to a dotfiles repo or sent to a colleague without leaking anything.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct SettingsBundle {
    /// Format marker, bumped when the payload changes shape.
    pub format: u32,
    pub app: String,
    pub learned_words: Vec<String>,
    pub autocorrect_ignore: Vec<String>,
    pub app_profiles: Vec<AppProfile>,
}

impl Default for SettingsBundle {
    fn default() -> Self {
        Self {
            format: 1,
            app: "VoiceTyper".to_string(),
            learned_words: Vec::new(),
            autocorrect_ignore: Vec::new(),
            app_profiles: Vec::new(),
        }
    }
}

/// Splits a free-form term list ("Kubernetes, Grzegorz, Slack") into clean, deduplicated,
/// bounded terms ready to feed the recogniser. Never returns more than 12 terms; any single
/// term longer than 40 characters is dropped.
pub fn parse_term_list(raw: &str) -> Vec<String> {
    let mut seen = std::collections::HashSet::new();
    let mut out: Vec<String> = Vec::new();
    for part in raw.split(',') {
        let trimmed = part.trim().to_string();
        if trimmed.is_empty() || trimmed.chars().count() > 40 {
            continue;
        }
        if seen.insert(trimmed.to_lowercase()) {
            out.push(trimmed);
            if out.len() >= 12 {
                break;
            }
        }
    }
    out
}

/// Ready-made profiles so nobody has to type `slack.exe, *teams*` by hand.
pub fn profile_templates() -> Vec<AppProfile> {
    vec![
        AppProfile {
            name: "Slack / Teams / Discord".to_string(),
            processes: "*slack*, *teams*, *discord*, *messenger*".to_string(),
            enabled: true,
            format_mode: Some(FormatMode::Plain),
            ai_polish: Some(true),
            instruction: "Pisz krótko i konkretnie, bez emoji i bez list punktowanych.".to_string(),
            terms: "Slack, Teams, Discord".to_string(),
        },
        AppProfile {
            name: "Poczta (Outlook / Gmail)".to_string(),
            processes: "*outlook*, *olk*, *thunderbird*, chrome.exe, msedge.exe".to_string(),
            enabled: true,
            format_mode: Some(FormatMode::Plain),
            ai_polish: Some(true),
            instruction: "Stosuj pełne, uprzejme zdania i poprawną interpunkcję.".to_string(),
            terms: String::new(),
        },
        AppProfile {
            name: "Edytor kodu (VS Code / Terminal)".to_string(),
            processes: "code.exe, *devenv*, *idea64*, windowsterminal.exe, *powershell*".to_string(),
            enabled: true,
            format_mode: Some(FormatMode::Code),
            ai_polish: Some(false),
            instruction: "Zachowaj dokładne nazwy techniczne, nie zmieniaj wielkości liter w kodzie."
                .to_string(),
            terms: "commit, rebase, null, None".to_string(),
        },
    ]
}

impl AppProfile {
    pub fn matches_process(&self, process: &str) -> bool {
        if process.trim().is_empty() {
            return false;
        }
        self.processes
            .split(',')
            .map(str::trim)
            .filter(|p| !p.is_empty())
            .any(|pattern| wildcard_match(pattern, process))
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct AppConfig {
    pub language: String,
    pub mode: DictationMode,
    pub format_mode: FormatMode,
    pub hotkey: String,
    pub ai_edit_hotkey: String,
    /// Global shortcut that undoes the last dictation (and, pressed again, re-types it without
    /// the AI cleanup). Keyboard combination, e.g. `ctrl+alt+backspace`.
    pub undo_hotkey: String,
    pub microphone: Option<String>,
    pub stt_engine: String,
    pub local_model: String,
    pub stt_server_url: String,
    /// Base URL of a locally running faster-whisper-server / Speaches / whisper.cpp server.
    pub faster_whisper_url: String,
    /// Model id the local server should use (empty = server default).
    pub faster_whisper_model: String,

    // Secrets are held in memory as plaintext and encrypted via DPAPI on Windows before writing to disk.
    #[serde(skip)]
    pub groq_api_key: String,
    #[serde(skip)]
    pub deepgram_api_key: String,
    #[serde(skip)]
    pub ai_api_key: String,
    #[serde(skip)]
    pub faster_whisper_api_key: String,

    // Persisted protected fields (or plaintext fallback off-Windows)
    #[serde(default)]
    pub groq_api_key_protected: String,
    #[serde(default)]
    pub deepgram_api_key_protected: String,
    #[serde(default)]
    pub ai_api_key_protected: String,
    #[serde(default)]
    pub faster_whisper_api_key_protected: String,

    // Audio DSP
    pub noise_gate: f32,
    pub gain: f32,
    pub auto_gain: bool,
    pub auto_stop_silence: bool,
    pub auto_stop_seconds: f32,
    pub live_dictation: bool,
    pub live_pause_seconds: f32,

    // System-wide typing autocorrect
    pub autocorrect_mode: AutocorrectMode,
    #[serde(default)]
    pub autocorrect_ignore: Vec<String>,

    // Postprocessing & AI
    pub remove_fillers: bool,
    pub smart_chat_punctuation: bool,
    pub smart_spacing: bool,
    pub voice_commands: bool,
    pub voice_send_command: bool,
    pub ai_polish: bool,
    /// Insert the transcript immediately and let the AI correction rewrite it a moment later,
    /// instead of making the user wait for the model before anything appears on screen.
    pub ai_polish_async: bool,
    pub ai_provider: AiProvider,
    pub ai_polish_model: String,
    pub ai_base_url: String,
    pub ai_custom_model: String,

    /// Show a live partial transcript in the HUD while speaking (local Whisper only).
    pub live_partial_preview: bool,
    /// Use the GPU (Vulkan build) when the machine has one; ignored on CPU-only builds.
    pub prefer_gpu: bool,

    /// Per-application overrides (format mode, AI Polish, extra AI instruction).
    pub app_profiles: Vec<AppProfile>,

    /// Derived at runtime from the matching profile — never persisted.
    #[serde(skip)]
    pub ai_extra_instruction: String,

    /// Speech-prompt terms derived from the matching profile — never persisted, filled in
    /// by [`AppConfig::with_profile_applied`] before the recogniser reads the config.
    #[serde(skip)]
    pub profile_terms: Vec<String>,

    /// Personal dictionary learned from the user's own typing: fed to the recogniser as context
    /// words and excluded from autocorrection.
    pub learned_words: Vec<String>,

    // Dictionary & Voice Snippets
    pub replacements: BTreeMap<String, String>,
    pub snippets: BTreeMap<String, String>,

    // History
    pub history_enabled: bool,
    pub encrypt_history: bool,
    pub history_retention_days: u32,
    #[serde(default)]
    pub history: Vec<HistoryItem>,
    #[serde(default)]
    pub history_protected: String,

    // Appearance, Tray & System
    pub theme: ThemeMode,
    pub show_hud: bool,
    pub close_to_tray: bool,
    pub minimize_to_tray: bool,
    pub start_minimized: bool,
    pub autostart: bool,
    pub onboarded: bool,
    pub window_geometry: Option<WindowGeometry>,

    // Updater
    pub auto_check_updates: bool,
    pub update_source_url: String,
    pub release_channel: String,

    // Stats
    pub stats: UsageStats,
}

impl Default for AppConfig {
    fn default() -> Self {
        Self {
            language: "pl".to_string(),
            mode: DictationMode::PushToTalk,
            format_mode: FormatMode::Plain,
            hotkey: "f9".to_string(),
            ai_edit_hotkey: "f10".to_string(),
            undo_hotkey: crate::hotkeys::DEFAULT_UNDO_HOTKEY.to_string(),
            microphone: None,
            stt_engine: "local_whisper".to_string(),
            local_model: "tiny".to_string(),
            stt_server_url: "http://127.0.0.1:8080/v1/audio/transcriptions".to_string(),
            faster_whisper_url: "http://127.0.0.1:8000".to_string(),
            faster_whisper_model: "Systran/faster-whisper-small".to_string(),
            groq_api_key: String::new(),
            deepgram_api_key: String::new(),
            ai_api_key: String::new(),
            faster_whisper_api_key: String::new(),
            groq_api_key_protected: String::new(),
            deepgram_api_key_protected: String::new(),
            ai_api_key_protected: String::new(),
            faster_whisper_api_key_protected: String::new(),
            noise_gate: 0.002,
            gain: 1.0,
            auto_gain: true,
            auto_stop_silence: false,
            auto_stop_seconds: 1.8,
            live_dictation: true,
            live_pause_seconds: 0.7,
            autocorrect_mode: AutocorrectMode::Standard,
            autocorrect_ignore: Vec::new(),
            remove_fillers: true,
            smart_chat_punctuation: true,
            smart_spacing: true,
            voice_commands: true,
            voice_send_command: false,
            ai_polish: false,
            ai_polish_async: true,
            ai_provider: AiProvider::Groq,
            ai_polish_model: "llama-3.1-8b-instant".to_string(),
            ai_base_url: DEFAULT_OLLAMA_URL.to_string(),
            ai_custom_model: "qwen2.5:7b".to_string(),
            live_partial_preview: true,
            prefer_gpu: true,
            profile_terms: Vec::new(),
            app_profiles: Vec::new(),
            learned_words: Vec::new(),
            ai_extra_instruction: String::new(),
            replacements: BTreeMap::new(),
            snippets: BTreeMap::new(),
            history_enabled: true,
            encrypt_history: false,
            history_retention_days: 30,
            history: Vec::new(),
            history_protected: String::new(),
            theme: ThemeMode::System,
            show_hud: true,
            close_to_tray: true,
            minimize_to_tray: false,
            start_minimized: false,
            autostart: false,
            onboarded: false,
            window_geometry: None,
            auto_check_updates: true,
            update_source_url: product::UPDATE_MANIFEST_URL.to_string(),
            release_channel: "stable".to_string(),
            stats: UsageStats::default(),
        }
    }
}

impl AppConfig {
    /// Bundles the dictionary and profiles for sharing.
    pub fn settings_bundle(&self) -> SettingsBundle {
        SettingsBundle {
            format: 1,
            app: "VoiceTyper".to_string(),
            learned_words: self.learned_words.clone(),
            autocorrect_ignore: self.autocorrect_ignore.clone(),
            app_profiles: self.app_profiles.clone(),
        }
    }

    pub fn export_settings_bundle_json(&self) -> Result<String, String> {
        serde_json::to_string_pretty(&self.settings_bundle())
            .map_err(|e| format!("Błąd eksportu słownika i profili: {e}"))
    }

    /// Merges a bundle into the current configuration and reports what changed.
    ///
    /// Merging (not replacing) is the safe default: importing a colleague's dictionary must never
    /// wipe the words already learned here. Duplicates are matched case-insensitively.
    pub fn import_settings_bundle_json(&mut self, raw: &str) -> Result<(usize, usize), String> {
        let bundle: SettingsBundle = serde_json::from_str(raw)
            .map_err(|e| format!("Nieprawidłowy plik słownika/profili: {e}"))?;
        if bundle.format != 1 {
            return Err(format!(
                "Nieobsługiwany format pliku ({}); oczekiwano 1.",
                bundle.format
            ));
        }
        let mut added_words = 0usize;
        for word in bundle.learned_words {
            let word = word.trim();
            if word.is_empty() {
                continue;
            }
            if !self
                .learned_words
                .iter()
                .any(|existing| existing.eq_ignore_ascii_case(word))
            {
                self.learned_words.push(word.to_string());
                added_words += 1;
            }
        }
        for word in bundle.autocorrect_ignore {
            let word = word.trim();
            if word.is_empty() {
                continue;
            }
            if !self
                .autocorrect_ignore
                .iter()
                .any(|existing| existing.eq_ignore_ascii_case(word))
            {
                self.autocorrect_ignore.push(word.to_string());
            }
        }
        let mut added_profiles = 0usize;
        for mut profile in bundle.app_profiles {
            profile.name = profile.name.trim().to_string();
            if profile.name.is_empty()
                || self
                    .app_profiles
                    .iter()
                    .any(|existing| existing.name.eq_ignore_ascii_case(&profile.name))
            {
                continue;
            }
            self.app_profiles.push(profile);
            added_profiles += 1;
        }
        self.sanitize();
        Ok((added_words, added_profiles))
    }

    pub fn sanitize(&mut self) {
        if !matches!(self.language.as_str(), "pl" | "en" | "auto") {
            self.language = "pl".to_string();
        }
        if !matches!(
            self.stt_engine.as_str(),
            "local_whisper" | "groq_cloud" | "deepgram" | "openai_stt" | "faster_whisper"
        ) {
            self.stt_engine = "local_whisper".to_string();
        }
        // Local faster-whisper server: keep the URL/`model` sane so a stray whitespace or a missing
        // scheme never turns every dictation into a DNS error.
        self.faster_whisper_url = self.faster_whisper_url.trim().trim_end_matches('/').to_string();
        if self.faster_whisper_url.is_empty() {
            self.faster_whisper_url = "http://127.0.0.1:8000".to_string();
        } else if !self.faster_whisper_url.contains("://") {
            self.faster_whisper_url = format!("http://{}", self.faster_whisper_url);
        }
        if self.faster_whisper_url.chars().count() > 200 {
            self.faster_whisper_url = self.faster_whisper_url.chars().take(200).collect();
        }
        self.faster_whisper_model = self.faster_whisper_model.trim().to_string();
        if self.faster_whisper_model.is_empty() {
            self.faster_whisper_model = "Systran/faster-whisper-small".to_string();
        }
        if self.faster_whisper_model.chars().count() > 120 {
            self.faster_whisper_model = self.faster_whisper_model.chars().take(120).collect();
        }
        if !matches!(
            self.local_model.as_str(),
            "tiny"
                | "base"
                | "base-q5_1"
                | "small"
                | "small-q5_1"
                | "large-v3-turbo-q5"
        ) {
            self.local_model = "tiny".to_string();
        }
        if self.hotkey.trim().is_empty() {
            self.hotkey = "f9".to_string();
        }
        if self.ai_edit_hotkey.trim().is_empty() {
            self.ai_edit_hotkey = "f10".to_string();
        }
        // Per-app profiles: trimmed, capped, and never left with a blank executable list.
        self.app_profiles.truncate(24);
        for profile in &mut self.app_profiles {
            profile.name = profile.name.trim().to_string();
            profile.processes = profile
                .processes
                .split(',')
                .map(str::trim)
                .filter(|p| !p.is_empty())
                .collect::<Vec<_>>()
                .join(", ");
            profile.instruction = profile
                .instruction
                .trim()
                .chars()
                .take(240)
                .collect::<String>();
            profile.terms = parse_term_list(&profile.terms).join(", ");
        }

        // Personal dictionary: trimmed, deduplicated (case-insensitive), capped and never empty.
        let mut seen: std::collections::HashSet<String> = std::collections::HashSet::new();
        let mut cleaned: Vec<String> = Vec::new();
        for word in std::mem::take(&mut self.learned_words) {
            let trimmed = word.trim().to_string();
            if trimmed.is_empty() || trimmed.chars().count() > 40 {
                continue;
            }
            let key = trimmed.to_lowercase();
            if seen.insert(key) {
                cleaned.push(trimmed);
            }
            if cleaned.len() >= 200 {
                break;
            }
        }
        self.learned_words = cleaned;

        if crate::hotkeys::parse_hotkey_combo(&self.undo_hotkey).is_none() {
            self.undo_hotkey = crate::hotkeys::DEFAULT_UNDO_HOTKEY.to_string();
        }
        self.noise_gate = self.noise_gate.clamp(0.0, 0.08);
        self.gain = self.gain.clamp(0.2, 4.0);
        self.auto_stop_seconds = self.auto_stop_seconds.clamp(0.6, 6.0);
        self.live_pause_seconds = self.live_pause_seconds.clamp(0.35, 2.5);
        self.autocorrect_ignore = sanitize_ignore_words(&self.autocorrect_ignore);
        if !matches!(self.release_channel.as_str(), "stable" | "preview") {
            self.release_channel = "stable".to_string();
        }
        if !self.update_source_url.trim().is_empty()
            && !self.update_source_url.trim().starts_with("https://")
        {
            self.update_source_url = product::UPDATE_MANIFEST_URL.to_string();
        }
        if validate_ai_base_url(&self.ai_base_url).is_err() {
            self.ai_base_url = DEFAULT_OLLAMA_URL.to_string();
        }
        if validate_ai_base_url(&self.stt_server_url).is_err() {
            self.stt_server_url = "http://127.0.0.1:8080/v1/audio/transcriptions".to_string();
        }
        self.snippets = sanitize_snippets(&self.snippets);
        self.history_retention_days = self.history_retention_days.clamp(1, 365);

        if let Some(ref mut g) = self.window_geometry {
            if !g.x.is_finite()
                || !g.y.is_finite()
                || !g.width.is_finite()
                || !g.height.is_finite()
                || g.width < 680.0
                || g.height < 500.0
                || g.width > 6000.0
                || g.height > 4000.0
            {
                self.window_geometry = None;
            }
        }

        self.prune_history();
    }

    pub fn prune_history(&mut self) {
        let now = chrono::Utc::now().timestamp();
        let cutoff = now - i64::from(self.history_retention_days) * 86_400;
        self.history.retain(|h| h.timestamp >= cutoff && !h.text.trim().is_empty());
        if self.history.len() > 200 {
            self.history.truncate(200);
        }
    }

    /// Context words handed to the recogniser (Whisper initial prompt / cloud hints): the
    /// profile terms (most specific, highest priority), then the user's replacements, then
    /// everything learned into the personal dictionary.
    pub fn stt_context_terms(&self) -> Vec<String> {
        let mut terms: Vec<String> = self.profile_terms.clone();
        terms.extend(self.replacements.values().cloned());
        terms.extend(self.learned_words.iter().cloned());
        // One place, one spelling: dedupe case-insensitively, keeping the profile-first order.
        let mut seen = std::collections::HashSet::new();
        terms.retain(|t| seen.insert(t.to_lowercase()));
        terms
    }

    /// First enabled profile that matches the foreground executable.
    pub fn profile_for(&self, process: &str) -> Option<&AppProfile> {
        self.app_profiles
            .iter()
            .find(|p| p.enabled && p.matches_process(process))
    }

    /// Clone of the configuration with the per-app profile applied (if one matches).
    ///
    /// Dictation always works on such a snapshot, so a chat profile can force short, AI-cleaned
    /// answers while a code profile keeps the raw formatting — without touching global settings.
    pub fn with_profile_applied(&self, process: &str) -> AppConfig {
        let mut cfg = self.clone();
        cfg.ai_extra_instruction.clear();
        cfg.profile_terms.clear();
        if let Some(profile) = self.profile_for(process) {
            if let Some(mode) = profile.format_mode {
                cfg.format_mode = mode;
            }
            if let Some(polish) = profile.ai_polish {
                cfg.ai_polish = polish;
            }
            cfg.ai_extra_instruction = profile.instruction.trim().to_string();
            cfg.profile_terms = parse_term_list(&profile.terms);
        }
        cfg
    }

    /// Store per-stage timings of one dictation and fold its real-time factor into the average.
    pub fn record_perf(&mut self, audio_ms: u64, stt_ms: u64, ai_ms: u64) {
        if audio_ms < 400 {
            return;
        }
        self.stats.last_audio_ms = Some(audio_ms);
        self.stats.last_stt_ms = Some(stt_ms);
        self.stats.last_ai_ms = Some(ai_ms);
        self.stats
            .record_rtf((stt_ms + ai_ms) as f32 / audio_ms.max(1) as f32);
    }

    pub fn record_dictation(&mut self, text: &str, engine: &str, latency_ms: Option<u64>) {
        let trimmed = text.trim();
        if trimmed.is_empty() {
            return;
        }
        self.stats.total_dictations = self.stats.total_dictations.saturating_add(1);
        self.stats.total_words = self
            .stats
            .total_words
            .saturating_add(trimmed.split_whitespace().count() as u64);
        self.stats.total_chars = self
            .stats
            .total_chars
            .saturating_add(trimmed.chars().count() as u64);
        if let Some(ms) = latency_ms {
            self.stats.last_latency_ms = Some(ms);
        }
        self.stats.weekly.ensure_fresh();
        self.stats.weekly.dictations = self.stats.weekly.dictations.saturating_add(1);
        self.stats.weekly.words = self
            .stats
            .weekly
            .words
            .saturating_add(trimmed.split_whitespace().count() as u64);
        if self.history_enabled {
            self.history.insert(
                0,
                HistoryItem {
                    text: trimmed.to_string(),
                    timestamp: chrono::Utc::now().timestamp(),
                    engine: engine.to_string(),
                },
            );
            self.prune_history();
        }
    }

    fn decrypt_protected_fields(&mut self) {
        if !self.groq_api_key_protected.is_empty() {
            if let Ok(plain) = win_integration::dpapi_unprotect_string(&self.groq_api_key_protected) {
                self.groq_api_key = plain;
            }
        }
        if !self.deepgram_api_key_protected.is_empty() {
            if let Ok(plain) =
                win_integration::dpapi_unprotect_string(&self.deepgram_api_key_protected)
            {
                self.deepgram_api_key = plain;
            }
        }
        if !self.ai_api_key_protected.is_empty() {
            if let Ok(plain) = win_integration::dpapi_unprotect_string(&self.ai_api_key_protected) {
                self.ai_api_key = plain;
            }
        }
        if !self.faster_whisper_api_key_protected.is_empty() {
            if let Ok(plain) =
                win_integration::dpapi_unprotect_string(&self.faster_whisper_api_key_protected)
            {
                self.faster_whisper_api_key = plain;
            }
        }
        if self.encrypt_history && !self.history_protected.is_empty() {
            if let Ok(json_str) = win_integration::dpapi_unprotect_string(&self.history_protected) {
                if let Ok(items) = serde_json::from_str::<Vec<HistoryItem>>(&json_str) {
                    self.history = items;
                }
            }
        }
    }

    fn prepare_for_disk(&self) -> Self {
        let mut disk = self.clone();
        disk.groq_api_key_protected = if self.groq_api_key.trim().is_empty() {
            String::new()
        } else {
            win_integration::dpapi_protect_string(self.groq_api_key.trim()).unwrap_or_default()
        };
        disk.deepgram_api_key_protected = if self.deepgram_api_key.trim().is_empty() {
            String::new()
        } else {
            win_integration::dpapi_protect_string(self.deepgram_api_key.trim()).unwrap_or_default()
        };
        disk.ai_api_key_protected = if self.ai_api_key.trim().is_empty() {
            String::new()
        } else {
            win_integration::dpapi_protect_string(self.ai_api_key.trim()).unwrap_or_default()
        };
        disk.faster_whisper_api_key_protected = if self.faster_whisper_api_key.trim().is_empty() {
            String::new()
        } else {
            win_integration::dpapi_protect_string(self.faster_whisper_api_key.trim())
                .unwrap_or_default()
        };
        if self.encrypt_history {
            if let Ok(raw) = serde_json::to_string(&self.history) {
                if let Ok(blob) = win_integration::dpapi_protect_string(&raw) {
                    disk.history_protected = blob;
                    disk.history.clear();
                }
            }
        } else {
            disk.history_protected.clear();
        }
        disk
    }
}

pub struct ConfigStore {
    pub path: PathBuf,
    pub data: AppConfig,
}

impl ConfigStore {
    pub fn load_default() -> Self {
        Self::load_from(product::config_path())
    }

    pub fn load_from(path: PathBuf) -> Self {
        let mut data = match fs::read_to_string(&path) {
            Ok(raw) => match serde_json::from_str::<AppConfig>(&raw) {
                Ok(mut parsed) => {
                    parsed.decrypt_protected_fields();
                    parsed.sanitize();
                    parsed
                }
                Err(err) => {
                    logging::log_warn(
                        "config",
                        &format!("Corrupt config file detected ({err}); backing up and resetting to defaults"),
                    );
                    let stamp = Local::now().format("%Y%m%d-%H%M%S");
                    let backup = path.with_file_name(format!("config.json.corrupt.{stamp}"));
                    let _ = fs::rename(&path, &backup);
                    AppConfig::default()
                }
            },
            Err(_) => AppConfig::default(),
        };
        data.sanitize();
        let store = Self { path, data };
        if !store.path.exists() {
            let _ = store.save();
        }
        store
    }

    /// Atomic write: write temp file -> flush & fsync -> replace target file.
    pub fn save(&self) -> Result<(), String> {
        let mut disk = self.data.prepare_for_disk();
        disk.sanitize();
        let serialized =
            serde_json::to_string_pretty(&disk).map_err(|e| format!("JSON serialize error: {e}"))?;
        atomic_write_bytes(&self.path, serialized.as_bytes())
            .map_err(|e| format!("Config atomic save failed: {e}"))
    }

    pub fn reset_preserving_history(&mut self) -> Result<(), String> {
        let history = self.data.history.clone();
        let model = self.data.local_model.clone();
        self.data = AppConfig::default();
        self.data.history = history;
        self.data.local_model = model;
        self.data.onboarded = true;
        self.save()
    }

    /// Export a clean portable JSON backup (strips API keys and local window geometry so
    /// backups can be safely shared or moved across Windows machines).
    pub fn export_backup_json(&self) -> Result<String, String> {
        let mut portable = self.data.clone();
        portable.groq_api_key.clear();
        portable.deepgram_api_key.clear();
        portable.ai_api_key.clear();
        portable.faster_whisper_api_key.clear();
        portable.groq_api_key_protected.clear();
        portable.deepgram_api_key_protected.clear();
        portable.ai_api_key_protected.clear();
        portable.faster_whisper_api_key_protected.clear();
        portable.history.clear();
        portable.history_protected.clear();
        portable.window_geometry = None;
        serde_json::to_string_pretty(&portable)
            .map_err(|e| format!("Błąd eksportu kopii zapasowej: {e}"))
    }

    /// Import a portable JSON backup while preserving local secrets, history, and window geometry.
    pub fn import_backup_json(&mut self, raw: &str) -> Result<(usize, usize), String> {
        let mut parsed: AppConfig =
            serde_json::from_str(raw).map_err(|e| format!("Nieprawidłowy plik kopii JSON: {e}"))?;
        parsed.sanitize();

        let keep_groq = self.data.groq_api_key.clone();
        let keep_dg = self.data.deepgram_api_key.clone();
        let keep_ai = self.data.ai_api_key.clone();
        let keep_fw = self.data.faster_whisper_api_key.clone();
        let keep_history = self.data.history.clone();
        let keep_stats = self.data.stats.clone();
        let keep_geom = self.data.window_geometry;

        let dict_count = parsed.replacements.len();
        let snip_count = parsed.snippets.len();

        self.data = parsed;
        self.data.groq_api_key = keep_groq;
        self.data.deepgram_api_key = keep_dg;
        self.data.ai_api_key = keep_ai;
        self.data.faster_whisper_api_key = keep_fw;
        self.data.history = keep_history;
        self.data.stats = keep_stats;
        self.data.window_geometry = keep_geom;
        self.data.onboarded = true;
        self.data.sanitize();
        self.save()?;
        Ok((dict_count, snip_count))
    }
}

pub fn atomic_write_bytes(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let tmp_name = format!(
        ".{}.{}.tmp",
        path.file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_else(|| "file".to_string()),
        std::process::id()
    );
    let tmp_path = path.with_file_name(tmp_name);
    {
        let mut file = fs::File::create(&tmp_path)?;
        file.write_all(bytes)?;
        file.sync_all()?;
    }
    #[cfg(windows)]
    {
        // On Windows, fs::rename may fail if target exists; remove/replace safely.
        if path.exists() {
            let bak_path = path.with_extension("json.bak");
            let _ = fs::remove_file(&bak_path);
            let _ = fs::rename(path, &bak_path);
            match fs::rename(&tmp_path, path) {
                Ok(()) => {
                    let _ = fs::remove_file(&bak_path);
                    Ok(())
                }
                Err(err) => {
                    let _ = fs::rename(&bak_path, path);
                    let _ = fs::remove_file(&tmp_path);
                    Err(err)
                }
            }
        } else {
            fs::rename(&tmp_path, path)
        }
    }
    #[cfg(not(windows))]
    {
        fs::rename(&tmp_path, path)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_config_path(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("vt_cfg_{tag}_{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir.join("config.json")
    }

    #[test]
    fn roundtrip_atomic_save_and_corrupt_fallback() {
        let path = temp_config_path("roundtrip");
        let mut store = ConfigStore::load_from(path.clone());
        store.data.language = "en".to_string();
        store.data.theme = ThemeMode::Dark;
        store.data.close_to_tray = false;
        store.data.window_geometry = Some(WindowGeometry {
            x: 120.0,
            y: 80.0,
            width: 1040.0,
            height: 700.0,
            maximized: false,
        });
        store.data.record_dictation("Hello world test", "tiny", Some(120));
        store.save().unwrap();

        let reloaded = ConfigStore::load_from(path.clone());
        assert_eq!(reloaded.data.language, "en");
        assert_eq!(reloaded.data.theme, ThemeMode::Dark);
        assert!(!reloaded.data.close_to_tray);
        assert_eq!(reloaded.data.stats.total_words, 3);
        assert_eq!(reloaded.data.history.len(), 1);
        assert!(reloaded.data.window_geometry.is_some());

        // Corrupt the JSON and verify safe fallback to defaults
        fs::write(&path, "{broken json!!!").unwrap();
        let recovered = ConfigStore::load_from(path.clone());
        assert_eq!(recovered.data.language, "pl");
        assert_eq!(recovered.data.theme, ThemeMode::System);
        let _ = fs::remove_dir_all(path.parent().unwrap());
    }

    #[test]
    fn sanitize_clamps_invalid_values_and_rejects_insecure_remote_urls() {
        let mut cfg = AppConfig::default();
        cfg.language = "fr".to_string();
        cfg.noise_gate = 99.0;
        cfg.ai_base_url = "http://evil.example.com:11434".to_string();
        cfg.update_source_url = "http://insecure.example.com/manifest.json".to_string();
        cfg.window_geometry = Some(WindowGeometry {
            x: 10.0,
            y: 10.0,
            width: 50.0,
            height: 50.0,
            maximized: false,
        });
        cfg.sanitize();
        assert_eq!(cfg.language, "pl");
        assert!((cfg.noise_gate - 0.08).abs() < 1e-6);
        assert_eq!(cfg.ai_base_url, DEFAULT_OLLAMA_URL);
        assert!(cfg.update_source_url.starts_with("https://"));
        assert!(cfg.window_geometry.is_none());
    }

    #[test]
    fn wildcard_profiles_match_executables_and_apply_overrides() {
        assert!(wildcard_match("slack.exe", "Slack.exe"));
        assert!(wildcard_match("*teams*", "ms-teams.exe"));
        assert!(wildcard_match("*.exe", "code.exe"));
        assert!(!wildcard_match("slack.exe", "slack2.exe"));
        assert!(!wildcard_match("", "slack.exe"));

        let mut cfg = AppConfig::default();
        cfg.format_mode = FormatMode::Plain;
        cfg.ai_polish = false;
        cfg.app_profiles = vec![
            AppProfile {
                name: "Czat".to_string(),
                processes: "slack.exe, *discord*".to_string(),
                enabled: true,
                format_mode: Some(FormatMode::Bullets),
                ai_polish: Some(true),
                instruction: "Pisz krótko, bez emoji.".to_string(),
                terms: String::new(),
            },
            AppProfile {
                name: "Wyłączony".to_string(),
                processes: "slack.exe".to_string(),
                enabled: false,
                format_mode: Some(FormatMode::Code),
                ai_polish: None,
                instruction: String::new(),
                terms: String::new(),
            },
        ];

        let chat = cfg.with_profile_applied("slack.exe");
        assert_eq!(chat.format_mode, FormatMode::Bullets);
        assert!(chat.ai_polish);
        assert_eq!(chat.ai_extra_instruction, "Pisz krótko, bez emoji.");
        // Global settings of the original config must stay untouched.
        assert_eq!(cfg.format_mode, FormatMode::Plain);
        assert!(!cfg.ai_polish);

        let discord = cfg.with_profile_applied("Discord.exe");
        assert!(discord.ai_polish);

        let other = cfg.with_profile_applied("notepad.exe");
        assert_eq!(other.format_mode, FormatMode::Plain);
        assert!(!other.ai_polish);
        assert!(other.ai_extra_instruction.is_empty());
    }

    #[test]
    fn undo_hotkey_defaults_to_a_safe_combination_and_sanitizes_bad_input() {
        let default_cfg = AppConfig::default();
        assert!(crate::hotkeys::parse_hotkey_combo(&default_cfg.undo_hotkey).is_some());
        // A bare letter (or garbage) must never be accepted — it would swallow typing.
        let mut cfg = AppConfig::default();
        cfg.undo_hotkey = "z".to_string();
        cfg.sanitize();
        assert_eq!(cfg.undo_hotkey, crate::hotkeys::DEFAULT_UNDO_HOTKEY);
        let mut cfg = AppConfig::default();
        cfg.undo_hotkey = "ctrl+shift+backspace".to_string();
        cfg.sanitize();
        assert_eq!(cfg.undo_hotkey, "ctrl+shift+backspace");
    }

    #[test]
    fn async_ai_correction_is_on_by_default_and_survives_a_roundtrip() {
        let cfg = AppConfig::default();
        assert!(cfg.ai_polish_async, "fast path should be the default");
        let json = serde_json::to_string(&cfg).expect("serialize");
        // Configs written by 2.4.x do not contain the flag at all.
        let legacy = json.replace("\"ai_polish_async\":true,", "");
        assert!(!legacy.contains("ai_polish_async"));
        let parsed: AppConfig = serde_json::from_str(&legacy).expect("deserialize legacy config");
        assert!(parsed.ai_polish_async);
    }

    #[test]
    fn perf_timings_produce_a_real_time_factor() {
        let mut cfg = AppConfig::default();
        cfg.record_perf(4000, 800, 200);
        assert_eq!(cfg.stats.last_audio_ms, Some(4000));
        assert_eq!(cfg.stats.last_stt_ms, Some(800));
        assert_eq!(cfg.stats.last_ai_ms, Some(200));
        let rtf = cfg.stats.last_rtf().expect("rtf after one sample");
        assert!((rtf - 0.25).abs() < 1e-6, "rtf was {rtf}");
        // Too-short clips are ignored instead of skewing the average.
        cfg.record_perf(100, 900, 0);
        assert_eq!(cfg.stats.last_audio_ms, Some(4000));
    }

    #[test]
    fn backup_export_strips_secrets_and_import_preserves_them() {
        let path = temp_config_path("backup");
        let mut store = ConfigStore::load_from(path.clone());
        store.data.groq_api_key = "gsk_super_secret_key".to_string();
        store.data.replacements.insert("kuber".to_string(), "Kubernetes".to_string());
        store.data.snippets.insert("podpis".to_string(), "Pozdrawiam".to_string());
        store.data.auto_stop_silence = true;
        store.data.auto_stop_seconds = 2.2;

        let json = store.export_backup_json().expect("export");
        assert!(!json.contains("gsk_super_secret_key"));
        assert!(json.contains("Kubernetes"));

        let path2 = temp_config_path("backup_dest");
        let mut dest = ConfigStore::load_from(path2.clone());
        dest.data.groq_api_key = "gsk_local_only_key".to_string();
        let (d, s) = dest.import_backup_json(&json).expect("import");
        assert_eq!((d, s), (1, 1));
        assert_eq!(dest.data.groq_api_key, "gsk_local_only_key");
        assert_eq!(dest.data.replacements.get("kuber").map(String::as_str), Some("Kubernetes"));
        assert!(dest.data.auto_stop_silence);

        let _ = fs::remove_dir_all(path.parent().unwrap());
        let _ = fs::remove_dir_all(path2.parent().unwrap());
    }

    #[test]
    fn profile_terms_are_injected_into_the_speech_prompt() {
        let mut cfg = AppConfig::default();
        cfg.replacements.insert("rast".to_string(), "Rust".to_string());
        cfg.learned_words = vec!["Kubernetes".to_string()];
        cfg.app_profiles = vec![AppProfile {
            name: "Czat".to_string(),
            processes: "slack.exe".to_string(),
            enabled: true,
            format_mode: None,
            ai_polish: None,
            instruction: String::new(),
            terms: "Slack, Teams, Discord".to_string(),
        }];

        let applied = cfg.with_profile_applied("slack.exe");
        let terms = applied.stt_context_terms();
        // Profile terms come FIRST — they are the most specific hint for this window.
        assert_eq!(terms.first().map(String::as_str), Some("Slack"));
        assert_eq!(terms.get(1).map(String::as_str), Some("Teams"));
        assert_eq!(terms.get(2).map(String::as_str), Some("Discord"));
        assert!(terms.iter().any(|t| t == "Rust"));
        assert!(terms.iter().any(|t| t == "Kubernetes"));

        // Profile terms never leak into windows that do not match the profile.
        let notepad = cfg.with_profile_applied("notepad.exe");
        assert!(notepad.profile_terms.is_empty());
        assert!(notepad
            .stt_context_terms()
            .iter()
            .all(|t| !matches!(t.as_str(), "Slack" | "Teams" | "Discord")));
    }

    #[test]
    fn profile_terms_are_capped_and_sanitized() {
        // Dedupe is case-insensitive and the first occurrence's spelling wins.
        let raw = "Slack, Teams, Discord, slack, SILENCE, Gambol";
        let terms = parse_term_list(raw);
        assert_eq!(
            terms.join(", "),
            "Slack, Teams, Discord, SILENCE, Gambol"
        );

        // Terms over 40 characters are dropped.
        let long_term = "a".repeat(41);
        let raw = format!("Slack, {long_term}, Gambol");
        assert_eq!(parse_term_list(&raw).join(", "), "Slack, Gambol");

        // Only 12 terms survive the cap.
        let mut ids = Vec::new();
        for i in 0..15 {
            ids.push(format!("word{i}"));
        }
        let raw = ids.join(", ");
        assert_eq!(parse_term_list(&raw).len(), 12);

        // sanitize() normalizes profile.terms to a compact "a, b, c" form.
        let mut cfg = AppConfig::default();
        cfg.app_profiles = vec![AppProfile {
            name: "X".to_string(),
            processes: "x.exe".to_string(),
            enabled: true,
            format_mode: None,
            ai_polish: None,
            instruction: String::new(),
            terms: "a,  a  , b, c, d, e, f, g, h, i, j, k, l, m".to_string(),
        }];
        cfg.sanitize();
        assert_eq!(
            cfg.app_profiles[0].terms,
            "a, b, c, d, e, f, g, h, i, j, k, l"
        );
    }

    #[test]
    fn weekly_stats_roll_over_and_estimate_saved_time() {
        let mut cfg = AppConfig::default();
        cfg.record_dictation("jedno dwa trzy cztery pięć sześć", "local_whisper", None);
        assert_eq!(cfg.stats.weekly.dictations, 1);
        assert_eq!(cfg.stats.weekly.words, 6);
        let weekly_min = cfg.stats.weekly.estimated_saved_minutes();
        assert!(weekly_min > 0.0);
        // The week id reflects the current ISO week.
        assert!(!cfg.stats.weekly.week_id.is_empty());
        assert!(cfg.stats.weekly.week_id.contains('-'));
    }

    #[test]
    fn settings_bundle_merges_without_losing_existing_entries() {
        let mut target = AppConfig::default();
        target.learned_words = vec!["Kraków".to_string()];
        target.app_profiles = vec![AppProfile {
            name: "Slack".to_string(),
            processes: "slack.exe".to_string(),
            ..AppProfile::default()
        }];

        let mut source = AppConfig::default();
        source.learned_words = vec!["kraków".to_string(), "Grzegorz".to_string()];
        source.autocorrect_ignore = vec!["json".to_string()];
        source.app_profiles = vec![
            AppProfile {
                name: "slack".to_string(),
                processes: "inny.exe".to_string(),
                ..AppProfile::default()
            },
            AppProfile {
                name: "Terminal".to_string(),
                processes: "windowsterminal.exe".to_string(),
                ..AppProfile::default()
            },
        ];
        let json = source.export_settings_bundle_json().expect("bundle");

        let (words, profiles) = target.import_settings_bundle_json(&json).expect("import");
        // "kraków" duplicates "Kraków" case-insensitively; "Grzegorz" is new.
        assert_eq!(words, 1);
        // "slack" duplicates "Slack"; only "Terminal" is added.
        assert_eq!(profiles, 1);
        assert_eq!(target.learned_words.len(), 2);
        assert_eq!(target.app_profiles.len(), 2);
        assert!(target.autocorrect_ignore.iter().any(|w| w == "json"));
        // Importing the same file twice must be idempotent.
        let again = target.import_settings_bundle_json(&json).expect("import twice");
        assert_eq!(again, (0, 0));
    }

    #[test]
    fn settings_bundle_rejects_unknown_formats() {
        let mut cfg = AppConfig::default();
        let bad = r#"{"format": 99, "app": "VoiceTyper"}"#;
        assert!(cfg.import_settings_bundle_json(bad).is_err());
        assert!(cfg.import_settings_bundle_json("nie json").is_err());
    }

    #[test]
    fn saved_time_stats_estimate_positively() {
        let stats = UsageStats {
            total_dictations: 10,
            total_words: 400,
            total_chars: 2400,
            last_latency_ms: Some(180),
            ..Default::default()
        };
        assert!(stats.estimated_saved_minutes() > 6.0);
        assert!(stats.format_saved_time().contains("min"));
    }
}
