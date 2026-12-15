"""Fast delta updates of voicetyper/*.py from GitHub main with automatic rollback."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import py_compile
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable
from urllib.request import HTTPRedirectHandler, Request, build_opener

_REPO = "rejson59/voice-typer"
_BRANCH = "main"
_ALLOWED_API_HOSTS = {"api.github.com"}
_ALLOWED_RAW_HOSTS = {"raw.githubusercontent.com"}
_NATIVE_BOUNDARY_FILES = ("requirements.txt", "main.py", "VoiceTyper.spec")
_REQUIRED_PACKAGE_FILES = ("voicetyper/__init__.py", "voicetyper/app.py", "voicetyper/ui.py")
_MAX_SINGLE_FILE_BYTES = 2 * 1024 * 1024
_MAX_FILE_COUNT = 200
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def git_blob_sha(data: bytes) -> str:
    """Compute Git's LF-normalized blob SHA-1 matching GitHub's Git Trees API."""
    normalized = data.replace(b"\r\n", b"\n")
    header = f"blob {len(normalized)}\0".encode("ascii")
    return hashlib.sha1(header + normalized).hexdigest()


def is_valid_sha(value: str | None) -> bool:
    return isinstance(value, str) and bool(_SHA_RE.fullmatch(value))


def is_safe_package_path(rel_path: str) -> bool:
    """Allow only clean relative Python module paths strictly inside voicetyper/."""
    if not isinstance(rel_path, str) or "\\" in rel_path or rel_path.startswith("/"):
        return False
    pure = PurePosixPath(rel_path)
    parts = pure.parts
    if len(parts) < 2 or parts[0] != "voicetyper" or not parts[-1].endswith(".py"):
        return False
    if any(part in ("", ".", "..", "__pycache__") or not _SAFE_SEGMENT_RE.fullmatch(part) for part in parts):
        return False
    return True


def _validate_sync_url(url: str, allowed_hosts: set[str], required_prefix: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in allowed_hosts
        or not parsed.path.startswith(required_prefix)
        or parsed.username
        or parsed.password
    ):
        raise ValueError("Adres aktualizacji kodu opuścił zaufany zasób GitHub.")


class _CodeSyncRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        parsed = urllib.parse.urlparse(resolved)
        if parsed.hostname in _ALLOWED_RAW_HOSTS:
            _validate_sync_url(resolved, _ALLOWED_RAW_HOSTS, f"/{_REPO}/")
        elif parsed.hostname in _ALLOWED_API_HOSTS:
            _validate_sync_url(resolved, _ALLOWED_API_HOSTS, f"/repos/{_REPO}/")
        else:
            raise ValueError("Przekierowanie aktualizacji opuściło zaufany zasób GitHub.")
        return super().redirect_request(req, fp, code, msg, headers, resolved)


_OPENER = build_opener(_CodeSyncRedirectHandler())


def sync_urlopen(request: Request, timeout: int = 12):
    return _OPENER.open(request, timeout=timeout)


@dataclass
class RemoteTree:
    commit_sha: str
    py_files: dict[str, str]
    py_sizes: dict[str, int]
    native_files: dict[str, str]


@dataclass
class CodeSyncPlan:
    status: str  # "up_to_date", "code_update", "needs_release"
    commit_sha: str = ""
    changed_files: list[str] = field(default_factory=list)
    reused_files: list[str] = field(default_factory=list)
    deleted_files: list[str] = field(default_factory=list)
    download_bytes: int = 0
    reason: str = ""
    remote_tree: RemoteTree | None = None


def code_updates_root(app_data_dir: Path) -> Path:
    return Path(app_data_dir) / "code_updates"


def load_overlay_state(updates_dir: Path) -> dict[str, Any]:
    state_file = Path(updates_dir) / "state.json"
    default: dict[str, Any] = {
        "active_sha": None,
        "previous_sha": None,
        "pending_sha": None,
        "boot_attempts": 0,
        "base_build_number": 0,
        "failed_shas": [],
    }
    try:
        loaded = json.loads(state_file.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            default.update(loaded)
    except (OSError, json.JSONDecodeError):
        pass
    if not isinstance(default.get("failed_shas"), list):
        default["failed_shas"] = []
    return default


def save_overlay_state(updates_dir: Path, state: dict[str, Any]) -> None:
    updates_dir = Path(updates_dir)
    updates_dir.mkdir(parents=True, exist_ok=True)
    state_file = updates_dir / "state.json"
    temporary = state_file.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, state_file)


def load_active_overlay_manifest(updates_dir: Path) -> tuple[str | None, dict[str, str]]:
    """Return (active_sha, {path: blob_sha}) when an overlay snapshot is active."""
    state = load_overlay_state(updates_dir)
    active_sha = state.get("active_sha")
    if not is_valid_sha(active_sha):
        return None, {}
    manifest_file = Path(updates_dir) / "versions" / active_sha / "manifest.json"
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        files = manifest.get("files")
        if isinstance(files, dict):
            return active_sha, {str(k): str(v) for k, v in files.items() if is_safe_package_path(str(k))}
    except (OSError, json.JSONDecodeError):
        pass
    return None, {}


def collect_local_source_hashes(repo_root: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Compute local hashes directly from disk (used in non-frozen dev runs or tests)."""
    py_files: dict[str, str] = {}
    pkg_dir = Path(repo_root) / "voicetyper"
    if pkg_dir.is_dir():
        for file_path in sorted(pkg_dir.rglob("*.py")):
            if "__pycache__" in file_path.parts:
                continue
            rel = file_path.relative_to(repo_root).as_posix()
            if is_safe_package_path(rel):
                py_files[rel] = git_blob_sha(file_path.read_bytes())
    native_files: dict[str, str] = {}
    for rel in _NATIVE_BOUNDARY_FILES:
        file_path = Path(repo_root) / rel
        if file_path.is_file():
            native_files[rel] = git_blob_sha(file_path.read_bytes())
    return py_files, native_files


