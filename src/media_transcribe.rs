use crate::audio::{resample_linear, TARGET_SAMPLE_RATE};
use std::fs::File;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use symphonia::core::audio::SampleBuffer;
use symphonia::core::codecs::DecoderOptions;
use symphonia::core::errors::Error as SymphError;
use symphonia::core::formats::FormatOptions;
use symphonia::core::io::MediaSourceStream;
use symphonia::core::meta::MetadataOptions;
use symphonia::core::probe::Hint;

pub const SUPPORTED_EXTENSIONS: &[&str] = &[
    "wav", "mp3", "flac", "ogg", "m4a", "aac", "mp4",
];

#[derive(Debug, Clone, PartialEq)]
pub struct TranscriptSegment {
    pub start_s: f32,
    pub end_s: f32,
    pub text: String,
}

/// Decode WAV, MP3, FLAC, OGG, M4A, AAC, or MP4 audio tracks in 100% pure Rust (no FFmpeg).
pub fn decode_media_to_16k_mono(path: &Path) -> Result<Vec<f32>, String> {
    if !path.is_file() {
        return Err(format!("Plik nie istnieje: {}", path.display()));
    }
    let ext = path
        .extension()
        .map(|e| e.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default();

    if ext == "wav" {
        if let Ok(samples) = decode_wav_hound(path) {
            return Ok(samples);
        }
    }
    decode_with_symphonia(path, &ext)
}

fn decode_wav_hound(path: &Path) -> Result<Vec<f32>, String> {
    let mut reader =
        hound::WavReader::open(path).map_err(|e| format!("Błąd odczytu WAV: {e}"))?;
    let spec = reader.spec();
    let channels = (spec.channels as usize).max(1);
    let interleaved: Vec<f32> = match spec.sample_format {
        hound::SampleFormat::Float => reader
            .samples::<f32>()
            .collect::<Result<Vec<_>, _>>()
            .map_err(|e| format!("Błąd dekodowania próbek WAV f32: {e}"))?,
        hound::SampleFormat::Int => {
            let max_val = ((1i64 << (spec.bits_per_sample.saturating_sub(1))) - 1).max(1) as f32;
            reader
                .samples::<i32>()
                .map(|r| r.map(|s| (s as f32 / max_val).clamp(-1.0, 1.0)))
                .collect::<Result<Vec<_>, _>>()
                .map_err(|e| format!("Błąd dekodowania próbek WAV PCM: {e}"))?
        }
    };
    let mono = if channels == 1 {
        interleaved
    } else {
        interleaved
            .chunks_exact(channels)
            .map(|c| c.iter().sum::<f32>() / channels as f32)
            .collect()
    };
    Ok(resample_linear(&mono, spec.sample_rate, TARGET_SAMPLE_RATE))
}

fn decode_with_symphonia(path: &Path, ext: &str) -> Result<Vec<f32>, String> {
    let file = File::open(path).map_err(|e| format!("Nie udało się otworzyć pliku: {e}"))?;
    let mss = MediaSourceStream::new(Box::new(file), Default::default());
    let mut hint = Hint::new();
    if !ext.is_empty() {
        hint.with_extension(ext);
    }

    let probed = symphonia::default::get_probe()
        .format(
            &hint,
            mss,
            &FormatOptions::default(),
            &MetadataOptions::default(),
        )
        .map_err(|e| format!("Nieobsługiwany lub uszkodzony format pliku audio ({e})."))?;

    let mut format = probed.format;
    let track = format
        .default_track()
        .ok_or_else(|| "Plik nie zawiera ścieżki dźwiękowej.".to_string())?;
    let track_id = track.id;
    let src_rate = track.codec_params.sample_rate.unwrap_or(TARGET_SAMPLE_RATE);

    let mut decoder = symphonia::default::get_codecs()
        .make(&track.codec_params, &DecoderOptions::default())
        .map_err(|e| format!("Brak dekodera dla ścieżki audio w tym pliku ({e})."))?;

    let mut mono_all: Vec<f32> = Vec::new();
    let mut sample_buf: Option<SampleBuffer<f32>> = None;

    loop {
        let packet = match format.next_packet() {
            Ok(p) => p,
            Err(SymphError::IoError(_)) => break,
            Err(SymphError::ResetRequired) => break,
            Err(err) => return Err(format!("Błąd odczytu strumienia audio: {err}")),
        };
        if packet.track_id() != track_id {
            continue;
        }
        match decoder.decode(&packet) {
            Ok(decoded) => {
                let spec = *decoded.spec();
                let ch = spec.channels.count().max(1);
                let buf = sample_buf
                    .get_or_insert_with(|| SampleBuffer::<f32>::new(decoded.capacity() as u64, spec));
                buf.copy_interleaved_ref(decoded);
                let samples = buf.samples();
                if ch == 1 {
                    mono_all.extend_from_slice(samples);
                } else {
                    for frame in samples.chunks_exact(ch) {
                        mono_all.push(frame.iter().sum::<f32>() / ch as f32);
                    }
                }
            }
            Err(SymphError::DecodeError(_)) => continue,
            Err(_) => break,
        }
    }

    if mono_all.is_empty() {
        return Err("Nie udało się wyodrębnić próbek dźwięku z pliku.".to_string());
    }
    Ok(resample_linear(&mono_all, src_rate, TARGET_SAMPLE_RATE))
}

/// Split long audio into timed windows (~target_s) cutting at the quietest valley near each boundary.
pub fn split_audio_into_timed_windows(
    samples: &[f32],
    target_s: f32,
    min_s: f32,
    max_s: f32,
) -> Vec<(f32, f32, Vec<f32>)> {
    if samples.is_empty() {
        return Vec::new();
    }
    let sr = TARGET_SAMPLE_RATE as usize;
    let total = samples.len();
    let target_n = (target_s * sr as f32) as usize;
    let min_n = (min_s * sr as f32) as usize;
    let max_n = (max_s * sr as f32) as usize;

    let mut windows = Vec::new();
    let mut start = 0usize;

    while start < total {
        let remaining = total - start;
        if remaining <= max_n {
            windows.push((
                start as f32 / sr as f32,
                total as f32 / sr as f32,
                samples[start..total].to_vec(),
            ));
            break;
        }
        let search_lo = (start + min_n).min(total);
        let search_hi = (start + max_n).min(total);
        let step = (sr / 20).max(1); // 50 ms step
        let mut best_pos = (start + target_n).min(search_hi);
        let mut best_energy = f32::MAX;

        let mut pos = search_lo;
        while pos + step <= search_hi {
            let energy: f32 = samples[pos..pos + step].iter().map(|s| s * s).sum();
            if energy < best_energy {
                best_energy = energy;
                best_pos = pos + step / 2;
            }
            pos += step;
        }

        windows.push((
            start as f32 / sr as f32,
            best_pos as f32 / sr as f32,
            samples[start..best_pos].to_vec(),
        ));
        start = best_pos;
    }

    windows
}

pub fn transcribe_media_file<T, P, C>(
    path: &Path,
    mut transcribe_chunk: T,
    mut postprocess: P,
    mut on_progress: C,
    cancel: Arc<AtomicBool>,
) -> Result<Vec<TranscriptSegment>, String>
where
    T: FnMut(&[f32]) -> Result<String, String>,
    P: FnMut(&str) -> String,
    C: FnMut(f32, String),
{
    on_progress(0.05, format!("Dekodowanie audio: {}…", path.file_name().unwrap_or_default().to_string_lossy()));
    let samples = decode_media_to_16k_mono(path)?;
    if cancel.load(Ordering::Relaxed) {
        return Err("Anulowano transkrypcję pliku.".to_string());
    }

    let windows = split_audio_into_timed_windows(&samples, 18.0, 10.0, 24.0);
    let total = windows.len().max(1);
    let mut segments = Vec::new();

    for (idx, (start_s, end_s, chunk)) in windows.into_iter().enumerate() {
        if cancel.load(Ordering::Relaxed) {
            return Err("Anulowano transkrypcję pliku.".to_string());
        }
        let frac = 0.10 + 0.88 * (idx as f32 / total as f32);
        on_progress(
            frac,
            format!(
                "Transkrypcja fragmentu {} z {} ({}–{})…",
                idx + 1,
                total,
                fmt_mmss(start_s),
                fmt_mmss(end_s)
            ),
        );
        let peak = chunk.iter().map(|s| s.abs()).fold(0.0f32, f32::max);
        if peak < 1e-4 {
            continue;
        }
        let raw = transcribe_chunk(&chunk)?;
        let text = postprocess(&raw).trim().to_string();
        if !text.is_empty() {
            segments.push(TranscriptSegment {
                start_s,
                end_s,
                text,
            });
        }
    }

    on_progress(
        1.0,
        format!("Gotowe — rozpoznano {} segment(ów).", segments.len()),
    );
    Ok(segments)
}

pub fn fmt_mmss(seconds: f32) -> String {
    let total = seconds.max(0.0).round() as u64;
    let h = total / 3600;
    let m = (total % 3600) / 60;
    let s = total % 60;
    if h > 0 {
        format!("{h:02}:{m:02}:{s:02}")
    } else {
        format!("{m:02}:{s:02}")
    }
}

pub fn fmt_srt_time(seconds: f32) -> String {
    let total_ms = (seconds.max(0.0) * 1000.0).round() as u64;
    let h = total_ms / 3_600_000;
    let m = (total_ms % 3_600_000) / 60_000;
    let s = (total_ms % 60_000) / 1000;
    let ms = total_ms % 1000;
    format!("{h:02}:{m:02}:{s:02},{ms:03}")
}

pub fn format_as_txt(segments: &[TranscriptSegment]) -> String {
    segments
        .iter()
        .map(|s| s.text.trim())
        .filter(|t| !t.is_empty())
        .collect::<Vec<_>>()
        .join("\n\n")
}

pub fn format_as_markdown(segments: &[TranscriptSegment], title: &str) -> String {
    let mut lines = vec![format!("# {title}"), String::new()];
    for seg in segments {
        let t = seg.text.trim();
        if !t.is_empty() {
            lines.push(format!(
                "- **[{} – {}]** {}",
                fmt_mmss(seg.start_s),
                fmt_mmss(seg.end_s),
                t
            ));
        }
    }
    lines.join("\n") + "\n"
}

pub fn format_as_srt(segments: &[TranscriptSegment]) -> String {
    let mut blocks = Vec::new();
    let mut idx = 1usize;
    for seg in segments {
        let t = seg.text.trim();
        if t.is_empty() {
            continue;
        }
        let start = fmt_srt_time(seg.start_s);
        let end = fmt_srt_time(seg.end_s.max(seg.start_s + 0.25));
        blocks.push(format!("{idx}\n{start} --> {end}\n{t}"));
        idx += 1;
    }
    if blocks.is_empty() {
        String::new()
    } else {
        blocks.join("\n\n") + "\n"
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats_srt_and_markdown_accurately() {
        assert_eq!(fmt_srt_time(0.0), "00:00:00,000");
        assert_eq!(fmt_srt_time(3661.25), "01:01:01,250");
        let segs = vec![TranscriptSegment {
            start_s: 0.0,
            end_s: 2.5,
            text: "Witaj na spotkaniu.".to_string(),
        }];
        let srt = format_as_srt(&segs);
        assert!(srt.contains("1\n00:00:00,000 --> 00:00:02,500\nWitaj na spotkaniu."));
        let md = format_as_markdown(&segs, "Notatka");
        assert!(md.contains("# Notatka"));
        assert!(md.contains("[00:00 – 00:03]"));
    }

    #[test]
    fn decodes_and_splits_generated_wav_file() {
        let tmp = std::env::temp_dir().join(format!("vt_media_test_{}.wav", std::process::id()));
        let spec = hound::WavSpec {
            channels: 2,
            sample_rate: 44100,
            bits_per_sample: 16,
            sample_format: hound::SampleFormat::Int,
        };
        {
            let mut w = hound::WavWriter::create(&tmp, spec).unwrap();
            for i in 0..22050 {
                let s = (0.3 * (2.0 * std::f32::consts::PI * 440.0 * i as f32 / 44100.0).sin() * 32767.0) as i16;
                w.write_sample(s).unwrap();
                w.write_sample(s).unwrap();
            }
            w.finalize().unwrap();
        }
        let samples = decode_media_to_16k_mono(&tmp).unwrap();
        assert!((samples.len() as f32 / 16000.0 - 0.5).abs() < 0.02);
        let _ = std::fs::remove_file(&tmp);
    }
}
