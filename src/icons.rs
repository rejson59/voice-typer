use egui::{Color32, Pos2, Rect, Rounding, Stroke, Vec2};

#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IconKind {
    Mic,
    Sparkles,
    Book,
    History,
    FileAudio,
    Sliders,
    Sun,
    Moon,
    Minimize,
    Maximize,
    Restore,
    Close,
    Download,
    Refresh,
    Folder,
    Check,
    Copy,
    Trash,
    Plus,
    Alert,
}

/// Paint a crisp, DPI-independent minimalist vector icon inside `rect`.
pub fn paint_icon(painter: &egui::Painter, rect: Rect, kind: IconKind, color: Color32) {
    let s = rect.width().min(rect.height());
    let c = rect.center();
    let sw = (s * 0.105).clamp(1.2, 2.0);
    let stroke = Stroke::new(sw, color);
    let p = |dx: f32, dy: f32| Pos2::new(c.x + dx * s, c.y + dy * s);

    match kind {
        IconKind::Mic => {
            let cap = Rect::from_center_size(p(0.0, -0.14), Vec2::new(s * 0.30, s * 0.46));
            painter.rect_stroke(cap, Rounding::same(s * 0.15), stroke);
            // U cradle
            let pts = [
                p(-0.27, -0.05),
                p(-0.25, 0.12),
                p(-0.14, 0.22),
                p(0.0, 0.25),
                p(0.14, 0.22),
                p(0.25, 0.12),
                p(0.27, -0.05),
            ];
            painter.add(egui::Shape::line(pts.to_vec(), stroke));
            painter.line_segment([p(0.0, 0.25), p(0.0, 0.42)], stroke);
            painter.line_segment([p(-0.16, 0.42), p(0.16, 0.42)], stroke);
        }
        IconKind::Sparkles => {
            // Minimalist geometric four-point star + secondary dot
            let star = [
                p(0.0, -0.40),
                p(0.10, -0.10),
                p(0.40, 0.0),
                p(0.10, 0.10),
                p(0.0, 0.40),
                p(-0.10, 0.10),
                p(-0.40, 0.0),
                p(-0.10, -0.10),
                p(0.0, -0.40),
            ];
            painter.add(egui::Shape::line(star.to_vec(), stroke));
            painter.circle_filled(p(0.32, -0.32), s * 0.07, color);
        }
        IconKind::Book => {
            let r = Rect::from_center_size(c, Vec2::new(s * 0.68, s * 0.76));
            painter.rect_stroke(r, Rounding::same(s * 0.10), stroke);
            painter.line_segment([p(-0.18, -0.38), p(-0.18, 0.38)], stroke);
            painter.line_segment([p(-0.04, -0.14), p(0.20, -0.14)], stroke);
            painter.line_segment([p(-0.04, 0.06), p(0.16, 0.06)], stroke);
        }
        IconKind::History => {
            painter.circle_stroke(c, s * 0.36, stroke);
            painter.line_segment([c, p(0.0, -0.20)], stroke);
            painter.line_segment([c, p(0.17, 0.08)], stroke);
        }
        IconKind::FileAudio => {
            let pts = [
                p(-0.28, -0.38),
                p(0.10, -0.38),
                p(0.28, -0.20),
                p(0.28, 0.38),
                p(-0.28, 0.38),
                p(-0.28, -0.38),
            ];
            painter.add(egui::Shape::line(pts.to_vec(), stroke));
            painter.line_segment([p(-0.12, 0.06), p(-0.12, 0.22)], stroke);
            painter.line_segment([p(0.0, -0.04), p(0.0, 0.24)], stroke);
            painter.line_segment([p(0.12, 0.04), p(0.12, 0.20)], stroke);
        }
        IconKind::Sliders => {
            for (y, knob_x) in [(-0.24, -0.10), (0.0, 0.14), (0.24, -0.04)] {
                painter.line_segment([p(-0.36, y), p(0.36, y)], stroke);
                painter.circle_filled(p(knob_x, y), s * 0.085, color);
            }
        }
        IconKind::Sun => {
            painter.circle_stroke(c, s * 0.19, stroke);
            for i in 0..8 {
                let a = (i as f32) * std::f32::consts::FRAC_PI_4;
                let (sin, cos) = a.sin_cos();
                painter.line_segment([p(cos * 0.29, sin * 0.29), p(cos * 0.40, sin * 0.40)], stroke);
            }
        }
        IconKind::Moon => {
            painter.circle_stroke(c, s * 0.31, stroke);
            painter.line_segment([p(0.04, -0.26), p(-0.08, 0.0)], stroke);
            painter.line_segment([p(-0.08, 0.0), p(0.10, 0.24)], stroke);
        }
        IconKind::Minimize => {
            painter.line_segment([p(-0.30, 0.06), p(0.30, 0.06)], stroke);
        }
        IconKind::Maximize => {
            let r = Rect::from_center_size(c, Vec2::splat(s * 0.56));
            painter.rect_stroke(r, Rounding::same(s * 0.06), stroke);
        }
        IconKind::Restore => {
            let front = Rect::from_center_size(p(-0.06, 0.06), Vec2::splat(s * 0.46));
            painter.rect_stroke(front, Rounding::same(s * 0.05), stroke);
            painter.line_segment([p(-0.14, -0.26), p(0.26, -0.26)], stroke);
            painter.line_segment([p(0.26, -0.26), p(0.26, 0.14)], stroke);
        }
        IconKind::Close => {
            painter.line_segment([p(-0.26, -0.26), p(0.26, 0.26)], stroke);
            painter.line_segment([p(0.26, -0.26), p(-0.26, 0.26)], stroke);
        }
        IconKind::Download => {
            painter.line_segment([p(0.0, -0.34), p(0.0, 0.16)], stroke);
            painter.line_segment([p(-0.18, 0.0), p(0.0, 0.18)], stroke);
            painter.line_segment([p(0.18, 0.0), p(0.0, 0.18)], stroke);
            painter.line_segment([p(-0.30, 0.34), p(0.30, 0.34)], stroke);
        }
        IconKind::Refresh => {
            painter.circle_stroke(c, s * 0.30, stroke);
            painter.line_segment([p(0.18, -0.28), p(0.34, -0.14)], stroke);
            painter.line_segment([p(0.34, -0.14), p(0.16, -0.06)], stroke);
        }
        IconKind::Folder => {
            let pts = [
                p(-0.36, -0.24),
                p(-0.08, -0.24),
                p(0.0, -0.14),
                p(0.36, -0.14),
                p(0.36, 0.28),
                p(-0.36, 0.28),
                p(-0.36, -0.24),
            ];
            painter.add(egui::Shape::line(pts.to_vec(), stroke));
        }
        IconKind::Check => {
            painter.line_segment([p(-0.28, 0.02), p(-0.06, 0.24)], stroke);
            painter.line_segment([p(-0.06, 0.24), p(0.30, -0.22)], stroke);
        }
        IconKind::Copy => {
            let back = Rect::from_center_size(p(0.08, -0.08), Vec2::new(s * 0.44, s * 0.52));
            let front = Rect::from_center_size(p(-0.08, 0.08), Vec2::new(s * 0.44, s * 0.52));
            painter.rect_stroke(back, Rounding::same(s * 0.06), stroke);
            painter.rect_stroke(front, Rounding::same(s * 0.06), stroke);
        }
        IconKind::Trash => {
            painter.line_segment([p(-0.30, -0.22), p(0.30, -0.22)], stroke);
            painter.line_segment([p(-0.12, -0.34), p(0.12, -0.34)], stroke);
            let body = Rect::from_min_max(p(-0.22, -0.22), p(0.22, 0.34));
            painter.rect_stroke(body, Rounding::same(s * 0.05), stroke);
        }
        IconKind::Plus => {
            painter.line_segment([p(-0.28, 0.0), p(0.28, 0.0)], stroke);
            painter.line_segment([p(0.0, -0.28), p(0.0, 0.28)], stroke);
        }
        IconKind::Alert => {
            painter.circle_stroke(c, s * 0.35, stroke);
            painter.line_segment([p(0.0, -0.18), p(0.0, 0.08)], stroke);
            painter.circle_filled(p(0.0, 0.21), s * 0.05, color);
        }
    }
}
