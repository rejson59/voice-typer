import unittest

try:
    import numpy as np
except ModuleNotFoundError as exc:
    raise unittest.SkipTest("Install numpy to test audio conditioning and VAD.") from exc

from voicetyper.vad import (
    AudioConditioner,
    SpeechActivityDetector,
    calibrate_noise_floor,
)


def _sine(freq_hz: float, amplitude: float, seconds: float = 0.05, sample_rate: int = 16000) -> np.ndarray:
    t = np.arange(int(sample_rate * seconds), dtype=np.float32) / float(sample_rate)
    return (amplitude * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)


class _FakeInput:
    def __init__(self, name: str):
        self.name = name


class _FakeSileroV6Session:
    """Fake faster-whisper Silero v6 ONNX session accepting (input[1,576], h, c)."""

    def __init__(self):
        self.calls = 0

    def get_inputs(self):
        return [_FakeInput("input"), _FakeInput("h"), _FakeInput("c")]

    def run(self, _output_names, feed):
        self.calls += 1
        window = feed["input"][0, 64:]
        rms = float(np.sqrt(np.mean(window * window)))
        prob = np.array([[0.92 if rms >= 0.03 else 0.05]], dtype=np.float32)
        return prob, feed["h"], feed["c"]


class _FakeSileroV5Session:
    """Fake Silero v5 ONNX session accepting (input[1,512], state[2,1,128], sr)."""

    def __init__(self):
        self.calls = 0

    def get_inputs(self):
        return [_FakeInput("input"), _FakeInput("state"), _FakeInput("sr")]

    def run(self, _output_names, feed):
        self.calls += 1
        window = feed["input"][0]
        rms = float(np.sqrt(np.mean(window * window)))
        prob = np.array([[0.88 if rms >= 0.03 else 0.04]], dtype=np.float32)
        return prob, feed["state"]


class AudioConditionerTests(unittest.TestCase):
    def test_highpass_removes_dc_offset_and_low_rumble_while_preserving_speech_band(self):
        cond = AudioConditioner(
            sample_rate=16000,
            gain=1.0,
            noise_gate=0.0,
            auto_gain=False,
            highpass_hz=80.0,
            soft_gate=False,
        )
        # Settle filter on DC + 450 Hz voice tone
        dc_only = np.full(800, 0.25, dtype=np.float32)
        for _ in range(10):
            out_dc, _ = cond.process(dc_only)
        self.assertLess(float(np.sqrt(np.mean(out_dc * out_dc))), 0.01)

        cond.reset()
        voice = _sine(450.0, 0.12, 0.05) + 0.15
        for _ in range(6):
            out_voice, _ = cond.process(voice)
        self.assertGreater(float(np.sqrt(np.mean(out_voice * out_voice))), 0.05)
        self.assertLess(abs(float(np.mean(out_voice))), 0.01)

    def test_soft_gate_hang_time_preserves_quiet_trailing_syllable_and_attenuates_long_silence(self):
        cond = AudioConditioner(
            sample_rate=16000,
            gain=1.0,
            noise_gate=0.015,
            auto_gain=False,
            highpass_hz=0.0,
            soft_gate=True,
            hang_seconds=0.22,
        )
        # Loud syllable opens the gate fully.
        loud = _sine(320.0, 0.15, 0.05)
        _, _ = cond.process(loud)

        # Immediately following quiet syllable (RMS ~0.007 < gate 0.015) stays preserved during hang-time!
        quiet_tail = _sine(320.0, 0.010, 0.05)
        out_tail, _ = cond.process(quiet_tail)
        ratio = float(np.sqrt(np.mean(out_tail * out_tail))) / float(np.sqrt(np.mean(quiet_tail * quiet_tail)))
        self.assertGreater(ratio, 0.75)

        # After sustained silence well beyond hang_seconds, noise is softly attenuated (not harsh clipping).
        hiss = _sine(400.0, 0.004, 0.05)
        for _ in range(16):
            out_hiss, _ = cond.process(hiss)
        hiss_ratio = float(np.sqrt(np.mean(out_hiss * out_hiss))) / float(np.sqrt(np.mean(hiss * hiss)))
        self.assertLess(hiss_ratio, 0.35)
        self.assertGreater(hiss_ratio, 0.05)

    def test_speech_only_agc_boosts_quiet_speech_without_pumping_silence_and_limits_peaks(self):
        cond = AudioConditioner(
            sample_rate=16000,
            gain=1.0,
            noise_gate=0.002,
            auto_gain=True,
            highpass_hz=0.0,
            soft_gate=True,
        )
        # Silence must NOT push AGC gain upward.
        room_noise = _sine(250.0, 0.001, 0.05)
        for _ in range(20):
            cond.process(room_noise)
        self.assertAlmostEqual(cond._agc_gain, 1.0, places=2)

        # Quiet speech (~0.025 RMS) should be gently boosted toward target ~0.085 RMS.
        quiet_speech = _sine(350.0, 0.035, 0.05)
        for _ in range(20):
            out_speech, _ = cond.process(quiet_speech)
        self.assertGreater(cond._agc_gain, 1.4)
        self.assertGreater(float(np.sqrt(np.mean(out_speech * out_speech))), 0.04)

        # Extremely loud signal must stay strictly inside [-1.0, 1.0] via soft limiter.
        shout = _sine(350.0, 1.4, 0.05)
        out_shout, _ = cond.process(shout)
        self.assertLessEqual(float(np.max(np.abs(out_shout))), 1.0)


