"""Privacy-preserving local model comparison helpers."""
from __future__ import annotations

import re


def _distance(left, right):
    """Levenshtein distance with linear memory."""
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        current = [i]
        for j, b in enumerate(right, 1):
            current.append(min(
                current[-1] + 1,
                previous[j] + 1,
                previous[j - 1] + (a != b),
            ))
        previous = current
    return previous[-1]


_WER_TOKEN = re.compile(
    r"\d{1,2}:\d{2}|\d+[.,]\d+|\d+(?:\s+\d+)*|[^\W\d_]+",
    re.UNICODE,
)


def _wer_tokens(text: str) -> list[str]:
    tokens = []
    for match in _WER_TOKEN.finditer(text.casefold()):
        token = match.group(0)
        if not token[0].isdigit():
            tokens.append(token)
            continue
        compact = re.sub(r"\s+", "", token)
        if ":" in compact:
            hours, minutes = compact.split(":", 1)
            tokens.append(f"time:{int(hours)}:{int(minutes)}")
        elif "," in compact or "." in compact:
            integer, fraction = re.split(r"[,.]", compact, maxsplit=1)
            fraction = fraction.rstrip("0") or "0"
            tokens.append(f"decimal:{int(integer)}:{fraction}")
        elif " " in token.strip():
            groups = token.split()
            if (len(groups) == 2 and len(groups[0]) <= 2 and len(groups[1]) == 2
                    and int(groups[0]) <= 23 and int(groups[1]) <= 59):
                tokens.append(f"time:{int(groups[0])}:{int(groups[1])}")
            elif len(groups) == 2 and len(groups[0]) <= 2 and int(groups[0]) <= 10:
                tokens.append(f"decimal:{int(groups[0])}:{groups[1].rstrip('0') or '0'}")
            else:
                tokens.append(f"number:{int(compact)}")
        else:
            tokens.append(f"number:{int(compact)}")
    return tokens


def word_error_rate(reference: str, hypothesis: str) -> float:
    """Return WER as a 0..1 fraction, normalizing number formatting and case."""
    ref = _wer_tokens(reference)
    hyp = _wer_tokens(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return _distance(ref, hyp) / len(ref)


def format_benchmark_report(results: list[dict], audio_seconds: float, hardware: str,
                            include_transcripts: bool = False, restore_error: str = "") -> str:
    lines = [
        "VoiceTyper — lokalny test modeli",
        f"Sprzęt: {hardware}",
        f"Długość próbki: {audio_seconds:.1f} s",
        "Audio nie jest zapisywane ani wysyłane.",
        "WER ignoruje interpunkcję, wielkość liter i różne zapisy tej samej liczby.",
        "Dekodowanie: Tiny i Large Turbo używają beam 1 dla szybkości; Base i Small używają beam 5.",
        "",
    ]
    successful = []
    for result in results:
        name = result["model"]
        if result.get("error"):
            lines.append(f"{name}: błąd: {result['error']}")
            continue
        load = result.get("load_seconds", 0.0)
        inference = result.get("inference_seconds", 0.0)
        wer = result.get("wer", 0.0)
        rtf = inference / audio_seconds if audio_seconds > 0 else 0.0
        lines.append(
            f"{name}: ładowanie/pobieranie {load:.1f} s; rozpoznawanie {inference:.1f} s; "
            f"RTF {rtf:.2f}; beam {result.get('beam_size', 5)}; WER {wer * 100:.1f}%"
        )
        successful.append(result)
        if include_transcripts and result.get("text"):
            lines.append(f"  Tekst: {result['text']}")
    if successful:
        fastest = min(successful, key=lambda item: item.get("inference_seconds", float("inf")))
        most_accurate = min(successful, key=lambda item: item.get("wer", float("inf")))
        lines.extend(("", f"Najszybszy: {fastest['model']}", f"Najmniejszy WER: {most_accurate['model']}"))
    if restore_error:
        lines.extend(("", f"Uwaga: nie udało się ponownie załadować wybranego modelu: {restore_error}"))
    return "\n".join(lines)
