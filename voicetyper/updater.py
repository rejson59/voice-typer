"""Verified release downloads and per-user installer handoff for Windows."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.request import HTTPRedirectHandler, Request, build_opener

_REPO = "rejson59/voice-typer"
_RELEASE_PREFIX = f"/{_REPO}/releases/download/"
_ALLOWED_HOSTS = {"github.com"}
_ALLOWED_DOWNLOAD_HOSTS = {
    "github.com",
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
}
_MAX_INSTALLER_BYTES = 512 * 1024 * 1024
_ASSET_NAME = "VoiceTyper-Setup.exe"
_TAG_PREFIX = "voicetyper-windows-"
DEFAULT_UPDATE_SOURCE_URL = f"https://api.github.com/repos/{_REPO}/releases"


def parse_semver(version: str) -> tuple[int, ...]:
    """Parse a semantic version string such as '1.2.3' or 'v1.2.3' into an integer tuple."""
    cleaned = str(version or "").strip().lstrip("vV")
    parts = []
    for token in cleaned.split("."):
        digits = ""
        for ch in token:
            if ch.isdigit():
                digits += ch
            else:
                break
        if digits:
            parts.append(int(digits))
    return tuple(parts) if parts else (0,)


def format_update_error(exc: Exception) -> str:
    """Turn network, rate-limit, and verification exceptions into concise Polish user messages."""
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (403, 429):
            return "Przekroczono chwilowy limit zapytań serwera aktualizacji (HTTP 403/429). Spróbuj później."
        if exc.code == 404:
            return "Nie znaleziono źródła aktualizacji (HTTP 404)."
        return f"Serwer aktualizacji zwrócił błąd HTTP {exc.code}."
    if isinstance(exc, urllib.error.URLError):
        return "Brak połączenia z serwerem aktualizacji. Sprawdź dostęp do internetu."
    if isinstance(exc, TimeoutError):
        return "Przekroczono czas oczekiwania na odpowiedź serwera aktualizacji."
    if isinstance(exc, json.JSONDecodeError):
        return "Manifest aktualizacji ma nieprawidłowy format JSON."
    text = str(exc).strip()
    return text if text else "Nie udało się sprawdzić aktualizacji."


def validate_release_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in _ALLOWED_HOSTS
        or not parsed.path.startswith(_RELEASE_PREFIX)
        or parsed.username
        or parsed.password
    ):
        raise ValueError("Nieprawidłowy adres instalatora VoiceTyper.")


def validate_download_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in _ALLOWED_DOWNLOAD_HOSTS
        or parsed.username
        or parsed.password
    ):
        raise ValueError("Pobieranie aktualizacji opuściło zaufaną domenę GitHub.")


class _SafeRedirectHandler(HTTPRedirectHandler):
    """Reject redirects to untrusted hosts or non-HTTPS schemes before connecting."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        validate_download_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


_OPENER = build_opener(_SafeRedirectHandler())


def urlopen(request: Request, timeout: int = 30):
    return _OPENER.open(request, timeout=timeout)


def _parse_build_number(tag: str) -> int | None:
    if not isinstance(tag, str) or not tag.startswith(_TAG_PREFIX):
        return None
    suffix = tag.removeprefix(_TAG_PREFIX)
    if not suffix.isdigit():
        return None
    return int(suffix)


def select_latest_release(
    releases: list[dict[str, Any]],
    current_build: int,
    include_prerelease: bool,
) -> dict[str, Any] | None:
    """Return the highest-numbered eligible release newer than ``current_build``."""
    best: dict[str, Any] | None = None
    best_number = int(current_build)
    for release in releases:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        if not include_prerelease and release.get("prerelease"):
            continue
        number = _parse_build_number(release.get("tag_name", ""))
        if number is None or number <= best_number:
            continue
        asset = next(
            (item for item in release.get("assets", []) if isinstance(item, dict) and item.get("name") == _ASSET_NAME),
            None,
        )
        if not asset:
            continue
        best_number = number
        best = {
            "build_number": number,
            "tag_name": release.get("tag_name", ""),
            "version": release.get("name") or release.get("tag_name", ""),
            "notes": str(release.get("body") or "").strip(),
            "url": asset.get("browser_download_url", ""),
            "digest": asset.get("digest") or "",
        }
    return best


