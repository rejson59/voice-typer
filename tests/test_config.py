import json
import tempfile
import unittest
from pathlib import Path

from voicetyper.config import SettingsStore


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


if __name__ == "__main__":
    unittest.main()
