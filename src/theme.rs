use crate::config::ThemeMode;
use crate::win_integration;
use egui::{Color32, Rounding, Stroke, Style, Visuals};

#[derive(Debug, Clone, Copy)]
pub struct Palette {
    pub is_dark: bool,
    pub bg_window: Color32,
    pub bg_sidebar: Color32,
    pub bg_surface: Color32,
    pub bg_surface_elevated: Color32,
    pub bg_hover: Color32,
    pub bg_active: Color32,
    pub border: Color32,
    pub border_strong: Color32,
    pub text_primary: Color32,
    pub text_secondary: Color32,
    pub text_muted: Color32,
    pub accent: Color32,
    pub accent_hover: Color32,
    pub accent_soft: Color32,
    pub success: Color32,
    pub warning: Color32,
    pub danger: Color32,
    pub danger_hover: Color32,
}

pub const DARK_PALETTE: Palette = Palette {
    is_dark: true,
    bg_window: Color32::from_rgb(17, 19, 22),          // #111316
    bg_sidebar: Color32::from_rgb(20, 23, 27),         // #14171B
    bg_surface: Color32::from_rgb(24, 28, 33),         // #181C21
    bg_surface_elevated: Color32::from_rgb(30, 35, 42), // #1E232A
    bg_hover: Color32::from_rgb(35, 41, 49),           // #232931
    bg_active: Color32::from_rgb(43, 50, 61),          // #2B323D
    border: Color32::from_rgb(38, 43, 51),             // #262B33
    border_strong: Color32::from_rgb(56, 64, 77),      // #38404D
    text_primary: Color32::from_rgb(241, 243, 246),    // #F1F3F6
    text_secondary: Color32::from_rgb(168, 177, 190),  // #A8B1BE
    text_muted: Color32::from_rgb(118, 127, 141),      // #767F8D
    accent: Color32::from_rgb(79, 134, 232),           // #4F86E8
    accent_hover: Color32::from_rgb(97, 148, 238),     // #6194EE
    accent_soft: Color32::from_rgb(29, 44, 68),        // #1D2C44
    success: Color32::from_rgb(75, 168, 126),          // #4BA87E
    warning: Color32::from_rgb(217, 161, 69),          // #D9A145
    danger: Color32::from_rgb(214, 92, 92),            // #D65C5C
    danger_hover: Color32::from_rgb(196, 68, 68),      // #C44444
};

pub const LIGHT_PALETTE: Palette = Palette {
    is_dark: false,
    bg_window: Color32::from_rgb(246, 247, 249),        // #F6F7F9
    bg_sidebar: Color32::from_rgb(239, 241, 245),       // #EFF1F5
    bg_surface: Color32::from_rgb(255, 255, 255),       // #FFFFFF
    bg_surface_elevated: Color32::from_rgb(249, 250, 252), // #F9FAFC
    bg_hover: Color32::from_rgb(233, 237, 243),         // #E9EDF3
    bg_active: Color32::from_rgb(223, 229, 238),        // #DFE5EE
    border: Color32::from_rgb(226, 230, 236),           // #E2E6EC
    border_strong: Color32::from_rgb(197, 204, 214),    // #C5CCD6
    text_primary: Color32::from_rgb(20, 24, 31),        // #14181F
    text_secondary: Color32::from_rgb(79, 88, 102),     // #4F5866
    text_muted: Color32::from_rgb(122, 132, 147),       // #7A8493
    accent: Color32::from_rgb(45, 102, 204),            // #2D66CC
    accent_hover: Color32::from_rgb(35, 86, 180),       // #2356B4
    accent_soft: Color32::from_rgb(232, 240, 253),      // #E8F0FD
    success: Color32::from_rgb(41, 132, 89),            // #298459
    warning: Color32::from_rgb(184, 121, 25),           // #B87919
    danger: Color32::from_rgb(198, 63, 63),             // #C63F3F
    danger_hover: Color32::from_rgb(176, 46, 46),       // #B02E2E
};

pub fn resolve_palette(mode: ThemeMode) -> Palette {
    match mode {
        ThemeMode::Dark => DARK_PALETTE,
        ThemeMode::Light => LIGHT_PALETTE,
        ThemeMode::System => {
            if win_integration::system_prefers_dark_mode() {
                DARK_PALETTE
            } else {
                LIGHT_PALETTE
            }
        }
    }
}

