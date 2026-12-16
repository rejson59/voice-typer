"""System-wide keyboard & mouse listener for single keys, combos, side mouse buttons, and Escape."""
from __future__ import annotations

import sys
import threading

try:
    from pynput import keyboard, mouse
except Exception:  # pragma: no cover - headless test environments without display server
    keyboard = None
    mouse = None

VOICETYPER_INJECTED_EXTRA_INFO = 0x56545950

_MODIFIER_ALIASES: dict[str, str] = {
    "ctrl": "ctrl",
    "ctrl_l": "ctrl",
    "ctrl_r": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "alt_l": "alt",
    "alt_r": "alt",
    "alt_gr": "alt",
    "shift": "shift",
    "shift_l": "shift",
    "shift_r": "shift",
    "cmd": "win",
    "cmd_l": "win",
    "cmd_r": "win",
    "win": "win",
    "super": "win",
}
_MODIFIER_ORDER = ("ctrl", "alt", "shift", "win")
_MOUSE_BUTTON_MAP = {
    "x1": "mouse_x1",
    "x2": "mouse_x2",
    "middle": "mouse_middle",
}


def normalize_hotkey(spec: str) -> str:
    """Normalize single keys, multi-key combos ('Alt+Space' -> 'alt+space'), or mouse buttons."""
    raw = (spec or "").strip().lower()
    if not raw:
        return ""
    if "+" not in raw:
        return raw
    parts = [part.strip() for part in raw.split("+") if part.strip()]
    if len(parts) <= 1:
        return parts[0] if parts else ""
    mods: set[str] = set()
    trigger = ""
    for part in parts:
        canonical_mod = _MODIFIER_ALIASES.get(part)
        if canonical_mod is not None and len(parts) > 1:
            mods.add(canonical_mod)
        else:
            trigger = part
    if not trigger:
        # Combo consisting solely of modifiers (e.g. "ctrl+win") -> use canonical order.
        ordered = [m for m in _MODIFIER_ORDER if m in mods]
        return "+".join(ordered)
    ordered_mods = [m for m in _MODIFIER_ORDER if m in mods]
    return "+".join(ordered_mods + [trigger]) if ordered_mods else trigger


def parse_hotkey(spec: str) -> tuple[frozenset[str], str]:
    """Return ``(required_modifiers, trigger_key)`` for a hotkey string."""
    normalized = normalize_hotkey(spec)
    if not normalized:
        return frozenset(), ""
    if "+" not in normalized:
        return frozenset(), normalized
    parts = normalized.split("+")
    return frozenset(parts[:-1]), parts[-1]


