use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{SampleFormat, Stream, StreamConfig};
use std::io::Cursor;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

pub const TARGET_SAMPLE_RATE: u32 = 16_000;

/// List available system input microphones (WASAPI on Windows).
pub fn list_input_devices() -> Vec<String> {
    let host = cpal::default_host();
    let Ok(devices) = host.input_devices() else {
        return Vec::new();
    };
    let mut names = Vec::new();
    for dev in devices {
        if let Ok(name) = dev.name() {
            let trimmed = name.trim().to_string();
            if !trimmed.is_empty() && !names.contains(&trimmed) {
                names.push(trimmed);
            }
        }
    }
    names
}

pub fn resample_linear(samples: &[f32], src_rate: u32, dst_rate: u32) -> Vec<f32> {
    if samples.is_empty() || src_rate == 0 || src_rate == dst_rate {
        return samples.to_vec();
    }
    let ratio = dst_rate as f64 / src_rate as f64;
    let dst_len = ((samples.len() as f64 * ratio).round() as usize).max(1);
    let mut out = Vec::with_capacity(dst_len);
    let max_idx = (samples.len() - 1) as f64;
    for i in 0..dst_len {
        let pos = (i as f64 / (dst_len.saturating_sub(1).max(1) as f64)) * max_idx;
        let idx = pos.floor() as usize;
        let frac = (pos - idx as f64) as f32;
        let a = samples[idx];
        let b = samples[(idx + 1).min(samples.len() - 1)];
        out.push(a + (b - a) * frac);
    }
    out
}

/// Real-time 16 kHz DSP conditioner: 80 Hz high-pass filter, soft noise gate with hang-time,
/// optional speech-only AGC, and peak limiter.
pub struct AudioConditioner {
    hp_prev_x: f32,
    hp_prev_y: f32,
    hp_alpha: f32,
    noise_gate: f32,
    gain: f32,
    auto_gain: bool,
    agc_gain: f32,
    hang_frames: usize,
    hang_remaining: usize,
    last_speech_present: bool,
}

impl AudioConditioner {
    pub fn new(noise_gate: f32, gain: f32, auto_gain: bool) -> Self {
        // 1-pole high-pass ~80 Hz at 16 kHz
        let dt = 1.0 / TARGET_SAMPLE_RATE as f32;
        let rc = 1.0 / (2.0 * std::f32::consts::PI * 80.0);
        let hp_alpha = rc / (rc + dt);
        Self {
            hp_prev_x: 0.0,
            hp_prev_y: 0.0,
            hp_alpha,
            noise_gate: noise_gate.clamp(0.0, 0.08),
            gain: gain.clamp(0.2, 4.0),
            auto_gain,
            agc_gain: 1.0,
            hang_frames: 6, // ~180 ms hang-time preserves quiet trailing syllables
            hang_remaining: 0,
            last_speech_present: false,
        }
    }

    pub fn last_speech_present(&self) -> bool {
        self.last_speech_present
    }

    pub fn process_frame(&mut self, frame: &mut [f32]) -> f32 {
        if frame.is_empty() {
            self.last_speech_present = false;
            return 0.0;
        }
        let mut sum_sq = 0.0f32;
        for sample in frame.iter_mut() {
            let x = *sample;
            let y = self.hp_alpha * (self.hp_prev_y + x - self.hp_prev_x);
            self.hp_prev_x = x;
            self.hp_prev_y = y;
            *sample = y;
            sum_sq += y * y;
        }
        let rms = (sum_sq / frame.len() as f32).sqrt();

        let speech_present = rms >= self.noise_gate.max(0.004);
        self.last_speech_present = speech_present;
        if speech_present {
            self.hang_remaining = self.hang_frames;
        } else if self.hang_remaining > 0 {
            self.hang_remaining -= 1;
        }

        // Soft attenuation rather than hard zeroing prevents choppy syllable tails.
        let gate_mul = if speech_present || self.hang_remaining > 0 {
            1.0
        } else {
            0.18
        };

        if self.auto_gain && speech_present && rms > 0.004 {
            let desired = (0.11 / rms).clamp(0.6, 3.0);
            self.agc_gain = self.agc_gain * 0.90 + desired * 0.10;
        }
        let total_gain = self.gain * gate_mul * if self.auto_gain { self.agc_gain } else { 1.0 };

        let mut out_sq = 0.0f32;
        for sample in frame.iter_mut() {
            let v = (*sample * total_gain).tanh(); // smooth peak limiting
            *sample = v;
            out_sq += v * v;
        }
        (out_sq / frame.len() as f32).sqrt()
    }
}

pub struct CaptureHandle {
    _stream: Stream,
    buffer: Arc<Mutex<Vec<f32>>>,
    level_bits: Arc<AtomicU32>,
    active: Arc<AtomicBool>,
    speech_detected: Arc<AtomicBool>,
    silence_ms_after_speech: Arc<AtomicU32>,
}

