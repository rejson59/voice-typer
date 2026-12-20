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
                '{"streaming_chunks": "bad", "live_insert": true, "auto_stop_silence": true,'
                ' "auto_stop_seconds": 99, "pause_tolerance": "invalid", "auto_gain": "yes", "two_pass_finalize": 123}',
                encoding="utf-8",
            )
            store = SettingsStore(path)
            self.assertIs(store.get("streaming_chunks"), True)
            self.assertIs(store.get("live_insert"), True)
            self.assertIs(store.get("auto_stop_silence"), True)
            self.assertEqual(store.get("auto_stop_seconds"), 6.0)
            self.assertEqual(store.get("pause_tolerance"), "natural")
            self.assertIs(store.get("auto_gain"), True)
            self.assertIs(store.get("two_pass_finalize"), True)
            self.assertIs(store.get("fast_code_updates"), True)
            store.set("pause_tolerance", "long")
            store.set("auto_gain", False)
            store.set("two_pass_finalize", False)
            reloaded = SettingsStore(path)
            self.assertEqual(reloaded.get("pause_tolerance"), "long")
            self.assertIs(reloaded.get("auto_gain"), False)
            self.assertIs(reloaded.get("two_pass_finalize"), False)

    def test_roadmap_settings_deepgram_key_dpapi_and_stats_roundtrip(self):
        def protect(raw, *_args):
            return b"locked:" + raw

        def unprotect(blob, *_args):
            return ("VoiceTyper secret", blob.removeprefix(b"locked:"))

        fake = types.SimpleNamespace(CryptProtectData=protect, CryptUnprotectData=unprotect)
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {"win32crypt": fake}), patch.object(
            config_module.sys, "platform", "win32"
        ):
            path = Path(directory) / "config.json"
            store = SettingsStore(path)
            store.set("model", "deepgram-nova3")
            store.set("deepgram_api_key", "dg_secret_token_999")
            store.set("ai_edit_hotkey", "ctrl+shift+e")
            store.set("ai_polish", True)
            store.set("voice_commands", True)
            store.set("voice_send_command", True)
            store.set("sound_cues", True)
            store.set("duck_audio", True)
            stats = store.record_stats("Cześć to jest test", "deepgram-nova3", 155)
            self.assertEqual(stats["total_dictations"], 1)
            self.assertEqual(stats["total_words"], 4)

            raw = path.read_text(encoding="utf-8")
            self.assertNotIn("dg_secret_token_999", raw)
            self.assertIn("deepgram_api_key_protected", raw)

            reopened = SettingsStore(path)
            self.assertEqual(reopened.get("model"), "deepgram-nova3")
            self.assertEqual(reopened.get("deepgram_api_key"), "dg_secret_token_999")
            self.assertEqual(reopened.get("ai_edit_hotkey"), "ctrl+shift+e")
            self.assertIs(reopened.get("ai_polish"), True)
            self.assertIs(reopened.get("voice_send_command"), True)
            self.assertIs(reopened.get("sound_cues"), True)
            self.assertIs(reopened.get("duck_audio"), True)
            self.assertEqual(reopened.get("stats")["total_words"], 4)

            cleared = reopened.reset_stats()
            self.assertEqual(cleared["total_dictations"], 0)
            self.assertEqual(cleared["total_words"], 0)

    def test_ui_theme_tray_updater_and_window_geometry_persistence_and_sanitization(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            store = SettingsStore(path)
            store.set("theme", "dark")
            store.set("close_to_tray", False)
            store.set("minimize_to_tray", True)
            store.set("start_minimized", False)
            store.set("auto_check_updates", False)
            store.set("update_source_url", "https://updates.example.com/voicetyper.json")
            store.set("window_geometry", {"x": 140, "y": 90, "w": 1020, "h": 710, "maximized": True})

            reopened = SettingsStore(path)
            self.assertEqual(reopened.get("theme"), "dark")
            self.assertIs(reopened.get("close_to_tray"), False)
            self.assertIs(reopened.get("minimize_to_tray"), True)
            self.assertIs(reopened.get("start_minimized"), False)
            self.assertIs(reopened.get("auto_check_updates"), False)
            self.assertEqual(reopened.get("update_source_url"), "https://updates.example.com/voicetyper.json")
            self.assertEqual(
                reopened.get("window_geometry"),
                {"x": 140, "y": 90, "w": 1020, "h": 710, "maximized": True},
            )

            # Corrupt/untrusted values must fall back safely.
            path.write_text(json.dumps({
                "theme": "neon-rainbow",
                "update_source_url": "http://insecure.example.com/manifest.json",
                "window_geometry": {"x": "bad", "y": 10, "w": 50, "h": 50},
            }), encoding="utf-8")
            sanitized = SettingsStore(path)
            self.assertEqual(sanitized.get("theme"), "system")
            self.assertEqual(sanitized.get("update_source_url"), "")
            self.assertIsNone(sanitized.get("window_geometry"))

    def test_package_2b_and_3_settings_defaults_roundtrip_and_sanitization(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            store = SettingsStore(path)
            self.assertEqual(store.get("ai_polish_model"), "llama-3.1-8b-instant")
            self.assertTrue(store.get("remove_fillers"))
            self.assertTrue(store.get("smart_chat_punctuation"))
            self.assertTrue(store.get("smart_spacing"))

            store.set("ai_polish_model", "llama-3.3-70b-versatile")
            store.set("remove_fillers", False)
            store.set("smart_chat_punctuation", False)
            store.set("smart_spacing", False)

            reopened = SettingsStore(path)
            self.assertEqual(reopened.get("ai_polish_model"), "llama-3.3-70b-versatile")
            self.assertFalse(reopened.get("remove_fillers"))
            self.assertFalse(reopened.get("smart_chat_punctuation"))
            self.assertFalse(reopened.get("smart_spacing"))

            path.write_text(json.dumps({"ai_polish_model": "invalid-model"}), encoding="utf-8")
            sanitized = SettingsStore(path)
            self.assertEqual(sanitized.get("ai_polish_model"), "llama-3.1-8b-instant")

    def test_snippets_multi_provider_ai_and_stable_default_channel(self):
        def protect(raw, *_args):
            return b"locked:" + raw

        def unprotect(blob, *_args):
            return ("VoiceTyper secret", blob.removeprefix(b"locked:"))

        fake = types.SimpleNamespace(CryptProtectData=protect, CryptUnprotectData=unprotect)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"win32crypt": fake}), patch.object(
            config_module.sys, "platform", "win32"
        ):
            path = Path(tmp) / "config.json"
            store = SettingsStore(path)
            self.assertEqual(store.get("release_channel"), "stable")
            self.assertEqual(store.get("ai_provider"), "groq")
            self.assertEqual(store.get("snippets"), {})

            store.set("ai_provider", "ollama")
            store.set("ai_base_url", "http://127.0.0.1:11434")
            store.set("ai_custom_model", "qwen2.5:7b")
            store.set("ai_api_key", "local_secret_token")
            store.set("snippets", {"podpis": "Pozdrawiam,\nJan"})

            raw = path.read_text(encoding="utf-8")
            self.assertNotIn("local_secret_token", raw)
            self.assertIn("ai_api_key_protected", raw)

            reopened = SettingsStore(path)
            self.assertEqual(reopened.get("ai_provider"), "ollama")
            self.assertEqual(reopened.get("ai_base_url"), "http://127.0.0.1:11434")
            self.assertEqual(reopened.get("ai_custom_model"), "qwen2.5:7b")
            self.assertEqual(reopened.get("ai_api_key"), "local_secret_token")
            self.assertEqual(reopened.get("snippets"), {"podpis": "Pozdrawiam,\nJan"})

            # Remote insecure HTTP base_url must fall back to safe local default during sanitization.
            path.write_text(
                json.dumps({"ai_provider": "bogus", "ai_base_url": "http://evil.example.com:8080"}),
                encoding="utf-8",
            )
            sanitized = SettingsStore(path)
            self.assertEqual(sanitized.get("ai_provider"), "groq")
            self.assertEqual(sanitized.get("ai_base_url"), "http://127.0.0.1:11434")


if __name__ == "__main__":
    unittest.main()
