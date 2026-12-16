"""Privacy-preserving dictation statistics: word counts, time saved, and per-model latency."""
from __future__ import annotations

from typing import Any

TYPING_WPM = 40.0
DICTATION_WPM = 135.0


def empty_stats() -> dict[str, Any]:
    return {
        "total_dictations": 0,
        "total_words": 0,
        "saved_seconds": 0.0,
        "model_latency": {},
    }


def sanitize_stats(raw: Any) -> dict[str, Any]:
    base = empty_stats()
    if not isinstance(raw, dict):
        return base
    try:
        base["total_dictations"] = max(0, int(raw.get("total_dictations", 0)))
    except (TypeError, ValueError):
        pass
    try:
        base["total_words"] = max(0, int(raw.get("total_words", 0)))
    except (TypeError, ValueError):
        pass
    try:
        base["saved_seconds"] = max(0.0, float(raw.get("saved_seconds", 0.0)))
    except (TypeError, ValueError):
        pass
    models = raw.get("model_latency")
    if isinstance(models, dict):
        cleaned: dict[str, dict[str, int]] = {}
        for name, entry in models.items():
            if not isinstance(name, str) or not isinstance(entry, dict):
                continue
            try:
                count = max(0, int(entry.get("count", 0)))
                avg_ms = max(0, int(entry.get("avg_ms", 0)))
            except (TypeError, ValueError):
                continue
            if count > 0:
                cleaned[name] = {"count": count, "avg_ms": avg_ms}
        base["model_latency"] = cleaned
    return base


def record_dictation_stats(
    stats: dict[str, Any],
    *,
    text: str,
    model_name: str,
    latency_ms: int | None = None,
) -> dict[str, Any]:
    """Update aggregated counters in-place (never stores dictated text)."""
    clean = sanitize_stats(stats)
    words = len([token for token in (text or "").split() if any(ch.isalnum() for ch in token)])
    if words <= 0:
        return clean
    clean["total_dictations"] += 1
    clean["total_words"] += words
    typing_sec = (words / TYPING_WPM) * 60.0
    dictation_sec = (words / DICTATION_WPM) * 60.0
    clean["saved_seconds"] = round(clean["saved_seconds"] + max(0.0, typing_sec - dictation_sec), 1)

    if latency_ms is not None and latency_ms >= 0 and model_name:
        entry = clean["model_latency"].get(model_name, {"count": 0, "avg_ms": 0})
        prev_count = int(entry.get("count", 0))
        prev_avg = float(entry.get("avg_ms", 0))
        new_count = prev_count + 1
        new_avg = int(round((prev_avg * prev_count + float(latency_ms)) / new_count))
        clean["model_latency"][model_name] = {"count": new_count, "avg_ms": new_avg}
    return clean


def format_saved_time(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    if total < 60:
        return f"{total} s"
    minutes = total // 60
    if minutes < 60:
        return f"{minutes} min"
    hours = minutes // 60
    rem_min = minutes % 60
    if rem_min == 0:
        return f"{hours} godz."
    return f"{hours} godz. {rem_min} min"


def format_model_latency_summary(stats: dict[str, Any]) -> str:
    clean = sanitize_stats(stats)
    models = clean.get("model_latency") or {}
    if not models:
        return "Brak pomiarów opóźnienia modeli."
    parts = []
    for name, entry in sorted(models.items(), key=lambda item: item[1]["avg_ms"]):
        parts.append(f"{name}: {entry['avg_ms']} ms ({entry['count']}×)")
    return " · ".join(parts)
