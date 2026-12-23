//! Minimalist, focus-safe native Win32 floating status pill (HUD) shown during dictation.
//!
//! Uses `WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT | WS_EX_LAYERED`
//! so it NEVER steals keyboard focus from the user's active editor and passes mouse clicks through.

#[derive(Debug, Clone, PartialEq)]
pub enum HudMode {
    Hidden,
    Listening {
        ai_edit: bool,
        elapsed_secs: u64,
        level: f32,
        /// Words already typed live during this dictation (0 hides the counter).
        live_words: u32,
        /// Last recognized phrase; an empty string keeps the compact one-line pill.
        live_preview: String,
    },
    Processing,
    Confirmed {
        summary: String,
    },
}

#[derive(Debug, Clone)]
pub struct HudSnapshot {
    pub mode: HudMode,
    pub is_dark: bool,
}

impl Default for HudSnapshot {
    fn default() -> Self {
        Self {
            mode: HudMode::Hidden,
            is_dark: true,
        }
    }
}

pub fn format_elapsed_mmss(total_secs: u64) -> String {
    let mins = total_secs / 60;
    let secs = total_secs % 60;
    format!("{mins:02}:{secs:02}")
}

/// Compute bottom-centered HUD coordinates inside a monitor work area.
pub fn compute_hud_rect(
    work_left: i32,
    work_top: i32,
    work_right: i32,
    work_bottom: i32,
    width: i32,
    height: i32,
    bottom_margin: i32,
) -> (i32, i32) {
    let avail_w = (work_right - work_left).max(width);
    let x = work_left + (avail_w - width) / 2;
    let y = (work_bottom - height - bottom_margin).max(work_top + 12);
    (x, y)
}

