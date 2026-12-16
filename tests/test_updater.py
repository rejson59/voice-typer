import hashlib
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request

from voicetyper.updater import (
    _SafeRedirectHandler,
    _build_handoff_script,
    _build_restart_script,
    download_installer,
    fetch_manifest_update,
    fetch_releases,
    format_update_error,
    parse_semver,
    select_latest_release,
    validate_release_url,
)


class FakeResponse:
    def __init__(self, data, url="https://release-assets.githubusercontent.com/asset", headers=None):
        self.data = data
        self.position = 0
        self.headers = {"Content-Length": str(len(data))} if headers is None else headers
        self.url = url

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def geturl(self):
        return self.url

    def read(self, count=-1):
        if count is None or count < 0:
            data = self.data[self.position:]
        else:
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

    def test_redirect_handler_blocks_untrusted_hop_before_following(self):
        handler = _SafeRedirectHandler()
        req = Request("https://github.com/rejson59/voice-typer/releases/download/v1/VoiceTyper-Setup.exe")
        with self.assertRaisesRegex(ValueError, "zaufaną domenę"):
            handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example/payload.exe")
        with self.assertRaisesRegex(ValueError, "zaufaną domenę"):
            handler.redirect_request(req, None, 302, "Found", {}, "http://objects.githubusercontent.com/payload.exe")
        allowed = handler.redirect_request(
            req, None, 302, "Found", {}, "https://objects.githubusercontent.com/valid-asset",
        )
        self.assertEqual(allowed.full_url, "https://objects.githubusercontent.com/valid-asset")

    def test_malformed_content_length_does_not_crash_download(self):
        data = b"VoiceTyper signed installer bytes"
        digest = hashlib.sha256(data).hexdigest()
        response = FakeResponse(data, headers={"Content-Length": "not-a-number"})
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "VoiceTyper-Setup.exe"
            with patch("voicetyper.updater.urlopen", return_value=response):
                result = download_installer(
                    "https://github.com/rejson59/voice-typer/releases/download/v1/VoiceTyper-Setup.exe",
                    f"sha256:{digest}", destination,
                )
            self.assertEqual(result.read_bytes(), data)

    def test_select_latest_release_picks_highest_build_regardless_of_api_order(self):
        releases = [
            {
                "tag_name": "voicetyper-windows-6",
                "draft": False,
                "prerelease": True,
                "assets": [{"name": "VoiceTyper-Setup.exe", "browser_download_url": "https://github.com/rejson59/voice-typer/releases/download/voicetyper-windows-6/VoiceTyper-Setup.exe", "digest": "sha256:" + "a" * 64}],
            },
            {
                "tag_name": "voicetyper-windows-34",
                "draft": False,
                "prerelease": True,
                "assets": [{"name": "VoiceTyper-Setup.exe", "browser_download_url": "https://github.com/rejson59/voice-typer/releases/download/voicetyper-windows-34/VoiceTyper-Setup.exe", "digest": "sha256:" + "b" * 64}],
            },
            {
                "tag_name": "voicetyper-windows-20",
                "draft": False,
                "prerelease": False,
                "assets": [{"name": "VoiceTyper-Setup.exe", "browser_download_url": "https://github.com/rejson59/voice-typer/releases/download/voicetyper-windows-20/VoiceTyper-Setup.exe", "digest": "sha256:" + "c" * 64}],
            },
            {
                "tag_name": "voicetyper-windows-99",
                "draft": True,
                "prerelease": False,
                "assets": [{"name": "VoiceTyper-Setup.exe", "browser_download_url": "https://github.com/rejson59/voice-typer/releases/download/voicetyper-windows-99/VoiceTyper-Setup.exe", "digest": "sha256:" + "d" * 64}],
            },
        ]
        preview = select_latest_release(releases, current_build=0, include_prerelease=True)
        self.assertEqual(preview["build_number"], 34)
        stable = select_latest_release(releases, current_build=0, include_prerelease=False)
        self.assertEqual(stable["build_number"], 20)
        self.assertIsNone(select_latest_release(releases, current_build=34, include_prerelease=True))

    def test_fetch_releases_handles_missing_stable_release_404(self):
        error = urllib.error.HTTPError(
            "https://api.github.com/repos/rejson59/voice-typer/releases/latest",
            404, "Not Found", {}, io.BytesIO(b"{}"),
        )
        with patch("urllib.request.urlopen", side_effect=error):
            self.assertEqual(fetch_releases(include_prerelease=False), [])

        payload = json.dumps({"tag_name": "voicetyper-windows-40"}).encode("utf-8")
        with patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
            self.assertEqual(fetch_releases(include_prerelease=False), [{"tag_name": "voicetyper-windows-40"}])

    def test_handoff_script_has_wait_timeout_and_cleans_up_installer(self):
        script = _build_handoff_script(Path("/tmp/VoiceTyper-Setup.exe"), 1234, Path("/tmp/VoiceTyper.exe"))
        self.assertIn("$remaining=150;", script)
        self.assertIn("Remove-Item -LiteralPath $setup", script)

    def test_restart_script_waits_for_pid_and_relaunches_app(self):
        script = _build_restart_script(4321, Path("/tmp/VoiceTyper.exe"))
        self.assertIn("$target=4321;", script)
        self.assertIn("Start-Process -FilePath", script)
        self.assertNotIn("VoiceTyper-Setup.exe", script)

    def test_parse_semver_and_format_update_error(self):
        self.assertEqual(parse_semver("1.2.3"), (1, 2, 3))
        self.assertEqual(parse_semver("v2.10.4-rc1"), (2, 10, 4))
        self.assertGreater(parse_semver("1.10.0"), parse_semver("1.2.9"))

        rate_limit = urllib.error.HTTPError("https://api.github.com/...", 429, "Too Many Requests", {}, io.BytesIO(b""))
        self.assertIn("limit", format_update_error(rate_limit).lower())

        not_found = urllib.error.HTTPError("https://example.com/manifest.json", 404, "Not Found", {}, io.BytesIO(b""))
        self.assertIn("404", format_update_error(not_found))

        offline = urllib.error.URLError("Name or service not known")
        self.assertIn("połączenia", format_update_error(offline).lower())

        timed_out = TimeoutError("timed out")
        self.assertIn("czas", format_update_error(timed_out).lower())

    def test_select_latest_release_extracts_changelog_notes(self):
        releases = [
            {
                "tag_name": "voicetyper-windows-70",
                "draft": False,
                "prerelease": False,
                "body": "- Dark mode\n- Faster live typing",
                "assets": [{
                    "name": "VoiceTyper-Setup.exe",
                    "browser_download_url": "https://github.com/rejson59/voice-typer/releases/download/voicetyper-windows-70/VoiceTyper-Setup.exe",
                    "digest": "sha256:" + "a" * 64,
                }],
            },
        ]
        chosen = select_latest_release(releases, current_build=60, include_prerelease=False)
        self.assertIsNotNone(chosen)
        self.assertIn("Dark mode", chosen["notes"])

    def test_fetch_manifest_update_detects_newer_version_and_validates_https(self):
        manifest = json.dumps({
            "version": "1.2.0",
            "build": 75,
            "url": "https://github.com/rejson59/voice-typer/releases/download/voicetyper-windows-75/VoiceTyper-Setup.exe",
            "sha256": "e" * 64,
            "notes": "Nowy minimalistyczny interfejs i tryb ciemny.",
        }).encode("utf-8")

        with patch("urllib.request.urlopen", return_value=FakeResponse(manifest, url="https://updates.example.com/latest.json")):
            candidate = fetch_manifest_update(
                "https://updates.example.com/latest.json",
                current_version="1.0.0",
                current_build=60,
            )
            self.assertIsNotNone(candidate)
            self.assertEqual(candidate["version"], "1.2.0")
            self.assertEqual(candidate["digest"], "sha256:" + "e" * 64)
            self.assertIn("tryb ciemny", candidate["notes"])

        # Already up to date -> returns None
        with patch("urllib.request.urlopen", return_value=FakeResponse(manifest, url="https://updates.example.com/latest.json")):
            self.assertIsNone(
                fetch_manifest_update(
                    "https://updates.example.com/latest.json",
                    current_version="1.2.0",
                    current_build=75,
                )
            )

        with self.assertRaises(ValueError):
            fetch_manifest_update("http://insecure.example.com/latest.json", current_version="1.0.0")


if __name__ == "__main__":
    unittest.main()
