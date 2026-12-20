"""Voice-triggered multi-line text snippets with dynamic template variables."""
from __future__ import annotations

import datetime as _dt
import re
from typing import Callable

SAMPLE_SNIPPETS: dict[str, str] = {
    "podpis formalny": "Z poważaniem,\n[Twoje imię i nazwisko]",
    "podpis krótki": "Pozdrawiam serdecznie,\n[Twoje imię]",
    "dzisiejsza data": "{data_pl}",
    "notatka ze spotkania": "# Spotkanie ({data_pl}, {godzina})\n\n- Ustalenia:\n- Kolejne kroki:\n",
}

_PUNCT_EDGE_RE = re.compile(r"^[\s.,!?;:\-–—\"'„”()]+|[\s.,!?;:\-–—\"'„”()]+$")
_WS_RE = re.compile(r"\s+")
_PREFIX_RE = re.compile(
    r"^(?:wstaw|szablon|snippet|insert)\s+(?:szablon\s+|snippet\s+)?",
    re.IGNORECASE,
)


def normalize_trigger(text: str) -> str:
    """Normalize a spoken trigger phrase for punctuation- and case-insensitive matching."""
    cleaned = _PUNCT_EDGE_RE.sub("", (text or "").strip())
    return _WS_RE.sub(" ", cleaned).casefold()


def sanitize_snippets(raw: object) -> dict[str, str]:
    """Validate and clean persisted trigger -> multi-line template pairs."""
    if not isinstance(raw, dict):
        return {}
    result: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        trigger = _WS_RE.sub(" ", key.strip())
        template = value.replace("\r\n", "\n")
        if trigger and template.strip():
            result[trigger] = template
    return result


def expand_template(
    template: str,
    *,
    now: _dt.datetime | None = None,
    clipboard_reader: Callable[[], str] | None = None,
) -> str:
    """Expand dynamic placeholders ({data}, {data_pl}, {godzina}, {rok}, {schowek})."""
    if not template or "{" not in template:
        return template
    current = now or _dt.datetime.now()
    replacements = {
        "{data}": current.strftime("%Y-%m-%d"),
        "{date}": current.strftime("%Y-%m-%d"),
        "{data_pl}": current.strftime("%d.%m.%Y"),
        "{godzina}": current.strftime("%H:%M"),
        "{time}": current.strftime("%H:%M"),
        "{rok}": current.strftime("%Y"),
        "{year}": current.strftime("%Y"),
    }
    output = template
    for token, value in replacements.items():
        if token in output:
            output = output.replace(token, value)

    if "{schowek}" in output or "{clipboard}" in output:
        clip = ""
        if callable(clipboard_reader):
            try:
                clip = str(clipboard_reader() or "")
            except Exception:
                clip = ""
        output = output.replace("{schowek}", clip).replace("{clipboard}", clip)
    return output


def apply_voice_snippets(
    text: str,
    snippets: dict[str, str] | None,
    *,
    now: _dt.datetime | None = None,
    clipboard_reader: Callable[[], str] | None = None,
) -> tuple[str, bool]:
    """Match a spoken utterance against configured snippets and return ``(result, matched)``.

    Matches when the full utterance equals a trigger (ignoring case and trailing punctuation)
    or uses an explicit prefix such as ``wstaw <trigger>`` / ``szablon <trigger>`` / ``insert <trigger>``.
    """
    cleaned_map = sanitize_snippets(snippets)
    if not text or not cleaned_map:
        return text, False

    lookup = {normalize_trigger(k): v for k, v in cleaned_map.items()}
    norm = normalize_trigger(text)
    if not norm:
        return text, False

    template = lookup.get(norm)
    if template is None:
        stripped = _PREFIX_RE.sub("", norm).strip()
        if stripped and stripped != norm:
            template = lookup.get(stripped)
    if template is None:
        return text, False

    return expand_template(template, now=now, clipboard_reader=clipboard_reader), True
