"""Local CPU-only Faster-Whisper engine, independent from the desktop UI."""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path


class SpeechEngine:
    def __init__(self, model_name: str = "tiny", cpu_threads: int | None = None):
        self.model_name = model_name
        default_threads = min(8, os.cpu_count() or 2) if model_name == "large-v3-turbo" else max(1, min(4, (os.cpu_count() or 2) - 1))
        self.cpu_threads = cpu_threads or default_threads
        # Tiny is used for fast live previews; Large Turbo already has strong
        # capacity and uses greedy decoding to avoid spending CPU on extra beams.
        self.beam_size = 1 if model_name in {"tiny", "large-v3-turbo"} else 5
        self._model = None
        self._lock = threading.RLock()
        self._error: Exception | None = None

    @property
    def ready(self) -> bool:
        return self._model is not None

    @property
    def error(self) -> Exception | None:
        return self._error

    def load(self) -> None:
        """Load weights on the caller's thread; call from a background worker."""
        with self._lock:
            if self._model is not None:
                return
            try:
                from faster_whisper import WhisperModel
                model_source = self.model_name
                if getattr(sys, "frozen", False) and self.model_name == "tiny":
                    bundled = Path(sys._MEIPASS) / "assets" / "models" / "tiny"
                    if (bundled / "model.bin").is_file():
                        model_source = str(bundled)
                self._model = WhisperModel(
                    model_source,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=self.cpu_threads,
                    num_workers=1,
                )
                self._error = None
            except Exception as exc:
                self._error = exc
                raise

    def unload(self) -> None:
        """Release model weights before a benchmark loads another model."""
        with self._lock:
            self._model = None
            self._error = None

    def transcribe(self, audio, language: str | None = "pl", vad_filter: bool = True,
                   context_terms: list[str] | None = None) -> str:
        if audio is None or len(audio) == 0:
            return ""
        with self._lock:
            if self._model is None:
                self.load()
            prompts = {
                "pl": "Polska transkrypcja dyktowanej wypowiedzi. Zachowaj polskie słowa, znaki diakrytyczne i naturalną interpunkcję; nie tłumacz.",
                "en": "English transcription of the spoken words. Preserve natural punctuation and do not translate.",
            }
            prompt = prompts.get(language, "Transcribe exactly in the language spoken; preserve natural punctuation and do not translate.")
            terms = []
            for term in context_terms or []:
                term = " ".join(str(term).split())
                if term and term.casefold() not in {item.casefold() for item in terms}:
                    if sum(len(item) for item in terms) + len(term) > 180:
                        break
                    terms.append(term)
                if len(terms) >= 12:
                    break
            if terms:
                if language == "pl":
                    prompt += " Możliwe nazwy i terminy: " + ", ".join(terms) + "."
                else:
                    prompt += " Possible names and terms: " + ", ".join(terms) + "."
            segments, _info = self._model.transcribe(
                audio,
                language=language,
                # Use beam search (5) for base/small and greedy decoding (1) for tiny/large-v3-turbo.
                beam_size=self.beam_size,
                best_of=self.beam_size,
                temperature=0.0,
                initial_prompt=prompt,
                vad_filter=vad_filter,
                vad_parameters={"min_silence_duration_ms": 350, "speech_pad_ms": 180},
                condition_on_previous_text=False,
            )
            return " ".join(segment.text.strip() for segment in segments).strip()
