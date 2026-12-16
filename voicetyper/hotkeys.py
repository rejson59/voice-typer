"""System-wide keyboard listener for configurable PTT/toggle and Escape."""
from __future__ import annotations

import sys
import threading

try:
    from pynput import keyboard
except Exception:  # pragma: no cover - headless test environments without display server
    keyboard = None

VOICETYPER_INJECTED_EXTRA_INFO = 0x56545950


class GlobalHotkey:
    def __init__(
        self,
        hotkey: str,
        pressed,
        released,
        escape,
        captured,
        capture_cancelled=None,
        start_listener: bool = True,
    ):
        self.hotkey = hotkey
        self.on_pressed = pressed
        self.on_released = released
        self.on_escape = escape
        self.on_captured = captured
        self.on_capture_cancelled = capture_cancelled
        self._lock = threading.Lock()
        self._capture = False
        self._down = False
        self._down_vk: int | None = None
        self._listener = None
        if start_listener:
            if keyboard is None:
                raise RuntimeError("Moduł pynput.keyboard jest niedostępny.")
            kwargs = {}
            if sys.platform == "win32":
                kwargs["win32_event_filter"] = self._win32_event_filter
            self._listener = keyboard.Listener(on_press=self._press, on_release=self._release, **kwargs)
            self._listener.daemon = True
            self._listener.start()

    @staticmethod
    def _win32_event_filter(_msg, data) -> bool:
        """Ignore synthetic keystrokes injected by VoiceTyper itself while letting external remappers work."""
        return getattr(data, "dwExtraInfo", 0) != VOICETYPER_INJECTED_EXTRA_INFO

    @staticmethod
    def key_name(key) -> str | None:
        if keyboard is not None and isinstance(key, keyboard.KeyCode):
            if key.char:
                return key.char.lower()
            if key.vk is not None:
                return f"vk_{key.vk}"
        elif hasattr(key, "char") or hasattr(key, "vk"):
            char = getattr(key, "char", None)
            if char:
                return char.lower()
            vk = getattr(key, "vk", None)
            if vk is not None:
                return f"vk_{vk}"
        name = getattr(key, "name", None)
        return name.lower() if name else None

    @staticmethod
    def _key_vk(key) -> int | None:
        vk = getattr(key, "vk", None)
        if vk is not None:
            return vk
        value = getattr(key, "value", None)
        return getattr(value, "vk", None) if value is not None else None

    @staticmethod
    def display_name(name: str) -> str:
        labels = {
            "ctrl_r": "Right Ctrl", "ctrl_l": "Left Ctrl",
            "alt_r": "Right Alt", "alt_l": "Left Alt",
            "shift_r": "Right Shift", "shift_l": "Left Shift",
            "esc": "Esc", "space": "Space",
        }
        return labels.get(name, name.upper() if name.startswith("f") and name[1:].isdigit() else name)

    def set_hotkey(self, hotkey: str) -> None:
        with self._lock:
            self.hotkey = hotkey
            self._down = False
            self._down_vk = None
            self._capture = False

    def capture_next(self) -> None:
        with self._lock:
            self._capture = True

    def cancel_capture(self) -> bool:
        with self._lock:
            was_capturing = self._capture
            self._capture = False
        return was_capturing

    def _press(self, key):
        name = self.key_name(key)
        if not name:
            return
        vk = self._key_vk(key)
        action = None
        captured_name = None
        with self._lock:
            if self._capture:
                self._capture = False
                if name == "esc":
                    # Escape cancels key capture and remains reserved for aborting dictation.
                    action = "capture_cancelled"
                else:
                    self.hotkey = name
                    self._down = False
                    self._down_vk = None
                    captured_name = name
                    action = "captured"
            elif name == "esc":
                action = "escape"
            elif name == self.hotkey and not self._down:
                self._down = True
                self._down_vk = vk
                action = "pressed"
        if action == "captured" and captured_name is not None:
            self.on_captured(captured_name)
        elif action == "capture_cancelled" and self.on_capture_cancelled:
            self.on_capture_cancelled()
        elif action == "escape":
            self.on_escape()
        elif action == "pressed":
            self.on_pressed()

    def _release(self, key):
        name = self.key_name(key)
        vk = self._key_vk(key)
        should_emit = False
        with self._lock:
            if self._down and (
                name == self.hotkey
                or (self._down_vk is not None and vk is not None and vk == self._down_vk)
            ):
                self._down = False
                self._down_vk = None
                should_emit = True
        if should_emit:
            self.on_released()

    def stop(self):
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
