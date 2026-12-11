"""Unicode-safe Windows clipboard insertion with delayed clipboard restoration."""
from __future__ import annotations

import ctypes
import time
import threading

import win32clipboard
import win32con


class ClipboardPaster:
    def paste(self, text: str, target_hwnd: int | None = None) -> None:
        if not text:
            return
        previous = self._read_text()
        self._write_text(text)
        if target_hwnd:
            self._focus_window(target_hwnd)
        time.sleep(0.06)
        self._send_paste()
        threading.Timer(0.9, self._restore, args=(previous, text)).start()

    @staticmethod
    def undo(target_hwnd: int | None = None) -> None:
        if target_hwnd:
            ClipboardPaster._focus_window(target_hwnd)
        time.sleep(0.04)
        user32 = ctypes.windll.user32
        user32.keybd_event(0x11, 0, 0, 0)
        user32.keybd_event(0x5A, 0, 0, 0)  # VK_Z
        user32.keybd_event(0x5A, 0, 2, 0)
        user32.keybd_event(0x11, 0, 2, 0)

    @staticmethod
    def _focus_window(hwnd: int) -> None:
        user32 = ctypes.windll.user32
        if user32.IsWindow(hwnd):
            user32.SetForegroundWindow(hwnd)

    @staticmethod
    def _open_clipboard() -> None:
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

    def _write_text(self, text: str) -> None:
        self._open_clipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
        finally:
            win32clipboard.CloseClipboard()

    def _restore(self, previous: str | None, inserted: str) -> None:
        # If the user has already replaced the clipboard, do not overwrite that.
        try:
            current = self._read_text()
            if current != inserted:
                return
            if previous is None:
                self._open_clipboard()
                try:
                    win32clipboard.EmptyClipboard()
                finally:
                    win32clipboard.CloseClipboard()
            else:
                self._write_text(previous)
        except Exception:
            pass

    @staticmethod
    def _send_paste() -> None:
        user32 = ctypes.windll.user32
        user32.keybd_event(0x11, 0, 0, 0)  # VK_CONTROL down
        user32.keybd_event(0x56, 0, 0, 0)  # V down
        user32.keybd_event(0x56, 0, 2, 0)
        user32.keybd_event(0x11, 0, 2, 0)