impl CaptureHandle {
    pub fn start(
        device_name: Option<&str>,
        noise_gate: f32,
        gain: f32,
        auto_gain: bool,
        record_buffer: bool,
    ) -> Result<Self, String> {
        let host = cpal::default_host();
        let device = if let Some(wanted) = device_name.filter(|s| !s.trim().is_empty()) {
            host.input_devices()
                .ok()
                .and_then(|mut iter| {
                    iter.find(|d| d.name().map(|n| n.trim() == wanted.trim()).unwrap_or(false))
                })
                .or_else(|| host.default_input_device())
        } else {
            host.default_input_device()
        }
        .ok_or_else(|| "Nie wykryto żadnego aktywnego mikrofonu w systemie Windows.".to_string())?;

        let supported = device
            .default_input_config()
            .map_err(|e| format!("Nie udało się odczytać konfiguracji mikrofonu: {e}"))?;
        let sample_format = supported.sample_format();
        let config: StreamConfig = supported.into();
        let src_rate = config.sample_rate.0;
        let channels = (config.channels as usize).max(1);

        let buffer = Arc::new(Mutex::new(Vec::<f32>::with_capacity(
            if record_buffer { TARGET_SAMPLE_RATE as usize * 15 } else { 0 },
        )));
        let level_bits = Arc::new(AtomicU32::new(0.0f32.to_bits()));
        let active = Arc::new(AtomicBool::new(true));
        let speech_detected = Arc::new(AtomicBool::new(false));
        let speech_ms = Arc::new(AtomicU32::new(0));
        let silence_ms_after_speech = Arc::new(AtomicU32::new(0));
        let conditioner = Arc::new(Mutex::new(AudioConditioner::new(noise_gate, gain, auto_gain)));

        let buf_c = buffer.clone();
        let lvl_c = level_bits.clone();
        let act_c = active.clone();
        let sp_det_c = speech_detected.clone();
        let sp_ms_c = speech_ms.clone();
        let sil_ms_c = silence_ms_after_speech.clone();
        let cond_c = conditioner.clone();

        let err_fn = |err| {
            crate::logging::log_warn("audio", &format!("Stream capture error: {err}"));
        };

        let process_mono = move |mono: Vec<f32>| {
            if !act_c.load(Ordering::Relaxed) || mono.is_empty() {
                return;
            }
            let mut resampled = resample_linear(&mono, src_rate, TARGET_SAMPLE_RATE);
            let frame_ms = ((resampled.len() as u64 * 1000) / TARGET_SAMPLE_RATE as u64).max(1) as u32;
            let (rms, is_speech) = if let Ok(mut cond) = cond_c.lock() {
                let r = cond.process_frame(&mut resampled);
                (r, cond.last_speech_present())
            } else {
                (0.0, false)
            };
            lvl_c.store((rms * 4.5).clamp(0.0, 1.0).to_bits(), Ordering::Relaxed);
            if is_speech {
                let prev = sp_ms_c.fetch_add(frame_ms, Ordering::Relaxed);
                if prev.saturating_add(frame_ms) >= 240 {
                    sp_det_c.store(true, Ordering::Relaxed);
                }
                sil_ms_c.store(0, Ordering::Relaxed);
            } else if sp_det_c.load(Ordering::Relaxed) {
                sil_ms_c.fetch_add(frame_ms, Ordering::Relaxed);
            }
            if record_buffer {
                if let Ok(mut guard) = buf_c.lock() {
                    // Cap in-RAM recording buffer at 5 minutes to stay lightweight.
                    const MAX_SAMPLES: usize = TARGET_SAMPLE_RATE as usize * 300;
                    if guard.len() + resampled.len() <= MAX_SAMPLES {
                        guard.extend_from_slice(&resampled);
                    }
                }
            }
        };

        let stream = match sample_format {
            SampleFormat::F32 => {
                let proc = process_mono.clone();
                device.build_input_stream(
                    &config,
                    move |data: &[f32], _| {
                        let mono = downmix_f32(data, channels);
                        proc(mono);
                    },
                    err_fn,
                    None,
                )
            }
            SampleFormat::I16 => {
                let proc = process_mono.clone();
                device.build_input_stream(
                    &config,
                    move |data: &[i16], _| {
                        let f: Vec<f32> = data.iter().map(|&s| s as f32 / 32768.0).collect();
                        proc(downmix_f32(&f, channels));
                    },
                    err_fn,
                    None,
                )
            }
            SampleFormat::U16 => {
                let proc = process_mono.clone();
                device.build_input_stream(
                    &config,
                    move |data: &[u16], _| {
                        let f: Vec<f32> = data
                            .iter()
                            .map(|&s| (s as f32 - 32768.0) / 32768.0)
                            .collect();
                        proc(downmix_f32(&f, channels));
                    },
                    err_fn,
                    None,
                )
            }
            other => {
                return Err(format!("Nieobsługiwany format próbek mikrofonu: {other:?}"));
            }
        }
        .map_err(|e| format!("Nie udało się otworzyć strumienia mikrofonu: {e}"))?;

        stream
            .play()
            .map_err(|e| format!("Nie udało się uruchomić nagrywania mikrofonu: {e}"))?;

        Ok(Self {
            _stream: stream,
            buffer,
            level_bits,
            active,
            speech_detected,
            silence_ms_after_speech,
        })
    }

