pub mod dashboard;
pub mod dictionary;
pub mod history;
pub mod onboarding;
pub mod speech_ai;
pub mod system;
pub mod transcribe;
pub mod widgets;

use crate::config::{ThemeMode, WindowGeometry};
use crate::controller::{AppController, BannerKind, RecordingState, UpdateState};
use crate::icons::{paint_icon, IconKind};
use crate::logging;
use crate::product;
use crate::theme::{self, Palette};
use crate::updater;
use crate::win_integration::{self, TrayAction};
use egui::{
    Align, Align2, Color32, ColorImage, Frame, Key, Layout, Margin, Modifiers, RichText, Rounding,
    ScrollArea, Sense, Stroke, TextureHandle, TextureOptions, Vec2, ViewportCommand, Window,
};
use std::time::{Duration, Instant};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum NavPage {
    Dashboard,
    SpeechAi,
    Dictionary,
    History,
    Transcribe,
    System,
}

const NAV_ITEMS: &[(NavPage, IconKind, &str, &str)] = &[
    (NavPage::Dashboard, IconKind::Mic, "Dyktowanie", "Ctrl+1"),
    (NavPage::SpeechAi, IconKind::Sparkles, "Mowa i AI", "Ctrl+2"),
    (NavPage::Dictionary, IconKind::Book, "Słownik", "Ctrl+3"),
    (NavPage::History, IconKind::History, "Historia", "Ctrl+4"),
    (NavPage::Transcribe, IconKind::FileAudio, "Pliki audio", "Ctrl+5"),
    (NavPage::System, IconKind::Sliders, "System", "Ctrl+6"),
];

pub struct VoiceTyperApp {
    ctrl: AppController,
    page: NavPage,
    palette: Palette,
    icon_texture: Option<TextureHandle>,
    chrome_installed: bool,
    revealed_window: bool,
    window_focused: bool,
    start_minimized: bool,
    quitting: bool,
    last_theme_poll: Instant,
    last_geometry_save: Instant,
    last_saved_geometry: Option<WindowGeometry>,
    sandbox_text: String,
    dashboard_ui: dashboard::DashboardUiState,
    dict_ui: dictionary::DictionaryUiState,
    history_ui: history::HistoryUiState,
    transcribe_ui: transcribe::TranscribeUiState,
    system_ui: system::SystemUiState,
    onboarding: onboarding::OnboardingState,
}

impl VoiceTyperApp {
    pub fn new(
        cc: &eframe::CreationContext<'_>,
        mut ctrl: AppController,
        start_minimized: bool,
    ) -> Self {
        let palette = theme::resolve_palette(ctrl.store.data.theme);
        theme::apply_egui_theme(&cc.egui_ctx, palette);

        let icon_texture = product::load_embedded_icon_data().map(|icon| {
            let color_img =
                ColorImage::from_rgba_unmultiplied([icon.width as usize, icon.height as usize], &icon.rgba);
            cc.egui_ctx
                .load_texture("app_icon", color_img, TextureOptions::LINEAR)
        });

        let open_onboarding = !ctrl.store.data.onboarded && !start_minimized;
        if ctrl.store.data.auto_check_updates {
            ctrl.start_update_check();
        }
        // Warm the speech model in the background: the first dictation must be instant.
        ctrl.ensure_model_preloaded();

        let initial_geom = ctrl.store.data.window_geometry;

        Self {
            ctrl,
            page: NavPage::Dashboard,
            palette,
            icon_texture,
            chrome_installed: false,
            revealed_window: false,
            window_focused: false,
            start_minimized,
            quitting: false,
            last_theme_poll: Instant::now(),
            last_geometry_save: Instant::now(),
            last_saved_geometry: initial_geom,
            sandbox_text: String::new(),
            dashboard_ui: dashboard::DashboardUiState::default(),
            dict_ui: dictionary::DictionaryUiState::default(),
            history_ui: history::HistoryUiState::default(),
            transcribe_ui: transcribe::TranscribeUiState::default(),
            system_ui: system::SystemUiState::default(),
            onboarding: onboarding::OnboardingState {
                open: open_onboarding,
                step: 0,
                sandbox_text: String::new(),
                chosen: None,
            },
        }
    }

