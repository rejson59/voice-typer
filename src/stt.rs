use crate::ai_polish::validate_ai_base_url;
use crate::audio::encode_wav_pcm16;
use crate::config::AppConfig;
use crate::product;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::fs::{self, File};
use std::io::{Read, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;

#[derive(Debug, Clone, Copy)]
pub struct LocalModelSpec {
    pub id: &'static str,
    pub display_name: &'static str,
    pub filename: &'static str,
    pub size_label: &'static str,
    pub download_url: &'static str,
    pub description: &'static str,
}

pub const LOCAL_MODELS: &[LocalModelSpec] = &[
    LocalModelSpec {
        id: "tiny",
        display_name: "Whisper Tiny (szybki start)",
        filename: "ggml-tiny.bin",
        size_label: "75 MB",
        download_url: "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny.bin",
        description: "Minimalne zużycie RAM, błyskawiczne dyktowanie na każdym CPU.",
    },
    LocalModelSpec {
        id: "base",
        display_name: "Whisper Base (lekki i dokładniejszy)",
        filename: "ggml-base.bin",
        size_label: "142 MB",
        download_url: "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin",
        description: "Dobry kompromis między szybkością a poprawnością języka polskiego.",
    },
    LocalModelSpec {
        id: "base-q5_1",
        display_name: "Whisper Base Q5 (najszybszy sensowny)",
        filename: "ggml-base-q5_1.bin",
        size_label: "57 MB",
        download_url: "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base-q5_1.bin",
        description: "Kwantyzacja 5-bit: ~3× szybszy od Base FP16 przy podobnej jakości. Idealny do krótkich komend i czatu.",
    },
    LocalModelSpec {
        id: "small-q5_1",
        display_name: "Whisper Small Q5 (zalecany do dyktowania)",
        filename: "ggml-small-q5_1.bin",
        size_label: "190 MB",
        download_url: "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small-q5_1.bin",
        description: "Najlepszy stosunek jakości polszczyzny do czasu na CPU — ok. 3× szybszy od pełnego Small przy tej samej dokładności.",
    },
    LocalModelSpec {
        id: "small",
        display_name: "Whisper Small (rekomendowany PL)",
        filename: "ggml-small.bin",
        size_label: "466 MB",
        download_url: "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.bin",
        description: "Wysoka precyzja polskiej interpunkcji i odmiany, nadal działa płynnie na CPU.",
    },
    LocalModelSpec {
        id: "large-v3-turbo-q5",
        display_name: "Whisper Large v3 Turbo Q5 (najwyższa jakość)",
        filename: "ggml-large-v3-turbo-q5_0.bin",
        size_label: "547 MB",
        download_url: "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin",
        description: "Kwantyzowany model klasy studyjnej do złożonych tekstów technicznych i wielojęzycznych.",
    },
];

/// One-click speed/quality presets shown above the model list.
pub const MODEL_PRESETS: &[(&str, &str, &str)] = &[
    (
        "base-q5_1",
        "Szybkość",
        "Krótkie notatki, czat, komendy — najniższe opóźnienie na CPU.",
    ),
    (
        "small-q5_1",
        "Zbalansowany",
        "Zalecany do codziennego dyktowania: polska interpunkcja i odmiana w rozsądnym czasie.",
    ),
    (
        "large-v3-turbo-q5",
        "Jakość",
        "Trudne teksty techniczne i długie wypowiedzi — najdłuższe oczekiwanie na CPU.",
    ),
];

/// `true` when this binary was compiled with Vulkan support (`--features gpu-vulkan`).
pub const GPU_SUPPORT: bool = cfg!(feature = "gpu-vulkan");

/// Cheapest installed model, used for the live partial-transcript preview.
///
/// Prefers `tiny` (a few hundred milliseconds per second of audio), then the quantised `base`,
/// and only then whatever else the user has. Returns `None` when nothing is downloaded yet.
pub fn preview_model_id(active_model: &str) -> Option<&'static str> {
    for candidate in ["tiny", "base-q5_1", "base", "small-q5_1"] {
        if is_local_model_installed(candidate) {
            return Some(candidate);
        }
    }
    if is_local_model_installed(active_model) {
        return LOCAL_MODELS
            .iter()
            .find(|m| m.id == active_model)
            .map(|m| m.id);
    }
    None
}

pub fn find_model_spec(id: &str) -> &'static LocalModelSpec {
    LOCAL_MODELS
        .iter()
        .find(|m| m.id == id)
        .unwrap_or(&LOCAL_MODELS[0])
}

pub fn model_file_path(id: &str) -> PathBuf {
    let spec = find_model_spec(id);
    product::models_dir().join(spec.filename)
}

pub fn is_local_model_installed(id: &str) -> bool {
    let path = model_file_path(id);
    fs::metadata(path).map(|m| m.len() > 1_000_000).unwrap_or(false)
}

pub fn delete_local_model(id: &str) -> Result<(), String> {
    let path = model_file_path(id);
    if path.exists() {
        fs::remove_file(&path).map_err(|e| format!("Nie udało się usunąć modelu: {e}"))?;
    }
    Ok(())
}

/// Short human-readable label for a configured STT engine.
pub fn stt_engine_short_label(engine: &str) -> &'static str {
    match engine {
        "groq_cloud" => "Groq Whisper Cloud ★",
        "deepgram" => "Deepgram Nova-3 Cloud",
        "openai_stt" => "Serwer OpenAI-compatible STT",
        "faster_whisper" => "faster-whisper-server (lokalny)",
        _ => "Lokalny Whisper (offline)",
    }
}

