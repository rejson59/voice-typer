import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from voicetyper.ai_polish import (
    detect_app_category,
    polish_transcript_groq,
    rewrite_selection_groq,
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


if __name__ == "__main__":
    unittest.main()
