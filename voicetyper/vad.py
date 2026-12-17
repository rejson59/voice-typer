"""Neural Silero VAD (ONNX), adaptive noise-floor fallback, and gentle audio conditioning."""
from __future__ import annotations

from dataclasses import dataclass
import threading
from typing import Iterable

import numpy as np

_SILERO_WINDOW_SAMPLES = 512
_SILERO_CONTEXT_SAMPLES = 64

_SILERO_LOAD_LOCK = threading.Lock()
_SILERO_SESSION = None
_SILERO_LOAD_ATTEMPTED = False


def _get_silero_session():
    """Lazily reuse faster-whisper's bundled Silero VAD ONNX session when available."""
    global _SILERO_SESSION, _SILERO_LOAD_ATTEMPTED
    if _SILERO_LOAD_ATTEMPTED:
        return _SILERO_SESSION
    with _SILERO_LOAD_LOCK:
        if _SILERO_LOAD_ATTEMPTED:
            return _SILERO_SESSION
        _SILERO_LOAD_ATTEMPTED = True
        try:
            from faster_whisper.vad import get_vad_model

            model = get_vad_model()
            session = getattr(model, "session", None)
            if session is not None:
                _SILERO_SESSION = session
        except Exception:
            _SILERO_SESSION = None
    return _SILERO_SESSION


def _soft_limit(samples: np.ndarray, knee: float = 0.85, ceiling: float = 0.98) -> np.ndarray:
    """Apply smooth saturation above ``knee`` so amplified speech never hard-clips."""
    abs_x = np.abs(samples)
    if float(np.max(abs_x)) <= knee:
        return samples
    headroom = max(0.01, ceiling - knee)
    over = np.maximum(0.0, abs_x - knee)
    shaped = knee + headroom * np.tanh(over / headroom)
    return np.where(abs_x > knee, np.sign(samples) * shaped, samples).astype(np.float32, copy=False)


@dataclass(frozen=True)
class AudioHealthSnapshot:
    peak: float
    clipped_frames: int
    total_frames: int
    speech_frames: int
    avg_speech_rms: float
    agc_gain: float

    def warning_message(self) -> str:
        if self.clipped_frames >= 3:
            return "Wykryto przesterowanie mikrofonu — zmniejsz wzmocnienie lub odsuń mikrofon."
        if self.speech_frames >= 8 and self.avg_speech_rms < 0.012:
            return "Bardzo cichy sygnał mikrofonu — zwiększ wzmocnienie, włącz AGC lub mów bliżej."
        return ""


def vad_status_summary() -> tuple[bool, str]:
    """Report whether the bundled neural Silero VAD ONNX session is active."""
    if _get_silero_session() is not None:
        return True, "Silero VAD (ONNX)"
    return False, "Adaptacyjny VAD (NumPy)"


