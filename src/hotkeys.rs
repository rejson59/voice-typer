use std::sync::mpsc::Sender;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HotkeyEvent {
    DictatePressed,
    DictateReleased,
    AiEditPressed,
    AiEditReleased,
    /// Undo the last dictation (pressed twice: re-type it without the AI cleanup).
    UndoLast,
}

/// A full shortcut combination such as `ctrl+alt+z`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct HotkeyCombo {
    pub vk: u32,
    pub ctrl: bool,
    pub alt: bool,
    pub shift: bool,
}

/// Parse a combination like `ctrl+alt+z`, `ctrl+shift+backspace` or a bare `f9`.
///
/// Requires at least one modifier so a plain letter can never be swallowed system-wide.
pub fn parse_hotkey_combo(raw: &str) -> Option<HotkeyCombo> {
    let text = raw.trim().to_ascii_lowercase();
    if text.is_empty() {
        return None;
    }
    let mut ctrl = false;
    let mut alt = false;
    let mut shift = false;
    let mut key: Option<&str> = None;
    for part in text.split('+').map(str::trim).filter(|p| !p.is_empty()) {
        match part {
            "ctrl" | "control" => ctrl = true,
            "alt" => alt = true,
            "shift" => shift = true,
            other => key = Some(other),
        }
    }
    let key = key?;
    if !(ctrl || alt || shift) {
        return None;
    }
    let vk = if key.len() == 1 {
        let ch = key.chars().next()?;
        if ch.is_ascii_alphabetic() {
            0x41 + (ch.to_ascii_uppercase() as u32 - 'A' as u32)
        } else if ch.is_ascii_digit() {
            0x30 + (ch as u32 - '0' as u32)
        } else {
            return None;
        }
    } else {
        match key {
            "backspace" => 0x08,
            "delete" | "del" => 0x2E,
            "space" => 0x20,
            "enter" => 0x0D,
            "f1" => 0x70,
            "f2" => 0x71,
            "f3" => 0x72,
            "f4" => 0x73,
            "f5" => 0x74,
            "f6" => 0x75,
            "f7" => 0x76,
            "f8" => 0x77,
            "f9" => 0x78,
            "f10" => 0x79,
            "f11" => 0x7A,
            "f12" => 0x7B,
            "pause" => 0x13,
            "insert" => 0x2D,
            _ => return None,
        }
    };
    Some(HotkeyCombo {
        vk,
        ctrl,
        alt,
        shift,
    })
}

/// Map a user-facing key name (e.g. "f9", "f10", "pause", "insert") to a Windows VK code.
pub fn parse_vk_code(name: &str) -> u32 {
    match name.trim().to_ascii_lowercase().as_str() {
        "f1" => 0x70,
        "f2" => 0x71,
        "f3" => 0x72,
        "f4" => 0x73,
        "f5" => 0x74,
        "f6" => 0x75,
        "f7" => 0x76,
        "f8" => 0x77,
        "f9" => 0x78,
        "f10" => 0x79,
        "f11" => 0x7A,
        "f12" => 0x7B,
        "pause" => 0x13,
        "scrolllock" => 0x91,
        "insert" => 0x2D,
        "ralt" => 0xA5,
        "rctrl" => 0xA3,
        _ => 0x78, // default F9
    }
}

/// Shortcuts offered for "cofnij ostatnie dyktowanie".
pub fn supported_undo_hotkeys() -> &'static [&'static str] {
    &[
        "ctrl+alt+backspace",
        "ctrl+shift+backspace",
        "ctrl+alt+z",
        "ctrl+shift+z",
        "ctrl+alt+u",
    ]
}

/// Default undo shortcut. Deliberately *not* `ctrl+alt+z`: on the Polish (Programmers) layout
/// `AltGr+Z` is how you type „ż”, and Windows reports AltGr as Ctrl+Alt — the app would eat it.
pub const DEFAULT_UNDO_HOTKEY: &str = "ctrl+alt+backspace";

pub fn supported_hotkey_names() -> &'static [&'static str] {
    &[
        "f2", "f4", "f6", "f7", "f8", "f9", "f10", "f11", "f12", "pause", "scrolllock", "insert",
        "ralt", "rctrl",
    ]
}

