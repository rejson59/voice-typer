use crate::config::{AiProvider, AppConfig};
use crate::product;
use serde_json::{json, Value};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

pub const GROQ_CHAT_URL: &str = "https://api.groq.com/openai/v1/chat/completions";
pub const GROQ_DEFAULT_MODEL: &str = "llama-3.1-8b-instant";
pub const GROQ_POLISH_MODELS: &[&str] = &[
    "llama-3.1-8b-instant",
    "llama-3.3-70b-versatile",
    "qwen-qwq-32b",
];
pub const DEFAULT_OLLAMA_URL: &str = "http://127.0.0.1:11434";
pub const DEFAULT_OPENAI_COMPAT_URL: &str = "http://127.0.0.1:1234/v1";

/// Hard budget for one AI polish call. Anything slower than this would delay the caret for
/// longer than the user is willing to wait, so the raw transcript is typed instead.
pub const POLISH_TIMEOUT_SECS: u64 = 9;
/// Dictations shorter than this are not worth an extra model round-trip ("tak", "okej").
const POLISH_MIN_CHARS: usize = 12;
/// Local models are unloaded by Ollama after 5 idle minutes by default, which is exactly what
/// makes the *next* dictation feel slow: keep them resident for half an hour instead.
const OLLAMA_KEEP_ALIVE: &str = "30m";
/// F10 selection rewriting gets a slightly larger budget: the user waits for it explicitly.
const REWRITE_TIMEOUT_SECS: u64 = 25;

pub fn is_local_host(host: &str) -> bool {
    let lower = host.trim().to_ascii_lowercase();
    matches!(lower.as_str(), "localhost" | "127.0.0.1" | "::1" | "[::1]")
}

/// Strictly validate AI base URL:
/// - `https://` allowed for any host
/// - `http://` allowed ONLY for loopback hosts (`127.0.0.1`, `localhost`, `::1`)
pub fn validate_ai_base_url(raw: &str) -> Result<String, String> {
    let trimmed = raw.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return Err("Adres URL serwera AI nie może być pusty.".to_string());
    }
    let (scheme, rest) = trimmed
        .split_once("://")
        .ok_or_else(|| "Adres URL musi zaczynać się od https:// lub http://127.0.0.1.".to_string())?;
    let scheme_lc = scheme.to_ascii_lowercase();
    let authority = rest.split('/').next().unwrap_or("");
    if authority.is_empty() || authority.contains('@') {
        return Err("Nieprawidłowy host w adresie URL serwera AI.".to_string());
    }
    let host = if authority.starts_with('[') {
        authority
            .split(']')
            .next()
            .map(|h| format!("{h}]"))
            .unwrap_or_default()
    } else {
        authority.split(':').next().unwrap_or("").to_string()
    };
    if host.is_empty() {
        return Err("Brak nazwy hosta w adresie URL serwera AI.".to_string());
    }
    match scheme_lc.as_str() {
        "https" => Ok(trimmed.to_string()),
        "http" if is_local_host(&host) => Ok(trimmed.to_string()),
        "http" => Err(
            "Dla zdalnych serwerów AI wymagany jest szyfrowany adres HTTPS (HTTP tylko dla localhost)."
                .to_string(),
        ),
        _ => Err("Obsługiwane są wyłącznie protokoły HTTPS lub lokalne HTTP.".to_string()),
    }
}