class AudioConditioner:
    """Real-time speech signal conditioner: 80 Hz high-pass, soft hang-time expander, and gentle AGC.

    Unlike a hard frame-zeroing gate (which chops quiet Polish prepositions like
    'w', 'z', 's' and trailing syllables), this keeps full gain for 220 ms after
    speech and smoothly attenuates background noise only during sustained silence.
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        *,
        gain: float = 1.0,
        noise_gate: float = 0.001,
        auto_gain: bool = True,
        highpass_hz: float = 80.0,
        soft_gate: bool = True,
        hang_seconds: float = 0.22,
        target_rms: float = 0.095,
    ):
        self.sample_rate = max(8000, int(sample_rate))
        self.gain = max(0.5, min(3.0, float(gain)))
        self.noise_gate = max(0.0, min(0.08, float(noise_gate)))
        self.auto_gain = bool(auto_gain)
        self.soft_gate = bool(soft_gate)
        self.highpass_hz = max(0.0, float(highpass_hz))
        self.hang_samples = max(0, int(self.sample_rate * max(0.0, float(hang_seconds))))
        self.target_rms = max(0.03, min(0.25, float(target_rms)))

        # Vectorized moving-average high-pass state (removes DC offset & <80 Hz rumble in O(N)).
        self._hp_window = (
            max(8, int(round(self.sample_rate / (2.0 * self.highpass_hz))))
            if self.highpass_hz > 0
            else 0
        )
        self._hp_tail = np.zeros(max(0, self._hp_window - 1), dtype=np.float32)

        self._hang_remaining = 0
        self._gate_gain = 1.0
        self._speech_rms_ema = self.target_rms
        self._agc_gain = 1.0
        self._peak_input = 0.0
        self._clipped_frames = 0
        self._total_frames = 0
        self._speech_frames = 0
        self._speech_rms_sum = 0.0

    def reset(self) -> None:
        if self._hp_window > 1:
            self._hp_tail.fill(0.0)
        self._hang_remaining = 0
        self._gate_gain = 1.0
        self._speech_rms_ema = self.target_rms
        self._agc_gain = 1.0
        self._peak_input = 0.0
        self._clipped_frames = 0
        self._total_frames = 0
        self._speech_frames = 0
        self._speech_rms_sum = 0.0

    def health_snapshot(self) -> AudioHealthSnapshot:
        avg_speech = (self._speech_rms_sum / self._speech_frames) if self._speech_frames > 0 else 0.0
        return AudioHealthSnapshot(
            peak=self._peak_input,
            clipped_frames=self._clipped_frames,
            total_frames=self._total_frames,
            speech_frames=self._speech_frames,
            avg_speech_rms=avg_speech,
            agc_gain=self._agc_gain,
        )

    def _apply_highpass(self, mono: np.ndarray) -> np.ndarray:
        win = self._hp_window
        if win <= 1 or mono.size == 0:
            return mono
        combined = np.concatenate((self._hp_tail, mono))
        cs = np.empty(combined.size + 1, dtype=np.float64)
        cs[0] = 0.0
        np.cumsum(combined, dtype=np.float64, out=cs[1:])
        lowpass = (cs[win:] - cs[:-win]) / float(win)
        filtered = (mono.astype(np.float64) - lowpass).astype(np.float32)
        if combined.size >= win - 1:
            self._hp_tail = combined[-(win - 1):].astype(np.float32, copy=True)
        return filtered

    def process(self, frame: np.ndarray) -> tuple[np.ndarray, float]:
        """Condition one mono float32 frame and return ``(processed_frame, input_rms)``."""
        mono = np.asarray(frame, dtype=np.float32).reshape(-1).copy()
        if mono.size == 0:
            return mono, 0.0

        pre_peak = float(np.max(np.abs(mono)))
        if self._hp_window > 1:
            mono = self._apply_highpass(mono)

        rms = float(np.sqrt(np.mean(mono * mono)))
        raw_peak = max(pre_peak, float(np.max(np.abs(mono))))
        self._total_frames += 1
        if raw_peak > self._peak_input:
            self._peak_input = raw_peak
        if raw_peak >= 0.96:
            self._clipped_frames += 1
        if rms >= max(self.noise_gate * 2.0, 0.005):
            self._speech_frames += 1
            self._speech_rms_sum += rms

        # Soft hang-time expander vs legacy hard gate.
        if self.noise_gate > 0.0:
            if not self.soft_gate:
                if rms < self.noise_gate:
                    mono.fill(0.0)
                    return mono, rms
            else:
                if rms >= self.noise_gate:
                    self._hang_remaining = self.hang_samples
                    target_gate = 1.0
                elif self._hang_remaining > 0:
                    self._hang_remaining = max(0, self._hang_remaining - mono.size)
                    target_gate = 1.0
                else:
                    # Gently attenuate sustained background noise without hard-cutting to digital zero.
                    ratio = rms / max(self.noise_gate, 1e-6)
                    target_gate = max(0.14, min(1.0, 0.14 + 0.86 * (ratio * ratio)))
                # Smooth gain transition across the frame to avoid click artifacts.
                start_g = self._gate_gain
                self._gate_gain = start_g + (target_gate - start_g) * (0.65 if target_gate > start_g else 0.35)
                if self._gate_gain < 0.999 or start_g < 0.999:
                    ramp = np.linspace(start_g, self._gate_gain, mono.size, dtype=np.float32)
                    mono *= ramp

        # Gentle speech-only AGC so quiet endings of Polish sentences remain intelligible.
        total_gain = self.gain
        if self.auto_gain:
            speech_floor = max(self.noise_gate * 2.2, 0.0065)
            if rms >= speech_floor:
                # Track speech loudness smoothly; react faster to loud peaks than quiet dips.
                alpha = 0.22 if rms > self._speech_rms_ema else 0.08
                self._speech_rms_ema = (1.0 - alpha) * self._speech_rms_ema + alpha * rms
                desired_agc = max(0.65, min(2.8, self.target_rms / max(self._speech_rms_ema, 0.015)))
                self._agc_gain = 0.82 * self._agc_gain + 0.18 * desired_agc
            total_gain = self.gain * self._agc_gain

        if abs(total_gain - 1.0) > 1e-4:
            mono *= np.float32(total_gain)

        if self.soft_gate or self.auto_gain:
            mono = _soft_limit(mono)
        else:
            np.clip(mono, -1.0, 1.0, out=mono)

        return mono, rms


@dataclass(frozen=True)
class SpeechFrameDecision:
    is_speech: bool
    probability: float
    rms: float
    using_neural_vad: bool = False


SpeechFrame = SpeechFrameDecision


@dataclass(frozen=True)
class CalibrationResult:
    noise_floor_rms: float
    recommended_gate: float
    peak_rms: float
    description: str


class _SileroStreamBackend:
    """Streaming 512-sample wrapper around faster-whisper's bundled Silero VAD ONNX session."""

    def __init__(self, session):
        self._session = session
        input_names = {inp.name for inp in session.get_inputs()}
        if {"input", "h", "c"}.issubset(input_names):
            self._schema = "v6"
        elif {"input", "state"}.issubset(input_names):
            self._schema = "v5"
        else:
            raise ValueError(f"Unsupported Silero VAD ONNX input schema: {sorted(input_names)}")
        self._sr_input = "sr" in input_names
        self._sr_val = np.array(16000, dtype=np.int64)
        self.reset()

    def reset(self) -> None:
        self._pending = np.empty(0, dtype=np.float32)
        self._context = np.zeros(_SILERO_CONTEXT_SAMPLES, dtype=np.float32)
        self._h = np.zeros((1, 1, 128), dtype=np.float32)
        self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._last_prob = 0.0

    def score(self, samples: np.ndarray) -> float:
        if samples.size == 0:
            return self._last_prob
        buf = np.concatenate((self._pending, samples)) if self._pending.size else samples
        pos = 0
        max_prob = -1.0
        n = buf.size
        while pos + _SILERO_WINDOW_SAMPLES <= n:
            chunk = buf[pos : pos + _SILERO_WINDOW_SAMPLES]
            pos += _SILERO_WINDOW_SAMPLES
            if self._schema == "v6":
                window = np.concatenate((self._context, chunk)).reshape(1, -1).astype(np.float32, copy=False)
                self._context = chunk[-_SILERO_CONTEXT_SAMPLES:].copy()
                out, self._h, self._c = self._session.run(
                    None,
                    {"input": window, "h": self._h, "c": self._c},
                )
            else:
                window = np.concatenate((self._context, chunk)).reshape(1, -1).astype(np.float32, copy=False)
                self._context = chunk[-_SILERO_CONTEXT_SAMPLES:].copy()
                feeds = {"input": window, "state": self._state}
                if self._sr_input:
                    feeds["sr"] = self._sr_val
                out, self._state = self._session.run(None, feeds)
            prob = float(np.asarray(out).reshape(-1)[0])
            if prob > max_prob:
                max_prob = prob
        self._pending = buf[pos:].copy() if pos < n else np.empty(0, dtype=np.float32)
        if max_prob >= 0.0:
            self._last_prob = max(0.0, min(1.0, max_prob))
        return self._last_prob


