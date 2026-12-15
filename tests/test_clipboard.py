import ctypes
import struct
import types
import unittest
from unittest.mock import patch

import voicetyper.clipboard as clipboard_module
from voicetyper.clipboard import ClipboardPaster, _INPUT, encode_dropfiles


class FakeWin32Clipboard:
    CF_UNICODETEXT = 13
    CF_DIB = 8
    CF_HDROP = 15

    def __init__(self, initial=None, fail_open_times=0):
        self.formats = dict(initial or {})
        self.opened = False
        self.fail_open_times = fail_open_times

    def OpenClipboard(self):
        if self.fail_open_times > 0:
            self.fail_open_times -= 1
            raise OSError("Clipboard busy")
        self.opened = True

    def CloseClipboard(self):
        self.opened = False

    def EmptyClipboard(self):
        self.formats.clear()

    def EnumClipboardFormats(self, fmt):
        keys = list(self.formats.keys())
        if fmt == 0:
            return keys[0] if keys else 0
        return 0

    def IsClipboardFormatAvailable(self, fmt):
        return fmt in self.formats

    def GetClipboardData(self, fmt):
        return self.formats[fmt]

    def SetClipboardData(self, fmt, data):
        self.formats[fmt] = data


class ClipboardPasterTests(unittest.TestCase):
    def test_input_struct_matches_win64_sendinput_size(self):
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(_INPUT), 40)

    def test_encode_dropfiles_produces_valid_unicode_dropfiles_struct(self):
        payload = encode_dropfiles((r"C:\a.txt", r"C:\b.txt"))
        p_files, x, y, f_nc, f_wide = struct.unpack("<IiiII", payload[:20])
        self.assertEqual((p_files, x, y, f_nc, f_wide), (20, 0, 0, 0, 1))
        self.assertEqual(payload[20:].decode("utf-16le"), "C:\\a.txt\0C:\\b.txt\0\0")

    def test_restore_preserves_image_and_file_list_formats(self):
        fake_clip = FakeWin32Clipboard({
            FakeWin32Clipboard.CF_DIB: b"\x28\x00\x00\x00image-bytes",
            FakeWin32Clipboard.CF_HDROP: (r"C:\doc.pdf",),
        })
        fake_con = types.SimpleNamespace(
            CF_UNICODETEXT=FakeWin32Clipboard.CF_UNICODETEXT,
            CF_DIB=FakeWin32Clipboard.CF_DIB,
            CF_HDROP=FakeWin32Clipboard.CF_HDROP,
        )
        paster = ClipboardPaster(restore_delay=0.01)
        with (
            patch.object(clipboard_module, "win32clipboard", fake_clip),
            patch.object(clipboard_module, "win32con", fake_con),
        ):
            snapshot = paster._snapshot()
            paster._write_text("dyktowany tekst")
            self.assertEqual(fake_clip.formats, {FakeWin32Clipboard.CF_UNICODETEXT: "dyktowany tekst"})
            paster._restore(snapshot, "dyktowany tekst")
            self.assertEqual(fake_clip.formats[FakeWin32Clipboard.CF_DIB], b"\x28\x00\x00\x00image-bytes")
            self.assertEqual(
                fake_clip.formats[FakeWin32Clipboard.CF_HDROP],
                encode_dropfiles((r"C:\doc.pdf",)),
            )

    def test_restore_does_not_overwrite_user_clipboard_changes(self):
        fake_clip = FakeWin32Clipboard({FakeWin32Clipboard.CF_UNICODETEXT: "old text"})
        fake_con = types.SimpleNamespace(
            CF_UNICODETEXT=FakeWin32Clipboard.CF_UNICODETEXT,
            CF_DIB=FakeWin32Clipboard.CF_DIB,
            CF_HDROP=FakeWin32Clipboard.CF_HDROP,
        )
        paster = ClipboardPaster()
        with (
            patch.object(clipboard_module, "win32clipboard", fake_clip),
            patch.object(clipboard_module, "win32con", fake_con),
        ):
            snapshot = paster._snapshot()
            paster._write_text("dictated")
            # User copies something else before the timer fires.
            fake_clip.formats[FakeWin32Clipboard.CF_UNICODETEXT] = "user copied"
            paster._restore(snapshot, "dictated")
            self.assertEqual(fake_clip.formats[FakeWin32Clipboard.CF_UNICODETEXT], "user copied")

    def test_copy_text_retries_busy_clipboard_and_cancels_pending_restore(self):
        fake_clip = FakeWin32Clipboard(fail_open_times=2)
        fake_con = types.SimpleNamespace(
            CF_UNICODETEXT=FakeWin32Clipboard.CF_UNICODETEXT,
            CF_DIB=FakeWin32Clipboard.CF_DIB,
            CF_HDROP=FakeWin32Clipboard.CF_HDROP,
        )
        paster = ClipboardPaster()
        cancelled = []
        paster._restore_timer = types.SimpleNamespace(cancel=lambda: cancelled.append(True))
        paster._pending_snapshot = {"empty": False, "text": "stale"}
        with (
            patch.object(clipboard_module, "win32clipboard", fake_clip),
            patch.object(clipboard_module, "win32con", fake_con),
            patch.object(clipboard_module.time, "sleep", return_value=None),
        ):
            paster.copy_text("from history")
            self.assertEqual(fake_clip.formats[FakeWin32Clipboard.CF_UNICODETEXT], "from history")
            self.assertEqual(cancelled, [True])
            self.assertIsNone(paster._pending_snapshot)

    def test_consecutive_pastes_preserve_original_snapshot_until_final_restore(self):
        fake_clip = FakeWin32Clipboard({FakeWin32Clipboard.CF_UNICODETEXT: "original user clip"})
        fake_con = types.SimpleNamespace(
            CF_UNICODETEXT=FakeWin32Clipboard.CF_UNICODETEXT,
            CF_DIB=FakeWin32Clipboard.CF_DIB,
            CF_HDROP=FakeWin32Clipboard.CF_HDROP,
        )
        sent = []
        paster = ClipboardPaster(restore_delay=0.05)
        with (
            patch.object(clipboard_module, "win32clipboard", fake_clip),
            patch.object(clipboard_module, "win32con", fake_con),
            patch.object(clipboard_module.time, "sleep", return_value=None),
            patch.object(paster, "_send_paste", side_effect=lambda: sent.append(fake_clip.formats[FakeWin32Clipboard.CF_UNICODETEXT])),
        ):
            paster.paste("Pierwsze zdanie.")
            paster.paste(" Drugie zdanie.")
            self.assertEqual(sent, ["Pierwsze zdanie.", " Drugie zdanie."])
            self.assertEqual(paster._pending_snapshot["text"], "original user clip")
            paster._restore_timer.cancel()
            paster._on_restore_timer(" Drugie zdanie.")
            self.assertEqual(fake_clip.formats[FakeWin32Clipboard.CF_UNICODETEXT], "original user clip")


if __name__ == "__main__":
    unittest.main()
