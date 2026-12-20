from datetime import datetime
import unittest

from voicetyper.snippets import (
    SAMPLE_SNIPPETS,
    apply_voice_snippets,
    expand_template,
    normalize_trigger,
    sanitize_snippets,
)


class SnippetTests(unittest.TestCase):
    def test_normalize_trigger_strips_punctuation_and_whitespace(self):
        self.assertEqual(normalize_trigger("  Podpis   Formalny!  "), "podpis formalny")
        self.assertEqual(normalize_trigger("Notatka ze spotkania."), "notatka ze spotkania")
        self.assertEqual(normalize_trigger("   "), "")

    def test_sanitize_snippets_drops_empty_entries_and_preserves_multiline(self):
        cleaned = sanitize_snippets(
            {
                "  podpis  ": "Pozdrawiam,\nJan",
                "": "ignored",
                "puste": "   ",
                123: "ignored",
            }
        )
        self.assertEqual(cleaned, {"podpis": "Pozdrawiam,\nJan"})

    def test_expand_template_replaces_dynamic_variables(self):
        fixed_now = datetime(2026, 4, 15, 9, 5, 0)
        template = "Data: {data} ({data_pl}) {godzina} rok {rok}\nLink: {schowek}"
        expanded = expand_template(
            template,
            now=fixed_now,
            clipboard_reader=lambda: "https://example.com",
        )
        self.assertEqual(
            expanded,
            "Data: 2026-04-15 (15.04.2026) 09:05 rok 2026\nLink: https://example.com",
        )

    def test_expand_template_english_aliases_work(self):
        fixed_now = datetime(2026, 12, 14, 18, 30, 0)
        expanded = expand_template(
            "{date} {time} {year} {clipboard}",
            now=fixed_now,
            clipboard_reader=lambda: "ABC",
        )
        self.assertEqual(expanded, "2026-12-14 18:30 2026 ABC")

    def test_expand_template_skips_clipboard_reader_when_unused(self):
        called = False

        def fail_if_called():
            nonlocal called
            called = True
            return "secret"

        result = expand_template("Zwykły tekst {rok}", now=datetime(2026, 1, 2, 3, 4), clipboard_reader=fail_if_called)
        self.assertEqual(result, "Zwykły tekst 2026")
        self.assertFalse(called)

    def test_apply_voice_snippets_matches_exact_spoken_phrase_ignoring_case_and_punctuation(self):
        snippets = {"podpis formalny": "Z poważaniem,\nJan Kowalski"}
        text, matched = apply_voice_snippets("Podpis formalny.", snippets)
        self.assertTrue(matched)
        self.assertEqual(text, "Z poważaniem,\nJan Kowalski")

    def test_apply_voice_snippets_does_not_trigger_inside_longer_sentence(self):
        snippets = {"podpis formalny": "Z poważaniem,\nJan Kowalski"}
        text, matched = apply_voice_snippets("Dodaj mój podpis formalny na końcu", snippets)
        self.assertFalse(matched)
        self.assertEqual(text, "Dodaj mój podpis formalny na końcu")

    def test_sample_snippets_are_valid(self):
        cleaned = sanitize_snippets(SAMPLE_SNIPPETS)
        self.assertGreaterEqual(len(cleaned), 3)


if __name__ == "__main__":
    unittest.main()
