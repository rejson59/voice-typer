"""Cohesive light/dark/system theme tokens, Windows theme detection, and QSS builder."""
from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass

VALID_THEMES = ("system", "dark", "light")


@dataclass(frozen=True)
class ThemePalette:
    name: str  # "dark" or "light"
    is_dark: bool
    bg: str
    sidebar: str
    titlebar: str
    surface: str
    surface_alt: str
    surface_hover: str
    surface_active: str
    input_bg: str
    border: str
    border_subtle: str
    border_strong: str
    text: str
    text_secondary: str
    text_muted: str
    text_disabled: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_soft: str
    accent_border: str
    accent_text: str
    danger: str
    danger_hover: str
    danger_soft: str
    success: str
    warning: str
    pill_bg: str
    pill_border: str
    pill_text: str
    pill_wave: str
    scrollbar_thumb: str
    scrollbar_hover: str
    toggle_off_bg: str
    toggle_knob: str


DARK_PALETTE = ThemePalette(
    name="dark",
    is_dark=True,
    bg="#111316",
    sidebar="#15181C",
    titlebar="#15181C",
    surface="#181C21",
    surface_alt="#1D2228",
    surface_hover="#21262E",
    surface_active="#272D36",
    input_bg="#121519",
    border="#262B33",
    border_subtle="#1F242B",
    border_strong="#363E4A",
    text="#F1F3F6",
    text_secondary="#B2BCC9",
    text_muted="#7A8596",
    text_disabled="#505866",
    accent="#4F86E8",
    accent_hover="#6395EE",
    accent_pressed="#3F74D4",
    accent_soft="rgba(79, 134, 232, 0.14)",
    accent_border="rgba(79, 134, 232, 0.42)",
    accent_text="#FFFFFF",
    danger="#D9625E",
    danger_hover="#C83E3A",
    danger_soft="rgba(217, 98, 94, 0.16)",
    success="#4BA87E",
    warning="#D59B43",
    pill_bg="#171A1F",
    pill_border="#2E3540",
    pill_text="#E4E8EE",
    pill_wave="#4F86E8",
    scrollbar_thumb="#2F3641",
    scrollbar_hover="#434C5B",
    toggle_off_bg="#2B313B",
    toggle_knob="#F1F3F6",
)

LIGHT_PALETTE = ThemePalette(
    name="light",
    is_dark=False,
    bg="#F6F7F9",
    sidebar="#EFEFF3",
    titlebar="#EFEFF3",
    surface="#FFFFFF",
    surface_alt="#F8F9FB",
    surface_hover="#F1F3F7",
    surface_active="#E6EAF1",
    input_bg="#FFFFFF",
    border="#E2E6EC",
    border_subtle="#ECEFF4",
    border_strong="#C7CFD9",
    text="#14181F",
    text_secondary="#465060",
    text_muted="#6E7889",
    text_disabled="#A0A8B5",
    accent="#2D66CC",
    accent_hover="#2457B3",
    accent_pressed="#1E4B9C",
    accent_soft="rgba(45, 102, 204, 0.10)",
    accent_border="rgba(45, 102, 204, 0.34)",
    accent_text="#FFFFFF",
    danger="#C94440",
    danger_hover="#C42B1C",
    danger_soft="rgba(201, 68, 64, 0.12)",
    success="#298459",
    warning="#B87A1F",
    pill_bg="#FFFFFF",
    pill_border="#D5DCE6",
    pill_text="#1A202B",
    pill_wave="#2D66CC",
    scrollbar_thumb="#CBD2DC",
    scrollbar_hover="#AEB7C4",
    toggle_off_bg="#D4DBE4",
    toggle_knob="#FFFFFF",
)


def detect_windows_theme() -> str:
    """Detect Windows 10/11 app color scheme via registry ('dark' or 'light')."""
    if sys.platform != "win32":
        return "dark"
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(value) != 0 else "dark"
    except Exception:
        return "dark"


def resolve_theme_name(mode: str, *, system_detector=detect_windows_theme) -> str:
    """Resolve user preference ('system' | 'dark' | 'light') to concrete 'dark' or 'light'."""
    cleaned = (mode or "system").strip().lower()
    if cleaned in ("dark", "light"):
        return cleaned
    detected = system_detector()
    return "light" if detected == "light" else "dark"


def get_palette(mode: str = "system", *, system_detector=detect_windows_theme) -> ThemePalette:
    return DARK_PALETTE if resolve_theme_name(mode, system_detector=system_detector) == "dark" else LIGHT_PALETTE


