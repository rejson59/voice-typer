"""Create VoiceTyper's multi-resolution Windows icon at build time."""
import json
import os
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "assets" / "voicetyper.ico"
OUTPUT.parent.mkdir(parents=True, exist_ok=True)

scale = 4
size = 256
canvas = Image.new("RGBA", (size * scale, size * scale), (0, 0, 0, 0))
draw = ImageDraw.Draw(canvas)
S = lambda value: int(value * scale)

# Muted charcoal app tile with a clean microphone glyph matching the tray icon.
draw.rounded_rectangle((S(12), S(12), S(244), S(244)), radius=S(66), fill=(34, 38, 43, 255), outline=(79, 87, 96, 255), width=S(5))
line = (204, 217, 207, 255)
draw.rounded_rectangle((S(106), S(57), S(150), S(143)), radius=S(22), outline=line, width=S(9))
draw.arc((S(80), S(91), S(176), S(184)), start=0, end=180, fill=line, width=S(9))
draw.line((S(128), S(178), S(128), S(205)), fill=line, width=S(9))
draw.line((S(102), S(207), S(154), S(207)), fill=line, width=S(9))
icon = canvas.resize((size, size), Image.Resampling.LANCZOS)
icon.save(OUTPUT, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
info = {
    "version": "1.0.0",
    "run_number": int(os.environ.get("GITHUB_RUN_NUMBER", "0") or 0),
}
(ROOT / "assets" / "build_info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
print(f"Created {OUTPUT}")
