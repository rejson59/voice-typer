import io
import json
import unittest
import urllib.error
import wave
from unittest.mock import patch

import numpy as np

from voicetyper import cloud_stt


class _FakeResponse:
    def __init__(self, payload: dict):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class CloudSttTests(unittest.TestCase):
    def test_encode_wav_pcm16_produces_valid_16khz_mono_wav(self):
        samples = np.linspace(-0.5, 0.5, 1600, dtype=np.float32)
        wav_bytes = cloud_stt.encode_wav_pcm16(samples, sample_rate=16000)
        with wave.open(io.BytesIO(wav_bytes), "rb") as reader:
            self.assertEqual(reader.getnchannels(), 1)
            self.assertEqual(reader.getsampwidth(), 2)
            self.assertEqual(reader.getframerate(), 16000)
            self.assertEqual(reader.getnframes(), 1600)

    def test_transcribe_groq_posts_multipart_wav_and_returns_text(self):
        captured = {}

        def fake_urlopen(request, timeout=12.0):
            captured["url"] = request.full_url
            captured["auth"] = request.headers.get("Authorization")
            captured["body"] = request.data
            captured["timeout"] = timeout
            return _FakeResponse({"text": "  Szybka transkrypcja z chmury.  "})

        samples = np.full(1600, 0.05, dtype=np.float32)
        with patch.object(cloud_stt, "cloud_urlopen", side_effect=fake_urlopen):
            text = cloud_stt.transcribe_groq(samples, "gsk_test_123", language="pl", prompt="Kraków")
        self.assertEqual(text, "Szybka transkrypcja z chmury.")
        self.assertEqual(captured["url"], cloud_stt.GROQ_TRANSCRIPTION_URL)
        self.assertEqual(captured["auth"], "Bearer gsk_test_123")
        self.assertIn(b"whisper-large-v3-turbo", captured["body"])
        self.assertIn(b"RIFF", captured["body"])

    def test_transcribe_groq_requires_key_and_maps_http_errors(self):
        samples = np.full(1600, 0.05, dtype=np.float32)
        with self.assertRaises(ValueError):
            cloud_stt.transcribe_groq(samples, "")

        http_401 = urllib.error.HTTPError(
            cloud_stt.GROQ_TRANSCRIPTION_URL, 401, "Unauthorized", {}, None
        )
        with patch.object(cloud_stt, "cloud_urlopen", side_effect=http_401):
            with self.assertRaises(RuntimeError) as ctx:
                cloud_stt.transcribe_groq(samples, "gsk_bad")
        self.assertIn("401", str(ctx.exception))

    def test_transcribe_deepgram_http_posts_wav_and_parses_transcript(self):
        captured = {}

        def fake_urlopen(request, timeout=12.0):
            captured["url"] = request.full_url
            captured["auth"] = request.headers.get("Authorization")
            captured["body"] = request.data
            return _FakeResponse({
                "results": {
                    "channels": [
                        {"alternatives": [{"transcript": "  Test Deepgram HTTP. "}]}
                    ]
                }
            })

        samples = np.full(1600, 0.05, dtype=np.float32)
        with patch.object(cloud_stt, "cloud_urlopen", side_effect=fake_urlopen):
            text = cloud_stt.transcribe_deepgram_http(samples, "dg_key_123", language="pl")
        self.assertEqual(text, "Test Deepgram HTTP.")
        self.assertIn("api.deepgram.com/v1/listen", captured["url"])
        self.assertEqual(captured["auth"], "Token dg_key_123")
        self.assertIn(b"RIFF", captured["body"])

        with self.assertRaises(ValueError):
            cloud_stt.transcribe_deepgram_http(samples, "")


if __name__ == "__main__":
    unittest.main()