pub fn detect_app_category(process_name: &str, window_title: &str) -> &'static str {
    let proc_lc = process_name.trim().to_ascii_lowercase();
    let title_lc = window_title.trim().to_ascii_lowercase();

    if matches!(
        proc_lc.as_str(),
        "slack.exe" | "discord.exe" | "ms-teams.exe" | "teams.exe" | "telegram.exe" | "signal.exe"
    ) {
        return "chat";
    }
    if matches!(proc_lc.as_str(), "outlook.exe" | "olk.exe" | "thunderbird.exe") {
        return "email";
    }
    if matches!(
        proc_lc.as_str(),
        "code.exe"
            | "cursor.exe"
            | "windowsterminal.exe"
            | "wt.exe"
            | "pwsh.exe"
            | "powershell.exe"
            | "cmd.exe"
            | "rustrover64.exe"
            | "idea64.exe"
            | "pycharm64.exe"
    ) {
        return "code";
    }
    if matches!(
        proc_lc.as_str(),
        "winword.exe" | "obsidian.exe" | "notion.exe" | "soffice.bin"
    ) {
        return "document";
    }

    if matches!(
        proc_lc.as_str(),
        "chrome.exe" | "msedge.exe" | "firefox.exe" | "brave.exe" | "opera.exe" | "vivaldi.exe"
    ) {
        if title_lc.contains("gmail")
            || title_lc.contains("outlook")
            || title_lc.contains("poczta")
            || title_lc.contains("proton mail")
        {
            return "email";
        }
        if title_lc.contains("slack")
            || title_lc.contains("discord")
            || title_lc.contains("messenger")
            || title_lc.contains("teams")
            || title_lc.contains("whatsapp")
        {
            return "chat";
        }
        if title_lc.contains("github") || title_lc.contains("gitlab") || title_lc.contains("pull request") {
            return "code";
        }
        if title_lc.contains("google docs")
            || title_lc.contains("dokumenty google")
            || title_lc.contains("notion")
        {
            return "document";
        }
    }
    "default"
}

pub fn is_ai_provider_configured(cfg: &AppConfig) -> bool {
    match cfg.ai_provider {
        AiProvider::Groq => !cfg.groq_api_key.trim().is_empty(),
        AiProvider::Ollama => {
            validate_ai_base_url(&cfg.ai_base_url).is_ok() && !cfg.ai_custom_model.trim().is_empty()
        }
        AiProvider::OpenaiCompatible => {
            let Ok(base) = validate_ai_base_url(&cfg.ai_base_url) else {
                return false;
            };
            if cfg.ai_custom_model.trim().is_empty() {
                return false;
            }
            let host = base
                .split_once("://")
                .map(|(_, r)| r.split('/').next().unwrap_or("").split(':').next().unwrap_or(""))
                .unwrap_or("");
            is_local_host(host) || !cfg.ai_api_key.trim().is_empty()
        }
    }
}

pub fn ai_missing_hint(cfg: &AppConfig) -> &'static str {
    match cfg.ai_provider {
        AiProvider::Groq => "Podaj klucz Groq API lub przełącz dostawcę na lokalną Ollamę w zakładce Mowa i AI.",
        AiProvider::Ollama => "Uruchom lokalną Ollamę i podaj nazwę modelu (np. qwen2.5:7b) w zakładce Mowa i AI.",
        AiProvider::OpenaiCompatible => {
            "Skonfiguruj adres serwera OpenAI-compatible oraz model (i klucz dla zdalnego hosta)."
        }
    }
}

fn user_agent() -> String {
    format!("{}/{}", product::PRODUCT_NAME, product::PRODUCT_VERSION)
}

fn style_guidance_pl(category: &str) -> &'static str {
    match category {
        "chat" => "Kontekst: wiadomość na czacie — naturalnie i zwięźle.",
        "email" => "Kontekst: e-mail — pełne zdania i poprawna interpunkcja.",
        "code" => "Kontekst: edytor kodu lub terminal — zachowaj identyfikatory i wielkość liter.",
        "document" => "Kontekst: dokument lub notatka — czysta proza.",
        _ => "Kontekst: zwykłe pole tekstowe — naturalne sformułowania.",
    }
}

fn terms_guidance_pl(terms: &[String]) -> String {
    let joined = joined_terms(terms);
    if joined.is_empty() {
        String::new()
    } else {
        format!(" Zachowaj dokładną pisownię: {joined}.")
    }
}