    fn apply_current_theme(&mut self, ctx: &egui::Context) {
        self.palette = theme::resolve_palette(self.ctrl.store.data.theme);
        theme::apply_egui_theme(ctx, self.palette);
        if let Some(hwnd) = win_integration::main_hwnd() {
            win_integration::apply_dwm_theme(hwnd, self.palette.is_dark);
        }
    }

    fn handle_tray_actions(&mut self, ctx: &egui::Context) {
        let mut actions = Vec::new();
        while let Ok(act) = self.ctrl.tray_rx.try_recv() {
            actions.push(act);
        }
        for act in actions {
            match act {
                TrayAction::ShowWindow => {
                    ctx.send_viewport_cmd(ViewportCommand::Visible(true));
                    win_integration::show_and_focus_main_window();
                }
                TrayAction::ToggleDictation => {
                    self.ctrl.toggle_dictation_manual();
                }
                TrayAction::OpenFileTranscribe => {
                    self.page = NavPage::Transcribe;
                    ctx.send_viewport_cmd(ViewportCommand::Visible(true));
                    win_integration::show_and_focus_main_window();
                }
                TrayAction::OpenSettings => {
                    self.page = NavPage::System;
                    ctx.send_viewport_cmd(ViewportCommand::Visible(true));
                    win_integration::show_and_focus_main_window();
                }
                TrayAction::CheckUpdates => {
                    self.page = NavPage::System;
                    ctx.send_viewport_cmd(ViewportCommand::Visible(true));
                    win_integration::show_and_focus_main_window();
                    self.ctrl.start_update_check();
                }
                TrayAction::Quit => {
                    self.persist_window_geometry(ctx);
                    self.ctrl.stop_mic_test();
                    self.quitting = true;
                    ctx.send_viewport_cmd(ViewportCommand::Close);
                }
            }
        }
    }

    fn handle_hotkey_events(&mut self) {
        let mut events = Vec::new();
        while let Ok(ev) = self.ctrl.hotkey_rx.try_recv() {
            events.push(ev);
        }
        for ev in events {
            self.ctrl.handle_hotkey_event(ev);
        }
    }

    fn handle_keyboard_shortcuts(&mut self, ctx: &egui::Context) {
        // Do not hijack keys while user is typing in a text input, except Ctrl+1..6 / Ctrl+R / Esc.
        let mut theme_toggled = false;
        ctx.input(|i| {
            let ctrl_only = i.modifiers.ctrl && !i.modifiers.alt && !i.modifiers.shift;
            if ctrl_only {
                if i.key_pressed(Key::Num1) {
                    self.page = NavPage::Dashboard;
                } else if i.key_pressed(Key::Num2) {
                    self.page = NavPage::SpeechAi;
                } else if i.key_pressed(Key::Num3) {
                    self.page = NavPage::Dictionary;
                } else if i.key_pressed(Key::Num4) {
                    self.page = NavPage::History;
                } else if i.key_pressed(Key::Num5) {
                    self.page = NavPage::Transcribe;
                } else if i.key_pressed(Key::Num6) {
                    self.page = NavPage::System;
                } else if i.key_pressed(Key::R) {
                    self.ctrl.refresh_microphones();
                    if self.system_ui.show_log_preview {
                        self.system_ui.cached_logs = logging::read_recent_log_lines(40);
                    }
                }
            }
            if i.modifiers.matches_exact(Modifiers::CTRL | Modifiers::SHIFT)
                && i.key_pressed(Key::T)
            {
                theme_toggled = true;
            }
            if i.key_pressed(Key::Escape) {
                if self.ctrl.confirm_install_modal {
                    self.ctrl.confirm_install_modal = false;
                } else if self.onboarding.open {
                    self.onboarding.open = false;
                } else if self.ctrl.banner.is_some() {
                    self.ctrl.banner = None;
                }
            }
        });
        if theme_toggled {
            self.ctrl.store.data.theme = if self.palette.is_dark {
                ThemeMode::Light
            } else {
                ThemeMode::Dark
            };
            self.ctrl.save_config();
            self.apply_current_theme(ctx);
        }
    }

