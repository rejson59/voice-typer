use crate::ai_polish::{
    validate_ai_base_url, DEFAULT_OLLAMA_URL, DEFAULT_OPENAI_COMPAT_URL, GROQ_POLISH_MODELS,
};
use crate::config::AiProvider;
use crate::controller::{AppController, BannerKind};
use crate::stt::{self, LOCAL_MODELS};
use crate::theme::Palette;
use crate::ui::widgets::{
    card_frame, card_title, primary_button, secondary_button, section_heading, setting_row,
    subtle_divider, toggle_switch,
};
use egui::{ProgressBar, RichText, TextEdit, Ui};

pub fn show(ui: &mut Ui, ctrl: &mut AppController, p: Palette) {
    section_heading(
        ui,
        p,
        "Mowa i AI",
        "Wybierz lokalny silnik Whisper offline lub chmurę oraz skonfiguruj korektę AI (Groq / lokalna Ollama / OpenAI-compatible).",
    );

    let mut changed = false;

    // 1. Speech Engine selection
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        card_title(ui, p, "Silnik rozpoznawania mowy (STT)");

        setting_row(
            ui,
            p,
            "Aktywny silnik",
            "Lokalny Whisper działa w 100% offline na CPU bez wysyłania głosu do sieci.",
            |ui| {
                let current_label = match ctrl.store.data.stt_engine.as_str() {
                    "groq_cloud" => "Groq Whisper Cloud",
                    "deepgram" => "Deepgram Nova-3 Cloud",
                    "openai_stt" => "Serwer OpenAI-compatible STT",
                    _ => "Lokalny Whisper (offline)",
                };
                egui::ComboBox::from_id_salt("stt_engine_combo")
                    .selected_text(current_label)
                    .width(240.0)
                    .show_ui(ui, |ui| {
                        for (id, label) in [
                            ("local_whisper", "Lokalny Whisper (offline)"),
                            ("groq_cloud", "Groq Whisper Cloud"),
                            ("deepgram", "Deepgram Nova-3 Cloud"),
                            ("openai_stt", "Serwer OpenAI-compatible STT"),
                        ] {
                            let sel = ctrl.store.data.stt_engine == id;
                            if ui.selectable_label(sel, label).clicked() && !sel {
                                ctrl.store.data.stt_engine = id.to_string();
                                changed = true;
                            }
                        }
                    });
            },
        );

        if ctrl.store.data.stt_engine == "groq_cloud" {
            subtle_divider(ui, p);
            setting_row(
                ui,
                p,
                "Klucz Groq API",
                "Szyfrowany lokalnie w Windows DPAPI przed zapisem na dysku.",
                |ui| {
                    let resp = ui.add(
                        TextEdit::singleline(&mut ctrl.store.data.groq_api_key)
                            .password(true)
                            .desired_width(240.0)
                            .hint_text("gsk_..."),
                    );
                    if resp.lost_focus() {
                        changed = true;
                    }
                },
            );
        } else if ctrl.store.data.stt_engine == "deepgram" {
            subtle_divider(ui, p);
            setting_row(
                ui,
                p,
                "Klucz Deepgram API",
                "Szyfrowany lokalnie w Windows DPAPI.",
                |ui| {
                    let resp = ui.add(
                        TextEdit::singleline(&mut ctrl.store.data.deepgram_api_key)
                            .password(true)
                            .desired_width(240.0)
                            .hint_text("dg_..."),
                    );
                    if resp.lost_focus() {
                        changed = true;
                    }
                },
            );
        } else if ctrl.store.data.stt_engine == "openai_stt" {
            subtle_divider(ui, p);
            setting_row(
                ui,
                p,
                "Adres serwera STT",
                "Lokalny HTTP (127.0.0.1) lub zdalny HTTPS.",
                |ui| {
                    let resp = ui.add(
                        TextEdit::singleline(&mut ctrl.store.data.stt_server_url)
                            .desired_width(260.0),
                    );
                    if resp.lost_focus() {
                        if let Err(err) = validate_ai_base_url(&ctrl.store.data.stt_server_url) {
                            ctrl.set_banner(err, BannerKind::Warning);
                        } else {
                            changed = true;
                        }
                    }
                },
            );
        }
    });

    ui.add_space(14.0);

    // 2. Local GGML Whisper models manager
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        card_title(ui, p, "Lokalne modele Whisper GGML (100% offline)");
        ui.label(
            RichText::new("Modele są zapisywane w Twoim katalogu LocalAppData\\VoiceTyper\\models.")
                .size(12.0)
                .color(p.text_muted),
        );
        ui.label(
            RichText::new(
                "Jak wybrać: „Szybkość” (Base Q5) działa nawet 4× szybciej niż mowa, \
                 „Zbalansowany” (Small Q5) to najlepszy kompromis dla polskiego dyktowania, \
                 a „Jakość” (Large v3 Turbo Q5) jest najdokładniejszy, ale na typowym laptopie \
                 działa blisko 1× czasu rzeczywistego. Kwantyzacja Q5 jest ~3× szybsza od pełnego \
                 modelu przy niemal tej samej jakości. Groq Whisper Cloud odpowiada w ~1 s, \
                 jeśli masz połączenie z internetem.",
            )
            .size(12.0)
            .color(p.text_muted),
        );
        // Is the selected model already sitting in RAM? The first dictation after launch should
        // never be the one that pays for loading it.
        #[cfg(feature = "local-whisper")]
        {
            let loaded = ctrl
                .whisper_runtime
                .lock()
                .map(|guard| guard.is_some())
                .unwrap_or(false);
            let active_local = ctrl.store.data.stt_engine == "local_whisper"
                && stt::is_local_model_installed(&ctrl.store.data.local_model);
            if active_local {
                ui.horizontal(|ui| {
                    ui.label(
                        RichText::new(if loaded {
                            "● Model w pamięci — dyktowanie startuje natychmiast"
                        } else {
                            "○ Model wczytuje się w tle — pierwsze dyktowanie może potrwać chwilę dłużej"
                        })
                        .size(12.0)
                        .color(if loaded { p.success } else { p.text_muted }),
                    );
                });
            }
        }

        ui.add_space(10.0);

        // One-click presets: most users do not want to reason about quantisation tables.
        ui.horizontal_wrapped(|ui| {
            ui.label(
                RichText::new("Preset:")
                    .size(12.0)
                    .strong()
                    .color(p.text_secondary),
            );
            for (id, label, hint) in stt::MODEL_PRESETS {
                let active = ctrl.store.data.local_model == *id
                    && ctrl.store.data.stt_engine == "local_whisper";
                if ui
                    .selectable_label(active, RichText::new(*label).size(12.2))
                    .on_hover_text(*hint)
                    .clicked()
                    && !active
                {
                    ctrl.store.data.stt_engine = "local_whisper".to_string();
                    ctrl.store.data.local_model = (*id).to_string();
                    changed = true;
                    if !stt::is_local_model_installed(id) {
                        ctrl.set_banner(
                            format!(
                                "Preset „{label}” ustawiony — pobierz model {} poniżej, aby zaczął działać.",
                                stt::find_model_spec(id).display_name
                            ),
                            BannerKind::Info,
                        );
                    }
                }
            }
        });
        ui.label(
            RichText::new(
                "Preset ustawia silnik i model jednym kliknięciem; model trzeba pobrać tylko raz.",
            )
            .size(11.6)
            .color(p.text_muted),
        );

        ui.add_space(8.0);

        for spec in LOCAL_MODELS {
            let installed = stt::is_local_model_installed(spec.id);
            let is_active = ctrl.store.data.local_model == spec.id
                && ctrl.store.data.stt_engine == "local_whisper";
            let is_downloading = ctrl.downloading_model_id.as_deref() == Some(spec.id);

            egui::Frame::none()
                .fill(if is_active { p.accent_soft } else { p.bg_surface_elevated })
                .stroke(egui::Stroke::new(1.0_f32,
                    if is_active { p.accent } else { p.border },
                ))
                .rounding(egui::Rounding::same(8.0))
                .inner_margin(egui::Margin::symmetric(14.0, 10.0))
                .show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    ui.horizontal(|ui| {
                        ui.vertical(|ui| {
                            ui.set_max_width((ui.available_width() - 210.0).max(160.0));
                            ui.horizontal(|ui| {
                                ui.label(
                                    RichText::new(spec.display_name)
                                        .size(13.5)
                                        .strong()
                                        .color(p.text_primary),
                                );
                                ui.label(
                                    RichText::new(format!("({})", spec.size_label))
                                        .size(12.0)
                                        .color(p.text_muted),
                                );
                            });
                            ui.label(
                                RichText::new(spec.description)
                                    .size(11.8)
                                    .color(p.text_secondary),
                            );
                        });

                        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                            if is_downloading {
                                if secondary_button(ui, p, "Anuluj").clicked() {
                                    ctrl.cancel_model_download();
                                }
                            } else if installed {
                                if !is_active {
                                    if primary_button(ui, p, "Aktywuj").clicked() {
                                        ctrl.store.data.stt_engine = "local_whisper".to_string();
                                        ctrl.store.data.local_model = spec.id.to_string();
                                        changed = true;
                                    }
                                } else {
                                    ui.label(
                                        RichText::new("Aktywny")
                                            .size(12.5)
                                            .strong()
                                            .color(p.success),
                                    );
                                }
                                if secondary_button(ui, p, "Usuń").clicked() {
                                    match stt::delete_local_model(spec.id) {
                                        Ok(()) => {
                                            ctrl.set_banner(
                                                format!("Usunięto plik modelu {}.", spec.id),
                                                BannerKind::Info,
                                            );
                                        }
                                        Err(err) => ctrl.set_banner(err, BannerKind::Error),
                                    }
                                }
                            } else {
                                let can_start = ctrl.downloading_model_id.is_none();
                                if ui
                                    .add_enabled_ui(can_start, |ui| primary_button(ui, p, "Pobierz"))
                                    .inner
                                    .clicked()
                                {
                                    ctrl.start_model_download(spec.id);
                                }
                            }
                        });
                    });

                    if is_downloading {
                        ui.add_space(6.0);
                        let frac = if ctrl.model_dl_total > 0 {
                            (ctrl.model_dl_bytes as f32 / ctrl.model_dl_total as f32).clamp(0.0, 1.0)
                        } else {
                            0.0
                        };
                        let label = if ctrl.model_dl_total > 0 {
                            format!(
                                "{:.1} / {:.1} MB ({:.0}%)",
                                ctrl.model_dl_bytes as f64 / 1_048_576.0,
                                ctrl.model_dl_total as f64 / 1_048_576.0,
                                frac * 100.0
                            )
                        } else {
                            format!("{:.1} MB…", ctrl.model_dl_bytes as f64 / 1_048_576.0)
                        };
                        ui.add(ProgressBar::new(frac).text(label).desired_height(16.0));
                    }
                });
            ui.add_space(6.0);
        }
    });

    ui.add_space(14.0);

    // 3. AI Polish & F10 Selection Editing (Groq / Ollama / OpenAI-compatible)
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        card_title(ui, p, "Korekta AI (AI Polish) i edycja zaznaczenia F10");

        ui.label(
            RichText::new(
                "Korekta ma budżet 9 s: jeśli model nie odpowie w tym czasie, wpisywany jest tekst \
                 z rozpoznawania mowy (bez czekania). Odpowiedź, która tłumaczy tekst na inny język, \
                 streszcza go lub jest odmową, jest odrzucana. Model lokalny jest wczytywany raz po \
                 starcie i trzymany w pamięci (keep_alive 30 min), więc nie ładuje się przy każdym dyktowaniu.",
            )
            .size(12.0)
            .color(p.text_muted),
        );
        ui.add_space(8.0);

        setting_row(
            ui,
            p,
            "Automatyczny AI Polish po dyktowaniu",
            "Usuwa zająknięcia i autokorekty mówcy, zachowując dokładny język wypowiedzi.",
            |ui| {
                if toggle_switch(ui, p, &mut ctrl.store.data.ai_polish).changed() {
                    changed = true;
                }
            },
        );

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Dostawca modelu AI",
            "Użyj lokalnej Ollamy dla 100% prywatności offline, LM Studio albo Groq Cloud.",
            |ui| {
                let label = match ctrl.store.data.ai_provider {
                    AiProvider::Groq => "Groq Cloud",
                    AiProvider::Ollama => "Lokalna Ollama (offline)",
                    AiProvider::OpenaiCompatible => "Serwer OpenAI-compatible",
                };
                egui::ComboBox::from_id_salt("ai_provider_combo")
                    .selected_text(label)
                    .width(240.0)
                    .show_ui(ui, |ui| {
                        for (prov, text) in [
                            (AiProvider::Groq, "Groq Cloud"),
                            (AiProvider::Ollama, "Lokalna Ollama (offline)"),
                            (AiProvider::OpenaiCompatible, "Serwer OpenAI-compatible"),
                        ] {
                            let sel = ctrl.store.data.ai_provider == prov;
                            if ui.selectable_label(sel, text).clicked() && !sel {
                                ctrl.store.data.ai_provider = prov;
                                if prov == AiProvider::Ollama && ctrl.store.data.ai_base_url.is_empty() {
                                    ctrl.store.data.ai_base_url = DEFAULT_OLLAMA_URL.to_string();
                                } else if prov == AiProvider::OpenaiCompatible
                                    && ctrl.store.data.ai_base_url == DEFAULT_OLLAMA_URL
                                {
                                    ctrl.store.data.ai_base_url =
                                        DEFAULT_OPENAI_COMPAT_URL.to_string();
                                }
                                changed = true;
                            }
                        }
                    });
            },
        );

        subtle_divider(ui, p);

        match ctrl.store.data.ai_provider {
            AiProvider::Groq => {
                setting_row(ui, p, "Model Groq", "Szybka korekta stylistyczna.", |ui| {
                    egui::ComboBox::from_id_salt("groq_model_combo")
                        .selected_text(&ctrl.store.data.ai_polish_model)
                        .width(240.0)
                        .show_ui(ui, |ui| {
                            for m in GROQ_POLISH_MODELS {
                                let sel = ctrl.store.data.ai_polish_model == *m;
                                if ui.selectable_label(sel, *m).clicked() && !sel {
                                    ctrl.store.data.ai_polish_model = (*m).to_string();
                                    changed = true;
                                }
                            }
                        });
                });
                subtle_divider(ui, p);
                setting_row(
                    ui,
                    p,
                    "Klucz Groq API",
                    "Szyfrowany przez Windows DPAPI.",
                    |ui| {
                        if ui
                            .add(
                                TextEdit::singleline(&mut ctrl.store.data.groq_api_key)
                                    .password(true)
                                    .desired_width(240.0)
                                    .hint_text("gsk_..."),
                            )
                            .lost_focus()
                        {
                            changed = true;
                        }
                    },
                );
            }
            AiProvider::Ollama | AiProvider::OpenaiCompatible => {
                setting_row(
                    ui,
                    p,
                    "Adres serwera AI",
                    "HTTP dozwolone tylko dla localhost (127.0.0.1); zdalne hosty wymagają HTTPS.",
                    |ui| {
                        if ui
                            .add(
                                TextEdit::singleline(&mut ctrl.store.data.ai_base_url)
                                    .desired_width(250.0),
                            )
                            .lost_focus()
                        {
                            match validate_ai_base_url(&ctrl.store.data.ai_base_url) {
                                Ok(valid) => {
                                    ctrl.store.data.ai_base_url = valid;
                                    changed = true;
                                }
                                Err(err) => ctrl.set_banner(err, BannerKind::Warning),
                            }
                        }
                    },
                );
                subtle_divider(ui, p);
                setting_row(
                    ui,
                    p,
                    "Model lokalny / własny",
                    "Wpisz nazwę lub kliknij „Wykryj modele”.",
                    |ui| {
                        if secondary_button(ui, p, "Wykryj modele").clicked() {
                            ctrl.discover_ai_models();
                        }
                        if ui
                            .add(
                                TextEdit::singleline(&mut ctrl.store.data.ai_custom_model)
                                    .desired_width(190.0)
                                    .hint_text("qwen2.5:7b"),
                            )
                            .lost_focus()
                        {
                            changed = true;
                        }
                    },
                );

                if !ctrl.ai_discover_status.is_empty() {
                    ui.add_space(4.0);
                    ui.label(
                        RichText::new(&ctrl.ai_discover_status)
                            .size(12.0)
                            .color(p.text_secondary),
                    );
                }
                if !ctrl.discovered_ai_models.is_empty() {
                    ui.add_space(4.0);
                    ui.horizontal_wrapped(|ui| {
                        for m in ctrl.discovered_ai_models.clone() {
                            let sel = ctrl.store.data.ai_custom_model == m;
                            if ui.selectable_label(sel, &m).clicked() {
                                ctrl.store.data.ai_custom_model = m;
                                changed = true;
                            }
                        }
                    });
                }

                if ctrl.store.data.ai_provider == AiProvider::OpenaiCompatible {
                    subtle_divider(ui, p);
                    setting_row(
                        ui,
                        p,
                        "Klucz API (opcjonalny dla localhost)",
                        "Wymagany dla zdalnych serwerów HTTPS; szyfrowany przez DPAPI.",
                        |ui| {
                            if ui
                                .add(
                                    TextEdit::singleline(&mut ctrl.store.data.ai_api_key)
                                        .password(true)
                                        .desired_width(240.0)
                                        .hint_text("sk-..."),
                                )
                                .lost_focus()
                            {
                                changed = true;
                            }
                        },
                    );
                }
            }
        }
    });

    ui.add_space(14.0);

    // 4. Audio DSP & Postprocessing
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        card_title(ui, p, "Przetwarzanie mowy i komendy głosowe");

        setting_row(ui, p, "Usuwaj przerywniki (yyy, eee, hmm)", "", |ui| {
            if toggle_switch(ui, p, &mut ctrl.store.data.remove_fillers).changed() {
                changed = true;
            }
        });
        subtle_divider(ui, p);
        setting_row(
            ui,
            p,
            "Komendy głosowe (PL / EN)",
            "„nowa linia”, „nowy akapit”, „usuń ostatnie słowo”, „usuń ostatnie zdanie”.",
            |ui| {
                if toggle_switch(ui, p, &mut ctrl.store.data.voice_commands).changed() {
                    changed = true;
                }
            },
        );
        subtle_divider(ui, p);
        setting_row(
            ui,
            p,
            "Zezwól na komendę „wyślij wiadomość” (Enter)",
            "Domyślnie wyłączone dla bezpieczeństwa przed przypadkowym wysłaniem.",
            |ui| {
                if toggle_switch(ui, p, &mut ctrl.store.data.voice_send_command).changed() {
                    changed = true;
                }
            },
        );
        subtle_divider(ui, p);
        setting_row(
            ui,
            p,
            "Automatyczne wzmocnienie mowy (AGC)",
            "Wyrównuje cichą mowę bez wzmacniania ciszy.",
            |ui| {
                if toggle_switch(ui, p, &mut ctrl.store.data.auto_gain).changed() {
                    changed = true;
                }
            },
        );
        subtle_divider(ui, p);
        setting_row(
            ui,
            p,
            "Bramka szumów",
            "Minimalny poziom sygnału uznawany za mowę.",
            |ui| {
                if ui
                    .add(egui::Slider::new(&mut ctrl.store.data.noise_gate, 0.0..=0.05).fixed_decimals(3))
                    .changed()
                {
                    changed = true;
                }
            },
        );
    });

    if changed {
        ctrl.save_config();
    }
}