def fetch_main_tree(branch: str = _BRANCH, timeout: int = 10) -> RemoteTree:
    """Fetch the complete Git file hash tree of the target branch in a single API request."""
    safe_branch = urllib.parse.quote(branch, safe="")
    url = f"https://api.github.com/repos/{_REPO}/git/trees/{safe_branch}?recursive=1"
    _validate_sync_url(url, _ALLOWED_API_HOSTS, f"/repos/{_REPO}/")
    request = Request(
        url,
        headers={"User-Agent": "VoiceTyper-CodeSync", "Accept": "application/vnd.github+json"},
    )
    with sync_urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("truncated"):
        raise ValueError("Drzewo plików repozytorium na GitHubie jest niekompletne.")
    commit_sha = str(payload.get("sha") or "")
    if not is_valid_sha(commit_sha):
        raise ValueError("Nieprawidłowy identyfikator wersji z GitHuba.")
    tree = payload.get("tree")
    if not isinstance(tree, list):
        raise ValueError("Brak listy plików w odpowiedzi GitHuba.")

    py_files: dict[str, str] = {}
    py_sizes: dict[str, int] = {}
    native_files: dict[str, str] = {}
    for entry in tree:
        if not isinstance(entry, dict) or entry.get("type") != "blob":
            continue
        rel_path = str(entry.get("path") or "")
        blob_sha = str(entry.get("sha") or "")
        size = int(entry.get("size") or 0)
        if not is_valid_sha(blob_sha):
            continue
        if rel_path in _NATIVE_BOUNDARY_FILES:
            native_files[rel_path] = blob_sha
        elif is_safe_package_path(rel_path):
            if size > _MAX_SINGLE_FILE_BYTES:
                raise ValueError(f"Plik aktualizacji przekracza dozwolony rozmiar: {rel_path}")
            py_files[rel_path] = blob_sha
            py_sizes[rel_path] = max(0, size)
    if len(py_files) > _MAX_FILE_COUNT:
        raise ValueError("Zbyt wiele plików w aktualizacji kodu.")
    for required in _REQUIRED_PACKAGE_FILES:
        if required not in py_files:
            raise ValueError(f"Wersja na main nie zawiera wymaganego pliku {required}.")
    return RemoteTree(
        commit_sha=commit_sha,
        py_files=py_files,
        py_sizes=py_sizes,
        native_files=native_files,
    )