    fn persist_window_geometry(&mut self, ctx: &egui::Context) {
        let info = ctx.input(|i| i.viewport().clone());
        let maximized = win_integration::is_main_window_maximized() || info.maximized.unwrap_or(false);
        if let (Some(outer), Some(inner)) = (info.outer_rect, info.inner_rect) {
            let geom = if maximized {
                // Keep previous non-maximized width/height if available, just record maximized=true
                let prev = self.last_saved_geometry.unwrap_or(WindowGeometry {
                    x: outer.min.x,
                    y: outer.min.y,
                    width: inner.width(),
                    height: inner.height(),
                    maximized: true,
                });
                WindowGeometry {
                    maximized: true,
                    ..prev
                }
            } else {
                WindowGeometry {
                    x: outer.min.x,
                    y: outer.min.y,
                    width: inner.width().max(760.0),
                    height: inner.height().max(540.0),
                    maximized: false,
                }
            };
            if self.last_saved_geometry != Some(geom) {
                self.last_saved_geometry = Some(geom);
                self.ctrl.store.data.window_geometry = Some(geom);
                self.ctrl.save_config();
            }
        }
    }

    fn draw_title_bar(&mut self, ctx: &egui::Context) {
        let p = self.palette;
        let title_h = 42.0;
        let right_excl_logical = 180.0;
        let ppp = ctx.pixels_per_point();
        win_integration::update_chrome_metrics(
            (title_h * ppp).round() as u32,
            (right_excl_logical * ppp).round() as u32,
        );

        egui::TopBottomPanel::top("custom_title_bar")
            .exact_height(title_h)
            .frame(
                Frame::none()
                    .fill(p.bg_sidebar)
                    .stroke(Stroke::NONE)
                    .inner_margin(Margin {
                        left: 14.0,
                        right: 6.0,
                        top: 0.0,
                        bottom: 0.0,
                    }),
            )
            .show(ctx, |ui| {
                // Bottom 1px hairline border
                let panel_rect = ui.max_rect();
                ui.painter().line_segment(
                    [panel_rect.left_bottom(), panel_rect.right_bottom()],
                    Stroke::new(1.0_f32, p.border),
                );

                ui.horizontal_centered(|ui| {
                    // Left: subtle app icon + name + live status dot
                    if let Some(ref tex) = self.icon_texture {
                        ui.add(
                            egui::Image::from_texture(egui::load::SizedTexture::from_handle(tex))
                                .fit_to_exact_size(Vec2::splat(18.0)),
                        );
                        ui.add_space(4.0);
                    }
                    ui.label(
                        RichText::new(product::PRODUCT_NAME)
                            .size(13.0)
                            .strong()
                            .color(p.text_primary),
                    );
                    ui.add_space(6.0);
                    let dot_color = match self.ctrl.state {
                        RecordingState::Idle => p.success,
                        RecordingState::Listening => p.accent,
                        RecordingState::ListeningAiEdit => p.warning,
                        RecordingState::Transcribing => p.accent,
                    };
                    let (dot_r, _) = ui.allocate_exact_size(Vec2::splat(8.0), Sense::hover());
                    ui.painter().circle_filled(dot_r.center(), 3.2, dot_color);

                    // Center drag zone (fallback drag + double-click maximize in addition to native Win32 HTCAPTION)
                    let drag_width = (ui.available_width() - 172.0).max(20.0);
                    let (drag_rect, drag_resp) =
                        ui.allocate_exact_size(Vec2::new(drag_width, title_h), Sense::click_and_drag());
                    if drag_resp.drag_started() {
                        ctx.send_viewport_cmd(ViewportCommand::StartDrag);
                    }
                    if drag_resp.double_clicked() {
                        let _ = win_integration::toggle_maximize_main_window();
                    }
                    let _ = drag_rect;

                    // Right: Theme quick-toggle + Win11-style Minimize / Maximize / Close
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        ui.spacing_mut().item_spacing.x = 2.0;

                        // Close button
                        if titlebar_icon_btn(ui, p, IconKind::Close, true, "Zamknij").clicked() {
                            if self.ctrl.store.data.close_to_tray {
                                self.persist_window_geometry(ctx);
                                win_integration::hide_main_window_to_tray();
                            } else {
                                self.persist_window_geometry(ctx);
                                self.quitting = true;
                                ctx.send_viewport_cmd(ViewportCommand::Close);
                            }
                        }

                        // Maximize / Restore button
                        let max_icon = if win_integration::is_main_window_maximized() {
                            IconKind::Restore
                        } else {
                            IconKind::Maximize
                        };
                        if titlebar_icon_btn(ui, p, max_icon, false, "Maksymalizuj / Przywróć").clicked() {
                            let _ = win_integration::toggle_maximize_main_window();
                        }

                        // Minimize button
                        if titlebar_icon_btn(ui, p, IconKind::Minimize, false, "Minimalizuj").clicked() {
                            if self.ctrl.store.data.minimize_to_tray {
                                self.persist_window_geometry(ctx);
                                win_integration::hide_main_window_to_tray();
                            } else {
                                win_integration::minimize_main_window();
                            }
                        }

                        ui.add_space(6.0);

                        // Quick dark / light switch
                        let theme_icon = if p.is_dark { IconKind::Sun } else { IconKind::Moon };
                        if titlebar_icon_btn(
                            ui,
                            p,
                            theme_icon,
                            false,
                            "Przełącz motyw (Ctrl+Shift+T)",
                        )
                        .clicked()
                        {
                            self.ctrl.store.data.theme = if p.is_dark {
                                ThemeMode::Light
                            } else {
                                ThemeMode::Dark
                            };
                            self.ctrl.save_config();
                            self.apply_current_theme(ctx);
                        }
                    });
                });
            });
    }

    fn draw_sidebar(&mut self, ctx: &egui::Context) {
        let p = self.palette;
        egui::SidePanel::left("nav_sidebar")
            .exact_width(196.0)
            .resizable(false)
            .frame(
                Frame::none()
                    .fill(p.bg_sidebar)
                    .inner_margin(Margin::symmetric(12.0, 14.0)),
            )
            .show(ctx, |ui| {
                // Right hairline divider
                let r = ui.max_rect();
                ui.painter().line_segment(
                    [r.right_top(), r.right_bottom()],
                    Stroke::new(1.0_f32, p.border),
                );

                for &(page, icon, label, shortcut) in NAV_ITEMS {
                    let active = self.page == page;
                    let resp = nav_button(ui, p, icon, label, active).on_hover_text(shortcut);
                    if resp.clicked() {
                        self.page = page;
                    }
                    ui.add_space(3.0);
                }

                // Bottom version & privacy indicator
                ui.with_layout(Layout::bottom_up(Align::LEFT), |ui| {
                    ui.label(
                        RichText::new(format!("v{}  •  Rust", product::version_label()))
                            .size(11.2)
                            .color(p.text_muted),
                    );
                    if matches!(self.ctrl.update_state, UpdateState::Available(_)) {
                        ui.add_space(4.0);
                        if ui
                            .selectable_label(false, RichText::new("Dostępna aktualizacja").size(11.8).color(p.accent))
                            .clicked()
                        {
                            self.page = NavPage::System;
                        }
                    }
                });
            });
    }

    fn draw_install_confirm_modal(&mut self, ctx: &egui::Context) {
        if !self.ctrl.confirm_install_modal {
            return;
        }
        let UpdateState::ReadyToInstall {
            manifest,
            installer_path,
        } = self.ctrl.update_state.clone()
        else {
            self.ctrl.confirm_install_modal = false;
            return;
        };

        let p = self.palette;
        Window::new("Potwierdzenie instalacji aktualizacji")
            .collapsible(false)
            .resizable(false)
            .title_bar(false)
            .anchor(Align2::CENTER_CENTER, Vec2::ZERO)
            .fixed_size(Vec2::new(450.0, 210.0))
            .frame(
                Frame::none()
                    .fill(p.bg_surface)
                    .stroke(Stroke::new(1.0_f32, p.border_strong))
                    .rounding(Rounding::same(12.0))
                    .inner_margin(Margin::same(22.0)),
            )
            .show(ctx, |ui| {
                ui.label(
                    RichText::new(format!("Zainstalować VoiceTyper {}?", manifest.version))
                        .size(16.0)
                        .strong()
                        .color(p.text_primary),
                );
                ui.add_space(8.0);
                ui.label(
                    RichText::new("Integralność pliku instalatora została pomyślnie zweryfikowana kryptograficzną sumą kontrolną SHA-256. Aplikacja uruchomi instalator i zamknie bieżącą sesję.")
                        .size(12.5)
                        .color(p.text_secondary),
                );
                ui.add_space(6.0);
                ui.label(
                    RichText::new(format!("SHA-256: {}…", &manifest.sha256[..24.min(manifest.sha256.len())]))
                        .size(11.2)
                        .monospace()
                        .color(p.success),
                );

                ui.with_layout(Layout::bottom_up(Align::RIGHT), |ui| {
                    ui.horizontal(|ui| {
                        if widgets::primary_button(ui, p, "Uruchom instalator").clicked() {
                            match updater::launch_verified_installer(
                                &installer_path,
                                &manifest.sha256,
                            ) {
                                Ok(()) => {
                                    self.ctrl.confirm_install_modal = false;
                                    self.quitting = true;
                                    ctx.send_viewport_cmd(ViewportCommand::Close);
                                }
                                Err(err) => {
                                    self.ctrl.confirm_install_modal = false;
                                    self.ctrl.set_banner(err, BannerKind::Error);
                                }
                            }
                        }
                        if widgets::secondary_button(ui, p, "Później").clicked() {
                            self.ctrl.confirm_install_modal = false;
                        }
                    });
                });
            });
    }
}

