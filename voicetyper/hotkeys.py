"""System-wide keyboard listener for configurable PTT/toggle and Escape."""
from __future__ import annotations

from pynput import keyboard


class GlobalHotkey:
    def __init__(self, hotkey: str, mode_getter, pressed, released, escape, captured):
        self.hotkey = hotkey
        self.mode_getter = mode_getter
        self.on_pressed = pressed
        self.on_released = released
        self.on_escape = escape
        self.on_captured = captured
        self._capture = False
        self._down = False
        self._listener = keyboard.Listener(on_press=self._press, on_release=self._release)
        self._listener.daemon = True
        self._listener.start()

    @staticmethod
    def key_name(key) -> str | None:
        if isinstance(key, keyboard.KeyCode):
            if key.char:
                return key.char.lower()
            if key.vk is not None:
                return f"vk_{key.vk}"
        name = getattr(key, "name", None)
        return name.lower() if name else None

    @staticmethod
    def display_name(name: str) -> str:
        labels = {"ctrl_r": "Right Ctrl", "ctrl_l": "Left Ctrl", "alt_r": "Right Alt", "alt_l": "Left Alt",
                  "shift_r": "Right Shift", "shift_l": "Left Shift", "esc": "Esc", "space": "Space"}
        return labels.get(name, name.upper() if name.startswith("f") and name[1:].isdigit() else name)

    def set_hotkey(self, hotkey: str) -> None:
        self.hotkey = hotkey
        self._down = False

    def capture_next(self) -> None:
        self._capture = True

    def _press(self, key):
        name = self.key_name(key)
        if not name:
            return
        if self._capture:
            # Escape remains reserved for cancelling the active recording.
            if name == "esc":
                return
            self._capture = False
            self.hotkey = name
            self._down = False
            self.on_captured(name)
            return
        if name == "esc":
            self.on_escape()
            return
        if name == self.hotkey and not self._down:
            self._down = True
            self.on_pressed()

    def _release(self, key):
        name = self.key_name(key)
        if name == self.hotkey and self._down:
            self._down = False
            self.on_released()

    def stop(self):
        try:
            self._listener.stop()
        except Exception:
            pass
