from pathlib import Path
import struct
import tempfile
import threading
import unittest
import wave

import numpy as np

from voicetyper.media_transcribe import (
    SAMPLE_RATE,
    TranscriptSegment,
    _fmt_srt_time,
    decode_media_to_16k_mono,
    format_as_markdown,
    format_as_srt,
    format_as_txt,
    split_audio_into_timed_windows,
    transcribe_media_file,
)


def _write_test_wav(path: Path, sample_rate: int = 16000, channels: int = 1, duration_s: float = 1.0):
    n_frames = int(sample_rate * duration_s)
    t = np.arange(n_frames, dtype=np.float32) / float(sample_rate)
    tone = (0.3 * np.sin(2.0 * np.pi * 440.0 * t) * 32767.0).astype(np.int16)
    if channels == 2:
        interleaved = np.column_stack([tone, tone]).reshape(-1)
    else:
        interleaved = tone
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{len(interleaved)}h", *interleaved.tolist()))


class FakeEngine:
    def __init__(self, texts=None):
        self.texts = list(texts or ["Pierwsze zdanie.", "Drugie zdanie."])
        self.calls = 0

    def transcribe(self, audio, language="pl", context_terms=None):
        idx = min(self.calls, len(self.texts) - 1)
        self.calls += 1
        return self.texts[idx]


class MediaTranscribeTests(unittest.TestCase):
    def test_decode_stereo_wav_resamples_to_16k_mono(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "sample.wav"
            _write_test_wav(wav_path, sample_rate=44100, channels=2, duration_s=0.5)
            audio = decode_media_to_16k_mono(wav_path)
            self.assertEqual(audio.dtype, np.float32)
            self.assertAlmostEqual(len(audio) / SAMPLE_RATE, 0.5, delta=0.02)
            self.assertGreater(float(np.max(np.abs(audio))), 0.1)

    def test_split_audio_prefers_quiet_valley_near_window_boundary(self):
        rng = np.random.default_rng(7)
        audio = (rng.normal(0.0, 0.2, SAMPLE_RATE * 50)).astype(np.float32)
        audio[int(24.0 * SAMPLE_RATE) : int(25.0 * SAMPLE_RATE)] = 0.0
        windows = split_audio_into_timed_windows(
            audio,
            target_seconds=25.0,
            min_seconds=15.0,
            max_seconds=30.0,
        )
        self.assertEqual(len(windows), 2)
        self.assertGreaterEqual(windows[0][1], 23.8)
        self.assertLessEqual(windows[0][1], 25.2)
        self.assertAlmostEqual(windows[-1][1], 50.0, delta=0.05)

    def test_transcribe_media_file_runs_end_to_end_and_formats_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "meeting.wav"
            _write_test_wav(wav_path, sample_rate=16000, channels=1, duration_s=2.0)
            progress_events = []
            engine = FakeEngine(["Witaj na spotkaniu."])
            segments = transcribe_media_file(
                wav_path,
                engine,
                language="pl",
                postprocess_fn=lambda txt: txt.strip(),
                progress_callback=lambda pct, status: progress_events.append((pct, status)),
            )
            self.assertEqual(len(segments), 1)
            self.assertEqual(segments[0].text, "Witaj na spotkaniu.")
            self.assertGreaterEqual(len(progress_events), 2)
            self.assertEqual(progress_events[-1][0], 100)

            txt = format_as_txt(segments)
            md = format_as_markdown(segments, title="Transkrypcja: meeting.wav")
            srt = format_as_srt(segments)
            self.assertEqual(txt, "Witaj na spotkaniu.")
            self.assertIn("# Transkrypcja: meeting.wav", md)
            self.assertIn("00:00:00,000 --> 00:00:02,000", srt)
            self.assertIn("Witaj na spotkaniu.", srt)

    def test_transcribe_media_file_respects_cancel_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "cancel.wav"
            _write_test_wav(wav_path, sample_rate=16000, channels=1, duration_s=1.0)
            cancel = threading.Event()
            cancel.set()
            engine = FakeEngine()
            segments = transcribe_media_file(wav_path, engine, cancel_event=cancel)
            self.assertEqual(segments, [])
            self.assertEqual(engine.calls, 0)

    def test_srt_timestamp_formatting(self):
        self.assertEqual(_fmt_srt_time(0.0), "00:00:00,000")
        self.assertEqual(_fmt_srt_time(3661.25), "01:01:01,250")
        segs = [TranscriptSegment(start_s=0.0, end_s=1.5, text="Cześć")]
        self.assertIn("1\n00:00:00,000 --> 00:00:01,500\nCześć", format_as_srt(segs))


if __name__ == "__main__":
    unittest.main()
