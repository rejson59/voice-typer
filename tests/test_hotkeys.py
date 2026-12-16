import types
import unittest

from voicetyper.hotkeys import GlobalHotkey


def _fake_key(char=None, vk=None, name=None):
    if name is not None:
        return types.SimpleNamespace(name=name, value=types.SimpleNamespace(vk=vk))
    return types.SimpleNamespace(char=char, vk=vk)


class GlobalHotkeyTests(unittest.TestCase):
    def test_press_and_release_emit_once_per_cycle(self):
        events = []
        hotkey = GlobalHotkey(
            "f9",
            pressed=lambda: events.append("pressed"),
            released=lambda: events.append("released"),
            escape=lambda: events.append("escape"),
            captured=lambda key: events.append(("captured", key)),
            capture_cancelled=lambda: events.append("cancelled"),
            start_listener=False,
        )
        f9 = _fake_key(name="f9", vk=0x78)
        hotkey._press(f9)
        hotkey._press(f9)  # Key auto-repeat must not fire pressed twice
        hotkey._release(f9)
        hotkey._release(f9)
        self.assertEqual(events, ["pressed", "released"])

    def test_release_matches_by_vk_when_modifier_changes_char(self):
        events = []
        hotkey = GlobalHotkey(
            "a",
            pressed=lambda: events.append("pressed"),
            released=lambda: events.append("released"),
            escape=lambda: events.append("escape"),
            captured=lambda key: events.append(("captured", key)),
            start_listener=False,
        )
        # User presses 'a' (vk=0x41), then holds Ctrl so release delivers '\x01' with same vk=0x41.
        hotkey._press(_fake_key(char="a", vk=0x41))
        hotkey._release(_fake_key(char="\x01", vk=0x41))
        # Must not remain stuck down; a second press works immediately.
        hotkey._press(_fake_key(char="a", vk=0x41))
        self.assertEqual(events, ["pressed", "released", "pressed"])

    def test_escape_cancels_key_capture_and_restores_normal_behavior(self):
        events = []
        hotkey = GlobalHotkey(
            "f9",
            pressed=lambda: events.append("pressed"),
            released=lambda: events.append("released"),
            escape=lambda: events.append("escape"),
            captured=lambda key: events.append(("captured", key)),
            capture_cancelled=lambda: events.append("cancelled"),
            start_listener=False,
        )
        hotkey.capture_next()
        hotkey._press(_fake_key(name="esc", vk=0x1B))
        self.assertEqual(events, ["cancelled"])
        self.assertEqual(hotkey.hotkey, "f9")
        # Subsequent Escape outside capture behaves as dictation abort.
        hotkey._press(_fake_key(name="esc", vk=0x1B))
        self.assertEqual(events, ["cancelled", "escape"])

    def test_capture_next_updates_hotkey_and_cancel_capture_clears_flag(self):
        events = []
        hotkey = GlobalHotkey(
            "f9",
            pressed=lambda: events.append("pressed"),
            released=lambda: events.append("released"),
            escape=lambda: events.append("escape"),
            captured=lambda key: events.append(("captured", key)),
            start_listener=False,
        )
        hotkey.capture_next()
        self.assertTrue(hotkey.cancel_capture())
        self.assertFalse(hotkey.cancel_capture())
        hotkey.capture_next()
        hotkey._press(_fake_key(name="f10", vk=0x79))
        self.assertEqual(hotkey.hotkey, "f10")
        self.assertEqual(events, [("captured", "f10")])

    def test_multi_key_combo_side_mouse_button_and_edit_hotkey(self):
        from voicetyper.hotkeys import format_hotkey_label, normalize_hotkey

        self.assertEqual(normalize_hotkey("Shift+Ctrl+Space"), "ctrl+shift+space")
        self.assertEqual(format_hotkey_label("ctrl+shift+space"), "Ctrl+Shift+Space")
        self.assertEqual(format_hotkey_label("mouse_x1"), "Mysz X1")

        events = []
        hotkey = GlobalHotkey(
            "ctrl+shift+space",
            edit_hotkey="mouse_x1",
            pressed=lambda: events.append("dictate_down"),
            released=lambda: events.append("dictate_up"),
            edit_pressed=lambda: events.append("edit_down"),
            edit_released=lambda: events.append("edit_up"),
            escape=lambda: events.append("escape"),
            captured=lambda key: events.append(("captured", key)),
            edit_captured=lambda key: events.append(("edit_captured", key)),
            start_listener=False,
        )
        ctrl = _fake_key(name="ctrl_l", vk=0xA2)
        shift = _fake_key(name="shift_l", vk=0xA0)
        space = _fake_key(name="space", vk=0x20)
        # Pressing Space alone does not fire combo.
        hotkey._press(space)
        hotkey._release(space)
        self.assertEqual(events, [])
        # Holding Ctrl+Shift+Space fires once and releases when any key goes up.
        hotkey._press(ctrl)
        hotkey._press(shift)
        hotkey._press(space)
        hotkey._press(space)
        hotkey._release(space)
        hotkey._release(shift)
        hotkey._release(ctrl)
        # Side mouse button triggers edit_hotkey cleanly.
        x1 = types.SimpleNamespace(name="x1")
        hotkey._mouse_click(0, 0, x1, True)
        hotkey._mouse_click(0, 0, x1, False)
        self.assertEqual(events, ["dictate_down", "dictate_up", "edit_down", "edit_up"])

        # Capturing edit_hotkey binds side mouse button to edit target without overwriting main hotkey.
        hotkey.capture_next("edit_hotkey")
        x2 = types.SimpleNamespace(name="x2")
        hotkey._mouse_click(0, 0, x2, True)
        self.assertEqual(hotkey.hotkey, "ctrl+shift+space")
        self.assertEqual(hotkey.edit_hotkey, "mouse_x2")
        self.assertEqual(events[-1], ("edit_captured", "mouse_x2"))


if __name__ == "__main__":
    unittest.main()
