import unittest

from voicetyper.postprocess import clean_transcript


class TranscriptCleanupTests(unittest.TestCase):
    def test_spacing_and_sentence_case(self):
        self.assertEqual(clean_transcript("  dzień dobry,  jak się masz  "), "Dzień dobry, jak się masz.")

    def test_spoken_punctuation_at_end(self):
        self.assertEqual(clean_transcript("proszę znak zapytania"), "Proszę?")

    def test_punctuation_word_inside_sentence_is_preserved(self):
        self.assertEqual(clean_transcript("kropka leży na stole"), "Kropka leży na stole.")

    def test_spoken_line_break(self):
        self.assertEqual(clean_transcript("pierwsza część nowa linia druga część"), "Pierwsza część\nDruga część.")

    def test_empty_input(self):
        self.assertEqual(clean_transcript(" \n "), "")


if __name__ == "__main__":
    unittest.main()