#[cfg(windows)]
mod platform {
    use super::*;
    use crate::logging;
    use std::ptr;
    use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
    use std::sync::{Mutex, OnceLock};
    use windows_sys::Win32::Foundation::{LPARAM, LRESULT, WPARAM};
    use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows_sys::Win32::System::Threading::GetCurrentThreadId;
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
        GetAsyncKeyState, VK_CONTROL, VK_LMENU, VK_LSHIFT, VK_MENU, VK_RMENU, VK_RSHIFT, VK_SHIFT,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        CallNextHookEx, DispatchMessageW, GetMessageW, PostThreadMessageW, SetWindowsHookExW,
        TranslateMessage, UnhookWindowsHookEx, KBDLLHOOKSTRUCT, WH_KEYBOARD_LL, WM_KEYDOWN,
        WM_KEYUP, WM_QUIT, WM_SYSKEYDOWN, WM_SYSKEYUP,
    };

    /// `KBDLLHOOKSTRUCT.flags` bit set for every synthesized (SendInput) event.
    const LLKHF_INJECTED_FLAG: u32 = 0x0000_0010;

    static DICTATE_VK: AtomicU32 = AtomicU32::new(0x78); // F9
    static AI_EDIT_VK: AtomicU32 = AtomicU32::new(0x79); // F10
    static UNDO_VK: AtomicU32 = AtomicU32::new(0x08); // Backspace
    static UNDO_CTRL: AtomicBool = AtomicBool::new(true);
    static UNDO_ALT: AtomicBool = AtomicBool::new(true);
    static UNDO_SHIFT: AtomicBool = AtomicBool::new(false);
    static DICTATE_DOWN: AtomicBool = AtomicBool::new(false);
    static AI_EDIT_DOWN: AtomicBool = AtomicBool::new(false);
    static UNDO_DOWN: AtomicBool = AtomicBool::new(false);
    static EVENT_TX: OnceLock<Mutex<Option<Sender<HotkeyEvent>>>> = OnceLock::new();

    pub struct GlobalHotkeyListener {
        thread_id: AtomicU32,
        join: Option<std::thread::JoinHandle<()>>,
    }

    impl GlobalHotkeyListener {
        pub fn start(
            dictate_key: &str,
            ai_edit_key: &str,
            undo_key: &str,
            tx: Sender<HotkeyEvent>,
        ) -> Self {
            DICTATE_VK.store(parse_vk_code(dictate_key), Ordering::Relaxed);
            AI_EDIT_VK.store(parse_vk_code(ai_edit_key), Ordering::Relaxed);
            store_undo_combo(undo_key);
            DICTATE_DOWN.store(false, Ordering::Relaxed);
            AI_EDIT_DOWN.store(false, Ordering::Relaxed);
            UNDO_DOWN.store(false, Ordering::Relaxed);

            let lock = EVENT_TX.get_or_init(|| Mutex::new(None));
            if let Ok(mut guard) = lock.lock() {
                *guard = Some(tx);
            }

            let tid_arc = std::sync::Arc::new(AtomicU32::new(0));
            let tid_bg = tid_arc.clone();

            let join = std::thread::Builder::new()
                .name("voicetyper-hotkeys".to_string())
                .spawn(move || unsafe {
                    tid_bg.store(GetCurrentThreadId(), Ordering::SeqCst);
                    let hinst = GetModuleHandleW(ptr::null());
                    let hook = SetWindowsHookExW(WH_KEYBOARD_LL, Some(kb_hook_proc), hinst, 0);
                    if hook.is_null() {
                        logging::log_error("hotkeys", "SetWindowsHookExW(WH_KEYBOARD_LL) failed");
                        return;
                    }
                    let mut msg = std::mem::zeroed();
                    while GetMessageW(&mut msg, ptr::null_mut(), 0, 0) > 0 {
                        TranslateMessage(&msg);
                        DispatchMessageW(&msg);
                    }
                    let _ = UnhookWindowsHookEx(hook);
                })
                .ok();

            for _ in 0..20 {
                let tid = tid_arc.load(Ordering::SeqCst);
                if tid != 0 {
                    return Self {
                        thread_id: AtomicU32::new(tid),
                        join,
                    };
                }
                std::thread::sleep(std::time::Duration::from_millis(5));
            }
            Self {
                thread_id: AtomicU32::new(tid_arc.load(Ordering::SeqCst)),
                join,
            }
        }

        pub fn set_hotkeys(&self, dictate_key: &str, ai_edit_key: &str, undo_key: &str) {
            DICTATE_VK.store(parse_vk_code(dictate_key), Ordering::Relaxed);
            AI_EDIT_VK.store(parse_vk_code(ai_edit_key), Ordering::Relaxed);
            store_undo_combo(undo_key);
            DICTATE_DOWN.store(false, Ordering::Relaxed);
            AI_EDIT_DOWN.store(false, Ordering::Relaxed);
            UNDO_DOWN.store(false, Ordering::Relaxed);
        }
    }

    impl Drop for GlobalHotkeyListener {
        fn drop(&mut self) {
            let tid = self.thread_id.swap(0, Ordering::SeqCst);
            if tid != 0 {
                unsafe {
                    PostThreadMessageW(tid, WM_QUIT, 0, 0);
                }
            }
            if let Some(j) = self.join.take() {
                let _ = j.join();
            }
        }
    }

    fn store_undo_combo(raw: &str) {
        let combo = parse_hotkey_combo(raw)
            .or_else(|| parse_hotkey_combo(DEFAULT_UNDO_HOTKEY))
            .unwrap_or(HotkeyCombo {
                vk: 0x08,
                ctrl: true,
                alt: true,
                shift: false,
            });
        UNDO_VK.store(combo.vk, Ordering::Relaxed);
        UNDO_CTRL.store(combo.ctrl, Ordering::Relaxed);
        UNDO_ALT.store(combo.alt, Ordering::Relaxed);
        UNDO_SHIFT.store(combo.shift, Ordering::Relaxed);
    }

    /// Are the modifiers required by the undo shortcut held right now?
    fn undo_modifiers_held() -> bool {
        let down = |vk: u16| (unsafe { GetAsyncKeyState(vk as i32) } as u16 & 0x8000) != 0;
        let ctrl = down(VK_CONTROL);
        let alt = down(VK_MENU) || down(VK_LMENU) || down(VK_RMENU);
        let shift = down(VK_SHIFT) || down(VK_LSHIFT) || down(VK_RSHIFT);
        ctrl == UNDO_CTRL.load(Ordering::Relaxed)
            && alt == UNDO_ALT.load(Ordering::Relaxed)
            && shift == UNDO_SHIFT.load(Ordering::Relaxed)
    }

    fn emit(ev: HotkeyEvent) {
        if let Some(lock) = EVENT_TX.get() {
            if let Ok(guard) = lock.lock() {
                if let Some(tx) = guard.as_ref() {
                    let _ = tx.send(ev);
                }
            }
        }
    }

    unsafe extern "system" fn kb_hook_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
        if code >= 0 && lparam != 0 {
            let kb = &*(lparam as *const KBDLLHOOKSTRUCT);
            let vk = kb.vkCode;
            let msg = wparam as u32;
            let is_down = msg == WM_KEYDOWN || msg == WM_SYSKEYDOWN;
            let is_up = msg == WM_KEYUP || msg == WM_SYSKEYUP;

            // Typing autocorrect: consumes word-boundary keys only when it replaced a typo.
            let injected = kb.flags & LLKHF_INJECTED_FLAG != 0;
            if is_down && !injected {
                // Lets the async AI correction know the user has typed since the last insertion.
                crate::activity::note_keypress();
            }
            if crate::autocorrect::handle_key_event(vk, kb.scanCode, is_down, injected) {
                return 1;
            }

            if vk == DICTATE_VK.load(Ordering::Relaxed) {
                if is_down && !DICTATE_DOWN.swap(true, Ordering::Relaxed) {
                    emit(HotkeyEvent::DictatePressed);
                } else if is_up && DICTATE_DOWN.swap(false, Ordering::Relaxed) {
                    emit(HotkeyEvent::DictateReleased);
                }
            } else if vk == AI_EDIT_VK.load(Ordering::Relaxed) {
                if is_down && !AI_EDIT_DOWN.swap(true, Ordering::Relaxed) {
                    emit(HotkeyEvent::AiEditPressed);
                } else if is_up && AI_EDIT_DOWN.swap(false, Ordering::Relaxed) {
                    emit(HotkeyEvent::AiEditReleased);
                }
            } else if vk == UNDO_VK.load(Ordering::Relaxed) && !injected {
                if is_down {
                    if !UNDO_DOWN.swap(true, Ordering::Relaxed) && undo_modifiers_held() {
                        emit(HotkeyEvent::UndoLast);
                        // Swallow the key so the focused app never sees Ctrl+Alt+Backspace.
                        return 1;
                    }
                } else if is_up {
                    UNDO_DOWN.store(false, Ordering::Relaxed);
                }
            }
        }
        CallNextHookEx(ptr::null_mut(), code, wparam, lparam)
    }
}