pub fn apply_egui_theme(ctx: &egui::Context, p: Palette) {
    let mut visuals = if p.is_dark {
        Visuals::dark()
    } else {
        Visuals::light()
    };

    visuals.window_fill = p.bg_surface;
    visuals.panel_fill = p.bg_window;
    visuals.faint_bg_color = p.bg_surface_elevated;
    visuals.extreme_bg_color = p.bg_window;
    visuals.override_text_color = Some(p.text_primary);
    visuals.hyperlink_color = p.accent;
    visuals.warn_fg_color = p.warning;
    visuals.error_fg_color = p.danger;
    visuals.selection.bg_fill = p.accent_soft;
    visuals.selection.stroke = Stroke::new(1.0_f32, p.accent);
    visuals.window_rounding = Rounding::same(10.0);
    visuals.window_stroke = Stroke::new(1.0_f32, p.border);
    visuals.window_shadow = egui::epaint::Shadow::NONE;
    visuals.popup_shadow = egui::epaint::Shadow {
        offset: egui::vec2(0.0, 4.0),
        blur: 12.0,
        spread: 0.0,
        color: Color32::from_black_alpha(if p.is_dark { 90 } else { 24 }),
    };

    // Crisp minimalist widget states: noninteractive / inactive / hovered / active
    visuals.widgets.noninteractive.bg_fill = p.bg_surface;
    visuals.widgets.noninteractive.weak_bg_fill = p.bg_surface;
    visuals.widgets.noninteractive.bg_stroke = Stroke::new(1.0_f32, p.border);
    visuals.widgets.noninteractive.fg_stroke = Stroke::new(1.0_f32, p.text_secondary);
    visuals.widgets.noninteractive.rounding = Rounding::same(8.0);

    visuals.widgets.inactive.bg_fill = p.bg_surface_elevated;
    visuals.widgets.inactive.weak_bg_fill = p.bg_surface_elevated;
    visuals.widgets.inactive.bg_stroke = Stroke::new(1.0_f32, p.border);
    visuals.widgets.inactive.fg_stroke = Stroke::new(1.0_f32, p.text_primary);
    visuals.widgets.inactive.rounding = Rounding::same(8.0);

    visuals.widgets.hovered.bg_fill = p.bg_hover;
    visuals.widgets.hovered.weak_bg_fill = p.bg_hover;
    visuals.widgets.hovered.bg_stroke = Stroke::new(1.0_f32, p.border_strong);
    visuals.widgets.hovered.fg_stroke = Stroke::new(1.0_f32, p.text_primary);
    visuals.widgets.hovered.rounding = Rounding::same(8.0);
    visuals.widgets.hovered.expansion = 0.0;

    visuals.widgets.active.bg_fill = p.bg_active;
    visuals.widgets.active.weak_bg_fill = p.bg_active;
    visuals.widgets.active.bg_stroke = Stroke::new(1.0_f32, p.accent);
    visuals.widgets.active.fg_stroke = Stroke::new(1.0_f32, p.text_primary);
    visuals.widgets.active.rounding = Rounding::same(8.0);
    visuals.widgets.active.expansion = 0.0;

    visuals.widgets.open.bg_fill = p.bg_hover;
    visuals.widgets.open.weak_bg_fill = p.bg_hover;
    visuals.widgets.open.bg_stroke = Stroke::new(1.0_f32, p.accent);
    visuals.widgets.open.fg_stroke = Stroke::new(1.0_f32, p.text_primary);
    visuals.widgets.open.rounding = Rounding::same(8.0);

    let mut style = Style {
        visuals,
        animation_time: 0.14,
        ..Style::default()
    };
    style.spacing.item_spacing = egui::vec2(10.0, 10.0);
    style.spacing.button_padding = egui::vec2(14.0, 7.0);
    style.spacing.window_margin = egui::Margin::same(16.0);
    style.spacing.interact_size = egui::vec2(40.0, 30.0);
    style.spacing.slider_width = 180.0;
    style.spacing.combo_width = 220.0;

    ctx.set_style(style);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dark_and_light_palettes_have_distinct_high_contrast_tokens() {
        assert!(DARK_PALETTE.is_dark);
        assert!(!LIGHT_PALETTE.is_dark);
        assert_ne!(DARK_PALETTE.bg_window, LIGHT_PALETTE.bg_window);
        assert_ne!(DARK_PALETTE.text_primary, DARK_PALETTE.bg_window);
        assert_ne!(LIGHT_PALETTE.text_primary, LIGHT_PALETTE.bg_window);
    }
}
