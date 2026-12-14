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
_MEASUREMENT_UNITS = r"(?:m|cm|mm|km|kg|g|mg|l|ml|zł|gr|szt|pln|eur|usd|gbp)\b|%|°"
_TIME_CUES = (
    r"o|przed|po|od|do|na|około|ok\.|godz\.|godzina|godzinie|rano|wieczorem|"
    r"dzisiaj|jutro|wczoraj|poniedziałek|wtorek|środ[aę]|czwartek|piątek|"
    r"sobot[aę]|niedziel[aę]|at|before|after|around|until|by|from"
)
_TIME_WITH_CUE = re.compile(
    rf"(?P<cue>\b(?:{_TIME_CUES})\s+)"
    r"(?<!\d)(?P<hour>[01]?\d|2[0-3])\s*[.,]\s*(?P<minute>[0-5]\d)(?!\d)"
    r"(?=\s*(?:[A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż]|[,!?;:]|$))"
    rf"(?!\s*(?:{_MEASUREMENT_UNITS}))",
    re.I,
)
# Whisper frequently splits dictated times as "8. 45" (dot + whitespace), whereas
# real decimals/versions use tight punctuation ("3.11", "19,59").
_TIME_SPLIT_DOT = re.compile(
    r"(?<!\d)(?P<hour>[01]?\d|2[0-3])\.\s+(?P<minute>[0-5]\d)(?!\d)"
    r"(?=\s*(?:[A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż]|[,!?;:]|$))"
    rf"(?!\s*(?:{_MEASUREMENT_UNITS}))",
    re.I,
)
_DECIMAL_SPACING = re.compile(r"(?<=\d)([,.])\s+(?=\d)")
_ITP_VARIANT = re.compile(
    r"(?<!\w)(?:I[\s,.-]+T[\s,.-]+P|I[\s,.-]+TE[\s,.-]+PE)\.?(?!\w)", re.I,
)
_ITP_CUE = re.compile(r"(?P<cue>(?:\d+\s+)?litery|skrót)\s+ITP\b\.?(?!\w)", re.I)
_ITP_SPLIT_CUE = re.compile(r"(?P<cue>(?:\d+\s+)?litery)[.!?]\s+ITP\b\.?(?!\w)", re.I)
_REPEATED_NUMBER_RUN = re.compile(r"(?<!\w)(\d{1,4})(?:(?:[.,]\s*|\s+)\1(?:[.,])?){3,}(?!\w)")
_NON_TERMINAL_ABBREVIATIONS = {
    "np", "tzn", "tj", "m.in", "ul", "al", "os", "pl", "nr", "godz",
    "ok", "min", "max", "tys", "mln", "mld", "art", "ust", "pkt", "poz",
    "dr", "prof", "mgr", "inż", "e.g", "i.e", "vs",
}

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


def _preceding_token(chars: list[str], dot_index: int) -> str:
    start = dot_index
    while start > 0 and (chars[start - 1].isalpha() or chars[start - 1] == "."):
        start -= 1
    return "".join(chars[start:dot_index]).casefold()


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
        text = _TIME_WITH_CUE.sub(r"\g<cue>\g<hour>:\g<minute>", text)
        text = _TIME_SPLIT_DOT.sub(r"\g<hour>:\g<minute>", text)
        text = _DECIMAL_SPACING.sub(r"\1", text)
        text = _REPEATED_NUMBER_RUN.sub(_collapse_repeated_numbers, text)
        text = _ITP_VARIANT.sub("itp.", text)
        text = _ITP_CUE.sub(lambda match: f"{match.group('cue').lower()} itp.", text)
        text = _ITP_SPLIT_CUE.sub(lambda match: f"{match.group('cue').lower()} itp.", text)

    # Spoken punctuation is a command at the end of a sentence or before an
    # explicit line break; leave it intact in normal running prose.
    for pattern, replacement in _PUNCTUATION:
        current = text

        def _replace_punctuation(match, source=current, mark=replacement):
            return mark if _is_command_position(source, match.end(), mark) else match.group(0)

        text = pattern.sub(_replace_punctuation, current)

    # Repair horizontal spacing around punctuation while preserving line breaks.
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"[ \t]+([,.:;!?])", r"\1", text)

    if not code_mode:
        def _space_after_punctuation(match):
            mark = match.group(1)
            index = match.start()
            if mark == ":" and text[index:index + 3] == "://":
                return mark
            if (
                mark in {":", ","}
                and index > 0
                and index + 1 < len(text)
                and text[index - 1].isdigit()
                and text[index + 1].isdigit()
            ):
                return mark
            return mark + " "

        text = re.sub(r"([,;:!?])(?=[^\s,.:;!?)\]}\"'»”/])", _space_after_punctuation, text)
        # Only insert a missing space after a sentence-ending dot before an uppercase
        # letter; keep decimals (3.14), filenames (main.py), domains (github.com),
        # ellipses (...), and initialisms (U.S.) intact.
        text = re.sub(r"(?<![A-ZĄĆĘŁŃÓŚŹŻ.])\.(?=[A-ZĄĆĘŁŃÓŚŹŻ])", ". ", text)

    text = re.sub(r" {2,}", " ", text)
    text = re.sub(r" *\n *", "\n", text).strip()
    if not text:
        return ""
    if code_mode:
        return text

    # Capitalize the first letter, plus letters following true sentence boundaries.
    chars = list(text)
    capitalize_next = True
    for i, char in enumerate(chars):
        if capitalize_next:
            if char.isalpha():
                chars[i] = char.upper()
            if char.isalnum():
                capitalize_next = False
        if char == "\n":
            capitalize_next = True
        elif char in "!?":
            if i + 1 >= len(chars) or chars[i + 1].isspace():
                capitalize_next = True
        elif char == ".":
            followed_by_space = i + 1 >= len(chars) or chars[i + 1].isspace()
            is_ellipsis = i > 0 and chars[i - 1] == "."
            if followed_by_space and not is_ellipsis:
                if _preceding_token(chars, i) not in _NON_TERMINAL_ABBREVIATIONS:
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