fn style_guidance(category: &str) -> &'static str {
    match category {
        "chat" => "Context: casual chat message. Keep it natural and concise.",
        "email" => "Context: email message. Use clean sentences and proper punctuation.",
        "code" => "Context: code editor or terminal. Preserve technical identifiers and casing literally.",
        "document" => "Context: document or note. Use clean prose and clear punctuation.",
        _ => "Context: general desktop text field. Keep natural wording and clean punctuation.",
    }
}

fn joined_terms(terms: &[String]) -> String {
    let mut unique = Vec::new();
    for t in terms {
        let cleaned = t.split_whitespace().collect::<Vec<_>>().join(" ");
        if !cleaned.is_empty() && !unique.iter().any(|x: &String| x.eq_ignore_ascii_case(&cleaned)) {
            unique.push(cleaned);
        }
        if unique.len() >= 16 {
            break;
        }
    }
    unique.join(", ")
}

fn terms_guidance(terms: &[String]) -> String {
    let joined = joined_terms(terms);
    if joined.is_empty() {
        String::new()
    } else {
        format!(" Preserve exact spelling of: {joined}.")
    }
}

/// Phrases a model uses when it refuses or wraps the answer instead of editing the text.
const REFUSAL_MARKERS: &[&str] = &[
    "nie mogę",
    "nie jestem w stanie",
    "as an ai",
    "i cannot",
    "i can't",
    "i'm sorry",
    "przepraszam, ale",
];

/// Remove code fences, "Oto poprawiony tekst:" preambles and surrounding quotes.
fn strip_model_wrappers(content: &str) -> String {
    let mut text = content.trim();
    if text.starts_with("```") {
        text = text.trim_start_matches("```");
        if let Some(idx) = text.find("```") {
            text = &text[..idx];
        }
        text = text.trim();
        if let Some(rest) = text.strip_prefix("text") {
            text = rest.trim();
        }
    }
    let mut lines: Vec<&str> = text.lines().collect();
    while let Some(first) = lines.first() {
        let lower = first.trim().to_lowercase();
        let is_preamble = first.trim().ends_with(':')
            && (lower.starts_with("oto ")
                || lower.starts_with("here is")
                || lower.starts_with("here's")
                || lower.starts_with("poprawiony tekst")
                || lower.starts_with("cleaned")
                || lower.starts_with("corrected"));
        if is_preamble {
            lines.remove(0);
        } else {
            break;
        }
    }
    clean_model_output(&lines.join("\n"))
}

/// Accept a model rewrite only when it is a faithful cleanup of the transcript.
///
/// Returns `None` when the answer must be discarded (translation, refusal, summary or runaway
/// invention). This is what keeps a small local model from silently answering a Polish
/// dictation in English — the single most damaging failure mode of AI polish.
pub fn sanitize_polished_text(input: &str, output: &str, language: &str) -> Option<String> {
    let cleaned = strip_model_wrappers(output);
    let candidate = cleaned.trim();
    if candidate.is_empty() {
        return None;
    }
    let lower = candidate.to_lowercase();
    if REFUSAL_MARKERS.iter().any(|m| lower.contains(m)) {
        return None;
    }
    let input_chars = input.chars().count().max(1);
    let out_chars = candidate.chars().count();
    // Dropped more than 60% of the content (summary/truncation) …
    if out_chars * 10 < input_chars * 4 {
        return None;
    }
    // … or invented a lot of new text.
    if out_chars > input_chars * 2 + 40 {
        return None;
    }
    if language == "pl" {
        let input_pl = crate::stt::polish_language_score(input);
        let out_pl = crate::stt::polish_language_score(candidate);
        let out_en = crate::stt::english_language_score(candidate);
        if input_pl > 0 && out_pl == 0 && out_en >= 2 {
            return None;
        }
    }
    Some(candidate.to_string())
}

fn clean_model_output(content: &str) -> String {
    let s = content.trim();
    if s.len() >= 2
        && ((s.starts_with('"') && s.ends_with('"')) || (s.starts_with('\'') && s.ends_with('\'')))
    {
        s[1..s.len() - 1].trim().to_string()
    } else {
        s.to_string()
    }
}