def plan_code_sync(
    remote: RemoteTree,
    local_py_files: dict[str, str],
    local_native_files: dict[str, str],
    failed_shas: list[str] | set[str] = (),
    reusable_overlay_files: dict[str, str] | None = None,
) -> CodeSyncPlan:
    """Compare local files against GitHub main and decide between fast delta sync or full release."""
    if remote.commit_sha in set(failed_shas):
        return CodeSyncPlan(
            status="needs_release",
            commit_sha=remote.commit_sha,
            reason="Poprzednia próba uruchomienia tej wersji nie powiodła się — zalecany pełny instalator.",
            remote_tree=remote,
        )
    if not local_native_files:
        return CodeSyncPlan(
            status="needs_release",
            commit_sha=remote.commit_sha,
            reason="Ta wersja bazowa wymaga jednorazowej aktualizacji pełnym instalatorem.",
            remote_tree=remote,
        )
    for boundary_file in _NATIVE_BOUNDARY_FILES:
        if remote.native_files.get(boundary_file) != local_native_files.get(boundary_file):
            return CodeSyncPlan(
                status="needs_release",
                commit_sha=remote.commit_sha,
                reason=f"Zmienił się plik {boundary_file} — wymagany jest pełny instalator.",
                remote_tree=remote,
            )

    if remote.py_files == local_py_files:
        return CodeSyncPlan(
            status="up_to_date",
            commit_sha=remote.commit_sha,
            remote_tree=remote,
        )

    overlay_map = reusable_overlay_files or {}
    changed_files: list[str] = []
    reused_files: list[str] = []
    download_bytes = 0
    for rel_path, expected_sha in sorted(remote.py_files.items()):
        if overlay_map.get(rel_path) == expected_sha:
            reused_files.append(rel_path)
        else:
            changed_files.append(rel_path)
            download_bytes += remote.py_sizes.get(rel_path, 0)
    deleted_files = sorted(set(local_py_files) - set(remote.py_files))

    return CodeSyncPlan(
        status="code_update",
        commit_sha=remote.commit_sha,
        changed_files=changed_files,
        reused_files=reused_files,
        deleted_files=deleted_files,
        download_bytes=download_bytes,
        remote_tree=remote,
    )


