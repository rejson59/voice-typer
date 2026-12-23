use crate::config::ThemeMode;
use crate::controller::{AppController, BannerKind, UpdateState};
use crate::hotkeys::{supported_hotkey_names, supported_undo_hotkeys};
use crate::logging;
use crate::product;
use crate::stt;
use crate::theme::Palette;
use crate::updater;
use crate::ui::widgets::{
    card_frame, card_title, danger_button, primary_button, secondary_button, section_heading,
    setting_row, subtle_divider, toggle_switch,
};
use crate::win_integration;
use egui::{ProgressBar, RichText, TextEdit, Ui};

#[derive(Default)]
pub struct SystemUiState {
    pub show_log_preview: bool,
    pub cached_logs: Vec<String>,
    pub confirm_reset: bool,
}

pub fn show(
    ui: &mut Ui,
    ctrl: &mut AppController,
    p: Palette,
    st: &mut SystemUiState,
    open_onboarding: &mut bool,
    theme_changed: &mut bool,
) {
    section_heading(
        ui,
        p,
        "System, zasobnik i aktualizacje",
        "Wygląd, działanie w tle Windows, globalne skróty, weryfikowane aktualizacje SHA-256 i logi diagnostyczne.",
    );

    let mut changed = false;

    // 1. Appearance & Tray
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        card_title(ui, p, "Wygląd i zasobnik systemowy Windows");

        setting_row(
            ui,
            p,
            "Motyw kolorystyczny",
            "Natychmiastowa zmiana dla całego okna i paska tytułu bez restartu.",
            |ui| {
                for (mode, label) in [
                    (ThemeMode::Light, "Jasny"),
                    (ThemeMode::Dark, "Ciemny"),
                    (ThemeMode::System, "Systemowy Windows"),
                ] {
                    let sel = ctrl.store.data.theme == mode;
                    if ui.selectable_label(sel, label).clicked() && !sel {
                        ctrl.store.data.theme = mode;
                        changed = true;
                        *theme_changed = true;
                    }
                }
            },
        );

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Pływający pasek stanu podczas dyktowania (HUD)",
            "Dyskretna pigułka u dołu monitora pokazująca nagrywanie i poziom głosu bez kradzenia fokusu.",
            |ui| {
                if toggle_switch(ui, p, &mut ctrl.store.data.show_hud).changed() {
                    changed = true;
                }
            },
        );

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Zamykanie okna zwija do zasobnika",
            "Przycisk X ukrywa okno w tle; pełne wyjście jest dostępne z menu zasobnika.",
            |ui| {
                if toggle_switch(ui, p, &mut ctrl.store.data.close_to_tray).changed() {
                    win_integration::set_close_to_tray_flag(ctrl.store.data.close_to_tray);
                    changed = true;
                }
            },
        );

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Minimalizacja zwija do zasobnika",
            "Ukrywa przycisk aplikacji z paska zadań po zminimalizowaniu.",
            |ui| {
                if toggle_switch(ui, p, &mut ctrl.store.data.minimize_to_tray).changed() {
                    changed = true;
                }
            },
        );

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Uruchamiaj zminimalizowany w tle",
            "Idealne przy automatycznym starcie z systemem Windows.",
            |ui| {
                if toggle_switch(ui, p, &mut ctrl.store.data.start_minimized).changed() {
                    changed = true;
                }
            },
        );

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Uruchamiaj razem z Windows",
            "Rejestruje cichy wpis w HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run.",
            |ui| {
                if toggle_switch(ui, p, &mut ctrl.store.data.autostart).changed() {
                    match win_integration::set_autostart(ctrl.store.data.autostart) {
                        Ok(()) => changed = true,
                        Err(err) => {
                            ctrl.store.data.autostart = !ctrl.store.data.autostart;
                            ctrl.set_banner(err, BannerKind::Error);
                        }
                    }
                }
            },
        );
    });

    ui.add_space(14.0);

    // 2. Global Hotkeys
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        card_title(ui, p, "Globalne skróty klawiszowe");

        setting_row(
            ui,
            p,
            "Klawisz dyktowania",
            "Działa globalnie w dowolnym oknie Windows.",
            |ui| {
                egui::ComboBox::from_id_salt("dictate_hotkey_combo")
                    .selected_text(ctrl.store.data.hotkey.to_uppercase())
                    .width(130.0)
                    .show_ui(ui, |ui| {
                        for k in supported_hotkey_names() {
                            let sel = ctrl.store.data.hotkey.eq_ignore_ascii_case(k);
                            if ui.selectable_label(sel, k.to_uppercase()).clicked() && !sel {
                                ctrl.store.data.hotkey = (*k).to_string();
                                ctrl.hotkeys.set_hotkeys(
                                    &ctrl.store.data.hotkey,
                                    &ctrl.store.data.ai_edit_hotkey,
                                    &ctrl.store.data.undo_hotkey,
                                );
                                changed = true;
                            }
                        }
                    });
            },
        );

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Cofnij ostatnie dyktowanie",
            "Usuwa ostatnio wstawiony tekst; drugie naciśnięcie wpisuje go ponownie (bez AI).",
            |ui| {
                egui::ComboBox::from_id_salt("undo_hotkey_combo")
                    .selected_text(ctrl.store.data.undo_hotkey.to_uppercase())
                    .width(170.0)
                    .show_ui(ui, |ui| {
                        for k in supported_undo_hotkeys() {
                            let sel = ctrl.store.data.undo_hotkey.eq_ignore_ascii_case(k);
                            if ui.selectable_label(sel, k.to_uppercase()).clicked() && !sel {
                                ctrl.store.data.undo_hotkey = (*k).to_string();
                                ctrl.hotkeys.set_hotkeys(
                                    &ctrl.store.data.hotkey,
                                    &ctrl.store.data.ai_edit_hotkey,
                                    &ctrl.store.data.undo_hotkey,
                                );
                                changed = true;
                            }
                        }
                    });
            },
        );

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Klawisz edycji AI zaznaczenia",
            "Zaznacz tekst, przytrzymaj klawisz i powiedz polecenie zmiany.",
            |ui| {
                egui::ComboBox::from_id_salt("ai_edit_hotkey_combo")
                    .selected_text(ctrl.store.data.ai_edit_hotkey.to_uppercase())
                    .width(130.0)
                    .show_ui(ui, |ui| {
                        for k in supported_hotkey_names() {
                            let sel = ctrl.store.data.ai_edit_hotkey.eq_ignore_ascii_case(k);
                            if ui.selectable_label(sel, k.to_uppercase()).clicked() && !sel {
                                ctrl.store.data.ai_edit_hotkey = (*k).to_string();
                                ctrl.hotkeys.set_hotkeys(
                                    &ctrl.store.data.hotkey,
                                    &ctrl.store.data.ai_edit_hotkey,
                                    &ctrl.store.data.undo_hotkey,
                                );
                                changed = true;
                            }
                        }
                    });
            },
        );
    });

    ui.add_space(14.0);

    // 3. Updates (Manifest JSON / GitHub Releases + SHA-256 verification)
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.horizontal(|ui| {
            card_title(
                ui,
                p,
                &format!("Aktualizacje (wersja {})", product::version_label()),
            );
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                let busy = matches!(
                    ctrl.update_state,
                    UpdateState::Checking | UpdateState::Downloading { .. }
                );
                if ui
                    .add_enabled_ui(!busy, |ui| primary_button(ui, p, "Sprawdź aktualizacje"))
                    .inner
                    .clicked()
                {
                    ctrl.start_update_check();
                }
            });
        });

        setting_row(
            ui,
            p,
            "Kanał wydań",
            "„Stabilne” pomija wersje testowe (pre-release). „Testowe” pokazuje także wydania oznaczone jako pre-release.",
            |ui| {
                egui::ComboBox::from_id_salt("release_channel_combo")
                    .selected_text(updater::ReleaseChannel::parse(&ctrl.store.data.release_channel).label_pl())
                    .width(190.0)
                    .show_ui(ui, |ui| {
                        for channel in [updater::ReleaseChannel::Stable, updater::ReleaseChannel::Preview] {
                            let sel = ctrl.store.data.release_channel.eq_ignore_ascii_case(channel.as_str());
                            if ui.selectable_label(sel, channel.label_pl()).clicked() && !sel {
                                ctrl.store.data.release_channel = channel.as_str().to_string();
                                changed = true;
                                // A channel switch must be visible immediately, not in 30 minutes.
                                ctrl.start_update_check();
                            }
                        }
                    });
            },
        );

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Sprawdzaj aktualizacje automatycznie przy starcie",
            "Pobiera wyłącznie lekki manifest JSON bez instalowania czegokolwiek bez zgody.",
            |ui| {
                if toggle_switch(ui, p, &mut ctrl.store.data.auto_check_updates).changed() {
                    changed = true;
                }
            },
        );

        ui.label(
            RichText::new(match ctrl.last_update_check {
                Some(at) => {
                    let secs = at.elapsed().as_secs();
                    if secs < 60 {
                        "Ostatnie sprawdzenie: przed chwilą. Aplikacja sprawdza aktualizacje także w tle co 30 minut.".to_string()
                    } else if secs < 3600 {
                        format!(
                            "Ostatnie sprawdzenie: {} min temu. Aplikacja sprawdza aktualizacje także w tle co 30 minut.",
                            secs / 60
                        )
                    } else {
                        format!(
                            "Ostatnie sprawdzenie: {} godz. temu. Aplikacja sprawdza aktualizacje także w tle co 30 minut.",
                            secs / 3600
                        )
                    }
                }
                None => "Sprawdzanie jeszcze się nie odbyło — uruchom je przyciskiem powyżej.".to_string(),
            })
            .size(12.0)
            .color(p.text_muted),
        );

        subtle_divider(ui, p);

        setting_row(
            ui,
            p,
            "Adres źródła aktualizacji (HTTPS JSON / GitHub Releases)",
            "Manifest musi zawierać sumę kontrolną SHA-256 lub SHA256SUMS.txt.",
            |ui| {
                if secondary_button(ui, p, "Domyślny").clicked() {
                    ctrl.store.data.update_source_url = product::UPDATE_MANIFEST_URL.to_string();
                    changed = true;
                }
                let resp = ui.add(
                    TextEdit::singleline(&mut ctrl.store.data.update_source_url)
                        .desired_width(300.0)
                        .hint_text(product::UPDATE_MANIFEST_URL),
                );
                if resp.lost_focus() {
                    changed = true;
                }
            },
        );

        ui.add_space(10.0);

        // Live updater state box
        let state_snapshot = ctrl.update_state.clone();
        match state_snapshot {
            UpdateState::Idle => {
                ui.label(
                    RichText::new("Każdy pobierany instalator jest obowiązkowo weryfikowany kryptograficzną sumą SHA-256 przed uruchomieniem.")
                        .size(12.0)
                        .color(p.text_muted),
                );
            }
            UpdateState::Checking => {
                ui.label(
                    RichText::new("Sprawdzanie dostępności nowej wersji…")
                        .size(12.5)
                        .color(p.accent),
                );
            }
            UpdateState::UpToDate { latest } => {
                ui.label(
                    RichText::new(format!(
                        "Brak nowszej wersji — najnowsza w kanale: {} · Twoja kompilacja: {}.",
                        latest,
                        product::version_label()
                    ))
                    .size(12.8)
                    .color(p.success),
                );
            }
            UpdateState::Available(manifest) => {
                egui::Frame::none()
                    .fill(p.accent_soft)
                    .stroke(egui::Stroke::new(1.0_f32, p.accent))
                    .rounding(egui::Rounding::same(8.0))
                    .inner_margin(egui::Margin::same(12.0))
                    .show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        ui.horizontal(|ui| {
                            ui.label(
                                RichText::new(format!("Dostępna wersja {}", manifest.version_label()))
                                    .strong()
                                    .color(p.text_primary),
                            );
                            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                if primary_button(ui, p, "Pobierz i zweryfikuj SHA-256").clicked() {
                                    ctrl.start_update_download(manifest.clone());
                                }
                            });
                        });
                        if !manifest.notes.is_empty() {
                            ui.add_space(6.0);
                            ui.label(
                                RichText::new(&manifest.notes)
                                    .size(12.0)
                                    .color(p.text_secondary),
                            );
                        }
                        ui.add_space(4.0);
                        ui.label(
                            RichText::new(format!("SHA-256: {}", manifest.sha256))
                                .size(11.0)
                                .monospace()
                                .color(p.text_muted),
                        );
                    });
            }
            UpdateState::Downloading {
                manifest,
                downloaded,
                total,
            } => {
                let frac = if total > 0 {
                    (downloaded as f32 / total as f32).clamp(0.0, 1.0)
                } else {
                    0.0
                };
                let txt = if total > 0 {
                    format!(
                        "Pobieranie {} — {:.1} / {:.1} MB ({:.0}%)",
                        manifest.version,
                        downloaded as f64 / 1_048_576.0,
                        total as f64 / 1_048_576.0,
                        frac * 100.0
                    )
                } else {
                    format!("Pobieranie {}…", manifest.version)
                };
                ui.horizontal(|ui| {
                    ui.add(ProgressBar::new(frac).text(txt).desired_height(18.0));
                    if secondary_button(ui, p, "Anuluj").clicked() {
                        ctrl.cancel_update_download();
                    }
                });
            }
            UpdateState::ReadyToInstall { manifest, .. } => {
                ui.horizontal(|ui| {
                    ui.label(
                        RichText::new(format!(
                            "Pobrano i zweryfikowano SHA-256 dla wersji {}.",
                            manifest.version
                        ))
                        .color(p.success)
                        .strong(),
                    );
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        if primary_button(ui, p, "Zainstaluj teraz…").clicked() {
                            ctrl.confirm_install_modal = true;
                        }
                    });
                });
            }
            UpdateState::Error(msg) => {
                ui.label(RichText::new(msg).size(12.5).color(p.danger));
            }
        }
    });

    ui.add_space(14.0);

    // 3b. Portable dictionary + profiles bundle (share between machines, no secrets)
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        card_title(ui, p, "Słownik i profile (przenośne)");
        ui.label(
            RichText::new(
                "Eksport zawiera wyłącznie słownik osobisty, listę ignorowanych słów i profile aplikacji — bez kluczy API, statystyk i historii. Import scala z obecnymi ustawieniami i niczego nie usuwa.",
            )
            .size(11.8)
            .color(p.text_muted),
        );
        ui.add_space(8.0);
        ui.horizontal_wrapped(|ui| {
            if secondary_button(ui, p, "Eksportuj słownik i profile…").clicked() {
                ctrl.export_settings_bundle();
            }
            if secondary_button(ui, p, "Importuj słownik i profile…").clicked() {
                ctrl.import_settings_bundle();
            }
        });

    });

    ui.add_space(14.0);

    // 4. Performance diagnostics (RTF + 10 s benchmark)
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        card_title(ui, p, "Diagnostyka wydajności");

        let stats = &ctrl.store.data.stats;
        let last_rtf = stats.last_rtf();
        let rows: Vec<(String, String)> = vec![
            (
                "Ostatnie dyktowanie".to_string(),
                match (stats.last_stt_ms, stats.last_ai_ms, stats.last_audio_ms) {
                    (Some(stt), Some(ai), Some(audio)) => format!(
                        "{} s mowy · STT {} ms · AI {} ms",
                        audio / 1000,
                        stt,
                        ai
                    ),
                    _ => "brak pomiaru — wypowiedz pierwsze zdanie".to_string(),
                },
            ),
            (
                "RTF (ostatnie)".to_string(),
                match last_rtf {
                    Some(rtf) => format!("{rtf:.2}× — {}", crate::config::UsageStats::rtf_verdict(rtf)),
                    None => "—".to_string(),
                },
            ),
            (
                "RTF (średnia)".to_string(),
                match stats.avg_rtf {
                    Some(rtf) => format!("{rtf:.2}× — {}", crate::config::UsageStats::rtf_verdict(rtf)),
                    None => "—".to_string(),
                },
            ),
            (
                "Tryb obliczeń".to_string(),
                if !stt::GPU_SUPPORT {
                    "CPU (build bez Vulkan)".to_string()
                } else if !ctrl.store.data.prefer_gpu {
                    "CPU (Vulkan wyłączony w ustawieniach)".to_string()
                } else {
                    "GPU (Vulkan), z fallbackiem na CPU".to_string()
                },
            ),
            (
                "Benchmark 10 s".to_string(),
                match stats.benchmark_rtf {
                    Some(rtf) => format!(
                        "{rtf:.2}× — {}",
                        crate::config::UsageStats::rtf_verdict(rtf)
                    ),
                    None => "nie uruchamiano".to_string(),
                },
            ),
        ];
        for (label, value) in rows {
            ui.horizontal(|ui| {
                ui.label(RichText::new(label).size(12.2).color(p.text_secondary));
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    ui.label(RichText::new(value).size(12.2).color(p.text_primary));
                });
            });
        }

        ui.add_space(8.0);
        ui.label(
            RichText::new(
                "RTF mówi, ile sekund pracy kosztuje sekunda mowy: poniżej 0,5× dyktowanie jest szybsze niż mówienie, powyżej 1× model nie nadąża — wybierz preset Szybkość.",
            )
            .size(11.6)
            .color(p.text_muted),
        );

        if stt::GPU_SUPPORT {
            ui.add_space(6.0);
            ui.horizontal(|ui| {
                ui.label(
                    RichText::new("Używaj GPU (Vulkan)")
                        .size(12.2)
                        .color(p.text_secondary),
                );
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if toggle_switch(ui, p, &mut ctrl.store.data.prefer_gpu).changed() {
                        // Reload in the background so the next dictation already uses the new mode.
                        ctrl.save_config();
                    }
                });
            });
            ui.label(
                RichText::new(
                    "Ten build zawiera silnik Vulkan: model liczy się na karcie graficznej (zwykle 5–10× szybciej), a gdy jej brak lub sterownik odmówi — whisper.cpp sam wraca do CPU. Po zmianie model wczytuje się ponownie.",
                )
                .size(11.6)
                .color(p.text_muted),
            );
        } else {
            ui.add_space(6.0);
            ui.label(
                RichText::new(
                    "Ten build liczy wyłącznie na CPU. Wydania z GitHub Actions zawierają silnik Vulkan — pobierz najnowszą wersję, aby przyspieszyć dyktowanie.",
                )
                .size(11.6)
                .color(p.text_muted),
            );
        }

        ui.horizontal(|ui| {
            let busy = ctrl.benchmark_running;
            if ui
                .add_enabled_ui(!busy, |ui| secondary_button(ui, p, "Sprawdź wydajność (10 s)"))
                .inner
                .clicked()
            {
                ctrl.start_stt_benchmark();
            }
            if busy {
                ui.spinner();
                ui.label(RichText::new("Mierzę…").size(12.0).color(p.text_muted));
            }
        });

        if let Some((suggested, message)) = ctrl.model_suggestion.clone() {
            ui.add_space(8.0);
            ui.label(RichText::new(message).size(11.8).color(p.warning));
            ui.horizontal(|ui| {
                let label = format!("Przełącz na {}", stt::find_model_spec(&suggested).display_name);
                if primary_button(ui, p, &label).clicked() {
                    ctrl.store.data.stt_engine = "local_whisper".to_string();
                    ctrl.store.data.local_model = suggested.clone();
                    if !stt::is_local_model_installed(&suggested) {
                        ctrl.set_banner(
                            format!(
                                "Preset ustawiony — pobierz model {} w zakładce Mowa i AI.",
                                stt::find_model_spec(&suggested).display_name
                            ),
                            BannerKind::Info,
                        );
                    } else {
                        ctrl.set_banner("Przełączono na szybszy model.", BannerKind::Success);
                    }
                    ctrl.model_suggestion = None;
                    ctrl.save_config();
                }
                if secondary_button(ui, p, "Zostaw obecny").clicked() {
                    ctrl.model_suggestion = None;
                }
            });
        }
    });

    ui.add_space(14.0);

    // 5. Logs, Diagnostics & Maintenance
    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        card_title(ui, p, "Logi diagnostyczne i dane w LocalAppData");

        let log_path = product::log_file_path();
        let logs_dir = product::logs_dir();
        ui.label(
            RichText::new(format!("Plik logu: {}", log_path.display()))
                .size(11.8)
                .monospace()
                .color(p.text_muted),
        );
        ui.add_space(8.0);
        ui.horizontal_wrapped(|ui| {
            if secondary_button(ui, p, "Otwórz plik logu").clicked() {
                if let Err(err) = win_integration::open_path_in_shell(&log_path) {
                    ctrl.set_banner(err, BannerKind::Warning);
                }
            }
            if secondary_button(ui, p, "Otwórz folder logów").clicked() {
                if let Err(err) = win_integration::open_path_in_shell(&logs_dir) {
                    ctrl.set_banner(err, BannerKind::Warning);
                }
            }
            if secondary_button(
                ui,
                p,
                if st.show_log_preview {
                    "Ukryj podgląd"
                } else {
                    "Pokaż ostatnie wpisy"
                },
            )
            .clicked()
            {
                st.show_log_preview = !st.show_log_preview;
                if st.show_log_preview {
                    st.cached_logs = logging::read_recent_log_lines(40);
                }
            }
            if secondary_button(ui, p, "Kopiuj diagnostykę").clicked() {
                ctrl.copy_diagnostics();
            }
            if secondary_button(ui, p, "Eksportuj kopię (.json)").clicked() {
                if let Some(path) = rfd::FileDialog::new()
                    .set_file_name("voicetyper-backup.json")
                    .add_filter("Kopia konfiguracji JSON", &["json"])
                    .save_file()
                {
                    match ctrl
                        .store
                        .export_backup_json()
                        .and_then(|json| std::fs::write(&path, json).map_err(|e| e.to_string()))
                    {
                        Ok(()) => ctrl.set_banner(
                            format!("Zapisano bezpieczną kopię bez kluczy API: {}", path.display()),
                            BannerKind::Success,
                        ),
                        Err(err) => ctrl.set_banner(err, BannerKind::Error),
                    }
                }
            }
            if secondary_button(ui, p, "Importuj kopię (.json)").clicked() {
                if let Some(path) = rfd::FileDialog::new()
                    .add_filter("Kopia konfiguracji JSON", &["json"])
                    .pick_file()
                {
                    match std::fs::read_to_string(&path)
                        .map_err(|e| format!("Błąd odczytu pliku: {e}"))
                        .and_then(|raw| ctrl.store.import_backup_json(&raw))
                    {
                        Ok((dict_n, snip_n)) => {
                            *theme_changed = true;
                            ctrl.hotkeys.set_hotkeys(
                                &ctrl.store.data.hotkey,
                                &ctrl.store.data.ai_edit_hotkey,
                                &ctrl.store.data.undo_hotkey,
                            );
                            win_integration::set_close_to_tray_flag(ctrl.store.data.close_to_tray);
                            ctrl.set_banner(
                                format!(
                                    "Zaimportowano konfigurację (słownik: {dict_n}, szablony: {snip_n})."
                                ),
                                BannerKind::Success,
                            );
                        }
                        Err(err) => ctrl.set_banner(err, BannerKind::Error),
                    }
                }
            }
            if secondary_button(ui, p, "Uruchom kreator startowy").clicked() {
                *open_onboarding = true;
            }
            if secondary_button(ui, p, "Strona projektu").clicked() {
                let _ = win_integration::open_url_in_browser(product::WEBSITE_URL);
            }
            if danger_button(ui, p, "Resetuj ustawienia").clicked() {
                st.confirm_reset = true;
            }
        });

        if st.show_log_preview {
            ui.add_space(8.0);
            let mut text = if st.cached_logs.is_empty() {
                "(Brak wpisów w pliku logu)".to_string()
            } else {
                st.cached_logs.join("\n")
            };
            ui.add(
                TextEdit::multiline(&mut text)
                    .font(egui::TextStyle::Monospace)
                    .desired_rows(8)
                    .desired_width(f32::INFINITY)
                    .interactive(false),
            );
        }

        if st.confirm_reset {
            ui.add_space(10.0);
            ui.horizontal(|ui| {
                ui.label(
                    RichText::new("Przywrócić domyślne ustawienia (historia pozostanie zachowana)?")
                        .color(p.warning),
                );
                if danger_button(ui, p, "Tak, przywróć").clicked() {
                    let _ = ctrl.store.reset_preserving_history();
                    st.confirm_reset = false;
                    *theme_changed = true;
                    ctrl.set_banner("Przywrócono domyślne ustawienia.", BannerKind::Info);
                }
                if secondary_button(ui, p, "Anuluj").clicked() {
                    st.confirm_reset = false;
                }
            });
        }
    });

    if changed {
        ctrl.save_config();
    }
}