impl eframe::App for VoiceTyperApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        // 1. Install Win32 Aero Snap + DWM dark chrome on first frame and reveal window AFTER dark frame paints (zero white flash!)
        if !self.chrome_installed {
            if let Some(hwnd) = win_integration::find_main_window_by_title() {
                let ppp = ctx.pixels_per_point();
                win_integration::install_window_chrome(
                    hwnd,
                    self.palette.is_dark,
                    (42.0 * ppp).round() as u32,
                    (180.0 * ppp).round() as u32,
                );
                self.chrome_installed = true;
            }
        }
        // The tray app may run for days: refresh the update status whenever the user brings the
        // window forward, so "no update" is never a stale answer.
        let focused = ctx.input(|i| i.viewport().focused.unwrap_or(false));
        if focused && !self.window_focused {
            self.ctrl.check_updates_on_window_open();
        }
        self.window_focused = focused;

        if !self.revealed_window {
            self.revealed_window = true;
            if self.start_minimized {
                win_integration::hide_main_window_to_tray();
            } else {
                ctx.send_viewport_cmd(ViewportCommand::Visible(true));
            }
        }

        // 2. Intercept OS close requests when close_to_tray is enabled
        if ctx.input(|i| i.viewport().close_requested()) && !self.quitting {
            self.persist_window_geometry(ctx);
            if self.ctrl.store.data.close_to_tray {
                ctx.send_viewport_cmd(ViewportCommand::CancelClose);
                win_integration::hide_main_window_to_tray();
            }
        }

        // 3. Poll Windows system theme changes every 2s when ThemeMode::System is active
        if self.ctrl.store.data.theme == ThemeMode::System
            && self.last_theme_poll.elapsed() >= Duration::from_secs(2)
        {
            self.last_theme_poll = Instant::now();
            let now_dark = win_integration::system_prefers_dark_mode();
            if now_dark != self.palette.is_dark {
                self.apply_current_theme(ctx);
            }
        }

        // 4. Periodically save window geometry if resized/moved (debounced every 2s)
        if self.last_geometry_save.elapsed() >= Duration::from_secs(2) {
            self.last_geometry_save = Instant::now();
            self.persist_window_geometry(ctx);
        }

        // 5. Drain background events, tray commands, global hotkeys, VAD auto-stop & floating HUD
        self.handle_tray_actions(ctx);
        self.handle_hotkey_events();
        self.ctrl.poll_worker_events();
        self.ctrl.tick_runtime(self.palette.is_dark);
        self.handle_keyboard_shortcuts(ctx);

        // 6. Render custom title bar, sidebar, and main content
        self.draw_title_bar(ctx);
        self.draw_sidebar(ctx);

        let p = self.palette;
        let mut open_onboarding = false;
        let mut theme_changed = false;

        egui::CentralPanel::default()
            .frame(
                Frame::none()
                    .fill(p.bg_window)
                    .inner_margin(Margin::symmetric(26.0, 22.0)),
            )
            .show(ctx, |ui| {
                // Inline status banner (dismissible)
                if let Some(banner) = self.ctrl.banner.clone() {
                    let accent = match banner.kind {
                        BannerKind::Info => p.accent,
                        BannerKind::Success => p.success,
                        BannerKind::Warning => p.warning,
                        BannerKind::Error => p.danger,
                    };
                    Frame::none()
                        .fill(p.bg_surface)
                        .stroke(Stroke::new(1.0_f32, accent))
                        .rounding(Rounding::same(8.0))
                        .inner_margin(Margin::symmetric(14.0, 10.0))
                        .show(ui, |ui| {
                            ui.set_width(ui.available_width());
                            ui.horizontal(|ui| {
                                ui.label(RichText::new(&banner.message).size(12.5).color(p.text_primary));
                                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                    if ui.small_button("Zamknij").clicked() {
                                        self.ctrl.banner = None;
                                    }
                                });
                            });
                        });
                    ui.add_space(14.0);
                }

                ScrollArea::vertical().auto_shrink([false, false]).show(ui, |ui| {
                    ui.set_max_width(920.0);
                    match self.page {
                        NavPage::Dashboard => {
                            dashboard::show(
                                ui,
                                &mut self.ctrl,
                                p,
                                &mut self.sandbox_text,
                                &mut self.dashboard_ui,
                            );
                        }
                        NavPage::SpeechAi => {
                            speech_ai::show(ui, &mut self.ctrl, p);
                        }
                        NavPage::Dictionary => {
                            dictionary::show(ui, &mut self.ctrl, p, &mut self.dict_ui);
                        }
                        NavPage::History => {
                            history::show(ui, &mut self.ctrl, p, &mut self.history_ui);
                        }
                        NavPage::Transcribe => {
                            transcribe::show(ui, &mut self.ctrl, p, &mut self.transcribe_ui);
                        }
                        NavPage::System => {
                            system::show(
                                ui,
                                &mut self.ctrl,
                                p,
                                &mut self.system_ui,
                                &mut open_onboarding,
                                &mut theme_changed,
                            );
                        }
                    }
                    ui.add_space(18.0);
                });
            });

        if open_onboarding {
            self.onboarding.step = 0;
            self.onboarding.open = true;
        }
        if theme_changed {
            self.apply_current_theme(ctx);
        }

        // Modals
        onboarding::show_modal(ctx, &mut self.ctrl, self.palette, &mut self.onboarding);
        self.draw_install_confirm_modal(ctx);

        // Efficient adaptive repaint rate: smooth 30 fps while recording/downloading/testing mic, ultra-idle 250 ms otherwise.
        let needs_fast_repaint = self.ctrl.state != RecordingState::Idle
            || self.ctrl.hud_confirm_until.is_some()
            || self.ctrl.mic_test_capture.is_some()
            || self.ctrl.calibrating_mic
            || self.ctrl.downloading_model_id.is_some()
            || self.ctrl.file_transcribe_busy
            || matches!(
                self.ctrl.update_state,
                UpdateState::Checking | UpdateState::Downloading { .. }
            );
        if needs_fast_repaint {
            ctx.request_repaint_after(Duration::from_millis(33));
        } else {
            ctx.request_repaint_after(Duration::from_millis(250));
        }
    }
}