def fetch_manifest_update(
    manifest_url: str,
    current_version: str,
    current_build: int = 0,
    timeout: int = 8,
) -> dict[str, Any] | None:
    """Check an optional custom HTTPS JSON update manifest.

    Expected JSON keys: ``version`` (str), optional ``build_number`` (int),
    ``download_url`` (or ``url``), ``sha256`` (or ``digest``), and optional ``notes`` (str).
    """
    parsed = urllib.parse.urlparse(manifest_url.strip())
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Adres źródła aktualizacji musi zaczynać się od https://.")
    headers = {"User-Agent": "VoiceTyper-UpdateChecker", "Accept": "application/json"}
    with urllib.request.urlopen(Request(manifest_url.strip(), headers=headers), timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Manifest aktualizacji musi być obiektem JSON.")
    remote_version = str(payload.get("version") or "").strip()
    remote_build = int(payload.get("build_number") or 0)
    download_url = str(payload.get("download_url") or payload.get("url") or "").strip()
    digest = str(payload.get("sha256") or payload.get("digest") or "").strip()
    notes = str(payload.get("notes") or payload.get("changelog") or "").strip()
    if not download_url:
        raise ValueError("Manifest aktualizacji nie zawiera adresu instalatora.")
    validate_release_url(download_url)

    newer_by_build = remote_build > int(current_build) and remote_build > 0
    newer_by_ver = bool(remote_version) and parse_semver(remote_version) > parse_semver(current_version)
    if not (newer_by_build or newer_by_ver):
        return None
    return {
        "build_number": remote_build,
        "tag_name": remote_version or f"build-{remote_build}",
        "version": remote_version or f"build {remote_build}",
        "notes": notes,
        "url": download_url,
        "digest": digest if digest.startswith("sha256:") else (f"sha256:{digest}" if digest else ""),
    }


def fetch_releases(include_prerelease: bool, per_page: int = 100, timeout: int = 8) -> list[dict[str, Any]]:
    """Fetch candidate GitHub releases without losing stable releases behind prereleases."""
    headers = {"User-Agent": "VoiceTyper-UpdateChecker", "Accept": "application/vnd.github+json"}
    if not include_prerelease:
        latest_url = f"https://api.github.com/repos/{_REPO}/releases/latest"
        try:
            with urllib.request.urlopen(Request(latest_url, headers=headers), timeout=timeout) as response:
                latest = json.loads(response.read().decode("utf-8"))
                return [latest] if isinstance(latest, dict) else []
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return []
            raise

    list_url = f"https://api.github.com/repos/{_REPO}/releases?per_page={max(1, min(100, int(per_page)))}"
    with urllib.request.urlopen(Request(list_url, headers=headers), timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
        return payload if isinstance(payload, list) else []


def _parse_content_length(header_value: str | None) -> int | None:
    if header_value is None:
        return None
    try:
        parsed = int(str(header_value).strip())
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def download_installer(
    url: str,
    digest: str,
    destination: Path,
    progress: Callable[[int], None] | None = None,
    max_bytes: int = _MAX_INSTALLER_BYTES,
) -> Path:
    """Download a GitHub release installer and require its published SHA-256 digest."""
    validate_release_url(url)
    expected = digest.removeprefix("sha256:").lower()
    if len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
        raise ValueError("Wydanie nie zawiera poprawnej sumy SHA-256; aktualizacja została zablokowana.")

    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".part")
    hasher = hashlib.sha256()
    received = 0
    try:
        request = Request(url, headers={"User-Agent": "VoiceTyper-Updater", "Accept": "application/octet-stream"})
        with urlopen(request, timeout=30) as response, temporary.open("wb") as output:
            validate_download_url(response.geturl())
            total_length = _parse_content_length(response.headers.get("Content-Length"))
            if total_length is not None and total_length > max_bytes:
                raise ValueError("Instalator przekracza dozwolony rozmiar.")
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                received += len(block)
                if received > max_bytes:
                    raise ValueError("Instalator przekracza dozwolony rozmiar.")
                output.write(block)
                hasher.update(block)
                if progress and total_length:
                    progress(min(100, received * 100 // max(1, total_length)))
            output.flush()
            os.fsync(output.fileno())
        if received == 0 or hasher.hexdigest() != expected:
            raise ValueError("Suma kontrolna instalatora nie pasuje. Aktualizacja została odrzucona.")
        os.replace(temporary, destination)
        if progress:
            progress(100)
        return destination
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _build_handoff_script(installer: Path, process_id: int, installed_exe: Path, max_wait_checks: int = 150) -> str:
    def quote(value: Path) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    return (
        f"$target={int(process_id)}; "
        f"$remaining={max(1, int(max_wait_checks))}; "
        "while ($remaining -gt 0 -and (Get-Process -Id $target -ErrorAction SilentlyContinue)) "
        "{ Start-Sleep -Milliseconds 400; $remaining-- }; "
        "if (Get-Process -Id $target -ErrorAction SilentlyContinue) { exit 1 }; "
        f"$setup={quote(installer)}; "
        "$args=@('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-'); "
        "$proc=Start-Process -FilePath $setup -ArgumentList $args -Wait -PassThru; "
        "Remove-Item -LiteralPath $setup -Force -ErrorAction SilentlyContinue; "
        f"if ($proc.ExitCode -eq 0 -and (Test-Path {quote(installed_exe)})) "
        f"{{ Start-Process -FilePath {quote(installed_exe)} }}"
    )


def _build_restart_script(process_id: int, installed_exe: Path, max_wait_checks: int = 150) -> str:
    def quote(value: Path) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    return (
        f"$target={int(process_id)}; "
        f"$remaining={max(1, int(max_wait_checks))}; "
        "while ($remaining -gt 0 -and (Get-Process -Id $target -ErrorAction SilentlyContinue)) "
        "{ Start-Sleep -Milliseconds 150; $remaining-- }; "
        "if (Get-Process -Id $target -ErrorAction SilentlyContinue) { exit 1 }; "
        f"if (Test-Path {quote(installed_exe)}) {{ Start-Process -FilePath {quote(installed_exe)} }}"
    )


def schedule_app_restart(process_id: int, installed_exe: Path) -> None:
    """Reopen VoiceTyper immediately after the current process exits (used after fast code sync)."""
    if os.name != "nt":
        raise OSError("Automatyczny restart jest dostępny tylko w Windows.")
    installed_exe = Path(installed_exe).resolve()
    script = _build_restart_script(process_id, installed_exe)
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation_flags,
        close_fds=True,
    )


def schedule_installer_after_exit(installer: Path, process_id: int, installed_exe: Path) -> None:
    """Launch the installer only after this process exits, clean it up, then reopen the app."""
    if os.name != "nt":
        raise OSError("Automatyczna instalacja jest dostępna tylko w Windows.")
    installer = Path(installer).resolve()
    installed_exe = Path(installed_exe).resolve()
    script = _build_handoff_script(installer, process_id, installed_exe)
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation_flags,
        close_fds=True,
    )
