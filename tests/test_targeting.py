import unittest

from voicetyper.targeting import (
    focused_caret_bounds,
    focused_text_bounds,
    physical_point_to_logical,
    physical_rect_to_logical,
)


class FakeRect:
    def __init__(self, left, top, right, bottom):
        self.left, self.top, self.right, self.bottom = left, top, right, bottom


class FakeControl:
    def __init__(self, kind, bounds, parent=None):
        self.ControlType = kind
        self.BoundingRectangle = FakeRect(*bounds)
        self.parent = parent

    def GetParentControl(self):
        return self.parent


class FakeTextRange:
    def __init__(self, rects):
        self.rects = rects

    def GetBoundingRectangles(self):
        return self.rects


class FakeTextPattern:
    def __init__(self, rects):
        self.pattern = self
        self.rects = rects

    def GetCaretRange(self):
        return True, FakeTextRange(self.rects)


class FakeAutomation:
    class PatternId:
        TextPattern2 = 10024

    def TextRange(self, textRange):
        return textRange


class FakeCaretControl(FakeControl):
    def __init__(self, rects, parent=None):
        super().__init__(50004, (160, 300, 620, 360), parent)
        self.pattern = FakeTextPattern(rects)

    def GetPattern(self, _pattern_id):
        return self.pattern


class FocusedTextBoundsTests(unittest.TestCase):
    def test_returns_active_caret_rect_from_text_pattern2(self):
        control = FakeCaretControl([FakeRect(310, 334, 311, 352)])
        self.assertEqual(focused_caret_bounds(control, FakeAutomation(), (100, 100, 900, 700)),
                         (310, 334, 311, 352))

    def test_returns_focused_edit_bounds_inside_window(self):
        edit = FakeControl(50004, (160, 420, 540, 465))
        self.assertEqual(focused_text_bounds(edit, (100, 100, 900, 700)),
                         (160, 420, 540, 465))

    def test_walks_to_nearest_editable_parent(self):
        edit = FakeControl(50004, (180, 350, 620, 410))
        focused = FakeControl(50020, (200, 360, 300, 390), parent=edit)
        self.assertEqual(focused_text_bounds(focused, (100, 100, 900, 700)),
                         (180, 350, 620, 410))

    def test_rejects_desktop_sized_or_offscreen_controls(self):
        desktop = FakeControl(50030, (0, 0, 1920, 1080))
        offscreen = FakeControl(50004, (1100, 200, 1400, 250))
        self.assertIsNone(focused_text_bounds(desktop, (100, 100, 900, 700)))
        self.assertIsNone(focused_text_bounds(offscreen, (100, 100, 900, 700)))

    def test_physical_to_logical_maps_high_dpi_and_secondary_monitor(self):
        # 150% scaled primary display (2880x1800 physical -> 1920x1200 logical)
        self.assertEqual(
            physical_point_to_logical((1500, 900), (0, 0, 2880, 1800), (0, 0, 1920, 1200)),
            (1000, 600),
        )
        # 125% scaled secondary monitor placed to the right of primary monitor
        self.assertEqual(
            physical_rect_to_logical(
                (3840 + 250, 125, 3840 + 750, 250),
                (3840, 0, 3840 + 2560, 1440),
                (1920, 0, 1920 + 2048, 1152),
            ),
            (1920 + 200, 100, 1920 + 600, 200),
        )


if __name__ == "__main__":
    unittest.main()
