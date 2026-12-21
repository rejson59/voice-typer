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
use std::sync::Arc;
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
    pub fn load(model_id: &str) -> Result<Self, String> {
        let path = model_file_path(model_id);
        if !path.is_file() {
            return Err(format!(
                "Model lokalny „{model_id}” nie jest jeszcze pobrany. Pobierz go w zakładce Mowa i AI."
            ));
        }
        let path_str = path
            .to_str()
            .ok_or_else(|| "Ścieżka do modelu zawiera nieprawidłowe znaki UTF-8.".to_string())?;
        let ctx = whisper_rs::WhisperContext::new_with_params(
            path_str,
            whisper_rs::WhisperContextParameters::default(),
        )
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

        // Whisper operates natively on <= 30 s windows; splitting long utterances at quiet
        // RMS valleys around 20 s prevents timestamp drift and dropped early sentences.
        let windows = crate::audio::split_samples_at_quiet_valleys(samples, 20, 24);
        let mut combined = String::new();
        for window in windows {
            if window.len() < 1600 {
                continue;
            }
            let piece = self.transcribe_window(window, language, context_terms)?;
            if !piece.is_empty() {
                if !combined.is_empty() {
                    combined.push(' ');
                }
                combined.push_str(&piece);
            }
        }
        Ok(combined.trim().to_string())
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
        let threads = std::thread::available_parallelism()
            .map(|n| n.get().clamp(1, 8) as i32)
            .unwrap_or(4);
        params.set_n_threads(threads);
        params.set_translate(false);
        params.set_no_context(true);
        params.set_single_segment(false);
        params.set_suppress_blank(true);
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

        let prompt = build_initial_prompt(context_terms);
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

fn build_initial_prompt(terms: &[String]) -> String {
    let mut kept = Vec::new();
    for t in terms {
        let c = t.trim();
        if !c.is_empty() && !kept.iter().any(|x: &String| x.eq_ignore_ascii_case(c)) {
            kept.push(c.to_string());
        }
        if kept.len() >= 16 {
            break;
        }
    }
    kept.join(", ")
}

fn build_multipart_wav(
    wav_bytes: &[u8],
    model_name: &str,
    language: &str,
    prompt: &str,
) -> (String, Vec<u8>) {
    let boundary = "----VoiceTyperBoundary7F9A3D";
    let mut body = Vec::with_capacity(wav_bytes.len() + 512);

    let mut add_field = |name: &str, value: &str| {
        body.extend_from_slice(
            format!(
                "--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n"
            )
            .as_bytes(),
        );
    };

    add_field("model", model_name);
    if matches!(language, "pl" | "en") {
        add_field("language", language);
    }
    if !prompt.is_empty() {
        add_field("prompt", prompt);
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
    let prompt = build_initial_prompt(context_terms);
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
    let prompt = build_initial_prompt(context_terms);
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
        "groq_cloud" | "deepgram" | "openai_stt" => {
            let windows = crate::audio::split_samples_at_quiet_valleys(samples, 40, 48);
            let mut combined = String::new();
            for window in windows {
                if window.len() < 1600 {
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
                    _ => transcribe_openai_compat_stt(
                        window,
                        &cfg.stt_server_url,
                        &cfg.ai_api_key,
                        &cfg.language,
                        context_terms,
                    )?,
                };
                if !piece.is_empty() {
                    if !combined.is_empty() {
                        combined.push(' ');
                    }
                    combined.push_str(&piece);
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
                    *local_runtime = Some(LocalWhisperRuntime::load(&cfg.local_model)?);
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
    fn multipart_wav_body_contains_boundary_and_wav_header() {
        let wav = encode_wav_pcm16(&[0.0, 0.1, -0.1]).unwrap();
        let (ct, body) = build_multipart_wav(&wav, "whisper-large-v3-turbo", "pl", "VoiceTyper");
        assert!(ct.starts_with("multipart/form-data; boundary="));
        assert!(body.windows(4).any(|w| w == b"RIFF"));
        assert!(body.windows(10).any(|w| w == b"VoiceTyper"));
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