/// Number of installed local models and their total size in bytes.
///
/// A model counts as installed when the file exists and is larger than the sanity threshold
/// (> 1 MB), so a partially downloaded `.bin.part` never inflates the numbers.
pub fn installed_models_usage() -> (usize, u64) {
    let mut count = 0usize;
    let mut bytes = 0u64;
    for spec in LOCAL_MODELS {
        if let Ok(meta) = fs::metadata(model_file_path(spec.id)) {
            if meta.len() > 1_000_000 {
                count += 1;
                bytes += meta.len();
            }
        }
    }
    (count, bytes)
}

/// Deletes every installed local model, returning the number of files removed and their
/// combined size in bytes. Failures are reported but never abort the loop silently: the
/// returned tuple counts only what was actually removed.
pub fn delete_all_local_models() -> (usize, u64) {
    let mut removed = 0usize;
    let mut removed_bytes = 0u64;
    for spec in LOCAL_MODELS {
        let path = model_file_path(spec.id);
        if let Ok(meta) = fs::metadata(&path) {
            if meta.len() > 1_000_000 {
                if fs::remove_file(&path).is_ok() {
                    removed += 1;
                    removed_bytes += meta.len();
                }
            }
        }
    }
    (removed, removed_bytes)
}

/// Download a GGML Whisper model to `%LOCALAPPDATA%\VoiceTyper\models\` atomically with progress.
pub fn download_local_model<F>(
    id: &str,
    cancel: Arc<AtomicBool>,
    mut on_progress: F,
) -> Result<(PathBuf, String), String>
where
    F: FnMut(u64, u64),
{
    let spec = find_model_spec(id);
    if !spec.download_url.starts_with("https://huggingface.co/") {
        return Err("Niezaufany adres URL modelu.".to_string());
    }
    fs::create_dir_all(product::models_dir())
        .map_err(|e| format!("Nie udało się utworzyć katalogu modeli: {e}"))?;

    let final_path = model_file_path(id);
    let tmp_path = final_path.with_extension("bin.part");

    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(15))
        .build();
    let resp = agent
        .get(spec.download_url)
        .set(
            "User-Agent",
            &format!("{}/{}", product::PRODUCT_NAME, product::PRODUCT_VERSION),
        )
        .call()
        .map_err(|e| format!("Nie udało się pobrać modelu {}: {e}", spec.display_name))?;

    let total_bytes = resp
        .header("Content-Length")
        .and_then(|v| v.parse::<u64>().ok())
        .unwrap_or(0);

    let mut reader = resp.into_reader();
    let mut file = File::create(&tmp_path)
        .map_err(|e| format!("Nie udało się utworzyć pliku tymczasowego modelu: {e}"))?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 65536];
    let mut downloaded = 0u64;

    loop {
        if cancel.load(Ordering::Relaxed) {
            drop(file);
            let _ = fs::remove_file(&tmp_path);
            return Err("Pobieranie modelu zostało anulowane.".to_string());
        }
        let n = reader
            .read(&mut buf)
            .map_err(|e| format!("Przerwano pobieranie modelu: {e}"))?;
        if n == 0 {
            break;
        }
        file.write_all(&buf[..n])
            .map_err(|e| format!("Błąd zapisu pliku modelu: {e}"))?;
        hasher.update(&buf[..n]);
        downloaded += n as u64;
        on_progress(downloaded, total_bytes);
    }
    file.sync_all().map_err(|e| format!("Błąd synchronizacji dysku: {e}"))?;
    drop(file);

    if downloaded < 1_000_000 {
        let _ = fs::remove_file(&tmp_path);
        return Err("Pobrany plik modelu jest uszkodzony lub niekompletny.".to_string());
    }

    let _ = fs::remove_file(&final_path);
    fs::rename(&tmp_path, &final_path)
        .map_err(|e| format!("Nie udało się zapisać modelu docelowego: {e}"))?;

    let digest = hex::encode(hasher.finalize());
    Ok((final_path, digest))
}

#[cfg(feature = "local-whisper")]
pub struct LocalWhisperRuntime {
    model_id: String,
    ctx: whisper_rs::WhisperContext,
}

#[cfg(feature = "local-whisper")]
impl LocalWhisperRuntime {
    /// Load a model, honouring the "używaj GPU" switch.
    ///
    /// `use_gpu` is only meaningful in a `gpu-vulkan` build; whisper.cpp itself falls back to the
    /// CPU when no Vulkan device is usable, so a failed GPU init is never fatal.
    pub fn load_with_preference(model_id: &str, prefer_gpu: bool) -> Result<Self, String> {
        let path = model_file_path(model_id);
        if !path.is_file() {
            return Err(format!(
                "Model lokalny „{model_id}” nie jest jeszcze pobrany. Pobierz go w zakładce Mowa i AI."
            ));
        }
        let path_str = path
            .to_str()
            .ok_or_else(|| "Ścieżka do modelu zawiera nieprawidłowe znaki UTF-8.".to_string())?;
        let mut params = whisper_rs::WhisperContextParameters::default();
        params.use_gpu(prefer_gpu && GPU_SUPPORT);
        let ctx = whisper_rs::WhisperContext::new_with_params(path_str, params)
            .map_err(|e| format!("Nie udało się wczytać modelu Whisper ({model_id}): {e}"))?;
        Ok(Self {
            model_id: model_id.to_string(),
            ctx,
        })
    }

    pub fn model_id(&self) -> &str {
        &self.model_id
    }

