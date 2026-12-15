import unittest
from types import SimpleNamespace

from voicetyper.stt import SpeechEngine


class FakeModel:
    def __init__(self):
        self.options = None

    def transcribe(self, audio, **options):
        self.options = options
        return iter([SimpleNamespace(text=" Dyktowanie działa.")]), SimpleNamespace(language="pl")


class SpeechEngineTests(unittest.TestCase):
    def test_transcribe_runs_recognizer_with_requested_language_and_vad(self):
        engine = SpeechEngine("tiny")
        model = FakeModel()
        engine._model = model
        self.assertEqual(engine.transcribe(
            [0.1, 0.0], language=None, vad_filter=False, context_terms=["Małgorzata Żółć"]
        ), "Dyktowanie działa.")
        self.assertIsNone(model.options["language"])
        self.assertFalse(model.options["vad_filter"])
        self.assertEqual(model.options["beam_size"], 1)
        self.assertEqual(model.options["best_of"], 1)
        self.assertIn("do not translate", model.options["initial_prompt"])
        self.assertIn("Małgorzata Żółć", model.options["initial_prompt"])

    def test_large_turbo_uses_fast_single_beam_decode(self):
        engine = SpeechEngine("large-v3-turbo")
        model = FakeModel()
        engine._model = model
        self.assertEqual(engine.transcribe([0.1, 0.0], language="pl"), "Dyktowanie działa.")
        self.assertEqual(model.options["beam_size"], 1)
        self.assertEqual(model.options["best_of"], 1)

    def test_unload_releases_the_active_model(self):
        engine = SpeechEngine("tiny")
        engine._model = FakeModel()
        self.assertTrue(engine.ready)
        engine.unload()
        self.assertFalse(engine.ready)

    def test_polish_context_terms_use_polish_prompt_suffix(self):
        engine = SpeechEngine("base")
        model = FakeModel()
        engine._model = model
        self.assertEqual(
            engine.transcribe([0.1, 0.0], language="pl", context_terms=["Kraków", "VoiceTyper"]),
            "Dyktowanie działa.",
        )
        self.assertIn("Możliwe nazwy i terminy: Kraków, VoiceTyper.", model.options["initial_prompt"])
        self.assertNotIn("Possible names", model.options["initial_prompt"])
        self.assertEqual(model.options["beam_size"], 5)

    def test_empty_audio_returns_without_loading_model(self):
        engine = SpeechEngine("tiny")
        self.assertEqual(engine.transcribe([], language="pl"), "")
        self.assertFalse(engine.ready)


if __name__ == "__main__":
    unittest.main()
