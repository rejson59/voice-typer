use crate::ai_polish::{
    test_groq_key, validate_ai_base_url, DEFAULT_OLLAMA_URL, DEFAULT_OPENAI_COMPAT_URL,
    GROQ_POLISH_MODELS,
};
use crate::config::{parse_term_list, profile_templates, AiProvider, AppProfile, FormatMode};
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
        "Chmura Groq jako pierwszy wybór (jak klawiatura GoBart) albo lokalne silniki offline (Whisper / faster-whisper-server). Nadaj im tryb korekcji AI (Groq / lokalna Ollama / OpenAI-compatible).",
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
            "Chmura Groq (whisper-large-v3-turbo) jest szybka i dobra — plus ok. 1 s odpowiedzi i zero dużych plików na dysku. Offline 100% zawsze możesz mieć lokalny Whisper lub własny serwer STT.",
            |ui| {
                let current_label = stt::stt_engine_short_label(&ctrl.store.data.stt_engine);
                egui::ComboBox::from_id_salt("stt_engine_combo")
                    .selected_text(current_label)
                    .width(240.0)
                    .show_ui(ui, |ui| {
                        for (id, label, recommended) in [
                            ("groq_cloud", "Groq Whisper Cloud", true),
                            ("deepgram", "Deepgram Nova-3 Cloud", false),
                            ("openai_stt", "Serwer OpenAI-compatible STT", false),
                            ("faster_whisper", "faster-whisper-server (lokalny)", false),
                            ("local_whisper", "Lokalny Whisper (offline)", false),
                        ] {
                            let sel = ctrl.store.data.stt_engine == id;
                            let text = if recommended {
                                format!("★ {label} (zalecany)")
                            } else {
                                label.to_string()
                            };
                            if ui
                                .selectable_label(sel, RichText::new(text).size(12.6))
                                .clicked()
                                && !sel
                            {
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
                            .desired_width(200.0)
                            .hint_text("gsk_..."),
                    );
                    if resp.lost_focus() {
                        changed = true;
                    }
                    if secondary_button(ui, p, "Sprawdź klucz").clicked() {
                        match test_groq_key(&ctrl.store.data.groq_api_key) {
                            Ok(msg) => ctrl.set_banner(msg, BannerKind::Success),
                            Err(err) => ctrl.set_banner(err, BannerKind::Warning),
                        }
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
        } else if ctrl.store.data.stt_engine == "faster_whisper" {
            subtle_divider(ui, p);
            setting_row(
                ui,
                p,
                "Adres serwera lokalnego",
                "Działa faster-whisper-server, Speaches i whisper.cpp server. Sam adres bazowy wystarczy — ścieżkę /v1/audio/transcriptions dopiszemy sami.",
                |ui| {
                    let resp = ui.add(
                        TextEdit::singleline(&mut ctrl.store.data.faster_whisper_url)
                            .desired_width(260.0)
                            .hint_text("http://127.0.0.1:8000"),
                    );
                    if resp.lost_focus() {
                        if let Err(err) = validate_ai_base_url(&ctrl.store.data.faster_whisper_url) {
                            ctrl.set_banner(err, BannerKind::Warning);
                        } else {
                            changed = true;
                        }
                    }
                },
            );
            subtle_divider(ui, p);
            setting_row(
                ui,
                p,
                "Model na serwerze",
                "Nazwa modelu znana serwerowi, np. Systran/faster-whisper-small lub large-v3.",
                |ui| {
                    let resp = ui.add(
                        TextEdit::singleline(&mut ctrl.store.data.faster_whisper_model)
                            .desired_width(260.0),
                    );
                    if resp.lost_focus() {
                        changed = true;
                    }
                },
            );
            subtle_divider(ui, p);
            setting_row(
                ui,
                p,
                "Klucz API serwera (opcjonalny)",
                "Wpiszesz tylko wtedy, gdy Twój serwer wymaga nagłówka Authorization. Szyfrowany przez DPAPI.",
                |ui| {
                    let resp = ui.add(
                        TextEdit::singleline(&mut ctrl.store.data.faster_whisper_api_key)
                            .password(true)
                            .desired_width(220.0)
                            .hint_text("zwykle niepotrzebny lokalnie"),
                    );
                    if resp.lost_focus() {
                        changed = true;
                    }
                },
            );
            subtle_divider(ui, p);
            ui.horizontal_wrapped(|ui| {
                if secondary_button(ui, p, "Wykryj serwer").clicked() {
                    match stt::detect_local_stt_servers() {
                        servers if servers.is_empty() => ctrl.set_banner(
                            "Nie znaleziono serwera na portach 8000, 8001 ani 8080. Uruchom np. `faster-whisper-server --port 8000`.",
                            BannerKind::Warning,
                        ),
                        servers => {
                            let first = servers[0].clone();
                            let extra = if servers.len() > 1 {
                                format!(" (znaleziono {})", servers.len())
                            } else {
                                String::new()
                            };
                            ctrl.store.data.faster_whisper_url = first.base.clone();
                            if let Some(model) = first.models.first() {
                                ctrl.store.data.faster_whisper_model = model.clone();
                            }
                            ctrl.set_banner(
                                format!("Wykryto: {} — {}{extra}", first.label, first.base),
                                BannerKind::Success,
                            );
                            changed = true;
                        }
                    }
                }
                if secondary_button(ui, p, "Sprawdź połączenie").clicked() {
                    match stt::probe_local_stt_server(
                        &ctrl.store.data.faster_whisper_url,
                        &ctrl.store.data.faster_whisper_api_key,
                    ) {
                        Ok(models) if models.is_empty() => ctrl.set_banner(
                            "Serwer odpowiada (lista modeli pusta — whisper.cpp jej nie udostępnia).",
                            BannerKind::Success,
                        ),
                        Ok(models) => ctrl.set_banner(
                            format!("Serwer odpowiada. Modele: {}", models.join(", ")),
                            BannerKind::Success,
                        ),
                        Err(err) => ctrl.set_banner(err, BannerKind::Warning),
                    }
                }
            });
            ui.label(
                RichText::new(
                    "Start serwera: `pip install faster-whisper-server` i `faster-whisper-server --port 8000`, albo Docker: `docker run -p 8000:8000 fedirz/faster-whisper-server:latest-cpu`. VoiceTyper nie wkompilowuje drugiego silnika — GPU/CPU wybiera serwer.",
                )
                .size(11.4)
                .color(p.text_muted),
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
        // Offline-as-spare: when a cloud engine is active, say so plainly and let the user
        // one-click everything that is installed.
        let cloud_active = ctrl.store.data.stt_engine != "local_whisper";
        let (installed_count, installed_bytes) = stt::installed_models_usage();
        if cloud_active && installed_count > 0 {
            ui.add_space(6.0);
            ui.horizontal_wrapped(|ui| {
                ui.label(
                    RichText::new(format!(
                        "Chmura jest aktywna — offline nie służy już dyktowaniu. Zainstalowane lokalne modele zajmują {:.0} MB ({} plików).",
                        installed_bytes as f64 / 1_048_576.0,
                        installed_count
                    ))
                    .size(11.8)
                    .color(p.warning),
                );
                let now = chrono::Utc::now().timestamp() as u64;
                let armed = ctrl.model_purge_armed
                    && ctrl.model_purge_armed_ts > 0
                    && now.saturating_sub(ctrl.model_purge_armed_ts) < 60;
                let purge_label = if armed {
                    format!("Zatwierdź usunięcie ({:.0} MB)", installed_bytes as f64 / 1_048_576.0)
                } else {
                    "Usuń wszystkie lokalne modele".to_string()
                };
                if secondary_button(ui, p, &purge_label).clicked() {
                    if armed {
                        let (removed, removed_bytes) = stt::delete_all_local_models();
                        ctrl.model_purge_armed = false;
                        ctrl.model_purge_armed_ts = 0;
                        if removed > 0 {
                            ctrl.set_banner(
                                format!(
                                    "Usunięto {removed} lokalnych modeli ({:.1} MB). Dyktowanie działa wyłącznie w chmurze — lokalne modele wrócą po ponownym ich pobraniu.",
                                    removed_bytes as f64 / 1_048_576.0
                                ),
                                BannerKind::Info,
                            );
                        } else {
                            ctrl.set_banner("Nie znaleziono usuwalnych modeli.".to_string(), BannerKind::Info);
                        }
                    } else {
                        ctrl.model_purge_armed = true;
                        ctrl.model_purge_armed_ts = now;
                        ctrl.set_banner(
                            "Kliknij ponownie, aby usunąć wszystkie lokalne modele. Pliki zostaną usunięte bezzwrotnie.",
                            BannerKind::Warning,
                        );
                    }
                }
            });
            ui.add_space(6.0);
        } else if !cloud_active && installed_count == 0 {
            ui.label(RichText::new("Brak zainstalowanych modeli — pobierz jeden (przyciskiem „Pobierz” poniżej) lub przełącz się na chmurę do dyktowania natychmiast.").size(11.2).color(p.text_muted));
        }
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
                                    // Taking a local model implies using it — offline intent.
                                    ctrl.store.data.stt_engine = "local_whisper".to_string();
                                    changed = true;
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
            "Korekta AI w tle (tekst wpada od razu)",
            "Rozpoznany tekst jest wpisywany natychmiast, a model poprawia go chwilę później — o ile nie zaczniesz pisać i kursor zostanie na końcu wstawionego zdania. Wyłączone: aplikacja czeka na model (do 9 s) przed wpisaniem tekstu.",
            |ui| {
                if toggle_switch(ui, p, &mut ctrl.store.data.ai_polish_async).changed() {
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
                    "Szyfrowany przez Windows DPAPI. „Sprawdź klucz” wysyła tylko zapytanie o listę modeli — żadnego audio.",
                    |ui| {
                        if ui
                            .add(
                                TextEdit::singleline(&mut ctrl.store.data.groq_api_key)
                                    .password(true)
                                    .desired_width(200.0)
                                    .hint_text("gsk_..."),
                            )
                            .lost_focus()
                        {
                            changed = true;
                        }
                        if secondary_button(ui, p, "Sprawdź klucz").clicked() {
                            match test_groq_key(&ctrl.store.data.groq_api_key) {
                                Ok(msg) => ctrl.set_banner(msg, BannerKind::Success),
                                Err(err) => ctrl.set_banner(err, BannerKind::Warning),
                            }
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

                if ctrl.store.data.ai_provider == AiProvider::Ollama {
                    subtle_divider(ui, p);
                    setting_row(
                        ui,
                        p,
                        "Pobierz model przez Ollamę",
                        "Jedno kliknięcie uruchamia `ollama pull` w tle — okno zostaje responsywne, a po zakończeniu lista modeli odświeża się sama.",
                        |ui| {
                            let model = ctrl.store.data.ai_custom_model.clone();
                            let busy = ctrl.ollama_pull_in_flight;
                            let label = if busy {
                                "Pobieram…".to_string()
                            } else {
                                format!("Pobierz {}", if model.trim().is_empty() { "qwen2.5:7b" } else { model.trim() })
                            };
                            if ui
                                .add_enabled_ui(!busy, |ui| secondary_button(ui, p, &label))
                                .inner
                                .clicked()
                            {
                                let target = if model.trim().is_empty() {
                                    "qwen2.5:7b".to_string()
                                } else {
                                    model
                                };
                                ctrl.pull_ollama_model(target);
                            }
                            if busy {
                                ui.spinner();
                            }
                        },
                    );
                }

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

    ui.add_space(14.0);

    // 6. Per-application profiles
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        card_title(ui, p, "Profile aplikacji (inne zachowanie w każdym programie)");
        ui.label(
            RichText::new(
                "Profil dopasowuje się po nazwie procesu okna, w którym dyktujesz. Możesz w nim zmienić format tekstu, włączyć lub wyłączyć korektę AI i dodać własne wymagania dla modelu (np. „pisz krótko, bez emoji”). Pierwszy pasujący profil wygrywa.",
            )
            .size(12.0)
            .color(p.text_muted),
        );
        ui.add_space(8.0);

        let mut remove_at: Option<usize> = None;
        let total = ctrl.store.data.app_profiles.len();
        for idx in 0..total {
            let profile = &mut ctrl.store.data.app_profiles[idx];
            egui::Frame::none()
                .fill(p.bg_surface_elevated)
                .stroke(egui::Stroke::new(1.0_f32, p.border))
                .rounding(egui::Rounding::same(8.0))
                .inner_margin(egui::Margin::symmetric(10.0, 8.0))
                .show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    ui.horizontal(|ui| {
                        ui.add(
                            TextEdit::singleline(&mut profile.name)
                                .desired_width(150.0)
                                .hint_text("Nazwa profilu"),
                        );
                        if toggle_switch(ui, p, &mut profile.enabled).changed() {
                            changed = true;
                        }
                        ui.label(
                            RichText::new(if profile.enabled { "aktywny" } else { "wyłączony" })
                                .size(11.5)
                                .color(p.text_muted),
                        );
                        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                            if secondary_button(ui, p, "Usuń").clicked() {
                                remove_at = Some(idx);
                            }
                        });
                    });
                    ui.horizontal(|ui| {
                        ui.label(RichText::new("Procesy:").size(11.8).color(p.text_secondary));
                        ui.add(
                            TextEdit::singleline(&mut profile.processes)
                                .desired_width(260.0)
                                .hint_text("slack.exe, *teams*, code.exe"),
                        );
                    });
                    ui.horizontal_wrapped(|ui| {
                        ui.label(RichText::new("Format:").size(11.8).color(p.text_secondary));
                        let format_label = match profile.format_mode {
                            None => "Dziedzicz (globalny)",
                            Some(FormatMode::Plain) => "Czysty tekst",
                            Some(FormatMode::Bullets) => "Punkty",
                            Some(FormatMode::Code) => "Kod",
                        };
                        egui::ComboBox::from_id_salt(("profile_format", idx))
                            .selected_text(format_label)
                            .width(170.0)
                            .show_ui(ui, |ui| {
                                for (value, label) in [
                                    (None, "Dziedzicz (globalny)"),
                                    (Some(FormatMode::Plain), "Czysty tekst"),
                                    (Some(FormatMode::Bullets), "Punkty"),
                                    (Some(FormatMode::Code), "Kod"),
                                ] {
                                    if ui
                                        .selectable_label(profile.format_mode == value, label)
                                        .clicked()
                                        && profile.format_mode != value
                                    {
                                        profile.format_mode = value;
                                        changed = true;
                                    }
                                }
                            });
                        ui.add_space(10.0);
                        ui.label(RichText::new("AI Polish:").size(11.8).color(p.text_secondary));
                        let ai_label = match profile.ai_polish {
                            None => "Dziedzicz",
                            Some(true) => "Włączony",
                            Some(false) => "Wyłączony",
                        };
                        egui::ComboBox::from_id_salt(("profile_ai", idx))
                            .selected_text(ai_label)
                            .width(120.0)
                            .show_ui(ui, |ui| {
                                for (value, label) in [
                                    (None, "Dziedzicz"),
                                    (Some(true), "Włączony"),
                                    (Some(false), "Wyłączony"),
                                ] {
                                    if ui
                                        .selectable_label(profile.ai_polish == value, label)
                                        .clicked()
                                        && profile.ai_polish != value
                                    {
                                        profile.ai_polish = value;
                                        changed = true;
                                    }
                                }
                            });
                    });
                    let resp = ui.add(
                        TextEdit::singleline(&mut profile.instruction)
                            .desired_width(f32::INFINITY)
                            .hint_text("Dodatkowe wymagania dla AI, np. pisz krótko, bez emoji"),
                    );
                    if resp.changed() {
                        changed = true;
                    }
                    ui.add_space(6.0);
                    let terms_resp = ui.add(
                        TextEdit::singleline(&mut profile.terms)
                            .desired_width(f32::INFINITY)
                            .hint_text("Terminy tej aplikacji, po przecinku …"),
                    );
                    if terms_resp.changed() {
                        changed = true;
                    }
                    {
                        let terms_count = parse_term_list(&profile.terms).len();
                        if terms_count > 0 {
                            ui.label(
                                RichText::new(format!(
                                    "{terms_count} terminów wejdzie do promptu (największy priorytet)"
                                ))
                                .size(10.6)
                                .color(p.text_muted),
                            );
                        }
                    }
                });
            ui.add_space(6.0);
        }
        if let Some(idx) = remove_at {
            ctrl.store.data.app_profiles.remove(idx);
            changed = true;
        }

        let mut pending_template: Option<AppProfile> = None;
        ui.horizontal_wrapped(|ui| {
            if secondary_button(ui, p, "Dodaj profil").clicked() {
                let next_number = ctrl.store.data.app_profiles.len() + 1;
                ctrl.store.data.app_profiles.push(AppProfile {
                    name: format!("Profil {next_number}"),
                    processes: String::new(),
                    enabled: true,
                    format_mode: None,
                    ai_polish: None,
                    instruction: String::new(),
                    terms: String::new(),
                });
                changed = true;
            }
            egui::ComboBox::from_id_salt("profile_template_combo")
                .selected_text("Dodaj gotowy szablon…")
                .width(200.0)
                .show_ui(ui, |ui| {
                    for template in profile_templates() {
                        if ui.selectable_label(false, template.name.clone()).clicked() {
                            pending_template = Some(template);
                        }
                    }
                });
            let last_app = ctrl.pending_app_process.clone();
            if !last_app.is_empty() {
                if secondary_button(ui, p, &format!("Dodaj dla „{last_app}”")).clicked() {
                    let app_name = last_app.trim().to_lowercase();
                    let already_exists = ctrl
                        .store
                        .data
                        .app_profiles
                        .iter()
                        .any(|p| p.matches_process(&app_name));
                    if already_exists {
                        ctrl.set_banner(
                            format!(
                                "Profil dla „{last_app}” już istnieje — wpisz terminy i edytuj go w edytorze powyżej."
                            ),
                            BannerKind::Info,
                        );
                    } else {
                        ctrl.store.data.app_profiles.push(AppProfile {
                            name: app_name.trim_end_matches(".exe").to_string(),
                            processes: app_name,
                            enabled: true,
                            format_mode: None,
                            ai_polish: None,
                            instruction: String::new(),
                            terms: String::new(),
                        });
                        changed = true;
                        ctrl.set_banner(
                            format!(
                                "Dodano profil dla „{last_app}” — uzupełnij terminy w edytorze."
                            ),
                            BannerKind::Success,
                        );
                    }
                }
            }
        });
        if let Some(template) = pending_template.take() {
            ctrl.store.data.app_profiles.push(template);
            changed = true;
        }
        if ctrl.store.data.app_profiles.is_empty() {
            ui.label(
                RichText::new(
                    "Brak profili — dyktowanie używa ustawień globalnych. Zacznij od gotowego szablonu powyżej.",
                )
                .size(11.8)
                .color(p.text_muted),
            );
        }
    });

    if changed {
        ctrl.save_config();
    }
}
