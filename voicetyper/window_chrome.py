"""Custom frameless window chrome with native Windows Aero Snap, animated toggles, and geometry clamping."""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Any

from .theme import ThemePalette, apply_windows_dwm_chrome


def clamp_window_rect(
    saved: dict[str, Any] | None,
    screens: list[tuple[int, int, int, int]],
    *,
    min_width: int = 680,
    min_height: int = 500,
    default_width: int = 860,
    default_height: int = 620,
) -> tuple[int, int, int, int, bool]:
    """Safely clamp a saved window rect to currently available monitors.

    Returns ``(x, y, width, height, maximized)``. If no monitor contains a usable
    portion of the saved title bar (e.g. an external display was disconnected or
    DPI changed), the window is centered cleanly on the primary monitor.
    """
    if not screens:
        return 100, 100, max(min_width, default_width), max(min_height, default_height), False

    primary_x, primary_y, primary_w, primary_h = screens[0]

    def _fit_size(w: int, h: int, area_w: int, area_h: int) -> tuple[int, int]:
        eff_min_w = min(min_width, max(320, area_w - 24))
        eff_min_h = min(min_height, max(240, area_h - 24))
        clamped_w = max(eff_min_w, min(w, max(eff_min_w, area_w)))
        clamped_h = max(eff_min_h, min(h, max(eff_min_h, area_h)))
        return clamped_w, clamped_h

    if not isinstance(saved, dict):
        w, h = _fit_size(default_width, default_height, primary_w, primary_h)
        cx = primary_x + max(0, (primary_w - w) // 2)
        cy = primary_y + max(0, (primary_h - h) // 2)
        return cx, cy, w, h, False

    try:
        rx = int(saved.get("x"))
        ry = int(saved.get("y"))
        rw = int(saved.get("w"))
        rh = int(saved.get("h"))
        maximized = bool(saved.get("maximized", False))
    except (TypeError, ValueError):
        w, h = _fit_size(default_width, default_height, primary_w, primary_h)
        cx = primary_x + max(0, (primary_w - w) // 2)
        cy = primary_y + max(0, (primary_h - h) // 2)
        return cx, cy, w, h, False

    # Find the monitor with the largest visible overlap with the saved title-bar region.
    best_screen = None
    best_overlap = 0
    title_h = 40
    for sx, sy, sw, sh in screens:
        ix1 = max(rx, sx)
        iy1 = max(ry, sy)
        ix2 = min(rx + max(1, rw), sx + sw)
        iy2 = min(ry + title_h, sy + sh)
        if ix2 > ix1 and iy2 > iy1:
            overlap = (ix2 - ix1) * (iy2 - iy1)
            if overlap > best_overlap:
                best_overlap = overlap
                best_screen = (sx, sy, sw, sh)

    if best_screen is None or best_overlap < 120 * 16:
        # Saved monitor is gone or title bar would be unreachable — recenter on primary screen.
        w, h = _fit_size(rw if rw >= min_width else default_width, rh if rh >= min_height else default_height, primary_w, primary_h)
        cx = primary_x + max(0, (primary_w - w) // 2)
        cy = primary_y + max(0, (primary_h - h) // 2)
        return cx, cy, w, h, maximized

    sx, sy, sw, sh = best_screen
    w, h = _fit_size(rw, rh, sw, sh)
    clamped_x = max(sx, min(rx, sx + sw - w))
    clamped_y = max(sy, min(ry, sy + sh - h))
    return clamped_x, clamped_y, w, h, maximized


def sanitize_window_geometry(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    try:
        x = int(raw["x"])
        y = int(raw["y"])
        w = int(raw["w"])
        h = int(raw["h"])
    except (KeyError, TypeError, ValueError):
        return None
    if w < 320 or h < 240 or w > 10000 or h > 10000:
        return None
    return {
        "x": max(-32000, min(32000, x)),
        "y": max(-32000, min(32000, y)),
        "w": w,
        "h": h,
        "maximized": bool(raw.get("maximized", False)),
    }


# Win32 constants for frameless native Aero Snap & resize
_WM_NCCALCSIZE = 0x0083
_WM_NCHITTEST = 0x0084
_HTCLIENT = 1
_HTCAPTION = 2
_HTLEFT = 10
_HTRIGHT = 11
_HTTOP = 12
_HTTOPLEFT = 13
_HTTOPRIGHT = 14
_HTBOTTOM = 15
_HTBOTTOMLEFT = 16
_HTBOTTOMRIGHT = 17
_GWL_STYLE = -16
_WS_CAPTION = 0x00C00000
_WS_THICKFRAME = 0x00040000
_WS_MINIMIZEBOX = 0x00020000
_WS_MAXIMIZEBOX = 0x00010000
_SWP_FRAMECHANGED = 0x0020
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SM_CXSIZEFRAME = 32
_SM_CYSIZEFRAME = 33
_SM_CXPADDEDBORDER = 92


class _MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


class _NCCALCSIZE_PARAMS(ctypes.Structure):
    _fields_ = [
        ("rgrc", wintypes.RECT * 3),
        ("lppos", ctypes.c_void_p),
    ]


def _enable_win32_aero_snap(hwnd: int, resizable: bool = True) -> None:
    """Apply native Windows frame styles + 1px DWM shadow while keeping custom client title bar."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        get_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
        get_long.restype = ctypes.c_ssize_t
        set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        set_long.restype = ctypes.c_ssize_t

        style = get_long(ctypes.c_void_p(hwnd), _GWL_STYLE)
        style |= _WS_CAPTION | _WS_MINIMIZEBOX
        if resizable:
            style |= _WS_THICKFRAME | _WS_MAXIMIZEBOX
        set_long(ctypes.c_void_p(hwnd), _GWL_STYLE, style)
        user32.SetWindowPos(
            ctypes.c_void_p(hwnd),
            None,
            0,
            0,
            0,
            0,
            _SWP_FRAMECHANGED | _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE,
        )
        margins = _MARGINS(0, 0, 1, 0)
        ctypes.windll.dwmapi.DwmExtendFrameIntoClientArea(ctypes.c_void_p(hwnd), ctypes.byref(margins))
    except Exception:
        pass


def _make_qt_classes():
    """Import Qt widgets lazily so pure-Python helpers above stay testable in headless environments."""
    from PySide6.QtCore import QEasingCurve, QPoint, QRectF, QSize, Qt, QVariantAnimation
    from PySide6.QtGui import QColor, QPainter, QPen
    from PySide6.QtWidgets import (
        QAbstractButton,
        QApplication,
        QHBoxLayout,
        QLabel,
        QPushButton,
        QToolButton,
        QWidget,
    )

    from .icons import app_icon, vector_icon

    class ToggleSwitch(QAbstractButton):
        """Minimalist pill toggle switch with smooth 140 ms thumb animation and clear disabled/hover states."""

        def __init__(self, parent=None, checked: bool = False):
            super().__init__(parent)
            self.setCheckable(True)
            self.setChecked(checked)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setFixedSize(38, 22)
            self._offset = 1.0 if checked else 0.0
            self._hovered = False
            self._palette: ThemePalette | None = None
            self._anim = QVariantAnimation(self)
            self._anim.setDuration(140)
            self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._anim.valueChanged.connect(self._on_anim)
            self.toggled.connect(self._on_toggled)

        def apply_theme(self, palette: ThemePalette) -> None:
            self._palette = palette
            self.update()

        def setChecked(self, checked: bool) -> None:  # noqa: N802
            super().setChecked(checked)
            if self.signalsBlocked():
                self._anim.stop()
                self._offset = 1.0 if checked else 0.0
                self.update()

        def _on_toggled(self, checked: bool) -> None:
            self._anim.stop()
            self._anim.setStartValue(self._offset)
            self._anim.setEndValue(1.0 if checked else 0.0)
            self._anim.start()

        def _on_anim(self, value) -> None:
            self._offset = float(value)
            self.update()

        def enterEvent(self, event) -> None:  # noqa: N802
            self._hovered = True
            self.update()
            super().enterEvent(event)

        def leaveEvent(self, event) -> None:  # noqa: N802
            self._hovered = False
            self.update()
            super().leaveEvent(event)

        def sizeHint(self) -> QSize:  # noqa: N802
            return QSize(38, 22)

        def paintEvent(self, _event) -> None:  # noqa: N802
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            pal = self._palette
            on_col = QColor(pal.accent if pal else "#4F86E8")
            off_col = QColor(pal.toggle_off_bg if pal else "#2B313B")
            border_col = QColor(pal.border_strong if pal else "#363E4A")
            knob_col = QColor(pal.toggle_knob if pal else "#FFFFFF")

            if not self.isEnabled():
                on_col.setAlpha(95)
                off_col.setAlpha(110)
                knob_col.setAlpha(150)
            elif self._hovered and self.isChecked() and pal:
                on_col = QColor(pal.accent_hover)

            # Interpolate track color smoothly between off and on.
            t = max(0.0, min(1.0, self._offset))
            track = QColor(
                int(off_col.red() + (on_col.red() - off_col.red()) * t),
                int(off_col.green() + (on_col.green() - off_col.green()) * t),
                int(off_col.blue() + (on_col.blue() - off_col.blue()) * t),
                int(off_col.alpha() + (on_col.alpha() - off_col.alpha()) * t),
            )
            rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
            radius = rect.height() / 2.0
            p.setBrush(track)
            if t < 0.5:
                p.setPen(QPen(border_col, 1.0))
            else:
                p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(rect, radius, radius)

            knob_d = 14.0
            pad = 4.0
            travel = self.width() - 2 * pad - knob_d
            kx = pad + travel * t
            ky = (self.height() - knob_d) / 2.0
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(knob_col)
            p.drawEllipse(QRectF(kx, ky, knob_d, knob_d))
            p.end()

    class CustomTitleBar(QWidget):
        """Minimalist integrated window header with icon, title, drag/double-click, and Windows controls."""

        def __init__(
            self,
            window: QWidget,
            title: str = "VoiceTyper",
            *,
            show_minimize: bool = True,
            show_maximize: bool = True,
            show_status: bool = False,
            show_undo: bool = False,
            on_close=None,
            on_minimize=None,
        ):
            super().__init__(window)
            self._window = window
            self._on_close = on_close
            self._on_minimize = on_minimize
            self._show_maximize = show_maximize
            self._drag_offset: QPoint | None = None
            self._palette: ThemePalette | None = None
            self.setObjectName("titleBar")
            self.setFixedHeight(40)

            layout = QHBoxLayout(self)
            layout.setContentsMargins(14, 0, 0, 0)
            layout.setSpacing(8)

            self.icon_label = QLabel()
            self.icon_label.setFixedSize(18, 18)
            self.icon_label.setPixmap(app_icon(32).pixmap(18, 18))
            layout.addWidget(self.icon_label)

            self.title_label = QLabel(title)
            self.title_label.setObjectName("titleBarAppName")
            layout.addWidget(self.title_label)

            self.status_button: QPushButton | None = None
            if show_status:
                self.status_button = QPushButton("Ładowanie modelu…")
                self.status_button.setObjectName("titleBarStatus")
                self.status_button.setCursor(Qt.CursorShape.PointingHandCursor)
                self.status_button.setFixedHeight(24)
                layout.addSpacing(4)
                layout.addWidget(self.status_button)

            layout.addStretch(1)

            self.undo_button: QToolButton | None = None
            if show_undo:
                self.undo_button = QToolButton()
                self.undo_button.setObjectName("ghostButton")
                self.undo_button.setToolTip("Cofnij ostatnie wklejenie (Ctrl+Z)")
                self.undo_button.setFixedSize(32, 28)
                self.undo_button.setEnabled(False)
                self.undo_button.setCursor(Qt.CursorShape.PointingHandCursor)
                layout.addWidget(self.undo_button)
                layout.addSpacing(4)

            self.min_button: QToolButton | None = None
            if show_minimize:
                self.min_button = QToolButton()
                self.min_button.setObjectName("windowBtn")
                self.min_button.setToolTip("Minimalizuj")
                self.min_button.setFixedSize(46, 39)
                self.min_button.setIconSize(QSize(13, 13))
                self.min_button.clicked.connect(self._handle_minimize)
                layout.addWidget(self.min_button)

            self.max_button: QToolButton | None = None
            if show_maximize:
                self.max_button = QToolButton()
                self.max_button.setObjectName("windowBtn")
                self.max_button.setToolTip("Maksymalizuj")
                self.max_button.setFixedSize(46, 39)
                self.max_button.setIconSize(QSize(13, 13))
                self.max_button.clicked.connect(self.toggle_maximize)
                layout.addWidget(self.max_button)

            self.close_button = QToolButton()
            self.close_button.setObjectName("windowCloseBtn")
            self.close_button.setToolTip("Zamknij")
            self.close_button.setFixedSize(46, 39)
            self.close_button.setIconSize(QSize(13, 13))
            self.close_button.clicked.connect(self._handle_close)
            layout.addWidget(self.close_button)

        def is_interactive_at(self, local_pos: QPoint) -> bool:
            child = self.childAt(local_pos)
            while child is not None and child is not self:
                if isinstance(child, (QToolButton, QPushButton)):
                    return True
                child = child.parentWidget()
            return False

        def apply_theme(self, palette: ThemePalette) -> None:
            self._palette = palette
            icon_color = palette.text_secondary
            if self.min_button is not None:
                self.min_button.setIcon(vector_icon("minus", icon_color, 13))
            self.sync_maximize_icon()
            self.close_button.setIcon(vector_icon("x", icon_color, 13))
            if self.undo_button is not None:
                self.undo_button.setIcon(vector_icon("undo", icon_color, 14))

        def sync_maximize_icon(self) -> None:
            if self.max_button is None:
                return
            color = self._palette.text_secondary if self._palette else "#B2BCC9"
            is_max = self._window.isMaximized()
            self.max_button.setIcon(vector_icon("restore" if is_max else "square", color, 13))
            self.max_button.setToolTip("Przywróć" if is_max else "Maksymalizuj")

        def toggle_maximize(self) -> None:
            if not self._show_maximize:
                return
            if self._window.isMaximized():
                self._window.showNormal()
            else:
                self._window.showMaximized()
            self.sync_maximize_icon()

        def _handle_minimize(self) -> None:
            if self._on_minimize is not None:
                self._on_minimize()
            else:
                self._window.showMinimized()

        def _handle_close(self) -> None:
            if self._on_close is not None:
                self._on_close()
            else:
                self._window.close()

        def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
            if event.button() == Qt.MouseButton.LeftButton and not self.is_interactive_at(event.position().toPoint()):
                self.toggle_maximize()
                event.accept()
                return
            super().mouseDoubleClickEvent(event)

        def mousePressEvent(self, event) -> None:  # noqa: N802
            if event.button() == Qt.MouseButton.LeftButton and not self.is_interactive_at(event.position().toPoint()):
                handle = self._window.windowHandle()
                if handle is not None and handle.startSystemMove():
                    event.accept()
                    return
                self._drag_offset = event.globalPosition().toPoint() - self._window.frameGeometry().topLeft()
                event.accept()
                return
            super().mousePressEvent(event)

        def mouseMoveEvent(self, event) -> None:  # noqa: N802
            if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
                if self._window.isMaximized():
                    self._window.showNormal()
                self._window.move(event.globalPosition().toPoint() - self._drag_offset)
                event.accept()
                return
            super().mouseMoveEvent(event)

        def mouseReleaseEvent(self, event) -> None:  # noqa: N802
            self._drag_offset = None
            super().mouseReleaseEvent(event)

    class FramelessChromeHelper:
        """Handles native Win32 Aero Snap, edge resize, and dark DWM chrome for frameless Qt windows."""

        RESIZE_BORDER = 6

        def __init__(self, window: QWidget, title_bar: CustomTitleBar, *, resizable: bool = True):
            self.window = window
            self.title_bar = title_bar
            self.resizable = resizable
            self._win32_configured = False

        def ensure_native_chrome(self, is_dark: bool) -> None:
            if sys.platform != "win32":
                return
            hwnd = int(self.window.winId())
            if not self._win32_configured:
                _enable_win32_aero_snap(hwnd, resizable=self.resizable)
                self._win32_configured = True
            apply_windows_dwm_chrome(hwnd, is_dark)

        def handle_native_event(self, event_type, message) -> tuple[bool, int]:
            if sys.platform != "win32" or event_type != b"windows_generic_MSG":
                return False, 0
            try:
                msg = ctypes.wintypes.MSG.from_address(int(message))
            except Exception:
                return False, 0

            if msg.message == _WM_NCCALCSIZE and msg.wParam:
                if ctypes.windll.user32.IsZoomed(ctypes.c_void_p(msg.hWnd)):
                    params = _NCCALCSIZE_PARAMS.from_address(msg.lParam)
                    pad = ctypes.windll.user32.GetSystemMetrics(_SM_CXPADDEDBORDER)
                    fx = ctypes.windll.user32.GetSystemMetrics(_SM_CXSIZEFRAME) + pad
                    fy = ctypes.windll.user32.GetSystemMetrics(_SM_CYSIZEFRAME) + pad
                    params.rgrc[0].left += fx
                    params.rgrc[0].top += fy
                    params.rgrc[0].right -= fx
                    params.rgrc[0].bottom -= fy
                return True, 0

            if msg.message == _WM_NCHITTEST:
                x = ctypes.c_short(msg.lParam & 0xFFFF).value
                y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
                dpr = max(1.0, float(self.window.devicePixelRatioF()))
                rect = wintypes.RECT()
                ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(msg.hWnd), ctypes.byref(rect))
                border = int(round(self.RESIZE_BORDER * dpr))

                if self.resizable and not ctypes.windll.user32.IsZoomed(ctypes.c_void_p(msg.hWnd)):
                    on_left = x < rect.left + border
                    on_right = x >= rect.right - border
                    on_top = y < rect.top + border
                    on_bottom = y >= rect.bottom - border
                    if on_top and on_left:
                        return True, _HTTOPLEFT
                    if on_top and on_right:
                        return True, _HTTOPRIGHT
                    if on_bottom and on_left:
                        return True, _HTBOTTOMLEFT
                    if on_bottom and on_right:
                        return True, _HTBOTTOMRIGHT
                    if on_left:
                        return True, _HTLEFT
                    if on_right:
                        return True, _HTRIGHT
                    if on_top:
                        return True, _HTTOP
                    if on_bottom:
                        return True, _HTBOTTOM

                # Check if cursor lies on non-interactive area of custom title bar -> HTCAPTION (Aero Snap!)
                local_x = int((x - rect.left) / dpr)
                local_y = int((y - rect.top) / dpr)
                tb_pos = self.title_bar.mapFrom(self.window, QPoint(local_x, local_y))
                if self.title_bar.rect().contains(tb_pos) and not self.title_bar.is_interactive_at(tb_pos):
                    return True, _HTCAPTION
                return True, _HTCLIENT

            return False, 0

    def available_screen_rects() -> list[tuple[int, int, int, int]]:
        rects: list[tuple[int, int, int, int]] = []
        primary = QApplication.primaryScreen()
        ordered = [primary] if primary is not None else []
        for scr in QApplication.screens():
            if scr is not primary:
                ordered.append(scr)
        for scr in ordered:
            if scr is not None:
                g = scr.availableGeometry()
                rects.append((g.x(), g.y(), g.width(), g.height()))
        return rects

    return ToggleSwitch, CustomTitleBar, FramelessChromeHelper, available_screen_rects


def __getattr__(name: str):
    if name in ("ToggleSwitch", "CustomTitleBar", "FramelessChromeHelper", "available_screen_rects"):
        classes = _make_qt_classes()
        mapping = dict(
            zip(
                ("ToggleSwitch", "CustomTitleBar", "FramelessChromeHelper", "available_screen_rects"),
                classes,
                strict=True,
            )
        )
        globals().update(mapping)
        return mapping[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
