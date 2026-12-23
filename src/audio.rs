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

/// Shared, thread-safe view over a live recording buffer.
///
/// CPAL streams are `!Send`, so live dictation workers never touch [`CaptureHandle`]; they only
/// drain this handle, which stays valid until the very last sample is consumed.
#[derive(Clone)]
pub struct LiveChunkSource {
    buffer: Arc<Mutex<Vec<f32>>>,
    chunk_speech_ms: Arc<AtomicU32>,
    chunk_trailing_silence_ms: Arc<AtomicU32>,
}

impl LiveChunkSource {
    /// Slice off a completed speech segment as soon as it is available.
    ///
    /// Cuts either on a natural breathing pause (`pause_ms` of trailing silence after at least
    /// 550 ms of speech) OR at the quietest RMS valley near `max_chunk_ms` during continuous
    /// non-stop speech so Whisper never exceeds its optimal context window.
    pub fn take_ready(&self, pause_ms: u32, max_chunk_ms: u32) -> Option<Vec<f32>> {
        let speech_ms = self.chunk_speech_ms.load(Ordering::Relaxed);
        let trailing_sil = self.chunk_trailing_silence_ms.load(Ordering::Relaxed);
        let max_samples = ((max_chunk_ms as usize) * TARGET_SAMPLE_RATE as usize) / 1000;
        let min_pause_samples = (TARGET_SAMPLE_RATE as usize * 8) / 10; // >= 0.8 s

        let mut guard = self.buffer.lock().ok()?;

        // Case A: Natural pause between sentences/clauses.
        if speech_ms >= 550 && trailing_sil >= pause_ms && guard.len() >= min_pause_samples {
            let chunk = std::mem::take(&mut *guard);
            self.chunk_speech_ms.store(0, Ordering::Relaxed);
            self.chunk_trailing_silence_ms.store(0, Ordering::Relaxed);
            return Some(chunk);
        }

        // Case B: Continuous monologue without pauses — split at the quietest valley near the cap.
        if guard.len() >= max_samples && max_samples >= TARGET_SAMPLE_RATE as usize * 4 {
            let search_start = max_samples.saturating_sub(TARGET_SAMPLE_RATE as usize * 3);
            let split_idx = find_quiet_valley_split(&guard, search_start, guard.len());
            if split_idx >= TARGET_SAMPLE_RATE as usize * 2 {
                let tail = guard.split_off(split_idx);
                let chunk = std::mem::replace(&mut *guard, tail);
                let tail_ms = ((guard.len() as u64 * 1000) / TARGET_SAMPLE_RATE as u64) as u32;
                self.chunk_speech_ms.store(tail_ms.min(600), Ordering::Relaxed);
                self.chunk_trailing_silence_ms.store(0, Ordering::Relaxed);
                return Some(chunk);
            }
        }

        None
    }

    /// Drain everything captured so far (used once recording has been stopped).
    pub fn take_remaining(&self) -> Option<Vec<f32>> {
        let mut guard = self.buffer.lock().ok()?;
        if guard.is_empty() {
            return None;
        }
        let chunk = std::mem::take(&mut *guard);
        self.chunk_speech_ms.store(0, Ordering::Relaxed);
        self.chunk_trailing_silence_ms.store(0, Ordering::Relaxed);
        Some(chunk)
    }

    pub fn pending_samples(&self) -> usize {
        self.buffer.lock().map(|g| g.len()).unwrap_or(0)
    }

    /// Non-destructive copy of the last `window_ms` of audio from the *current* chunk.
    ///
    /// Used for the live partial transcript preview: it must never consume samples, otherwise the
    /// real transcription would lose the beginning of the phrase.
    pub fn peek_recent(&self, window_ms: u32) -> Vec<f32> {
        let want = ((window_ms as usize) * TARGET_SAMPLE_RATE as usize) / 1000;
        if want == 0 {
            return Vec::new();
        }
        let Ok(guard) = self.buffer.lock() else {
            return Vec::new();
        };
        let start = guard.len().saturating_sub(want);
        guard[start..].to_vec()
    }
}