pub fn discover_ollama_models(base_url: &str) -> Result<Vec<String>, String> {
    let base = validate_ai_base_url(base_url)?;
    let url = format!("{base}/api/tags");
    let agent = ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(3))
        .build();
    let resp = agent
        .get(&url)
        .set("User-Agent", &user_agent())
        .call()
        .map_err(|e| format!("Nie udało się połączyć z Ollamą ({e})."))?;
    let payload: Value = resp
        .into_json()
        .map_err(|e| format!("Nieprawidłowa odpowiedź JSON z Ollamy: {e}"))?;
    let mut names = Vec::new();
    if let Some(arr) = payload.get("models").and_then(|v| v.as_array()) {
        for item in arr {
            if let Some(name) = item.get("name").and_then(|n| n.as_str()) {
                let n = name.trim();
                if !n.is_empty() && !names.iter().any(|x| x == n) {
                    names.push(n.to_string());
                }
            }
        }
    }
    Ok(names)
}

/// Downloads a missing model through Ollama's own API (`POST /api/pull`).
///
/// Runs with a generous timeout because a 7B model is several gigabytes; the caller starts it on a
/// background thread so the window keeps painting a progress-less but responsive UI.
pub fn pull_ollama_model(base_url: &str, model: &str) -> Result<String, String> {
    let model = model.trim();
    if model.is_empty() {
        return Err("Podaj nazwę modelu do pobrania, np. qwen2.5:7b.".to_string());
    }
    let base = validate_ai_base_url(base_url)?.trim_end_matches('/').to_string();
    let url = format!("{base}/api/pull");
    let body = serde_json::json!({ "model": model, "stream": false });
    let agent = ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(1500))
        .build();
    let resp = agent
        .post(&url)
        .set("Content-Type", "application/json")
        .set("User-Agent", &user_agent())
        .send_string(&body.to_string())
        .map_err(|e| format!("Nie udało się pobrać modelu {model} ({e})."))?;
    // Ollama answers `{"status":"success"}` when the pull finishes; anything else is informational.
    let payload: Value = resp.into_json().unwrap_or(Value::Null);
    let status = payload
        .get("status")
        .and_then(|v| v.as_str())
        .unwrap_or("gotowe");
    Ok(format!("Model {model} pobrany ({status})."))
}

/// Verifies a Groq API key by listing the models it can see. Cheap, read-only, no audio uploaded.
pub fn test_groq_key(api_key: &str) -> Result<String, String> {
    let key = api_key.trim();
    if key.is_empty() {
        return Err("Najpierw wklej klucz Groq API.".to_string());
    }
    let agent = ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(8))
        .build();
    let resp = agent
        .get("https://api.groq.com/openai/v1/models")
        .set("Authorization", &format!("Bearer {key}"))
        .set("User-Agent", &user_agent())
        .call()
        .map_err(|e| match e {
            ureq::Error::Status(401, _) | ureq::Error::Status(403, _) => {
                "Klucz Groq API został odrzucony (401/403).".to_string()
            }
            other => format!("Nie udało się połączyć z Groq: {other}"),
        })?;
    let payload: Value = resp.into_json().unwrap_or(Value::Null);
    let count = payload
        .get("data")
        .and_then(|d| d.as_array())
        .map(|a| a.len())
        .unwrap_or(0);
    Ok(format!("Klucz Groq działa — widocznych modeli: {count}."))
}

pub fn discover_openai_models(base_url: &str, api_key: &str) -> Result<Vec<String>, String> {
    let base = validate_ai_base_url(base_url)?;
    let url = if base.ends_with("/models") {
        base
    } else {
        format!("{base}/models")
    };
    let agent = ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(4))
        .build();
    let mut req = agent.get(&url).set("User-Agent", &user_agent());
    if !api_key.trim().is_empty() {
        req = req.set("Authorization", &format!("Bearer {}", api_key.trim()));
    }
    let resp = req
        .call()
        .map_err(|e| format!("Nie udało się połączyć z serwerem AI ({e})."))?;
    let payload: Value = resp
        .into_json()
        .map_err(|e| format!("Nieprawidłowa odpowiedź JSON z serwera AI: {e}"))?;
    let mut names = Vec::new();
    if let Some(arr) = payload.get("data").and_then(|v| v.as_array()) {
        for item in arr {
            if let Some(id) = item.get("id").and_then(|n| n.as_str()) {
                let n = id.trim();
                if !n.is_empty() && !names.iter().any(|x| x == n) {
                    names.push(n.to_string());
                }
            }
        }
    }
    Ok(names)
}

