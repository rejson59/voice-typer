"""Create VoiceTyper's multi-resolution Windows icon at build time."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]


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

    # Muted charcoal app tile with a clean microphone glyph matching the tray icon.
    draw.rounded_rectangle(
        (px(12), px(12), px(244), px(244)),
        radius=px(66),
        fill=(34, 38, 43, 255),
        outline=(79, 87, 96, 255),
        width=px(5),
    )
    line = (204, 217, 207, 255)
    draw.rounded_rectangle((px(106), px(57), px(150), px(143)), radius=px(22), outline=line, width=px(9))
    draw.arc((px(80), px(91), px(176), px(184)), start=0, end=180, fill=line, width=px(9))
    draw.line((px(128), px(178), px(128), px(205)), fill=line, width=px(9))
    draw.line((px(102), px(207), px(154), px(207)), fill=line, width=px(9))
    icon = canvas.resize((size, size), Image.Resampling.LANCZOS)
    icon.save(output, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    info = {
        "version": _read_version(root),
        "run_number": int(os.environ.get("GITHUB_RUN_NUMBER", "0") or 0),
    }
    (root / "assets" / "build_info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(f"Created {output}")
    return output


if __name__ == "__main__":
    main()