    pub fn transcribe(
        &self,
        samples: &[f32],
        language: &str,
        context_terms: &[String],
    ) -> Result<String, String> {
        if samples.len() < 1600 {
            return Ok(String::new());
        }
        // Dead air at the edges costs CPU and invites hallucinations: trim it first.
        let samples = crate::audio::trim_silence(samples);
        if crate::audio::is_probably_silence(samples) {
            crate::logging::log_info("stt", "Pominięto ciszę (brak mowy w nagraniu)");
            return Ok(String::new());
        }

        // Whisper operates natively on <= 30 s windows; splitting long utterances at quiet
        // RMS valleys around 20 s prevents timestamp drift and dropped early sentences.
        let windows = crate::audio::split_samples_at_quiet_valleys(samples, 20, 24);
        let mut combined = String::new();
        let mut dropped = 0u32;
        for window in windows {
            if window.len() < 1600 || crate::audio::is_probably_silence(window) {
                continue;
            }
            let piece = self.transcribe_window(window, language, context_terms)?;
            let kept = accept_window(&piece, language, &mut dropped);
            if !kept.is_empty() {
                if !combined.is_empty() {
                    combined.push(' ');
                }
                combined.push_str(&kept);
            }
        }
        Ok(combined.trim().to_string())
    }

    /// Fast, single-window transcription for the live preview.
    ///
    /// Deliberately minimal: no silence trimming pass, no window splitting, no initial prompt and
    /// only two threads, so it can run *while* the real model is still listening without stealing
    /// the CPU it needs. The result is shown in the HUD only — it is never typed into the document.
    pub fn transcribe_preview(&self, samples: &[f32], language: &str) -> Result<String, String> {
        if samples.len() < 4800 {
            return Ok(String::new());
        }
        if crate::audio::is_probably_silence(samples) {
            return Ok(String::new());
        }
        let mut state = self
            .ctx
            .create_state()
            .map_err(|e| format!("Błąd inicjalizacji sesji Whisper: {e}"))?;

        let mut params = whisper_rs::FullParams::new(whisper_rs::SamplingStrategy::Greedy {
            best_of: 1,
        });
        params.set_n_threads(2);
        params.set_translate(false);
        params.set_no_context(true);
        params.set_single_segment(false);
        params.set_suppress_blank(true);
        params.set_suppress_non_speech_tokens(true);
        params.set_temperature(0.0);
        params.set_print_special(false);
        params.set_print_progress(false);
        params.set_print_realtime(false);
        params.set_print_timestamps(false);
        params.set_language(match language {
            "pl" => Some("pl"),
            "en" => Some("en"),
            _ => None,
        });

        state
            .full(params, samples)
            .map_err(|e| format!("Błąd rozpoznawania mowy Whisper: {e}"))?;

        let num_segments = state
            .full_n_segments()
            .map_err(|e| format!("Błąd odczytu liczby segmentów Whisper: {e}"))?;
        let mut out = String::new();
        for i in 0..num_segments {
            if let Ok(seg) = state.full_get_segment_text(i) {
                let piece = seg.trim();
                if !piece.is_empty() {
                    if !out.is_empty() {
                        out.push(' ');
                    }
                    out.push_str(piece);
                }
            }
        }
        Ok(out.trim().to_string())
    }

    fn transcribe_window(
        &self,
        samples: &[f32],
        language: &str,
        context_terms: &[String],
    ) -> Result<String, String> {
        let mut state = self
            .ctx
            .create_state()
            .map_err(|e| format!("Błąd inicjalizacji sesji Whisper: {e}"))?;

        let mut params = whisper_rs::FullParams::new(whisper_rs::SamplingStrategy::Greedy {
            best_of: 1,
        });
        // whisper.cpp scales with *physical* cores; oversubscribing SMT siblings measurably slows
        // CPU inference down, so use half of the logical count on hyper-threaded machines.
        let logical = std::thread::available_parallelism()
            .map(|n| n.get())
            .unwrap_or(4);
        let threads = if logical > 4 { logical / 2 } else { logical }.clamp(1, 8) as i32;
        params.set_n_threads(threads);
        params.set_translate(false);
        params.set_no_context(true);
        params.set_single_segment(false);
        params.set_suppress_blank(true);
        // Never emit "[MUSIC]", "♪" or other non-speech tokens: they are the visible tip of the
        // hallucination iceberg on noisy or silent windows.
        params.set_suppress_non_speech_tokens(true);
        params.set_temperature(0.0);
        params.set_print_special(false);
        params.set_print_progress(false);
        params.set_print_realtime(false);
        params.set_print_timestamps(false);

        let lang_opt = match language {
            "pl" => Some("pl"),
            "en" => Some("en"),
            _ => None,
        };
        params.set_language(lang_opt);

        let prompt = build_initial_prompt(context_terms, language);
        if !prompt.is_empty() {
            params.set_initial_prompt(&prompt);
        }

        state
            .full(params, samples)
            .map_err(|e| format!("Błąd rozpoznawania mowy Whisper: {e}"))?;

        let num_segments = state
            .full_n_segments()
            .map_err(|e| format!("Błąd odczytu liczby segmentów Whisper: {e}"))?;
        let mut out = String::new();
        for i in 0..num_segments {
            if let Ok(seg) = state.full_get_segment_text(i) {
                let piece = seg.trim();
                if !piece.is_empty() {
                    if !out.is_empty() {
                        out.push(' ');
                    }
                    out.push_str(piece);
                }
            }
        }
        Ok(out.trim().to_string())
    }
}