class _AdaptiveEnergyBackend:
    """Adaptive noise-floor fallback VAD when ONNX Silero VAD is unavailable."""

    def __init__(self, noise_gate: float = 0.001):
        self.base_floor = max(0.0012, float(noise_gate))
        self.reset()

    def reset(self) -> None:
        self._noise_floor = self.base_floor
        self._seen_frames = 0

    def score(self, samples: np.ndarray, rms: float, in_speech: bool) -> float:
        self._seen_frames += 1
        # Adapt noise floor slowly downward always, and upward only when quiet.
        if rms < self._noise_floor:
            self._noise_floor = max(0.0008, 0.85 * self._noise_floor + 0.15 * rms)
        elif not in_speech and rms < self._noise_floor * 2.1:
            self._noise_floor = min(0.03, 0.96 * self._noise_floor + 0.04 * rms)

        start_ref = max(0.006, self._noise_floor * 2.6)
        cont_ref = max(0.0038, self._noise_floor * 1.7)
        if rms >= start_ref:
            ratio = min(4.0, rms / max(start_ref, 1e-6))
            return min(1.0, 0.55 + 0.45 * ((ratio - 1.0) / 3.0))
        if rms >= cont_ref:
            span = max(1e-6, start_ref - cont_ref)
            return 0.28 + 0.27 * ((rms - cont_ref) / span)
        return max(0.0, 0.25 * (rms / max(cont_ref, 1e-6)))