def format_hotkey_label(name: str) -> str:
    """Return a concise human-readable label for buttons and tooltips."""
    normalized = normalize_hotkey(name)
    if not normalized:
        return "Wył."
    labels = {
        "ctrl": "Ctrl",
        "ctrl_r": "R-Ctrl",
        "ctrl_l": "L-Ctrl",
        "alt": "Alt",
        "alt_r": "R-Alt",
        "alt_l": "L-Alt",
        "shift": "Shift",
        "shift_r": "R-Shift",
        "shift_l": "L-Shift",
        "win": "Win",
        "cmd": "Win",
        "cmd_l": "L-Win",
        "cmd_r": "R-Win",
        "esc": "Esc",
        "space": "Space",
        "mouse_x1": "Mysz X1",
        "mouse_x2": "Mysz X2",
        "mouse_middle": "Mysz Śr.",
    }
    if "+" in normalized:
        return "+".join(labels.get(part, part.upper()) for part in normalized.split("+"))
    return labels.get(normalized, normalized.upper())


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
        edit_hotkey: str = "",
        edit_pressed=None,
        edit_released=None,
        edit_captured=None,
    ):
        self.hotkey = normalize_hotkey(hotkey)
        self.edit_hotkey = normalize_hotkey(edit_hotkey)
        self.on_pressed = pressed
        self.on_released = released
        self.on_escape = escape
        self.on_captured = captured
        self.on_capture_cancelled = capture_cancelled
        self.on_edit_pressed = edit_pressed
        self.on_edit_released = edit_released
        self.on_edit_captured = edit_captured

        self._lock = threading.Lock()
        self._capture = False
        self._capture_target = "hotkey"
        self._capture_pending_mod: str | None = None
        self._held_modifiers: set[str] = set()

        self._down = False
        self._down_vk: int | None = None
        self._down_trigger: str | None = None

        self._edit_down = False
        self._edit_down_vk: int | None = None
        self._edit_down_trigger: str | None = None

        self._listener = None
        self._mouse_listener = None
        if start_listener:
            if keyboard is None:
                raise RuntimeError("Moduł pynput.keyboard jest niedostępny.")
            kwargs = {}
            if sys.platform == "win32":
                kwargs["win32_event_filter"] = self._win32_event_filter
            self._listener = keyboard.Listener(on_press=self._press, on_release=self._release, **kwargs)
            self._listener.daemon = True
            self._listener.start()
            if mouse is not None:
                try:
                    self._mouse_listener = mouse.Listener(on_click=self._mouse_click)
                    self._mouse_listener.daemon = True
                    self._mouse_listener.start()
                except Exception:
                    self._mouse_listener = None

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
        return format_hotkey_label(name)

    def set_hotkey(self, hotkey: str) -> None:
        with self._lock:
            self.hotkey = normalize_hotkey(hotkey)
            self._down = False
            self._down_vk = None
            self._down_trigger = None
            self._capture = False
            self._capture_pending_mod = None

    def set_edit_hotkey(self, hotkey: str) -> None:
        with self._lock:
            self.edit_hotkey = normalize_hotkey(hotkey)
            self._edit_down = False
            self._edit_down_vk = None
            self._edit_down_trigger = None
            self._capture = False
            self._capture_pending_mod = None

    def capture_next(self, target: str = "hotkey") -> None:
        with self._lock:
            self._capture = True
            self._capture_target = "edit_hotkey" if target == "edit_hotkey" else "hotkey"
            self._capture_pending_mod = None

    def cancel_capture(self) -> bool:
        with self._lock:
            was_capturing = self._capture
            self._capture = False
            self._capture_pending_mod = None
        return was_capturing

    def _matches_binding(self, binding: str, name: str) -> bool:
        if not binding:
            return False
        req_mods, trigger = parse_hotkey(binding)
        if not req_mods:
            return name == trigger
        # For modifier-only combos like "ctrl+win", trigger is a canonical modifier.
        canonical = _MODIFIER_ALIASES.get(name, name)
        if trigger in _MODIFIER_ORDER:
            return canonical == trigger and req_mods.issubset(self._held_modifiers)
        return name == trigger and req_mods.issubset(self._held_modifiers)

    def _commit_captured(self, spec: str) -> tuple[str, str]:
        normalized = normalize_hotkey(spec)
        target = self._capture_target
        self._capture = False
        self._capture_pending_mod = None
        if target == "edit_hotkey":
            self.edit_hotkey = normalized
            self._edit_down = False
            self._edit_down_vk = None
            self._edit_down_trigger = None
            return "edit_captured", normalized
        self.hotkey = normalized
        self._down = False
        self._down_vk = None
        self._down_trigger = None
        return "captured", normalized

    def _dispatch_action(self, action: str | None, captured_name: str | None = None) -> None:
        if action == "captured" and captured_name is not None:
            self.on_captured(captured_name)
        elif action == "edit_captured" and captured_name is not None and self.on_edit_captured:
            self.on_edit_captured(captured_name)
        elif action == "capture_cancelled" and self.on_capture_cancelled:
            self.on_capture_cancelled()
        elif action == "escape":
            self.on_escape()
        elif action == "pressed":
            self.on_pressed()
        elif action == "edit_pressed" and self.on_edit_pressed:
            self.on_edit_pressed()

    def _press(self, key):
        name = self.key_name(key)
        if not name:
            return
        vk = self._key_vk(key)
        canonical_mod = _MODIFIER_ALIASES.get(name)
        action = None
        captured_name = None

        with self._lock:
            if canonical_mod is not None:
                self._held_modifiers.add(canonical_mod)

            if self._capture:
                if name == "esc":
                    self._capture = False
                    self._capture_pending_mod = None
                    action = "capture_cancelled"
                elif canonical_mod is not None and len(self._held_modifiers) == 1:
                    # Wait briefly for a second key (combo like Alt+Space); if released
                    # alone, _release commits the standalone modifier (e.g. ctrl_r).
                    self._capture_pending_mod = name
                elif canonical_mod is not None and len(self._held_modifiers) >= 2:
                    combo = "+".join(m for m in _MODIFIER_ORDER if m in self._held_modifiers)
                    action, captured_name = self._commit_captured(combo)
                else:
                    if self._held_modifiers:
                        combo = "+".join([m for m in _MODIFIER_ORDER if m in self._held_modifiers] + [name])
                        action, captured_name = self._commit_captured(combo)
                    else:
                        action, captured_name = self._commit_captured(name)
            elif name == "esc":
                action = "escape"
            elif self._matches_binding(self.hotkey, name) and not self._down:
                self._down = True
                self._down_vk = vk
                self._down_trigger = name
                action = "pressed"
            elif (
                self.edit_hotkey
                and self.edit_hotkey != self.hotkey
                and self._matches_binding(self.edit_hotkey, name)
                and not self._edit_down
            ):
                self._edit_down = True
                self._edit_down_vk = vk
                self._edit_down_trigger = name
                action = "edit_pressed"

        self._dispatch_action(action, captured_name)

    def _release(self, key):
        name = self.key_name(key)
        vk = self._key_vk(key)
        canonical_mod = _MODIFIER_ALIASES.get(name or "")
        should_emit = False
        should_emit_edit = False
        capture_action = None
        captured_name = None

        with self._lock:
            if self._capture and self._capture_pending_mod and name == self._capture_pending_mod:
                capture_action, captured_name = self._commit_captured(self._capture_pending_mod)

            if canonical_mod is not None:
                self._held_modifiers.discard(canonical_mod)

            if self._down:
                req_mods, trigger = parse_hotkey(self.hotkey)
                matches_trigger = (
                    name == self._down_trigger
                    or name == trigger
                    or (self._down_vk is not None and vk is not None and vk == self._down_vk)
                )
                released_required_mod = canonical_mod is not None and canonical_mod in req_mods
                if matches_trigger or released_required_mod:
                    self._down = False
                    self._down_vk = None
                    self._down_trigger = None
                    should_emit = True

            if self._edit_down:
                req_mods, trigger = parse_hotkey(self.edit_hotkey)
                matches_trigger = (
                    name == self._edit_down_trigger
                    or name == trigger
                    or (self._edit_down_vk is not None and vk is not None and vk == self._edit_down_vk)
                )
                released_required_mod = canonical_mod is not None and canonical_mod in req_mods
                if matches_trigger or released_required_mod:
                    self._edit_down = False
                    self._edit_down_vk = None
                    self._edit_down_trigger = None
                    should_emit_edit = True

        if capture_action is not None:
            self._dispatch_action(capture_action, captured_name)
        if should_emit:
            self.on_released()
        if should_emit_edit and self.on_edit_released:
            self.on_edit_released()

    def _mouse_click(self, _x, _y, button, pressed: bool):
        btn_name = getattr(button, "name", "")
        mapped = _MOUSE_BUTTON_MAP.get(str(btn_name).lower())
        if not mapped:
            return
        action = None
        captured_name = None
        should_release = False
        should_release_edit = False

        with self._lock:
            if pressed:
                if self._capture:
                    if self._held_modifiers:
                        combo = "+".join([m for m in _MODIFIER_ORDER if m in self._held_modifiers] + [mapped])
                        action, captured_name = self._commit_captured(combo)
                    else:
                        action, captured_name = self._commit_captured(mapped)
                elif self._matches_binding(self.hotkey, mapped) and not self._down:
                    self._down = True
                    self._down_vk = None
                    self._down_trigger = mapped
                    action = "pressed"
                elif (
                    self.edit_hotkey
                    and self.edit_hotkey != self.hotkey
                    and self._matches_binding(self.edit_hotkey, mapped)
                    and not self._edit_down
                ):
                    self._edit_down = True
                    self._edit_down_vk = None
                    self._edit_down_trigger = mapped
                    action = "edit_pressed"
            else:
                if self._down and self._down_trigger == mapped:
                    self._down = False
                    self._down_trigger = None
                    should_release = True
                if self._edit_down and self._edit_down_trigger == mapped:
                    self._edit_down = False
                    self._edit_down_trigger = None
                    should_release_edit = True

        if action is not None:
            self._dispatch_action(action, captured_name)
        if should_release:
            self.on_released()
        if should_release_edit and self.on_edit_released:
            self.on_edit_released()

    def stop(self):
        for listener in (self._listener, self._mouse_listener):
            if listener is not None:
                try:
                    listener.stop()
                except Exception:
                    pass
