"""Polish/English dictation cleanup and context-aware spoken punctuation."""
from __future__ import annotations

from difflib import SequenceMatcher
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
_TERMINAL_ABBREVIATIONS = _NON_TERMINAL_ABBREVIATIONS | {"itp", "itd", "etc"}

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

# Unambiguous spoken hesitation fillers (never strips single Polish letters like 'i', 'w', 'z', 'a', 'o', 'u').
_FILLER_RE = re.compile(
    r"(?<!\w)(?:y{2,}|e{2,}|h+m{2,}|m{3,}|u+h+m*|e+h+m*)(?!\w)\s*,?",
    re.I,
)
_STUTTER_RE = re.compile(
    r"(?<!\w)([A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż]{1,12})\s+\1(?!\w)",
    re.I,
)
_ALLOWED_REDUPLICATIONS = {
    "ha", "he", "hi", "ho", "bla", "puk", "tu", "no", "oj", "pa",
    "bardzo", "bye", "very", "that", "had", "so",
}

# Question detection for Polish and English utterances lacking terminal punctuation.
_PL_STRONG_QUESTION = re.compile(
    r"^(?:czy|dlaczego|czemu|dokąd|skąd|czyj|czyja|czyje|czyich|czyim)\b",
    re.I,
)
_PL_CONDITIONAL_QUESTION = re.compile(
    r"^(?:kiedy|gdzie|ile|ilu|który|która|które|którzy|których|którym|kogo|komu|czego|kim|czym|kto)\b",
    re.I,
)
_PL_PHRASE_QUESTION = re.compile(
    r"^(?:"
    r"co\s+(?:robisz|robicie|myślisz|sądzisz|słychać|tam|u\s+ciebie|się\s+stało|się\s+dzieje|"
    r"to\s+jest|to\s+znaczy|teraz|dalej|polecasz|wybierasz|proponujesz|mamy|masz|potrzebujesz|kupić|zrobić)|"
    r"jak\s+(?:się\s+masz|leci|idzie|tam|myślisz|sądzisz|uważasz|to\s+działa|to\s+zrobić|"
    r"to\s+wygląda|długo|często|szybko|dużo|daleko|mogę|możemy|można|wygląda|działa)"
    r")\b",
    re.I,
)
_PL_NON_QUESTION_LEAD = re.compile(
    r"^(?:kiedy\s+tylko|gdzie\s+indziej|gdziekolwiek|kiedykolwiek|którykolwiek|"
    r"co\s+więcej|co\s+prawda|co\s+gorsza|co\s+najmniej|co\s+najwyżej|"
    r"jak\s+wiadomo|jak\s+widać|jak\s+tylko|jak\s+zwykle|jak\s+na\s+razie)\b",
    re.I,
)
_EN_QUESTION = re.compile(
    r"^(?:"
    r"(?:can|could|would|should|will|shall|do|does|did|is|are|was|were|have|has|had|am)\s+"
    r"(?:you|we|i|he|she|it|they|there|this|that|anyone|anybody)|"
    r"(?:what|when|where|why|how|who|which|whose)\s+"
    r"(?:is|are|was|were|do|does|did|can|could|would|should|will|have|has|about|else|time|much|many|long|far|often)"
    r")\b",
    re.I,
)

_WORD_TOKEN_RE = re.compile(r"[A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż0-9]{5,}")
_PHONETIC_DIACRITICS = str.maketrans({
    "ą": "a", "ć": "c", "ę": "e", "ł": "l", "ń": "n",
    "ó": "u", "ś": "s", "ź": "z", "ż": "z", "v": "w", "y": "i",
})


def _phonetic_key(word: str) -> str:
    folded = word.casefold().translate(_PHONETIC_DIACRITICS)
    folded = folded.replace("rz", "z").replace("ch", "h").replace("ph", "f").replace("ck", "k").replace("qu", "kw")
    folded = re.sub(r"(.)\1+", r"\1", folded)
    return folded


