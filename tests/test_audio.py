import importlib
import sys
import types
import unittest
from unittest.mock import patch

try:
    import numpy as np
except ModuleNotFoundError as exc:
    raise unittest.SkipTest("Install numpy to test AudioCapture.") from exc


class FakeInputStream:
    def __init__(self, *, callback, fail_start=False, **_kwargs):
        self.callback = callback
        self.fail_start = fail_start
        self.started = False
        self.stopped = False
        self.closed = False

    def start(self):
        if self.fail_start:
            raise OSError("Device busy")
        self.started = True

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True


class AudioCaptureTests(unittest.TestCase):
    def _load_audio_module(self, devices, fail_start=False):
        created = []

        def input_stream(**kwargs):
            stream = FakeInputStream(fail_start=fail_start, **kwargs)
            created.append(stream)
            return stream

        fake_sd = types.SimpleNamespace(
            query_devices=lambda: devices,
            InputStream=input_stream,
        )
        with patch.dict(sys.modules, {"sounddevice": fake_sd}):
            sys.modules.pop("voicetyper.audio", None)
            module = importlib.import_module("voicetyper.audio")
        return module, created

    def test_noise_gate_gain_clipping_and_snapshot_tail(self):
        module, streams = self._load_audio_module([
            {"name": "Built-in Mic", "max_input_channels": 1},
            {"name": "Speakers", "max_input_channels": 0},
        ])
        levels = []
        capture = module.AudioCapture(
            device_name="Built-in Mic",
            level_callback=levels.append,
            gain=2.0,
            noise_gate=0.05,
        )
        self.assertEqual(capture.input_devices(), [("Built-in Mic", 0)])
        capture.start()
        cb = streams[0].callback

        # Below noise gate -> zeroed
        quiet = np.full((800, 1), 0.01, dtype=np.float32)
        cb(quiet, 800, None, None)
        # Above noise gate -> amplified by 2.0 and clipped to 1.0
        loud = np.full((800, 1), 0.75, dtype=np.float32)
        cb(loud, 800, None, None)

        tail = capture.snapshot_tail(0.05)  # 800 samples at 16 kHz
        self.assertEqual(len(tail), 800)
        self.assertTrue(np.allclose(tail, 1.0))

        full = capture.stop()
        self.assertEqual(len(full), 1600)
        self.assertTrue(np.allclose(full[:800], 0.0))
        self.assertTrue(np.allclose(full[800:], 1.0))
        self.assertEqual(len(levels), 2)
        self.assertTrue(streams[0].stopped and streams[0].closed)

    def test_missing_microphone_raises_helpful_error(self):
        module, _streams = self._load_audio_module([{"name": "USB Mic", "max_input_channels": 2}])
        capture = module.AudioCapture(device_name="Missing Mic")
        with self.assertRaisesRegex(RuntimeError, "Missing Mic"):
            capture.start()

    def test_stream_start_failure_closes_stream_and_resets_state(self):
        module, streams = self._load_audio_module(
            [{"name": "USB Mic", "max_input_channels": 1}],
            fail_start=True,
        )
        capture = module.AudioCapture(device_name="USB Mic")
        with self.assertRaises(OSError):
            capture.start()
        self.assertTrue(streams[0].closed)
        self.assertFalse(capture._active)
        self.assertIsNone(capture._stream)

    def test_frame_callback_receives_processed_frames_without_buffering_when_disabled(self):
        module, streams = self._load_audio_module([{"name": "USB Mic", "max_input_channels": 1}])
        seen = []
        capture = module.AudioCapture(
            device_name="USB Mic",
            gain=1.5,
            noise_gate=0.01,
            frame_callback=seen.append,
            store_chunks=False,
        )
        capture.start()
        streams[0].callback(np.full((800, 1), 0.2, dtype=np.float32), 800, None, None)
        remaining = capture.stop()
        self.assertEqual(len(seen), 1)
        self.assertTrue(np.allclose(seen[0], 0.3))
        self.assertEqual(len(remaining), 0)

    def test_conditioned_capture_preserves_quiet_tail_without_hard_zeroing(self):
        module, streams = self._load_audio_module([{"name": "USB Mic", "max_input_channels": 1}])
        capture = module.AudioCapture(
            device_name="USB Mic",
            gain=1.0,
            noise_gate=0.015,
            auto_gain=True,
            soft_gate=True,
            highpass=True,
        )
        capture.start()
        t = np.arange(800, dtype=np.float32) / 16000.0
        loud = (0.15 * np.sin(2.0 * np.pi * 350.0 * t)).reshape(-1, 1).astype(np.float32)
        quiet_tail = (0.010 * np.sin(2.0 * np.pi * 350.0 * t)).reshape(-1, 1).astype(np.float32)
        streams[0].callback(loud, 800, None, None)
        streams[0].callback(quiet_tail, 800, None, None)
        full = capture.stop()
        tail_rms = float(np.sqrt(np.mean(full[800:] * full[800:])))
        self.assertGreater(tail_rms, 0.005)
        snapshot = capture.health_snapshot()
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot.clipped_frames, 0)
        self.assertEqual(snapshot.warning_message(), "")


if __name__ == "__main__":
    unittest.main()
