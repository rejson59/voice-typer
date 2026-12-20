use crate::controller::{AppController, BannerKind};
use crate::icons::IconKind;
use crate::snippets::sample_snippets;
use crate::theme::Palette;
use crate::ui::widgets::{
    card_frame, card_title, empty_state, primary_button, secondary_button, section_heading,
};
use egui::{RichText, TextEdit, Ui};

#[derive(Default)]
pub struct DictionaryUiState {
    pub show_snippets: bool,
    pub dict_from: String,
    pub dict_to: String,
    pub snippet_trigger: String,
    pub snippet_body: String,
}

pub fn show(ui: &mut Ui, ctrl: &mut AppController, p: Palette, st: &mut DictionaryUiState) {
    section_heading(
        ui,
        p,
        "Słownik i szablony głosowe",
        "Ucz aplikację nazw własnych oraz wywołuj wieloliniowe szablony jednym hasłem głosowym.",
    );

    ui.horizontal(|ui| {
        if ui
            .selectable_label(!st.show_snippets, "Zamiany w słowniku")
            .clicked()
        {
            st.show_snippets = false;
        }
        if ui
            .selectable_label(st.show_snippets, "Szablony głosowe (Snippets)")
            .clicked()
        {
            st.show_snippets = true;
        }
    });
    ui.add_space(12.0);

    if !st.show_snippets {
        show_replacements(ui, ctrl, p, st);
    } else {
        show_snippets(ui, ctrl, p, st);
    }
}

fn show_replacements(ui: &mut Ui, ctrl: &mut AppController, p: Palette, st: &mut DictionaryUiState) {
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        card_title(ui, p, "Dodaj regułę zamiany");
        ui.horizontal(|ui| {
            ui.add(
                TextEdit::singleline(&mut st.dict_from)
                    .desired_width(200.0)
                    .hint_text("Rozpoznane słowo (np. rast)"),
            );
            ui.label(RichText::new("->").color(p.text_muted));
            ui.add(
                TextEdit::singleline(&mut st.dict_to)
                    .desired_width(220.0)
                    .hint_text("Docelowa pisownia (np. Rust)"),
            );
            if primary_button(ui, p, "Dodaj").clicked() {
                let from = st.dict_from.trim();
                let to = st.dict_to.trim();
                if !from.is_empty() && !to.is_empty() {
                    ctrl.store
                        .data
                        .replacements
                        .insert(from.to_string(), to.to_string());
                    ctrl.save_config();
                    st.dict_from.clear();
                    st.dict_to.clear();
                }
            }
        });
    });

    ui.add_space(12.0);

    if ctrl.store.data.replacements.is_empty() {
        empty_state(
            ui,
            p,
            IconKind::Book,
            "Brak własnych reguł słownika",
            "Dodaj nazwy firm, nazwiska lub terminy techniczne, które mają być zawsze zapisywane dokładnie.",
        );
        return;
    }

    let mut to_remove: Option<String> = None;
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        for (src, dst) in &ctrl.store.data.replacements {
            ui.horizontal(|ui| {
                ui.label(RichText::new(src).color(p.text_secondary));
                ui.label(RichText::new("->").color(p.text_muted));
                ui.label(RichText::new(dst).strong().color(p.text_primary));
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if secondary_button(ui, p, "Usuń").clicked() {
                        to_remove = Some(src.clone());
                    }
                });
            });
            ui.add_space(4.0);
        }
    });

    if let Some(key) = to_remove {
        ctrl.store.data.replacements.remove(&key);
        ctrl.save_config();
    }
}

fn show_snippets(ui: &mut Ui, ctrl: &mut AppController, p: Palette, st: &mut DictionaryUiState) {
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.horizontal(|ui| {
            card_title(ui, p, "Nowy szablon głosowy");
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if secondary_button(ui, p, "Dodaj przykłady").clicked() {
                    for (k, v) in sample_snippets() {
                        ctrl.store.data.snippets.entry(k).or_insert(v);
                    }
                    ctrl.save_config();
                    ctrl.set_banner("Dodano przykładowe szablony głosowe.", BannerKind::Success);
                }
            });
        });

        ui.label(
            RichText::new("Zmienne dynamiczne: {data}, {data_pl}, {godzina}, {rok}, {schowek}")
                .size(12.0)
                .color(p.text_muted),
        );
        ui.add_space(8.0);
        ui.horizontal(|ui| {
            ui.add(
                TextEdit::singleline(&mut st.snippet_trigger)
                    .desired_width(260.0)
                    .hint_text("Hasło głosowe, np. podpis formalny"),
            );
            if primary_button(ui, p, "Zapisz szablon").clicked() {
                let trig = st.snippet_trigger.trim();
                let body = st.snippet_body.trim();
                if !trig.is_empty() && !body.is_empty() {
                    ctrl.store
                        .data
                        .snippets
                        .insert(trig.to_string(), st.snippet_body.clone());
                    ctrl.save_config();
                    st.snippet_trigger.clear();
                    st.snippet_body.clear();
                }
            }
        });
        ui.add_space(6.0);
        ui.add(
            TextEdit::multiline(&mut st.snippet_body)
                .desired_rows(3)
                .desired_width(f32::INFINITY)
                .hint_text("Treść szablonu (może zawierać wiele wierszy i zmienne)…"),
        );
    });

    ui.add_space(12.0);

    if ctrl.store.data.snippets.is_empty() {
        empty_state(
            ui,
            p,
            IconKind::Book,
            "Brak szablonów głosowych",
            "Powiedz np. „podpis formalny” lub „notatka ze spotkania”, aby wstawić gotowy wieloliniowy tekst.",
        );
        return;
    }

    let mut to_remove: Option<String> = None;
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        for (trigger, body) in &ctrl.store.data.snippets {
            ui.horizontal(|ui| {
                ui.vertical(|ui| {
                    ui.set_max_width((ui.available_width() - 90.0).max(160.0));
                    ui.label(RichText::new(trigger).strong().color(p.accent));
                    ui.label(
                        RichText::new(body.replace('\n', " ↵ "))
                            .size(12.0)
                            .color(p.text_secondary),
                    );
                });
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if secondary_button(ui, p, "Usuń").clicked() {
                        to_remove = Some(trigger.clone());
                    }
                });
            });
            ui.add_space(6.0);
        }
    });

    if let Some(key) = to_remove {
        ctrl.store.data.snippets.remove(&key);
        ctrl.save_config();
    }
}