class SpeechActivityDetector:
    """Hysteresis speech detector powered by bundled Silero VAD ONNX with adaptive fallback."""

    def __init__(
        self,
        sample_rate: int = 16000,
        *,
        noise_gate: float = 0.001,
        use_silero: bool = True,
        prefer_neural: bool | None = None,
        silero_session=None,
        start_threshold: float = 0.42,
        continue_threshold: float = 0.22,
        hangover_seconds: float = 0.14,
    ):
        self.sample_rate = int(sample_rate)
        self.start_threshold = float(start_threshold)
        self.continue_threshold = float(continue_threshold)
        self.hangover_samples = max(0, int(self.sample_rate * max(0.0, float(hangover_seconds))))
        self._adaptive = _AdaptiveEnergyBackend(noise_gate=noise_gate)
        self._silero: _SileroStreamBackend | None = None
        want_silero = use_silero if prefer_neural is None else bool(prefer_neural)
        if silero_session is not None or want_silero:
            session = silero_session if silero_session is not None else _get_silero_session()
            if session is not None:
                try:
                    self._silero = _SileroStreamBackend(session)
                except Exception:
                    self._silero = None
        self._in_speech = False
        self._hangover_remaining = 0

    @property
    def using_neural_vad(self) -> bool:
        return self._silero is not None

    @property
    def backend_name(self) -> str:
        return "silero-onnx" if self._silero is not None else "adaptive-energy"

    def reset(self) -> None:
        self._in_speech = False
        self._hangover_remaining = 0
        self._adaptive.reset()
        if self._silero is not None:
            self._silero.reset()

    def process(self, frame: np.ndarray) -> SpeechFrameDecision:
        samples = np.asarray(frame, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            return SpeechFrameDecision(self._in_speech, 0.0, 0.0, self.using_neural_vad)
        rms = float(np.sqrt(np.mean(samples * samples)))

        using_neural = False
        if self._silero is not None:
            try:
                prob = self._silero.score(samples)
                using_neural = True
            except Exception:
                # Fall back seamlessly if ONNX runtime encounters an unexpected error.
                self._silero = None
                prob = self._adaptive.score(samples, rms, self._in_speech)
        else:
            prob = self._adaptive.score(samples, rms, self._in_speech)

        if not self._in_speech:
            if prob >= self.start_threshold:
                self._in_speech = True
                self._hangover_remaining = self.hangover_samples
        else:
            if prob >= self.continue_threshold:
                self._hangover_remaining = self.hangover_samples
            elif self._hangover_remaining > 0:
                self._hangover_remaining = max(0, self._hangover_remaining - samples.size)
            else:
                self._in_speech = False

        return SpeechFrameDecision(
            is_speech=self._in_speech,
            probability=prob,
            rms=rms,
            using_neural_vad=using_neural,
        )


def calibrate_noise_floor(
    audio: np.ndarray | Iterable[np.ndarray],
    *,
    sample_rate: int = 16000,
) -> CalibrationResult:
    """Compute a gentle, safe noise_gate from 2–3 seconds of room ambient audio.

    Accepts either a contiguous 1D numpy float32 sample array (split internally
    into 50 ms frames) or an iterable of audio frames. Uses the 75th percentile
    frame RMS so brief desk clicks do not inflate the threshold.
    """
    frame_size = max(160, int(int(sample_rate) * 0.05))
    rms_values: list[float] = []
    if isinstance(audio, np.ndarray):
        flat = np.asarray(audio, dtype=np.float32).reshape(-1)
        for start in range(0, flat.size, frame_size):
            chunk = flat[start : start + frame_size]
            if chunk.size < frame_size // 4:
                continue
            centered = chunk - float(np.mean(chunk))
            rms_values.append(float(np.sqrt(np.mean(centered * centered))))
    else:
        for frame in audio:
            arr = np.asarray(frame, dtype=np.float32).reshape(-1)
            if arr.size == 0:
                continue
            centered = arr - float(np.mean(arr))
            rms_values.append(float(np.sqrt(np.mean(centered * centered))))

    if not rms_values:
        return CalibrationResult(
            noise_floor_rms=0.0,
            recommended_gate=0.002,
            peak_rms=0.0,
            description="Brak próbek — pozostawiono bezpieczny próg 0.002.",
        )

    p75 = float(np.percentile(rms_values, 75))
    peak = float(max(rms_values))
    # Keep recommended threshold conservative so quiet Polish consonants are never clipped.
    recommended = round(max(0.001, min(0.025, p75 * 1.45)), 3)
    if recommended <= 0.002:
        label = f"Cichy pokój (szum {p75:.4f}) → ustawiono bramkę {recommended:.3f}"
    elif recommended <= 0.007:
        label = f"Umiarkowany szum tła ({p75:.4f}) → ustawiono bramkę {recommended:.3f}"
    else:
        label = f"Głośniejsze otoczenie ({p75:.4f}) → ustawiono bramkę {recommended:.3f}"
    return CalibrationResult(
        noise_floor_rms=p75,
        recommended_gate=recommended,
        peak_rms=peak,
        description=label,
    )
