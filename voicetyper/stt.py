"""Local offline speech-to-text engine supporting Faster-Whisper and ONNX Parakeet TDT v3."""
from __future__ import annotations

import ctypes
import os
import sys
import threading
from pathlib import Path

import numpy as np

from .logging_setup import ensure_stdio_streams
from .runtime_guards import install_frozen_metadata_guard

PARAKEET_MODEL_ID = "parakeet-v3"
PARAKEET_ONNX_NAME = "nemo-parakeet-tdt-0.6b-v3"
GROQ_MODEL_ID = "groq-turbo"
DEEPGRAM_MODEL_ID = "deepgram-nova3"
SAMPLE_RATE = 16000
_PARAKEET_MAX_WINDOW_SAMPLES = SAMPLE_RATE * 20
_PARAKEET_SPLIT_THRESHOLD_SAMPLES = SAMPLE_RATE * 22
_SILENCE_PEAK_THRESHOLD = 1e-4


def _prepare_model_download_env() -> None:
    """Ensure model downloaders (huggingface_hub/tqdm) work when console=False sets stdout/stderr to None."""
    ensure_stdio_streams()
    install_frozen_metadata_guard()
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ.setdefault("TQDM_DISABLE", "1")
    try:
        from huggingface_hub.utils import disable_progress_bars

        disable_progress_bars()
    except Exception:
        pass


