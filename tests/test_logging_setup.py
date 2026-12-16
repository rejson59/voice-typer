import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from voicetyper import logging_setup


class LoggingSetupTests(unittest.TestCase):
    def _close_logging(self):
        logger = logging.getLogger("voicetyper")
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass
        logging_setup._ACTIVE_HANDLER = None
        logging_setup._ACTIVE_LOG_PATH = None

    def tearDown(self):
        self._close_logging()

    def test_redact_sensitive_masks_api_keys_and_bearer_tokens(self):
        sample = (
            "Groq failed with key gsk_1234567890abcdefghijklmnop "
            "and header Authorization: Bearer secret_token_value_999 "
            "plus deepgram Token dg_secret_abcdef123456 "
            "and api_key=my_private_key_12345"
        )
        redacted = logging_setup.redact_sensitive(sample)
        self.assertNotIn("gsk_1234567890abcdefghijklmnop", redacted)
        self.assertNotIn("secret_token_value_999", redacted)
        self.assertNotIn("dg_secret_abcdef123456", redacted)
        self.assertNotIn("my_private_key_12345", redacted)
        self.assertIn("[REDACTED]", redacted)

        clean = "Model tiny loaded in 0.42s on CPU"
        self.assertEqual(logging_setup.redact_sensitive(clean), clean)

    def test_setup_logging_writes_rotating_redacted_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                log_dir = Path(tmp) / "logs"
                created = logging_setup.setup_logging(
                    log_dir=log_dir,
                    max_bytes=4096,
                    backup_count=2,
                    install_hooks=False,
                )
                self.assertEqual(created, log_dir / logging_setup.LOG_FILE_NAME)
                logger = logging_setup.get_logger("test")
                for idx in range(70):
                    logger.warning("Event %d with gsk_supersecretkey1234567890 %s", idx, "x" * 60)
                for handler in logging.getLogger("voicetyper").handlers:
                    handler.flush()

                self.assertTrue(created.exists())
                rotated = Path(f"{created}.1")
                self.assertTrue(rotated.exists(), "Expected rotating backup file to be created")
                content = created.read_text(encoding="utf-8") + rotated.read_text(encoding="utf-8")
                self.assertNotIn("gsk_supersecretkey1234567890", content)
                self.assertIn("[REDACTED]", content)
                self.assertIn("WARNING", content)
            finally:
                # Close Windows file handles before TemporaryDirectory cleans up tmp.
                self._close_logging()

    def test_setup_logging_falls_back_gracefully_on_unwritable_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                # Create a regular file where a parent directory is expected so mkdir fails.
                blocker = Path(tmp) / "not-a-dir"
                blocker.write_text("x", encoding="utf-8")
                bad_dir = blocker / "logs"
                result = logging_setup.setup_logging(log_dir=bad_dir, install_hooks=False)
                self.assertIsNone(result)
                logger = logging_setup.get_logger("fallback")
                # Must never raise even when disk logging cannot be opened.
                logger.error("Safe fallback message")
            finally:
                self._close_logging()

    def test_open_log_helpers_return_false_when_os_launch_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "voicetyper.log"
            with patch.object(logging_setup.sys, "platform", "linux"), \
                 patch.object(logging_setup.subprocess, "Popen", side_effect=OSError("no xdg-open")):
                self.assertFalse(logging_setup.open_log_file(target))
                self.assertFalse(logging_setup.open_log_folder(target))

    def test_ensure_stdio_streams_replaces_none_streams_for_windowed_exe(self):
        with patch.object(logging_setup.sys, "stdout", None), \
             patch.object(logging_setup.sys, "stderr", None), \
             patch.object(logging_setup.sys, "__stdout__", None), \
             patch.object(logging_setup.sys, "__stderr__", None):
            logging_setup.ensure_stdio_streams()
            self.assertIsNotNone(logging_setup.sys.stdout)
            self.assertIsNotNone(logging_setup.sys.stderr)
            self.assertEqual(logging_setup.sys.stdout.write("hello"), 5)
            self.assertEqual(logging_setup.sys.stderr.write("progress"), 8)
            logging_setup.sys.stderr.flush()
            self.assertFalse(logging_setup.sys.stderr.isatty())


if __name__ == "__main__":
    unittest.main()
