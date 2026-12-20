use crate::config::WindowGeometry;
use crate::logging;
use crate::product;
use std::path::Path;
use std::sync::mpsc::Sender;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TrayAction {
    ShowWindow,
    ToggleDictation,
    OpenFileTranscribe,
    OpenSettings,
    CheckUpdates,
    Quit,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TrayIconState {
    Idle,
    Recording,
    Processing,
}

/// Downsample an RGBA source icon to 32x32 BGRA and paint a crisp circular status dot
/// with a subtle dark halo in the bottom-right corner for Windows tray state feedback.
pub fn build_tray_badge_bgra32(src_rgba: &[u8], src_w: u32, src_h: u32, dot_rgba: [u8; 4]) -> Vec<u8> {
    const SIZE: usize = 32;
    let mut bgra = vec![0u8; SIZE * SIZE * 4];
    if src_w == 0 || src_h == 0 || src_rgba.len() < (src_w as usize * src_h as usize * 4) {
        return bgra;
    }

    for y in 0..SIZE {
        let y0 = (y as u32 * src_h) / SIZE as u32;
        let y1 = (((y + 1) as u32 * src_h) / SIZE as u32).max(y0 + 1).min(src_h);
        for x in 0..SIZE {
            let x0 = (x as u32 * src_w) / SIZE as u32;
            let x1 = (((x + 1) as u32 * src_w) / SIZE as u32).max(x0 + 1).min(src_w);
            let mut r_sum = 0u32;
            let mut g_sum = 0u32;
            let mut b_sum = 0u32;
            let mut a_sum = 0u32;
            let mut cnt = 0u32;
            for sy in y0..y1 {
                for sx in x0..x1 {
                    let i = ((sy * src_w + sx) * 4) as usize;
                    r_sum += src_rgba[i] as u32;
                    g_sum += src_rgba[i + 1] as u32;
                    b_sum += src_rgba[i + 2] as u32;
                    a_sum += src_rgba[i + 3] as u32;
                    cnt += 1;
                }
            }
            let out = (y * SIZE + x) * 4;
            let div = cnt.max(1);
            bgra[out] = (b_sum / div) as u8;
            bgra[out + 1] = (g_sum / div) as u8;
            bgra[out + 2] = (r_sum / div) as u8;
            bgra[out + 3] = (a_sum / div) as u8;
        }
    }

    // Paint crisp bottom-right status badge with a subtle dark border for contrast on light/dark taskbars.
    let cx = 24.5_f32;
    let cy = 24.5_f32;
    let inner_r = 5.2_f32;
    let outer_r = 6.8_f32;
    for y in 0..SIZE {
        for x in 0..SIZE {
            let dx = x as f32 + 0.5 - cx;
            let dy = y as f32 + 0.5 - cy;
            let dist = (dx * dx + dy * dy).sqrt();
            if dist <= outer_r {
                let out = (y * SIZE + x) * 4;
                if dist <= inner_r {
                    bgra[out] = dot_rgba[2];
                    bgra[out + 1] = dot_rgba[1];
                    bgra[out + 2] = dot_rgba[0];
                    bgra[out + 3] = dot_rgba[3];
                } else {
                    bgra[out] = 22;
                    bgra[out + 1] = 19;
                    bgra[out + 2] = 17;
                    bgra[out + 3] = 245;
                }
            }
        }
    }

    bgra
}

#[derive(Debug, Clone, Copy)]
pub struct MonitorWorkArea {
    pub left: f32,
    pub top: f32,
    pub right: f32,
    pub bottom: f32,
}

impl MonitorWorkArea {
    pub fn width(&self) -> f32 {
        (self.right - self.left).max(1.0)
    }
    pub fn height(&self) -> f32 {
        (self.bottom - self.top).max(1.0)
    }
}

/// Clamp a saved window geometry onto a visible monitor work area (handles monitor unplug / DPI change).
pub fn clamp_geometry_to_monitors(
    geom: WindowGeometry,
    monitors: &[MonitorWorkArea],
    min_w: f32,
    min_h: f32,
) -> WindowGeometry {
    if monitors.is_empty() {
        return WindowGeometry {
            x: geom.x.max(0.0),
            y: geom.y.max(0.0),
            width: geom.width.max(min_w),
            height: geom.height.max(min_h),
            maximized: geom.maximized,
        };
    }

    let cx = geom.x + geom.width * 0.5;
    let cy = geom.y + geom.height * 0.5;

    // Pick monitor containing center, or nearest monitor by center distance.
    let target = monitors
        .iter()
        .find(|m| cx >= m.left && cx <= m.right && cy >= m.top && cy <= m.bottom)
        .or_else(|| {
            monitors.iter().min_by(|a, b| {
                let da = ((a.left + a.right) * 0.5 - cx).powi(2)
                    + ((a.top + a.bottom) * 0.5 - cy).powi(2);
                let db = ((b.left + b.right) * 0.5 - cx).powi(2)
                    + ((b.top + b.bottom) * 0.5 - cy).powi(2);
                da.total_cmp(&db)
            })
        })
        .copied()
        .unwrap_or(monitors[0]);

    let width = geom.width.clamp(min_w.min(target.width()), target.width());
    let height = geom.height.clamp(min_h.min(target.height()), target.height());
    let max_x = (target.right - width).max(target.left);
    let max_y = (target.bottom - height).max(target.top);
    let x = geom.x.clamp(target.left, max_x);
    let y = geom.y.clamp(target.top, max_y);

    WindowGeometry {
        x,
        y,
        width,
        height,
        maximized: geom.maximized,
    }
}

#[cfg(windows)]
mod win {
    use super::*;
    use base64::Engine as _;
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    use std::ptr;
    use std::sync::atomic::{AtomicBool, AtomicIsize, AtomicU32, Ordering};
    use std::sync::{Mutex, OnceLock};
    use windows_sys::Win32::Foundation::{
        CloseHandle, GetLastError, LocalFree, BOOL, ERROR_ALREADY_EXISTS, HANDLE, HWND, LPARAM,
        LRESULT, POINT, RECT, WPARAM,
    };
    use windows_sys::Win32::Graphics::Dwm::{
        DwmExtendFrameIntoClientArea, DwmSetWindowAttribute, DWMWA_USE_IMMERSIVE_DARK_MODE,
        DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND,
    };
    use windows_sys::Win32::Graphics::Gdi::{
        CreateBitmap, CreateDIBSection, CreateSolidBrush, DeleteObject, EnumDisplayMonitors,
        GetMonitorInfoW, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS, HDC, HMONITOR,
        MONITORINFO,
    };
    use windows_sys::Win32::Security::Cryptography::{
        CryptProtectData, CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
    };
    use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows_sys::Win32::System::ProcessStatus::K32GetModuleBaseNameW;
    use windows_sys::Win32::System::Registry::{
        RegCloseKey, RegDeleteValueW, RegOpenKeyExW, RegQueryValueExW, RegSetValueExW,
        HKEY_CURRENT_USER, KEY_READ, KEY_WRITE, REG_DWORD, REG_SZ,
    };
    use windows_sys::Win32::System::Threading::{
        CreateMutexW, OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION,
    };
    use windows_sys::Win32::UI::Controls::MARGINS;
    use windows_sys::Win32::UI::Shell::{
        DefSubclassProc, RemoveWindowSubclass, SetWindowSubclass, ShellExecuteW, Shell_NotifyIconW,
        NIF_ICON, NIF_MESSAGE, NIF_TIP, NIM_ADD, NIM_DELETE, NIM_MODIFY, NOTIFYICONDATAW,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        AppendMenuW, CreateIconIndirect, CreatePopupMenu, CreateWindowExW, DefWindowProcW,
        DestroyIcon, DestroyMenu, DestroyWindow, DispatchMessageW, FindWindowW, GetCursorPos,
        GetForegroundWindow, GetMessageW, GetSystemMetrics, GetWindowLongPtrW, GetWindowRect,
        GetWindowTextW, GetWindowThreadProcessId, IsIconic, IsZoomed, LoadImageW, PostMessageW,
        PostQuitMessage, RegisterClassExW, RegisterWindowMessageW, SendMessageW,
        SetForegroundWindow, SetWindowLongPtrW, SetWindowPos, ShowWindow, TrackPopupMenu,
        TranslateMessage, GWL_STYLE, HICON, HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT, HTCAPTION,
        HTCLIENT, HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT, HWND_BROADCAST, ICONINFO,
        IMAGE_ICON, LR_DEFAULTSIZE, LR_SHARED, MF_SEPARATOR, MF_STRING, SM_CXFRAME, SM_CYFRAME,
        SWP_FRAMECHANGED, SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER, SW_HIDE, SW_MAXIMIZE, SW_MINIMIZE,
        SW_RESTORE, SW_SHOW, TPM_BOTTOMALIGN, TPM_LEFTALIGN, TPM_RIGHTBUTTON, WM_APP, WM_CLOSE,
        WM_COMMAND, WM_DESTROY, WM_LBUTTONDBLCLK, WM_LBUTTONUP, WM_NCCALCSIZE, WM_NCHITTEST,
        WM_RBUTTONUP, WM_SETICON, WNDCLASSEXW, WS_CAPTION, WS_MAXIMIZEBOX, WS_MINIMIZEBOX,
        WS_THICKFRAME,
    };

    const SUBCLASS_ID: usize = 0x5654_0001;
    const TRAY_CALLBACK_MSG: u32 = WM_APP + 41;
    const TRAY_UID: u32 = 1;

    const CMD_SHOW: usize = 1001;
    const CMD_DICTATE: usize = 1002;
    const CMD_FILE_TRANSCRIBE: usize = 1003;
    const CMD_SETTINGS: usize = 1004;
    const CMD_UPDATE: usize = 1005;
    const CMD_QUIT: usize = 1006;

    static ACTIVATE_MSG_ID: AtomicU32 = AtomicU32::new(0);
    static MAIN_HWND: AtomicIsize = AtomicIsize::new(0);
    static CHROME_TITLEBAR_PX: AtomicU32 = AtomicU32::new(40);
    static CHROME_RIGHT_EXCLUSION_PX: AtomicU32 = AtomicU32::new(190);
    static TRAY_SENDER: OnceLock<Mutex<Option<Sender<TrayAction>>>> = OnceLock::new();
    static CLOSE_TO_TRAY_FLAG: AtomicBool = AtomicBool::new(true);

    pub fn to_wide(s: &str) -> Vec<u16> {
        OsStr::new(s).encode_wide().chain(std::iter::once(0)).collect()
    }

    pub fn register_activate_message() -> u32 {
        let cached = ACTIVATE_MSG_ID.load(Ordering::Relaxed);
        if cached != 0 {
            return cached;
        }
        let msg_name = to_wide("VoiceTyper.ActivateExistingInstance.v2");
        let id = unsafe { RegisterWindowMessageW(msg_name.as_ptr()) };
        ACTIVATE_MSG_ID.store(id, Ordering::Relaxed);
        id
    }

    pub struct SingleInstanceGuard {
        handle: HANDLE,
    }

    unsafe impl Send for SingleInstanceGuard {}
    unsafe impl Sync for SingleInstanceGuard {}

    impl SingleInstanceGuard {
        pub fn acquire() -> Option<Self> {
            let name = to_wide(product::MUTEX_NAME);
            let handle = unsafe { CreateMutexW(ptr::null(), 1, name.as_ptr()) };
            if handle.is_null() {
                logging::log_error("single_instance", "CreateMutexW returned null handle");
                return None;
            }
            let last_err = unsafe { GetLastError() };
            if last_err == ERROR_ALREADY_EXISTS {
                unsafe { CloseHandle(handle) };
                return None;
            }
            Some(Self { handle })
        }
    }

    impl Drop for SingleInstanceGuard {
        fn drop(&mut self) {
            if !self.handle.is_null() {
                unsafe { CloseHandle(self.handle) };
            }
        }
    }

    /// Ask an already-running VoiceTyper instance to restore and focus its window.
    pub fn notify_existing_instance() {
        let msg_id = register_activate_message();
        let title = to_wide(product::WINDOW_TITLE);
        unsafe {
            let existing = FindWindowW(ptr::null(), title.as_ptr());
            if !existing.is_null() {
                if IsIconic(existing) != 0 {
                    ShowWindow(existing, SW_RESTORE);
                } else {
                    ShowWindow(existing, SW_SHOW);
                }
                SetForegroundWindow(existing);
                if msg_id != 0 {
                    PostMessageW(existing, msg_id, 0, 0);
                }
            } else if msg_id != 0 {
                PostMessageW(HWND_BROADCAST, msg_id, 0, 0);
            }
        }
    }

    pub fn set_close_to_tray_flag(enabled: bool) {
        CLOSE_TO_TRAY_FLAG.store(enabled, Ordering::Relaxed);
    }

    pub fn main_hwnd() -> Option<isize> {
        let raw = MAIN_HWND.load(Ordering::Relaxed);
        if raw == 0 { None } else { Some(raw) }
    }

    pub fn find_main_window_by_title() -> Option<isize> {
        let title = to_wide(product::WINDOW_TITLE);
        let hwnd = unsafe { FindWindowW(ptr::null(), title.as_ptr()) };
        if hwnd.is_null() {
            None
        } else {
            Some(hwnd as isize)
        }
    }

    pub fn show_and_focus_main_window() {
        if let Some(raw) = main_hwnd() {
            let hwnd = raw as HWND;
            unsafe {
                ShowWindow(hwnd, SW_SHOW);
                if IsIconic(hwnd) != 0 {
                    ShowWindow(hwnd, SW_RESTORE);
                }
                SetForegroundWindow(hwnd);
            }
        }
    }

    pub fn hide_main_window_to_tray() {
        if let Some(raw) = main_hwnd() {
            unsafe { ShowWindow(raw as HWND, SW_HIDE) };
        }
    }

    pub fn minimize_main_window() {
        if let Some(raw) = main_hwnd() {
            unsafe { ShowWindow(raw as HWND, SW_MINIMIZE) };
        }
    }

    pub fn toggle_maximize_main_window() -> bool {
        if let Some(raw) = main_hwnd() {
            let hwnd = raw as HWND;
            unsafe {
                if IsZoomed(hwnd) != 0 {
                    ShowWindow(hwnd, SW_RESTORE);
                    return false;
                } else {
                    ShowWindow(hwnd, SW_MAXIMIZE);
                    return true;
                }
            }
        }
        false
    }

    pub fn is_main_window_maximized() -> bool {
        main_hwnd()
            .map(|raw| unsafe { IsZoomed(raw as HWND) != 0 })
            .unwrap_or(false)
    }

    pub fn apply_dwm_theme(hwnd_raw: isize, is_dark: bool) {
        let hwnd = hwnd_raw as HWND;
        let dark_val: BOOL = if is_dark { 1 } else { 0 };
        let corner_pref = DWMWCP_ROUND;
        unsafe {
            let _ = DwmSetWindowAttribute(
                hwnd,
                DWMWA_USE_IMMERSIVE_DARK_MODE as u32,
                &dark_val as *const _ as *const _,
                std::mem::size_of_val(&dark_val) as u32,
            );
            let _ = DwmSetWindowAttribute(
                hwnd,
                DWMWA_WINDOW_CORNER_PREFERENCE as u32,
                &corner_pref as *const _ as *const _,
                std::mem::size_of_val(&corner_pref) as u32,
            );
        }
    }

    /// Install native Win32 subclass on the main HWND for:
    /// - frameless custom title bar with full Windows Aero Snap (`WM_NCCALCSIZE` + `WM_NCHITTEST`),
    /// - crisp DWM shadow and rounded corners,
    /// - embedded `.ico` applied to title bar / taskbar (`WM_SETICON`),
    /// - single-instance activation message restoring even from tray.
    pub fn install_window_chrome(
        hwnd_raw: isize,
        is_dark: bool,
        titlebar_height_px: u32,
        right_buttons_width_px: u32,
    ) {
        let hwnd = hwnd_raw as HWND;
        MAIN_HWND.store(hwnd_raw, Ordering::Relaxed);
        CHROME_TITLEBAR_PX.store(titlebar_height_px, Ordering::Relaxed);
        CHROME_RIGHT_EXCLUSION_PX.store(right_buttons_width_px, Ordering::Relaxed);
        let _ = register_activate_message();

        unsafe {
            // Enable native thickframe + min/max box so Windows Aero Snap & Win+Arrow keys work seamlessly.
            let style = GetWindowLongPtrW(hwnd, GWL_STYLE);
            let new_style = style
                | (WS_THICKFRAME as isize)
                | (WS_MINIMIZEBOX as isize)
                | (WS_MAXIMIZEBOX as isize)
                | (WS_CAPTION as isize);
            SetWindowLongPtrW(hwnd, GWL_STYLE, new_style);

            // Set embedded application icon on the window itself (small 16px + big 32px).
            let hinst = GetModuleHandleW(ptr::null());
            let icon_small = LoadImageW(hinst, 1usize as *const u16, IMAGE_ICON, 16, 16, LR_SHARED);
            let icon_big = LoadImageW(hinst, 1usize as *const u16, IMAGE_ICON, 32, 32, LR_SHARED);
            if !icon_small.is_null() {
                SendMessageW(hwnd, WM_SETICON, 0, icon_small as LPARAM);
            }
            if !icon_big.is_null() {
                SendMessageW(hwnd, WM_SETICON, 1, icon_big as LPARAM);
            }

            // Paint DWM shadow frame around frameless window (eliminates flat borderless look).
            let margins = MARGINS {
                cxLeftWidth: 1,
                cxRightWidth: 1,
                cyTopHeight: 1,
                cyBottomHeight: 1,
            };
            let _ = DwmExtendFrameIntoClientArea(hwnd, &margins);

            // Dark/light window background brush to prevent white flash during resize.
            let color = if is_dark { 0x0016_1311 } else { 0x00F9_F7F6 };
            let brush = CreateSolidBrush(color);
            if !brush.is_null() {
                let _ = DeleteObject(brush);
            }

            apply_dwm_theme(hwnd_raw, is_dark);

            let _ = SetWindowSubclass(hwnd, Some(chrome_subclass_proc), SUBCLASS_ID, 0);
            SetWindowPos(
                hwnd,
                ptr::null_mut(),
                0,
                0,
                0,
                0,
                SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER,
            );
        }
    }

    pub fn update_chrome_metrics(titlebar_height_px: u32, right_buttons_width_px: u32) {
        CHROME_TITLEBAR_PX.store(titlebar_height_px.max(32), Ordering::Relaxed);
        CHROME_RIGHT_EXCLUSION_PX.store(right_buttons_width_px.max(120), Ordering::Relaxed);
    }

    unsafe extern "system" fn chrome_subclass_proc(
        hwnd: HWND,
        msg: u32,
        wparam: WPARAM,
        lparam: LPARAM,
        _uid: usize,
        _ref_data: usize,
    ) -> LRESULT {
        let activate_msg = ACTIVATE_MSG_ID.load(Ordering::Relaxed);
        if activate_msg != 0 && msg == activate_msg {
            ShowWindow(hwnd, SW_SHOW);
            if IsIconic(hwnd) != 0 {
                ShowWindow(hwnd, SW_RESTORE);
            }
            SetForegroundWindow(hwnd);
            if let Some(lock) = TRAY_SENDER.get() {
                if let Ok(guard) = lock.lock() {
                    if let Some(tx) = guard.as_ref() {
                        let _ = tx.send(TrayAction::ShowWindow);
                    }
                }
            }
            return 0;
        }

        match msg {
            WM_NCCALCSIZE if wparam != 0 => {
                // Remove standard Windows titlebar while preserving native Aero Snap & maximized bounds.
                if IsZoomed(hwnd) != 0 {
                    let rect = &mut *(lparam as *mut RECT);
                    let pad_x = GetSystemMetrics(SM_CXFRAME) + 4;
                    let pad_y = GetSystemMetrics(SM_CYFRAME) + 4;
                    rect.left += pad_x;
                    rect.right -= pad_x;
                    rect.top += pad_y;
                    rect.bottom -= pad_y;
                }
                return 0;
            }
            WM_NCHITTEST => {
                let mut rect: RECT = std::mem::zeroed();
                if GetWindowRect(hwnd, &mut rect) != 0 {
                    let x = (lparam & 0xFFFF) as i16 as i32;
                    let y = ((lparam >> 16) & 0xFFFF) as i16 as i32;
                    let border = 6;
                    let zoomed = IsZoomed(hwnd) != 0;

                    if !zoomed {
                        let left = x < rect.left + border;
                        let right = x >= rect.right - border;
                        let top = y < rect.top + border;
                        let bottom = y >= rect.bottom - border;
                        match (left, right, top, bottom) {
                            (true, _, true, _) => return HTTOPLEFT as LRESULT,
                            (_, true, true, _) => return HTTOPRIGHT as LRESULT,
                            (true, _, _, true) => return HTBOTTOMLEFT as LRESULT,
                            (_, true, _, true) => return HTBOTTOMRIGHT as LRESULT,
                            (true, _, _, _) => return HTLEFT as LRESULT,
                            (_, true, _, _) => return HTRIGHT as LRESULT,
                            (_, _, true, _) => return HTTOP as LRESULT,
                            (_, _, _, true) => return HTBOTTOM as LRESULT,
                            _ => {}
                        }
                    }

                    let title_h = CHROME_TITLEBAR_PX.load(Ordering::Relaxed) as i32;
                    let right_excl = CHROME_RIGHT_EXCLUSION_PX.load(Ordering::Relaxed) as i32;
                    if y >= rect.top && y < rect.top + title_h && x < rect.right - right_excl {
                        return HTCAPTION as LRESULT;
                    }
                    return HTCLIENT as LRESULT;
                }
            }
            WM_DESTROY => {
                let _ = RemoveWindowSubclass(hwnd, Some(chrome_subclass_proc), SUBCLASS_ID);
            }
            _ => {}
        }
        DefSubclassProc(hwnd, msg, wparam, lparam)
    }

    unsafe fn create_status_hicon(dot_rgba: [u8; 4]) -> HICON {
        let Some(icon) = product::load_embedded_icon_data() else {
            return ptr::null_mut();
        };
        let bgra = build_tray_badge_bgra32(&icon.rgba, icon.width, icon.height, dot_rgba);
        let mut bmi: BITMAPINFO = std::mem::zeroed();
        bmi.bmiHeader.biSize = std::mem::size_of::<BITMAPINFOHEADER>() as u32;
        bmi.bmiHeader.biWidth = 32;
        bmi.bmiHeader.biHeight = -32; // top-down DIB
        bmi.bmiHeader.biPlanes = 1;
        bmi.bmiHeader.biBitCount = 32;
        bmi.bmiHeader.biCompression = BI_RGB;

        let mut bits: *mut std::ffi::c_void = ptr::null_mut();
        let hbm_color = CreateDIBSection(
            ptr::null_mut(),
            &bmi,
            DIB_RGB_COLORS,
            &mut bits,
            ptr::null_mut(),
            0,
        );
        if hbm_color.is_null() || bits.is_null() {
            if !hbm_color.is_null() {
                DeleteObject(hbm_color);
            }
            return ptr::null_mut();
        }
        ptr::copy_nonoverlapping(bgra.as_ptr(), bits as *mut u8, bgra.len());

        let hbm_mask = CreateBitmap(32, 32, 1, 1, ptr::null());
        let ii = ICONINFO {
            fIcon: 1,
            xHotspot: 0,
            yHotspot: 0,
            hbmMask: hbm_mask,
            hbmColor: hbm_color,
        };
        let hicon = CreateIconIndirect(&ii);
        if !hbm_mask.is_null() {
            DeleteObject(hbm_mask);
        }
        DeleteObject(hbm_color);
        hicon
    }

    pub struct TrayHandle {
        hwnd: AtomicIsize,
        icon_idle: AtomicIsize,
        icon_recording: AtomicIsize,
        icon_processing: AtomicIsize,
        thread: Option<std::thread::JoinHandle<()>>,
    }

    impl TrayHandle {
        pub fn start(sender: Sender<TrayAction>) -> Self {
            let lock = TRAY_SENDER.get_or_init(|| Mutex::new(None));
            if let Ok(mut guard) = lock.lock() {
                *guard = Some(sender);
            }
            let hwnd_shared = std::sync::Arc::new(AtomicIsize::new(0));
            let idle_shared = std::sync::Arc::new(AtomicIsize::new(0));
            let hwnd_bg = hwnd_shared.clone();
            let idle_bg = idle_shared.clone();

            let icon_rec = unsafe { create_status_hicon([228, 82, 82, 255]) } as isize;
            let icon_proc = unsafe { create_status_hicon([79, 134, 232, 255]) } as isize;

            let handle = std::thread::Builder::new()
                .name("voicetyper-tray".to_string())
                .spawn(move || unsafe {
                    let hinst = GetModuleHandleW(ptr::null());
                    let class_name = to_wide("VoiceTyperTrayHostClass");
                    let mut wc: WNDCLASSEXW = std::mem::zeroed();
                    wc.cbSize = std::mem::size_of::<WNDCLASSEXW>() as u32;
                    wc.lpfnWndProc = Some(tray_wnd_proc);
                    wc.hInstance = hinst;
                    wc.lpszClassName = class_name.as_ptr();
                    RegisterClassExW(&wc);

                    let hwnd = CreateWindowExW(
                        0,
                        class_name.as_ptr(),
                        class_name.as_ptr(),
                        0,
                        0,
                        0,
                        0,
                        0,
                        ptr::null_mut(),
                        ptr::null_mut(),
                        hinst,
                        ptr::null(),
                    );
                    if hwnd.is_null() {
                        logging::log_error("tray", "Failed to create hidden tray host window");
                        return;
                    }
                    hwnd_bg.store(hwnd as isize, Ordering::SeqCst);

                    let hicon = LoadImageW(
                        hinst,
                        1usize as *const u16,
                        IMAGE_ICON,
                        0,
                        0,
                        LR_DEFAULTSIZE | LR_SHARED,
                    );
                    idle_bg.store(hicon as isize, Ordering::SeqCst);
                    let mut nid: NOTIFYICONDATAW = std::mem::zeroed();
                    nid.cbSize = std::mem::size_of::<NOTIFYICONDATAW>() as u32;
                    nid.hWnd = hwnd;
                    nid.uID = TRAY_UID;
                    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP;
                    nid.uCallbackMessage = TRAY_CALLBACK_MSG;
                    nid.hIcon = hicon;

                    let tip = to_wide(&format!("{} — Gotowy (F9)", product::PRODUCT_NAME));
                    let max_len = nid.szTip.len().saturating_sub(1);
                    for (dst, src) in nid.szTip.iter_mut().take(max_len).zip(tip.iter()) {
                        *dst = *src;
                    }

                    if Shell_NotifyIconW(NIM_ADD, &nid) == 0 {
                        logging::log_warn("tray", "Shell_NotifyIconW(NIM_ADD) returned 0");
                    }

                    let mut msg = std::mem::zeroed();
                    while GetMessageW(&mut msg, ptr::null_mut(), 0, 0) > 0 {
                        TranslateMessage(&msg);
                        DispatchMessageW(&msg);
                    }

                    let _ = Shell_NotifyIconW(NIM_DELETE, &nid);
                    DestroyWindow(hwnd);
                })
                .ok();

            // Wait briefly for tray HWND initialization (non-blocking if slow).
            for _ in 0..20 {
                let raw = hwnd_shared.load(Ordering::SeqCst);
                if raw != 0 {
                    return Self {
                        hwnd: AtomicIsize::new(raw),
                        icon_idle: AtomicIsize::new(idle_shared.load(Ordering::SeqCst)),
                        icon_recording: AtomicIsize::new(icon_rec),
                        icon_processing: AtomicIsize::new(icon_proc),
                        thread: handle,
                    };
                }
                std::thread::sleep(std::time::Duration::from_millis(5));
            }
            Self {
                hwnd: AtomicIsize::new(hwnd_shared.load(Ordering::SeqCst)),
                icon_idle: AtomicIsize::new(idle_shared.load(Ordering::SeqCst)),
                icon_recording: AtomicIsize::new(icon_rec),
                icon_processing: AtomicIsize::new(icon_proc),
                thread: handle,
            }
        }

        pub fn set_state(&self, state: TrayIconState, tooltip: &str) {
            let raw = self.hwnd.load(Ordering::SeqCst);
            if raw == 0 {
                return;
            }
            let desired_icon = match state {
                TrayIconState::Idle => self.icon_idle.load(Ordering::SeqCst),
                TrayIconState::Recording => {
                    let rec = self.icon_recording.load(Ordering::SeqCst);
                    if rec != 0 { rec } else { self.icon_idle.load(Ordering::SeqCst) }
                }
                TrayIconState::Processing => {
                    let proc = self.icon_processing.load(Ordering::SeqCst);
                    if proc != 0 { proc } else { self.icon_idle.load(Ordering::SeqCst) }
                }
            };
            unsafe {
                let mut nid: NOTIFYICONDATAW = std::mem::zeroed();
                nid.cbSize = std::mem::size_of::<NOTIFYICONDATAW>() as u32;
                nid.hWnd = raw as HWND;
                nid.uID = TRAY_UID;
                nid.uFlags = if desired_icon != 0 { NIF_TIP | NIF_ICON } else { NIF_TIP };
                if desired_icon != 0 {
                    nid.hIcon = desired_icon as HICON;
                }
                let wide = to_wide(tooltip);
                let max_len = nid.szTip.len().saturating_sub(1);
                for (dst, src) in nid.szTip.iter_mut().take(max_len).zip(wide.iter()) {
                    *dst = *src;
                }
                let _ = Shell_NotifyIconW(NIM_MODIFY, &nid);
            }
        }
    }

    impl Drop for TrayHandle {
        fn drop(&mut self) {
            let raw = self.hwnd.swap(0, Ordering::SeqCst);
            if raw != 0 {
                unsafe {
                    PostMessageW(raw as HWND, WM_CLOSE, 0, 0);
                }
            }
            if let Some(t) = self.thread.take() {
                let _ = t.join();
            }
            let rec = self.icon_recording.swap(0, Ordering::SeqCst);
            if rec != 0 {
                unsafe {
                    let _ = DestroyIcon(rec as HICON);
                }
            }
            let proc = self.icon_processing.swap(0, Ordering::SeqCst);
            if proc != 0 {
                unsafe {
                    let _ = DestroyIcon(proc as HICON);
                }
            }
        }
    }

    fn emit_tray(action: TrayAction) {
        if let Some(lock) = TRAY_SENDER.get() {
            if let Ok(guard) = lock.lock() {
                if let Some(tx) = guard.as_ref() {
                    let _ = tx.send(action);
                }
            }
        }
    }

    unsafe extern "system" fn tray_wnd_proc(
        hwnd: HWND,
        msg: u32,
        wparam: WPARAM,
        lparam: LPARAM,
    ) -> LRESULT {
        match msg {
            TRAY_CALLBACK_MSG => {
                let event = (lparam & 0xFFFF) as u32;
                if event == WM_LBUTTONUP || event == WM_LBUTTONDBLCLK {
                    show_and_focus_main_window();
                    emit_tray(TrayAction::ShowWindow);
                } else if event == WM_RBUTTONUP {
                    let menu = CreatePopupMenu();
                    if !menu.is_null() {
                        let s_open = to_wide(&format!("Otwórz {}", product::PRODUCT_NAME));
                        let s_dict = to_wide("Dyktuj teraz / zatrzymaj (F9)");
                        let s_file = to_wide("Transkrybuj plik audio…");
                        let s_cfg = to_wide("Ustawienia");
                        let s_upd = to_wide("Sprawdź aktualizacje");
                        let s_quit = to_wide(&format!("Zakończ {}", product::PRODUCT_NAME));

                        AppendMenuW(menu, MF_STRING, CMD_SHOW, s_open.as_ptr());
                        AppendMenuW(menu, MF_STRING, CMD_DICTATE, s_dict.as_ptr());
                        AppendMenuW(menu, MF_STRING, CMD_FILE_TRANSCRIBE, s_file.as_ptr());
                        AppendMenuW(menu, MF_SEPARATOR, 0, ptr::null());
                        AppendMenuW(menu, MF_STRING, CMD_SETTINGS, s_cfg.as_ptr());
                        AppendMenuW(menu, MF_STRING, CMD_UPDATE, s_upd.as_ptr());
                        AppendMenuW(menu, MF_SEPARATOR, 0, ptr::null());
                        AppendMenuW(menu, MF_STRING, CMD_QUIT, s_quit.as_ptr());

                        let mut pt: POINT = std::mem::zeroed();
                        GetCursorPos(&mut pt);
                        SetForegroundWindow(hwnd);
                        TrackPopupMenu(
                            menu,
                            TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON,
                            pt.x,
                            pt.y,
                            0,
                            hwnd,
                            ptr::null(),
                        );
                        DestroyMenu(menu);
                    }
                }
                return 0;
            }
            WM_COMMAND => {
                let id = wparam & 0xFFFF;
                match id {
                    CMD_SHOW => {
                        show_and_focus_main_window();
                        emit_tray(TrayAction::ShowWindow);
                    }
                    CMD_DICTATE => emit_tray(TrayAction::ToggleDictation),
                    CMD_FILE_TRANSCRIBE => {
                        show_and_focus_main_window();
                        emit_tray(TrayAction::OpenFileTranscribe);
                    }
                    CMD_SETTINGS => {
                        show_and_focus_main_window();
                        emit_tray(TrayAction::OpenSettings);
                    }
                    CMD_UPDATE => {
                        show_and_focus_main_window();
                        emit_tray(TrayAction::CheckUpdates);
                    }
                    CMD_QUIT => emit_tray(TrayAction::Quit),
                    _ => {}
                }
                return 0;
            }
            WM_CLOSE => {
                PostQuitMessage(0);
                return 0;
            }
            _ => {}
        }
        DefWindowProcW(hwnd, msg, wparam, lparam)
    }

    pub fn system_prefers_dark_mode() -> bool {
        let subkey = to_wide("Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize");
        let val_name = to_wide("AppsUseLightTheme");
        unsafe {
            let mut hkey = ptr::null_mut();
            if RegOpenKeyExW(HKEY_CURRENT_USER, subkey.as_ptr(), 0, KEY_READ, &mut hkey) != 0 {
                return true;
            }
            let mut data: u32 = 0;
            let mut data_len = std::mem::size_of::<u32>() as u32;
            let mut reg_type = REG_DWORD;
            let rc = RegQueryValueExW(
                hkey,
                val_name.as_ptr(),
                ptr::null(),
                &mut reg_type,
                &mut data as *mut u32 as *mut u8,
                &mut data_len,
            );
            RegCloseKey(hkey);
            if rc == 0 {
                data == 0
            } else {
                true
            }
        }
    }

    pub fn set_autostart(enabled: bool) -> Result<(), String> {
        let subkey = to_wide("Software\\Microsoft\\Windows\\CurrentVersion\\Run");
        let val_name = to_wide(product::PRODUCT_NAME);
        unsafe {
            let mut hkey = ptr::null_mut();
            let rc = RegOpenKeyExW(HKEY_CURRENT_USER, subkey.as_ptr(), 0, KEY_WRITE, &mut hkey);
            if rc != 0 {
                return Err(format!("Nie udało się otworzyć klucza rejestru Run (kod {rc})."));
            }
            let result = if enabled {
                let exe = std::env::current_exe()
                    .map_err(|e| format!("Nie udało się ustalić ścieżki .exe: {e}"))?;
                let cmd = format!("\"{}\" --minimized", exe.display());
                let wide = to_wide(&cmd);
                let byte_len = (wide.len() * 2) as u32;
                let set_rc = RegSetValueExW(
                    hkey,
                    val_name.as_ptr(),
                    0,
                    REG_SZ,
                    wide.as_ptr() as *const u8,
                    byte_len,
                );
                if set_rc == 0 {
                    Ok(())
                } else {
                    Err(format!("Nie udało się zapisać autostartu (kod {set_rc})."))
                }
            } else {
                let _ = RegDeleteValueW(hkey, val_name.as_ptr());
                Ok(())
            };
            RegCloseKey(hkey);
            result
        }
    }

    pub fn enumerate_monitors() -> Vec<MonitorWorkArea> {
        unsafe extern "system" fn cb(
            hmon: HMONITOR,
            _hdc: HDC,
            _rect: *mut RECT,
            lparam: LPARAM,
        ) -> BOOL {
            let list = &mut *(lparam as *mut Vec<MonitorWorkArea>);
            let mut info: MONITORINFO = std::mem::zeroed();
            info.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
            if GetMonitorInfoW(hmon, &mut info) != 0 {
                list.push(MonitorWorkArea {
                    left: info.rcWork.left as f32,
                    top: info.rcWork.top as f32,
                    right: info.rcWork.right as f32,
                    bottom: info.rcWork.bottom as f32,
                });
            }
            1
        }
        let mut out = Vec::new();
        unsafe {
            EnumDisplayMonitors(
                ptr::null_mut(),
                ptr::null(),
                Some(cb),
                &mut out as *mut Vec<MonitorWorkArea> as LPARAM,
            );
        }
        out
    }

    pub fn active_foreground_app() -> (String, String) {
        unsafe {
            let hwnd = GetForegroundWindow();
            if hwnd.is_null() {
                return (String::new(), String::new());
            }
            let mut title_buf = [0u16; 256];
            let title_len = GetWindowTextW(hwnd, title_buf.as_mut_ptr(), title_buf.len() as i32);
            let title = if title_len > 0 {
                String::from_utf16_lossy(&title_buf[..title_len as usize])
            } else {
                String::new()
            };

            let mut pid: u32 = 0;
            GetWindowThreadProcessId(hwnd, &mut pid);
            let mut exe_name = String::new();
            if pid != 0 {
                let proc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
                if !proc.is_null() {
                    let mut name_buf = [0u16; 128];
                    let len = K32GetModuleBaseNameW(
                        proc,
                        ptr::null_mut(),
                        name_buf.as_mut_ptr(),
                        name_buf.len() as u32,
                    );
                    if len > 0 {
                        exe_name = String::from_utf16_lossy(&name_buf[..len as usize]);
                    }
                    CloseHandle(proc);
                }
            }
            (exe_name, title)
        }
    }

    pub fn dpapi_protect_string(plaintext: &str) -> Result<String, String> {
        let bytes = plaintext.as_bytes();
        let in_blob = CRYPT_INTEGER_BLOB {
            cbData: bytes.len() as u32,
            pbData: bytes.as_ptr() as *mut u8,
        };
        let mut out_blob = CRYPT_INTEGER_BLOB {
            cbData: 0,
            pbData: ptr::null_mut(),
        };
        let desc = to_wide(product::PRODUCT_NAME);
        let ok = unsafe {
            CryptProtectData(
                &in_blob,
                desc.as_ptr(),
                ptr::null(),
                ptr::null(),
                ptr::null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out_blob,
            )
        };
        if ok == 0 || out_blob.pbData.is_null() {
            return Err("DPAPI CryptProtectData failed".to_string());
        }
        let protected =
            unsafe { std::slice::from_raw_parts(out_blob.pbData, out_blob.cbData as usize) };
        let encoded = format!("dpapi:{}", base64::engine::general_purpose::STANDARD.encode(protected));
        unsafe { LocalFree(out_blob.pbData as _) };
        Ok(encoded)
    }

    pub fn dpapi_unprotect_string(encoded: &str) -> Result<String, String> {
        let payload = encoded
            .strip_prefix("dpapi:")
            .ok_or_else(|| "Unsupported protected string prefix".to_string())?;
        let raw = base64::engine::general_purpose::STANDARD
            .decode(payload)
            .map_err(|e| format!("Base64 decode failed: {e}"))?;
        let in_blob = CRYPT_INTEGER_BLOB {
            cbData: raw.len() as u32,
            pbData: raw.as_ptr() as *mut u8,
        };
        let mut out_blob = CRYPT_INTEGER_BLOB {
            cbData: 0,
            pbData: ptr::null_mut(),
        };
        let ok = unsafe {
            CryptUnprotectData(
                &in_blob,
                ptr::null_mut(),
                ptr::null(),
                ptr::null(),
                ptr::null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out_blob,
            )
        };
        if ok == 0 || out_blob.pbData.is_null() {
            return Err("DPAPI CryptUnprotectData failed".to_string());
        }
        let slice =
            unsafe { std::slice::from_raw_parts(out_blob.pbData, out_blob.cbData as usize) };
        let text = String::from_utf8(slice.to_vec())
            .map_err(|e| format!("UTF-8 decode failed: {e}"))?;
        unsafe { LocalFree(out_blob.pbData as _) };
        Ok(text)
    }

    pub fn open_path_in_shell(path: &Path) -> Result<(), String> {
        let op = to_wide("open");
        let target = to_wide(&path.to_string_lossy());
        let rc = unsafe {
            ShellExecuteW(
                ptr::null_mut(),
                op.as_ptr(),
                target.as_ptr(),
                ptr::null(),
                ptr::null(),
                SW_SHOW,
            )
        } as isize;
        if rc <= 32 {
            Err(format!("Nie udało się otworzyć ścieżki (kod {rc})."))
        } else {
            Ok(())
        }
    }

    pub fn open_url_in_browser(url: &str) -> Result<(), String> {
        if !url.starts_with("https://") {
            return Err("Odrzucono adres URL inny niż HTTPS.".to_string());
        }
        let op = to_wide("open");
        let target = to_wide(url);
        let rc = unsafe {
            ShellExecuteW(
                ptr::null_mut(),
                op.as_ptr(),
                target.as_ptr(),
                ptr::null(),
                ptr::null(),
                SW_SHOW,
            )
        } as isize;
        if rc <= 32 {
            Err(format!("Nie udało się otworzyć linku (kod {rc})."))
        } else {
            Ok(())
        }
    }
}

#[cfg(not(windows))]
mod win {
    use super::*;
    use base64::Engine as _;

    pub struct SingleInstanceGuard;
    impl SingleInstanceGuard {
        pub fn acquire() -> Option<Self> {
            Some(Self)
        }
    }
    pub fn notify_existing_instance() {}
    pub fn set_close_to_tray_flag(_enabled: bool) {}
    pub fn main_hwnd() -> Option<isize> { None }
    pub fn find_main_window_by_title() -> Option<isize> { None }
    pub fn show_and_focus_main_window() {}
    pub fn hide_main_window_to_tray() {}
    pub fn minimize_main_window() {}
    pub fn toggle_maximize_main_window() -> bool { false }
    pub fn is_main_window_maximized() -> bool { false }
    pub fn apply_dwm_theme(_hwnd: isize, _is_dark: bool) {}
    pub fn install_window_chrome(_hwnd: isize, _is_dark: bool, _h: u32, _r: u32) {}
    pub fn update_chrome_metrics(_h: u32, _r: u32) {}

    pub struct TrayHandle;
    impl TrayHandle {
        pub fn start(_sender: Sender<TrayAction>) -> Self { Self }
        pub fn set_state(&self, _state: TrayIconState, _tooltip: &str) {}
    }

    pub fn system_prefers_dark_mode() -> bool { true }
    pub fn set_autostart(_enabled: bool) -> Result<(), String> { Ok(()) }
    pub fn enumerate_monitors() -> Vec<MonitorWorkArea> {
        vec![MonitorWorkArea { left: 0.0, top: 0.0, right: 1920.0, bottom: 1080.0 }]
    }
    pub fn active_foreground_app() -> (String, String) { (String::new(), String::new()) }
    pub fn dpapi_protect_string(plaintext: &str) -> Result<String, String> {
        Ok(format!(
            "plain:{}",
            base64::engine::general_purpose::STANDARD.encode(plaintext.as_bytes())
        ))
    }
    pub fn dpapi_unprotect_string(encoded: &str) -> Result<String, String> {
        let payload = encoded.strip_prefix("plain:").ok_or("bad prefix")?;
        let raw = base64::engine::general_purpose::STANDARD
            .decode(payload)
            .map_err(|e| e.to_string())?;
        String::from_utf8(raw).map_err(|e| e.to_string())
    }
    pub fn open_path_in_shell(_path: &Path) -> Result<(), String> { Ok(()) }
    pub fn open_url_in_browser(_url: &str) -> Result<(), String> { Ok(()) }
}

pub use win::*;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn clamps_offscreen_window_after_monitor_disconnect() {
        let monitors = vec![MonitorWorkArea {
            left: 0.0,
            top: 0.0,
            right: 1920.0,
            bottom: 1040.0,
        }];
        let offscreen = WindowGeometry {
            x: 2600.0,
            y: 200.0,
            width: 1020.0,
            height: 700.0,
            maximized: false,
        };
        let clamped = clamp_geometry_to_monitors(offscreen, &monitors, 760.0, 540.0);
        assert!(clamped.x >= 0.0 && clamped.x + clamped.width <= 1920.0);
        assert!(clamped.y >= 0.0 && clamped.y + clamped.height <= 1040.0);
    }

    #[test]
    fn shrinks_oversized_window_for_high_dpi_smaller_screen() {
        let monitors = vec![MonitorWorkArea {
            left: 0.0,
            top: 0.0,
            right: 1280.0,
            bottom: 720.0,
        }];
        let huge = WindowGeometry {
            x: -100.0,
            y: -50.0,
            width: 1600.0,
            height: 900.0,
            maximized: false,
        };
        let clamped = clamp_geometry_to_monitors(huge, &monitors, 760.0, 540.0);
        assert_eq!(clamped.width, 1280.0);
        assert_eq!(clamped.height, 720.0);
        assert_eq!(clamped.x, 0.0);
        assert_eq!(clamped.y, 0.0);
    }

    #[test]
    fn dpapi_roundtrip_works() {
        let secret = "gsk_test_secret_value_123";
        let protected = dpapi_protect_string(secret).expect("protect");
        assert!(!protected.contains(secret));
        let restored = dpapi_unprotect_string(&protected).expect("unprotect");
        assert_eq!(restored, secret);
    }

    #[test]
    fn tray_badge_icon_paints_status_dot() {
        let src = vec![40u8; 64 * 64 * 4];
        let bgra = build_tray_badge_bgra32(&src, 64, 64, [228, 82, 82, 255]);
        assert_eq!(bgra.len(), 32 * 32 * 4);
        // Bottom-right badge center (24, 24) should contain red dot (BGRA order: B=82, G=82, R=228, A=255)
        let idx = (24 * 32 + 24) * 4;
        assert_eq!(&bgra[idx..idx + 4], &[82, 82, 228, 255]);
    }
}
