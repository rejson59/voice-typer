use crate::clipboard;
use crate::controller::{AppController, BannerKind};
use crate::icons::IconKind;
use crate::theme::Palette;
use crate::ui::widgets::{
    card_frame, danger_button, empty_state, secondary_button, section_heading, setting_row,
    subtle_divider, toggle_switch,
};
use chrono::{DateTime, Local};
use egui::{RichText, TextEdit, Ui};

#[derive(Default)]
pub struct HistoryUiState {
    pub search: String,
}

pub fn show(ui: &mut Ui, ctrl: &mut AppController, p: Palette, st: &mut HistoryUiState) {
    section_heading(
        ui,
        p,
        "Historia dyktowania",
        "Lokalna historia ostatnich wypowiedzi z opcją szyfrowania Windows DPAPI.",
    );

    let mut changed = false;

    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.horizontal(|ui| {
            ui.add(
                TextEdit::singleline(&mut st.search)
                    .desired_width(280.0)
                    .hint_text("Szukaj w historii…"),
            );
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if !ctrl.store.data.history.is_empty() {
                    if danger_button(ui, p, "Wyczyść historię").clicked() {
                        ctrl.store.data.history.clear();
                        changed = true;
                    }
                    if secondary_button(ui, p, "Eksportuj .txt").clicked() {
                        if let Some(path) = rfd::FileDialog::new()
                            .set_file_name("voicetyper-historia.txt")
                            .add_filter("Plik tekstowy", &["txt"])
                            .save_file()
                        {
                            let body = ctrl
                                .store
                                .data
                                .history
                                .iter()
                                .map(|h| h.text.as_str())
                                .collect::<Vec<_>>()
                                .join("\n\n");
                            match std::fs::write(&path, body) {
                                Ok(()) => ctrl.set_banner(
                                    format!("Zapisano historię do {}", path.display()),
                                    BannerKind::Success,
                                ),
                                Err(err) => ctrl.set_banner(
                                    format!("Błąd zapisu pliku: {err}"),
                                    BannerKind::Error,
                                ),
                            }
                        }
                    }
                }
            });
        });

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Zapisuj historię lokalnie",
            "Przechowuje ostatnie wypowiedzi w LocalAppData.",
            |ui| {
                if toggle_switch(ui, p, &mut ctrl.store.data.history_enabled).changed() {
                    changed = true;
                }
            },
        );
        subtle_divider(ui, p);
        setting_row(
            ui,
            p,
            "Szyfruj historię (Windows DPAPI)",
            "Zapisuje wpisy jako zaszyfrowany blok powiązany z Twoim kontem Windows.",
            |ui| {
                if toggle_switch(ui, p, &mut ctrl.store.data.encrypt_history).changed() {
                    changed = true;
                }
            },
        );
    });

    ui.add_space(12.0);

    let query = st.search.trim().to_lowercase();
    let filtered: Vec<(usize, String, i64, String)> = ctrl
        .store
        .data
        .history
        .iter()
        .enumerate()
        .filter(|(_, item)| query.is_empty() || item.text.to_lowercase().contains(&query))
        .map(|(i, item)| (i, item.text.clone(), item.timestamp, item.engine.clone()))
        .collect();

    if filtered.is_empty() {
        empty_state(
            ui,
            p,
            IconKind::History,
            if query.is_empty() {
                "Brak zapisanych wypowiedzi"
            } else {
                "Brak wyników wyszukiwania"
            },
            "Podyktuj pierwsze zdanie klawiszem F9 — pojawi się tutaj automatycznie.",
        );
    } else {
        let mut delete_idx: Option<usize> = None;
        for (idx, text, ts, engine) in filtered {
            card_frame(p).show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.horizontal(|ui| {
                    let dt_str = DateTime::from_timestamp(ts, 0)
                        .map(|u| u.with_timezone(&Local).format("%d.%m.%Y %H:%M").to_string())
                        .unwrap_or_default();
                    let meta = if engine.is_empty() {
                        dt_str
                    } else {
                        format!("{dt_str}  •  {engine}")
                    };
                    ui.label(RichText::new(meta).size(11.5).color(p.text_muted));
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        if secondary_button(ui, p, "Usuń").clicked() {
                            delete_idx = Some(idx);
                        }
                        if secondary_button(ui, p, "Kopiuj").clicked() {
                            let _ = clipboard::copy_text_to_clipboard(&text);
                            ctrl.set_banner("Skopiowano do schowka.", BannerKind::Success);
                        }
                    });
                });
                ui.add_space(6.0);
                ui.label(RichText::new(&text).size(13.2).color(p.text_primary));
            });
            ui.add_space(8.0);
        }

        if let Some(i) = delete_idx {
            if i < ctrl.store.data.history.len() {
                ctrl.store.data.history.remove(i);
                changed = true;
            }
        }
    }

    if changed {
        ctrl.save_config();
    }
}
