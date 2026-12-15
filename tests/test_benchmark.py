import unittest

from voicetyper.benchmark import format_benchmark_report, word_error_rate


class ModelBenchmarkTests(unittest.TestCase):
    def test_wer_ignores_punctuation_and_case(self):
        self.assertEqual(word_error_rate("Dalej jest ten sam interfejs.", "dalej jest ten sam interfejs"), 0.0)

    def test_wer_counts_substitutions_and_insertions(self):
        self.assertEqual(word_error_rate("kot siedzi cicho", "kot bardzo siedzi głośno"), 2 / 3)

    def test_number_formatting_and_phone_grouping_do_not_count_as_word_errors(self):
        self.assertEqual(
            word_error_rate("o 8:45; 1,5 kg; numer 604 218 730", "o 08:45, 1.50 kg, numer 604218730"),
            0.0,
        )

    def test_time_can_be_written_with_a_colon_or_separate_number_groups(self):
        self.assertEqual(word_error_rate("o 8:45", "o 8 45"), 0.0)

    def test_decimal_and_integer_values_remain_distinct(self):
        self.assertEqual(word_error_rate("mam 1,5 kg", "mam 15 kg"), 1 / 3)

    def test_empty_reference_is_safe(self):
        self.assertEqual(word_error_rate("", "coś"), 1.0)

    def test_report_can_exclude_transcripts(self):
        report = format_benchmark_report(
            [{"model": "base", "load_seconds": 2, "inference_seconds": 4,
              "beam_size": 5, "wer": 0.25, "text": "testowy tekst"}], 8, "Intel CPU, RAM 16 GB",
        )
        self.assertIn("WER 25.0%", report)
        self.assertNotIn("testowy tekst", report)
        self.assertIn("RTF 0.50", report)
        self.assertIn("beam 5", report)
        self.assertIn("Tiny i Large Turbo używają beam 1", report)


if __name__ == "__main__":
    unittest.main()