pub struct CaptureHandle {
    _stream: Stream,
    buffer: Arc<Mutex<Vec<f32>>>,
    level_bits: Arc<AtomicU32>,
    active: Arc<AtomicBool>,
    speech_detected: Arc<AtomicBool>,
    silence_ms_after_speech: Arc<AtomicU32>,
    chunk_speech_ms: Arc<AtomicU32>,
    chunk_trailing_silence_ms: Arc<AtomicU32>,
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
        let chunk_speech_ms = Arc::new(AtomicU32::new(0));
        let chunk_trailing_silence_ms = Arc::new(AtomicU32::new(0));
        let conditioner = Arc::new(Mutex::new(AudioConditioner::new(noise_gate, gain, auto_gain)));

        let buf_c = buffer.clone();
        let lvl_c = level_bits.clone();
        let act_c = active.clone();
        let sp_det_c = speech_detected.clone();
        let sp_ms_c = speech_ms.clone();
        let sil_ms_c = silence_ms_after_speech.clone();
        let ch_sp_c = chunk_speech_ms.clone();
        let ch_sil_c = chunk_trailing_silence_ms.clone();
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
                ch_sp_c.fetch_add(frame_ms, Ordering::Relaxed);
                ch_sil_c.store(0, Ordering::Relaxed);
            } else {
                if sp_det_c.load(Ordering::Relaxed) {
                    sil_ms_c.fetch_add(frame_ms, Ordering::Relaxed);
                }
                if ch_sp_c.load(Ordering::Relaxed) > 0 {
                    ch_sil_c.fetch_add(frame_ms, Ordering::Relaxed);
                }
            }
            if record_buffer {
                if let Ok(mut guard) = buf_c.lock() {
                    // Cap single un-drained buffer at 15 minutes (in live mode it drains every few seconds).
                    const MAX_SAMPLES: usize = TARGET_SAMPLE_RATE as usize * 900;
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
            chunk_speech_ms,
            chunk_trailing_silence_ms,
        })
    }

    pub fn current_level(&self) -> f32 {
        f32::from_bits(self.level_bits.load(Ordering::Relaxed))
    }

    pub fn should_auto_stop(&self, silence_limit_ms: u32) -> bool {
        self.speech_detected.load(Ordering::Relaxed)
            && self.silence_ms_after_speech.load(Ordering::Relaxed) >= silence_limit_ms
    }

    /// Cloneable `Send + Sync` handle over the recording buffer so a background worker can
    /// stream chunks while the UI thread keeps owning the CPAL stream.
    pub fn live_source(&self) -> LiveChunkSource {
        LiveChunkSource {
            buffer: self.buffer.clone(),
            chunk_speech_ms: self.chunk_speech_ms.clone(),
            chunk_trailing_silence_ms: self.chunk_trailing_silence_ms.clone(),
        }
    }

    /// Stop capturing audio immediately but keep the recorded buffer available through
    /// [`CaptureHandle::live_source`] so a live worker can finish the tail.
    pub fn stop_capture(self) {
        self.active.store(false, Ordering::SeqCst);
        drop(self._stream);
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

/// RMS of a 20 ms window at 16 kHz, used by the silence helpers below.
fn frame_rms_20ms(samples: &[f32], frame_index: usize) -> f32 {
    const FRAME: usize = 320; // 20 ms @ 16 kHz
    let start = frame_index * FRAME;
    let end = (start + FRAME).min(samples.len());
    if end <= start {
        return 0.0;
    }
    let slice = &samples[start..end];
    (slice.iter().map(|s| s * s).sum::<f32>() / slice.len() as f32).sqrt()
}

/// `true` when the recording contains no speech at all (microphone muted, wrong device or a
/// silent room). Transcribing such audio wastes seconds of CPU and makes Whisper invent words,
/// so callers skip it entirely.
pub fn is_probably_silence(samples: &[f32]) -> bool {
    const FRAME: usize = 320;
    if samples.len() < FRAME {
        return true;
    }
    let mut peak = 0.0f32;
    let mut frames = 0usize;
    let mut i = 0usize;
    while i * FRAME + FRAME <= samples.len() {
        peak = peak.max(frame_rms_20ms(samples, i));
        frames += 1;
        i += 1;
    }
    if frames == 0 {
        return true;
    }
    // ~ -54 dBFS: quieter than any usable speech, above pure digital silence.
    peak < 0.002
}

/// Trim leading and trailing near-silence (keeping a 120 ms margin) so Whisper never spends
/// compute on dead air — the single cheapest speed-up for hand-held dictation — and so it has
/// less opportunity to hallucinate on silence at the start of a recording.
pub fn trim_silence(samples: &[f32]) -> &[f32] {
    const FRAME: usize = 320; // 20 ms
    const MARGIN: usize = 1920; // 120 ms
    if samples.len() < FRAME * 8 || is_probably_silence(samples) {
        return samples;
    }
    let total_frames = samples.len() / FRAME;
    let mut loudest = 0.0f32;
    for i in 0..total_frames {
        loudest = loudest.max(frame_rms_20ms(samples, i));
    }
    // Relative gate: 6% of the loudest frame (adaptive to mic gain), with an absolute floor.
    let gate = (loudest * 0.06).max(0.0015);

    let mut first = 0usize;
    while first < total_frames && frame_rms_20ms(samples, first) <= gate {
        first += 1;
    }
    if first >= total_frames {
        return samples;
    }
    let mut last = total_frames;
    while last > first && frame_rms_20ms(samples, last - 1) <= gate {
        last -= 1;
    }
    let start = (first * FRAME).saturating_sub(MARGIN);
    let end = (last * FRAME + MARGIN).min(samples.len());
    if end <= start {
        samples
    } else {
        &samples[start..end]
    }
}

/// Locate the quietest 40 ms RMS energy valley inside `[search_start, search_end]`
/// so long monologues are split between words rather than mid-syllable.
pub fn find_quiet_valley_split(samples: &[f32], search_start: usize, search_end: usize) -> usize {
    let end = search_end.min(samples.len());
    let start = search_start.min(end);
    const WIN: usize = 640; // 40 ms at 16 kHz
    const STEP: usize = 160; // 10 ms stride
    if end.saturating_sub(start) <= WIN {
        return end;
    }
    let mut best_pos = end;
    let mut best_energy = f32::MAX;
    let mut pos = start;
    while pos + WIN <= end {
        let energy: f32 = samples[pos..pos + WIN].iter().map(|s| s * s).sum();
        if energy < best_energy {
            best_energy = energy;
            best_pos = pos + WIN / 2;
        }
        pos += STEP;
    }
    best_pos
}

/// Partition an arbitrarily long 16 kHz mono recording into sequential slices no longer than
/// `max_chunk_secs`, cutting at quiet RMS valleys around `target_chunk_secs` so Whisper never
/// truncates or drops early sentences on long utterances.
pub fn split_samples_at_quiet_valleys(
    samples: &[f32],
    target_chunk_secs: usize,
    max_chunk_secs: usize,
) -> Vec<&[f32]> {
    let sr = TARGET_SAMPLE_RATE as usize;
    let max_len = max_chunk_secs.max(5) * sr;
    if samples.len() <= max_len {
        return if samples.is_empty() {
            Vec::new()
        } else {
            vec![samples]
        };
    }

    let target_len = target_chunk_secs.clamp(4, max_chunk_secs) * sr;
    let mut chunks = Vec::new();
    let mut offset = 0usize;
    while offset < samples.len() {
        let remaining = samples.len() - offset;
        if remaining <= max_len {
            chunks.push(&samples[offset..]);
            break;
        }
        let search_start = (offset + target_len.saturating_sub(3 * sr)).min(samples.len());
        let search_end = (offset + max_len).min(samples.len());
        let mut split = find_quiet_valley_split(samples, search_start, search_end);
        if split <= offset + sr {
            split = (offset + target_len).min(samples.len());
        }
        chunks.push(&samples[offset..split]);
        offset = split;
    }
    chunks
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn peek_recent_copies_the_tail_without_consuming_it() {
        let buffer = Arc::new(Mutex::new(vec![0.0f32; 16_000])); // 1 s
        let source = LiveChunkSource {
            buffer: buffer.clone(),
            chunk_speech_ms: Arc::new(AtomicU32::new(800)),
            chunk_trailing_silence_ms: Arc::new(AtomicU32::new(0)),
        };
        let tail = source.peek_recent(500); // 0.5 s
        assert_eq!(tail.len(), 8_000);
        // The buffer is untouched, so the real transcription still gets every sample.
        assert_eq!(source.pending_samples(), 16_000);
        // Asking for more than is buffered returns what exists; zero returns nothing.
        assert_eq!(source.peek_recent(5_000).len(), 16_000);
        assert!(source.peek_recent(0).is_empty());
    }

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

    #[test]
    fn live_chunk_source_releases_one_pause_delimited_segment_at_a_time() {
        let buffer = Arc::new(Mutex::new(vec![0.2f32; 16000]));
        let source = LiveChunkSource {
            buffer: buffer.clone(),
            chunk_speech_ms: Arc::new(AtomicU32::new(1200)),
            chunk_trailing_silence_ms: Arc::new(AtomicU32::new(800)),
        };
        let chunk = source.take_ready(700, 9000).expect("ready pause chunk");
        assert_eq!(chunk.len(), 16000);
        assert!(buffer.lock().unwrap().is_empty());
        assert!(source.take_ready(700, 9000).is_none());
        assert_eq!(source.pending_samples(), 0);
    }

    #[test]
    fn live_chunk_source_keeps_tail_until_recording_stops() {
        let buffer = Arc::new(Mutex::new(vec![0.2f32; 5000]));
        let source = LiveChunkSource {
            buffer: buffer.clone(),
            chunk_speech_ms: Arc::new(AtomicU32::new(310)),
            chunk_trailing_silence_ms: Arc::new(AtomicU32::new(0)),
        };
        assert!(source.take_ready(700, 9000).is_none());
        assert_eq!(source.pending_samples(), 5000);
        let tail = source.take_remaining().expect("tail");
        assert_eq!(tail.len(), 5000);
        assert!(source.take_remaining().is_none());
    }

    #[test]
    fn trim_silence_removes_dead_air_but_keeps_speech() {
        let sr = TARGET_SAMPLE_RATE as usize;
        let mut samples = vec![0.0f32; 3 * sr]; // 3 s silence
        for (i, s) in samples[1 * sr..2 * sr].iter_mut().enumerate() {
            *s = 0.3 * ((i as f32) * 0.05).sin();
        }
        let trimmed = trim_silence(&samples);
        assert!(trimmed.len() < 2 * sr, "trims dead air: {}", trimmed.len());
        assert!(trimmed.len() > sr, "keeps the speech: {}", trimmed.len());
    }

    #[test]
    fn detects_silent_and_live_audio() {
        let sr = TARGET_SAMPLE_RATE as usize;
        assert!(is_probably_silence(&vec![0.0f32; sr]));
        assert!(is_probably_silence(&vec![0.0002f32; sr]));
        let tone: Vec<f32> = (0..sr).map(|i| 0.2 * (i as f32 * 0.07).sin()).collect();
        assert!(!is_probably_silence(&tone));
        assert_eq!(trim_silence(&tone).len(), tone.len());
    }

    #[test]
    fn quiet_valley_splitter_cuts_long_audio_in_silence_without_dropping_samples() {
        let sr = TARGET_SAMPLE_RATE as usize;
        // 50 seconds of speech with a quiet pause around 20s and 40s
        let mut samples = vec![0.25f32; 50 * sr];
        for s in &mut samples[19 * sr..21 * sr] {
            *s = 0.0001;
        }
        for s in &mut samples[39 * sr..41 * sr] {
            *s = 0.0001;
        }
        let chunks = split_samples_at_quiet_valleys(&samples, 20, 24);
        assert_eq!(chunks.len(), 3);
        let total: usize = chunks.iter().map(|c| c.len()).sum();
        assert_eq!(total, samples.len());
        // First split should land inside the 19s..21s quiet pause
        assert!(chunks[0].len() >= 19 * sr && chunks[0].len() <= 21 * sr);
    }
}
