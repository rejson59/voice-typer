"""Verified release downloads and per-user installer handoff for Windows."""
from __future__ import annotations

import hashlib
import os
import subprocess
import urllib.parse
from pathlib import Path
from typing import Callable
from urllib.request import Request, urlopen

_RELEASE_PREFIX = "/rejson59/voice-typer/releases/download/"
_ALLOWED_HOSTS = {"github.com"}
_MAX_INSTALLER_BYTES = 512 * 1024 * 1024


def validate_release_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if (parsed.scheme != "https" or parsed.hostname not in _ALLOWED_HOSTS
            or not parsed.path.startswith(_RELEASE_PREFIX) or parsed.username or parsed.password):
        raise ValueError("Nieprawidłowy adres instalatora VoiceTyper.")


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
            final_url = response.geturl()
            parsed_final = urllib.parse.urlparse(final_url)
            if (parsed_final.scheme != "https" or parsed_final.hostname not in {
                    "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}):
                raise ValueError("Pobieranie aktualizacji opuściło zaufaną domenę GitHub.")
            length = response.headers.get("Content-Length")
            if length and int(length) > max_bytes:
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
                if progress and length:
                    progress(min(100, received * 100 // max(1, int(length))))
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


def schedule_installer_after_exit(installer: Path, process_id: int, installed_exe: Path) -> None:
    """Launch the installer only after this process exits, then reopen the app."""
    if os.name != "nt":
        raise OSError("Automatyczna instalacja jest dostępna tylko w Windows.")
    installer = Path(installer).resolve()
    installed_exe = Path(installed_exe).resolve()
    quote = lambda value: "'" + str(value).replace("'", "''") + "'"
    script = (
        f"$target={int(process_id)}; "
        "while (Get-Process -Id $target -ErrorAction SilentlyContinue) { Start-Sleep -Milliseconds 400 }; "
        f"$setup={quote(installer)}; "
        "$args=@('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-'); "
        "$proc=Start-Process -FilePath $setup -ArgumentList $args -Wait -PassThru; "
        f"if ($proc.ExitCode -eq 0 -and (Test-Path {quote(installed_exe)})) "
        f"{{ Start-Process -FilePath {quote(installed_exe)} }}"
    )
    encoded = __import__("base64").b64encode(script.encode("utf-16le")).decode("ascii")
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation_flags,
        close_fds=True,
    )
