import threading
import time
import unittest

try:
    import numpy as np
except ModuleNotFoundError as exc:
    raise unittest.SkipTest("Install numpy to test streaming chunker.") from exc

from voicetyper.streaming import (
    SpeechChunker,
    StreamingTranscriber,
    format_incremental_paste,
    join_chunk_transcripts,
)


def _frame(amplitude: float, seconds: float = 0.05, sample_rate: int = 16000) -> np.ndarray:
    count = int(sample_rate * seconds)
    return np.full(count, amplitude, dtype=np.float32)


class SpeechChunkerTests(unittest.TestCase):
    def test_emits_chunk_on_natural_pause_with_pre_roll_and_post_roll(self):
        chunker = SpeechChunker(
            sample_rate=16000,
            noise_gate=0.002,
            pause_seconds=0.55,
            min_chunk_seconds=1.2,
            pre_roll_seconds=0.20,
            post_roll_seconds=0.15,
        )
        # 0.5 s initial silence (last 0.2 s kept as pre-roll)
        for _ in range(10):
            decision = chunker.feed(_frame(0.0))
            self.assertIsNone(decision.ready_chunk)
            self.assertFalse(decision.should_auto_stop)

        # 1.4 s speech
        for _ in range(28):
            decision = chunker.feed(_frame(0.06))
            self.assertIsNone(decision.ready_chunk)

        # 0.3 s short breath -> must NOT cut yet
        for _ in range(6):
            decision = chunker.feed(_frame(0.0))
            self.assertIsNone(decision.ready_chunk)

        # 0.3 s more silence -> crosses 0.55 s pause threshold and emits chunk
        emitted = []
        for _ in range(6):
            decision = chunker.feed(_frame(0.0))
            if decision.ready_chunk is not None:
                emitted.append(decision.ready_chunk)

        self.assertEqual(len(emitted), 1)
        # Expected length: ~0.20s pre-roll + 1.40s speech + 0.15s post-roll = ~1.75s
        emitted_seconds = len(emitted[0]) / 16000
        self.assertGreaterEqual(emitted_seconds, 1.65)
        self.assertLessEqual(emitted_seconds, 1.95)
        # No speech followed the pause, so flush returns None.
        self.assertIsNone(chunker.flush())

    def test_short_utterance_waits_for_flush_without_premature_cut(self):
        chunker = SpeechChunker(sample_rate=16000, pause_seconds=0.55, min_chunk_seconds=1.2)
        for _ in range(10):  # 0.5 s short word ("Cześć")
            self.assertIsNone(chunker.feed(_frame(0.05)).ready_chunk)
        for _ in range(14):  # 0.7 s silence after short word
            self.assertIsNone(chunker.feed(_frame(0.0)).ready_chunk)
        tail = chunker.flush()
        self.assertIsNotNone(tail)
        self.assertGreater(len(tail), 16000 * 0.4)

    def test_long_monologue_splits_at_quietest_window(self):
        chunker = SpeechChunker(
            sample_rate=16000,
            pause_seconds=0.55,
            min_chunk_seconds=1.0,
            max_chunk_seconds=3.0,
        )
        emitted = []
        # 2.0 s loud speech, 0.15 s dip (still above pause threshold), 1.2 s loud speech
        for _ in range(40):
            decision = chunker.feed(_frame(0.08))
            if decision.ready_chunk is not None:
                emitted.append(decision.ready_chunk)
        for _ in range(3):
            decision = chunker.feed(_frame(0.01))
            if decision.ready_chunk is not None:
                emitted.append(decision.ready_chunk)
        for _ in range(24):
            decision = chunker.feed(_frame(0.08))
            if decision.ready_chunk is not None:
                emitted.append(decision.ready_chunk)
        self.assertEqual(len(emitted), 1)
        tail = chunker.flush()
        self.assertIsNotNone(tail)
        self.assertGreater(len(tail), 0)

    def test_auto_stop_triggers_after_silence_following_speech_only(self):
        chunker = SpeechChunker(
            sample_rate=16000,
            pause_seconds=0.55,
            min_chunk_seconds=1.2,
            auto_stop_silence_seconds=1.5,
        )
        # 3 s of initial silence BEFORE speaking must NEVER trigger auto-stop.
        for _ in range(60):
            decision = chunker.feed(_frame(0.0))
            self.assertFalse(decision.should_auto_stop)

        # Speak 1.5 s
        for _ in range(30):
            decision = chunker.feed(_frame(0.06))
            self.assertFalse(decision.should_auto_stop)

        # Stay silent for 1.6 s -> chunk emits at 0.55 s, auto-stop fires at 1.5 s!
        emitted = 0
        auto_stops = 0
        for _ in range(32):
            decision = chunker.feed(_frame(0.0))
            if decision.ready_chunk is not None:
                emitted += 1
            if decision.should_auto_stop:
                auto_stops += 1

        self.assertEqual(emitted, 1)
        self.assertEqual(auto_stops, 1)
        # Because the sentence was already emitted at 0.55 s, flush has nothing left!
        self.assertIsNone(chunker.flush())

    def test_auto_stop_also_works_for_short_word_below_min_chunk_seconds(self):
        chunker = SpeechChunker(
            sample_rate=16000,
            pause_seconds=0.55,
            min_chunk_seconds=1.2,
            auto_stop_silence_seconds=1.2,
        )
        # Short 0.4 s word ("Dziękuję")
        for _ in range(8):
            chunker.feed(_frame(0.05))
        triggered = False
        for _ in range(28):  # 1.4 s silence
            if chunker.feed(_frame(0.0)).should_auto_stop:
                triggered = True
                break
        self.assertTrue(triggered)
        tail = chunker.flush()
        self.assertIsNotNone(tail)
        self.assertGreater(len(tail), 16000 * 0.3)

    def test_quiet_microphone_falls_back_to_full_audio_on_flush(self):
        chunker = SpeechChunker(sample_rate=16000, noise_gate=0.002)
        # Amplitude 0.004 is above noise_gate (0.002) but below speech_start_rms (0.008).
        for _ in range(20):
            self.assertIsNone(chunker.feed(_frame(0.004)).ready_chunk)
        fallback = chunker.flush()
        self.assertIsNotNone(fallback)
        self.assertEqual(len(fallback), 16000)