fn call_chat(
    cfg: &AppConfig,
    system_prompt: &str,
    user_prompt: &str,
    timeout_secs: u64,
) -> Result<String, String> {
    let agent = ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(timeout_secs))
        .build();

    match cfg.ai_provider {
        AiProvider::Groq => {
            let key = cfg.groq_api_key.trim();
            if key.is_empty() {
                return Err("Brak klucza Groq API.".to_string());
            }
            let model = if GROQ_POLISH_MODELS.contains(&cfg.ai_polish_model.as_str()) {
                cfg.ai_polish_model.as_str()
            } else {
                GROQ_DEFAULT_MODEL
            };
            let body = json!({
                "model": model,
                "temperature": 0.0,
                "max_tokens": 1024,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ]
            });
            let resp = agent
                .post(GROQ_CHAT_URL)
                .set("Authorization", &format!("Bearer {key}"))
                .set("User-Agent", &user_agent())
                .send_json(body)
                .map_err(|e| map_ureq_error("Groq AI", e))?;
            let payload: Value = resp
                .into_json()
                .map_err(|e| format!("Błąd odczytu odpowiedzi Groq AI: {e}"))?;
            extract_openai_content(&payload)
        }
        AiProvider::Ollama => {
            let base = validate_ai_base_url(&cfg.ai_base_url)?;
            let model = cfg.ai_custom_model.trim();
            if model.is_empty() {
                return Err("Podaj nazwę modelu Ollama (np. qwen2.5:7b).".to_string());
            }
            let endpoint = format!("{base}/api/chat");
            let body = json!({
                "model": model,
                "stream": false,
                // Keeps the model in RAM between dictations: without it Ollama unloads it after
                // five idle minutes and the next dictation pays the multi-second load again.
                "keep_alive": OLLAMA_KEEP_ALIVE,
                "options": {
                    "temperature": 0.0,
                    "num_predict": 512,
                    "repeat_penalty": 1.05
                },
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ]
            });
            let resp = agent
                .post(&endpoint)
                .set("User-Agent", &user_agent())
                .send_json(body)
                .map_err(|e| map_ureq_error("Ollama", e))?;
            let payload: Value = resp
                .into_json()
                .map_err(|e| format!("Błąd odczytu odpowiedzi Ollama: {e}"))?;
            let text = payload
                .get("message")
                .and_then(|m| m.get("content"))
                .and_then(|c| c.as_str())
                .unwrap_or("");
            Ok(clean_model_output(text))
        }
        AiProvider::OpenaiCompatible => {
            let base = validate_ai_base_url(&cfg.ai_base_url)?;
            let model = cfg.ai_custom_model.trim();
            if model.is_empty() {
                return Err("Podaj nazwę modelu serwera OpenAI-compatible.".to_string());
            }
            let endpoint = if base.ends_with("/chat/completions") {
                base
            } else {
                format!("{base}/chat/completions")
            };
            let body = json!({
                "model": model,
                "temperature": 0.0,
                "max_tokens": 1024,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ]
            });
            let mut req = agent
                .post(&endpoint)
                .set("User-Agent", &user_agent());
            if !cfg.ai_api_key.trim().is_empty() {
                req = req.set("Authorization", &format!("Bearer {}", cfg.ai_api_key.trim()));
            }
            let resp = req
                .send_json(body)
                .map_err(|e| map_ureq_error("Serwer AI", e))?;
            let payload: Value = resp
                .into_json()
                .map_err(|e| format!("Błąd odczytu odpowiedzi serwera AI: {e}"))?;
            extract_openai_content(&payload)
        }
    }
}

