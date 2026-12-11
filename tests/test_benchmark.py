import unittest

from voicetyper.benchmark import format_benchmark_report, word_error_rate


class ModelBenchmarkTests(unittest.TestCase):
    def test_wer_ignores_punctuation_and_case(self):
        self.assertEqual(word_error_rate("Dalej jest ten sam interfejs.", "dalej jest ten sam interfejs"), 0.0)

    def test_wer_counts_substitutions_and_insertions(self):
        self.assertEqual(word_error_rate("kot siedzi cicho", "kot bardzo siedzi głośno"), 2 / 3)

    def test_empty_reference_is_safe(self):
        self.assertEqual(word_error_rate("", "coś"), 1.0)

    def test_report_can_exclude_transcripts(self):
        report = format_benchmark_report(
            [{"model": "base", "load_seconds": 2, "inference_seconds": 4,
              "wer": 0.25, "text": "testowy tekst"}], 8, "Intel CPU, RAM 16 GB",
        )
        self.assertIn("WER 25.0%", report)
        self.assertNotIn("testowy tekst", report)
        self.assertIn("RTF 0.50", report)


if __name__ == "__main__":
    unittest.main()
