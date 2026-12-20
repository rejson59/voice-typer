use crate::clipboard;
use crate::controller::{AppController, BannerKind};
use crate::icons::IconKind;
use crate::media_transcribe::{
    format_as_markdown, format_as_srt, format_as_txt, SUPPORTED_EXTENSIONS,
};
use crate::theme::Palette;
use crate::ui::widgets::{
    card_frame, card_title, empty_state, primary_button, secondary_button, section_heading,
};
use egui::{ProgressBar, RichText, TextEdit, Ui};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExportFormat {
    Txt,
    Markdown,
    Srt,
}

impl Default for ExportFormat {
    fn default() -> Self {
        Self::Txt
    }
}

#[derive(Default)]
pub struct TranscribeUiState {
    pub preview_format: ExportFormat,
}

pub fn show(ui: &mut Ui, ctrl: &mut AppController, p: Palette, st: &mut TranscribeUiState) {
    section_heading(
        ui,
        p,
        "Transkrypcja plików audio",
        "Przeciągnij plik WAV, MP3, M4A, FLAC, OGG, AAC lub MP4 na okno albo wybierz go z dysku. Dekodowanie odbywa się w 100% lokalnie bez FFmpeg.",
    );

    // Handle native drag & drop anywhere onto the window while on this page
    let dropped: Vec<std::path::PathBuf> = ui.ctx().input(|i| {
        i.raw
            .dropped_files
            .iter()
            .filter_map(|f| f.path.clone())
            .collect()
    });
    if let Some(first) = dropped.into_iter().next() {
        if !ctrl.file_transcribe_busy {
            ctrl.start_file_transcription(first);
        }
    }

    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.horizontal(|ui| {
            card_title(ui, p, "Wybierz lub upuść nagranie");
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if ctrl.file_transcribe_busy {
                    if secondary_button(ui, p, "Anuluj").clicked() {
                        ctrl.cancel_file_transcription();
                    }
                } else if primary_button(ui, p, "Wybierz plik audio…").clicked() {
                    if let Some(path) = rfd::FileDialog::new()
                        .add_filter("Pliki audio / wideo", SUPPORTED_EXTENSIONS)
                        .pick_file()
                    {
                        ctrl.start_file_transcription(path);
                    }
                }
            });
        });

        ui.label(
            RichText::new("Obsługiwane formaty: WAV, MP3, FLAC, OGG, M4A, AAC, MP4 (ścieżka audio).")
                .size(12.0)
                .color(p.text_muted),
        );

        if ctrl.file_transcribe_busy || !ctrl.file_transcribe_status.is_empty() {
            ui.add_space(10.0);
            ui.add(
                ProgressBar::new(ctrl.file_transcribe_progress)
                    .text(&ctrl.file_transcribe_status)
                    .desired_height(18.0),
            );
        }
    });

    ui.add_space(14.0);

    if ctrl.file_transcribe_segments.is_empty() {
        if !ctrl.file_transcribe_busy {
            empty_state(
                ui,
                p,
                IconKind::FileAudio,
                "Brak aktywnej transkrypcji pliku",
                "Upuść plik nagrania lub użyj przycisku powyżej, aby wygenerować tekst, notatkę Markdown lub napisy SRT.",
            );
        }
        return;
    }

    let title = if ctrl.file_transcribe_name.is_empty() {
        "Transkrypcja".to_string()
    } else {
        format!("Transkrypcja: {}", ctrl.file_transcribe_name)
    };
    let mut rendered = match st.preview_format {
        ExportFormat::Txt => format_as_txt(&ctrl.file_transcribe_segments),
        ExportFormat::Markdown => format_as_markdown(&ctrl.file_transcribe_segments, &title),
        ExportFormat::Srt => format_as_srt(&ctrl.file_transcribe_segments),
    };

    card_frame(p).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.horizontal(|ui| {
            for (fmt, label) in [
                (ExportFormat::Txt, "Tekst (.txt)"),
                (ExportFormat::Markdown, "Markdown (.md)"),
                (ExportFormat::Srt, "Napisy (.srt)"),
            ] {
                if ui.selectable_label(st.preview_format == fmt, label).clicked() {
                    st.preview_format = fmt;
                }
            }

            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                let (ext, filter_name) = match st.preview_format {
                    ExportFormat::Txt => ("txt", "Tekst"),
                    ExportFormat::Markdown => ("md", "Markdown"),
                    ExportFormat::Srt => ("srt", "Napisy SRT"),
                };
                if primary_button(ui, p, &format!("Zapisz .{ext}")).clicked() {
                    let default_name = format!(
                        "{}.{ext}",
                        ctrl.file_transcribe_name
                            .rsplit_once('.')
                            .map(|(stem, _)| stem)
                            .unwrap_or("transkrypcja")
                    );
                    if let Some(save_path) = rfd::FileDialog::new()
                        .set_file_name(&default_name)
                        .add_filter(filter_name, &[ext])
                        .save_file()
                    {
                        match std::fs::write(&save_path, &rendered) {
                            Ok(()) => ctrl.set_banner(
                                format!("Zapisano eksport: {}", save_path.display()),
                                BannerKind::Success,
                            ),
                            Err(err) => ctrl.set_banner(
                                format!("Nie udało się zapisać pliku: {err}"),
                                BannerKind::Error,
                            ),
                        }
                    }
                }
                if secondary_button(ui, p, "Kopiuj").clicked() {
                    let _ = clipboard::copy_text_to_clipboard(&rendered);
                    ctrl.set_banner("Skopiowano wynik do schowka.", BannerKind::Success);
                }
            });
        });

        ui.add_space(10.0);
        ui.add(
            TextEdit::multiline(&mut rendered)
                .desired_rows(14)
                .desired_width(f32::INFINITY)
                .interactive(false),
        );
    });
}