fn extract_openai_content(payload: &Value) -> Result<String, String> {
    let text = payload
        .get("choices")
        .and_then(|c| c.as_array())
        .and_then(|a| a.first())
        .and_then(|c| c.get("message"))
        .and_then(|m| m.get("content"))
        .and_then(|s| s.as_str())
        .unwrap_or("");
    Ok(clean_model_output(text))
}

/// Pre-load a local model in the background so the first dictation after launch is not the one
/// that pays for the cold start. Only local providers are warmed (cloud APIs have no cold start),
/// and each provider/model/base-url combination is warmed once per process.
pub fn warm_up_async(cfg: &AppConfig) {
    if !cfg.ai_polish || !is_ai_provider_configured(cfg) {
        return;
    }
    if cfg.ai_provider == AiProvider::Groq {
        return;
    }
    let key = format!(
        "{:?}|{}|{}",
        cfg.ai_provider, cfg.ai_base_url, cfg.ai_custom_model
    );
    static WARMED: OnceLock<Mutex<String>> = OnceLock::new();
    let slot = WARMED.get_or_init(|| Mutex::new(String::new()));
    match slot.lock() {
        Ok(mut current) => {
            if *current == key {
                return;
            }
            *current = key;
        }
        Err(_) => return,
    }
    let cfg = cfg.clone();
    let spawned = std::thread::Builder::new()
        .name("voicetyper-ai-warmup".to_string())
        .spawn(move || {
            let started = Instant::now();
            match call_chat(&cfg, "Odpowiedz jednym słowem: ok", "ok", 60) {
                Ok(_) => crate::logging::log_info(
                    "ai_warmup",
                    &format!("Model AI wczytany w {} ms", started.elapsed().as_millis()),
                ),
                Err(err) => crate::logging::log_warn("ai_warmup", &err),
            }
        });
    if spawned.is_err() {
        crate::logging::log_warn("ai_warmup", "Nie udało się uruchomić wątku wczytywania modelu AI.");
    }
}

fn map_ureq_error(label: &str, err: ureq::Error) -> String {
    match err {
        ureq::Error::Status(401, _) => format!("{label}: odrzucono klucz API (HTTP 401)."),
        ureq::Error::Status(404, _) => format!("{label}: wybrany model lub endpoint nie istnieje (HTTP 404)."),
        ureq::Error::Status(429, _) => format!("{label}: przekroczono limit zapytań (HTTP 429)."),
        ureq::Error::Status(code, _) => format!("{label}: błąd serwera HTTP {code}."),
        ureq::Error::Transport(t) => format!("{label}: brak połączenia ({t})."),
    }
}

/// Build the editor instruction in the language the user dictates in: small local models follow
/// a short prompt in their own language far more reliably than a long English one (which they
/// also tend to answer *in English*).
/// Extra instruction coming from the per-application profile (e.g. „pisz krótko, bez emoji”).
fn profile_guidance(cfg: &AppConfig) -> String {
    let extra = cfg.ai_extra_instruction.trim();
    if extra.is_empty() {
        String::new()
    } else {
        // Keep it short so the instruction cannot dominate the "do not translate" rules.
        let mut text: String = extra.chars().take(240).collect();
        text.push('.');
        format!("\nDODATKOWE WYMAGANIA DLA TEJ APLIKACJI: {text}")
    }
}