def optimal_cpu_threads(logical_cpus: int | None = None) -> int:
    """Choose an optimal thread count for CTranslate2 and ONNX Runtime on CPU.

    Uses all cores on 1–4 thread CPUs, up to 6 on 5–8 thread CPUs, and targets
    physical cores (capped at 8) on larger SMT/HT CPUs to avoid thread contention.
    """
    logical = int(logical_cpus if logical_cpus is not None else (os.cpu_count() or 2))
    if logical <= 4:
        return max(1, logical)
    if logical <= 8:
        return min(6, logical)
    return max(4, min(8, logical // 2))


def _cuda_runtime_available() -> bool:
    """Return True only when both a CUDA GPU and CUDA 12 cuBLAS runtime are present."""
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() <= 0:
            return False
    except Exception:
        return False
    if sys.platform == "win32":
        for dll_name in ("cublas64_12.dll", "cublasLt64_12.dll"):
            try:
                ctypes.WinDLL(dll_name)
            except OSError:
                return False
    return True


def _format_context_prompt(language: str | None, context_terms: list[str] | None) -> str | None:
    """Build a compact Whisper initial_prompt only when user dictionary terms exist.

    Passing a long generic instruction prompt on every short dictation wastes
    decoder prefill compute and can leak prompt phrases on quiet chunks; Whisper
    already enforces the language via the explicit ``language`` token.
    """
    terms: list[str] = []
    seen: set[str] = set()
    for term in context_terms or []:
        cleaned = " ".join(str(term).split())
        folded = cleaned.casefold()
        if cleaned and folded not in seen:
            if sum(len(item) for item in terms) + len(cleaned) > 160:
                break
            terms.append(cleaned)
            seen.add(folded)
        if len(terms) >= 12:
            break
    if not terms:
        return None
    joined = ", ".join(terms)
    if language == "pl":
        return f"Nazwy i terminy: {joined}."
    return f"Names and terms: {joined}."


def _split_long_audio(samples: np.ndarray, window_samples: int = _PARAKEET_MAX_WINDOW_SAMPLES) -> list[np.ndarray]:
    """Split long audio at low-energy boundaries so ONNX memory stays bounded."""
    if samples.size <= _PARAKEET_SPLIT_THRESHOLD_SAMPLES:
        return [samples]
    chunks: list[np.ndarray] = []
    search_window = int(SAMPLE_RATE * 2.0)
    step = int(SAMPLE_RATE * 0.05)
    pos = 0
    total = samples.size
    while pos < total:
        end = min(total, pos + window_samples)
        if end < total:
            search_start = max(pos + window_samples // 2, end - search_window)
            best_cut = end
            best_energy = float("inf")
            for candidate in range(search_start, end - step + 1, step):
                seg = samples[candidate : candidate + step]
                energy = float(np.mean(seg * seg))
                if energy < best_energy:
                    best_energy = energy
                    best_cut = candidate + step // 2
            end = best_cut
        part = samples[pos:end]
        if part.size > 0:
            chunks.append(part)
        pos = end
    return chunks


class SpeechEngine:
    def __init__(self, model_name: str = "tiny", cpu_threads: int | None = None, api_key: str = ""):
        self.model_name = model_name
        self.cpu_threads = int(cpu_threads) if cpu_threads else optimal_cpu_threads()
        self.api_key = (api_key or "").strip()
        # Greedy single-beam decoding with temperature=0.0 cuts CPU decode time
        # ~3-4x on base/small compared to beam_size=5 with minimal WER impact.
        self.beam_size = 1
        self._model = None
        if model_name == PARAKEET_MODEL_ID:
            self._engine_kind = "onnx_asr"
        elif model_name == GROQ_MODEL_ID:
            self._engine_kind = "groq_cloud"
        elif model_name == DEEPGRAM_MODEL_ID:
            self._engine_kind = "deepgram_ws"
        else:
            self._engine_kind = "whisper"
        self._device = "cloud" if self._engine_kind in ("groq_cloud", "deepgram_ws") else "cpu"
        self._lock = threading.RLock()
        self._error: Exception | None = None

    @property
    def ready(self) -> bool:
        return self._model is not None

    @property
    def error(self) -> Exception | None:
        return self._error

    @property
    def is_fast_linear_encoder(self) -> bool:
        """True for engines whose compute scales linearly with audio length (no 30 s padding)."""
        return self._engine_kind in ("onnx_asr", "groq_cloud", "deepgram_ws")

    @property
    def is_cloud(self) -> bool:
        return self._engine_kind in ("groq_cloud", "deepgram_ws")

    @property
    def is_streaming_websocket(self) -> bool:
        return self._engine_kind == "deepgram_ws"

    @property
    def backend_label(self) -> str:
        if self._engine_kind == "groq_cloud":
            return "Chmura · Groq LPU (~0,15 s)"
        if self._engine_kind == "deepgram_ws":
            return "Chmura · Deepgram Nova-3 WebSocket (~0,15 s)"
        if self._device == "cuda":
            return "GPU · CUDA"
        if self._device == "dml":
            return "GPU · DirectML"
        n = self.cpu_threads
        unit = "wątek" if n == 1 else ("wątki" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "wątków")
        return f"CPU · {n} {unit} · INT8"

    def _load_groq(self) -> None:
        if not self.api_key:
            raise ValueError("Brak klucza Groq API. Wklej bezpłatny klucz w Ustawieniach → Model mowy.")
        self._model = "groq"
        self._device = "cloud"
        self._engine_kind = "groq_cloud"

    def _load_deepgram(self) -> None:
        if not self.api_key:
            raise ValueError("Brak klucza Deepgram API. Wklej klucz z console.deepgram.com w Ustawieniach.")
        self._model = "deepgram"
        self._device = "cloud"
        self._engine_kind = "deepgram_ws"

    def _load_parakeet(self) -> None:
        _prepare_model_download_env()
        import onnx_asr
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = self.cpu_threads
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        try:
            # Disable CPU spin-waiting so audio capture and UI threads stay responsive
            # while live streaming runs rapid short-window inferences.
            options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        except Exception:
            pass

        available = list(ort.get_available_providers())
        providers: list[str] = []
        device = "cpu"
        if "CUDAExecutionProvider" in available and _cuda_runtime_available():
            providers.append("CUDAExecutionProvider")
            device = "cuda"
        elif "DmlExecutionProvider" in available:
            providers.append("DmlExecutionProvider")
            device = "dml"
        providers.append("CPUExecutionProvider")

        try:
            self._model = onnx_asr.load_model(
                PARAKEET_ONNX_NAME,
                quantization="int8",
                sess_options=options,
                providers=providers,
            )
            self._device = device
        except Exception:
            if device == "cpu":
                raise
            self._model = onnx_asr.load_model(
                PARAKEET_ONNX_NAME,
                quantization="int8",
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
            self._device = "cpu"
        self._engine_kind = "onnx_asr"

    def _load_whisper(self, force_cpu: bool = False) -> None:
        _prepare_model_download_env()
        from faster_whisper import WhisperModel

        model_source = self.model_name
        if getattr(sys, "frozen", False) and self.model_name == "tiny":
            for root in (
                Path(getattr(sys, "_MEIPASS", "")),
                Path(sys.executable).resolve().parent,
                Path(sys.executable).resolve().parent / "_internal",
            ):
                if not str(root):
                    continue
                bundled = root / "assets" / "models" / "tiny"
                if (bundled / "model.bin").is_file():
                    model_source = str(bundled)
                    break

        if not force_cpu and _cuda_runtime_available():
            try:
                self._model = WhisperModel(
                    model_source,
                    device="cuda",
                    compute_type="int8_float16",
                    num_workers=1,
                )
                self._device = "cuda"
                self._engine_kind = "whisper"
                return
            except Exception:
                pass

        self._model = WhisperModel(
            model_source,
            device="cpu",
            compute_type="int8",
            cpu_threads=self.cpu_threads,
            num_workers=1,
        )
        self._device = "cpu"
        self._engine_kind = "whisper"

    def load(self) -> None:
        """Load weights on the caller's thread; call from a background worker."""
        with self._lock:
            if self._model is not None:
                return
            _prepare_model_download_env()
            try:
                if self.model_name == PARAKEET_MODEL_ID:
                    self._load_parakeet()
                elif self.model_name == GROQ_MODEL_ID:
                    self._load_groq()
                elif self.model_name == DEEPGRAM_MODEL_ID:
                    self._load_deepgram()
                else:
                    self._load_whisper()
                self._error = None
            except Exception as exc:
                self._error = exc
                raise

    def warmup(self) -> None:
        """Run a tiny dummy decode after loading so the first real dictation has zero JIT lag."""
        with self._lock:
            if self._model is None or self.is_cloud:
                return
            try:
                sample = np.full(int(SAMPLE_RATE * 0.35), 0.0005, dtype=np.float32)
                if self._engine_kind == "onnx_asr":
                    self._model.recognize(sample, sample_rate=SAMPLE_RATE)
                else:
                    segments, _info = self._model.transcribe(
                        sample,
                        language="pl",
                        beam_size=1,
                        best_of=1,
                        temperature=0.0,
                        without_timestamps=True,
                        vad_filter=False,
                        condition_on_previous_text=False,
                    )
                    for _ in segments:
                        break
            except Exception:
                pass

    def unload(self) -> None:
        """Release model weights before switching or benchmarking another model."""
        with self._lock:
            self._model = None
            self._error = None

    def _transcribe_groq(
        self,
        samples: np.ndarray,
        language: str | None,
        context_terms: list[str] | None,
    ) -> str:
        from .cloud_stt import transcribe_groq

        prompt = _format_context_prompt(language, context_terms)
        return transcribe_groq(
            samples,
            self.api_key,
            language=language,
            prompt=prompt,
            sample_rate=SAMPLE_RATE,
        )

    def _transcribe_deepgram(self, samples: np.ndarray, language: str | None) -> str:
        from .cloud_stt import transcribe_deepgram_http

        return transcribe_deepgram_http(
            samples,
            self.api_key,
            language=language,
            sample_rate=SAMPLE_RATE,
        )

    def _transcribe_parakeet(self, samples: np.ndarray) -> str:
        parts: list[str] = []
        for window in _split_long_audio(samples):
            result = self._model.recognize(window, sample_rate=SAMPLE_RATE)
            text = str(result or "").strip()
            if text:
                parts.append(text)
        return " ".join(parts).strip()

    def _transcribe_whisper(
        self,
        audio,
        language: str | None,
        vad_filter: bool,
        context_terms: list[str] | None,
        beam_size: int | None = None,
    ) -> str:
        prompt = _format_context_prompt(language, context_terms)
        effective_beam = max(1, int(beam_size)) if beam_size is not None else self.beam_size
        options = {
            "language": language,
            "beam_size": effective_beam,
            "best_of": effective_beam,
            "temperature": 0.0,
            "without_timestamps": True,
            "initial_prompt": prompt,
            "vad_filter": vad_filter,
            "vad_parameters": {"min_silence_duration_ms": 600, "speech_pad_ms": 300},
            "condition_on_previous_text": False,
            "no_speech_threshold": 0.6,
            "log_prob_threshold": -1.0,
        }
        try:
            segments, _info = self._model.transcribe(audio, **options)
            return " ".join(segment.text.strip() for segment in segments).strip()
        except Exception:
            if self._device != "cuda":
                raise
            # Recover transparently to CPU if CUDA runtime libraries fail at decode time.
            self._model = None
            self._load_whisper(force_cpu=True)
            segments, _info = self._model.transcribe(audio, **options)
            return " ".join(segment.text.strip() for segment in segments).strip()

    def transcribe(
        self,
        audio,
        language: str | None = "pl",
        vad_filter: bool = True,
        context_terms: list[str] | None = None,
        beam_size: int | None = None,
    ) -> str:
        if audio is None or len(audio) == 0:
            return ""
        samples = np.asarray(audio, dtype=np.float32).reshape(-1)
        if samples.size == 0 or float(np.max(np.abs(samples))) < _SILENCE_PEAK_THRESHOLD:
            return ""
        with self._lock:
            if self._model is None:
                self.load()
            if self._engine_kind == "onnx_asr":
                return self._transcribe_parakeet(samples)
            if self._engine_kind == "groq_cloud":
                return self._transcribe_groq(samples, language, context_terms)
            if self._engine_kind == "deepgram_ws":
                return self._transcribe_deepgram(samples, language)
            return self._transcribe_whisper(
                audio,
                language,
                vad_filter,
                context_terms,
                beam_size=beam_size,
            )
