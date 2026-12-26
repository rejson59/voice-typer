use crate::controller::AppController;
use crate::stt;
use crate::theme::Palette;
use crate::ui::widgets::{level_meter, primary_button, secondary_button, toggle_switch};
use crate::win_integration;
use egui::{Align2, Frame, Margin, ProgressBar, RichText, Rounding, Stroke, TextEdit, Window};

#[derive(Default)]
pub struct OnboardingState {
    pub open: bool,
    pub step: usize,
    pub sandbox_text: String,
    /// Engine the user picked in the STT step ("groq_cloud" or "local_whisper").
    pub chosen: Option<String>,
}

pub fn show_modal(
    ctx: &egui::Context,
    ctrl: &mut AppController,
    p: Palette,
    st: &mut OnboardingState,
) {
    if !st.open {
        return;
    }

    Window::new("Pierwsza konfiguracja")
        .collapsible(false)
        .resizable(false)
        .title_bar(false)
        .anchor(Align2::CENTER_CENTER, egui::vec2(0.0, 0.0))
        .fixed_size(egui::vec2(540.0, 480.0))
        .frame(
            Frame::none()
                .fill(p.bg_surface)
                .stroke(Stroke::new(1.0_f32, p.border_strong))
                .rounding(Rounding::same(12.0))
                .inner_margin(Margin::same(24.0)),
        )
        .show(ctx, |ui| {
            // Header + step indicator
            ui.horizontal(|ui| {
                ui.label(
                    RichText::new(format!("Witaj w VoiceTyper — krok {} z 3", st.step + 1))
                        .size(17.0)
                        .strong()
                        .color(p.text_primary),
                );
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if secondary_button(ui, p, "Pomiń").clicked() {
                        finish(ctrl, st);
                    }
                });
            });

            ui.add_space(14.0);

            match st.step {
                0 => {
                    ui.label(
                        RichText::new("1. Mikrofon i kalibracja szumu tła")
                            .size(14.5)
                            .strong()
                            .color(p.text_primary),
                    );
                    ui.add_space(4.0);
                    ui.label(
                        RichText::new("Wybierz mikrofon i kliknij kalibrację ciszy, aby VoiceTyper automatycznie dobrał bramkę szumów do Twojego pokoju.")
                            .size(12.5)
                            .color(p.text_secondary),
                    );
                    ui.add_space(14.0);

                    let current_mic = ctrl
                        .store
                        .data
                        .microphone
                        .clone()
                        .unwrap_or_else(|| "Domyślny (systemowy)".to_string());
                    egui::ComboBox::from_id_salt("onboarding_mic")
                        .selected_text(current_mic)
                        .width(340.0)
                        .show_ui(ui, |ui| {
                            if ui
                                .selectable_label(ctrl.store.data.microphone.is_none(), "Domyślny (systemowy)")
                                .clicked()
                            {
                                ctrl.store.data.microphone = None;
                                ctrl.save_config();
                            }
                            for m in ctrl.microphones.clone() {
                                let sel = ctrl.store.data.microphone.as_deref() == Some(m.as_str());
                                if ui.selectable_label(sel, &m).clicked() {
                                    ctrl.store.data.microphone = Some(m);
                                    ctrl.save_config();
                                }
                            }
                        });

                    ui.add_space(12.0);
                    level_meter(ui, p, ctrl.live_mic_level(), ctrl.store.data.noise_gate);
                    ui.add_space(12.0);

                    ui.horizontal(|ui| {
                        let testing = ctrl.mic_test_capture.is_some();
                        if secondary_button(
                            ui,
                            p,
                            if testing { "Zatrzymaj test" } else { "Testuj mikrofon" },
                        )
                        .clicked()
                        {
                            ctrl.toggle_mic_test();
                        }
                        if ui
                            .add_enabled_ui(!ctrl.calibrating_mic, |ui| {
                                primary_button(
                                    ui,
                                    p,
                                    if ctrl.calibrating_mic {
                                        "Mierzę szum tła…"
                                    } else {
                                        "Skalibruj szum (2s)"
                                    },
                                )
                            })
                            .inner
                            .clicked()
                        {
                            ctrl.start_mic_calibration();
                        }
                    });
                }
                1 => {
                    ui.label(
                        RichText::new("2. Silnik rozpoznawania mowy")
                            .size(14.5)
                            .strong()
                            .color(p.text_primary),
                    );
                    ui.add_space(4.0);
                    ui.label(
                        RichText::new("Chmura Groq (whisper-large-v3-turbo) daje dyktowanie jak w klawiaturze GoBart — ~1 s odpowiedzi, wysoka jakość i zero dużych modeli na dysku. Wymagane: połączenie z internetem i klucz Groq (darmowy w console.groq.com), uzupełnisz go w ustawieniach Mowa i AI.")
                            .size(12.5)
                            .color(p.text_secondary),
                    );
                    ui.add_space(14.0);

                    // Cloud — the recommended default
                    ui.horizontal_wrapped(|ui| {
                        ui.label(
                            RichText::new("★ Groq Whisper Cloud (zalecany)")
                                .size(13.2)
                                .strong()
                                .color(p.accent),
                        );
                        if secondary_button(ui, p, "Użyj chmurowego silnika").clicked() {
                            ctrl.store.data.stt_engine = "groq_cloud".to_string();
                            st.chosen = Some("groq_cloud".to_string());
                        }
                    });
                    if st.chosen.as_deref() == Some("groq_cloud") {
                        ui.label(
                            RichText::new("✓ Chmura wybrana — klucz Groq uzupełnisz w Mowa i AI. Nie potrzebujesz lokalnych modeli.")
                                .size(11.8)
                                .color(p.success),
                        );
                    }

                    ui.add_space(10.0);

                    // Offline — the always-available fallback
                    ui.label(
                        RichText::new("Offline — pobierz lokalny model Whisper (opcjonalnie)")
                            .size(12.5)
                            .strong()
                            .color(p.text_secondary),
                    );
                    ui.add_space(6.0);

                    for id in ["small", "tiny"] {
                        let spec = stt::find_model_spec(id);
                        let installed = stt::is_local_model_installed(id);
                        let dl_here = ctrl.downloading_model_id.as_deref() == Some(id);
                        ui.horizontal(|ui| {
                            ui.label(
                                RichText::new(format!("{} ({})", spec.display_name, spec.size_label))
                                    .color(p.text_primary),
                            );
                            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                if installed {
                                    ui.label(RichText::new("Pobrany").color(p.success).strong());
                                } else if dl_here {
                                    if secondary_button(ui, p, "Anuluj").clicked() {
                                        ctrl.cancel_model_download();
                                    }
                                } else if ui
                                    .add_enabled_ui(ctrl.downloading_model_id.is_none(), |ui| {
                                        primary_button(ui, p, "Pobierz")
                                    })
                                    .inner
                                    .clicked()
                                {
                                    ctrl.store.data.stt_engine = "local_whisper".to_string();
                                    st.chosen = Some("local_whisper".to_string());
                                    ctrl.start_model_download(id);
                                }
                            });
                        });
                        ui.add_space(6.0);
                    }

                    if ctrl.downloading_model_id.is_some() {
                        let frac = if ctrl.model_dl_total > 0 {
                            (ctrl.model_dl_bytes as f32 / ctrl.model_dl_total as f32).clamp(0.0, 1.0)
                        } else {
                            0.0
                        };
                        ui.add_space(6.0);
                        ui.add(
                            ProgressBar::new(frac)
                                .text(format!("{:.0}%", frac * 100.0))
                                .desired_height(16.0),
                        );
                    }
                }
                _ => {
                    ui.label(
                        RichText::new("3. Wypróbuj dyktowanie na żywo")
                            .size(14.5)
                            .strong()
                            .color(p.text_primary),
                    );
                    ui.add_space(4.0);
                    ui.label(
                        RichText::new(format!(
                            "Kliknij w pole poniżej, przytrzymaj {} i powiedz krótkie zdanie.",
                            ctrl.store.data.hotkey.to_uppercase()
                        ))
                        .size(12.5)
                        .color(p.text_secondary),
                    );
                    ui.add_space(10.0);
                    ui.add(
                        TextEdit::multiline(&mut st.sandbox_text)
                            .desired_rows(4)
                            .desired_width(f32::INFINITY)
                            .hint_text("Kliknij tutaj i przytrzymaj F9…"),
                    );
                    ui.add_space(12.0);
                    ui.horizontal(|ui| {
                        ui.label(RichText::new("Uruchamiaj VoiceTyper razem z Windows").color(p.text_primary));
                        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                            if toggle_switch(ui, p, &mut ctrl.store.data.autostart).changed() {
                                let _ = win_integration::set_autostart(ctrl.store.data.autostart);
                                ctrl.save_config();
                            }
                        });
                    });
                }
            }

            // Bottom navigation bar
            ui.with_layout(egui::Layout::bottom_up(egui::Align::LEFT), |ui| {
                ui.horizontal(|ui| {
                    if st.step > 0 && secondary_button(ui, p, "Wstecz").clicked() {
                        st.step -= 1;
                    }
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        if st.step < 2 {
                            if primary_button(ui, p, "Dalej").clicked() {
                                ctrl.stop_mic_test();
                                st.step += 1;
                            }
                        } else if primary_button(ui, p, "Gotowe — rozpocznij").clicked() {
                            finish(ctrl, st);
                        }
                    });
                });
            });
        });
}

fn finish(ctrl: &mut AppController, st: &mut OnboardingState) {
    ctrl.stop_mic_test();
    st.open = false;
    if !ctrl.store.data.onboarded {
        ctrl.store.data.onboarded = true;
        ctrl.save_config();
    }
}
