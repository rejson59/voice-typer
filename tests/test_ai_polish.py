import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from voicetyper.ai_polish import (
    detect_app_category,
    discover_ollama_models,
    discover_openai_models,
    is_ai_provider_configured,
    polish_transcript,
    polish_transcript_groq,
    rewrite_selection,
    rewrite_selection_groq,
    validate_ai_base_url,
)


class _FakeResponse:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class AiPolishTests(unittest.TestCase):
    def test_detect_app_category_maps_known_apps(self):
        self.assertEqual(detect_app_category("Slack.exe"), "chat")
        self.assertEqual(detect_app_category("Discord.exe"), "chat")
        self.assertEqual(detect_app_category("ms-teams.exe"), "chat")
        self.assertEqual(detect_app_category("OUTLOOK.EXE"), "email")
        self.assertEqual(detect_app_category("thunderbird.exe"), "email")
        self.assertEqual(detect_app_category("Code.exe"), "code")
        self.assertEqual(detect_app_category("WindowsTerminal.exe"), "code")
        self.assertEqual(detect_app_category("WINWORD.EXE"), "document")
        self.assertEqual(detect_app_category("Obsidian.exe"), "document")
        self.assertEqual(detect_app_category("notepad.exe"), "default")
        self.assertEqual(detect_app_category(""), "default")

    def test_polish_transcript_groq_sends_category_prompt_and_returns_cleaned(self):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            captured["body"] = json.loads(req.data.decode("utf-8"))
            captured["timeout"] = timeout
            return _FakeResponse(
                {"choices": [{"message": {"content": '"Spotkamy się o 15:00."'}}]}
            )

        with patch("voicetyper.ai_polish.ai_urlopen", side_effect=fake_urlopen):
            out = polish_transcript_groq(
                "yyy spotkamy się o 14 nie o 15",
                "gsk_test_key",
                language="pl",
                app_category="email",
            )

        self.assertEqual(out, "Spotkamy się o 15:00.")
        self.assertEqual(captured["auth"], "Bearer gsk_test_key")
        self.assertEqual(captured["body"]["model"], "llama-3.1-8b-instant")
        system_msg = captured["body"]["messages"][0]["content"]
        self.assertIn("email", system_msg.lower())

    def test_polish_requires_key_and_handles_empty_text(self):
        self.assertEqual(polish_transcript_groq("   ", "gsk_key"), "")
        with self.assertRaises(ValueError):
            polish_transcript_groq("tekst", "")

    def test_rewrite_selection_groq_returns_rewritten_and_maps_errors(self):
        with patch(
            "voicetyper.ai_polish.ai_urlopen",
            return_value=_FakeResponse(
                {"choices": [{"message": {"content": "Szanowni Państwo, proszę o potwierdzenie."}}]}
            ),
        ):
            out = rewrite_selection_groq(
                "hej potwierdź to",
                "napisz bardziej formalnie",
                "gsk_key",
                app_category="email",
            )
        self.assertEqual(out, "Szanowni Państwo, proszę o potwierdzenie.")

        with self.assertRaises(ValueError):
            rewrite_selection_groq("hej", "popraw", "")

        err_401 = HTTPError("https://api.groq.com", 401, "Unauthorized", {}, io.BytesIO(b"bad key"))
        with patch("voicetyper.ai_polish.ai_urlopen", side_effect=err_401):
            with self.assertRaises(RuntimeError) as ctx:
                rewrite_selection_groq("hej", "popraw", "gsk_bad")
        self.assertIn("401", str(ctx.exception))

    def test_detect_app_category_inspects_browser_tab_titles(self):
        self.assertEqual(detect_app_category("chrome.exe", "Skrzynka odbiorcza - Gmail - Google Chrome"), "email")
        self.assertEqual(detect_app_category("msedge.exe", "#general | Slack - Microsoft Edge"), "chat")
        self.assertEqual(detect_app_category("firefox.exe", "Pull requests · rejson59/voice-typer · GitHub"), "code")
        self.assertEqual(detect_app_category("brave.exe", "Plan sprintu - Dokumenty Google"), "document")
        self.assertEqual(detect_app_category("chrome.exe", "Wikipedia, wolna encyklopedia"), "default")
        self.assertEqual(detect_app_category("chrome.exe", ""), "default")

    def test_polish_and_rewrite_pass_selected_model_and_dictionary_terms(self):
        captured = []

        def fake_urlopen(req, timeout=None):
            captured.append(json.loads(req.data.decode("utf-8")))
            return _FakeResponse({"choices": [{"message": {"content": "VoiceTyper działa na PySide6."}}]})

        with patch("voicetyper.ai_polish.ai_urlopen", side_effect=fake_urlopen):
            polish_transcript_groq(
                "voicetyper działa na pyside",
                "gsk_key",
                model="llama-3.3-70b-versatile",
                context_terms=["VoiceTyper", "PySide6", "VoiceTyper"],
            )
            rewrite_selection_groq(
                "tekst",
                "popraw",
                "gsk_key",
                model="unknown-model-name",
                context_terms=["Supabase"],
            )

        self.assertEqual(captured[0]["model"], "llama-3.3-70b-versatile")
        self.assertIn("VoiceTyper, PySide6", captured[0]["messages"][0]["content"])
        self.assertEqual(captured[1]["model"], "llama-3.1-8b-instant")
        self.assertIn("Supabase", captured[1]["messages"][0]["content"])

    def test_validate_ai_base_url_allows_localhost_http_and_remote_https_only(self):
        self.assertEqual(validate_ai_base_url("http://127.0.0.1:11434/"), "http://127.0.0.1:11434")
        self.assertEqual(validate_ai_base_url("http://localhost:1234/v1/"), "http://localhost:1234/v1")
        self.assertEqual(validate_ai_base_url("https://openrouter.ai/api/v1"), "https://openrouter.ai/api/v1")
        with self.assertRaises(ValueError):
            validate_ai_base_url("http://remote-server.example.com:11434")
        with self.assertRaises(ValueError):
            validate_ai_base_url("ftp://127.0.0.1:11434")

    def test_is_ai_provider_configured(self):
        self.assertFalse(is_ai_provider_configured({"ai_provider": "groq", "groq_api_key": ""}))
        self.assertTrue(is_ai_provider_configured({"ai_provider": "groq", "groq_api_key": "gsk_123"}))
        self.assertFalse(is_ai_provider_configured({"ai_provider": "ollama", "ai_custom_model": ""}))
        self.assertTrue(
            is_ai_provider_configured(
                {"ai_provider": "ollama", "ai_base_url": "http://127.0.0.1:11434", "ai_custom_model": "qwen2.5:7b"}
            )
        )
        self.assertFalse(
            is_ai_provider_configured(
                {
                    "ai_provider": "openai_compatible",
                    "ai_base_url": "https://openrouter.ai/api/v1",
                    "ai_custom_model": "mistral",
                    "ai_api_key": "",
                }
            )
        )
        self.assertTrue(
            is_ai_provider_configured(
                {
                    "ai_provider": "openai_compatible",
                    "ai_base_url": "https://openrouter.ai/api/v1",
                    "ai_custom_model": "mistral",
                    "ai_api_key": "sk-or-123",
                }
            )
        )
        self.assertTrue(
            is_ai_provider_configured(
                {
                    "ai_provider": "openai_compatible",
                    "ai_base_url": "http://127.0.0.1:1234/v1",
                    "ai_custom_model": "mistral-7b",
                }
            )
        )

    def test_polish_and_rewrite_support_local_ollama_without_api_key(self):
        captured = []

        def fake_urlopen(req, timeout=None):
            captured.append((req.full_url, req.get_header("Authorization"), json.loads(req.data.decode("utf-8"))))
            return _FakeResponse({"message": {"content": "Gotowe lokalnie."}})

        ollama_cfg = {
            "ai_provider": "ollama",
            "ai_base_url": "http://127.0.0.1:11434",
            "ai_custom_model": "qwen2.5:7b",
        }
        with patch("voicetyper.ai_polish.ai_urlopen", side_effect=fake_urlopen):
            out = polish_transcript("yyy gotowe lokalnie", ollama_cfg)
            rewritten = rewrite_selection("hej", "napisz grzecznie", ollama_cfg)

        self.assertEqual(out, "Gotowe lokalnie.")
        self.assertEqual(rewritten, "Gotowe lokalnie.")
        self.assertEqual(captured[0][0], "http://127.0.0.1:11434/api/chat")
        self.assertIsNone(captured[0][1])
        self.assertEqual(captured[0][2]["model"], "qwen2.5:7b")
        self.assertIs(captured[0][2]["stream"], False)

    def test_discover_ollama_and_openai_models(self):
        with patch(
            "voicetyper.ai_polish.ai_urlopen",
            return_value=_FakeResponse({"models": [{"name": "qwen2.5:7b"}, {"name": "llama3.2:3b"}]}),
        ):
            self.assertEqual(discover_ollama_models("http://127.0.0.1:11434"), ["qwen2.5:7b", "llama3.2:3b"])

        with patch(
            "voicetyper.ai_polish.ai_urlopen",
            return_value=_FakeResponse({"data": [{"id": "mistral-7b"}, {"id": "gemma-2"}]}),
        ):
            self.assertEqual(discover_openai_models("http://127.0.0.1:1234/v1"), ["mistral-7b", "gemma-2"])


if __name__ == "__main__":
    unittest.main()