/// Seed text prepended to every Whisper window.
///
/// A short native-language sentence locks the decoder onto the configured language: without it a
/// very short or noisy window can drift into another language (Whisper happily answers a Danish
/// or English phrase when it hears mostly noise). Dictionary terms are appended so proper nouns
/// and project names survive.
fn build_initial_prompt(terms: &[String], language: &str) -> String {
    let seed = match language {
        "pl" => "Polskie dyktowanie. Poniżej transkrypcja wypowiedzi po polsku:",
        "en" => "English dictation. Here is the transcript:",
        _ => "",
    };
    let mut kept: Vec<String> = Vec::new();
    if !seed.is_empty() {
        kept.push(seed.to_string());
    }
    for t in terms {
        let c = t.trim();
        if !c.is_empty() && !kept.iter().any(|x| x.eq_ignore_ascii_case(c)) {
            kept.push(c.to_string());
        }
        if kept.len() >= 16 {
            break;
        }
    }
    kept.join(" ")
}

// ---------------------------------------------------------------------------------------------
// Transcript plausibility guard
//
// Whisper occasionally answers silence, background noise or a clipped syllable with a fluent
// sentence in a completely different language (the classic "Stå fandt to spolsan..." case) or
// with a subtitles hallucination. Such fragments are worse than nothing: they cost the user time
// and must be edited away by hand, so they are dropped before they reach the caret.
// ---------------------------------------------------------------------------------------------

/// Letters that never occur in Polish words; one of them is already a strong foreign signal.
const NEVER_POLISH_LETTERS: &[char] = &['å', 'ø', 'æ', 'ß', 'ð', 'þ', 'œ', 'õ', 'ñ', 'ç'];
/// Letters that are rare outside loanwords and names; several of them mean "not Polish".
const RARE_POLISH_LETTERS: &[char] = &[
    'ö', 'ü', 'ä', 'é', 'è', 'à', 'â', 'ê', 'î', 'ô', 'û', 'ë', 'ï', 'á', 'í',
];
const POLISH_STOPWORDS: &[&str] = &[
    "się", "nie", "jest", "są", "to", "że", "jak", "tak", "ale", "czy", "już", "bardzo", "który",
    "która", "które", "był", "była", "było", "będzie", "będą", "mam", "masz", "mamy", "mają",
    "może", "tylko", "jeszcze", "przez", "dla", "oraz", "tego", "tej", "ten", "ta", "te", "mnie",
    "ciebie", "jego", "jej", "ich", "nas", "was", "wszystko", "tutaj", "teraz", "mi", "ci", "mu",
    "go", "je", "im", "na", "do", "w", "we", "z", "ze", "od", "po", "za", "przy", "pod", "nad",
    "bez", "lub", "albo", "więc", "bo", "gdy", "kiedy", "gdzie", "co", "kto", "właśnie", "chyba",
    "trzeba", "można", "chcę", "chcesz", "proszę", "dzień", "dobry", "dobrze", "okej", "także",
];
const ENGLISH_STOPWORDS: &[&str] = &[
    "the", "and", "you", "is", "are", "was", "were", "of", "to", "in", "it", "that", "this", "for",
    "with", "have", "has", "had", "not", "but", "on", "at", "as", "be", "or", "we", "they", "he",
    "she", "my", "your", "from", "about", "would", "could", "should", "there", "what", "when",
    "how", "just", "dont", "can", "will", "all", "out", "up", "so", "if", "by", "an", "me",
];
const HALLUCINATION_MARKERS: &[&str] = &[
    "dziękuję za obejrzenie",
    "dziękuję za uwagę",
    "napisy stworzone przez",
    "napisy wykonał",
    "proszę o subskrypcję",
    "zasubskrybuj kanał",
    "subtitles by",
    "subtitled by",
    "thanks for watching",
    "thank you for watching",
    "amara.org",
    "transcribed by",
];

/// How strongly a fragment reads as Polish: function words plus Polish-only diacritics.
pub fn polish_language_score(text: &str) -> usize {
    let words = word_tokens(text);
    let stop = words
        .iter()
        .filter(|w| POLISH_STOPWORDS.contains(&w.as_str()))
        .count();
    let diacritics = text
        .chars()
        .filter(|c| matches!(c, 'ą' | 'ć' | 'ę' | 'ł' | 'ń' | 'ś' | 'ź' | 'ż'))
        .count();
    stop + diacritics
}

/// How strongly a fragment reads as English (function words only — diacritics never appear).
pub fn english_language_score(text: &str) -> usize {
    word_tokens(text)
        .iter()
        .filter(|w| ENGLISH_STOPWORDS.contains(&w.as_str()))
        .count()
}

fn word_tokens(text: &str) -> Vec<String> {
    text.split(|c: char| !c.is_alphabetic())
        .filter(|w| !w.is_empty())
        .map(|w| w.to_lowercase())
        .collect()
}

/// `true` when a recognised fragment is worth typing out.
pub fn transcript_plausible(text: &str, language: &str) -> bool {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return false;
    }
    let lower = trimmed.to_lowercase();
    if HALLUCINATION_MARKERS.iter().any(|m| lower.contains(m)) {
        return false;
    }
    let words = word_tokens(trimmed);
    if words.is_empty() {
        return false;
    }
    if language != "pl" {
        return true;
    }

    let never = trimmed.chars().filter(|c| NEVER_POLISH_LETTERS.contains(c)).count();
    if never >= 1 {
        return false;
    }
    let rare = trimmed
        .chars()
        .filter(|c| RARE_POLISH_LETTERS.contains(c))
        .count();
    if rare >= 2 {
        return false;
    }

    // Too short to judge ("tak", "okej", "Kraków Główny") — always keep.
    if words.len() <= 2 {
        return true;
    }
    // Some short words collide between the two languages ("go", "to", "i"), so compare counts
    // instead of requiring a zero Polish score: an English sentence must dominate clearly.
    let pl_hits = polish_language_score(trimmed);
    let en_hits = english_language_score(trimmed);
    !(en_hits >= 2 && en_hits >= pl_hits + 2)
}

