import ctypes
import threading
import time
import unittest

import numpy as np

from voicetyper.live_typing import (
    RealtimeLiveSession,
    UnicodeTyper,
    VOICETYPER_INJECTED_EXTRA_INFO,
    _INPUT,
    _KEYEVENTF_KEYUP,
    _KEYEVENTF_UNICODE,
    _VK_BACK,
    _VK_RETURN,
    _VK_SHIFT,
    compute_live_diff,
    format_live_segment,
)


def _speech(seconds: float, amp: float = 0.05, sr: int = 16000) -> np.ndarray:
    return np.full(int(seconds * sr), amp, dtype=np.float32)


def _silence(seconds: float, sr: int = 16000) -> np.ndarray:
    return np.zeros(int(seconds * sr), dtype=np.float32)


class LiveDiffAndFormatTests(unittest.TestCase):
    def test_compute_live_diff_handles_append_correction_and_polish_chars(self):
        self.assertEqual(compute_live_diff("Cześć", "Cześć, jak się masz"), (0, ", jak się masz"))
        self.assertEqual(compute_live_diff("To jest dytk", "To jest dyktowanie"), (2, "ktowanie"))
        self.assertEqual(compute_live_diff("Zażółć", "Zażółć"), (0, ""))
        self.assertEqual(compute_live_diff("", "Żółta gęślą jaźń"), (0, "Żółta gęślą jaźń"))
        self.assertEqual(compute_live_diff("abc", ""), (3, ""))

    def test_format_live_segment_suppresses_partial_period_but_keeps_final_and_ellipsis(self):
        self.assertEqual(format_live_segment("Cześć świat.", is_final=False), "Cześć świat")
        self.assertEqual(format_live_segment("Cześć świat...", is_final=False), "Cześć świat...")
        self.assertEqual(format_live_segment("Cześć świat.", is_final=True), "Cześć świat.")

    def test_format_live_segment_joins_and_lowercases_mid_sentence_continuations(self):
        self.assertEqual(
            format_live_segment("Kolejne słowa", previous_committed="Początek zdania", is_final=False),
            " kolejne słowa",
        )
        self.assertEqual(
            format_live_segment("API działa", previous_committed="Nasze", is_final=False),
            " API działa",
        )
        self.assertEqual(
            format_live_segment("Drugie zdanie.", previous_committed="Pierwsze zdanie.", is_final=True),
            " Drugie zdanie.",
        )

    def test_unicode_typer_builds_backspaces_unicode_and_shift_enter_events(self):
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(_INPUT), 40)
        events = UnicodeTyper._build_events(2, "ą\n")
        # 2 backspaces (4 events) + 'ą' (2 unicode events) + '\n' (4 Shift+Return events)
        self.assertEqual(len(events), 10)
        self.assertTrue(all(ev.ki.dwExtraInfo == VOICETYPER_INJECTED_EXTRA_INFO for ev in events))
        self.assertEqual(events[0].ki.wVk, _VK_BACK)
        self.assertEqual(events[1].ki.dwFlags, _KEYEVENTF_KEYUP)
        self.assertEqual(events[4].ki.wScan, ord("ą"))
        self.assertEqual(events[4].ki.dwFlags, _KEYEVENTF_UNICODE)
        self.assertEqual(events[5].ki.dwFlags, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP)
        self.assertEqual(events[6].ki.wVk, _VK_SHIFT)
        self.assertEqual(events[7].ki.wVk, _VK_RETURN)


class FakeLiveEngine:
    def __init__(self, resolver):
        self.resolver = resolver
        self.calls = []

    def transcribe(self, audio, language=None, vad_filter=False, context_terms=None):
        duration = len(audio) / 16000.0
        self.calls.append((duration, language, vad_filter))
        return self.resolver(duration, len(self.calls))


