"""Polish/English dictation cleanup and context-aware spoken punctuation."""
from __future__ import annotations

import re

# Command substitutions are only made at word boundaries; punctuation names are
# treated as commands at the end of a phrase or before a pause/newline.
_COMMANDS = [
    (re.compile(r"\bnowy akapit\b", re.I), "\n\n"),
    (re.compile(r"\bnowa linia\b", re.I), "\n"),
    (re.compile(r"\bnew paragraph\b", re.I), "\n\n"),
    (re.compile(r"\bnew line\b", re.I), "\n"),
]
_TIME_FRAGMENT = re.compile(
    r"(?<!\d)([01]?\d|2[0-3])\s*[.,]\s*([0-5]\d)(?!\d)"
    r"(?=\s*(?:[A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż]|[,!?;:]|$))"
    r"(?!\s*(?:m|cm|mm|km|kg|g|mg|l|ml|zł|gr|szt)\b)", re.I,
)
_DECIMAL_SPACING = re.compile(r"(?<=\d)([,.])\s+(?=\d)")
_ITP_VARIANT = re.compile(
    r"(?<!\w)(?:I[\s,.-]+T[\s,.-]+P|I[\s,.-]+TE[\s,.-]+PE)\.?(?!\w)", re.I,
)
_ITP_CUE = re.compile(r"(?P<cue>(?:\d+\s+)?litery|skrót)\s+ITP\b\.?(?!\w)", re.I)
_ITP_SPLIT_CUE = re.compile(r"(?P<cue>(?:\d+\s+)?litery)[.!?]\s+ITP\b\.?(?!\w)", re.I)
_REPEATED_NUMBER_RUN = re.compile(r"(?<!\w)(\d{1,4})(?:(?:[.,]\s*|\s+)\1(?:[.,])?){3,}(?!\w)")

_PUNCTUATION = [
    (re.compile(r"\bkropka\b", re.I), "."),
    (re.compile(r"\bprzecinek\b", re.I), ","),
    (re.compile(r"\bznak zapytania\b", re.I), "?"),
    (re.compile(r"\bwykrzyknik\b", re.I), "!"),
    (re.compile(r"\bdwukropek\b", re.I), ":"),
    (re.compile(r"\bperiod\b", re.I), "."),
    (re.compile(r"\bcomma\b", re.I), ","),
    (re.compile(r"\bquestion mark\b", re.I), "?"),
    (re.compile(r"\bexclamation mark\b", re.I), "!"),
    (re.compile(r"\bcolon\b", re.I), ":"),
]


def _collapse_repeated_numbers(match):
    token = match.group(1)
    suffix = match.group(0).rstrip()[-1:]
    return token + (suffix if suffix in ".,;!?" else "")


def clean_transcript(text: str, code_mode: bool = False) -> str:
    """Normalize dictated text without altering ordinary uses mid-sentence.

    Punctuation words are converted when they end a clause (end of input,
    before a line break, or followed by a clear pause marker), avoiding changes
    to phrases such as "kropka leży na stole".
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""
    for pattern, replacement in _COMMANDS:
        text = pattern.sub(replacement, text)

    if not code_mode:
        # Whisper may separate spoken numeric groups with spaces or use a dot
        # between hour and minute. Repair only clear time/decimal patterns.
        text = _TIME_FRAGMENT.sub(r"\1:\2", text)
        text = _DECIMAL_SPACING.sub(r"\1", text)
        text = _REPEATED_NUMBER_RUN.sub(_collapse_repeated_numbers, text)
        text = _ITP_VARIANT.sub("itp.", text)
        text = _ITP_CUE.sub(lambda match: f"{match.group('cue').lower()} itp.", text)
        text = _ITP_SPLIT_CUE.sub(lambda match: f"{match.group('cue').lower()} itp.", text)

    # Spoken punctuation is a command at the end of a sentence or before an
    # explicit line break; leave it intact in normal running prose.
    for pattern, replacement in _PUNCTUATION:
        text = pattern.sub(lambda m: replacement if _is_command_position(text, m.end(), replacement) else m.group(0), text)

    # Repair spaces around punctuation and normalize whitespace per line.
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\s+([,.:;!?])", r"\1", text)
    def _space_after_punctuation(match):
        mark = match.group(1)
        index = match.start()
        if mark in {":", ","} and index > 0 and index + 1 < len(text) and text[index - 1].isdigit() and text[index + 1].isdigit():
            return mark
        return mark + " "

    text = re.sub(r"([,;:!?])(?=\S)", _space_after_punctuation, text)
    text = re.sub(r"\.(?=\S)", ". ", text)
    text = re.sub(r" {2,}", " ", text)
    text = re.sub(r" *\n *", "\n", text).strip()
    if not text:
        return ""
    if code_mode:
        return text

    # Capitalize the first letter, plus letters following sentence punctuation.
    chars = list(text)
    capitalize_next = True
    for i, char in enumerate(chars):
        if capitalize_next:
            if char.isalpha():
                chars[i] = char.upper()
            if char.isalnum():
                capitalize_next = False
        if char in ".!?\n":
            capitalize_next = True
    text = "".join(chars)
    # Add natural terminal punctuation only when the utterance has no explicit
    # terminal mark and doesn't finish with a colon or a line break.
    if text and text[-1].isalnum():
        text += "."
    return text


def apply_customizations(text: str, dictionary: dict | None = None, replacements: dict | None = None) -> str:
    """Apply user's phrase corrections and spoken text macros, longest first."""
    for mapping in (dictionary or {}, replacements or {}):
        pairs = sorted(
            ((str(source).strip(), str(target)) for source, target in mapping.items() if str(source).strip()),
            key=lambda item: len(item[0]), reverse=True,
        )
        for source, target in pairs:
            pattern = re.compile(r"(?<!\w)" + re.escape(source) + r"(?!\w)", re.IGNORECASE)
            text = pattern.sub(lambda _match, value=target: value, text)
    return text


def apply_format(text: str, mode: str = "plain") -> str:
    if mode == "bullets":
        return "\n".join(("• " + line if line.strip() else line) for line in text.splitlines())
    return text


def _is_command_position(text: str, end: int, replacement: str) -> bool:
    remainder = text[end:].lstrip()
    if not remainder or remainder.startswith("\n"):
        return True
    if replacement == ",":
        next_word = re.match(r"[\wąćęłńóśźż]+", remainder, re.IGNORECASE)
        return bool(next_word and next_word.group(0).casefold() in {"i", "oraz", "ale", "lecz", "a", "więc"})
    return False
