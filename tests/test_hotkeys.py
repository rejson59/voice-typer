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


if __name__ == "__main__":
    unittest.main()