// ---------------------------------------------------------------------------------------------
// User-visible notices (rendered by the controller in the HUD/banner area)
// ---------------------------------------------------------------------------------------------

static NOTICE: OnceLock<Mutex<Option<String>>> = OnceLock::new();

fn notice_slot() -> &'static Mutex<Option<String>> {
    NOTICE.get_or_init(|| Mutex::new(None))
}

/// Take the pending notice, if any (called from the UI thread every frame).
pub fn take_notice() -> Option<String> {
    notice_slot().lock().ok().and_then(|mut g| g.take())
}

fn push_notice(msg: &str) {
    if let Ok(mut g) = notice_slot().lock() {
        if g.is_none() {
            *g = Some(msg.to_string());
        }
    }
}

/// Warn once per process that the selected model cannot keep up with live speech.
pub fn report_slow_model(real_time_factor: f32) {
    static HINTED: AtomicBool = AtomicBool::new(false);
    if HINTED.swap(true, Ordering::Relaxed) {
        return;
    }
    crate::logging::log_warn(
        "stt_perf",
        &format!("Model mowy działa z prędkością {real_time_factor:.1}× czasu rzeczywistego."),
    );
    push_notice(&format!(
        "Model mowy jest wolniejszy od mowy ({real_time_factor:.1}× czasu rzeczywistego) — wybierz Whisper Small lub Groq Cloud w zakładce Mowa i AI."
    ));
}

/// Filter one recognised window. Returns the text to keep (possibly empty).
fn accept_window(piece: &str, language: &str, dropped: &mut u32) -> String {
    let trimmed = piece.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    if transcript_plausible(trimmed, language) {
        return trimmed.to_string();
    }
    *dropped += 1;
    crate::logging::log_warn(
        "stt_language",
        &format!(
            "Pominięto fragment niezgodny z językiem „{language}”: {}",
            trimmed.chars().take(80).collect::<String>()
        ),
    );
    push_notice("Nie zrozumiałem fragmentu (zły język lub szum) — pominięto go.");
    String::new()
}

/// Builds a `multipart/form-data` body from text fields plus one WAV file part.
///
/// Shared by every HTTP speech backend: OpenAI-compatible servers (`faster-whisper-server`,
/// `speaches`, Groq, OpenAI) and whisper.cpp's `/inference`, which differ only in field names.
fn build_multipart_fields(
    fields: &[(&str, &str)],
    wav_bytes: &[u8],
) -> (String, Vec<u8>) {
    let boundary = "----VoiceTyperBoundary7F9A3D";
    let mut body = Vec::with_capacity(wav_bytes.len() + 512);
    for (name, value) in fields {
        body.extend_from_slice(
            format!(
                "--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n"
            )
            .as_bytes(),
        );
    }
    body.extend_from_slice(
        format!(
            "--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"speech.wav\"\r\nContent-Type: audio/wav\r\n\r\n"
        )
        .as_bytes(),
    );
    body.extend_from_slice(wav_bytes);
    body.extend_from_slice(format!("\r\n--{boundary}--\r\n").as_bytes());
    (format!("multipart/form-data; boundary={boundary}"), body)
}

fn build_multipart_wav(
    wav_bytes: &[u8],
    model_name: &str,
    language: &str,
    prompt: &str,
) -> (String, Vec<u8>) {
    let mut fields: Vec<(&str, &str)> = vec![("model", model_name)];
    if matches!(language, "pl" | "en") {
        fields.push(("language", language));
    }
    if !prompt.is_empty() {
        fields.push(("prompt", prompt));
    }
    build_multipart_fields(&fields, wav_bytes)
}

pub fn transcribe_groq_cloud(
    samples: &[f32],
    api_key: &str,
    language: &str,
    context_terms: &[String],
) -> Result<String, String> {
    let key = api_key.trim();
    if key.is_empty() {
        return Err("Brak klucza Groq API. Uzupełnij klucz w zakładce Mowa i AI.".to_string());
    }
    let wav = encode_wav_pcm16(samples)?;
    let prompt = build_initial_prompt(context_terms, language);
    let (content_type, body) = build_multipart_wav(&wav, "whisper-large-v3-turbo", language, &prompt);

    let agent = ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(45))
        .build();
    let resp = agent
        .post("https://api.groq.com/openai/v1/audio/transcriptions")
        .set("Authorization", &format!("Bearer {key}"))
        .set("Content-Type", &content_type)
        .set(
            "User-Agent",
            &format!("{}/{}", product::PRODUCT_NAME, product::PRODUCT_VERSION),
        )
        .send_bytes(&body)
        .map_err(|e| format!("Błąd Groq Whisper STT: {e}"))?;

    let payload: Value = resp
        .into_json()
        .map_err(|e| format!("Nieprawidłowa odpowiedź JSON z Groq STT: {e}"))?;
    Ok(payload
        .get("text")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string())
}

