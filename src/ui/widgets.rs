use crate::icons::{paint_icon, IconKind};
use crate::theme::Palette;
use egui::{Align, Button, Color32, Frame, Layout, Margin, Rect, Response, RichText, Rounding, Sense, Stroke, Ui, Vec2};

pub fn card_frame(p: Palette) -> Frame {
    Frame::none()
        .fill(p.bg_surface)
        .stroke(Stroke::new(1.0_f32, p.border))
        .rounding(Rounding::same(10.0))
        .inner_margin(Margin::same(18.0))
}

pub fn section_heading(ui: &mut Ui, p: Palette, title: &str, subtitle: &str) {
    ui.label(
        RichText::new(title)
            .size(20.0)
            .strong()
            .color(p.text_primary),
    );
    if !subtitle.is_empty() {
        ui.add_space(2.0);
        ui.label(
            RichText::new(subtitle)
                .size(12.5)
                .color(p.text_secondary),
        );
    }
    ui.add_space(14.0);
}

pub fn card_title(ui: &mut Ui, p: Palette, title: &str) {
    ui.label(
        RichText::new(title)
            .size(14.0)
            .strong()
            .color(p.text_primary),
    );
    ui.add_space(6.0);
}

pub fn primary_button(ui: &mut Ui, p: Palette, label: &str) -> Response {
    let btn = Button::new(RichText::new(label).color(Color32::WHITE).size(13.0))
        .fill(p.accent)
        .stroke(Stroke::new(1.0_f32, p.accent))
        .rounding(Rounding::same(8.0))
        .min_size(Vec2::new(0.0, 32.0));
    ui.add(btn)
}

pub fn secondary_button(ui: &mut Ui, p: Palette, label: &str) -> Response {
    let btn = Button::new(RichText::new(label).color(p.text_primary).size(13.0))
        .fill(p.bg_surface_elevated)
        .stroke(Stroke::new(1.0_f32, p.border))
        .rounding(Rounding::same(8.0))
        .min_size(Vec2::new(0.0, 32.0));
    ui.add(btn)
}

pub fn danger_button(ui: &mut Ui, p: Palette, label: &str) -> Response {
    let btn = Button::new(RichText::new(label).color(Color32::WHITE).size(13.0))
        .fill(p.danger)
        .stroke(Stroke::new(1.0_f32, p.danger))
        .rounding(Rounding::same(8.0))
        .min_size(Vec2::new(0.0, 32.0));
    ui.add(btn)
}

/// Smoothly animated minimalist toggle switch.
pub fn toggle_switch(ui: &mut Ui, p: Palette, on: &mut bool) -> Response {
    let desired = Vec2::new(38.0, 21.0);
    let (rect, mut resp) = ui.allocate_exact_size(desired, Sense::click());
    if resp.clicked() {
        *on = !*on;
        resp.mark_changed();
    }
    if ui.is_rect_visible(rect) {
        let how_on = ui.ctx().animate_bool_with_time(resp.id, *on, 0.14);
        let bg = if *on {
            if resp.hovered() { p.accent_hover } else { p.accent }
        } else if resp.hovered() {
            p.bg_active
        } else {
            p.bg_hover
        };
        let border = if *on { p.accent } else { p.border_strong };
        let radius = rect.height() * 0.5;
        ui.painter().rect(rect, Rounding::same(radius), bg, Stroke::new(1.0_f32, border));
        let knob_r = radius - 3.0;
        let knob_x = egui::lerp((rect.left() + radius)..=(rect.right() - radius), how_on);
        let knob_color = if *on { Color32::WHITE } else { p.text_secondary };
        ui.painter()
            .circle_filled(egui::pos2(knob_x, rect.center().y), knob_r, knob_color);
    }
    resp
}

pub fn setting_row(
    ui: &mut Ui,
    p: Palette,
    title: &str,
    hint: &str,
    add_control: impl FnOnce(&mut Ui),
) {
    ui.horizontal(|ui| {
        ui.vertical(|ui| {
            ui.set_max_width((ui.available_width() - 210.0).max(180.0));
            ui.label(RichText::new(title).size(13.5).color(p.text_primary));
            if !hint.is_empty() {
                ui.label(RichText::new(hint).size(11.8).color(p.text_muted));
            }
        });
        ui.with_layout(Layout::right_to_left(Align::Center), add_control);
    });
}

pub fn subtle_divider(ui: &mut Ui, p: Palette) {
    ui.add_space(6.0);
    let (rect, _) = ui.allocate_exact_size(Vec2::new(ui.available_width(), 1.0), Sense::hover());
    ui.painter().rect_filled(rect, Rounding::ZERO, p.border);
    ui.add_space(6.0);
}

pub fn level_meter(ui: &mut Ui, p: Palette, level: f32, gate: f32) {
    let desired = Vec2::new(ui.available_width().max(120.0), 8.0);
    let (rect, _) = ui.allocate_exact_size(desired, Sense::hover());
    if ui.is_rect_visible(rect) {
        let painter = ui.painter();
        painter.rect_filled(rect, Rounding::same(4.0), p.bg_hover);
        let clamped = level.clamp(0.0, 1.0);
        if clamped > 0.005 {
            let fill_rect = Rect::from_min_max(
                rect.min,
                egui::pos2(rect.left() + rect.width() * clamped, rect.bottom()),
            );
            let fill_color = if clamped > 0.88 {
                p.danger
            } else if clamped > 0.05 {
                p.accent
            } else {
                p.text_muted
            };
            painter.rect_filled(fill_rect, Rounding::same(4.0), fill_color);
        }
        // Subtle noise gate marker
        let gate_x = rect.left() + rect.width() * (gate * 4.5).clamp(0.02, 0.95);
        painter.line_segment(
            [egui::pos2(gate_x, rect.top() - 1.0), egui::pos2(gate_x, rect.bottom() + 1.0)],
            Stroke::new(1.5_f32, p.text_secondary),
        );
    }
}

pub fn empty_state(ui: &mut Ui, p: Palette, icon: IconKind, title: &str, subtitle: &str) {
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.add_space(18.0);
        ui.vertical_centered(|ui| {
            let (icon_rect, _) = ui.allocate_exact_size(Vec2::splat(28.0), Sense::hover());
            paint_icon(ui.painter(), icon_rect, icon, p.text_muted);
            ui.add_space(8.0);
            ui.label(RichText::new(title).size(14.5).strong().color(p.text_primary));
            ui.add_space(4.0);
            ui.label(RichText::new(subtitle).size(12.5).color(p.text_muted));
        });
        ui.add_space(18.0);
    });
}
