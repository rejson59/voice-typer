#[cfg(windows)]
mod platform {
    use crate::win_integration;
    use std::ptr;
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::sync::{Mutex, OnceLock};
    use std::thread;
    use std::time::Duration;
    use windows_sys::Win32::System::DataExchange::{
        CloseClipboard, EmptyClipboard, EnumClipboardFormats, GetClipboardData,
        GetClipboardSequenceNumber, OpenClipboard, SetClipboardData,
    };
    use windows_sys::Win32::System::Memory::{
        GlobalAlloc, GlobalLock, GlobalSize, GlobalUnlock, GMEM_MOVEABLE,
    };
    use windows_sys::Win32::System::Ole::CF_UNICODETEXT;
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
        SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE,
        VK_BACK, VK_CONTROL, VK_RETURN,
    };

    static PASTE_RESTORE_GEN: AtomicU64 = AtomicU64::new(0);
    static PENDING_RESTORE_SNAP: OnceLock<Mutex<Option<ClipboardSnapshot>>> = OnceLock::new();

    struct SavedClipboardFormat {
        format: u32,
        bytes: Vec<u8>,
    }

    pub struct ClipboardSnapshot {
        formats: Vec<SavedClipboardFormat>,
        seq_after_modify: u32,
    }

    fn open_clipboard_retry() -> bool {
        for _ in 0..8 {
            if unsafe { OpenClipboard(ptr::null_mut()) } != 0 {
                return true;
            }
            thread::sleep(Duration::from_millis(12));
        }
        false
    }

    pub fn read_clipboard_text() -> Option<String> {
        if !open_clipboard_retry() {
            return None;
        }
        let result = unsafe {
            let handle = GetClipboardData(CF_UNICODETEXT as u32);
            if handle.is_null() {
                None
            } else {
                let ptr = GlobalLock(handle) as *const u16;
                if ptr.is_null() {
                    None
                } else {
                    let mut len = 0usize;
                    while *ptr.add(len) != 0 {
                        len += 1;
                        if len > 1_000_000 {
                            break;
                        }
                    }
                    let slice = std::slice::from_raw_parts(ptr, len);
                    let s = String::from_utf16_lossy(slice);
                    GlobalUnlock(handle);
                    Some(s)
                }
            }
        };
        unsafe { CloseClipboard() };
        result
    }

    pub fn copy_text_to_clipboard(text: &str) -> Result<(), String> {
        if !open_clipboard_retry() {
            return Err("Schowek Windows jest zajęty przez inną aplikację.".to_string());
        }
        let mut utf16: Vec<u16> = text.encode_utf16().collect();
        utf16.push(0);
        let byte_len = utf16.len() * 2;
        let ok = unsafe {
            EmptyClipboard();
            let hmem = GlobalAlloc(GMEM_MOVEABLE, byte_len);
            if hmem.is_null() {
                false
            } else {
                let dst = GlobalLock(hmem) as *mut u16;
                if dst.is_null() {
                    false
                } else {
                    ptr::copy_nonoverlapping(utf16.as_ptr(), dst, utf16.len());
                    GlobalUnlock(hmem);
                    !SetClipboardData(CF_UNICODETEXT as u32, hmem).is_null()
                }
            }
        };
        unsafe { CloseClipboard() };
        if ok {
            Ok(())
        } else {
            Err("Nie udało się zapisać tekstu w schowku.".to_string())
        }
    }

    /// Snapshot all standard clipboard formats (text, DIB images, file lists) before modifying clipboard.
    pub fn snapshot_clipboard() -> Option<ClipboardSnapshot> {
        if !open_clipboard_retry() {
            return None;
        }
        let mut saved = Vec::new();
        unsafe {
            let mut fmt = EnumClipboardFormats(0);
            while fmt != 0 {
                // Capture safe global-memory formats (Unicode text, HDROP=15, DIB=8/17)
                if matches!(fmt, 1 | 7 | 8 | 13 | 15 | 17) {
                    let h = GetClipboardData(fmt);
                    if !h.is_null() {
                        let sz = GlobalSize(h);
                        if sz > 0 && sz <= 16 * 1024 * 1024 {
                            let p = GlobalLock(h) as *const u8;
                            if !p.is_null() {
                                let slice = std::slice::from_raw_parts(p, sz);
                                saved.push(SavedClipboardFormat {
                                    format: fmt,
                                    bytes: slice.to_vec(),
                                });
                                GlobalUnlock(h);
                            }
                        }
                    }
                }
                fmt = EnumClipboardFormats(fmt);
            }
            CloseClipboard();
        }
        Some(ClipboardSnapshot {
            formats: saved,
            seq_after_modify: unsafe { GetClipboardSequenceNumber() },
        })
    }

    pub fn restore_clipboard(snap: ClipboardSnapshot) {
        let current_seq = unsafe { GetClipboardSequenceNumber() };
        // Do not overwrite if the user manually copied something else in the meantime.
        if current_seq != snap.seq_after_modify && snap.seq_after_modify != 0 {
            return;
        }
        if !open_clipboard_retry() {
            return;
        }
        unsafe {
            EmptyClipboard();
            for item in &snap.formats {
                let hmem = GlobalAlloc(GMEM_MOVEABLE, item.bytes.len());
                if !hmem.is_null() {
                    let dst = GlobalLock(hmem) as *mut u8;
                    if !dst.is_null() {
                        ptr::copy_nonoverlapping(item.bytes.as_ptr(), dst, item.bytes.len());
                        GlobalUnlock(hmem);
                        let _ = SetClipboardData(item.format, hmem);
                    }
                }
            }
            CloseClipboard();
        }
    }

    fn vk_input(vk: u16, key_up: bool) -> INPUT {
        INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: vk,
                    wScan: 0,
                    dwFlags: if key_up { KEYEVENTF_KEYUP } else { 0 },
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        }
    }

    /// Send Unicode characters in small paced batches so Windows' input queue never drops
    /// characters even on long texts or slow web/Electron text editors.
    fn type_text_chunked_unicode(text: &str) {
        if text.is_empty() {
            return;
        }
        let mut inputs: Vec<INPUT> = Vec::with_capacity(text.len() * 2);
        for ch in text.chars() {
            if ch == '\r' {
                continue;
            }
            if ch == '\n' {
                inputs.push(vk_input(VK_RETURN, false));
                inputs.push(vk_input(VK_RETURN, true));
                continue;
            }
            let mut buf = [0u16; 2];
            for code_unit in ch.encode_utf16(&mut buf) {
                inputs.push(INPUT {
                    r#type: INPUT_KEYBOARD,
                    Anonymous: INPUT_0 {
                        ki: KEYBDINPUT {
                            wVk: 0,
                            wScan: *code_unit,
                            dwFlags: KEYEVENTF_UNICODE,
                            time: 0,
                            dwExtraInfo: 0,
                        },
                    },
                });
                inputs.push(INPUT {
                    r#type: INPUT_KEYBOARD,
                    Anonymous: INPUT_0 {
                        ki: KEYBDINPUT {
                            wVk: 0,
                            wScan: *code_unit,
                            dwFlags: KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                            time: 0,
                            dwExtraInfo: 0,
                        },
                    },
                });
            }
        }
        // Max 16 characters (32 INPUT structs) per SendInput call prevents message-queue truncation.
        const BATCH_EVENTS: usize = 32;
        for (idx, chunk) in inputs.chunks(BATCH_EVENTS).enumerate() {
            if idx > 0 {
                thread::sleep(Duration::from_millis(3));
            }
            unsafe {
                SendInput(
                    chunk.len() as u32,
                    chunk.as_ptr(),
                    std::mem::size_of::<INPUT>() as i32,
                );
            }
        }
    }

    fn is_legacy_console_foreground() -> bool {
        let (proc_name, _) = win_integration::active_foreground_app();
        let lower = proc_name.to_ascii_lowercase();
        lower == "cmd.exe" || lower == "conhost.exe"
    }

    /// Atomically paste arbitrarily long or multi-line text via Ctrl+V while preserving and
    /// safely restoring the user's previous clipboard contents after the target app reads it.
    fn paste_text_preserving_clipboard(text: &str) -> bool {
        let lock = PENDING_RESTORE_SNAP.get_or_init(|| Mutex::new(None));
        // Invalidate any pending restore from a previous chunk *before* touching the clipboard, so
        // an older restore timer can never overwrite the text we are about to paste.
        let my_gen = PASTE_RESTORE_GEN.fetch_add(1, Ordering::SeqCst) + 1;

        let mut captured_fresh = false;
        let mut snapshot_ok = true;
        if let Ok(mut guard) = lock.lock() {
            if guard.is_none() {
                match snapshot_clipboard() {
                    Some(snap) => {
                        *guard = Some(snap);
                        captured_fresh = true;
                    }
                    // Without a snapshot we could not restore the user's clipboard, so fall back
                    // to direct Unicode typing instead of hijacking the clipboard.
                    None => snapshot_ok = false,
                }
            }
        }
        if !snapshot_ok {
            return false;
        }

        // Normalize bare LF to CRLF for maximum compatibility with Windows RichEdit/Notepad.
        let normalized = text.replace("\r\n", "\n").replace('\n', "\r\n");
        if copy_text_to_clipboard(&normalized).is_err() {
            if captured_fresh {
                if let Ok(mut guard) = lock.lock() {
                    *guard = None;
                }
            }
            return false;
        }

        let seq_after_copy = unsafe { GetClipboardSequenceNumber() };
        if let Ok(mut guard) = lock.lock() {
            if let Some(ref mut snap) = *guard {
                snap.seq_after_modify = seq_after_copy;
            }
        }

        let inputs = [
            vk_input(VK_CONTROL, false),
            vk_input(b'V' as u16, false),
            vk_input(b'V' as u16, true),
            vk_input(VK_CONTROL, true),
        ];
        unsafe {
            SendInput(4, inputs.as_ptr(), std::mem::size_of::<INPUT>() as i32);
        }

        // Wait briefly so the foreground app consumes WM_PASTE before any subsequent live chunk
        // can overwrite the clipboard.
        thread::sleep(Duration::from_millis(85));

        let _ = thread::Builder::new()
            .name("voicetyper-clip-restore".to_string())
            .spawn(move || {
                // Give browsers / Electron / Office apps ample time to process WM_PASTE.
                thread::sleep(Duration::from_millis(260));
                if PASTE_RESTORE_GEN.load(Ordering::SeqCst) != my_gen {
                    return;
                }
                let snap_opt = PENDING_RESTORE_SNAP
                    .get()
                    .and_then(|m| m.lock().ok())
                    .and_then(|mut g| g.take());
                if let Some(snap) = snap_opt {
                    restore_clipboard(snap);
                }
            });

        true
    }

    /// Insert arbitrary UTF-8 text (including Polish diacritics & newlines) reliably into any
    /// active Windows field: uses fast clipboard Ctrl+V (with automatic snapshot/restore) for
    /// sentences & multi-line text so no characters are ever dropped, and paced Unicode SendInput
    /// for short snippets or legacy consoles.
    pub fn type_text_unicode(text: &str) {
        if text.is_empty() {
            return;
        }
        let char_count = text.chars().count();
        let needs_paste = (char_count > 24 || text.contains('\n')) && !is_legacy_console_foreground();
        if needs_paste && paste_text_preserving_clipboard(text) {
            return;
        }
        type_text_chunked_unicode(text);
    }

    pub fn send_backspaces(count: usize) {
        if count == 0 {
            return;
        }
        let mut inputs = Vec::with_capacity(count * 2);
        for _ in 0..count {
            inputs.push(vk_input(VK_BACK, false));
            inputs.push(vk_input(VK_BACK, true));
        }
        for (idx, chunk) in inputs.chunks(32).enumerate() {
            if idx > 0 {
                thread::sleep(Duration::from_millis(2));
            }
            unsafe {
                SendInput(
                    chunk.len() as u32,
                    chunk.as_ptr(),
                    std::mem::size_of::<INPUT>() as i32,
                );
            }
        }
    }

    pub fn press_enter() {
        let inputs = [vk_input(VK_RETURN, false), vk_input(VK_RETURN, true)];
        unsafe {
            SendInput(2, inputs.as_ptr(), std::mem::size_of::<INPUT>() as i32);
        }
    }

    /// Capture currently selected text in the active window using Ctrl+C while preserving clipboard.
    pub fn capture_selection_preserving_clipboard() -> Option<String> {
        let mut snap = snapshot_clipboard();
        let _ = copy_text_to_clipboard("");
        let seq_before = unsafe { GetClipboardSequenceNumber() };

        // Send Ctrl+C
        let inputs = [
            vk_input(VK_CONTROL, false),
            vk_input(b'C' as u16, false),
            vk_input(b'C' as u16, true),
            vk_input(VK_CONTROL, true),
        ];
        unsafe {
            SendInput(4, inputs.as_ptr(), std::mem::size_of::<INPUT>() as i32);
        }

        let mut selected = None;
        for _ in 0..15 {
            thread::sleep(Duration::from_millis(20));
            let seq_now = unsafe { GetClipboardSequenceNumber() };
            if seq_now != seq_before {
                selected = read_clipboard_text().filter(|s| !s.trim().is_empty());
                break;
            }
        }

        if let Some(ref mut s) = snap {
            s.seq_after_modify = unsafe { GetClipboardSequenceNumber() };
        }
        if let Some(s) = snap {
            restore_clipboard(s);
        }
        selected
    }
}

#[cfg(not(windows))]
mod platform {
    pub fn read_clipboard_text() -> Option<String> { None }
    pub fn copy_text_to_clipboard(_text: &str) -> Result<(), String> { Ok(()) }
    pub fn type_text_unicode(_text: &str) {}
    pub fn send_backspaces(_count: usize) {}
    pub fn press_enter() {}
    pub fn capture_selection_preserving_clipboard() -> Option<String> { None }
}

pub use platform::*;
