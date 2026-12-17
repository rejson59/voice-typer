"""Incremental pause-based speech chunking and background streaming transcription."""
from __future__ import annotations

import queue
import threading
from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass
class ChunkDecision:
    ready_chunk: np.ndarray | None = None
    should_auto_stop: bool = False
    silence_progress: float = 0.0


class SpeechChunker:
    """Split incoming microphone frames on natural pauses for low-latency transcription.

    Thread-safe: ``feed`` may be called from the PortAudio callback thread while
    ``flush`` is called from the UI thread when recording ends.
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        noise_gate: float = 0.002,
        pause_seconds: float = 0.55,
        min_chunk_seconds: float = 1.2,
        max_chunk_seconds: float = 14.0,
        pre_roll_seconds: float = 0.25,
        post_roll_seconds: float = 0.20,
        auto_stop_silence_seconds: float | None = None,
        enable_chunking: bool = True,
        vad=None,
    ):
        self.sample_rate = int(sample_rate)
        self.noise_gate = max(0.0, float(noise_gate))
        self.speech_start_rms = max(0.008, self.noise_gate * 2.5)
        self.speech_continue_rms = max(0.005, self.noise_gate * 1.8)
        self.pause_samples = max(1, int(self.sample_rate * pause_seconds))
        self.min_chunk_samples = max(1, int(self.sample_rate * min_chunk_seconds))
        self.max_chunk_samples = max(self.min_chunk_samples, int(self.sample_rate * max_chunk_seconds))
        self.pre_roll_samples = max(0, int(self.sample_rate * pre_roll_seconds))
        self.post_roll_samples = max(0, int(self.sample_rate * post_roll_seconds))
        self.min_final_speech_samples = max(1, int(self.sample_rate * 0.08))
        self.auto_stop_samples = (
            max(1, int(self.sample_rate * float(auto_stop_silence_seconds)))
            if auto_stop_silence_seconds is not None and auto_stop_silence_seconds > 0
            else None
        )
        self.enable_chunking = bool(enable_chunking)
        self._vad = vad

        self._lock = threading.Lock()
        self._pre_roll: deque[np.ndarray] = deque()
        self._pre_roll_count = 0
        self._active_frames: list[np.ndarray] = []
        self._active_count = 0
        self._speech_count = 0
        self._silence_count = 0
        self._in_speech = False
        self._had_any_speech = False
        self._emitted_chunks = 0
        self._auto_stop_triggered = False

        # Fallback buffer captures audio before any chunk is emitted so very quiet
        # microphones (below speech_start_rms but above noise_gate) are never lost.
        self._fallback_frames: list[np.ndarray] = []
        self._fallback_count = 0
        self._fallback_has_signal = False
        self._fallback_limit = self.sample_rate * 45

        self._archive_frames: deque[np.ndarray] = deque()
        self._archive_count = 0
        self._archive_limit = self.sample_rate * 60

    @property
    def emitted_chunks(self) -> int:
        with self._lock:
            return self._emitted_chunks

    def _append_pre_roll(self, frame: np.ndarray) -> None:
        if self.pre_roll_samples <= 0:
            return
        self._pre_roll.append(frame)
        self._pre_roll_count += len(frame)
        while self._pre_roll and self._pre_roll_count - len(self._pre_roll[0]) >= self.pre_roll_samples:
            dropped = self._pre_roll.popleft()
            self._pre_roll_count -= len(dropped)

    def _record_fallback(self, frame: np.ndarray, rms: float) -> None:
        if self._emitted_chunks > 0:
            return
        if rms > max(self.noise_gate, 0.0005):
            self._fallback_has_signal = True
        self._fallback_frames.append(frame)
        self._fallback_count += len(frame)
        while self._fallback_frames and self._fallback_count > self._fallback_limit:
            dropped = self._fallback_frames.pop(0)
            self._fallback_count -= len(dropped)

    def _trim_trailing_silence(self, audio: np.ndarray, silence_samples: int) -> np.ndarray:
        if silence_samples <= self.post_roll_samples or audio.size == 0:
            return audio
        trim = silence_samples - self.post_roll_samples
        if trim >= audio.size:
            return audio[: max(1, self.post_roll_samples)]
        return audio[: audio.size - trim]

    def _split_at_quietest_point(self, audio: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Cut a long uninterrupted monologue at the lowest-energy window in the last 2 seconds."""
        window = max(1, int(self.sample_rate * 0.05))
        search_len = min(audio.size // 2, int(self.sample_rate * 2.0))
        if search_len < window * 2:
            return audio, np.empty(0, dtype=np.float32)
        start = audio.size - search_len
        best_cut = audio.size
        best_energy = float("inf")
        for pos in range(start, audio.size - window + 1, window):
            segment = audio[pos : pos + window]
            energy = float(np.mean(segment * segment))
            if energy < best_energy:
                best_energy = energy
                best_cut = pos + window // 2
        return audio[:best_cut].copy(), audio[best_cut:].copy()

    def _silence_progress(self) -> float:
        if self.auto_stop_samples is None or not self._had_any_speech or self._silence_count <= 0:
            return 0.0
        return min(1.0, float(self._silence_count) / float(self.auto_stop_samples))

    def feed(self, frame: np.ndarray) -> ChunkDecision:
        samples = np.asarray(frame, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            return ChunkDecision()
        if self._vad is not None:
            decision = self._vad.process(samples)
            rms = float(decision.rms)
            is_speech_start = bool(decision.is_speech)
            is_speech_continue = bool(decision.is_speech)
        else:
            rms = float(np.sqrt(np.mean(samples * samples)))
            is_speech_start = rms >= self.speech_start_rms
            is_speech_continue = rms >= self.speech_continue_rms
        ready_chunk: np.ndarray | None = None
        should_auto_stop = False

        with self._lock:
            self._record_fallback(samples, rms)
            self._archive_frames.append(samples)
            self._archive_count += samples.size
            while self._archive_frames and self._archive_count > self._archive_limit:
                self._archive_count -= self._archive_frames.popleft().size
            if not self._in_speech:
                if is_speech_start:
                    self._in_speech = True
                    self._had_any_speech = True
                    self._active_frames = list(self._pre_roll)
                    self._active_count = self._pre_roll_count
                    self._pre_roll.clear()
                    self._pre_roll_count = 0
                    self._active_frames.append(samples)
                    self._active_count += samples.size
                    self._speech_count = samples.size
                    self._silence_count = 0
                else:
                    self._append_pre_roll(samples)
                    if self._had_any_speech:
                        self._silence_count += samples.size
                        if (
                            self.auto_stop_samples is not None
                            and not self._auto_stop_triggered
                            and self._silence_count >= self.auto_stop_samples
                        ):
                            self._auto_stop_triggered = True
                            should_auto_stop = True
                return ChunkDecision(
                    ready_chunk=ready_chunk,
                    should_auto_stop=should_auto_stop,
                    silence_progress=self._silence_progress(),
                )

            # Currently inside an active speech segment.
            self._active_frames.append(samples)
            self._active_count += samples.size
            if is_speech_continue:
                self._speech_count += samples.size
                self._silence_count = 0
            else:
                self._silence_count += samples.size

            if self.enable_chunking:
                if self._silence_count >= self.pause_samples and self._speech_count >= self.min_chunk_samples:
                    combined = np.concatenate(self._active_frames)
                    ready_chunk = self._trim_trailing_silence(combined, self._silence_count)
                    self._active_frames = []
                    self._active_count = 0
                    self._speech_count = 0
                    self._in_speech = False
                    self._emitted_chunks += 1
                    self._fallback_frames.clear()
                    self._fallback_count = 0
                    # Keep _silence_count intact so auto-stop counts total silence
                    # seamlessly across the pause boundary.
                elif self._active_count >= self.max_chunk_samples and self._speech_count >= self.min_chunk_samples:
                    combined = np.concatenate(self._active_frames)
                    head, tail = self._split_at_quietest_point(combined)
                    ready_chunk = head
                    self._emitted_chunks += 1
                    self._fallback_frames.clear()
                    self._fallback_count = 0
                    if tail.size > 0:
                        self._active_frames = [tail]
                        self._active_count = tail.size
                        self._speech_count = tail.size
                        self._silence_count = 0
                    else:
                        self._active_frames = []
                        self._active_count = 0
                        self._speech_count = 0
                        self._silence_count = 0
                        self._in_speech = False

            if (
                self.auto_stop_samples is not None
                and not self._auto_stop_triggered
                and self._had_any_speech
                and self._silence_count >= self.auto_stop_samples
            ):
                self._auto_stop_triggered = True
                should_auto_stop = True

            progress = self._silence_progress()

        return ChunkDecision(
            ready_chunk=ready_chunk,
            should_auto_stop=should_auto_stop,
            silence_progress=progress,
        )

    def flush(self) -> np.ndarray | None:
        """Return any remaining unemitted speech when recording stops."""
        with self._lock:
            result: np.ndarray | None = None
            if self._active_frames and self._speech_count >= self.min_final_speech_samples:
                combined = np.concatenate(self._active_frames)
                result = self._trim_trailing_silence(combined, self._silence_count)
            elif self._emitted_chunks == 0 and self._fallback_has_signal and self._fallback_frames:
                result = np.concatenate(self._fallback_frames)
            self._active_frames = []
            self._active_count = 0
            self._speech_count = 0
            self._silence_count = 0
            self._pre_roll.clear()
            self._pre_roll_count = 0
            self._fallback_frames = []
            self._fallback_count = 0
            self._fallback_has_signal = False
            self._in_speech = False
            return result

    def export_session_audio(self) -> np.ndarray | None:
        """Return up to the last 60 seconds of recorded audio for re-transcription."""
        with self._lock:
            if not self._archive_frames:
                return None
            return np.concatenate(list(self._archive_frames))


class StreamingTranscriber:
    """Serialize chunk transcription on a single worker thread while recording continues."""

    def __init__(
        self,
        engine,
        language: str | None = "pl",
        context_terms: list[str] | None = None,
        on_chunk_ready=None,
        on_finished=None,
        vad_filter: bool = False,
        coalesce_pending: bool = True,
        sample_rate: int = 16000,
    ):
        self.engine = engine
        self.language = language
        self.context_terms = list(context_terms or [])
        self.on_chunk_ready = on_chunk_ready
        self.on_finished = on_finished
        self.vad_filter = bool(vad_filter)
        self.coalesce_pending = bool(coalesce_pending)
        self.sample_rate = int(sample_rate)
        self._max_coalesce_samples = self.sample_rate * 18
        self._coalesce_gap = np.zeros(int(self.sample_rate * 0.12), dtype=np.float32)

        self._queue: queue.Queue[tuple[int, np.ndarray] | None] = queue.Queue()
        self._lock = threading.Lock()
        self._next_index = 0
        self._closed = False
        self._cancelled = False
        self._parts: list[str] = []
        self._error: str = ""
        self._worker = threading.Thread(
            target=self._run,
            name="VoiceTyper-stream-worker",
            daemon=True,
        )
        self._worker.start()

    def submit(self, samples: np.ndarray) -> int | None:
        if samples is None or len(samples) == 0:
            return None
        with self._lock:
            if self._closed or self._cancelled:
                return None
            index = self._next_index
            self._next_index += 1
        self._queue.put((index, samples))
        return index

    def finish_async(self, tail_samples: np.ndarray | None = None) -> None:
        """Enqueue optional trailing audio and signal worker shutdown without blocking."""
        if tail_samples is not None and len(tail_samples) > 0:
            self.submit(tail_samples)
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._queue.put(None)

    def finish(self, tail_samples: np.ndarray | None = None, timeout: float | None = None) -> list[str]:
        """Enqueue optional trailing audio, wait for worker completion, and return chunks."""
        self.finish_async(tail_samples)
        self._worker.join(timeout=timeout)
        with self._lock:
            if self._error and not self._parts:
                raise RuntimeError(self._error)
            return list(self._parts)

    def cancel(self) -> None:
        """Abort remaining queued chunks immediately (e.g. when user presses Escape)."""
        with self._lock:
            self._cancelled = True
            self._closed = True
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        self._queue.put(None)

    def _drain_coalesced(self, first_index: int, first_samples: np.ndarray) -> tuple[int, np.ndarray, bool]:
        """Merge backlogged chunks waiting in the queue into one inference pass.

        Prevents Whisper from paying multiple 30-second encoder passes when two
        short chunks are already queued (for example right as the user releases
        the dictation key).
        """
        if not self.coalesce_pending:
            return first_index, first_samples, False
        buffers = [first_samples]
        total_len = len(first_samples)
        saw_sentinel = False
        deferred: list[tuple[int, np.ndarray]] = []
        while True:
            try:
                nxt = self._queue.get_nowait()
            except queue.Empty:
                break
            if nxt is None:
                saw_sentinel = True
                break
            nxt_index, nxt_samples = nxt
            if total_len + len(self._coalesce_gap) + len(nxt_samples) <= self._max_coalesce_samples:
                buffers.append(self._coalesce_gap)
                buffers.append(nxt_samples)
                total_len += len(self._coalesce_gap) + len(nxt_samples)
            else:
                deferred.append((nxt_index, nxt_samples))
                break
        if deferred:
            # Re-queue items that didn't fit while preserving FIFO order.
            rest: list[tuple[int, np.ndarray] | None] = list(deferred)
            while True:
                try:
                    rest.append(self._queue.get_nowait())
                except queue.Empty:
                    break
            if saw_sentinel:
                rest.append(None)
                saw_sentinel = False
            for entry in rest:
                self._queue.put(entry)
        merged = buffers[0] if len(buffers) == 1 else np.concatenate(buffers)
        return first_index, merged, saw_sentinel

    def _run(self) -> None:
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    break
                with self._lock:
                    if self._cancelled:
                        break
                index, samples = item
                index, samples, saw_sentinel = self._drain_coalesced(index, samples)
                # Pre-trimmed chunks from SpeechChunker skip redundant Silero VAD
                # unless the merged segment is long (> 12 s) or VAD was requested.
                use_vad = self.vad_filter or len(samples) > self.sample_rate * 12
                try:
                    text = self.engine.transcribe(
                        samples,
                        language=self.language,
                        vad_filter=use_vad,
                        context_terms=self.context_terms,
                    )
                except Exception as exc:
                    with self._lock:
                        if not self._error:
                            self._error = str(exc)
                    if saw_sentinel:
                        break
                    continue
                with self._lock:
                    if self._cancelled:
                        break
                    cleaned = text.strip()
                    if cleaned:
                        self._parts.append(cleaned)
                if cleaned and self.on_chunk_ready is not None:
                    self.on_chunk_ready(index, cleaned)
                if saw_sentinel:
                    break
        finally:
            with self._lock:
                cancelled = self._cancelled
                error = self._error
            if not cancelled and self.on_finished is not None:
                self.on_finished(error)


def join_chunk_transcripts(parts: list[str]) -> str:
    """Join raw or cleaned chunk transcripts cleanly without mangling line breaks."""
    result = ""
    for raw in parts:
        piece = raw.strip(" ")
        if not piece:
            continue
        if not result:
            result = piece
            continue
        if result.endswith(("\n", "\t", " ")) or piece.startswith(("\n", ".", ",", "!", "?", ";", ":", ")")):
            result += piece
        else:
            result += " " + piece
    return result


def format_incremental_paste(previous_text: str, next_piece: str, format_mode: str = "plain") -> str:
    """Format the next chunk for live insertion so spacing matches the already pasted text."""
    piece = next_piece
    if not piece or not piece.strip():
        return ""
    if not previous_text:
        return piece
    if format_mode == "bullets":
        return piece if previous_text.endswith("\n") or piece.startswith("\n") else "\n" + piece
    if previous_text.endswith(("\n", "\t", " ")) or piece.startswith(("\n", " ", ".", ",", "!", "?", ";", ":", ")")):
        return piece
    return " " + piece