    pub fn current_level(&self) -> f32 {
        f32::from_bits(self.level_bits.load(Ordering::Relaxed))
    }

    pub fn should_auto_stop(&self, silence_limit_ms: u32) -> bool {
        self.speech_detected.load(Ordering::Relaxed)
            && self.silence_ms_after_speech.load(Ordering::Relaxed) >= silence_limit_ms
    }

    pub fn stop_and_take_samples(self) -> Vec<f32> {
        self.active.store(false, Ordering::SeqCst);
        drop(self._stream);
        self.buffer
            .lock()
            .map(|mut g| std::mem::take(&mut *g))
            .unwrap_or_default()
    }
}

fn downmix_f32(interleaved: &[f32], channels: usize) -> Vec<f32> {
    if channels <= 1 {
        return interleaved.to_vec();
    }
    let frames = interleaved.len() / channels;
    let mut mono = Vec::with_capacity(frames);
    let inv = 1.0 / channels as f32;
    for chunk in interleaved.chunks_exact(channels) {
        let sum: f32 = chunk.iter().copied().sum();
        mono.push(sum * inv);
    }
    mono
}

/// Measure ambient background noise over 2 seconds and return `(noise_floor_rms, recommended_gate)`.
pub fn calibrate_noise_floor(device_name: Option<&str>) -> Result<(f32, f32), String> {
    let capture = CaptureHandle::start(device_name, 0.0, 1.0, false, true)?;
    std::thread::sleep(Duration::from_millis(1900));
    let samples = capture.stop_and_take_samples();
    if samples.len() < 1600 {
        return Err("Zebrano zbyt mało próbek dźwięku z mikrofonu.".to_string());
    }
    let mut frame_rms: Vec<f32> = samples
        .chunks(320)
        .filter(|c| c.len() == 320)
        .map(|c| {
            let sum_sq: f32 = c.iter().map(|s| s * s).sum();
            (sum_sq / c.len() as f32).sqrt()
        })
        .collect();
    if frame_rms.is_empty() {
        return Ok((0.001, 0.002));
    }
    frame_rms.sort_by(|a, b| a.total_cmp(b));
    // 70th percentile ignores transient clicks while capturing steady room hum
    let p70 = frame_rms[(frame_rms.len() * 70 / 100).min(frame_rms.len() - 1)];
    let recommended = (p70 * 2.2).clamp(0.0015, 0.035);
    Ok((p70, (recommended * 1000.0).round() / 1000.0))
}

/// Encode 16 kHz mono f32 samples into an in-memory PCM16 WAV byte buffer (zero disk writes).
pub fn encode_wav_pcm16(samples: &[f32]) -> Result<Vec<u8>, String> {
    let spec = hound::WavSpec {
        channels: 1,
        sample_rate: TARGET_SAMPLE_RATE,
        bits_per_sample: 16,
        sample_format: hound::SampleFormat::Int,
    };
    let mut cursor = Cursor::new(Vec::with_capacity(samples.len() * 2 + 64));
    {
        let mut writer = hound::WavWriter::new(&mut cursor, spec)
            .map_err(|e| format!("Błąd inicjalizacji enkodera WAV: {e}"))?;
        for &s in samples {
            let clamped = (s.clamp(-1.0, 1.0) * 32767.0).round() as i16;
            writer
                .write_sample(clamped)
                .map_err(|e| format!("Błąd zapisu próbki WAV: {e}"))?;
        }
        writer
            .finalize()
            .map_err(|e| format!("Błąd finalizacji WAV: {e}"))?;
    }
    Ok(cursor.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn encodes_valid_16khz_mono_wav_in_memory() {
        let tone: Vec<f32> = (0..1600)
            .map(|i| 0.25 * (2.0 * std::f32::consts::PI * 440.0 * i as f32 / 16000.0).sin())
            .collect();
        let bytes = encode_wav_pcm16(&tone).expect("encode wav");
        assert!(bytes.starts_with(b"RIFF"));
        let reader = hound::WavReader::new(Cursor::new(bytes)).expect("parse wav");
        assert_eq!(reader.spec().sample_rate, 16000);
        assert_eq!(reader.spec().channels, 1);
        assert_eq!(reader.len(), 1600);
    }

    #[test]
    fn resample_preserves_duration() {
        let input = vec![0.1f32; 44100];
        let out = resample_linear(&input, 44100, 16000);
        assert_eq!(out.len(), 16000);
    }

    #[test]
    fn conditioner_attenuates_dc_and_silence_without_hard_zeroing() {
        let mut cond = AudioConditioner::new(0.01, 1.0, false);
        let mut silence = vec![0.0005f32; 320];
        let rms = cond.process_frame(&mut silence);
        assert!(rms < 0.001);
    }
}
