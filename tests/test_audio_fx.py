import io
import types
import unittest
import wave
from unittest.mock import patch

from voicetyper import audio_fx
from voicetyper.audio_fx import AudioDucker, play_cue, synthesize_cue_wav


class AudioFxTests(unittest.TestCase):
    def test_synthesize_cue_wav_produces_valid_pcm16_wav_for_all_kinds(self):
        wavs = {}
        for kind in ("start", "stop", "done", "error"):
            data = synthesize_cue_wav(kind)
            self.assertTrue(data.startswith(b"RIFF"))
            with wave.open(io.BytesIO(data), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertEqual(wf.getframerate(), 22050)
                self.assertGreater(wf.getnframes(), 500)
            wavs[kind] = data
        self.assertNotEqual(wavs["start"], wavs["stop"])
        self.assertNotEqual(wavs["start"], wavs["error"])

    def test_play_cue_is_safe_noop_off_windows(self):
        with patch.object(audio_fx.sys, "platform", "linux"):
            self.assertFalse(play_cue("start"))
            self.assertFalse(play_cue("stop"))
            self.assertFalse(play_cue("unknown_kind"))

    def test_play_cue_invokes_playsound_on_windows(self):
        calls = []

        def fake_play_sound(data, mod, flags):
            calls.append((data, mod, flags))
            return 1

        fake_winmm = types.SimpleNamespace(PlaySoundW=fake_play_sound)
        fake_windll = types.SimpleNamespace(winmm=fake_winmm)
        with patch.object(audio_fx.sys, "platform", "win32"), patch.object(
            audio_fx.ctypes, "windll", fake_windll, create=True
        ):
            self.assertTrue(play_cue("start"))
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][0].startswith(b"RIFF"))

    def test_audio_ducker_is_idempotent_safe_noop_off_windows(self):
        with patch.object(audio_fx.sys, "platform", "linux"):
            ducker = AudioDucker(duck_ratio=0.25)
            self.assertFalse(ducker.duck())
            self.assertFalse(ducker.duck())
            self.assertFalse(ducker.restore())
            self.assertFalse(ducker.restore())


if __name__ == "__main__":
    unittest.main()