def apply_windows_dwm_chrome(hwnd: int, is_dark: bool) -> bool:
    """Configure Windows 11 rounded corners and dark/light DWM chrome to eliminate startup white flashes."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        dwmapi = ctypes.windll.dwmapi
        dark_value = ctypes.c_int(1 if is_dark else 0)
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (Win10 2004+ / Win11), fallback 19
        res = dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(int(hwnd)),
            ctypes.c_uint(20),
            ctypes.byref(dark_value),
            ctypes.sizeof(dark_value),
        )
        if res != 0:
            dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(int(hwnd)),
                ctypes.c_uint(19),
                ctypes.byref(dark_value),
                ctypes.sizeof(dark_value),
            )
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2 (Windows 11)
        round_pref = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(int(hwnd)),
            ctypes.c_uint(33),
            ctypes.byref(round_pref),
            ctypes.sizeof(round_pref),
        )
        return True
    except Exception:
        return False


def build_qpalette(palette: ThemePalette):
    """Build a native QPalette so dialogs, menus, and initial frames never flash wrong colors."""
    from PySide6.QtGui import QColor, QPalette

    qp = QPalette()
    qp.setColor(QPalette.ColorRole.Window, QColor(palette.bg))
    qp.setColor(QPalette.ColorRole.WindowText, QColor(palette.text))
    qp.setColor(QPalette.ColorRole.Base, QColor(palette.input_bg))
    qp.setColor(QPalette.ColorRole.AlternateBase, QColor(palette.surface_alt))
    qp.setColor(QPalette.ColorRole.ToolTipBase, QColor(palette.surface))
    qp.setColor(QPalette.ColorRole.ToolTipText, QColor(palette.text))
    qp.setColor(QPalette.ColorRole.Text, QColor(palette.text))
    qp.setColor(QPalette.ColorRole.Button, QColor(palette.surface))
    qp.setColor(QPalette.ColorRole.ButtonText, QColor(palette.text))
    qp.setColor(QPalette.ColorRole.BrightText, QColor(palette.accent_text))
    qp.setColor(QPalette.ColorRole.Highlight, QColor(palette.accent))
    qp.setColor(QPalette.ColorRole.HighlightedText, QColor(palette.accent_text))
    qp.setColor(QPalette.ColorRole.PlaceholderText, QColor(palette.text_muted))
    qp.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(palette.text_disabled))
    qp.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(palette.text_disabled))
    qp.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(palette.text_disabled))
    return qp


def build_app_stylesheet(p: ThemePalette) -> str:
    """Generate the cohesive, minimal commercial stylesheet for all windows, menus, and dialogs."""
    return f"""
        * {{
            font-family: "Segoe UI Variable Text", "Segoe UI", "Inter", sans-serif;
            outline: none;
        }}
        QDialog, QMainWindow, QWidget#windowRoot {{
            background-color: {p.bg};
            color: {p.text};
            font-size: 13px;
        }}
        QWidget#chromeShell {{
            background-color: {p.bg};
            border: 1px solid {p.border};
        }}
        QWidget#titleBar {{
            background-color: {p.titlebar};
            border-bottom: 1px solid {p.border};
        }}
        QLabel#titleBarAppName {{
            color: {p.text};
            font-size: 12.5px;
            font-weight: 600;
            background: transparent;
        }}
        QPushButton#titleBarStatus {{
            background: {p.surface};
            color: {p.text_secondary};
            border: 1px solid {p.border};
            border-radius: 11px;
            padding: 2px 10px;
            font-size: 11px;
            font-weight: 500;
        }}
        QPushButton#titleBarStatus:hover {{
            background: {p.surface_hover};
            border-color: {p.border_strong};
            color: {p.text};
        }}
        QToolButton#windowBtn, QToolButton#windowCloseBtn {{
            background: transparent;
            border: none;
            border-radius: 0px;
            padding: 0px;
            color: {p.text_secondary};
        }}
        QToolButton#windowBtn:hover {{
            background: {p.surface_hover};
            color: {p.text};
        }}
        QToolButton#windowBtn:pressed {{
            background: {p.surface_active};
        }}
        QToolButton#windowCloseBtn:hover {{
            background: {p.danger_hover};
            color: #ffffff;
        }}
        QToolButton#windowCloseBtn:pressed {{
            background: {p.danger};
            color: #ffffff;
        }}
        QWidget#sidebar {{
            background-color: {p.sidebar};
            border-right: 1px solid {p.border};
        }}
        QPushButton#navButton {{
            background: transparent;
            color: {p.text_secondary};
            border: 1px solid transparent;
            border-radius: 8px;
            padding: 8px 11px;
            text-align: left;
            font-size: 13px;
            font-weight: 500;
        }}
        QPushButton#navButton:hover {{
            background: {p.surface_hover};
            color: {p.text};
        }}
        QPushButton#navButton:checked {{
            background: {p.accent_soft};
            color: {p.text};
            border-color: {p.accent_border};
            font-weight: 600;
        }}
        QLabel {{
            color: {p.text};
            background: transparent;
        }}
        QLabel#pageTitle {{
            color: {p.text};
            font-size: 19px;
            font-weight: 650;
            letter-spacing: -0.2px;
        }}
        QLabel#pageSubtitle {{
            color: {p.text_muted};
            font-size: 12px;
        }}
        QLabel#groupHeading {{
            color: {p.text_muted};
            font-size: 11px;
            font-weight: 650;
            letter-spacing: 0.7px;
            padding-left: 2px;
        }}
        QLabel#rowTitle {{
            color: {p.text};
            font-size: 13px;
            font-weight: 500;
        }}
        QLabel#rowDesc {{
            color: {p.text_muted};
            font-size: 11.5px;
        }}
        QLabel#hint {{
            color: {p.text_muted};
            font-size: 11.5px;
        }}
        QLabel#sidebarMeta {{
            color: {p.text_muted};
            font-size: 11px;
        }}
        QLabel#emptyTitle {{
            color: {p.text_secondary};
            font-size: 13.5px;
            font-weight: 600;
        }}
        QLabel#emptySub {{
            color: {p.text_muted};
            font-size: 12px;
        }}
        QLabel#metricValue {{
            color: {p.text};
            font-size: 18px;
            font-weight: 650;
        }}
        QLabel#metricLabel {{
            color: {p.text_muted};
            font-size: 11px;
        }}
        QFrame#groupPanel, QFrame#card {{
            background-color: {p.surface};
            border: 1px solid {p.border};
            border-radius: 10px;
        }}
        QFrame#rowDivider {{
            background-color: {p.border_subtle};
            max-height: 1px;
            min-height: 1px;
            border: none;
        }}
        QFrame#statusBanner {{
            background-color: {p.surface_alt};
            border: 1px solid {p.border};
            border-radius: 8px;
        }}
        QFrame#statusBanner[severity="error"] {{
            background-color: {p.danger_soft};
            border-color: {p.danger};
        }}
        QPushButton, QToolButton {{
            background-color: {p.surface};
            color: {p.text};
            border: 1px solid {p.border};
            border-radius: 7px;
            padding: 6px 12px;
            font-size: 12.5px;
            font-weight: 500;
        }}
        QPushButton:hover, QToolButton:hover {{
            background-color: {p.surface_hover};
            border-color: {p.border_strong};
        }}
        QPushButton:pressed, QToolButton:pressed {{
            background-color: {p.surface_active};
        }}
        QPushButton:checked, QToolButton:checked {{
            background-color: {p.accent_soft};
            border-color: {p.accent_border};
            color: {p.text};
            font-weight: 600;
        }}
        QPushButton:disabled, QToolButton:disabled {{
            background-color: {p.surface_alt};
            color: {p.text_disabled};
            border-color: {p.border_subtle};
        }}
        QPushButton#primaryButton {{
            background-color: {p.accent};
            color: {p.accent_text};
            border: 1px solid {p.accent};
            font-weight: 600;
        }}
        QPushButton#primaryButton:hover {{
            background-color: {p.accent_hover};
            border-color: {p.accent_hover};
        }}
        QPushButton#primaryButton:pressed {{
            background-color: {p.accent_pressed};
            border-color: {p.accent_pressed};
        }}
        QPushButton#primaryButton:disabled {{
            background-color: {p.surface_active};
            border-color: {p.border};
            color: {p.text_disabled};
        }}
        QPushButton#ghostButton, QToolButton#ghostButton {{
            background: transparent;
            border: 1px solid transparent;
            color: {p.text_secondary};
            padding: 5px 8px;
        }}
        QPushButton#ghostButton:hover, QToolButton#ghostButton:hover {{
            background: {p.surface_hover};
            color: {p.text};
            border-color: {p.border};
        }}
        QPushButton#dangerButton {{
            background: transparent;
            color: {p.danger};
            border: 1px solid {p.border};
        }}
        QPushButton#dangerButton:hover {{
            background: {p.danger_soft};
            border-color: {p.danger};
        }}
        QToolButton#hotkeyBadge {{
            background-color: {p.input_bg};
            color: {p.text};
            border: 1px solid {p.border_strong};
            border-radius: 7px;
            padding: 5px 10px;
            font-size: 12px;
            font-weight: 600;
            font-family: "Cascadia Mono", "Consolas", "Segoe UI", monospace;
        }}
        QToolButton#hotkeyBadge:hover {{
            border-color: {p.accent};
            background-color: {p.surface_hover};
        }}
        QComboBox, QLineEdit, QPlainTextEdit {{
            background-color: {p.input_bg};
            color: {p.text};
            border: 1px solid {p.border};
            border-radius: 7px;
            padding: 6px 10px;
            selection-background-color: {p.accent};
            selection-color: {p.accent_text};
            min-height: 20px;
        }}
        QComboBox:hover, QLineEdit:hover, QPlainTextEdit:hover {{
            border-color: {p.border_strong};
        }}
        QComboBox:focus, QLineEdit:focus, QPlainTextEdit:focus {{
            border: 1px solid {p.accent};
        }}
        QComboBox:disabled, QLineEdit:disabled, QPlainTextEdit:disabled {{
            color: {p.text_disabled};
            background-color: {p.surface_alt};
            border-color: {p.border_subtle};
        }}
        QComboBox::drop-down {{
            border: none;
            width: 24px;
        }}
        QComboBox QAbstractItemView, QAbstractItemView {{
            background-color: {p.surface};
            color: {p.text};
            border: 1px solid {p.border_strong};
            border-radius: 8px;
            padding: 4px;
            selection-background-color: {p.accent_soft};
            selection-color: {p.text};
            outline: 0;
        }}
        QAbstractItemView::item {{
            min-height: 28px;
            padding: 4px 10px;
            border-radius: 5px;
        }}
        QAbstractItemView::item:hover {{
            background-color: {p.surface_hover};
        }}
        QAbstractItemView::item:selected {{
            background-color: {p.accent_soft};
            color: {p.text};
        }}
        QScrollArea {{
            border: none;
            background: transparent;
        }}
        QScrollArea::viewport, QStackedWidget {{
            background: transparent;
        }}
        QScrollBar:vertical {{
            background: transparent;
            width: 8px;
            margin: 4px 1px 4px 1px;
        }}
        QScrollBar::handle:vertical {{
            background: {p.scrollbar_thumb};
            border-radius: 4px;
            min-height: 32px;
        }}
        QScrollBar::handle:vertical:hover {{
            background: {p.scrollbar_hover};
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
            background: none;
            border: none;
            height: 0px;
        }}
        QProgressBar {{
            border: none;
            border-radius: 3px;
            background-color: {p.border};
            height: 6px;
        }}
        QProgressBar::chunk {{
            background-color: {p.accent};
            border-radius: 3px;
        }}
        QSlider::groove:horizontal {{
            height: 4px;
            background: {p.border_strong};
            border-radius: 2px;
        }}
        QSlider::sub-page:horizontal {{
            background: {p.accent};
            border-radius: 2px;
        }}
        QSlider::handle:horizontal {{
            background: {p.surface};
            border: 2px solid {p.accent};
            width: 14px;
            height: 14px;
            margin: -6px 0;
            border-radius: 8px;
        }}
        QSlider::handle:horizontal:hover {{
            background: {p.accent};
        }}
        QSlider::handle:horizontal:disabled {{
            background: {p.surface_alt};
            border-color: {p.text_disabled};
        }}
        QCheckBox {{
            color: {p.text};
            spacing: 8px;
            font-size: 13px;
        }}
        QCheckBox:disabled {{
            color: {p.text_disabled};
        }}
        QCheckBox::indicator {{
            width: 16px;
            height: 16px;
            border-radius: 4px;
            border: 1px solid {p.border_strong};
            background: {p.input_bg};
        }}
        QCheckBox::indicator:checked {{
            background: {p.accent};
            border-color: {p.accent};
        }}
        QCheckBox::indicator:hover {{
            border-color: {p.accent};
        }}
        QMenu {{
            background-color: {p.surface};
            color: {p.text};
            border: 1px solid {p.border_strong};
            border-radius: 8px;
            padding: 5px;
        }}
        QMenu::item {{
            padding: 7px 14px 7px 12px;
            border-radius: 5px;
            font-size: 12.5px;
        }}
        QMenu::item:selected {{
            background-color: {p.surface_hover};
            color: {p.text};
        }}
        QMenu::item:disabled {{
            color: {p.text_disabled};
        }}
        QMenu::separator {{
            height: 1px;
            background: {p.border};
            margin: 4px 8px;
        }}
        QToolTip {{
            background-color: {p.surface};
            color: {p.text};
            border: 1px solid {p.border_strong};
            border-radius: 6px;
            padding: 5px 8px;
            font-size: 11.5px;
        }}
        QMessageBox {{
            background-color: {p.bg};
            color: {p.text};
        }}
    """


def apply_application_theme(app, mode_or_palette: str | ThemePalette = "system") -> ThemePalette:
    """Apply cohesive QPalette + QSS to a QApplication before showing windows (zero white flash)."""
    palette = mode_or_palette if isinstance(mode_or_palette, ThemePalette) else get_palette(mode_or_palette)
    app.setPalette(build_qpalette(palette))
    app.setStyleSheet(build_app_stylesheet(palette))
    return palette