#[cfg(not(windows))]
mod platform {
    use super::*;
    pub struct GlobalHotkeyListener;
    impl GlobalHotkeyListener {
        pub fn start(
            _dictate_key: &str,
            _ai_edit_key: &str,
            _undo_key: &str,
            _tx: Sender<HotkeyEvent>,
        ) -> Self {
            Self
        }
        pub fn set_hotkeys(&self, _dictate_key: &str, _ai_edit_key: &str, _undo_key: &str) {}
    }
}

pub use platform::GlobalHotkeyListener;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_undo_combinations() {
        let combo = parse_hotkey_combo(DEFAULT_UNDO_HOTKEY).expect("default undo combo must parse");
        assert_eq!(combo.vk, 0x08);
        assert!(combo.ctrl && combo.alt && !combo.shift);
        assert_eq!(parse_hotkey_combo("Ctrl+Shift+Backspace").map(|c| c.vk), Some(0x08));
        // A bare letter would swallow typing system-wide, so it must be rejected.
        assert!(parse_hotkey_combo("z").is_none());
        assert!(parse_hotkey_combo("ctrl+nonsense").is_none());
        for name in supported_undo_hotkeys() {
            assert!(parse_hotkey_combo(name).is_some(), "offered combo {name} must parse");
        }
    }

    #[test]
    fn parses_standard_vk_codes() {
        assert_eq!(parse_vk_code("f9"), 0x78);
        assert_eq!(parse_vk_code("F10"), 0x79);
        assert_eq!(parse_vk_code("pause"), 0x13);
        assert_eq!(parse_vk_code("unknown"), 0x78);
    }
}