def _fetch_verified_file(commit_sha: str, rel_path: str, expected_blob_sha: str, timeout: int = 15) -> bytes:
    """Download a single Python file from raw.githubusercontent.com with Git blob API fallback."""
    if not is_safe_package_path(rel_path) or not is_valid_sha(commit_sha) or not is_valid_sha(expected_blob_sha):
        raise ValueError(f"Nieprawidłowe parametry pliku aktualizacji: {rel_path}")
    raw_url = f"https://raw.githubusercontent.com/{_REPO}/{commit_sha}/{rel_path}"
    _validate_sync_url(raw_url, _ALLOWED_RAW_HOSTS, f"/{_REPO}/")
    data: bytes | None = None
    try:
        request = Request(raw_url, headers={"User-Agent": "VoiceTyper-CodeSync"})
        with sync_urlopen(request, timeout=timeout) as response:
            data = response.read(_MAX_SINGLE_FILE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
    if data is None:
        blob_url = f"https://api.github.com/repos/{_REPO}/git/blobs/{expected_blob_sha}"
        _validate_sync_url(blob_url, _ALLOWED_API_HOSTS, f"/repos/{_REPO}/")
        request = Request(
            blob_url,
            headers={"User-Agent": "VoiceTyper-CodeSync", "Accept": "application/vnd.github+json"},
        )
        with sync_urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if payload.get("encoding") != "base64" or not isinstance(payload.get("content"), str):
            raise ValueError(f"Nieobsługiwany format bloba dla {rel_path}.")
        data = base64.b64decode(payload["content"])
    if len(data) > _MAX_SINGLE_FILE_BYTES:
        raise ValueError(f"Pobrany plik przekracza dozwolony rozmiar: {rel_path}")
    if git_blob_sha(data) != expected_blob_sha:
        raise ValueError(f"Suma kontrolna pliku {rel_path} nie zgadza się z repozytorium.")
    return data


def apply_code_update(
    plan: CodeSyncPlan,
    updates_dir: Path,
    base_build_number: int,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Stage, SHA-verify, syntax-compile, and atomically activate a code overlay snapshot."""
    if plan.status != "code_update" or plan.remote_tree is None:
        raise ValueError("Brak aktywnego planu szybkiej aktualizacji kodu.")
    remote = plan.remote_tree
    updates_dir = Path(updates_dir)
    versions_dir = updates_dir / "versions"
    staging_root = updates_dir / "staging"
    staging_dir = staging_root / remote.commit_sha
    target_dir = versions_dir / remote.commit_sha

    state = load_overlay_state(updates_dir)
    previous_sha = state.get("active_sha") if is_valid_sha(state.get("active_sha")) else None
    previous_dir = versions_dir / previous_sha if previous_sha else None

    if staging_dir.exists():
        shutil.rmtree(staging_dir, ignore_errors=True)
    staging_dir.mkdir(parents=True, exist_ok=True)
    versions_dir.mkdir(parents=True, exist_ok=True)

    total_files = len(remote.py_files)
    done = 0
    try:
        for rel_path, expected_sha in sorted(remote.py_files.items()):
            dest = staging_dir / PurePosixPath(rel_path)
            dest.parent.mkdir(parents=True, exist_ok=True)

            reused = False
            if previous_dir is not None:
                candidate = previous_dir / PurePosixPath(rel_path)
                if candidate.is_file():
                    existing = candidate.read_bytes()
                    if git_blob_sha(existing) == expected_sha:
                        dest.write_bytes(existing)
                        reused = True

            if not reused:
                downloaded = _fetch_verified_file(remote.commit_sha, rel_path, expected_sha)
                dest.write_bytes(downloaded)

            # Reject any syntax error before activating the snapshot.
            py_compile.compile(str(dest), doraise=True)
            done += 1
            if progress:
                progress(done, total_files)

        manifest = {
            "commit_sha": remote.commit_sha,
            "base_build_number": int(base_build_number),
            "files": dict(remote.py_files),
            "native_files": dict(remote.native_files),
        }
        (staging_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        if target_dir.exists():
            shutil.rmtree(target_dir)
        os.replace(staging_dir, target_dir)

        new_state = dict(state)
        if previous_sha and previous_sha != remote.commit_sha:
            new_state["previous_sha"] = previous_sha
        new_state["active_sha"] = remote.commit_sha
        new_state["pending_sha"] = remote.commit_sha
        new_state["boot_attempts"] = 0
        new_state["base_build_number"] = int(base_build_number)
        save_overlay_state(updates_dir, new_state)
        return target_dir
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise


def mark_overlay_healthy(updates_dir: Path) -> None:
    """Confirm the active code overlay booted cleanly and prune unused older snapshots."""
    updates_dir = Path(updates_dir)
    if not (updates_dir / "state.json").is_file():
        return
    state = load_overlay_state(updates_dir)
    changed = False
    if state.get("pending_sha") is not None or state.get("boot_attempts"):
        state["pending_sha"] = None
        state["boot_attempts"] = 0
        changed = True
    if changed:
        save_overlay_state(updates_dir, state)

    keep = {sha for sha in (state.get("active_sha"), state.get("previous_sha")) if is_valid_sha(sha)}
    versions_dir = updates_dir / "versions"
    if versions_dir.is_dir():
        for entry in versions_dir.iterdir():
            if entry.is_dir() and entry.name not in keep:
                shutil.rmtree(entry, ignore_errors=True)
    staging_dir = updates_dir / "staging"
    if staging_dir.is_dir():
        shutil.rmtree(staging_dir, ignore_errors=True)