class StreamingTranscriberTests(unittest.TestCase):
    def test_processes_chunks_in_fifo_order_and_emits_callbacks(self):
        calls = []

        class FakeEngine:
            def transcribe(self, audio, language=None, vad_filter=True, context_terms=None):
                tag = int(round(float(audio[0]) * 100))
                calls.append((tag, language, vad_filter, list(context_terms or [])))
                time.sleep(0.01)
                return f"Zdanie {tag}."

        received = []
        finished = []
        done = threading.Event()
        transcriber = StreamingTranscriber(
            FakeEngine(),
            language="pl",
            context_terms=["VoiceTyper"],
            on_chunk_ready=lambda idx, text: received.append((idx, text)),
            on_finished=lambda error: (finished.append(error), done.set()),
            coalesce_pending=False,
        )
        transcriber.submit(np.full(800, 0.01, dtype=np.float32))
        transcriber.submit(np.full(800, 0.02, dtype=np.float32))
        parts = transcriber.finish(np.full(800, 0.03, dtype=np.float32), timeout=3.0)
        self.assertTrue(done.wait(timeout=2.0))
        self.assertEqual(parts, ["Zdanie 1.", "Zdanie 2.", "Zdanie 3."])
        self.assertEqual(received, [(0, "Zdanie 1."), (1, "Zdanie 2."), (2, "Zdanie 3.")])
        self.assertEqual(finished, [""])
        self.assertEqual([c[0] for c in calls], [1, 2, 3])
        self.assertEqual(calls[0][1:], ("pl", False, ["VoiceTyper"]))

    def test_coalesces_backlogged_chunks_into_single_inference_pass(self):
        first_started = threading.Event()
        release_first = threading.Event()
        call_lengths = []

        class SlowEngine:
            def transcribe(self, audio, **_kwargs):
                call_lengths.append(len(audio))
                if len(call_lengths) == 1:
                    first_started.set()
                    release_first.wait(timeout=2.0)
                    return "Pierwsze."
                return "Drugie i trzecie."

        transcriber = StreamingTranscriber(SlowEngine(), coalesce_pending=True)
        transcriber.submit(np.full(1600, 0.05, dtype=np.float32))
        self.assertTrue(first_started.wait(timeout=1.0))
        # Queue two more chunks while the first pass is still decoding.
        transcriber.submit(np.full(1600, 0.05, dtype=np.float32))
        transcriber.finish_async(np.full(1600, 0.05, dtype=np.float32))
        release_first.set()
        parts = transcriber.finish(timeout=3.0)
        self.assertEqual(parts, ["Pierwsze.", "Drugie i trzecie."])
        # Backlogged chunks #2 and #3 merged into a single inference pass (2 total calls, not 3).
        self.assertEqual(len(call_lengths), 2)
        self.assertGreater(call_lengths[1], 3200)

    def test_cancel_drops_remaining_chunks_and_suppresses_finished(self):
        started = threading.Event()
        release = threading.Event()
        processed = []

        class BlockingEngine:
            def transcribe(self, audio, **_kwargs):
                processed.append(len(audio))
                started.set()
                release.wait(timeout=2.0)
                return "Anulowane."

        received = []
        finished = []
        transcriber = StreamingTranscriber(
            BlockingEngine(),
            on_chunk_ready=lambda idx, text: received.append((idx, text)),
            on_finished=lambda err: finished.append(err),
        )
        transcriber.submit(np.full(800, 0.05, dtype=np.float32))
        self.assertTrue(started.wait(timeout=1.0))
        transcriber.submit(np.full(900, 0.05, dtype=np.float32))
        transcriber.cancel()
        release.set()
        transcriber._worker.join(timeout=2.0)
        self.assertEqual(processed, [800])
        self.assertEqual(received, [])
        self.assertEqual(finished, [])