fn polish_system_prompt(cfg: &AppConfig, app_category: &str, context_terms: &[String]) -> String {
    if cfg.language == "pl" {
        format!(
            "Jesteś redaktorem polskiego dyktowania. Popraw TYLKO interpunkcję, wielkie litery, \
             zacinanie się i powtórzenia mówcy.\n\
             ZASADY:\n\
             - Pisz WYŁĄCZNIE po polsku; nigdy nie tłumacz na inny język.\n\
             - Nie streszczaj, nie dodawaj komentarzy, nie zmieniaj sensu ani kolejności zdań.\n\
             - Usuń tylko „yyy”, „eee”, powtórzenia i samokorekty mówcy.\n\
             - Zwróć wyłącznie poprawiony tekst — bez cudzysłowów i bez wstępu. {} {}{}\n",
            style_guidance_pl(app_category),
            terms_guidance_pl(context_terms),
            profile_guidance(cfg),
        )
    } else {
        let lang_note = match cfg.language.as_str() {
            "en" => "Keep the exact language of the input (English).",
            _ => "Preserve the input language.",
        };
        format!(
            "You are a precision dictation editor. Clean up the transcript ONLY:\n\
             1. Remove verbal fillers and stutters.\n\
             2. Apply speaker self-corrections.\n\
             3. Fix punctuation and capitalization.\n\
             4. Do NOT translate, summarize, add commentary, or wrap in quotes.\n\
             {lang_note} {}{}{}\nOutput ONLY the cleaned text.",
            style_guidance(app_category),
            terms_guidance(context_terms),
            profile_guidance(cfg),
        )
    }
}

pub fn polish_transcript(
    text: &str,
    cfg: &AppConfig,
    app_category: &str,
    context_terms: &[String],
) -> Result<String, String> {
    let cleaned = text.trim();
    if cleaned.is_empty() {
        return Ok(String::new());
    }
    // A two-word answer gains nothing from a model round-trip but would cost seconds of latency.
    if cleaned.chars().count() < POLISH_MIN_CHARS {
        return Ok(cleaned.to_string());
    }
    let system = polish_system_prompt(cfg, app_category, context_terms);
    let started = Instant::now();
    let out = call_chat(cfg, &system, cleaned, POLISH_TIMEOUT_SECS)?;
    if out.is_empty() {
        return Ok(cleaned.to_string());
    }
    match sanitize_polished_text(cleaned, &out, &cfg.language) {
        Some(polished) => {
            crate::logging::log_info(
                "ai_polish",
                &format!("Korekta AI: {} ms, {} znaków", started.elapsed().as_millis(), cleaned.chars().count()),
            );
            Ok(polished)
        }
        None => {
            crate::logging::log_warn(
                "ai_polish",
                "Odrzucono odpowiedź modelu (tłumaczenie, odmowa lub skrócenie) — wpisano tekst z rozpoznawania mowy.",
            );
            Ok(cleaned.to_string())
        }
    }
}

