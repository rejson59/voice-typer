import unittest

from voicetyper.window_chrome import clamp_window_rect, sanitize_window_geometry


class WindowChromeGeometryTests(unittest.TestCase):
    def test_sanitize_window_geometry_accepts_valid_and_rejects_corrupt(self):
        valid = sanitize_window_geometry({"x": 120, "y": 80, "w": 980, "h": 700, "maximized": True})
        self.assertEqual(valid, {"x": 120, "y": 80, "w": 980, "h": 700, "maximized": True})

        self.assertIsNone(sanitize_window_geometry(None))
        self.assertIsNone(sanitize_window_geometry([]))
        self.assertIsNone(sanitize_window_geometry({"x": "bad", "y": 0, "w": 900, "h": 700}))
        self.assertIsNone(sanitize_window_geometry({"x": 0, "y": 0, "w": 100, "h": 100}))
        self.assertIsNone(sanitize_window_geometry({"x": 0, "y": 0, "w": 20000, "h": 700}))

    def test_clamp_window_rect_rescues_offscreen_window_after_monitor_disconnect(self):
        primary = (0, 0, 1920, 1040)
        # Saved on a previously attached left monitor that is now disconnected.
        saved = {"x": -2100, "y": 120, "w": 960, "h": 680, "maximized": False}
        x, y, w, h, maximized = clamp_window_rect(saved, [primary])
        self.assertFalse(maximized)
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(x + w, 1920)
        self.assertLessEqual(y + h, 1040)

    def test_clamp_window_rect_shrinks_oversized_window_to_smaller_screen(self):
        laptop = (0, 0, 1366, 728)
        saved = {"x": 400, "y": 200, "w": 1800, "h": 1100, "maximized": True}
        x, y, w, h, maximized = clamp_window_rect(saved, [laptop])
        self.assertTrue(maximized)
        self.assertLessEqual(w, 1366)
        self.assertLessEqual(h, 728)
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(x + w, 1366)
        self.assertLessEqual(y + h, 728)

    def test_clamp_window_rect_preserves_window_on_secondary_monitor(self):
        screens = [(0, 0, 1920, 1040), (1920, 0, 2560, 1400)]
        saved = {"x": 2100, "y": 140, "w": 1000, "h": 720, "maximized": False}
        x, y, w, h, maximized = clamp_window_rect(saved, screens)
        self.assertEqual((x, y, w, h, maximized), (2100, 140, 1000, 720, False))

    def test_clamp_window_rect_handles_empty_screen_list_safely(self):
        saved = {"x": 100, "y": 100, "w": 900, "h": 650, "maximized": False}
        x, y, w, h, maximized = clamp_window_rect(saved, [])
        self.assertGreaterEqual(w, 680)
        self.assertGreaterEqual(h, 500)
        self.assertFalse(maximized)


if __name__ == "__main__":
    unittest.main()
