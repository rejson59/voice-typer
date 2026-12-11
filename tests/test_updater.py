import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from voicetyper.updater import download_installer, validate_release_url


class FakeResponse:
    def __init__(self, data, url="https://release-assets.githubusercontent.com/asset"):
        self.data = data
        self.position = 0
        self.headers = {"Content-Length": str(len(data))}
        self.url = url

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def geturl(self):
        return self.url

    def read(self, count):
        data = self.data[self.position:self.position + count]
        self.position += len(data)
        return data


class UpdaterTests(unittest.TestCase):
    def test_release_url_is_restricted_to_voice_typer_release_assets(self):
        validate_release_url("https://github.com/rejson59/voice-typer/releases/download/v1/VoiceTyper-Setup.exe")
        for url in (
            "http://github.com/rejson59/voice-typer/releases/download/v1/setup.exe",
            "https://evil.example/rejson59/voice-typer/releases/download/v1/setup.exe",
            "https://github.com.attacker.example/rejson59/voice-typer/releases/download/v1/setup.exe",
            "https://github.com/other/repo/releases/download/v1/setup.exe",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_release_url(url)

    def test_verified_release_download_is_atomically_saved(self):
        data = b"VoiceTyper signed installer bytes"
        digest = hashlib.sha256(data).hexdigest()
        response = FakeResponse(data)
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "VoiceTyper-Setup.exe"
            updates = []
            with patch("voicetyper.updater.urlopen", return_value=response):
                result = download_installer(
                    "https://github.com/rejson59/voice-typer/releases/download/v1/VoiceTyper-Setup.exe",
                    f"sha256:{digest}", destination, updates.append,
                )
            self.assertEqual(result, destination)
            self.assertEqual(destination.read_bytes(), data)
            self.assertFalse(destination.with_name(destination.name + ".part").exists())
            self.assertEqual(updates[-1], 100)

    def test_bad_digest_never_replaces_installer(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "VoiceTyper-Setup.exe"
            destination.write_bytes(b"existing")
            with patch("voicetyper.updater.urlopen", return_value=FakeResponse(b"tampered")):
                with self.assertRaisesRegex(ValueError, "Suma kontrolna"):
                    download_installer(
                        "https://github.com/rejson59/voice-typer/releases/download/v1/VoiceTyper-Setup.exe",
                        "0" * 64, destination,
                    )
            self.assertEqual(destination.read_bytes(), b"existing")
            self.assertFalse(destination.with_name(destination.name + ".part").exists())

    def test_missing_digest_is_rejected_before_network_access(self):
        with patch("voicetyper.updater.urlopen") as open_url:
            with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError, "SHA-256"):
                download_installer(
                    "https://github.com/rejson59/voice-typer/releases/download/v1/VoiceTyper-Setup.exe",
                    "", Path(directory) / "setup.exe",
                )
            open_url.assert_not_called()

    def test_redirect_to_untrusted_domain_is_rejected(self):
        data = b"installer"
        response = FakeResponse(data, "https://attacker.example/installer.exe")
        with patch("voicetyper.updater.urlopen", return_value=response):
            with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError, "zaufaną domenę"):
                download_installer(
                    "https://github.com/rejson59/voice-typer/releases/download/v1/VoiceTyper-Setup.exe",
                    hashlib.sha256(data).hexdigest(), Path(directory) / "setup.exe",
                )


if __name__ == "__main__":
    unittest.main()
