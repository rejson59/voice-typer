"""Context-aware AI transcript polishing and voice-driven text rewriting via Groq Llama."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_POLISH_MODEL = "llama-3.1-8b-instant"
GROQ_POLISH_MODELS = ("llama-3.1-8b-instant", "llama-3.3-70b-versatile")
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
    content = str(message.get("content") or "").strip()
    # Strip accidental wrapping quotes that small models occasionally emit.
    if len(content) >= 2 and content[0] == content[-1] and content[0] in ('"', "'"):
        content = content[1:-1].strip()
    return content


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
    """Remove filler sounds, false starts, and self-corrections while preserving user intent.

    Example: "spotkajmy się yyy we wtorek, nie czekaj, w środę o 14" -> "Spotkajmy się w środę o 14:00."
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return ""
    lang_note = (
        "Keep the exact language of the input (Polish)."
        if language == "pl"
        else ("Keep the exact language of the input (English)." if language == "en" else "Preserve the input language.")
    )
    system = (
        "You are a precision dictation editor. Clean up the dictated transcript ONLY:\n"
        "1. Remove verbal fillers (yyy, eee, hmm, um, uh) and stutters.\n"
        "2. Apply speaker self-corrections (e.g. 'we wtorek, nie czekaj, w środę' -> 'w środę').\n"
        "3. Fix punctuation, capitalization, and time/number formatting.\n"
        "4. Do NOT translate, summarize, add new facts, or wrap the answer in quotes/commentary.\n"
        f"{lang_note} {_style_guidance(app_category)}{_terms_guidance(context_terms)}\n"
        "Output ONLY the cleaned text."
    )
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
    """Transform ``selected_text`` according to a spoken ``instruction`` (translate, shorten, formalize, etc.)."""
    source = (selected_text or "").strip()
    cmd = (instruction or "").strip()
    if not source or not cmd:
        return source
    system = (
        "You are a fast inline text editing assistant. "
        "Apply the user's spoken editing instruction to the provided selected text. "
        f"{_style_guidance(app_category)}{_terms_guidance(context_terms)} "
        "Return ONLY the transformed text with no explanations, prefixes, or markdown fences."
    )
    user = f"Instruction: {cmd}\n\nSelected text:\n{source}"
    result = _groq_chat(api_key, system, user, timeout=timeout, model=model)
    return result or source
