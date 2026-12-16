"""Spoken editing commands (delete word/sentence, new paragraph, optional send/Enter)."""
from __future__ import annotations

import re
from dataclasses import dataclass

_DELETE_WORD_RE = re.compile(
    r"(?:^|\s)(?:usuń|skasuj|cofnij)\s+ostatnie\s+słowo\b[.!?,;:]?|"
    r"(?:^|\s)delete\s+last\s+word\b[.!?,;:]?",
    re.IGNORECASE,
)
_DELETE_SENTENCE_RE = re.compile(
    r"(?:^|\s)(?:usuń|skasuj|cofnij)\s+ostatnie\s+zdanie\b[.!?,;:]?|"
    r"(?:^|\s)delete\s+last\s+sentence\b[.!?,;:]?",
    re.IGNORECASE,
)
_NEW_PARAGRAPH_RE = re.compile(
    r"(?:^|\s)(?:nowy\s+akapit|new\s+paragraph)\b[.!?,;:]?",
    re.IGNORECASE,
)
_NEW_LINE_RE = re.compile(
    r"(?:^|\s)(?:nowa\s+linia|nowy\s+wiersz|new\s+line)\b[.!?,;:]?",
    re.IGNORECASE,
)
_SEND_TRAILING_RE = re.compile(
    r"(?:^|\s)(?:wyślij\s+wiadomość|wyślij|send\s+message)\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_PURE_DELETE_WORD_RE = re.compile(
    r"^\s*(?:(?:usuń|skasuj|cofnij)\s+ostatnie\s+słowo|delete\s+last\s+word)\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_PURE_DELETE_SENTENCE_RE = re.compile(
    r"^\s*(?:(?:usuń|skasuj|cofnij)\s+ostatnie\s+zdanie|delete\s+last\s+sentence)\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_PURE_NEW_PARAGRAPH_RE = re.compile(
    r"^\s*(?:nowy\s+akapit|new\s+paragraph)\s*[.!?]*\s*$",
    re.IGNORECASE,
)


@dataclass
class VoiceCommandResult:
    """Result of interpreting spoken commands inside a transcript."""

    text: str
    delete_words: int = 0
    delete_sentence: bool = False
    press_enter: bool = False


def _remove_last_word(text: str) -> tuple[str, bool]:
    stripped = text.rstrip()
    if not stripped:
        return "", False
    # Remove trailing punctuation and one word.
    updated = re.sub(r"\s*[^\s]+\s*$", "", stripped)
    return updated, True


def _remove_last_sentence(text: str) -> tuple[str, bool]:
    stripped = text.rstrip()
    if not stripped:
        return "", False
    # Find the end of the previous sentence before the trailing one.
    without_end = stripped.rstrip(".!?")
    matches = list(re.finditer(r"[.!?]\s+|\n+", without_end))
    if not matches:
        return "", True
    cut = matches[-1].end()
    return stripped[:cut].rstrip(" "), True


def apply_voice_commands(
    text: str,
    *,
    enabled: bool = True,
    allow_send: bool = False,
) -> VoiceCommandResult:
    """Interpret Polish and English editing commands cleanly without breaking ordinary prose."""
    if not enabled or not text or not text.strip():
        return VoiceCommandResult(text=text)

    if _PURE_DELETE_WORD_RE.match(text):
        return VoiceCommandResult(text="", delete_words=1)
    if _PURE_DELETE_SENTENCE_RE.match(text):
        return VoiceCommandResult(text="", delete_sentence=True)
    if _PURE_NEW_PARAGRAPH_RE.match(text):
        return VoiceCommandResult(text="\n\n")

    press_enter = False
    working = text
    if allow_send and _SEND_TRAILING_RE.search(working):
        working = _SEND_TRAILING_RE.sub("", working).rstrip()
        press_enter = True

    # Process inline commands left-to-right so "ala ma kota usuń ostatnie słowo psa" -> "ala ma psa".
    token_re = re.compile(
        r"(?P<del_sent>(?:^|\s)(?:(?:usuń|skasuj|cofnij)\s+ostatnie\s+zdanie|delete\s+last\s+sentence)\b[.!?,;:]?)|"
        r"(?P<del_word>(?:^|\s)(?:(?:usuń|skasuj|cofnij)\s+ostatnie\s+słowo|delete\s+last\s+word)\b[.!?,;:]?)|"
        r"(?P<para>(?:^|\s)(?:nowy\s+akapit|new\s+paragraph)\b[.!?,;:]?)|"
        r"(?P<line>(?:^|\s)(?:nowa\s+linia|nowy\s+wiersz|new\s+line)\b[.!?,;:]?)",
        re.IGNORECASE,
    )

    out = ""
    cursor = 0
    external_delete_words = 0
    external_delete_sentence = False

    for match in token_re.finditer(working):
        chunk = working[cursor : match.start()]
        if chunk:
            if out and not out.endswith((" ", "\n")) and not chunk.startswith((" ", "\n", ".", ",", "!", "?")):
                out += " " + chunk.lstrip()
            else:
                out += chunk
        if match.group("del_sent"):
            new_out, removed = _remove_last_sentence(out)
            if removed:
                out = new_out
            else:
                external_delete_sentence = True
        elif match.group("del_word"):
            new_out, removed = _remove_last_word(out)
            if removed:
                out = new_out
            else:
                external_delete_words += 1
        elif match.group("para"):
            out = out.rstrip(" ") + "\n\n"
        elif match.group("line"):
            out = out.rstrip(" ") + "\n"
        cursor = match.end()

    tail = working[cursor:]
    if tail:
        if out and not out.endswith((" ", "\n")) and not tail.startswith((" ", "\n", ".", ",", "!", "?")):
            out += " " + tail.lstrip()
        else:
            out += tail.lstrip(" ") if out.endswith("\n") else tail

    # Clean double spaces created around inline deletions while keeping intentional newlines.
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"[ \t]+\n", "\n", out)
    out = re.sub(r"\n[ \t]+", "\n", out)
    if out != "\n\n" and out != "\n":
        out = out.strip(" ")

    return VoiceCommandResult(
        text=out,
        delete_words=external_delete_words,
        delete_sentence=external_delete_sentence,
        press_enter=press_enter,
    )
