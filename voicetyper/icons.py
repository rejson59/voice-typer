"""Minimalist crisp vector icon rendering (Lucide-style) and cwd-independent resource lookup."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PySide6.QtGui import QIcon


def resolve_resource_path(*parts: str) -> Path:
    """Resolve an application asset path regardless of current working directory."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass).joinpath(*parts))
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir.joinpath(*parts))
        candidates.append(exe_dir / "_internal" / Path(*parts))
    repo_root = Path(__file__).resolve().parents[1]
    candidates.append(repo_root.joinpath(*parts))
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def app_icon(size: int = 64) -> QIcon:
    """Return the unified VoiceTyper icon (loading bundled .ico when present, crisp vector fallback)."""
    from PySide6.QtGui import QIcon

    ico_path = resolve_resource_path("assets", "voicetyper.ico")
    if ico_path.is_file():
        icon = QIcon(str(ico_path))
        if not icon.isNull():
            return icon
    return render_app_mark_icon(size)


def render_app_mark_icon(size: int = 64) -> QIcon:
    """Render VoiceTyper's minimalist dark slate microphone emblem crisply at any DPI."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

    icon = QIcon()
    for px in (16, 24, 32, 48, 64):
        pix = QPixmap(px, px)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = px / 64.0
        p.scale(s, s)
        # Clean matte charcoal tile with refined hairline border (no loud gradient)
        p.setBrush(QColor("#181C22"))
        p.setPen(QPen(QColor("#343C48"), 2.2))
        p.drawRoundedRect(QRectF(3, 3, 58, 58), 16, 16)
        # Minimal geometric microphone glyph
        fg = QColor("#F1F3F6")
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(fg, 3.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawRoundedRect(QRectF(25, 14, 14, 23), 7, 7)
        p.drawArc(QRectF(18, 20, 28, 25), 180 * 16, 180 * 16)
        p.drawLine(QPointF(32, 45), QPointF(32, 51))
        p.drawLine(QPointF(24, 51), QPointF(40, 51))
        # Subtle muted accent dot inside capsule indicating active voice capture
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#4F86E8"))
        p.drawEllipse(QPointF(32, 22), 2.5, 2.5)
        p.end()
        icon.addPixmap(pix)
    return icon


def vector_icon(name: str, color: str, size: int = 16, stroke: float = 1.65) -> QIcon:
    """Draw a crisp 24x24-coordinate minimalist line icon in the active theme's color."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
    pix = QPixmap(size * 2, size * 2)
    pix.setDevicePixelRatio(2.0)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    scale = size / 24.0
    p.scale(scale, scale)
    pen = QPen(QColor(color), stroke / scale * (size / 16.0), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if name == "mic":
        p.drawRoundedRect(QRectF(9, 2.5, 6, 11), 3, 3)
        p.drawArc(QRectF(5, 6.5, 14, 11.5), 180 * 16, 180 * 16)
        p.drawLine(QPointF(12, 18), QPointF(12, 21.5))
        p.drawLine(QPointF(8.5, 21.5), QPointF(15.5, 21.5))
    elif name == "sparkles":
        path = QPainterPath()
        path.moveTo(12, 3)
        path.quadTo(12, 12, 21, 12)
        path.quadTo(12, 12, 12, 21)
        path.quadTo(12, 12, 3, 12)
        path.quadTo(12, 12, 12, 3)
        p.drawPath(path)
    elif name == "history":
        p.drawArc(QRectF(4, 4, 16, 16), 90 * 16, -290 * 16)
        p.drawLine(QPointF(4, 4.5), QPointF(4, 9))
        p.drawLine(QPointF(4, 9), QPointF(8.5, 9))
        p.drawLine(QPointF(12, 8), QPointF(12, 12.2))
        p.drawLine(QPointF(12, 12.2), QPointF(15.2, 14))
    elif name == "book":
        p.drawRoundedRect(QRectF(4.5, 3.5, 15, 17), 2, 2)
        p.drawLine(QPointF(8.5, 3.5), QPointF(8.5, 20.5))
        p.drawLine(QPointF(11.5, 8.5), QPointF(16.5, 8.5))
        p.drawLine(QPointF(11.5, 12.5), QPointF(15.5, 12.5))
    elif name == "sliders":
        p.drawLine(QPointF(4, 7), QPointF(20, 7))
        p.drawLine(QPointF(4, 12), QPointF(20, 12))
        p.drawLine(QPointF(4, 17), QPointF(20, 17))
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(9, 7), 1.8, 1.8)
        p.drawEllipse(QPointF(15, 12), 1.8, 1.8)
        p.drawEllipse(QPointF(10, 17), 1.8, 1.8)
    elif name == "minus":
        p.drawLine(QPointF(6, 12), QPointF(18, 12))
    elif name == "square":
        p.drawRoundedRect(QRectF(6, 6, 12, 12), 1.5, 1.5)
    elif name == "restore":
        p.drawRoundedRect(QRectF(5.5, 8, 10, 10), 1.5, 1.5)
        path = QPainterPath()
        path.moveTo(8.5, 8)
        path.lineTo(8.5, 5.5)
        path.lineTo(18.5, 5.5)
        path.lineTo(18.5, 15.5)
        path.lineTo(15.5, 15.5)
        p.drawPath(path)
    elif name == "x":
        p.drawLine(QPointF(6.5, 6.5), QPointF(17.5, 17.5))
        p.drawLine(QPointF(17.5, 6.5), QPointF(6.5, 17.5))
    elif name == "check":
        p.drawLine(QPointF(5, 12.5), QPointF(10, 17.5))
        p.drawLine(QPointF(10, 17.5), QPointF(19, 7))
    elif name == "undo":
        p.drawLine(QPointF(5, 9), QPointF(9, 5))
        p.drawLine(QPointF(5, 9), QPointF(9, 13))
        path = QPainterPath()
        path.moveTo(5.5, 9)
        path.lineTo(14.5, 9)
        path.arcTo(QRectF(10.5, 9, 8.5, 9), 90, -180)
        path.lineTo(10, 18)
        p.drawPath(path)
    elif name == "refresh":
        p.drawArc(QRectF(4.5, 4.5, 15, 15), 35 * 16, 290 * 16)
        p.drawLine(QPointF(17.5, 4.5), QPointF(19.5, 9))
        p.drawLine(QPointF(19.5, 9), QPointF(15, 9.5))
    elif name == "copy":
        p.drawRoundedRect(QRectF(9, 9, 10.5, 11), 2, 2)
        path = QPainterPath()
        path.moveTo(6.5, 15)
        path.lineTo(5.5, 15)
        path.lineTo(5.5, 5.5)
        path.lineTo(15, 5.5)
        path.lineTo(15, 6.5)
        p.drawPath(path)
    elif name == "trash":
        p.drawLine(QPointF(4.5, 6.5), QPointF(19.5, 6.5))
        p.drawLine(QPointF(9, 6.5), QPointF(9.5, 4))
        p.drawLine(QPointF(9.5, 4), QPointF(14.5, 4))
        p.drawLine(QPointF(14.5, 4), QPointF(15, 6.5))
        p.drawRoundedRect(QRectF(6.5, 6.5, 11, 13.5), 1.5, 1.5)
        p.drawLine(QPointF(10, 10.5), QPointF(10, 16))
        p.drawLine(QPointF(14, 10.5), QPointF(14, 16))
    elif name == "plus":
        p.drawLine(QPointF(12, 5.5), QPointF(12, 18.5))
        p.drawLine(QPointF(5.5, 12), QPointF(18.5, 12))
    elif name == "search":
        p.drawEllipse(QPointF(10.8, 10.8), 6, 6)
        p.drawLine(QPointF(15.4, 15.4), QPointF(19.5, 19.5))
    elif name == "sun":
        p.drawEllipse(QPointF(12, 12), 4, 4)
        for dx, dy in ((0, -8), (0, 8), (-8, 0), (8, 0), (-5.6, -5.6), (5.6, 5.6), (-5.6, 5.6), (5.6, -5.6)):
            p.drawLine(QPointF(12 + dx * 0.72, 12 + dy * 0.72), QPointF(12 + dx, 12 + dy))
    elif name == "moon":
        path = QPainterPath()
        path.moveTo(19, 14.5)
        path.arcTo(QRectF(4.5, 4.5, 15, 15), -20, -240)
        path.quadTo(11, 13, 19, 14.5)
        p.drawPath(path)
    elif name == "monitor":
        p.drawRoundedRect(QRectF(3.5, 4.5, 17, 11.5), 2, 2)
        p.drawLine(QPointF(9, 19.5), QPointF(15, 19.5))
        p.drawLine(QPointF(12, 16), QPointF(12, 19.5))
    elif name == "folder":
        path = QPainterPath()
        path.moveTo(3.5, 6.5)
        path.lineTo(9.5, 6.5)
        path.lineTo(11.5, 9)
        path.lineTo(20.5, 9)
        path.lineTo(20.5, 18.5)
        path.lineTo(3.5, 18.5)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "file_text":
        p.drawRoundedRect(QRectF(5.5, 3.5, 13, 17), 2, 2)
        p.drawLine(QPointF(9, 9), QPointF(15, 9))
        p.drawLine(QPointF(9, 13), QPointF(15, 13))
        p.drawLine(QPointF(9, 16.5), QPointF(13, 16.5))
    elif name == "download":
        p.drawLine(QPointF(12, 4.5), QPointF(12, 15))
        p.drawLine(QPointF(8, 11.5), QPointF(12, 15.5))
        p.drawLine(QPointF(16, 11.5), QPointF(12, 15.5))
        p.drawLine(QPointF(5, 19), QPointF(19, 19))
    elif name == "play":
        path = QPainterPath()
        path.moveTo(7.5, 5.5)
        path.lineTo(18.5, 12)
        path.lineTo(7.5, 18.5)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "stop":
        p.drawRoundedRect(QRectF(6.5, 6.5, 11, 11), 2, 2)
    elif name == "activity":
        path = QPainterPath()
        path.moveTo(3.5, 12)
        path.lineTo(7.5, 12)
        path.lineTo(10, 6)
        path.lineTo(14, 18)
        path.lineTo(16.5, 12)
        path.lineTo(20.5, 12)
        p.drawPath(path)
    elif name == "power":
        p.drawLine(QPointF(12, 3.5), QPointF(12, 11.5))
        p.drawArc(QRectF(5, 5.5, 14, 14), 130 * 16, 280 * 16)
    elif name == "settings":
        p.drawLine(QPointF(4, 7), QPointF(20, 7))
        p.drawLine(QPointF(4, 12), QPointF(20, 12))
        p.drawLine(QPointF(4, 17), QPointF(20, 17))
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(9, 7), 1.8, 1.8)
        p.drawEllipse(QPointF(15, 12), 1.8, 1.8)
        p.drawEllipse(QPointF(11, 17), 1.8, 1.8)
    else:
        p.drawEllipse(QPointF(12, 12), 5, 5)

    p.end()
    return QIcon(pix)