/// Local HTTP speech server found on this machine (or reachable on the network).
#[derive(Debug, Clone)]
pub struct DetectedSttServer {
    /// Base URL to store in the settings, e.g. `http://127.0.0.1:8000`.
    pub base: String,
    /// Short human description shown in the settings window.
    pub label: String,
    /// Models the server advertised; empty when it does not expose a model list.
    pub models: Vec<String>,
}

/// The two shapes of "local STT server" worth supporting.
///
/// `faster-whisper-server` and `speaches` speak the OpenAI transcription API
/// (`POST /v1/audio/transcriptions`), while whisper.cpp's own server exposes `POST /inference`.
/// Detecting the shape from the URL keeps one setting instead of two.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LocalSttFlavor {
    OpenAi,
    WhisperCpp,
}

/// Turns the user's base URL into the exact transcription endpoint and its flavour.
///
/// A URL that already ends in `/inference` (whisper.cpp), `/v1/audio/transcriptions` or
/// `/audio/transcriptions` (OpenAI-compatible) is used verbatim; anything else is a base and gets
/// the OpenAI path appended.
pub fn resolve_local_stt_endpoint(base: &str) -> (String, LocalSttFlavor) {
    let trimmed = base.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return (
            "http://127.0.0.1:8000/v1/audio/transcriptions".to_string(),
            LocalSttFlavor::OpenAi,
        );
    }
    let lower = trimmed.to_ascii_lowercase();
    if lower.ends_with("/inference") {
        return (trimmed.to_string(), LocalSttFlavor::WhisperCpp);
    }
    if lower.ends_with("/v1/audio/transcriptions") || lower.ends_with("/audio/transcriptions") {
        return (trimmed.to_string(), LocalSttFlavor::OpenAi);
    }
    (format!("{trimmed}/v1/audio/transcriptions"), LocalSttFlavor::OpenAi)
}

fn local_stt_agent(timeout_secs: u64) -> ureq::Agent {
    ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(timeout_secs))
        .build()
}

/// Asks a local server which models it serves. Doubles as the "test connection" button.
pub fn probe_local_stt_server(base: &str, api_key: &str) -> Result<Vec<String>, String> {
    let base = base.trim().trim_end_matches('/');
    let (_, flavor) = resolve_local_stt_endpoint(base);
    let origin = base
        .split("/v1/")
        .next()
        .unwrap_or(base)
        .trim_end_matches('/')
        .to_string();
    let url = match flavor {
        LocalSttFlavor::OpenAi => format!("{origin}/v1/models"),
        // whisper.cpp has no model list; the root answering at all is the health signal.
        LocalSttFlavor::WhisperCpp => origin.clone(),
    };
    let mut req = local_stt_agent(4).get(&url);
    if !api_key.trim().is_empty() {
        req = req.set("Authorization", &format!("Bearer {}", api_key.trim()));
    }
    let resp = req
        .call()
        .map_err(|e| format!("Serwer {origin} nie odpowiada: {e}"))?;
    let payload: Value = resp.into_json().unwrap_or(Value::Null);
    let models = payload
        .get("data")
        .and_then(|d| d.as_array())
        .map(|arr| {
            arr.iter()
                .filter_map(|m| m.get("id").and_then(|v| v.as_str()).map(|s| s.to_string()))
                .collect::<Vec<_>>()
        })
        .unwrap_or_default();
    Ok(models)
}

/// Scans the usual local ports for a speech server.
///
/// Every probe is short and local-only, so clicking "Wykryj" never hangs the window; the caller
/// decides what to do with an empty result.
pub fn detect_local_stt_servers() -> Vec<DetectedSttServer> {
    let mut found = Vec::new();
    let candidates = [
        ("http://127.0.0.1:8000", "faster-whisper-server / speaches"),
        ("http://127.0.0.1:8080", "whisper.cpp server"),
        ("http://127.0.0.1:8001", "faster-whisper-server (inny profil)"),
    ];
    for (base, label) in candidates {
        if let Ok(models) = probe_local_stt_server(base, "") {
            found.push(DetectedSttServer {
                base: base.to_string(),
                label: label.to_string(),
                models,
            });
        }
    }
    found
}

/// Transcribes one audio window through an already running local server.
///
/// Used by the `faster_whisper` engine: the user runs `faster-whisper-server` (or Speaches, or
/// whisper.cpp's server) themselves and VoiceTyper only talks to it — no second CUDA/CPU stack is
/// compiled into the installer.
pub fn transcribe_local_server(
    samples: &[f32],
    base: &str,
    api_key: &str,
    model: &str,
    language: &str,
    context_terms: &[String],
) -> Result<String, String> {
    let (endpoint, flavor) = resolve_local_stt_endpoint(base);
    let wav = encode_wav_pcm16(samples)?;
    let prompt = build_initial_prompt(context_terms, language);
    let model = model.trim();
    let (content_type, body) = match flavor {
        LocalSttFlavor::OpenAi => build_multipart_wav(
            &wav,
            if model.is_empty() { "whisper-1" } else { model },
            language,
            &prompt,
        ),
        LocalSttFlavor::WhisperCpp => {
            let mut fields: Vec<(&str, &str)> = vec![("response_format", "json")];
            if matches!(language, "pl" | "en") {
                fields.push(("language", language));
            }
            if !prompt.is_empty() {
                fields.push(("prompt", prompt.as_str()));
            }
            build_multipart_fields(&fields, &wav)
        }
    };

    let mut req = local_stt_agent(120)
        .post(&endpoint)
        .set("Content-Type", &content_type)
        .set(
            "User-Agent",
            &format!("{}/{}", product::PRODUCT_NAME, product::PRODUCT_VERSION),
        );
    if !api_key.trim().is_empty() {
        req = req.set("Authorization", &format!("Bearer {}", api_key.trim()));
    }
    let resp = req
        .send_bytes(&body)
        .map_err(|e| format!("Błąd serwera faster-whisper ({endpoint}): {e}"))?;
    let payload: Value = resp
        .into_json()
        .map_err(|e| format!("Nieprawidłowa odpowiedź JSON z serwera STT: {e}"))?;
    Ok(payload
        .get("text")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string())
}

