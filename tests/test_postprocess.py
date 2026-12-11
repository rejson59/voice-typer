import unittest

from voicetyper.postprocess import apply_customizations, apply_format, clean_transcript


class TranscriptCleanupTests(unittest.TestCase):
    def test_spacing_and_sentence_case(self):
        self.assertEqual(clean_transcript("  dzień dobry,  jak się masz  "), "Dzień dobry, jak się masz.")

    def test_spoken_punctuation_at_end(self):
        self.assertEqual(clean_transcript("proszę znak zapytania"), "Proszę?")

    def test_punctuation_word_inside_sentence_is_preserved(self):
        self.assertEqual(clean_transcript("kropka leży na stole"), "Kropka leży na stole.")

    def test_spoken_comma_before_conjunction_is_converted(self):
        self.assertEqual(clean_transcript("Ala ma kota przecinek i psa kropka"), "Ala ma kota, i psa.")

    def test_spoken_line_break(self):
        self.assertEqual(clean_transcript("pierwsza część nowa linia druga część"), "Pierwsza część\nDruga część.")

    def test_code_mode_preserves_case_and_does_not_add_period(self):
        self.assertEqual(clean_transcript("print nowa linia userName", code_mode=True), "print\nuserName")

    def test_custom_phrase_replacement_is_case_insensitive_and_boundary_safe(self):
        self.assertEqual(
            apply_customizations("mój projekt; projektowy plik", {"mój projekt": "VoiceTyper", "projekt": "app"}),
            "VoiceTyper; projektowy plik",
        )

    def test_bullet_format(self):
        self.assertEqual(apply_format("pierwszy\ndrugi", "bullets"), "• pierwszy\n• drugi")

    def test_empty_input(self):
        self.assertEqual(clean_transcript(" \n "), "")


if __name__ == "__main__":
    unittest.main()