impl Drop for VoiceTyperApp {
    fn drop(&mut self) {
        self.ctrl.stop_mic_test();
        let _ = self.ctrl.store.save();
    }
}

fn titlebar_icon_btn(
    ui: &mut egui::Ui,
    p: Palette,
    icon: IconKind,
    is_close: bool,
    tooltip: &str,
) -> egui::Response {
    let size = Vec2::new(38.0, 28.0);
    let (rect, resp) = ui.allocate_exact_size(size, Sense::click());
    if ui.is_rect_visible(rect) {
        let bg = if resp.is_pointer_button_down_on() {
            if is_close { p.danger_hover } else { p.bg_active }
        } else if resp.hovered() {
            if is_close { p.danger } else { p.bg_hover }
        } else {
            Color32::TRANSPARENT
        };
        let fg = if is_close && (resp.hovered() || resp.is_pointer_button_down_on()) {
            Color32::WHITE
        } else {
            p.text_secondary
        };
        if bg != Color32::TRANSPARENT {
            ui.painter().rect_filled(rect, Rounding::same(6.0), bg);
        }
        let icon_rect = egui::Rect::from_center_size(rect.center(), Vec2::splat(13.0));
        paint_icon(ui.painter(), icon_rect, icon, fg);
    }
    resp.on_hover_text(tooltip)
}

