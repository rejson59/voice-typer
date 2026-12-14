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


def physical_point_to_logical(
    point: tuple[int, int],
    monitor_physical: tuple[int, int, int, int],
    screen_logical: tuple[int, int, int, int],
) -> tuple[int, int]:
    """Map a Win32/UIA physical screen point into Qt logical screen coordinates.

    Both ``monitor_physical`` and ``screen_logical`` use exclusive right/bottom
    bounds ``(left, top, right, bottom)``, i.e. ``right = left + width``.
    """
    m_left, m_top, m_right, m_bottom = map(int, monitor_physical)
    s_left, s_top, s_right, s_bottom = map(int, screen_logical)
    m_width, m_height = m_right - m_left, m_bottom - m_top
    s_width, s_height = s_right - s_left, s_bottom - s_top
    if m_width <= 0 or m_height <= 0 or s_width <= 0 or s_height <= 0:
        return int(point[0]), int(point[1])
    scale_x = s_width / m_width
    scale_y = s_height / m_height
    x = s_left + round((int(point[0]) - m_left) * scale_x)
    y = s_top + round((int(point[1]) - m_top) * scale_y)
    return x, y


def physical_rect_to_logical(
    rect: tuple[int, int, int, int],
    monitor_physical: tuple[int, int, int, int],
    screen_logical: tuple[int, int, int, int],
) -> tuple[int, int, int, int]:
    """Map a Win32/UIA physical rectangle into Qt logical screen coordinates."""
    left, top = physical_point_to_logical((rect[0], rect[1]), monitor_physical, screen_logical)
    right, bottom = physical_point_to_logical((rect[2], rect[3]), monitor_physical, screen_logical)
    return left, top, right, bottom