pub fn transcribe_deepgram_cloud(
    samples: &[f32],
    api_key: &str,
    language: &str,
) -> Result<String, String> {
    let key = api_key.trim();
    if key.is_empty() {
        return Err("Brak klucza Deepgram API. Uzupełnij klucz w zakładce Mowa i AI.".to_string());
    }
    let wav = encode_wav_pcm16(samples)?;
    let url = match language {
        "pl" => "https://api.deepgram.com/v1/listen?model=nova-3&smart_format=true&language=pl",
        "en" => "https://api.deepgram.com/v1/listen?model=nova-3&smart_format=true&language=en",
        _ => "https://api.deepgram.com/v1/listen?model=nova-3&smart_format=true&detect_language=true",
    };

    let agent = ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(45))
        .build();
    let resp = agent
        .post(url)
        .set("Authorization", &format!("Token {key}"))
        .set("Content-Type", "audio/wav")
        .set(
            "User-Agent",
            &format!("{}/{}", product::PRODUCT_NAME, product::PRODUCT_VERSION),
        )
        .send_bytes(&wav)
        .map_err(|e| format!("Błąd Deepgram Nova-3 STT: {e}"))?;

    let payload: Value = resp
        .into_json()
        .map_err(|e| format!("Nieprawidłowa odpowiedź JSON z Deepgram: {e}"))?;
    let transcript = payload
        .get("results")
        .and_then(|r| r.get("channels"))
        .and_then(|c| c.as_array())
        .and_then(|a| a.first())
        .and_then(|ch| ch.get("alternatives"))
        .and_then(|al| al.as_array())
        .and_then(|a| a.first())
        .and_then(|alt| alt.get("transcript"))
        .and_then(|t| t.as_str())
        .unwrap_or("");
    Ok(transcript.trim().to_string())
}

pub fn transcribe_openai_compat_stt(
    samples: &[f32],
    server_url: &str,
    api_key: &str,
    language: &str,
    context_terms: &[String],
) -> Result<String, String> {
    let url = validate_ai_base_url(server_url)?;
    let wav = encode_wav_pcm16(samples)?;
    let prompt = build_initial_prompt(context_terms, language);
    let (content_type, body) = build_multipart_wav(&wav, "whisper-1", language, &prompt);

    let agent = ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(60))
        .build();
    let mut req = agent
        .post(&url)
        .set("Content-Type", &content_type)
        .set(
            "User-Agent",
            &format!("{}/{}", product::PRODUCT_NAME, product::PRODUCT_VERSION),
        );
    if !api_key.trim().is_empty() {
        req = req.set("Authorization", &format!("Bearer {}", api_key.trim()));
    }
    let resp = req
        .send_bytes(&body)
        .map_err(|e| format!("Błąd lokalnego serwera STT: {e}"))?;
    let payload: Value = resp
        .into_json()
        .map_err(|e| format!("Nieprawidłowa odpowiedź JSON z serwera STT: {e}"))?;
    Ok(payload
        .get("text")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string())
}

