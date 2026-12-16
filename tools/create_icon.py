"""Create VoiceTyper's multi-resolution Windows icon and build manifest at build time."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
NATIVE_MANIFEST_FILES = ("requirements.txt", "main.py", "VoiceTyper.spec")


def git_blob_sha(data: bytes) -> str:
    """Compute Git's LF-normalized blob SHA-1 so hashes match GitHub's Git Trees API."""
    normalized = data.replace(b"\r\n", b"\n")
    header = f"blob {len(normalized)}\0".encode("ascii")
    return hashlib.sha1(header + normalized).hexdigest()


def compute_build_manifest(root: Path = ROOT) -> tuple[dict[str, str], dict[str, str]]:
    """Collect Git blob hashes for voicetyper/*.py and native build boundary files."""
    py_files: dict[str, str] = {}
    pkg_dir = root / "voicetyper"
    if pkg_dir.is_dir():
        for file_path in sorted(pkg_dir.rglob("*.py")):
            if "__pycache__" in file_path.parts:
                continue
            rel = file_path.relative_to(root).as_posix()
            py_files[rel] = git_blob_sha(file_path.read_bytes())

    native_hashes: dict[str, str] = {}
    for rel in NATIVE_MANIFEST_FILES:
        file_path = root / rel
        if file_path.is_file():
            native_hashes[rel] = git_blob_sha(file_path.read_bytes())
    return py_files, native_hashes


def _read_version(root: Path = ROOT) -> str:
    init_file = root / "voicetyper" / "__init__.py"
    if init_file.is_file():
        match = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_file.read_text(encoding="utf-8"))
        if match:
            return match.group(1)
    return "1.0.0"


def main(root: Path = ROOT) -> Path:
    output = root / "assets" / "voicetyper.ico"
    output.parent.mkdir(parents=True, exist_ok=True)
    scale = 4
    size = 256
    canvas = Image.new("RGBA", (size * scale, size * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    def px(value: int | float) -> int:
        return int(value * scale)

    # Minimalist matte charcoal app emblem with geometric microphone glyph and muted cobalt indicator,
    # matching the in-app title bar and system tray icon across every resolution.
    draw.rounded_rectangle(
        (px(12), px(12), px(244), px(244)),
        radius=px(64),
        fill=(24, 28, 34, 255),
        outline=(52, 60, 72, 255),
        width=px(8),
    )
    line = (241, 243, 246, 255)
    draw.rounded_rectangle((px(100), px(56), px(156), px(148)), radius=px(28), outline=line, width=px(14))
    draw.arc((px(72), px(80), px(184), px(180)), start=0, end=180, fill=line, width=px(14))
    # Round caps for the cradle arc so edges stay crisp at every size
    draw.ellipse((px(72), px(123), px(86), px(137)), fill=line)
    draw.ellipse((px(170), px(123), px(184), px(137)), fill=line)
    draw.line((px(128), px(176), px(128), px(204)), fill=line, width=px(14))
    draw.rounded_rectangle((px(92), px(197), px(164), px(211)), radius=px(7), fill=line)
    # Subtle muted cobalt indicator dot inside microphone capsule
    draw.ellipse((px(118), px(78), px(138), px(98)), fill=(79, 134, 232, 255))
    icon = canvas.resize((size, size), Image.Resampling.LANCZOS)
    icon.save(output, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    py_files, native_hashes = compute_build_manifest(root)
    info = {
        "version": _read_version(root),
        "run_number": int(os.environ.get("GITHUB_RUN_NUMBER", "0") or 0),
        "commit_sha": (os.environ.get("GITHUB_SHA", "") or "").strip(),
        "files": py_files,
        "native_hashes": native_hashes,
    }
    (root / "assets" / "build_info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(f"Created {output}")
    return output


if __name__ == "__main__":
    main()
