import json
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import voicetyper.config as config_module
from voicetyper.config import SettingsStore, resolve_capture_options


class SettingsStoreTests(unittest.TestCase):
    def test_initial_file_and_history_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            store = SettingsStore(path)
            self.assertTrue(path.is_file())
            store.set("language", "en")
            store.add_history("Hello.")
            reopened = SettingsStore(path)
            self.assertEqual(reopened.get("language"), "en")
            self.assertEqual(reopened.get("history")[0]["text"], "Hello.")

    def test_invalid_values_are_replaced_with_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps({"mode": "invalid", "language": "fr", "history": "broken"}), encoding="utf-8")
            store = SettingsStore(path)
            self.assertEqual(store.get("mode"), "push_to_talk")
            self.assertEqual(store.get("language"), "pl")
            self.assertEqual(store.get("history"), [])

    def test_frozen_install_migrates_legacy_config_to_user_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            install = root / "Programs" / "VoiceTyper"
            local_app_data = root / "LocalAppData"
            install.mkdir(parents=True)
            executable = install / "VoiceTyper.exe"
            executable.write_bytes(b"exe")
            (install / "config.json").write_text(json.dumps({"language": "pl", "hotkey": "f10"}), encoding="utf-8")
            with (
                patch.object(config_module.sys, "frozen", True, create=True),
                patch.object(config_module.sys, "executable", str(executable)),
                patch.dict(os.environ, {"LOCALAPPDATA": str(local_app_data)}),
            ):
                store = SettingsStore()
            self.assertEqual(store.get("language"), "pl")
            self.assertEqual(store.get("hotkey"), "f10")
            self.assertEqual(store.path, local_app_data / "VoiceTyper" / "config.json")
            self.assertTrue((install / "config.json").is_file())

    def test_previous_noise_gate_default_is_migrated_to_preserve_quiet_syllables(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps({"noise_gate": 0.006}), encoding="utf-8")
            store = SettingsStore(path)
            self.assertEqual(store.get("noise_gate"), 0.002)

    def test_language_setting_cannot_be_overridden_by_an_old_app_profile(self):
        self.assertEqual(resolve_capture_options(
            {"language": "pl", "format_mode": "plain"},
            {"language": "en", "format_mode": "bullets"},
        ), ("pl", "bullets"))
        self.assertEqual(resolve_capture_options(
            {"language": "en", "format_mode": "code"},
            {"language": "pl", "format_mode": "plain"},
        ), ("en", "plain"))

    def test_small_model_selection_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            store = SettingsStore(path)
            store.set("model", "small")
            reopened = SettingsStore(path)
            self.assertEqual(reopened.get("model"), "small")

    def test_large_turbo_model_selection_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            store = SettingsStore(path)
            store.set("model", "large-v3-turbo")
            reopened = SettingsStore(path)
            self.assertEqual(reopened.get("model"), "large-v3-turbo")
            store.set("model", "parakeet-v3")
            reopened_parakeet = SettingsStore(path)
            self.assertEqual(reopened_parakeet.get("model"), "parakeet-v3")
            store.set("model", "groq-turbo")
            reopened_groq = SettingsStore(path)
            self.assertEqual(reopened_groq.get("model"), "groq-turbo")
            self.assertTrue(reopened_groq.get("gboard_live_typing"))

    def test_history_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(Path(directory) / "config.json")
            store.set("history_enabled", False)
            store.add_history("Do not persist")
            self.assertEqual(store.get("history"), [])

    def test_retention_prunes_old_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            old = time.time() - 10 * 86400
            path.write_text(json.dumps({"history_retention_days": 7,
                                        "history": [{"text": "old", "timestamp": old},
                                                    {"text": "new", "timestamp": time.time()}]}), encoding="utf-8")
            store = SettingsStore(path)
            self.assertEqual([item["text"] for item in store.get("history")], ["new"])

    def test_encrypted_history_is_not_written_as_plaintext(self):
        def protect(raw, *_args):
            return b"locked:" + raw
        def unprotect(blob, *_args):
            return ("VoiceTyper history", blob.removeprefix(b"locked:"))
        fake = types.SimpleNamespace(CryptProtectData=protect, CryptUnprotectData=unprotect)
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"win32crypt": fake}):
            path = Path(directory) / "config.json"
            store = SettingsStore(path)
            store.add_history("secret dictated text")
            store.set("encrypt_history", True)
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn("secret dictated text", raw)
            self.assertIn("history_protected", raw)
            reopened = SettingsStore(path)
            self.assertEqual(reopened.get("history")[0]["text"], "secret dictated text")

    def test_reset_preserves_history_clears_transient_keys_and_does_not_alias_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            store = SettingsStore(path)
            store.set("language", "en")
            store.set("pill_position", [300, 400])
            store.add_history("Keep me")
            store.reset(preserve_keys=("history",))
            self.assertEqual(store.get("language"), "pl")
            self.assertIsNone(store.get("pill_position"))
            self.assertEqual(store.get("history")[0]["text"], "Keep me")
            store.data["replacements"]["foo"] = "bar"
            self.assertEqual(config_module.DEFAULTS["replacements"], {})

    def test_streaming_and_auto_stop_settings_are_sanitized(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(
                '{"streaming_chunks": "bad", "live_insert": true, "auto_stop_silence": true, "auto_stop_seconds": 99}',
                encoding="utf-8",
            )
            store = SettingsStore(path)
            self.assertIs(store.get("streaming_chunks"), True)
            self.assertIs(store.get("live_insert"), True)
            self.assertIs(store.get("auto_stop_silence"), True)
            self.assertEqual(store.get("auto_stop_seconds"), 4.0)
            self.assertIs(store.get("fast_code_updates"), True)


if __name__ == "__main__":
    unittest.main()