def strip_spoken_fillers(text: str) -> str:
    """Remove unambiguous Polish/English hesitation sounds and accidental word stutters."""
    cleaned = _FILLER_RE.sub("", text)
    # Remove leading comma left behind if a filler opened the utterance ("Yyy, dobrze" -> "dobrze").
    cleaned = re.sub(r"(^|\n)\s*,\s*", r"\1", cleaned)

    def _dedup(match: re.Match[str]) -> str:
        word = match.group(1)
        if word.casefold() in _ALLOWED_REDUPLICATIONS:
            return match.group(0)
        return word

    cleaned = _STUTTER_RE.sub(_dedup, cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


def _looks_like_question(text: str) -> bool:
    """Return True when the final clause clearly opens as a Polish or English question."""
    segment = re.split(r"[\n.!?]+", text)[-1].strip(" \t\"'„”«»()-")
    if not segment:
        return False
    words = segment.split()
    if len(words) < 2:
        return False
    if _PL_NON_QUESTION_LEAD.match(segment):
        return False
    if _PL_STRONG_QUESTION.match(segment) or _PL_PHRASE_QUESTION.match(segment) or _EN_QUESTION.match(segment):
        return True
    if _PL_CONDITIONAL_QUESTION.match(segment):
        # Avoid turning subordinate declarative clauses ("Kiedy wrócę, zadzwonię") into questions.
        if "," not in segment and len(words) <= 12:
            return True
    return False


def _collapse_repeated_numbers(match):
    token = match.group(1)
    suffix = match.group(0).rstrip()[-1:]
    return token + (suffix if suffix in ".,;!?" else "")


def _preceding_token(chars: list[str], dot_index: int) -> str:
    start = dot_index
    while start > 0 and (chars[start - 1].isalpha() or chars[start - 1] == "."):
        start -= 1
    return "".join(chars[start:dot_index]).casefold()


def clean_transcript(
    text: str,
    code_mode: bool = False,
    *,
    remove_fillers: bool = False,
    auto_question_mark: bool = True,
    chat_style: bool = False,
) -> str:
    """Normalize dictated text without altering ordinary uses mid-sentence.

    Punctuation words are converted when they end a clause (end of input,
    before a line break, or followed by a clear pause marker), avoiding changes
    to phrases such as "kropka leży na stole".
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""
    if remove_fillers and not code_mode:
        text = strip_spoken_fillers(text)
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
    explicit_terminal_period = bool(re.search(r"\b(?:kropka|period)\b\s*$", text, re.I))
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
    # Add or refine terminal punctuation when no explicit period was dictated.
    if text and text[-1].isalnum():
        if auto_question_mark and _looks_like_question(text):
            text += "?"
        elif chat_style and "\n" not in text and len(text.split()) <= 8 and not re.search(r"[.!?]", text):
            pass
        else:
            text += "."
    elif text and text.endswith(".") and not text.endswith("...") and not explicit_terminal_period:
        stem = text[:-1]
        last_token = _preceding_token(list(text), len(text) - 1)
        is_abbrev = last_token in _TERMINAL_ABBREVIATIONS
        if not is_abbrev:
            if auto_question_mark and _looks_like_question(stem):
                text = stem + "?"
            elif chat_style and "\n" not in stem and len(stem.split()) <= 8 and not re.search(r"[.!?]", stem):
                text = stem
    return text


def _apply_fuzzy_dictionary(text: str, targets: list[str]) -> str:
    """Repair near-miss phonetic spellings of single-word user dictionary terms (helpful for Parakeet)."""
    entries: list[tuple[str, str]] = []
    seen_folded: set[str] = set()
    for raw_target in targets:
        target = raw_target.strip()
        if len(target) < 5 or " " in target or not _WORD_TOKEN_RE.fullmatch(target):
            continue
        folded = target.casefold()
        if folded in seen_folded:
            continue
        seen_folded.add(folded)
        entries.append((target, _phonetic_key(target)))
    if not entries:
        return text

    def _replace_word(match: re.Match[str]) -> str:
        token = match.group(0)
        if token.casefold() in seen_folded:
            return token
        token_key = _phonetic_key(token)
        if not token_key:
            return token
        best_target: str | None = None
        best_score = 0.0
        for target, target_key in entries:
            if abs(len(token_key) - len(target_key)) > 2:
                continue
            if token_key[0] != target_key[0]:
                continue
            # Do not truncate Polish inflected/suffixed forms of a base dictionary word (e.g. "komputery" -> "komputer").
            if token.casefold().startswith(target.casefold()) and len(token) > len(target):
                continue
            ratio = SequenceMatcher(None, token_key, target_key).ratio()
            if ratio >= 0.83 and ratio > best_score:
                best_score = ratio
                best_target = target
        if best_target is None:
            return token
        # Preserve deliberate casing in proper nouns/acronyms (e.g. "VoiceTyper", "PySide6", "Supabase");
        # otherwise preserve sentence-initial capitalization from the spoken token.
        if any(ch.isupper() for ch in best_target):
            return best_target
        if token[0].isupper():
            return best_target[0].upper() + best_target[1:]
        return best_target

    return _WORD_TOKEN_RE.sub(_replace_word, text)


def apply_customizations(
    text: str,
    dictionary: dict | None = None,
    replacements: dict | None = None,
    *,
    fuzzy: bool = False,
) -> str:
    """Apply user's phrase corrections and spoken text macros, longest first."""
    for mapping in (dictionary or {}, replacements or {}):
        pairs = sorted(
            ((str(source).strip(), str(target)) for source, target in mapping.items() if str(source).strip()),
            key=lambda item: len(item[0]), reverse=True,
        )
        for source, target in pairs:
            pattern = re.compile(r"(?<!\w)" + re.escape(source) + r"(?!\w)", re.IGNORECASE)
            text = pattern.sub(lambda _match, value=target: value, text)
    if fuzzy and dictionary:
        text = _apply_fuzzy_dictionary(text, [str(val) for val in dictionary.values() if str(val).strip()])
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