class TranscriptJoiningTests(unittest.TestCase):
    def test_join_chunk_transcripts_handles_spaces_newlines_and_punctuation(self):
        self.assertEqual(
            join_chunk_transcripts(["Pierwsze zdanie.", "Drugie zdanie.", ""]),
            "Pierwsze zdanie. Drugie zdanie.",
        )
        self.assertEqual(
            join_chunk_transcripts(["Pierwsza linia\n", "Druga linia."]),
            "Pierwsza linia\nDruga linia.",
        )
        self.assertEqual(
            join_chunk_transcripts(["Cześć", ", jak leci?"]),
            "Cześć, jak leci?",
        )

    def test_format_incremental_paste_adds_context_aware_separator(self):
        self.assertEqual(format_incremental_paste("", "Pierwsze zdanie."), "Pierwsze zdanie.")
        self.assertEqual(format_incremental_paste("Pierwsze zdanie.", "Drugie zdanie."), " Drugie zdanie.")
        self.assertEqual(format_incremental_paste("Pierwsza linia\n", "Druga linia."), "Druga linia.")
        self.assertEqual(
            format_incremental_paste("- Pierwszy punkt", "- Drugi punkt", format_mode="bullets"),
            "\n- Drugi punkt",
        )

    def test_speech_chunker_reports_silence_progress_with_custom_vad(self):
        from voicetyper.vad import SpeechActivityDetector

        vad = SpeechActivityDetector(sample_rate=16000, noise_gate=0.002, prefer_neural=False, hangover_seconds=0.05)
        chunker = SpeechChunker(
            sample_rate=16000,
            pause_seconds=0.8,
            min_chunk_seconds=1.2,
            auto_stop_silence_seconds=0.4,
            vad=vad,
        )
        t = np.arange(800, dtype=np.float32) / 16000.0
        speech = (0.10 * np.sin(2.0 * np.pi * 360.0 * t)).astype(np.float32)
        silence = np.zeros(800, dtype=np.float32)

        self.assertEqual(chunker.feed(silence).silence_progress, 0.0)
        for _ in range(4):
            self.assertEqual(chunker.feed(speech).silence_progress, 0.0)

        progresses = [chunker.feed(silence).silence_progress for _ in range(10)]
        self.assertGreater(max(progresses), 0.9)
        # Resuming speech resets silence countdown immediately.
        self.assertEqual(chunker.feed(speech).silence_progress, 0.0)

    def test_speech_chunker_exports_ram_archive_capped_to_60s(self):
        chunker = SpeechChunker(sample_rate=16000, pause_seconds=0.3, min_chunk_seconds=0.5)
        one_sec = np.full(16000, 0.08, dtype=np.float32)
        for _ in range(65):
            chunker.feed(one_sec)
        archived = chunker.export_session_audio()
        self.assertEqual(len(archived), 16000 * 60)


if __name__ == "__main__":
    unittest.main()
