"""Small, platform-neutral helpers for anchoring the recording pill."""
from __future__ import annotations


# UI Automation control types that commonly represent a text-entry target.
_EDITABLE_CONTROL_TYPES = {50004, 50030}  # EditControl, DocumentControl


def focused_caret_bounds(control, automation, window_bounds):
    """Return the caret rectangle from UIA TextPattern2 when the editor supports it."""
    if control is None or not window_bounds:
        return None
    left, top, right, bottom = map(int, window_bounds)
    current = control
    for _ in range(4):
        if current is None:
            break
        try:
            pattern = current.GetPattern(automation.PatternId.TextPattern2)
            if pattern:
                active, raw_range = pattern.pattern.GetCaretRange()
                if active:
                    rectangles = automation.TextRange(textRange=raw_range).GetBoundingRectangles()
                    if rectangles:
                        rect = rectangles[-1]
                        bounds = tuple(map(int, (rect.left, rect.top, rect.right, rect.bottom)))
                        x1, y1, x2, y2 = bounds
                        visible = (x2 >= left - 12 and x1 <= right + 12 and
                                   y2 >= top - 12 and y1 <= bottom + 12)
                        plausible = 0 <= x2 - x1 <= 32 and 6 <= y2 - y1 <= 80
                        if visible and plausible:
                            return bounds
        except Exception:
            pass
        try:
            current = current.GetParentControl()
        except Exception:
            break
    return None


def focused_text_bounds(control, window_bounds):
    """Return a plausible focused text control rectangle inside the target window.

    Browser editors often expose their caret through UI Automation rather than
    Win32's GUI-thread caret APIs. Walk a few focused-element parents and use
    the nearest Edit/Document bounds, rejecting desktop-wide or stale elements.
    ``window_bounds`` and the returned rectangle are (left, top, right, bottom).
    """
    if control is None or not window_bounds:
        return None
    left, top, right, bottom = map(int, window_bounds)
    window_width, window_height = right - left, bottom - top
    if window_width <= 0 or window_height <= 0:
        return None

    current = control
    for _ in range(5):
        if current is None:
            break
        try:
            if int(current.ControlType) in _EDITABLE_CONTROL_TYPES:
                rect = current.BoundingRectangle
                bounds = tuple(map(int, (rect.left, rect.top, rect.right, rect.bottom)))
                x1, y1, x2, y2 = bounds
                width, height = x2 - x1, y2 - y1
                intersects_window = x2 > left and x1 < right and y2 > top and y1 < bottom
                plausible_size = 36 <= width <= window_width and 10 <= height <= min(window_height, 520)
                near_window = (x1 >= left - 12 and x2 <= right + 12 and
                               y1 >= top - 12 and y2 <= bottom + 12)
                if intersects_window and plausible_size and near_window:
                    return bounds
        except Exception:
            pass
        try:
            current = current.GetParentControl()
        except Exception:
            break
    return None