fn nav_button(
    ui: &mut egui::Ui,
    p: Palette,
    icon: IconKind,
    label: &str,
    active: bool,
) -> egui::Response {
    let size = Vec2::new(ui.available_width(), 36.0);
    let (rect, resp) = ui.allocate_exact_size(size, Sense::click());
    if ui.is_rect_visible(rect) {
        let bg = if active {
            p.accent_soft
        } else if resp.is_pointer_button_down_on() {
            p.bg_active
        } else if resp.hovered() {
            p.bg_hover
        } else {
            Color32::TRANSPARENT
        };
        let fg = if active { p.accent } else { p.text_secondary };
        let text_color = if active { p.text_primary } else { p.text_secondary };

        if bg != Color32::TRANSPARENT {
            ui.painter().rect_filled(rect, Rounding::same(8.0), bg);
        }
        if active {
            let bar = egui::Rect::from_min_size(
                egui::pos2(rect.left() + 2.0, rect.top() + 8.0),
                Vec2::new(3.0, rect.height() - 16.0),
            );
            ui.painter().rect_filled(bar, Rounding::same(2.0), p.accent);
        }

        let icon_rect = egui::Rect::from_center_size(
            egui::pos2(rect.left() + 22.0, rect.center().y),
            Vec2::splat(16.0),
        );
        paint_icon(ui.painter(), icon_rect, icon, fg);

        ui.painter().text(
            egui::pos2(rect.left() + 40.0, rect.center().y),
            Align2::LEFT_CENTER,
            label,
            egui::FontId::proportional(13.2),
            text_color,
        );
    }
    resp
}
