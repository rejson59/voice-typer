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

    def test_code_mode_preserves_dots_filenames_and_urls(self):
        self.assertEqual(clean_transcript("self.value", code_mode=True), "self.value")
        self.assertEqual(clean_transcript("main.py", code_mode=True), "main.py")
        self.assertEqual(clean_transcript("foo(a,b) http://localhost:8000", code_mode=True), "foo(a,b) http://localhost:8000")

    def test_preserves_decimals_versions_domains_abbreviations_and_ellipses(self):
        self.assertEqual(clean_transcript("wersja 3.11"), "Wersja 3.11.")
        self.assertEqual(clean_transcript("cena to 19,59"), "Cena to 19,59.")
        self.assertEqual(clean_transcript("pi wynosi 3.14"), "Pi wynosi 3.14.")
        self.assertEqual(clean_transcript("3.14 kg"), "3.14 kg.")
        self.assertEqual(clean_transcript("odwiedź github.com i main.py"), "Odwiedź github.com i main.py.")
        self.assertEqual(clean_transcript("np. kot i tzn. pies"), "Np. kot i tzn. pies.")
        self.assertEqual(clean_transcript("czekam..."), "Czekam...")
        self.assertEqual(clean_transcript("pierwsze zdanie.Drugie zdanie"), "Pierwsze zdanie. Drugie zdanie.")

    def test_time_cues_still_convert_spoken_times(self):
        self.assertEqual(clean_transcript("spotkanie o 8.45"), "Spotkanie o 8:45.")
        self.assertEqual(clean_transcript("spotkanie o 14,30"), "Spotkanie o 14:30.")

    def test_preserves_newlines_before_punctuation(self):
        self.assertEqual(clean_transcript("pierwsza\n.druga"), "Pierwsza\n.Druga.")

    def test_repairs_split_times_decimals_and_spoken_itp_abbreviation(self):
        self.assertEqual(
            clean_transcript("w piątek 8. 45 spotkam się przed 15. 30, a 2, 75 m dalej powiem i, te, pe"),
            "W piątek 8:45 spotkam się przed 15:30, a 2,75 m dalej powiem itp.",
        )

    def test_does_not_turn_decimal_measurements_into_times(self):
        self.assertEqual(clean_transcript("odcinek ma 2, 45 m"), "Odcinek ma 2,45 m.")

    def test_collapses_long_hallucinated_runs_of_the_same_number(self):
        self.assertEqual(clean_transcript("przed 15. 30, potem 30. 30. 30. 30. 30."),
                         "Przed 15:30, potem 30.")

    def test_normalizes_initialism_only_when_spelled_or_cued(self):
        self.assertEqual(clean_transcript("powiem 3 litery ITP"), "Powiem 3 litery itp.")
        self.assertEqual(clean_transcript("skrót ITP"), "Skrót itp.")
        self.assertEqual(clean_transcript("3 litery. ITP"), "3 litery itp.")
        self.assertEqual(clean_transcript("ITP system"), "ITP system.")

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