class SpeechActivityDetectorTests(unittest.TestCase):
    def test_adaptive_vad_tracks_noise_floor_and_holds_across_brief_syllable_gap(self):
        vad = SpeechActivityDetector(
            sample_rate=16000,
            noise_gate=0.002,
            prefer_neural=False,
            hangover_seconds=0.14,
        )
        self.assertFalse(vad.using_neural_vad)
        self.assertEqual(vad.backend_name, "adaptive-energy")

        # Ambient background noise stays classified as non-speech.
        bg = _sine(180.0, 0.003, 0.05)
        for _ in range(10):
            self.assertFalse(vad.process(bg).is_speech)

        # Speech activates detection.
        speech = _sine(380.0, 0.08, 0.05)
        self.assertTrue(vad.process(speech).is_speech)

        # Brief 100 ms inter-syllable pause stays in speech thanks to 140 ms hangover.
        self.assertTrue(vad.process(bg).is_speech)
        self.assertTrue(vad.process(bg).is_speech)

        # Sustained silence eventually releases speech state.
        for _ in range(6):
            decision = vad.process(bg)
        self.assertFalse(decision.is_speech)

    def test_silero_stream_backend_supports_v6_and_v5_onnx_schemas(self):
        for fake_session in (_FakeSileroV6Session(), _FakeSileroV5Session()):
            vad = SpeechActivityDetector(
                sample_rate=16000,
                use_silero=True,
                silero_session=fake_session,
                hangover_seconds=0.10,
            )
            self.assertTrue(vad.using_neural_vad)
            self.assertEqual(vad.backend_name, "silero-onnx")

            # 800-sample frames (50 ms) smoothly feed 512-sample Silero windows.
            silence = np.zeros(800, dtype=np.float32)
            self.assertFalse(vad.process(silence).is_speech)
            self.assertGreaterEqual(fake_session.calls, 1)

            speech = _sine(350.0, 0.12, 0.05)
            frame = vad.process(speech)
            self.assertTrue(frame.is_speech)
            self.assertGreater(frame.probability, 0.8)

            # Reset clears LSTM hidden states cleanly.
            vad.reset()
            self.assertFalse(vad.process(silence).is_speech)


class CalibrationTests(unittest.TestCase):
    def test_calibrate_noise_floor_measures_ambient_noise_and_ignores_brief_clicks(self):
        rng = np.random.default_rng(42)
        samples = rng.normal(0.0, 0.0012, size=16000 * 3).astype(np.float32)
        # Inject one short 50 ms AC desk click that must not skew 75th-percentile floor.
        samples[8000:8800] = _sine(900.0, 0.35, 0.05)
        result = calibrate_noise_floor(samples, sample_rate=16000)
        self.assertGreater(result.noise_floor_rms, 0.0008)
        self.assertLess(result.noise_floor_rms, 0.0025)
        self.assertGreaterEqual(result.recommended_gate, 0.0015)
        self.assertLessEqual(result.recommended_gate, 0.006)
        self.assertGreater(result.peak_rms, 0.20)

    def test_calibrate_noise_floor_handles_empty_input_safely(self):
        result = calibrate_noise_floor(np.empty(0, dtype=np.float32))
        self.assertEqual(result.noise_floor_rms, 0.0)
        self.assertEqual(result.recommended_gate, 0.002)

    def test_audio_health_diagnostics_detects_clipping_and_quiet_mic(self):
        from unittest.mock import patch
        from voicetyper.vad import vad_status_summary

        cond = AudioConditioner(sample_rate=16000, noise_gate=0.001, auto_gain=False)
        # Healthy speech produces no warning.
        for _ in range(10):
            cond.process(_sine(350.0, 0.12, 0.05))
        healthy = cond.health_snapshot()
        self.assertEqual(healthy.clipped_frames, 0)
        self.assertEqual(healthy.warning_message(), "")

        # Clipped microphone frames trigger a clipping warning.
        cond.reset()
        for _ in range(4):
            cond.process(_sine(350.0, 0.99, 0.05))
        clipped = cond.health_snapshot()
        self.assertGreaterEqual(clipped.clipped_frames, 3)
        self.assertIn("przesterowanie", clipped.warning_message().lower())

        # Very quiet speech produces a quiet-signal warning.
        cond.reset()
        for _ in range(10):
            cond.process(_sine(350.0, 0.011, 0.05))
        quiet = cond.health_snapshot()
        self.assertIn("cichy", quiet.warning_message().lower())

        with patch("voicetyper.vad._get_silero_session", return_value=object()):
            is_neural, label = vad_status_summary()
            self.assertTrue(is_neural)
            self.assertIn("Silero", label)
        with patch("voicetyper.vad._get_silero_session", return_value=None):
            is_neural, label = vad_status_summary()
            self.assertFalse(is_neural)
            self.assertIn("Adaptacyjny", label)


if __name__ == "__main__":
    unittest.main()