pub fn rewrite_selection(
    selected_text: &str,
    instruction: &str,
    cfg: &AppConfig,
    app_category: &str,
    context_terms: &[String],
) -> Result<String, String> {
    let source = selected_text.trim();
    let cmd = instruction.trim();
    if source.is_empty() || cmd.is_empty() {
        return Ok(source.to_string());
    }
    let system = format!(
        "You are a fast inline text editing assistant. Apply the user's spoken instruction to the selected text. {}{} Return ONLY the transformed text without explanations or markdown fences.",
        style_guidance(app_category),
        terms_guidance(context_terms),
    );
    let user = format!("Instruction: {cmd}\n\nSelected text:\n{source}");
    let out = call_chat(cfg, &system, &user, REWRITE_TIMEOUT_SECS)?;
    Ok(if out.is_empty() { source.to_string() } else { out })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn per_app_instruction_lands_in_the_prompt() {
        let mut cfg = AppConfig::default();
        assert!(!polish_system_prompt(&cfg, "chat", &[]).contains("DODATKOWE"));
        cfg.ai_extra_instruction = "Pisz krótko, bez emoji".to_string();
        let prompt = polish_system_prompt(&cfg, "chat", &[]);
        assert!(prompt.contains("DODATKOWE WYMAGANIA DLA TEJ APLIKACJI"));
        assert!(prompt.contains("bez emoji"));
        // The "never translate" rule must still be there.
        assert!(prompt.contains("nigdy nie tłumacz"));
        // Very long instructions are truncated instead of dominating the prompt.
        cfg.ai_extra_instruction = "x".repeat(500);
        assert!(polish_system_prompt(&cfg, "chat", &[]).chars().count() < 1400);
    }

    #[test]
    fn validates_local_http_and_remote_https_urls() {
        assert_eq!(
            validate_ai_base_url("http://127.0.0.1:11434/").unwrap(),
            "http://127.0.0.1:11434"
        );
        assert_eq!(
            validate_ai_base_url("http://localhost:1234/v1/").unwrap(),
            "http://localhost:1234/v1"
        );
        assert_eq!(
            validate_ai_base_url("https://openrouter.ai/api/v1").unwrap(),
            "https://openrouter.ai/api/v1"
        );
        assert!(validate_ai_base_url("http://evil.example.com:11434").is_err());
        assert!(validate_ai_base_url("ftp://127.0.0.1:11434").is_err());
    }

    #[test]
    fn polish_prompt_is_language_locked() {
        let mut cfg = AppConfig::default();
        cfg.language = "pl".to_string();
        let prompt = polish_system_prompt(&cfg, "chat", &["VoiceTyper".to_string()]);
        assert!(prompt.contains("nigdy nie tłumacz"));
        assert!(prompt.contains("VoiceTyper"));
        assert!(prompt.contains("czacie"));
    }

    #[test]
    fn rejects_translated_refused_or_summarised_rewrites() {
        let input = "To jest test dyktowania po polsku i powinien zostać po polsku.";
        // Faithful cleanup is accepted.
        assert_eq!(
            sanitize_polished_text(input, "To jest test dyktowania po polsku i powinien zostać po polsku.", "pl").as_deref(),
            Some("To jest test dyktowania po polsku i powinien zostać po polsku.")
        );
        // The model answered in English although the user dictated in Polish.
        assert!(sanitize_polished_text(
            input,
            "This is a dictation test in Polish and it should stay in Polish.",
            "pl"
        )
        .is_none());
        // Refusal.
        assert!(sanitize_polished_text(input, "Przepraszam, ale nie mogę tego zrobić.", "pl").is_none());
        // Summary that dropped most of the content.
        assert!(sanitize_polished_text(input, "Test dyktowania.", "pl").is_none());
        // Wrapers and preambles are stripped instead of rejected.
        assert_eq!(
            sanitize_polished_text(input, "Oto poprawiony tekst:\nTo jest test dyktowania po polsku i powinien zostać po polsku.", "pl").as_deref(),
            Some("To jest test dyktowania po polsku i powinien zostać po polsku.")
        );
    }

    #[test]
    fn short_dictations_skip_the_model() {
        let cfg = AppConfig::default();
        // "tak" has no polishable content and must not cost a model round-trip.
        assert_eq!(polish_transcript("tak", &cfg, "chat", &[]).unwrap(), "tak");
    }

    #[test]
    fn detects_app_categories_including_browser_tabs() {
        assert_eq!(detect_app_category("Slack.exe", ""), "chat");
        assert_eq!(detect_app_category("OUTLOOK.EXE", ""), "email");
        assert_eq!(detect_app_category("Code.exe", ""), "code");
        assert_eq!(detect_app_category("chrome.exe", "Skrzynka - Gmail"), "email");
        assert_eq!(detect_app_category("msedge.exe", "#dev | Discord"), "chat");
        assert_eq!(detect_app_category("notepad.exe", "Bez tytułu"), "default");
    }

    #[test]
    fn checks_provider_configuration_requirements() {
        let mut cfg = AppConfig::default();
        assert!(!is_ai_provider_configured(&cfg));
        cfg.groq_api_key = "gsk_123".to_string();
        assert!(is_ai_provider_configured(&cfg));

        cfg.ai_provider = AiProvider::Ollama;
        cfg.ai_custom_model = "qwen2.5:7b".to_string();
        assert!(is_ai_provider_configured(&cfg));
        cfg.ai_custom_model.clear();
        assert!(!is_ai_provider_configured(&cfg));
    }
}
