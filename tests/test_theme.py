import sys
import types
import unittest
from unittest.mock import patch

from voicetyper import theme


class ThemeTests(unittest.TestCase):
    def test_dark_and_light_palettes_have_valid_distinct_tokens(self):
        self.assertEqual(theme.DARK_PALETTE.name, "dark")
        self.assertTrue(theme.DARK_PALETTE.is_dark)
        self.assertEqual(theme.LIGHT_PALETTE.name, "light")
        self.assertFalse(theme.LIGHT_PALETTE.is_dark)
        self.assertNotEqual(theme.DARK_PALETTE.bg, theme.LIGHT_PALETTE.bg)
        self.assertNotEqual(theme.DARK_PALETTE.text, theme.LIGHT_PALETTE.text)
        for palette in (theme.DARK_PALETTE, theme.LIGHT_PALETTE):
            for field_name in (
                "bg", "sidebar", "titlebar", "surface", "input_bg",
                "border", "text", "text_secondary", "accent",
                "danger", "success",
            ):
                value = getattr(palette, field_name)
                self.assertTrue(value.startswith("#") and len(value) == 7, f"Invalid color {field_name}={value}")

    def test_resolve_theme_name_supports_explicit_and_system_modes(self):
        self.assertEqual(theme.resolve_theme_name("dark"), "dark")
        self.assertEqual(theme.resolve_theme_name("light"), "light")
        self.assertEqual(theme.resolve_theme_name("system", system_detector=lambda: "dark"), "dark")
        self.assertEqual(theme.resolve_theme_name("system", system_detector=lambda: "light"), "light")
        self.assertEqual(theme.resolve_theme_name("unknown-mode", system_detector=lambda: "dark"), "dark")
        self.assertIs(theme.get_palette("dark"), theme.DARK_PALETTE)
        self.assertIs(theme.get_palette("light"), theme.LIGHT_PALETTE)

    def test_detect_windows_theme_off_windows_defaults_to_dark(self):
        with patch.object(theme.sys, "platform", "linux"):
            self.assertEqual(theme.detect_windows_theme(), "dark")

    def test_detect_windows_theme_reads_windows_personalize_registry(self):
        class FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        fake_winreg = types.SimpleNamespace(
            HKEY_CURRENT_USER=object(),
            OpenKey=lambda *_args, **_kwargs: FakeKey(),
            QueryValueEx=lambda *_args: (0, 4),
        )
        with patch.object(theme.sys, "platform", "win32"), patch.dict(sys.modules, {"winreg": fake_winreg}):
            self.assertEqual(theme.detect_windows_theme(), "dark")

        fake_winreg.QueryValueEx = lambda *_args: (1, 4)
        with patch.object(theme.sys, "platform", "win32"), patch.dict(sys.modules, {"winreg": fake_winreg}):
            self.assertEqual(theme.detect_windows_theme(), "light")

    def test_build_app_stylesheet_produces_valid_theme_qss(self):
        dark_qss = theme.build_app_stylesheet(theme.DARK_PALETTE)
        light_qss = theme.build_app_stylesheet(theme.LIGHT_PALETTE)
        self.assertIn(theme.DARK_PALETTE.bg, dark_qss)
        self.assertIn(theme.DARK_PALETTE.accent, dark_qss)
        self.assertIn(theme.LIGHT_PALETTE.bg, light_qss)
        self.assertIn(theme.LIGHT_PALETTE.accent, light_qss)
        self.assertNotEqual(dark_qss, light_qss)
        self.assertIn("QFrame#groupPanel", dark_qss)
        self.assertIn("QFrame#statusBanner", dark_qss)
        self.assertIn("QMenu", dark_qss)

    def test_apply_windows_dwm_chrome_is_safe_noop_off_windows(self):
        with patch.object(theme.sys, "platform", "linux"):
            self.assertFalse(theme.apply_windows_dwm_chrome(12345, is_dark=True))
            self.assertFalse(theme.apply_windows_dwm_chrome(0, is_dark=False))


if __name__ == "__main__":
    unittest.main()