class RealtimeLiveSessionTests(unittest.TestCase):
    def test_emits_partials_during_continuous_speech_without_waiting_for_pause(self):
        partials = []
        commits = []
        done = threading.Event()
        partial_seen = threading.Event()

        def resolve(duration, _call):
            if duration < 0.7:
                return "Cześć"
            return "Cześć, piszę na żywo."

        engine = FakeLiveEngine(resolve)
        session = RealtimeLiveSession(
            engine,
            step_interval=0.05,
            min_speech_seconds=0.30,
            min_new_seconds=0.15,
            pause_commit_seconds=0.45,
            max_window_seconds=4.0,
            on_partial=lambda seg, txt: (partials.append((seg, txt)), partial_seen.set()),
            on_commit=lambda seg, txt: commits.append((seg, txt)),
            on_finished=lambda _err: done.set(),
        )
        # Feed 0.5 s speech without any silence pause -> must emit a live partial!
        for _ in range(10):
            session.feed(_speech(0.05))
        self.assertTrue(partial_seen.wait(timeout=2.0), "Expected live partial before any silence pause")
        self.assertEqual(partials[0][0], 0)
        self.assertTrue(partials[0][1])

        # Feed more speech and finish -> final commit completes cleanly.
        for _ in range(10):
            session.feed(_speech(0.05))
        session.finish(timeout=3.0)
        self.assertTrue(done.wait(timeout=2.0))
        self.assertTrue(commits)
        self.assertEqual(commits[-1][1], "Cześć, piszę na żywo.")

    def test_pause_commits_segment_and_reuses_fresh_cached_partial_with_zero_extra_decode(self):
        commits = []
        partial_seen = threading.Event()
        done = threading.Event()
        engine = FakeLiveEngine(lambda _dur, _call: "Pierwsze zdanie.")
        session = RealtimeLiveSession(
            engine,
            step_interval=0.05,
            min_speech_seconds=0.30,
            min_new_seconds=0.15,
            pause_commit_seconds=0.30,
            max_window_seconds=4.0,
            on_partial=lambda _seg, _txt: partial_seen.set(),
            on_commit=lambda seg, txt: commits.append((seg, txt)),
            on_finished=lambda _err: done.set(),
        )
        for _ in range(8):
            session.feed(_speech(0.05))
        self.assertTrue(partial_seen.wait(timeout=2.0))
        calls_before_stop = len(engine.calls)
        # Immediately release key with zero new speech -> must reuse cached decode!
        session.finish(timeout=3.0)
        self.assertTrue(done.wait(timeout=2.0))
        self.assertEqual(len(engine.calls), calls_before_stop)
        self.assertEqual(commits, [(0, "Pierwsze zdanie.")])

    def test_long_monologue_splits_at_max_window_and_keeps_windows_bounded(self):
        commits = []
        done = threading.Event()
        engine = FakeLiveEngine(lambda _dur, idx: f"Segment {idx}.")
        session = RealtimeLiveSession(
            engine,
            step_interval=0.20,
            min_speech_seconds=0.30,
            min_new_seconds=0.20,
            pause_commit_seconds=0.50,
            max_window_seconds=1.5,
            on_commit=lambda seg, txt: commits.append((seg, txt)),
            on_finished=lambda _err: done.set(),
        )
        # Feed 2.4 s uninterrupted speech with a brief quiet dip at 1.2 s.
        for i in range(48):
            amp = 0.009 if 22 <= i <= 24 else 0.06
            session.feed(_speech(0.05, amp=amp))
            time.sleep(0.005)
        session.finish(timeout=3.0)
        self.assertTrue(done.wait(timeout=2.0))
        self.assertGreaterEqual(len(commits), 2)
        self.assertTrue(all(dur <= 1.8 for dur, _lang, _vad in engine.calls))

    def test_cancel_suppresses_finished_callback(self):
        finished = []
        engine = FakeLiveEngine(lambda _dur, _idx: "tekst")
        session = RealtimeLiveSession(
            engine,
            step_interval=0.05,
            on_finished=lambda err: finished.append(err),
        )
        session.feed(_speech(0.1))
        session.cancel()
        session._worker.join(timeout=2.0)
        self.assertEqual(finished, [])

    def test_auto_stop_fires_after_configured_silence(self):
        auto_stopped = threading.Event()
        engine = FakeLiveEngine(lambda _dur, _idx: "Sygnał.")
        session = RealtimeLiveSession(
            engine,
            step_interval=0.1,
            min_speech_seconds=0.3,
            pause_commit_seconds=0.3,
            auto_stop_silence_seconds=0.5,
            on_auto_stop=auto_stopped.set,
        )
        for _ in range(8):
            session.feed(_speech(0.05))
        for _ in range(12):
            session.feed(_silence(0.05))
        self.assertTrue(auto_stopped.wait(timeout=1.5))
        session.cancel()
        session._worker.join(timeout=2.0)

    def test_local_agreement_stabilizer_and_boundary_overlap_dedup(self):
        from voicetyper.live_typing import (
            LocalAgreementStabilizer,
            deduplicate_boundary_overlap,
        )

        stab = LocalAgreementStabilizer()
        # Pass 1 -> shows words immediately.
        self.assertEqual(stab.stabilize(0, "Ala ma"), "Ala ma")
        # Pass 2 agrees on "Ala ma" -> locks prefix and appends new tail words.
        self.assertEqual(stab.stabilize(0, "Ala ma kota"), "Ala ma kota")
        # Pass 3: transient ASR jitter tries to flip "Ala" -> "Ola", locked prefix prevents flicker!
        self.assertEqual(stab.stabilize(0, "Ola ma kota i psa"), "Ala ma kota i psa")
        # Pass 4: transient short decode cannot shrink locked prefix.
        self.assertEqual(stab.stabilize(0, "Ala"), "Ala ma")
        # Switching segment resets stabilizer cleanly.
        self.assertEqual(stab.stabilize(1, "Nowe zdanie"), "Nowe zdanie")
        stab.reset()

        # Boundary overlap deduplication removes 1-3 repeated words across window boundary.
        self.assertEqual(
            deduplicate_boundary_overlap("Wczoraj poszliśmy do sklepu", "do sklepu kupić chleb."),
            "kupić chleb.",
        )
        self.assertEqual(
            deduplicate_boundary_overlap("Dzisiaj jest super,", "super dzień na spacer."),
            "dzień na spacer.",
        )
        self.assertEqual(
            deduplicate_boundary_overlap("Całkiem inne zdanie", "Nowy początek"),
            "Nowy początek",
        )


if __name__ == "__main__":
    unittest.main()
