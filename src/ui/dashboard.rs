use crate::config::{AutocorrectMode, DictationMode, FormatMode};
use crate::controller::{AppController, RecordingState};
use crate::hud;
use crate::stt;
use crate::theme::Palette;
use crate::ui::widgets::{
    card_frame, card_title, level_meter, primary_button, secondary_button, section_heading,
    setting_row, subtle_divider, toggle_switch,
};
use egui::{RichText, Slider, TextEdit, Ui};

#[derive(Default)]
pub struct DashboardUiState {
    pub ignore_word: String,
}

pub fn show(
    ui: &mut Ui,
    ctrl: &mut AppController,
    p: Palette,
    sandbox_text: &mut String,
    st: &mut DashboardUiState,
) {
    section_heading(
        ui,
        p,
        "Dyktowanie",
        "Naciśnij globalny skrót w dowolnej aplikacji Windows, aby zamienić głos na tekst.",
    );

    // Status & quick action card
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.horizontal(|ui| {
            let (status_label, status_color) = match ctrl.state {
                RecordingState::Idle => ("Gotowy do dyktowania".to_string(), p.success),
                RecordingState::Listening => {
                    let elapsed = hud::format_elapsed_mmss(ctrl.recording_elapsed_secs());
                    let label = if ctrl.live_words > 0 {
                        format!("Nagrywanie głosu…  {elapsed} · {} sł. wpisane na żywo", ctrl.live_words)
                    } else if ctrl.store.data.live_dictation {
                        format!("Nagrywanie głosu…  {elapsed} · tryb na żywo aktywny")
                    } else {
                        format!("Nagrywanie głosu…  {elapsed}")
                    };
                    (label, p.danger)
                }
                RecordingState::ListeningAiEdit => (
                    format!(
                        "Nagrywanie edycji AI…  {}",
                        hud::format_elapsed_mmss(ctrl.recording_elapsed_secs())
                    ),
                    p.accent,
                ),
                RecordingState::Transcribing => ("Rozpoznawanie mowy…".to_string(), p.accent),
            };

            let (dot_rect, _) = ui.allocate_exact_size(egui::vec2(10.0, 10.0), egui::Sense::hover());
            ui.painter()
                .circle_filled(dot_rect.center(), 4.5, status_color);
            ui.label(RichText::new(status_label).size(14.5).strong().color(p.text_primary));

            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                let is_busy = ctrl.state == RecordingState::Transcribing;
                let btn_text = match ctrl.state {
                    RecordingState::Idle => {
                        format!("Dyktuj teraz ({})", ctrl.store.data.hotkey.to_uppercase())
                    }
                    RecordingState::Listening | RecordingState::ListeningAiEdit => {
                        "Zatrzymaj nagrywanie".to_string()
                    }
                    RecordingState::Transcribing => "Przetwarzanie…".to_string(),
                };
                if ui
                    .add_enabled_ui(!is_busy, |ui| primary_button(ui, p, &btn_text))
                    .inner
                    .clicked()
                {
                    ctrl.toggle_dictation_manual();
                }
            });
        });

        ui.add_space(10.0);
        let engine_desc = if ctrl.store.data.stt_engine == "local_whisper" {
            let installed = stt::is_local_model_installed(&ctrl.store.data.local_model);
            let spec = stt::find_model_spec(&ctrl.store.data.local_model);
            if installed {
                format!("Silnik offline: {} (gotowy w pamięci lokalnej)", spec.display_name)
            } else {
                format!(
                    "Silnik offline: {} — model wymaga pobrania w zakładce Mowa i AI",
                    spec.display_name
                )
            }
        } else {
            format!("Aktywny silnik STT: {}", stt::stt_engine_short_label(&ctrl.store.data.stt_engine))
        };
        ui.label(RichText::new(engine_desc).size(12.5).color(p.text_secondary));

        ui.add_space(10.0);
        level_meter(ui, p, ctrl.live_mic_level(), ctrl.store.data.noise_gate);
    });

    ui.add_space(14.0);

    // Quick settings card
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        card_title(ui, p, "Konfiguracja bieżącej sesji");

        let mut changed = false;

        setting_row(
            ui,
            p,
            "Język rozpoznawania",
            "Język mówiony używany przez silnik transkrypcji.",
            |ui| {
                for (code, label) in [("auto", "Auto"), ("en", "Angielski"), ("pl", "Polski")] {
                    let selected = ctrl.store.data.language == code;
                    if ui.selectable_label(selected, label).clicked() && !selected {
                        ctrl.store.data.language = code.to_string();
                        changed = true;
                    }
                }
            },
        );

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Tryb skrótu dyktowania",
            "Przytrzymaj (Push-to-Talk) lub kliknij raz, aby włączyć/wyłączyć.",
            |ui| {
                let is_toggle = ctrl.store.data.mode == DictationMode::Toggle;
                if ui.selectable_label(is_toggle, "Przełącznik").clicked() && !is_toggle {
                    ctrl.store.data.mode = DictationMode::Toggle;
                    changed = true;
                }
                if ui.selectable_label(!is_toggle, "Przytrzymaj (PTT)").clicked() && is_toggle {
                    ctrl.store.data.mode = DictationMode::PushToTalk;
                    changed = true;
                }
            },
        );

        if ctrl.store.data.mode == DictationMode::Toggle {
            subtle_divider(ui, p);
            setting_row(
                ui,
                p,
                "Auto-stop po ciszy (VAD)",
                "W trybie Przełącznik automatycznie kończy nagrywanie po przerwie w mowie.",
                |ui| {
                    if ctrl.store.data.auto_stop_silence {
                        let resp = ui.add(
                            Slider::new(&mut ctrl.store.data.auto_stop_seconds, 1.0..=4.0)
                                .step_by(0.2)
                                .suffix(" s"),
                        );
                        if resp.changed() {
                            changed = true;
                        }
                    }
                    if toggle_switch(ui, p, &mut ctrl.store.data.auto_stop_silence).changed() {
                        changed = true;
                    }
                },
            );
        }

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Wklejanie na żywo (Live)",
            "Rozpoznaje i wpisuje gotowe zdania w trakcie mówienia (przy naturalnych pauzach) bez przerywania nagrania.",
            |ui| {
                if ctrl.store.data.live_dictation {
                    let resp = ui.add(
                        Slider::new(&mut ctrl.store.data.live_pause_seconds, 0.4..=2.0)
                            .step_by(0.1)
                            .suffix(" s"),
                    );
                    if resp.changed() {
                        changed = true;
                    }
                }
                if toggle_switch(ui, p, &mut ctrl.store.data.live_dictation).changed() {
                    changed = true;
                }
            },
        );

        if ctrl.store.data.live_dictation {
            setting_row(
                ui,
                p,
                "Podgląd tekstu w HUD",
                "Rosnące zdanie jest rozpoznawane na bieżąco i pokazywane w pasku — tylko podgląd, „prawdziwy” tekst trafia do dokumentu po pauzie. Wymaga lokalnego Whispera (używany jest najlżejszy pobrany model, 2 wątki).",
                |ui| {
                    if toggle_switch(ui, p, &mut ctrl.store.data.live_partial_preview).changed() {
                        changed = true;
                    }
                },
            );
            subtle_divider(ui, p);
        }

        setting_row(
            ui,
            p,
            "Formatowanie wyniku",
            "Zwykły tekst, lista punktowana lub tryb kodu.",
            |ui| {
                for (mode, label) in [
                    (FormatMode::Code, "Kod"),
                    (FormatMode::Bullets, "Lista"),
                    (FormatMode::Plain, "Tekst"),
                ] {
                    let sel = ctrl.store.data.format_mode == mode;
                    if ui.selectable_label(sel, label).clicked() && !sel {
                        ctrl.store.data.format_mode = mode;
                        changed = true;
                    }
                }
            },
        );

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Mikrofon i kalibracja",
            "Wybierz urządzenie wejściowe, sprawdź poziom sygnału lub skalibruj szum tła.",
            |ui| {
                if ui
                    .add_enabled_ui(!ctrl.calibrating_mic, |ui| {
                        secondary_button(
                            ui,
                            p,
                            if ctrl.calibrating_mic {
                                "Kalibracja…"
                            } else {
                                "Kalibruj ciszę (2s)"
                            },
                        )
                    })
                    .inner
                    .clicked()
                {
                    ctrl.start_mic_calibration();
                }

                let testing = ctrl.mic_test_capture.is_some();
                if secondary_button(ui, p, if testing { "Zatrzymaj test" } else { "Testuj mikrofon" })
                    .clicked()
                {
                    ctrl.toggle_mic_test();
                }

                let current_mic = ctrl
                    .store
                    .data
                    .microphone
                    .clone()
                    .unwrap_or_else(|| "Domyślny (systemowy)".to_string());
                egui::ComboBox::from_id_salt("dashboard_mic_combo")
                    .selected_text(current_mic)
                    .width(210.0)
                    .show_ui(ui, |ui| {
                        if ui
                            .selectable_label(ctrl.store.data.microphone.is_none(), "Domyślny (systemowy)")
                            .clicked()
                        {
                            ctrl.store.data.microphone = None;
                            changed = true;
                        }
                        for mic in ctrl.microphones.clone() {
                            let sel = ctrl.store.data.microphone.as_deref() == Some(mic.as_str());
                            if ui.selectable_label(sel, &mic).clicked() {
                                ctrl.store.data.microphone = Some(mic);
                                changed = true;
                            }
                        }
                    });
            },
        );

        if changed {
            ctrl.save_config();
        }
    });

    ui.add_space(14.0);

    // System-wide typing autocorrect
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        card_title(ui, p, "Autokorekta pisania w każdej aplikacji");
        ui.label(
            RichText::new(
                "Działa jak autokorekta w klawiaturze telefonu: VoiceTyper obserwuje pisane słowa \
                 i po spacji sam dodaje brakujące ogonki („slowo” → „słowo”) oraz poprawia \
                 przestawione litery („neiodpowiedniej” → „nieodpowiedniej”).",
            )
            .size(12.4)
            .color(p.text_secondary),
        );
        ui.add_space(8.0);

        let current = ctrl.store.data.autocorrect_mode;
        ui.horizontal_wrapped(|ui| {
            for mode in [
                AutocorrectMode::Off,
                AutocorrectMode::Diacritics,
                AutocorrectMode::Standard,
                AutocorrectMode::Smart,
            ] {
                let selected = current == mode;
                if ui.selectable_label(selected, mode.label()).clicked() && !selected {
                    ctrl.store.data.autocorrect_mode = mode;
                    ctrl.save_config();
                }
            }
        });
        ui.add_space(4.0);
        ui.label(
            RichText::new(current.description())
                .size(12.0)
                .color(p.text_muted),
        );

        if current != AutocorrectMode::Off {
            ui.add_space(10.0);
            ui.label(
                RichText::new("Nie poprawiaj tych słów (np. nazwiska, nazwy firm):")
                    .size(12.2)
                    .strong()
                    .color(p.text_primary),
            );
            ui.add_space(4.0);

            let mut to_remove: Option<String> = None;
            if ctrl.store.data.autocorrect_ignore.is_empty() {
                ui.label(
                    RichText::new("Lista jest pusta — wszystkie słowa spoza słownika są poprawiane.")
                        .size(11.8)
                        .color(p.text_muted),
                );
            } else {
                ui.horizontal_wrapped(|ui| {
                    for word in ctrl.store.data.autocorrect_ignore.clone() {
                        if ui
                            .add(
                                egui::Button::new(
                                    RichText::new(format!("{word}  ✕")).size(12.0).color(p.text_secondary),
                                )
                                .fill(p.bg_surface_elevated)
                                .stroke(egui::Stroke::new(1.0_f32, p.border))
                                .rounding(egui::Rounding::same(10.0))
                                .min_size(egui::vec2(0.0, 22.0)),
                            )
                            .on_hover_text("Kliknij, aby przestać ignorować to słowo")
                            .clicked()
                        {
                            to_remove = Some(word.clone());
                        }
                    }
                });
            }

            ui.add_space(6.0);
            ui.horizontal(|ui| {
                let resp = ui.add(
                    TextEdit::singleline(&mut st.ignore_word)
                        .desired_width(220.0)
                        .hint_text("np. NazwiskoFirmy"),
                );
                let submitted = resp.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
                if primary_button(ui, p, "Dodaj słowo").clicked() || submitted {
                    let word = st.ignore_word.trim().to_lowercase();
                    if word.chars().count() >= 2
                        && word.chars().all(|c| c.is_alphabetic())
                        && !ctrl.store.data.autocorrect_ignore.contains(&word)
                    {
                        ctrl.store.data.autocorrect_ignore.push(word);
                        ctrl.save_config();
                    }
                    st.ignore_word.clear();
                }
            });

            if let Some(word) = to_remove {
                ctrl.store.data.autocorrect_ignore.retain(|w| *w != word);
                ctrl.save_config();
            }

            ui.add_space(8.0);
            ui.label(
                RichText::new(
                    "Pola haseł, terminale (cmd, PowerShell), menedżery haseł i okno VoiceTyper są \
                     zawsze pomijane. Każdą poprawkę widać w pigułce HUD u dołu ekranu — sprawdź \
                     autokorektę w Notatniku lub przeglądarce.",
                )
                .size(11.6)
                .color(p.text_muted),
            );
        }
    });

    ui.add_space(14.0);

    // Live sandbox & usage stats
    ui.columns(2, |cols| {
        card_frame(p).show(&mut cols[0], |ui| {
            ui.set_width(ui.available_width());
            card_title(ui, p, "Pole testowe dyktowania");
            ui.label(
                RichText::new(format!(
                    "Kliknij poniżej i przytrzymaj {}, aby wypróbować wpisywanie tekstu.",
                    ctrl.store.data.hotkey.to_uppercase()
                ))
                .size(12.0)
                .color(p.text_muted),
            );
            ui.add_space(6.0);
            ui.add(
                TextEdit::multiline(sandbox_text)
                    .desired_rows(4)
                    .desired_width(f32::INFINITY)
                    .hint_text("Tutaj pojawi się podyktowany tekst…"),
            );
            ui.add_space(6.0);
            ui.horizontal(|ui| {
                if secondary_button(ui, p, "Wyczyść").clicked() {
                    sandbox_text.clear();
                }
            });
        });

        card_frame(p).show(&mut cols[1], |ui| {
            ui.set_width(ui.available_width());
            card_title(ui, p, "Statystyki lokalne");
            // Roll the weekly counters over if the ISO week rolled while the app was idle.
            ctrl.store.data.stats.weekly.ensure_fresh();
            let s = &ctrl.store.data.stats;
            ui.add_space(4.0);
            ui.horizontal_wrapped(|ui| {
                stat_chip(ui, p, "Dyktowania", &s.total_dictations.to_string());
                stat_chip(ui, p, "Słowa", &s.total_words.to_string());
                stat_chip(ui, p, "Zaoszczędzono", &s.format_saved_time());
                stat_chip(ui, p, "Ten tydzień", &s.weekly.format_saved_time());
                stat_chip(
                    ui,
                    p,
                    "Ostatni czas",
                    &s.last_latency_ms
                        .map(|ms| format!("{ms} ms"))
                        .unwrap_or_else(|| "—".to_string()),
                );
            });
            ui.add_space(12.0);
            ui.label(
                RichText::new(format!(
                    "Ten tydzień: {d} dyktowań · {w} słów · zaoszczędzono ~{t}",
                    d = s.weekly.dictations,
                    w = s.weekly.words,
                    t = s.weekly.format_saved_time(),
                ))
                .size(12.0)
                .color(p.text_secondary),
            );
            ui.label(
                RichText::new(format!(
                    "Skrót dyktowania: {}  •  Edycja AI zaznaczenia: {}",
                    ctrl.store.data.hotkey.to_uppercase(),
                    ctrl.store.data.ai_edit_hotkey.to_uppercase()
                ))
                .size(12.0)
                .color(p.text_secondary),
            );
            ui.add_space(4.0);
            ui.label(
                RichText::new("Audio jest przetwarzane wyłącznie w pamięci RAM — nigdy nie zapisujemy nagrań na dysku.")
                    .size(11.8)
                    .color(p.text_muted),
            );
        });
    });
}

fn stat_chip(ui: &mut Ui, p: Palette, label: &str, value: &str) {
    egui::Frame::none()
        .fill(p.bg_surface_elevated)
        .stroke(egui::Stroke::new(1.0_f32, p.border))
        .rounding(egui::Rounding::same(8.0))
        .inner_margin(egui::Margin::symmetric(12.0, 8.0))
        .show(ui, |ui| {
            ui.vertical(|ui| {
                ui.label(RichText::new(value).size(16.0).strong().color(p.text_primary));
                ui.label(RichText::new(label).size(11.2).color(p.text_muted));
            });
        });
}
