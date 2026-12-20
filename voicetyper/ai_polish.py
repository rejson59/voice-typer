"""Context-aware AI transcript polishing and voice-driven text rewriting (Groq, Ollama, OpenAI-compatible)."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_POLISH_MODEL = "llama-3.1-8b-instant"
GROQ_POLISH_MODELS = ("llama-3.1-8b-instant", "llama-3.3-70b-versatile")
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_OPENAI_COMPAT_URL = "http://127.0.0.1:1234/v1"
VALID_AI_PROVIDERS = ("groq", "ollama", "openai_compatible")
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
USER_AGENT = "VoiceTyper"

_BROWSER_PROCESSES = frozenset({
    "chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", "chromium", "waterfox",
})

_BROWSER_TITLE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("email", (
        "gmail", "outlook", "proton mail", "protonmail", "fastmail",
        "roundcube", "poczta", "mail.google", "webmail",
    )),
    ("chat", (
        "slack", "discord", "microsoft teams", "messenger", "whatsapp",
        "telegram", "google chat", "signal", "element", "mattermost",
    )),
    ("code", (
        "github", "gitlab", "bitbucket", "stack overflow", "stackoverflow",
        "codesandbox", "replit", "vscode", "visual studio", "supabase",
        "vercel", "jira", "linear", "terminal",
    )),
    ("document", (
        "google docs", "dokumenty google", "notion", "confluence",
        "coda", "overleaf", "dropbox paper", "word online", "onenote",
    )),
)

_APP_CATEGORIES: dict[str, tuple[str, ...]] = {
    "chat": (
        "slack", "discord", "teams", "ms-teams", "whatsapp", "telegram",
        "messenger", "signal", "element", "skype", "viber",
    ),
    "email": ("outlook", "olk", "thunderbird", "mailspring", "hxmail"),
    "code": (
        "code", "cursor", "windsurf", "pycharm", "idea64", "webstorm", "rider64",
        "clion64", "goland64", "windowsterminal", "wt", "powershell", "pwsh",
        "cmd", "devenv", "sublime_text", "notepad++", "zed",
    ),
    "document": ("winword", "soffice", "notion", "obsidian", "onenote", "typora"),
}


def detect_app_category(process_name: str, window_title: str = "") -> str:
    """Classify the active executable (and browser tab title) into chat/email/code/document/default."""
    stem = (process_name or "").strip().casefold()
    if stem.endswith(".exe"):
        stem = stem[:-4]
    if not stem:
        return "default"
    if stem in _BROWSER_PROCESSES:
        title = (window_title or "").strip().casefold()
        if title:
            for category, cues in _BROWSER_TITLE_RULES:
                if any(cue in title for cue in cues):
                    return category
        return "default"
    for category, names in _APP_CATEGORIES.items():
        if stem in names or any(stem.startswith(prefix) for prefix in names if len(prefix) >= 4):
            return category
    return "default"


def ai_urlopen(request, timeout: float = 5.0):
    return urllib.request.urlopen(request, timeout=timeout)


def is_local_host(hostname: str | None) -> bool:
    return (hostname or "").strip().lower() in _LOCAL_HOSTS


def validate_ai_base_url(url: str) -> str:
    """Validate an AI server URL: remote endpoints must use HTTPS; localhost may use HTTP."""
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        raise ValueError("Podaj adres URL serwera AI (np. http://127.0.0.1:11434 dla Ollamy).")
    parsed = urllib.parse.urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("Nieprawidłowy adres URL serwera AI.")
    if scheme == "https":
        return cleaned
    if scheme == "http" and is_local_host(host):
        return cleaned
    raise ValueError("Zdalne serwery AI muszą korzystać z HTTPS (HTTP jest dozwolone wyłącznie dla localhost / 127.0.0.1).")


def sanitize_ai_base_url(url: object, fallback: str = DEFAULT_OLLAMA_URL) -> str:
    if not isinstance(url, str) or not url.strip():
        return fallback
    try:
        return validate_ai_base_url(url)
    except ValueError:
        return fallback


def is_ai_provider_configured(settings: dict[str, Any]) -> bool:
    """Return True when the active AI provider has everything required to execute requests."""
    provider = str(settings.get("ai_provider", "groq") or "groq").strip().lower()
    if provider == "ollama":
        try:
            validate_ai_base_url(str(settings.get("ai_base_url") or DEFAULT_OLLAMA_URL))
        except ValueError:
            return False
        return bool(str(settings.get("ai_custom_model") or "").strip())
    if provider == "openai_compatible":
        try:
            base = validate_ai_base_url(str(settings.get("ai_base_url") or DEFAULT_OPENAI_COMPAT_URL))
        except ValueError:
            return False
        parsed = urllib.parse.urlparse(base)
        has_model = bool(str(settings.get("ai_custom_model") or "").strip())
        if not has_model:
            return False
        if is_local_host(parsed.hostname):
            return True
        return bool(str(settings.get("ai_api_key") or "").strip())
    return bool(str(settings.get("groq_api_key") or "").strip())


def ai_provider_missing_hint(settings: dict[str, Any]) -> str:
    provider = str(settings.get("ai_provider", "groq") or "groq").strip().lower()
    if provider == "ollama":
        return "Skonfiguruj lokalny serwer Ollama i nazwę modelu (np. qwen2.5:7b) w Ustawieniach → Mowa i AI."
    if provider == "openai_compatible":
        return "Skonfiguruj adres serwera OpenAI-compatible, model (i klucz dla zdalnego hosta) w Ustawieniach → Mowa i AI."
    return "Edycja AI wymaga klucza Groq API lub przełączenia dostawcy na lokalną Ollamę w Ustawieniach → Mowa i AI."


def _resolve_polish_model(model: str | None) -> str:
    candidate = (model or "").strip()
    return candidate if candidate in GROQ_POLISH_MODELS else GROQ_POLISH_MODEL


def _terms_guidance(context_terms: list[str] | None) -> str:
    terms: list[str] = []
    seen: set[str] = set()
    for item in context_terms or []:
        cleaned = " ".join(str(item).split())
        folded = cleaned.casefold()
        if cleaned and folded not in seen:
            terms.append(cleaned)
            seen.add(folded)
        if len(terms) >= 16:
            break
    if not terms:
        return ""
    return f" Preserve exact spelling of these user terms when they appear: {', '.join(terms)}."


def _clean_model_output(content: str) -> str:
    cleaned = (content or "").strip()
    # Strip accidental wrapping quotes that small models occasionally emit.
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    return cleaned


def _groq_chat(
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    timeout: float = 5.0,
    model: str | None = None,
) -> str:
    key = (api_key or "").strip()
    if not key:
        raise ValueError("Brak klucza Groq API. Wklej bezpłatny klucz w Ustawieniach → Model mowy.")
    parsed = urllib.parse.urlparse(GROQ_CHAT_URL)
    if parsed.scheme != "https" or parsed.hostname != "api.groq.com":
        raise ValueError("Nieprawidłowy adres usługi Groq.")

    body = json.dumps(
        {
            "model": _resolve_polish_model(model),
            "temperature": 0.0,
            "max_tokens": 1024,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        GROQ_CHAT_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with ai_urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise RuntimeError("Nieprawidłowy klucz Groq API (HTTP 401).") from exc
        if exc.code == 429:
            raise RuntimeError("Przekroczono chwilowy limit zapytań Groq API (HTTP 429).") from exc
        raise RuntimeError(f"Błąd Groq AI (HTTP {exc.code}).") from exc

    choices = payload.get("choices") if isinstance(payload, dict) else None
    if not choices or not isinstance(choices[0], dict):
        return ""
    message = choices[0].get("message") or {}
    return _clean_model_output(str(message.get("content") or ""))


def _ollama_chat(
    base_url: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout: float = 15.0,
) -> str:
    endpoint = validate_ai_base_url(base_url) + "/api/chat"
    chosen_model = (model or "").strip()
    if not chosen_model:
        raise ValueError("Wybierz lub wpisz nazwę lokalnego modelu Ollama (np. qwen2.5:7b).")
    body = json.dumps(
        {
            "model": chosen_model,
            "stream": False,
            "options": {"temperature": 0.0},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with ai_urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise RuntimeError(f"Model Ollama „{chosen_model}” nie jest zainstalowany (HTTP 404). Uruchom: ollama pull {chosen_model}") from exc
        raise RuntimeError(f"Błąd serwera Ollama (HTTP {exc.code}).") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("Nie udało się połączyć z lokalną Ollamą. Upewnij się, że Ollama jest uruchomiona.") from exc

    message = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(message, dict):
        return ""
    return _clean_model_output(str(message.get("content") or ""))


def _openai_compatible_chat(
    base_url: str,
    model: str,
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    timeout: float = 12.0,
) -> str:
    base = validate_ai_base_url(base_url)
    endpoint = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    chosen_model = (model or "").strip()
    if not chosen_model:
        raise ValueError("Podaj nazwę modelu dla serwera OpenAI-compatible.")
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    token = (api_key or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    elif not is_local_host(urllib.parse.urlparse(base).hostname):
        raise ValueError("Zdalny serwer OpenAI-compatible wymaga klucza API.")

    body = json.dumps(
        {
            "model": chosen_model,
            "temperature": 0.0,
            "max_tokens": 1024,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
    ).encode("utf-8")
    request = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    try:
        with ai_urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise RuntimeError("Odrzucono klucz API serwera AI (HTTP 401).") from exc
        if exc.code == 429:
            raise RuntimeError("Przekroczono limit zapytań serwera AI (HTTP 429).") from exc
        raise RuntimeError(f"Błąd serwera AI (HTTP {exc.code}).") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("Nie udało się połączyć z serwerem AI. Sprawdź adres URL.") from exc

    choices = payload.get("choices") if isinstance(payload, dict) else None
    if not choices or not isinstance(choices[0], dict):
        return ""
    message = choices[0].get("message") or {}
    return _clean_model_output(str(message.get("content") or ""))


def discover_ollama_models(base_url: str = DEFAULT_OLLAMA_URL, timeout: float = 2.5) -> list[str]:
    """Query a local Ollama daemon for installed model names via ``GET /api/tags``."""
    endpoint = validate_ai_base_url(base_url) + "/api/tags"
    request = urllib.request.Request(endpoint, headers={"User-Agent": USER_AGENT}, method="GET")
    with ai_urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        return []
    names: list[str] = []
    for entry in models:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            name = entry["name"].strip()
            if name and name not in names:
                names.append(name)
    return names


def discover_openai_models(base_url: str = DEFAULT_OPENAI_COMPAT_URL, api_key: str = "", timeout: float = 3.0) -> list[str]:
    """Query an OpenAI-compatible server for available model IDs via ``GET /models``."""
    base = validate_ai_base_url(base_url)
    endpoint = base if base.endswith("/models") else f"{base}/models"
    headers = {"User-Agent": USER_AGENT}
    if (api_key or "").strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    request = urllib.request.Request(endpoint, headers=headers, method="GET")
    with ai_urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    names: list[str] = []
    for entry in items:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            name = entry["id"].strip()
            if name and name not in names:
                names.append(name)
    return names


def _style_guidance(app_category: str) -> str:
    if app_category == "chat":
        return "Context: casual chat message (Slack/Discord/Teams). Keep it natural and concise."
    if app_category == "email":
        return "Context: email message. Use clean sentences, natural paragraph breaks, and proper punctuation."
    if app_category == "code":
        return "Context: code editor or terminal. Preserve technical identifiers, filenames, flags, and casing literally."
    if app_category == "document":
        return "Context: document or note. Use clean prose and clear punctuation."
    return "Context: general desktop text field. Keep natural wording and clean punctuation."


def _build_polish_system_prompt(
    language: str | None,
    app_category: str,
    context_terms: list[str] | None,
) -> str:
    lang_note = (
        "Keep the exact language of the input (Polish)."
        if language == "pl"
        else ("Keep the exact language of the input (English)." if language == "en" else "Preserve the input language.")
    )
    return (
        "You are a precision dictation editor. Clean up the dictated transcript ONLY:\n"
        "1. Remove verbal fillers (yyy, eee, hmm, um, uh) and stutters.\n"
        "2. Apply speaker self-corrections (e.g. 'we wtorek, nie czekaj, w środę' -> 'w środę').\n"
        "3. Fix punctuation, capitalization, and time/number formatting.\n"
        "4. Do NOT translate, summarize, add new facts, or wrap the answer in quotes/commentary.\n"
        f"{lang_note} {_style_guidance(app_category)}{_terms_guidance(context_terms)}\n"
        "Output ONLY the cleaned text."
    )


def _build_rewrite_system_prompt(
    app_category: str,
    context_terms: list[str] | None,
) -> str:
    return (
        "You are a fast inline text editing assistant. "
        "Apply the user's spoken editing instruction to the provided selected text. "
        f"{_style_guidance(app_category)}{_terms_guidance(context_terms)} "
        "Return ONLY the transformed text with no explanations, prefixes, or markdown fences."
    )


def polish_transcript_groq(
    text: str,
    api_key: str,
    *,
    language: str | None = "pl",
    app_category: str = "default",
    model: str | None = None,
    context_terms: list[str] | None = None,
    timeout: float = 4.0,
) -> str:
    """Remove filler sounds, false starts, and self-corrections via Groq Llama."""
    cleaned = (text or "").strip()
    if not cleaned:
        return ""
    system = _build_polish_system_prompt(language, app_category, context_terms)
    result = _groq_chat(api_key, system, cleaned, timeout=timeout, model=model)
    return result or cleaned


def rewrite_selection_groq(
    selected_text: str,
    instruction: str,
    api_key: str,
    *,
    app_category: str = "default",
    model: str | None = None,
    context_terms: list[str] | None = None,
    timeout: float = 8.0,
) -> str:
    """Transform ``selected_text`` according to a spoken ``instruction`` via Groq Llama."""
    source = (selected_text or "").strip()
    cmd = (instruction or "").strip()
    if not source or not cmd:
        return source
    system = _build_rewrite_system_prompt(app_category, context_terms)
    user = f"Instruction: {cmd}\n\nSelected text:\n{source}"
    result = _groq_chat(api_key, system, user, timeout=timeout, model=model)
    return result or source


def polish_transcript(
    text: str,
    settings: dict[str, Any],
    *,
    language: str | None = "pl",
    app_category: str = "default",
    context_terms: list[str] | None = None,
) -> str:
    """Dispatch transcript polishing to Groq Cloud, local Ollama, or an OpenAI-compatible endpoint."""
    cleaned = (text or "").strip()
    if not cleaned:
        return ""
    provider = str(settings.get("ai_provider", "groq") or "groq").strip().lower()
    if provider == "ollama":
        system = _build_polish_system_prompt(language, app_category, context_terms)
        result = _ollama_chat(
            str(settings.get("ai_base_url") or DEFAULT_OLLAMA_URL),
            str(settings.get("ai_custom_model") or ""),
            system,
            cleaned,
        )
        return result or cleaned
    if provider == "openai_compatible":
        system = _build_polish_system_prompt(language, app_category, context_terms)
        result = _openai_compatible_chat(
            str(settings.get("ai_base_url") or DEFAULT_OPENAI_COMPAT_URL),
            str(settings.get("ai_custom_model") or ""),
            str(settings.get("ai_api_key") or ""),
            system,
            cleaned,
        )
        return result or cleaned
    return polish_transcript_groq(
        cleaned,
        str(settings.get("groq_api_key") or ""),
        language=language,
        app_category=app_category,
        model=str(settings.get("ai_polish_model") or GROQ_POLISH_MODEL),
        context_terms=context_terms,
    )


def rewrite_selection(
    selected_text: str,
    instruction: str,
    settings: dict[str, Any],
    *,
    app_category: str = "default",
    context_terms: list[str] | None = None,
) -> str:
    """Dispatch voice-driven selection rewriting to Groq, local Ollama, or OpenAI-compatible endpoint."""
    source = (selected_text or "").strip()
    cmd = (instruction or "").strip()
    if not source or not cmd:
        return source
    provider = str(settings.get("ai_provider", "groq") or "groq").strip().lower()
    if provider == "ollama":
        system = _build_rewrite_system_prompt(app_category, context_terms)
        user = f"Instruction: {cmd}\n\nSelected text:\n{source}"
        result = _ollama_chat(
            str(settings.get("ai_base_url") or DEFAULT_OLLAMA_URL),
            str(settings.get("ai_custom_model") or ""),
            system,
            user,
            timeout=25.0,
        )
        return result or source
    if provider == "openai_compatible":
        system = _build_rewrite_system_prompt(app_category, context_terms)
        user = f"Instruction: {cmd}\n\nSelected text:\n{source}"
        result = _openai_compatible_chat(
            str(settings.get("ai_base_url") or DEFAULT_OPENAI_COMPAT_URL),
            str(settings.get("ai_custom_model") or ""),
            str(settings.get("ai_api_key") or ""),
            system,
            user,
            timeout=20.0,
        )
        return result or source
    return rewrite_selection_groq(
        source,
        cmd,
        str(settings.get("groq_api_key") or ""),
        app_category=app_category,
        model=str(settings.get("ai_polish_model") or GROQ_POLISH_MODEL),
        context_terms=context_terms,
    )
