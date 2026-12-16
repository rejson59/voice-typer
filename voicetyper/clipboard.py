"""Unicode-safe Windows clipboard insertion with delayed clipboard restoration."""
from __future__ import annotations

import ctypes
import struct
import sys
import threading
import time
from typing import Any

if sys.platform == "win32":
    import win32clipboard
    import win32con
else:
    win32clipboard = None
    win32con = None

_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_VK_CONTROL = 0x11
_VK_C = 0x43
_VK_V = 0x56
_VK_Z = 0x5A
_CONFLICTING_MODIFIERS = (0xA0, 0xA1, 0xA4, 0xA5, 0x5B, 0x5C)  # L/R Shift, L/R Alt, L/R Win


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("_union",)
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("_union", _INPUT_UNION),
    ]


def encode_dropfiles(paths: tuple[str, ...] | list[str]) -> bytes:
    """Build a Win32 CF_HDROP (DROPFILES) payload for Unicode file paths."""
    header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
    body = ("\0".join(str(path) for path in paths) + "\0\0").encode("utf-16le")
    return header + body


class ClipboardPaster:
    def __init__(self, restore_delay: float = 0.9):
        self.restore_delay = float(restore_delay)
        self._lock = threading.Lock()
        self._paste_lock = threading.Lock()
        self._restore_timer: threading.Timer | None = None
        self._pending_snapshot: dict[str, Any] | None = None

    def paste(self, text: str, target_hwnd: int | None = None) -> None:
        if not text:
            return
        with self._paste_lock:
            with self._lock:
                if self._restore_timer is not None:
                    self._restore_timer.cancel()
                    self._restore_timer = None
                if self._pending_snapshot is None:
                    self._pending_snapshot = self._snapshot()
            self._write_text(text)
            need_focus = bool(target_hwnd) and not self._is_foreground(target_hwnd)
            if need_focus:
                self._focus_window(target_hwnd)
                time.sleep(0.045)
            else:
                time.sleep(0.015)
            self._send_paste()
            # Give the target window a brief moment to read the clipboard before
            # another incremental chunk can overwrite it.
            time.sleep(0.045 if need_focus else 0.035)
            with self._lock:
                timer = threading.Timer(self.restore_delay, self._on_restore_timer, args=(text,))
                timer.daemon = True
                self._restore_timer = timer
                timer.start()

    def copy_text(self, text: str) -> None:
        """Copy text intentionally to the clipboard with retries and cancel pending restore."""
        with self._lock:
            if self._restore_timer is not None:
                self._restore_timer.cancel()
                self._restore_timer = None
            self._pending_snapshot = None
        self._write_text(text)

    @staticmethod
    def undo(target_hwnd: int | None = None) -> None:
        if target_hwnd:
            ClipboardPaster._focus_window(target_hwnd)
        time.sleep(0.04)
        ClipboardPaster._send_ctrl_chord(_VK_Z)

    @staticmethod
    def _is_foreground(hwnd: int) -> bool:
        try:
            return int(ctypes.windll.user32.GetForegroundWindow()) == int(hwnd)
        except Exception:
            return False

    @staticmethod
    def _focus_window(hwnd: int) -> None:
        user32 = ctypes.windll.user32
        if user32.IsWindow(hwnd):
            user32.SetForegroundWindow(hwnd)

    @staticmethod
    def _open_clipboard() -> None:
        if win32clipboard is None:
            raise RuntimeError("Schowek Windows jest niedostępny na tej platformie")
        last_error = None
        for _ in range(12):
            try:
                win32clipboard.OpenClipboard()
                return
            except Exception as exc:
                last_error = exc
                time.sleep(0.015)
        raise RuntimeError("Schowek systemowy jest chwilowo zajęty") from last_error

    def _read_text(self) -> str | None:
        try:
            self._open_clipboard()
            try:
                if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                    return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                return None
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            return None

    def _snapshot(self) -> dict[str, Any]:
        """Capture text, image (CF_DIB), and file list (CF_HDROP) clipboard contents."""
        snapshot: dict[str, Any] = {
            "empty": True,
            "text": None,
            "dib": None,
            "files": None,
        }
        try:
            self._open_clipboard()
            try:
                snapshot["empty"] = win32clipboard.EnumClipboardFormats(0) == 0
                if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                    snapshot["text"] = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                if win32clipboard.IsClipboardFormatAvailable(win32con.CF_DIB):
                    dib = win32clipboard.GetClipboardData(win32con.CF_DIB)
                    if isinstance(dib, (bytes, bytearray)):
                        snapshot["dib"] = bytes(dib)
                if win32clipboard.IsClipboardFormatAvailable(win32con.CF_HDROP):
                    files = win32clipboard.GetClipboardData(win32con.CF_HDROP)
                    if isinstance(files, (tuple, list)) and files:
                        snapshot["files"] = tuple(str(path) for path in files)
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            pass
        return snapshot

    def _write_text(self, text: str) -> None:
        self._open_clipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
        finally:
            win32clipboard.CloseClipboard()

    def _on_restore_timer(self, inserted: str) -> None:
        with self._lock:
            snapshot = self._pending_snapshot
            self._pending_snapshot = None
            self._restore_timer = None
        if snapshot is not None:
            self._restore(snapshot, inserted)

    def _restore(self, snapshot: dict[str, Any], inserted: str) -> None:
        # If the user has already replaced the clipboard, do not overwrite that.
        try:
            current = self._read_text()
            if current != inserted:
                return
            has_restorable = any(snapshot.get(key) is not None for key in ("text", "dib", "files"))
            self._open_clipboard()
            try:
                win32clipboard.EmptyClipboard()
                if has_restorable:
                    if snapshot.get("text") is not None:
                        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, snapshot["text"])
                    if snapshot.get("dib") is not None:
                        win32clipboard.SetClipboardData(win32con.CF_DIB, snapshot["dib"])
                    if snapshot.get("files"):
                        win32clipboard.SetClipboardData(
                            win32con.CF_HDROP, encode_dropfiles(snapshot["files"]),
                        )
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            pass

    def read_selection(self, target_hwnd: int | None = None) -> str:
        """Copy the current text selection in ``target_hwnd`` and restore the previous clipboard."""
        if sys.platform != "win32":
            return ""
        sentinel = f"__VOICETYPER_SEL_{time.monotonic_ns()}__"
        with self._lock:
            self._cancel_restore_timer_locked()
            snapshot = self._pending_snapshot if self._pending_snapshot is not None else self._snapshot()
            self._pending_snapshot = None
        try:
            self._write_text(sentinel)
            if target_hwnd and not self._is_foreground(target_hwnd):
                self._focus_target(target_hwnd)
            self._send_ctrl_chord(_VK_C)
            selected = ""
            for _ in range(12):
                time.sleep(0.015)
                current = self._read_text()
                if current is not None and current != sentinel:
                    selected = current
                    break
            return selected.strip()
        except Exception:
            return ""
        finally:
            try:
                current = self._read_text()
                if current is not None:
                    self._restore(snapshot, current)
            except Exception:
                pass

    @staticmethod
    def _send_paste() -> None:
        ClipboardPaster._send_ctrl_chord(_VK_V)

    @staticmethod
    def _key_input(vk: int, key_up: bool = False) -> _INPUT:
        flags = _KEYEVENTF_KEYUP if key_up else 0
        return _INPUT(
            type=_INPUT_KEYBOARD,
            ki=_KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0x56545950),
        )

    @classmethod
    def _send_ctrl_chord(cls, vk: int) -> None:
        user32 = ctypes.windll.user32
        events: list[_INPUT] = []
        # Release any currently held Shift/Alt/Win modifiers so a hotkey like
        # Shift or Alt does not turn Ctrl+V into Ctrl+Shift+V or Ctrl+Alt+V.
        for modifier in _CONFLICTING_MODIFIERS:
            if user32.GetAsyncKeyState(modifier) & 0x8000:
                events.append(cls._key_input(modifier, key_up=True))
        events.extend((
            cls._key_input(_VK_CONTROL, key_up=False),
            cls._key_input(vk, key_up=False),
            cls._key_input(vk, key_up=True),
            cls._key_input(_VK_CONTROL, key_up=True),
        ))
        array_type = _INPUT * len(events)
        user32.SendInput(len(events), array_type(*events), ctypes.sizeof(_INPUT))