#[cfg(windows)]
mod imp {
    use super::{compute_hud_rect, format_elapsed_mmss, HudMode, HudSnapshot};
    use std::ptr;
    use std::sync::atomic::{AtomicIsize, Ordering};
    use std::sync::{Arc, Mutex};
    use windows_sys::Win32::Foundation::{COLORREF, HWND, LPARAM, LRESULT, RECT, SIZE, WPARAM};
    use windows_sys::Win32::Graphics::Dwm::{
        DwmSetWindowAttribute, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND,
    };
    use windows_sys::Win32::Graphics::Gdi::{
        BeginPaint, BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, CreateFontW, CreatePen,
        CreateRoundRectRgn, CreateSolidBrush, DeleteDC, DeleteObject, Ellipse, EndPaint, FillRect,
        GetDC, GetDeviceCaps, GetMonitorInfoW, GetTextExtentPoint32W, InvalidateRect,
        MonitorFromWindow, ReleaseDC, RoundRect, SelectObject, SetBkMode, SetTextColor,
        SetWindowRgn, TextOutW, CLEARTYPE_QUALITY, CLIP_DEFAULT_PRECIS, DEFAULT_CHARSET,
        DEFAULT_PITCH, FF_SWISS, FW_SEMIBOLD, LOGPIXELSX, MONITORINFO, MONITOR_DEFAULTTONEAREST,
        OUT_DEFAULT_PRECIS, PAINTSTRUCT, PS_SOLID, SRCCOPY, TRANSPARENT,
    };
    use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, GetForegroundWindow,
        GetMessageW, GetSystemMetrics, PostMessageW, PostQuitMessage, RegisterClassExW,
        SetLayeredWindowAttributes, SetWindowPos, ShowWindow, TranslateMessage, HWND_TOPMOST,
        LWA_ALPHA, MSG, SM_CXSCREEN, SM_CYSCREEN, SWP_NOACTIVATE, SWP_SHOWWINDOW, SW_HIDE, WM_APP,
        WM_CLOSE, WM_DESTROY, WM_ERASEBKGND, WM_PAINT, WNDCLASSEXW, WS_EX_LAYERED,
        WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_POPUP,
    };

    fn to_wide_null(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

    const WM_HUD_UPDATE: u32 = WM_APP + 55;
    const BASE_WIDTH: f32 = 268.0;
    const BASE_HEIGHT: f32 = 42.0;
    /// Wider, two-line pill used while a live transcript preview is available.
    const PREVIEW_WIDTH: f32 = 430.0;
    const PREVIEW_HEIGHT: f32 = 64.0;

    /// Pill size for a mode: compact one-liner, or two lines when there is text to preview.
    fn hud_dims(mode: &super::HudMode, scale: f32) -> (i32, i32) {
        let has_preview = matches!(
            mode,
            super::HudMode::Listening { live_preview, .. } if !live_preview.trim().is_empty()
        );
        let (bw, bh) = if has_preview {
            (PREVIEW_WIDTH, PREVIEW_HEIGHT)
        } else {
            (BASE_WIDTH, BASE_HEIGHT)
        };
        ((bw * scale).round() as i32, (bh * scale).round() as i32)
    }

    static HUD_HWND: AtomicIsize = AtomicIsize::new(0);
    static HUD_STATE: Mutex<Option<Arc<Mutex<HudSnapshot>>>> = Mutex::new(None);

    const fn rgb_to_colorref(r: u8, g: u8, b: u8) -> COLORREF {
        (r as u32) | ((g as u32) << 8) | ((b as u32) << 16)
    }

    pub struct HudHandle {
        state: Arc<Mutex<HudSnapshot>>,
    }

    impl HudHandle {
        pub fn start() -> Self {
            let state = Arc::new(Mutex::new(HudSnapshot::default()));
            if let Ok(mut slot) = HUD_STATE.lock() {
                *slot = Some(state.clone());
            }

            let _ = std::thread::Builder::new()
                .name("voicetyper-hud".to_string())
                .spawn(move || unsafe {
                    let hinst = GetModuleHandleW(ptr::null());
                    let class_name = to_wide_null("VoiceTyperFloatingHudClass");
                    let wc = WNDCLASSEXW {
                        cbSize: std::mem::size_of::<WNDCLASSEXW>() as u32,
                        style: 0,
                        lpfnWndProc: Some(hud_wnd_proc),
                        cbClsExtra: 0,
                        cbWndExtra: 0,
                        hInstance: hinst,
                        hIcon: ptr::null_mut(),
                        hCursor: ptr::null_mut(),
                        hbrBackground: ptr::null_mut(),
                        lpszMenuName: ptr::null(),
                        lpszClassName: class_name.as_ptr(),
                        hIconSm: ptr::null_mut(),
                    };
                    RegisterClassExW(&wc);

                    let title = to_wide_null("VoiceTyper HUD");
                    let ex_style = WS_EX_TOPMOST
                        | WS_EX_TOOLWINDOW
                        | WS_EX_NOACTIVATE
                        | WS_EX_TRANSPARENT
                        | WS_EX_LAYERED;
                    let hwnd = CreateWindowExW(
                        ex_style,
                        class_name.as_ptr(),
                        title.as_ptr(),
                        WS_POPUP,
                        0,
                        0,
                        BASE_WIDTH as i32,
                        BASE_HEIGHT as i32,
                        ptr::null_mut(),
                        ptr::null_mut(),
                        hinst,
                        ptr::null(),
                    );
                    if hwnd.is_null() {
                        return;
                    }

                    HUD_HWND.store(hwnd as isize, Ordering::SeqCst);
                    SetLayeredWindowAttributes(hwnd, 0, 244, LWA_ALPHA);
                    let corner_pref = DWMWCP_ROUND;
                    let _ = DwmSetWindowAttribute(
                        hwnd,
                        DWMWA_WINDOW_CORNER_PREFERENCE as u32,
                        &corner_pref as *const _ as *const _,
                        std::mem::size_of_val(&corner_pref) as u32,
                    );

                    let mut msg: MSG = std::mem::zeroed();
                    while GetMessageW(&mut msg, ptr::null_mut(), 0, 0) > 0 {
                        TranslateMessage(&msg);
                        DispatchMessageW(&msg);
                    }
                    HUD_HWND.store(0, Ordering::SeqCst);
                });

            Self { state }
        }

        pub fn update(&self, snapshot: HudSnapshot) {
            if let Ok(mut guard) = self.state.lock() {
                *guard = snapshot;
            }
            let raw = HUD_HWND.load(Ordering::SeqCst);
            if raw != 0 {
                unsafe {
                    PostMessageW(raw as HWND, WM_HUD_UPDATE, 0, 0);
                }
            }
        }
    }

    impl Drop for HudHandle {
        fn drop(&mut self) {
            let raw = HUD_HWND.swap(0, Ordering::SeqCst);
            if raw != 0 {
                unsafe {
                    PostMessageW(raw as HWND, WM_CLOSE, 0, 0);
                }
            }
        }
    }

    fn read_snapshot() -> HudSnapshot {
        if let Ok(slot) = HUD_STATE.lock() {
            if let Some(arc) = slot.as_ref() {
                if let Ok(snap) = arc.lock() {
                    return snap.clone();
                }
            }
        }
        HudSnapshot::default()
    }

    unsafe fn current_dpi_scale(hwnd: HWND) -> f32 {
        let hdc = GetDC(hwnd);
        if hdc.is_null() {
            return 1.0;
        }
        let dpi = GetDeviceCaps(hdc, LOGPIXELSX as i32);
        ReleaseDC(hwnd, hdc);
        if dpi > 0 {
            (dpi as f32 / 96.0).clamp(1.0, 2.5)
        } else {
            1.0
        }
    }

    unsafe fn active_work_area() -> RECT {
        let fg = GetForegroundWindow();
        if !fg.is_null() {
            let hmon = MonitorFromWindow(fg, MONITOR_DEFAULTTONEAREST);
            if !hmon.is_null() {
                let mut info: MONITORINFO = std::mem::zeroed();
                info.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
                if GetMonitorInfoW(hmon, &mut info) != 0 {
                    return info.rcWork;
                }
            }
        }
        RECT {
            left: 0,
            top: 0,
            right: GetSystemMetrics(SM_CXSCREEN).max(800),
            bottom: GetSystemMetrics(SM_CYSCREEN).max(600),
        }
    }

    unsafe fn position_and_show(hwnd: HWND, scale: f32, mode: &super::HudMode) {
        let (w, h) = hud_dims(mode, scale);
        let margin = (26.0 * scale).round() as i32;
        let work = active_work_area();
        let (x, y) = compute_hud_rect(work.left, work.top, work.right, work.bottom, w, h, margin);

        let rgn = CreateRoundRectRgn(0, 0, w + 1, h + 1, h, h);
        if !rgn.is_null() {
            SetWindowRgn(hwnd, rgn, 1);
        }
        SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            x,
            y,
            w,
            h,
            SWP_NOACTIVATE | SWP_SHOWWINDOW,
        );
    }

    unsafe fn paint_hud(hwnd: HWND, snap: &HudSnapshot) {
        let mut ps: PAINTSTRUCT = std::mem::zeroed();
        let hdc = BeginPaint(hwnd, &mut ps);
        if hdc.is_null() {
            return;
        }

        let scale = current_dpi_scale(hwnd);
        let (w, h) = hud_dims(&snap.mode, scale);

        // Double-buffered GDI paint to prevent any flicker during level updates.
        let mem_dc = CreateCompatibleDC(hdc);
        let mem_bmp = CreateCompatibleBitmap(hdc, w, h);
        let old_bmp = SelectObject(mem_dc, mem_bmp);

        let (bg_col, border_col, text_col, bar_track, preview_col) = if snap.is_dark {
            (
                rgb_to_colorref(24, 28, 33),
                rgb_to_colorref(50, 58, 70),
                rgb_to_colorref(241, 243, 246),
                rgb_to_colorref(42, 48, 58),
                rgb_to_colorref(158, 168, 182),
            )
        } else {
            (
                rgb_to_colorref(255, 255, 255),
                rgb_to_colorref(210, 217, 228),
                rgb_to_colorref(20, 24, 31),
                rgb_to_colorref(228, 232, 239),
                rgb_to_colorref(96, 105, 120),
            )
        };

        let bg_brush = CreateSolidBrush(bg_col);
        let full_rc = RECT {
            left: 0,
            top: 0,
            right: w,
            bottom: h,
        };
        FillRect(mem_dc, &full_rc, bg_brush);

        let border_pen = CreatePen(PS_SOLID as i32, (1.0 * scale).round().max(1.0) as i32, border_col);
        let old_pen = SelectObject(mem_dc, border_pen);
        let old_brush = SelectObject(mem_dc, bg_brush);
        RoundRect(mem_dc, 0, 0, w - 1, h - 1, h, h);

        // Second line of the pill: the freshly recognized words (empty = compact layout).
        let mut preview_text = String::new();
        let (dot_col, label, level_opt) = match &snap.mode {
            HudMode::Hidden => (border_col, String::new(), None),
            HudMode::Listening {
                ai_edit,
                elapsed_secs,
                level,
                live_words,
                live_preview,
            } => {
                let col = if *ai_edit {
                    if snap.is_dark {
                        rgb_to_colorref(79, 134, 232)
                    } else {
                        rgb_to_colorref(45, 102, 204)
                    }
                } else {
                    rgb_to_colorref(220, 82, 82)
                };
                let prefix = if *ai_edit { "Edycja AI" } else { "Nagrywanie" };
                let text = if *live_words > 0 {
                    format!(
                        "{prefix}  {} · {} sł.",
                        format_elapsed_mmss(*elapsed_secs),
                        live_words
                    )
                } else {
                    format!("{prefix}  {}", format_elapsed_mmss(*elapsed_secs))
                };
                preview_text = live_preview.trim().chars().take(64).collect();
                (col, text, Some(*level))
            }
            HudMode::Processing => {
                let col = if snap.is_dark {
                    rgb_to_colorref(79, 134, 232)
                } else {
                    rgb_to_colorref(45, 102, 204)
                };
                (col, "Przetwarzanie…".to_string(), None)
            }
            HudMode::Confirmed { summary } => {
                let col = if snap.is_dark {
                    rgb_to_colorref(75, 168, 126)
                } else {
                    rgb_to_colorref(41, 132, 89)
                };
                (col, summary.clone(), None)
            }
        };

        // Status indicator dot on the left.
        let dot_d = (9.0 * scale).round() as i32;
        let dot_x = (16.0 * scale).round() as i32;
        let dot_y = (h - dot_d) / 2;
        let dot_brush = CreateSolidBrush(dot_col);
        let dot_pen = CreatePen(PS_SOLID as i32, 1, dot_col);
        SelectObject(mem_dc, dot_brush);
        SelectObject(mem_dc, dot_pen);
        Ellipse(mem_dc, dot_x, dot_y, dot_x + dot_d, dot_y + dot_d);

        // Label in crisp Segoe UI.
        let font_h = -((13.0 * scale).round() as i32);
        let face = to_wide_null("Segoe UI");
        let font = CreateFontW(
            font_h,
            0,
            0,
            0,
            FW_SEMIBOLD as i32,
            0,
            0,
            0,
            DEFAULT_CHARSET as u32,
            OUT_DEFAULT_PRECIS as u32,
            CLIP_DEFAULT_PRECIS as u32,
            CLEARTYPE_QUALITY as u32,
            (DEFAULT_PITCH | FF_SWISS) as u32,
            face.as_ptr(),
        );
        let old_font = SelectObject(mem_dc, font);
        SetBkMode(mem_dc, TRANSPARENT as i32);
        SetTextColor(mem_dc, text_col);

        let text_x = dot_x + dot_d + (10.0 * scale).round() as i32;
        let has_preview = !preview_text.trim().is_empty();
        let mut sz = SIZE { cx: 0, cy: 0 };
        if has_preview {
            // Two-line pill: status on top, freshly recognized words underneath.
            let status: String = label.chars().take(34).collect();
            let wide_status: Vec<u16> = status.encode_utf16().collect();
            if !wide_status.is_empty() {
                GetTextExtentPoint32W(
                    mem_dc,
                    wide_status.as_ptr(),
                    wide_status.len() as i32,
                    &mut sz,
                );
            }
            let line_h = sz.cy.max(1);
            let status_y = ((h as f32 * 0.32).round() as i32 - line_h).max(4);
            TextOutW(
                mem_dc,
                text_x,
                status_y,
                wide_status.as_ptr(),
                wide_status.len() as i32,
            );

            let preview: String = preview_text.chars().take(52).collect();
            let wide_preview: Vec<u16> = preview.encode_utf16().collect();
            SetTextColor(mem_dc, preview_col);
            TextOutW(
                mem_dc,
                text_x,
                status_y + line_h + (3.0 * scale).round() as i32,
                wide_preview.as_ptr(),
                wide_preview.len() as i32,
            );
            SetTextColor(mem_dc, text_col);
        } else {
            let truncated: String = label.chars().take(28).collect();
            let wide_label: Vec<u16> = truncated.encode_utf16().collect();
            if !wide_label.is_empty() {
                GetTextExtentPoint32W(
                    mem_dc,
                    wide_label.as_ptr(),
                    wide_label.len() as i32,
                    &mut sz,
                );
                let text_y = (h - sz.cy) / 2;
                TextOutW(
                    mem_dc,
                    text_x,
                    text_y,
                    wide_label.as_ptr(),
                    wide_label.len() as i32,
                );
            }
        }

        // Minimalist 5-bar live voice meter on the right while recording.
        if let Some(level) = level_opt {
            let bar_w = (3.0 * scale).round().max(2.0) as i32;
            let bar_gap = (4.0 * scale).round().max(2.0) as i32;
            let max_h = (16.0 * scale).round() as i32;
            let min_h = (4.0 * scale).round().max(2.0) as i32;
            let start_x = w - (46.0 * scale).round() as i32;
            let meter_center = if has_preview {
                (h as f32 * 0.32).round() as i32
            } else {
                h / 2
            };
            let norm = (level * 3.0).clamp(0.0, 1.0);
            let weights = [0.45_f32, 0.80, 1.0, 0.72, 0.50];

            let active_brush = CreateSolidBrush(dot_col);
            let track_brush = CreateSolidBrush(bar_track);
            for (idx, weight) in weights.iter().enumerate() {
                let bx = start_x + (idx as i32) * (bar_w + bar_gap);
                let frac = (norm * weight).clamp(0.0, 1.0);
                let bh = min_h + ((max_h - min_h) as f32 * frac).round() as i32;
                let by = meter_center - bh / 2;
                let rc = RECT {
                    left: bx,
                    top: by,
                    right: bx + bar_w,
                    bottom: by + bh,
                };
                FillRect(
                    mem_dc,
                    &rc,
                    if norm > 0.04 { active_brush } else { track_brush },
                );
            }
            DeleteObject(active_brush);
            DeleteObject(track_brush);
        }

        BitBlt(hdc, 0, 0, w, h, mem_dc, 0, 0, SRCCOPY);

        SelectObject(mem_dc, old_font);
        SelectObject(mem_dc, old_brush);
        SelectObject(mem_dc, old_pen);
        SelectObject(mem_dc, old_bmp);
        DeleteObject(font);
        DeleteObject(dot_brush);
        DeleteObject(dot_pen);
        DeleteObject(border_pen);
        DeleteObject(bg_brush);
        DeleteObject(mem_bmp);
        DeleteDC(mem_dc);
        EndPaint(hwnd, &ps);
    }

    unsafe extern "system" fn hud_wnd_proc(
        hwnd: HWND,
        msg: u32,
        wparam: WPARAM,
        lparam: LPARAM,
    ) -> LRESULT {
        match msg {
            WM_HUD_UPDATE => {
                let snap = read_snapshot();
                if matches!(snap.mode, HudMode::Hidden) {
                    ShowWindow(hwnd, SW_HIDE);
                } else {
                    let scale = current_dpi_scale(hwnd);
                    position_and_show(hwnd, scale, &snap.mode);
                    InvalidateRect(hwnd, ptr::null(), 0);
                }
                0
            }
            WM_ERASEBKGND => 1,
            WM_PAINT => {
                let snap = read_snapshot();
                paint_hud(hwnd, &snap);
                0
            }
            WM_CLOSE => {
                DestroyWindow(hwnd);
                0
            }
            WM_DESTROY => {
                PostQuitMessage(0);
                0
            }
            _ => DefWindowProcW(hwnd, msg, wparam, lparam),
        }
    }
}

#[cfg(not(windows))]
mod imp {
    use super::HudSnapshot;

    pub struct HudHandle;

    impl HudHandle {
        pub fn start() -> Self {
            Self
        }

        pub fn update(&self, _snapshot: HudSnapshot) {}
    }
}

pub use imp::HudHandle;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats_elapsed_time_cleanly() {
        assert_eq!(format_elapsed_mmss(0), "00:00");
        assert_eq!(format_elapsed_mmss(9), "00:09");
        assert_eq!(format_elapsed_mmss(75), "01:15");
    }

    #[test]
    fn computes_bottom_centered_hud_rect() {
        let (x, y) = compute_hud_rect(0, 0, 1920, 1040, 248, 42, 26);
        assert_eq!(x, (1920 - 248) / 2);
        assert_eq!(y, 1040 - 42 - 26);
    }

    #[test]
    fn clamps_hud_on_small_monitor() {
        let (x, y) = compute_hud_rect(100, 50, 300, 90, 248, 42, 26);
        assert_eq!(x, 100);
        assert_eq!(y, 62);
    }
}
