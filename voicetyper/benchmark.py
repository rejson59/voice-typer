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


def word_error_rate(reference: str, hypothesis: str) -> float:
    """Return WER as a 0..1 fraction, ignoring punctuation and case."""
    ref = re.findall(r"[\w]+", reference.casefold(), flags=re.UNICODE)
    hyp = re.findall(r"[\w]+", hypothesis.casefold(), flags=re.UNICODE)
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
            f"RTF {rtf:.2f}; WER {wer * 100:.1f}%"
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
