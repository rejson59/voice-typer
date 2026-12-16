import unittest

from voicetyper.stats import (
    empty_stats,
    format_model_latency_summary,
    format_saved_time,
    record_dictation_stats,
    sanitize_stats,
)


class StatsTests(unittest.TestCase):
    def test_record_dictation_stats_accumulates_words_time_and_model_latency(self):
        stats = empty_stats()
        stats = record_dictation_stats(
            stats,
            text="To jest dziewięć słów w zdaniu testowym dla VoiceTyper.",
            model_name="parakeet-v3",
            latency_ms=200,
        )
        stats = record_dictation_stats(
            stats,
            text="Kolejne pięć słów tutaj dziś.",
            model_name="parakeet-v3",
            latency_ms=400,
        )
        stats = record_dictation_stats(
            stats,
            text="Szybki test chmury",
            model_name="deepgram-nova3",
            latency_ms=140,
        )
        # Empty / punctuation-only text does not inflate counters.
        stats = record_dictation_stats(stats, text="   ...  ", model_name="parakeet-v3", latency_ms=50)

        self.assertEqual(stats["total_dictations"], 3)
        self.assertEqual(stats["total_words"], 9 + 5 + 3)
        self.assertGreater(stats["saved_seconds"], 0.0)
        self.assertEqual(stats["model_latency"]["parakeet-v3"]["count"], 2)
        self.assertEqual(stats["model_latency"]["parakeet-v3"]["avg_ms"], 300)
        self.assertEqual(stats["model_latency"]["deepgram-nova3"]["avg_ms"], 140)

    def test_sanitize_stats_drops_corrupt_values(self):
        clean = sanitize_stats({
            "total_dictations": -5,
            "total_words": "bad",
            "saved_seconds": -10,
            "model_latency": {
                "parakeet-v3": {"count": 2, "avg_ms": 250},
                "zero": {"count": 0, "avg_ms": 100},
                "broken": "nope",
            },
        })
        self.assertEqual(clean["total_dictations"], 0)
        self.assertEqual(clean["total_words"], 0)
        self.assertEqual(clean["saved_seconds"], 0.0)
        self.assertIn("parakeet-v3", clean["model_latency"])
        self.assertNotIn("zero", clean["model_latency"])
        self.assertNotIn("broken", clean["model_latency"])

    def test_format_helpers_cover_seconds_minutes_hours_and_latency(self):
        self.assertEqual(format_saved_time(42), "42 s")
        self.assertEqual(format_saved_time(180), "3 min")
        self.assertEqual(format_saved_time(3600), "1 godz.")
        self.assertEqual(format_saved_time(3900), "1 godz. 5 min")

        self.assertIn("Brak", format_model_latency_summary(empty_stats()))
        stats = record_dictation_stats(empty_stats(), text="test słowo", model_name="parakeet-v3", latency_ms=185)
        summary = format_model_latency_summary(stats)
        self.assertIn("parakeet-v3: 185 ms (1×)", summary)


if __name__ == "__main__":
    unittest.main()
