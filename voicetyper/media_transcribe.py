"""Offline audio & video file transcription with TXT, Markdown, and SRT export."""
from __future__ import annotations

import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

SAMPLE_RATE = 16000
SUPPORTED_MEDIA_EXTENSIONS: tuple[str, ...] = (
    ".wav", ".mp3", ".m4a", ".flac", ".ogg", ".opus", ".aac", ".wma",
    ".mp4", ".mkv", ".webm", ".mov", ".avi",
)


@dataclass(frozen=True)
class TranscriptSegment:
    start_s: float
    end_s: float
    text: str


def _resample_linear(samples: np.ndarray, src_rate: int, dst_rate: int = SAMPLE_RATE) -> np.ndarray:
    if src_rate <= 0 or len(samples) == 0 or src_rate == dst_rate:
        return samples.astype(np.float32, copy=False)
    dst_len = max(1, int(round(len(samples) * (dst_rate / float(src_rate)))))
    src_positions = np.linspace(0.0, len(samples) - 1, num=dst_len, dtype=np.float64)
    return np.interp(src_positions, np.arange(len(samples), dtype=np.float64), samples).astype(np.float32)


def _decode_wav_stdlib(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    if not raw:
        return np.zeros(0, dtype=np.float32)
    if sampwidth == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Nieobsługiwana głębia bitowa WAV ({sampwidth * 8}-bit).")
    if channels > 1:
        frames = len(data) // channels
        data = data[: frames * channels].reshape(frames, channels).mean(axis=1)
    return _resample_linear(data, framerate, SAMPLE_RATE)


def _decode_with_pyav(path: Path) -> np.ndarray:
    import av

    resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
    chunks: list[np.ndarray] = []
    with av.open(str(path)) as container:
        audio_streams = [s for s in container.streams if s.type == "audio"]
        if not audio_streams:
            raise ValueError("Wybrany plik nie zawiera ścieżki dźwiękowej.")
        stream = audio_streams[0]
        for frame in container.decode(stream):
            for resampled in resampler.resample(frame):
                arr = resampled.to_ndarray()
                chunks.append(np.asarray(arr, dtype=np.float32).reshape(-1))
        for resampled in resampler.resample(None):
            arr = resampled.to_ndarray()
            chunks.append(np.asarray(arr, dtype=np.float32).reshape(-1))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.clip(np.concatenate(chunks), -1.0, 1.0).astype(np.float32, copy=False)


def decode_media_to_16k_mono(path: Path | str) -> np.ndarray:
    """Decode an audio or video file to a 16 kHz mono float32 numpy array."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Nie znaleziono pliku: {file_path}")
    if file_path.suffix.lower() == ".wav":
        try:
            return _decode_wav_stdlib(file_path)
        except (wave.Error, ValueError):
            # Fall back to PyAV for compressed or IEEE-float WAV files.
            pass
    try:
        return _decode_with_pyav(file_path)
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "Brak biblioteki PyAV do dekodowania tego formatu pliku. Obsługiwane natywnie są pliki WAV."
        ) from exc


def split_audio_into_timed_windows(
    samples: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    target_seconds: float = 18.0,
    min_seconds: float = 6.0,
    max_seconds: float = 24.0,
) -> list[tuple[float, float, np.ndarray]]:
    """Split long audio at quietest energy valleys so transcriptions keep accurate timestamps."""
    total = len(samples)
    if total == 0:
        return []
    max_len = max(1, int(max_seconds * sample_rate))
    if total <= max_len:
        return [(0.0, total / float(sample_rate), samples)]

    min_len = max(1, int(min_seconds * sample_rate))
    target_len = max(min_len, int(target_seconds * sample_rate))
    step = max(1, int(0.05 * sample_rate))  # 50 ms energy window

    windows: list[tuple[float, float, np.ndarray]] = []
    cursor = 0
    while cursor < total:
        remaining = total - cursor
        if remaining <= max_len:
            windows.append((cursor / float(sample_rate), total / float(sample_rate), samples[cursor:total]))
            break

        search_start = cursor + max(min_len, target_len - int(4.0 * sample_rate))
        search_end = min(total - 1, cursor + max_len)
        best_cut = cursor + target_len
        best_energy = float("inf")
        pos = search_start
        while pos + step <= search_end:
            frame = samples[pos : pos + step]
            energy = float(np.mean(frame * frame))
            if energy < best_energy:
                best_energy = energy
                best_cut = pos + step // 2
            pos += step

        if best_cut <= cursor:
            best_cut = min(total, cursor + target_len)
        windows.append((cursor / float(sample_rate), best_cut / float(sample_rate), samples[cursor:best_cut]))
        cursor = best_cut
    return windows


def transcribe_media_file(
    path: Path | str,
    engine,
    *,
    language: str | None = "pl",
    context_terms: list[str] | None = None,
    postprocess_fn: Callable[[str], str] | None = None,
    progress_callback: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
    window_seconds: float = 18.0,
) -> list[TranscriptSegment]:
    """Decode and transcribe an audio/video file into timestamped segments."""
    file_path = Path(path)
    if progress_callback:
        progress_callback(5, f"Dekodowanie ścieżki audio: {file_path.name}…")
    samples = decode_media_to_16k_mono(file_path)
    if len(samples) == 0:
        if progress_callback:
            progress_callback(100, "Plik nie zawiera dźwięku.")
        return []
    if cancel_event is not None and cancel_event.is_set():
        return []

    windows = split_audio_into_timed_windows(
        samples,
        target_seconds=window_seconds,
        min_seconds=min(6.0, window_seconds * 0.5),
        max_seconds=max(window_seconds + 4.0, 22.0),
    )
    total_windows = max(1, len(windows))
    lang_arg = None if language in (None, "", "auto") else language
    segments: list[TranscriptSegment] = []

    for idx, (start_s, end_s, chunk) in enumerate(windows):
        if cancel_event is not None and cancel_event.is_set():
            break
        pct = 10 + int(round((idx / total_windows) * 88))
        if progress_callback:
            progress_callback(pct, f"Transkrypcja fragmentu {idx + 1} z {total_windows} ({_fmt_mmss(start_s)}–{_fmt_mmss(end_s)})…")
        # Skip pure-silence windows quickly.
        if float(np.max(np.abs(chunk))) < 1e-4:
            continue
        raw = str(engine.transcribe(chunk, lang_arg, context_terms=context_terms) or "").strip()
        if not raw:
            continue
        text = postprocess_fn(raw).strip() if callable(postprocess_fn) else raw
        if text:
            segments.append(TranscriptSegment(start_s=start_s, end_s=end_s, text=text))

    if progress_callback:
        if cancel_event is not None and cancel_event.is_set():
            progress_callback(pct if windows else 0, "Anulowano transkrypcję pliku.")
        else:
            progress_callback(100, f"Gotowe — rozpoznano {len(segments)} fragmentów.")
    return segments


def _fmt_mmss(seconds: float) -> str:
    total_sec = max(0, int(round(seconds)))
    hours, rem = divmod(total_sec, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _fmt_srt_time(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000.0)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def format_as_txt(segments: list[TranscriptSegment]) -> str:
    return "\n\n".join(seg.text.strip() for seg in segments if seg.text.strip())


def format_as_markdown(segments: list[TranscriptSegment], *, title: str = "Transkrypcja") -> str:
    lines = [f"# {title}", ""]
    for seg in segments:
        cleaned = seg.text.strip()
        if not cleaned:
            continue
        lines.append(f"- **[{_fmt_mmss(seg.start_s)} – {_fmt_mmss(seg.end_s)}]** {cleaned}")
    return "\n".join(lines).strip() + "\n"


def format_as_srt(segments: list[TranscriptSegment]) -> str:
    blocks: list[str] = []
    index = 1
    for seg in segments:
        cleaned = seg.text.strip()
        if not cleaned:
            continue
        start = _fmt_srt_time(seg.start_s)
        end = _fmt_srt_time(max(seg.end_s, seg.start_s + 0.25))
        blocks.append(f"{index}\n{start} --> {end}\n{cleaned}")
        index += 1
    return "\n\n".join(blocks) + ("\n" if blocks else "")