/// Unified transcription dispatcher supporting local offline Whisper and cloud/local HTTP engines.
pub fn transcribe_samples(
    samples: &[f32],
    cfg: &AppConfig,
    #[cfg(feature = "local-whisper")] local_runtime: &mut Option<LocalWhisperRuntime>,
    context_terms: &[String],
) -> Result<String, String> {
    match cfg.stt_engine.as_str() {
        "groq_cloud" | "deepgram" | "openai_stt" | "faster_whisper" => {
            let samples = crate::audio::trim_silence(samples);
            if crate::audio::is_probably_silence(samples) {
                crate::logging::log_info("stt", "Pominięto ciszę (brak mowy w nagraniu)");
                return Ok(String::new());
            }
            let windows = crate::audio::split_samples_at_quiet_valleys(samples, 40, 48);
            let mut combined = String::new();
            let mut dropped = 0u32;
            for window in windows {
                if window.len() < 1600 || crate::audio::is_probably_silence(window) {
                    continue;
                }
                let piece = match cfg.stt_engine.as_str() {
                    "groq_cloud" => transcribe_groq_cloud(
                        window,
                        &cfg.groq_api_key,
                        &cfg.language,
                        context_terms,
                    )?,
                    "deepgram" => {
                        transcribe_deepgram_cloud(window, &cfg.deepgram_api_key, &cfg.language)?
                    }
                    "faster_whisper" => transcribe_local_server(
                        window,
                        &cfg.faster_whisper_url,
                        &cfg.faster_whisper_api_key,
                        &cfg.faster_whisper_model,
                        &cfg.language,
                        context_terms,
                    )?,
                    _ => transcribe_openai_compat_stt(
                        window,
                        &cfg.stt_server_url,
                        &cfg.ai_api_key,
                        &cfg.language,
                        context_terms,
                    )?,
                };
                let kept = accept_window(&piece, &cfg.language, &mut dropped);
                if !kept.is_empty() {
                    if !combined.is_empty() {
                        combined.push(' ');
                    }
                    combined.push_str(&kept);
                }
            }
            Ok(combined.trim().to_string())
        }
        _ => {
            #[cfg(feature = "local-whisper")]
            {
                let needs_reload = local_runtime
                    .as_ref()
                    .map(|rt| rt.model_id() != cfg.local_model)
                    .unwrap_or(true);
                if needs_reload {
                    *local_runtime = Some(LocalWhisperRuntime::load_with_preference(
                        &cfg.local_model,
                        cfg.prefer_gpu,
                    )?);
                }
                let rt = local_runtime
                    .as_ref()
                    .ok_or_else(|| "Lokalny silnik Whisper nie jest załadowany.".to_string())?;
                rt.transcribe(samples, &cfg.language, context_terms)
            }
            #[cfg(not(feature = "local-whisper"))]
            {
                Err("Ten build nie zawiera wkompilowanego silnika local-whisper.".to_string())
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_server_endpoint_detection_handles_both_api_shapes() {
        // Plain base URL → OpenAI-compatible transcription path.
        assert_eq!(
            resolve_local_stt_endpoint("http://127.0.0.1:8000"),
            (
                "http://127.0.0.1:8000/v1/audio/transcriptions".to_string(),
                LocalSttFlavor::OpenAi
            )
        );
        // already-complete OpenAI endpoint stays as is (trailing slash trimmed)
        assert_eq!(
            resolve_local_stt_endpoint("http://127.0.0.1:9000/v1/audio/transcriptions/"),
            (
                "http://127.0.0.1:9000/v1/audio/transcriptions".to_string(),
                LocalSttFlavor::OpenAi
            )
        );
        // whisper.cpp server
        assert_eq!(
            resolve_local_stt_endpoint("http://127.0.0.1:8080/inference"),
            (
                "http://127.0.0.1:8080/inference".to_string(),
                LocalSttFlavor::WhisperCpp
            )
        );
        // empty input falls back to the documented default instead of panicking
        assert_eq!(
            resolve_local_stt_endpoint("   "),
            (
                "http://127.0.0.1:8000/v1/audio/transcriptions".to_string(),
                LocalSttFlavor::OpenAi
            )
        );
    }

    #[test]
    fn multipart_fields_carry_whisper_cpp_parameters() {
        let wav = encode_wav_pcm16(&vec![0.0f32; 800]).expect("wav");
        let (ct, body) =
            build_multipart_fields(&[("response_format", "json"), ("language", "pl")], &wav);
        assert!(ct.starts_with("multipart/form-data; boundary="));
        let text = String::from_utf8_lossy(&body).to_string();
        assert!(text.contains("name=\"response_format\""));
        assert!(text.contains("name=\"language\""));
        assert!(text.contains("filename=\"speech.wav\""));
    }

    #[test]
    fn multipart_wav_body_contains_boundary_and_wav_header() {
        let wav = encode_wav_pcm16(&[0.0, 0.1, -0.1]).unwrap();
        let (ct, body) = build_multipart_wav(&wav, "whisper-large-v3-turbo", "pl", "VoiceTyper");
        assert!(ct.starts_with("multipart/form-data; boundary="));
        assert!(body.windows(4).any(|w| w == b"RIFF"));
        assert!(body.windows(10).any(|w| w == b"VoiceTyper"));
    }

    #[test]
    fn drops_foreign_and_hallucinated_transcripts() {
        // The real-world failure reported by the user: noise decoded as a Scandinavian sentence.
        assert!(!transcript_plausible(
            "Stå fandt to spolsan i fandt staff msstaffs.",
            "pl"
        ));
        // English sentences must not be typed into a Polish dictation.
        assert!(!transcript_plausible(
            "I think that we should go there",
            "pl"
        ));
        // Classic Whisper subtitles hallucination on silence.
        assert!(!transcript_plausible("Dziękuję za obejrzenie", "pl"));
        assert!(!transcript_plausible("♪ ♪ ♪", "pl"));
    }

    #[test]
    fn keeps_real_polish_and_short_answers() {
        assert!(transcript_plausible("To jest test dyktowania po polsku.", "pl"));
        assert!(transcript_plausible("Włącz mi światło w kuchni", "pl"));
        assert!(transcript_plausible("Dzien dobry", "pl"));
        assert!(transcript_plausible("Kraków Główny", "pl"));
        assert!(transcript_plausible("tak", "pl"));
        // English dictation keeps English text.
        assert!(transcript_plausible("I think that we should go there", "en"));
        assert!(!transcript_plausible("   ", "pl"));
    }

    #[test]
    fn initial_prompt_locks_the_language_and_keeps_terms() {
        let terms = vec!["VoiceTyper".to_string(), "F9".to_string()];
        let pl = build_initial_prompt(&terms, "pl");
        assert!(pl.contains("polsku"));
        assert!(pl.contains("VoiceTyper"));
        let en = build_initial_prompt(&terms, "en");
        assert!(en.starts_with("English dictation"));
    }

    #[test]
    fn model_presets_point_at_real_models() {
        for (id, _, _) in MODEL_PRESETS {
            let spec = LOCAL_MODELS.iter().find(|m| m.id == *id);
            assert!(spec.is_some(), "preset {id} has no model spec");
        }
    }

    #[test]
    fn local_model_catalog_has_trusted_https_urls() {
        assert!(LOCAL_MODELS.len() >= 4);
        for m in LOCAL_MODELS {
            assert!(m.download_url.starts_with("https://huggingface.co/"));
            assert!(m.filename.ends_with(".bin"));
        }
    }
}
