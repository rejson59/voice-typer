import unittest
from types import SimpleNamespace

import numpy as np

from voicetyper.stt import GROQ_MODEL_ID, PARAKEET_MODEL_ID, SpeechEngine, optimal_cpu_threads


class FakeWhisperModel:
    def __init__(self):
        self.options = None
        self.calls = 0

    def transcribe(self, audio, **options):
        self.calls += 1
        self.options = options
        return iter([SimpleNamespace(text=" Dyktowanie działa.")]), SimpleNamespace(language="pl")


class FakeParakeetModel:
    def __init__(self):
        self.windows = []

    def recognize(self, waveform, *, sample_rate=16000):
        self.windows.append((len(waveform), sample_rate))
        return f"Okno {len(self.windows)}."


class SpeechEngineTests(unittest.TestCase):
    def test_optimal_cpu_threads_scales_without_four_thread_cap(self):
        self.assertEqual(optimal_cpu_threads(2), 2)
        self.assertEqual(optimal_cpu_threads(4), 4)
        self.assertEqual(optimal_cpu_threads(8), 6)
        self.assertEqual(optimal_cpu_threads(12), 6)
        self.assertEqual(optimal_cpu_threads(16), 8)
        self.assertEqual(optimal_cpu_threads(32), 8)

    def test_transcribe_runs_recognizer_with_fast_greedy_options(self):
        engine = SpeechEngine("tiny")
        model = FakeWhisperModel()
        engine._model = model
        self.assertEqual(
            engine.transcribe([0.1, 0.0], language=None, vad_filter=False, context_terms=["Małgorzata Żółć"]),
            "Dyktowanie działa.",
        )
        self.assertIsNone(model.options["language"])
        self.assertFalse(model.options["vad_filter"])
        self.assertEqual(model.options["beam_size"], 1)
        self.assertEqual(model.options["best_of"], 1)
        self.assertTrue(model.options["without_timestamps"])
        self.assertIn("Małgorzata Żółć", model.options["initial_prompt"])

    def test_base_and_small_use_fast_single_beam_and_no_prompt_overhead_without_terms(self):
        for model_name in ("base", "small", "large-v3-turbo"):
            engine = SpeechEngine(model_name)
            model = FakeWhisperModel()
            engine._model = model
            self.assertEqual(engine.transcribe([0.1, 0.0], language="pl"), "Dyktowanie działa.")
            self.assertEqual(model.options["beam_size"], 1)
            self.assertEqual(model.options["best_of"], 1)
            self.assertTrue(model.options["without_timestamps"])
            self.assertIsNone(model.options["initial_prompt"])

    def test_polish_context_terms_use_compact_polish_prompt(self):
        engine = SpeechEngine("small")
        model = FakeWhisperModel()
        engine._model = model
        self.assertEqual(
            engine.transcribe([0.1, 0.0], language="pl", context_terms=["Kraków", "VoiceTyper"]),
            "Dyktowanie działa.",
        )
        self.assertEqual(model.options["initial_prompt"], "Nazwy i terminy: Kraków, VoiceTyper.")
        self.assertEqual(model.options["beam_size"], 1)

    def test_parakeet_engine_uses_linear_encoder_and_windows_long_audio(self):
        engine = SpeechEngine(PARAKEET_MODEL_ID)
        fake = FakeParakeetModel()
        engine._model = fake
        self.assertTrue(engine.is_fast_linear_encoder)

        short = np.full(16000 * 3, 0.05, dtype=np.float32)
        self.assertEqual(engine.transcribe(short, language="pl"), "Okno 1.")
        self.assertEqual(fake.windows, [(16000 * 3, 16000)])

        fake.windows.clear()
        long_audio = np.full(16000 * 30, 0.05, dtype=np.float32)
        text = engine.transcribe(long_audio, language="pl")
        self.assertEqual(len(fake.windows), 2)
        self.assertEqual(text, "Okno 1. Okno 2.")

    def test_empty_or_silent_audio_returns_without_loading_model(self):
        engine = SpeechEngine("tiny")
        self.assertEqual(engine.transcribe([], language="pl"), "")
        self.assertEqual(engine.transcribe(np.zeros(4000, dtype=np.float32), language="pl"), "")
        self.assertFalse(engine.ready)

    def test_unload_releases_the_active_model(self):
        engine = SpeechEngine("tiny")
        engine._model = FakeWhisperModel()
        self.assertTrue(engine.ready)
        engine.unload()
        self.assertFalse(engine.ready)

    def test_warmup_runs_short_decode_and_groq_cloud_requires_api_key(self):
        engine = SpeechEngine(PARAKEET_MODEL_ID)
        fake = FakeParakeetModel()
        engine._model = fake
        engine.warmup()
        self.assertEqual(len(fake.windows), 1)

        groq = SpeechEngine(GROQ_MODEL_ID)
        self.assertTrue(groq.is_cloud)
        self.assertTrue(groq.is_fast_linear_encoder)
        with self.assertRaises(ValueError):
            groq.load()

        groq_ready = SpeechEngine(GROQ_MODEL_ID, api_key="gsk_demo")
        groq_ready.load()
        self.assertTrue(groq_ready.ready)
        self.assertIn("Groq", groq_ready.backend_label)

        from voicetyper.stt import DEEPGRAM_MODEL_ID

        dg = SpeechEngine(DEEPGRAM_MODEL_ID)
        self.assertTrue(dg.is_cloud)
        self.assertTrue(dg.is_streaming_websocket)
        self.assertTrue(dg.is_fast_linear_encoder)
        with self.assertRaises(ValueError):
            dg.load()

        dg_ready = SpeechEngine(DEEPGRAM_MODEL_ID, api_key="dg_demo")
        dg_ready.load()
        self.assertTrue(dg_ready.ready)
        self.assertIn("Deepgram", dg_ready.backend_label)

    def test_parakeet_load_succeeds_when_stdout_and_stderr_are_none(self):
        import os
        import sys
        import types
        from unittest.mock import patch

        fake_model = FakeParakeetModel()

        def fake_load_model(*_args, **_kwargs):
            # Simulate huggingface_hub/tqdm writing download progress to stderr/stdout
            # under PyInstaller console=False builds where standard streams start as None.
            sys.stderr.write("Downloading model.onnx 100%\n")
            sys.stderr.flush()
            sys.stdout.write("Ready\n")
            return fake_model

        class FakeSessionOptions:
            def add_session_config_entry(self, *_args):
                pass

        fake_ort = types.SimpleNamespace(
            SessionOptions=FakeSessionOptions,
            ExecutionMode=types.SimpleNamespace(ORT_SEQUENTIAL=0),
            GraphOptimizationLevel=types.SimpleNamespace(ORT_ENABLE_ALL=99),
            get_available_providers=lambda: ["CPUExecutionProvider"],
        )
        fake_onnx_asr = types.SimpleNamespace(load_model=fake_load_model)

        with patch.object(sys, "stdout", None), \
             patch.object(sys, "stderr", None), \
             patch.dict(sys.modules, {"onnxruntime": fake_ort, "onnx_asr": fake_onnx_asr}):
            engine = SpeechEngine(PARAKEET_MODEL_ID)
            engine.load()
            self.assertTrue(engine.ready)
            self.assertEqual(os.environ.get("HF_HUB_DISABLE_PROGRESS_BARS"), "1")
            self.assertEqual(os.environ.get("TQDM_DISABLE"), "1")

    def test_whisper_transcribe_supports_beam_override_and_gentle_vad_params(self):
        import types

        captured = {}

        class FakeWhisperModel:
            def transcribe(self, audio, **options):
                captured.update(options)
                return [types.SimpleNamespace(text="Cześć świat")], None

        engine = SpeechEngine("small")
        engine._model = FakeWhisperModel()
        engine._engine_kind = "faster_whisper"
        samples = np.full(8000, 0.05, dtype=np.float32)

        text = engine.transcribe(samples, language="pl", vad_filter=True, beam_size=2)
        self.assertEqual(text, "Cześć świat")
        self.assertEqual(captured["beam_size"], 2)
        self.assertEqual(captured["best_of"], 2)
        self.assertEqual(captured["vad_parameters"], {"min_silence_duration_ms": 600, "speech_pad_ms": 300})


if __name__ == "__main__":
    unittest.main()
