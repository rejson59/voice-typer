"""Real-time Gboard-style live typing: sliding-window transcription and Win32 Unicode input."""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from collections import deque

import numpy as np

from .postprocess import clean_transcript
from .vad import SpeechActivityDetector

_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004
_VK_BACK = 0x08
_VK_RETURN = 0x0D
_VK_SHIFT = 0x10
_VK_CONTROL = 0x11
_BLOCKING_MODIFIERS = (0x11, 0x12, 0x5B, 0x5C)  # Ctrl, Alt, LWin, RWin
VOICETYPER_INJECTED_EXTRA_INFO = 0x56545950  # "VTYP" tag so GlobalHotkey ignores our own SendInput


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("_union",)
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("_union", _INPUT_UNION),
    ]


def compute_live_diff(current: str, target: str) -> tuple[int, str]:
    """Return minimal ``(backspaces, insertion)`` to transform ``current`` into ``target``.

    Only ever backspaces within the active segment tracked by the caller so text
    already present in the user's document before dictation is never touched.
    """
    if current == target:
        return 0, ""
    limit = min(len(current), len(target))
    prefix = 0
    while prefix < limit and current[prefix] == target[prefix]:
        prefix += 1
    backspaces = len(current) - prefix
    insertion = target[prefix:]
    return backspaces, insertion


def _needs_leading_space(previous_committed: str, piece: str) -> bool:
    if not previous_committed or not piece:
        return False
    if previous_committed.endswith(("\n", "\t", " ", "(", "[", "{", "/", "-", "„", '"')):
        return False
    if piece.startswith(("\n", "\t", " ", ".", ",", "!", "?", ";", ":", ")", "]", "}", "”", '"')):
        return False
    return True


def _continues_sentence(previous_committed: str) -> bool:
    stripped = previous_committed.rstrip()
    if not stripped:
        return False
    return not stripped.endswith((".", "!", "?", "\n", ":"))


def _word_key(word: str) -> str:
    return "".join(ch for ch in word if ch.isalnum()).casefold()


def deduplicate_boundary_overlap(previous_committed: str, segment: str, max_words: int = 3) -> str:
    """Remove 1–3 repeated words caused by audio overlap across a max-window split."""
    prev_tokens = previous_committed.split()
    seg_tokens = segment.split()
    if not prev_tokens or not seg_tokens:
        return segment
    max_k = min(max_words, len(prev_tokens), len(seg_tokens))
    for k in range(max_k, 0, -1):
        prev_tail = [_word_key(w) for w in prev_tokens[-k:]]
        seg_head = [_word_key(w) for w in seg_tokens[:k]]
        if all(prev_tail) and prev_tail == seg_head:
            remainder = " ".join(seg_tokens[k:]).strip()
            return remainder
    return segment


class LocalAgreementStabilizer:
    """Lock words confirmed across two consecutive hypotheses to stop live flicker.

    Words appearing identically at the prefix of two consecutive partial passes
    are locked into ``confirmed_words`` and never rolled back by transient
    decoding noise on the trailing syllable.
    """

    def __init__(self) -> None:
        self._seg_id = -1
        self._confirmed_words: list[str] = []
        self._previous_words: list[str] = []

    def reset(self, seg_id: int = -1) -> None:
        self._seg_id = seg_id
        self._confirmed_words = []
        self._previous_words = []

    def stabilize(self, seg_id: int, hypothesis: str) -> str:
        """Return a flicker-free partial hypothesis for ``seg_id``."""
        if seg_id != self._seg_id:
            self.reset(seg_id)
        stripped = hypothesis.strip()
        if not stripped:
            return " ".join(self._confirmed_words)
        words = stripped.split()

        if self._previous_words:
            # Find the longest word-level prefix agreed between previous and current passes.
            limit = min(len(self._previous_words), len(words))
            agreed = 0
            while agreed < limit and _word_key(self._previous_words[agreed]) == _word_key(words[agreed]):
                agreed += 1
            # Keep confirmed prefix strictly monotonic — never shrink once agreed.
            if agreed > len(self._confirmed_words):
                self._confirmed_words = list(words[:agreed])

        self._previous_words = words

        if not self._confirmed_words:
            return stripped
        # Preserve locked prefix verbatim and append only the newer tail words.
        tail = words[len(self._confirmed_words) :] if len(words) >= len(self._confirmed_words) else []
        merged = self._confirmed_words + tail
        return " ".join(merged)


def format_live_segment(
    raw: str,
    previous_committed: str = "",
    *,
    is_final: bool = False,
    code_mode: bool = False,
    customizer=None,
    remove_fillers: bool = False,
    chat_style: bool = False,
    auto_question_mark: bool = True,
) -> str:
    """Format a live partial or committed segment smoothly without flickering punctuation."""
    if not raw or not raw.strip():
        return ""
    cleaned = clean_transcript(
        raw,
        code_mode=code_mode,
        remove_fillers=remove_fillers,
        auto_question_mark=auto_question_mark,
        chat_style=(chat_style and is_final and not previous_committed.strip()),
    )
    if customizer is not None:
        cleaned = customizer(cleaned)
    cleaned = deduplicate_boundary_overlap(previous_committed, cleaned)
    cleaned = cleaned.strip(" ")
    if not cleaned:
        return ""

    if not is_final and not code_mode:
        # While the user is still speaking, suppress a flickering trailing period
        # unless it is part of an ellipsis ("...").
        if cleaned.endswith(".") and not cleaned.endswith("..."):
            cleaned = cleaned[:-1].rstrip(" ")
            if not cleaned:
                return ""

    if not code_mode and _continues_sentence(previous_committed):
        # Lowercase an auto-capitalized continuation word unless it looks like an
        # acronym (e.g. "API") or single-letter English pronoun "I".
        first_word = cleaned.split(maxsplit=1)[0].rstrip(".,!?;:")
        if (
            len(first_word) > 1
            and first_word[0].isupper()
            and first_word[1:].islower()
        ):
            cleaned = cleaned[0].lower() + cleaned[1:]

    if _needs_leading_space(previous_committed, cleaned):
        return " " + cleaned
    return cleaned


class UnicodeTyper:
    """Sub-millisecond Win32 ``SendInput`` Unicode injector with zero clipboard touches."""

    @staticmethod
    def modifiers_blocking_typing() -> bool:
        """True if Ctrl, Alt, or Win is physically held (avoiding accidental Ctrl+Backspace)."""
        if sys.platform != "win32":
            return False
        try:
            user32 = ctypes.windll.user32
            return any(bool(user32.GetAsyncKeyState(vk) & 0x8000) for vk in _BLOCKING_MODIFIERS)
        except Exception:
            return False

    @staticmethod
    def is_target_focused(target_hwnd: int | None) -> bool:
        if sys.platform != "win32" or not target_hwnd:
            return True
        try:
            return int(ctypes.windll.user32.GetForegroundWindow()) == int(target_hwnd)
        except Exception:
            return False

    @staticmethod
    def _build_events(backspaces: int, text: str) -> list[_INPUT]:
        extra = VOICETYPER_INJECTED_EXTRA_INFO
        events: list[_INPUT] = []
        for _ in range(max(0, int(backspaces))):
            events.append(_INPUT(type=_INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=_VK_BACK, dwExtraInfo=extra)))
            events.append(
                _INPUT(
                    type=_INPUT_KEYBOARD,
                    ki=_KEYBDINPUT(wVk=_VK_BACK, dwFlags=_KEYEVENTF_KEYUP, dwExtraInfo=extra),
                )
            )
        for ch in text:
            if ch == "\r":
                continue
            if ch == "\n":
                # Use Shift+Enter for live newlines so chat apps (Discord/Slack/browsers)
                # insert a line break instead of prematurely sending the message.
                events.append(_INPUT(type=_INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=_VK_SHIFT, dwExtraInfo=extra)))
                events.append(_INPUT(type=_INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=_VK_RETURN, dwExtraInfo=extra)))
                events.append(
                    _INPUT(
                        type=_INPUT_KEYBOARD,
                        ki=_KEYBDINPUT(wVk=_VK_RETURN, dwFlags=_KEYEVENTF_KEYUP, dwExtraInfo=extra),
                    )
                )
                events.append(
                    _INPUT(
                        type=_INPUT_KEYBOARD,
                        ki=_KEYBDINPUT(wVk=_VK_SHIFT, dwFlags=_KEYEVENTF_KEYUP, dwExtraInfo=extra),
                    )
                )
                continue
            encoded = ch.encode("utf-16-le")
            for offset in range(0, len(encoded), 2):
                code_unit = int.from_bytes(encoded[offset : offset + 2], "little")
                events.append(
                    _INPUT(
                        type=_INPUT_KEYBOARD,
                        ki=_KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=_KEYEVENTF_UNICODE, dwExtraInfo=extra),
                    )
                )
                events.append(
                    _INPUT(
                        type=_INPUT_KEYBOARD,
                        ki=_KEYBDINPUT(
                            wVk=0,
                            wScan=code_unit,
                            dwFlags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP,
                            dwExtraInfo=extra,
                        ),
                    )
                )
        return events

    def apply_diff(self, backspaces: int, insertion: str, target_hwnd: int | None = None) -> bool:
        """Apply ``backspaces`` + ``insertion`` atomically via ``SendInput`` (<1 ms)."""
        if backspaces <= 0 and not insertion:
            return True
        if sys.platform != "win32":
            return False
        if target_hwnd and not self.is_target_focused(target_hwnd):
            return False
        if self.modifiers_blocking_typing():
            return False
        events = self._build_events(backspaces, insertion)
        if not events:
            return True
        # Send in modest batches so Windows input queue never drops long bursts.
        user32 = ctypes.windll.user32
        batch_size = 128
        for start in range(0, len(events), batch_size):
            batch = events[start : start + batch_size]
            array = (_INPUT * len(batch))(*batch)
            sent = user32.SendInput(len(batch), ctypes.byref(array), ctypes.sizeof(_INPUT))
            if sent != len(batch):
                return False
        return True

    def send_enter(self, target_hwnd: int | None = None) -> bool:
        """Send a plain Enter keypress (used for explicit 'wyślij' voice command)."""
        if sys.platform != "win32":
            return False
        if target_hwnd and not self.is_target_focused(target_hwnd):
            return False
        if self.modifiers_blocking_typing():
            return False
        extra = VOICETYPER_INJECTED_EXTRA_INFO
        events = [
            _INPUT(type=_INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=_VK_RETURN, dwExtraInfo=extra)),
            _INPUT(
                type=_INPUT_KEYBOARD,
                ki=_KEYBDINPUT(wVk=_VK_RETURN, dwFlags=_KEYEVENTF_KEYUP, dwExtraInfo=extra),
            ),
        ]
        array = (_INPUT * len(events))(*events)
        sent = ctypes.windll.user32.SendInput(len(events), ctypes.byref(array), ctypes.sizeof(_INPUT))
        return sent == len(events)

    def send_ctrl_backspace(self, count: int = 1, target_hwnd: int | None = None) -> bool:
        """Send ``Ctrl+Backspace`` ``count`` times to delete preceding words in the active field."""
        if count <= 0 or sys.platform != "win32":
            return False
        if target_hwnd and not self.is_target_focused(target_hwnd):
            return False
        if self.modifiers_blocking_typing():
            return False
        extra = VOICETYPER_INJECTED_EXTRA_INFO
        events: list[_INPUT] = []
        for _ in range(int(count)):
            events.append(_INPUT(type=_INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=_VK_CONTROL, dwExtraInfo=extra)))
            events.append(_INPUT(type=_INPUT_KEYBOARD, ki=_KEYBDINPUT(wVk=_VK_BACK, dwExtraInfo=extra)))
            events.append(
                _INPUT(
                    type=_INPUT_KEYBOARD,
                    ki=_KEYBDINPUT(wVk=_VK_BACK, dwFlags=_KEYEVENTF_KEYUP, dwExtraInfo=extra),
                )
            )
            events.append(
                _INPUT(
                    type=_INPUT_KEYBOARD,
                    ki=_KEYBDINPUT(wVk=_VK_CONTROL, dwFlags=_KEYEVENTF_KEYUP, dwExtraInfo=extra),
                )
            )
        array = (_INPUT * len(events))(*events)
        sent = ctypes.windll.user32.SendInput(len(events), ctypes.byref(array), ctypes.sizeof(_INPUT))
        return sent == len(events)


def _cut_at_quietest(
    samples: np.ndarray,
    sample_rate: int,
    overlap_seconds: float = 0.22,
) -> tuple[np.ndarray, np.ndarray]:
    """Split a long uninterrupted segment at its quietest 50 ms window with boundary overlap.

    Keeping ~220 ms of overlap in the tail preserves consonants at the cut point;
    ``deduplicate_boundary_overlap`` trims any repeated word when joining text.
    """
    window = max(1, int(sample_rate * 0.05))
    search_len = min(samples.size // 2, int(sample_rate * 1.6))
    if search_len < window * 2:
        return samples, np.empty(0, dtype=np.float32)
    start = samples.size - search_len
    best_cut = samples.size
    best_energy = float("inf")
    for pos in range(start, samples.size - window + 1, window):
        seg = samples[pos : pos + window]
        energy = float(np.mean(seg * seg))
        if energy < best_energy:
            best_energy = energy
            best_cut = pos + window // 2
    overlap = min(best_cut, max(0, int(sample_rate * overlap_seconds)))
    tail_start = max(0, best_cut - overlap)
    return samples[:best_cut].copy(), samples[tail_start:].copy()


class RealtimeLiveSession:
    """Continuous sliding-window transcription session for Gboard-like live typing.

    While the user speaks, a background worker periodically decodes the active
    phrase (0.4 s – 4.2 s) without waiting for a long pause or key release,
    emitting incremental partial updates. On a brief natural pause or when the
    active window reaches ``max_window_seconds``, the phrase is committed and
    the active buffer resets so inference stays O(1) fast throughout long speech.
    """

    def __init__(
        self,
        engine,
        *,
        language: str | None = "pl",
        context_terms: list[str] | None = None,
        sample_rate: int = 16000,
        noise_gate: float = 0.002,
        step_interval: float = 0.24,
        min_speech_seconds: float = 0.40,
        min_new_seconds: float = 0.22,
        pause_commit_seconds: float = 0.45,
        max_window_seconds: float = 4.2,
        pre_roll_seconds: float = 0.28,
        post_roll_seconds: float = 0.24,
        auto_stop_silence_seconds: float | None = None,
        vad=None,
        use_neural_vad: bool = False,
        two_pass_finalize: bool = False,
        max_two_pass_seconds: float = 45.0,
        on_partial=None,
        on_commit=None,
        on_reconcile=None,
        on_finished=None,
        on_auto_stop=None,
        on_silence_progress=None,
    ):
        self.engine = engine
        self.language = language
        self.context_terms = list(context_terms or [])
        self.sample_rate = int(sample_rate)
        self.noise_gate = max(0.0, float(noise_gate))
        self.speech_start_rms = max(0.008, self.noise_gate * 2.5)
        self.speech_continue_rms = max(0.005, self.noise_gate * 1.8)
        self.step_interval = max(0.08, float(step_interval))
        self.min_speech_samples = max(1, int(self.sample_rate * min_speech_seconds))
        self.min_new_samples = max(1, int(self.sample_rate * min_new_seconds))
        self.pause_commit_samples = max(1, int(self.sample_rate * pause_commit_seconds))
        self.max_window_samples = max(self.min_speech_samples, int(self.sample_rate * max_window_seconds))
        self.pre_roll_samples = max(0, int(self.sample_rate * pre_roll_seconds))
        self.post_roll_samples = max(0, int(self.sample_rate * post_roll_seconds))
        self.min_final_speech_samples = max(1, int(self.sample_rate * 0.08))
        self.auto_stop_samples = (
            max(1, int(self.sample_rate * float(auto_stop_silence_seconds)))
            if auto_stop_silence_seconds is not None and auto_stop_silence_seconds > 0
            else None
        )
        if vad is not None:
            self._vad = vad
        elif use_neural_vad:
            self._vad = SpeechActivityDetector(
                sample_rate=self.sample_rate,
                noise_gate=self.noise_gate,
                prefer_neural=True,
            )
        else:
            self._vad = None
        # Neural ONNX inference must never run inside the real-time PortAudio callback.
        self._defer_vad_to_worker = bool(
            self._vad is not None and getattr(self._vad, "using_neural_vad", False)
        )
        self._pending_frames: deque[np.ndarray] = deque()

        self.two_pass_finalize = bool(two_pass_finalize)
        self._max_two_pass_samples = max(
            self.sample_rate * 5,
            int(self.sample_rate * float(max_two_pass_seconds)),
        )
        self._session_frames: list[np.ndarray] = []
        self._session_samples = 0
        self._session_overflowed = False
        self._archive_frames: deque[np.ndarray] = deque()
        self._archive_samples = 0
        self._max_archive_samples = self.sample_rate * 60

        self.on_partial = on_partial
        self.on_commit = on_commit
        self.on_reconcile = on_reconcile
        self.on_finished = on_finished
        self.on_auto_stop = on_auto_stop
        self.on_silence_progress = on_silence_progress

        self._lock = threading.Lock()
        self._wakeup = threading.Event()
        self._pre_roll: deque[np.ndarray] = deque()
        self._pre_roll_count = 0
        self._active_frames: list[np.ndarray] = []
        self._active_count = 0
        self._speech_count = 0
        self._silence_count = 0
        self._in_speech = False
        self._had_any_speech = False
        self._auto_stop_triggered = False
        self._last_silence_progress = 0.0

        # Fallback captures very quiet microphones below speech_start_rms.
        self._fallback_frames: list[np.ndarray] = []
        self._fallback_count = 0
        self._fallback_has_signal = False
        self._fallback_limit = self.sample_rate * 45

        self._segment_id = 0
        self._last_decoded_seg_id = -1
        self._last_decoded_samples = 0
        self._last_decoded_text = ""
        self._committed_count = 0
        self._partial_count = 0
        self._finishing = False
        self._cancelled = False
        self._error = ""

        self._worker = threading.Thread(
            target=self._run,
            name="VoiceTyper-live-stream",
            daemon=True,
        )
        self._worker.start()

    @property
    def vad_backend(self) -> str:
        if self._vad is None:
            return "rms"
        return str(getattr(self._vad, "backend_name", "custom"))

    def _engine_is_whisper(self) -> bool:
        return getattr(self.engine, "_engine_kind", "") in ("whisper", "faster_whisper")

    def _transcribe_audio(
        self,
        audio: np.ndarray,
        *,
        vad_filter: bool,
        beam_size: int | None = None,
    ) -> str:
        if beam_size is not None:
            try:
                return str(
                    self.engine.transcribe(
                        audio,
                        language=self.language,
                        vad_filter=vad_filter,
                        context_terms=self.context_terms,
                        beam_size=beam_size,
                    )
                    or ""
                ).strip()
            except TypeError:
                pass
        return str(
            self.engine.transcribe(
                audio,
                language=self.language,
                vad_filter=vad_filter,
                context_terms=self.context_terms,
            )
            or ""
        ).strip()

    def _append_pre_roll(self, samples: np.ndarray) -> None:
        if self.pre_roll_samples <= 0:
            return
        self._pre_roll.append(samples)
        self._pre_roll_count += samples.size
        while self._pre_roll and self._pre_roll_count - len(self._pre_roll[0]) >= self.pre_roll_samples:
            self._pre_roll_count -= len(self._pre_roll.popleft())

    def _record_fallback(self, samples: np.ndarray, rms: float) -> None:
        if self._committed_count > 0 or self._had_any_speech:
            return
        if rms > max(self.noise_gate, 0.0005):
            self._fallback_has_signal = True
        self._fallback_frames.append(samples)
        self._fallback_count += samples.size
        while self._fallback_frames and self._fallback_count > self._fallback_limit:
            self._fallback_count -= len(self._fallback_frames.pop(0))

    def _record_session_audio(self, samples: np.ndarray, initial_pre_roll: list[np.ndarray] | None = None) -> None:
        if initial_pre_roll:
            for chunk in initial_pre_roll:
                self._archive_frames.append(chunk)
                self._archive_samples += chunk.size
        self._archive_frames.append(samples)
        self._archive_samples += samples.size
        while self._archive_frames and self._archive_samples > self._max_archive_samples:
            self._archive_samples -= self._archive_frames.popleft().size

        if not self.two_pass_finalize or self._session_overflowed:
            return
        if initial_pre_roll:
            for chunk in initial_pre_roll:
                self._session_frames.append(chunk)
                self._session_samples += chunk.size
        self._session_frames.append(samples)
        self._session_samples += samples.size
        if self._session_samples > self._max_two_pass_samples:
            self._session_overflowed = True
            self._session_frames.clear()
            self._session_samples = 0

    def export_session_audio(self) -> np.ndarray | None:
        """Return a trimmed copy of the last utterance captured by this session (up to 60 s)."""
        with self._lock:
            if self._archive_frames:
                combined = np.concatenate(list(self._archive_frames))
                return self._trim_silence(combined, self._silence_count)
            if self._fallback_has_signal and self._fallback_frames:
                return np.concatenate(self._fallback_frames)
            return None

    def _trim_silence(self, audio: np.ndarray, silence_samples: int) -> np.ndarray:
        if silence_samples <= self.post_roll_samples or audio.size == 0:
            return audio
        trim = silence_samples - self.post_roll_samples
        if trim >= audio.size:
            return audio[: max(1, self.post_roll_samples)]
        return audio[: audio.size - trim]

    def _emit_silence_progress(self, ratio: float) -> None:
        if self.on_silence_progress is None:
            return
        clamped = max(0.0, min(1.0, float(ratio)))
        if (
            abs(clamped - self._last_silence_progress) >= 0.03
            or (clamped == 0.0 and self._last_silence_progress != 0.0)
            or (clamped >= 1.0 and self._last_silence_progress < 1.0)
        ):
            self._last_silence_progress = clamped
            try:
                self.on_silence_progress(clamped)
            except Exception:
                pass

    def _ingest_samples(self, samples: np.ndarray, *, allow_while_finishing: bool = False) -> None:
        if self._vad is not None:
            frame_info = self._vad.process(samples)
            rms = float(frame_info.rms)
            is_speech_start = bool(frame_info.is_speech)
            is_speech_continue = bool(frame_info.is_speech)
        else:
            rms = float(np.sqrt(np.mean(samples * samples)))
            is_speech_start = rms >= self.speech_start_rms
            is_speech_continue = rms >= self.speech_continue_rms

        trigger_auto_stop = False
        wake = False
        silence_ratio: float | None = None

        with self._lock:
            if self._cancelled or (self._finishing and not allow_while_finishing):
                return
            self._record_fallback(samples, rms)
            if not self._in_speech:
                if is_speech_start:
                    first_speech = not self._had_any_speech
                    pre_roll_snapshot = list(self._pre_roll)
                    self._in_speech = True
                    self._had_any_speech = True
                    self._active_frames = list(pre_roll_snapshot)
                    self._active_count = self._pre_roll_count
                    self._pre_roll.clear()
                    self._pre_roll_count = 0
                    self._active_frames.append(samples)
                    self._active_count += samples.size
                    self._speech_count = samples.size
                    self._silence_count = 0
                    self._fallback_frames.clear()
                    self._fallback_count = 0
                    self._record_session_audio(
                        samples,
                        initial_pre_roll=pre_roll_snapshot if first_speech else None,
                    )
                    silence_ratio = 0.0
                    wake = True
                else:
                    self._append_pre_roll(samples)
                    if self._had_any_speech:
                        self._record_session_audio(samples)
                        self._silence_count += samples.size
                        if self.auto_stop_samples is not None:
                            silence_ratio = min(1.0, self._silence_count / float(self.auto_stop_samples))
                            if (
                                not self._auto_stop_triggered
                                and self._silence_count >= self.auto_stop_samples
                            ):
                                self._auto_stop_triggered = True
                                trigger_auto_stop = True
            else:
                self._active_frames.append(samples)
                self._active_count += samples.size
                self._record_session_audio(samples)
                if is_speech_continue:
                    self._speech_count += samples.size
                    self._silence_count = 0
                    silence_ratio = 0.0
                else:
                    self._silence_count += samples.size
                    if self.auto_stop_samples is not None and self._had_any_speech:
                        silence_ratio = min(1.0, self._silence_count / float(self.auto_stop_samples))
                if (
                    self._silence_count >= self.pause_commit_samples
                    or self._active_count >= self.max_window_samples
                    or (self._active_count - self._last_decoded_samples >= self.min_new_samples)
                ):
                    wake = True
                if (
                    self.auto_stop_samples is not None
                    and not self._auto_stop_triggered
                    and self._had_any_speech
                    and self._silence_count >= self.auto_stop_samples
                ):
                    self._auto_stop_triggered = True
                    trigger_auto_stop = True

        if silence_ratio is not None:
            self._emit_silence_progress(silence_ratio)
        if wake:
            self._wakeup.set()
        if trigger_auto_stop and self.on_auto_stop is not None:
            self.on_auto_stop()

    def _drain_pending_frames(self, *, allow_while_finishing: bool = False) -> None:
        if not self._defer_vad_to_worker:
            return
        while True:
            with self._lock:
                if not self._pending_frames or self._cancelled:
                    return
                samples = self._pending_frames.popleft()
            self._ingest_samples(samples, allow_while_finishing=allow_while_finishing)

    def feed(self, frame: np.ndarray) -> None:
        """Accept one mono float32 audio frame from the microphone callback."""
        samples = np.asarray(frame, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            return
        if self._defer_vad_to_worker:
            with self._lock:
                if self._finishing or self._cancelled:
                    return
                self._pending_frames.append(samples.copy())
            self._wakeup.set()
            return
        self._ingest_samples(samples)

    def finish_async(self) -> None:
        """Signal recording completion; worker finalizes any trailing speech and exits."""
        with self._lock:
            if self._finishing:
                return
            self._finishing = True
        self._wakeup.set()

    def finish(self, timeout: float | None = None) -> None:
        self.finish_async()
        self._worker.join(timeout=timeout)

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            self._finishing = True
            self._pending_frames.clear()
            self._archive_frames.clear()
            self._archive_samples = 0
        self._wakeup.set()

    def _take_two_pass_audio(self) -> tuple[np.ndarray | None, int | None]:
        """Return ``(full_audio, beam_override)`` if a final full-utterance pass is worthwhile."""
        with self._lock:
            if (
                self._cancelled
                or not self.two_pass_finalize
                or self.on_reconcile is None
                or self._session_overflowed
                or not self._session_frames
            ):
                return None, None
            min_samples = int(self.sample_rate * 0.45)
            is_whisper = self._engine_is_whisper()
            has_pending_tail = bool(
                self._active_frames and self._speech_count >= self.min_final_speech_samples
            )
            total_segments = self._committed_count + (1 if has_pending_tail else 0)
            worthwhile = (
                total_segments >= 2
                or (is_whisper and total_segments >= 1)
                or (self._partial_count >= 2 and self._session_samples >= int(self.sample_rate * 1.8))
            )
            if not worthwhile:
                return None, None
            combined = np.concatenate(self._session_frames)
            trimmed = self._trim_silence(combined, self._silence_count)
            self._session_frames.clear()
            self._session_samples = 0
            if trimmed.size < min_samples:
                return None, None
            beam_override = 2 if is_whisper else None
            return trimmed, beam_override

    def _take_work(self, allow_partial: bool = True) -> tuple[str, int, np.ndarray | None, str]:
        """Inspect active audio under lock and return ``(kind, seg_id, samples, cached_text)``."""
        with self._lock:
            if self._cancelled:
                return "stop", self._segment_id, None, ""

            if self._active_frames and self._speech_count >= self.min_speech_samples:
                # 1. Pause boundary -> commit active segment and reset window.
                if self._silence_count >= self.pause_commit_samples:
                    seg_id = self._segment_id
                    combined = np.concatenate(self._active_frames)
                    audio = self._trim_silence(combined, self._silence_count)
                    cached = (
                        self._last_decoded_text
                        if self._last_decoded_seg_id == seg_id
                        and audio.size <= self._last_decoded_samples + int(self.sample_rate * 0.12)
                        else ""
                    )
                    self._active_frames = []
                    self._active_count = 0
                    self._speech_count = 0
                    self._in_speech = False
                    self._segment_id += 1
                    self._committed_count += 1
                    self._last_decoded_samples = 0
                    self._last_decoded_text = ""
                    return "commit", seg_id, audio, cached

                # 2. Max window reached -> split at quietest boundary and commit head.
                if self._active_count >= self.max_window_samples:
                    seg_id = self._segment_id
                    combined = np.concatenate(self._active_frames)
                    head, tail = _cut_at_quietest(combined, self.sample_rate)
                    self._segment_id += 1
                    self._committed_count += 1
                    self._last_decoded_samples = 0
                    self._last_decoded_text = ""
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
                    return "commit", seg_id, head, ""

            # 3. Recording finished -> finalize remaining speech (or quiet-mic fallback).
            if self._finishing:
                # Fast-path Two-Pass: if we already have >=1 committed segment AND a pending tail,
                # skip redundant tail-only decode when full-utterance Pass 2 is going to run anyway.
                if (
                    self.two_pass_finalize
                    and self.on_reconcile is not None
                    and not self._session_overflowed
                    and self._session_frames
                    and self._committed_count >= 1
                    and self._active_frames
                    and self._speech_count >= self.min_final_speech_samples
                ):
                    return "reconcile_with_tail", self._segment_id, None, ""

                if self._active_frames and self._speech_count >= self.min_final_speech_samples:
                    seg_id = self._segment_id
                    combined = np.concatenate(self._active_frames)
                    audio = self._trim_silence(combined, self._silence_count)
                    is_single_whisper = self._committed_count == 0 and self._engine_is_whisper() and self.two_pass_finalize
                    cached = (
                        self._last_decoded_text
                        if not is_single_whisper
                        and self._last_decoded_seg_id == seg_id
                        and audio.size <= self._last_decoded_samples + int(self.sample_rate * 0.12)
                        else ""
                    )
                    self._active_frames = []
                    self._active_count = 0
                    self._speech_count = 0
                    self._in_speech = False
                    self._segment_id += 1
                    self._committed_count += 1
                    if is_single_whisper:
                        # Single-segment Whisper utterance: decode once with beam_size=2 and skip redundant Pass 2.
                        self._session_frames.clear()
                        self._session_samples = 0
                        return "commit_hq", seg_id, audio, ""
                    return "commit", seg_id, audio, cached
                if (
                    self._committed_count == 0
                    and self._fallback_has_signal
                    and self._fallback_frames
                ):
                    seg_id = self._segment_id
                    audio = np.concatenate(self._fallback_frames)
                    self._fallback_frames = []
                    self._fallback_count = 0
                    self._fallback_has_signal = False
                    self._session_frames.clear()
                    self._session_samples = 0
                    self._segment_id += 1
                    self._committed_count += 1
                    return "commit_fallback", seg_id, audio, ""
                return "done", self._segment_id, None, ""

            # 4. Active live speech -> decode incremental partial snapshot.
            if (
                allow_partial
                and self._active_frames
                and self._speech_count >= self.min_speech_samples
                and (
                    self._last_decoded_seg_id != self._segment_id
                    or self._active_count - self._last_decoded_samples >= self.min_new_samples
                )
            ):
                seg_id = self._segment_id
                combined = np.concatenate(self._active_frames)
                audio = self._trim_silence(combined, self._silence_count)
                return "partial", seg_id, audio, ""

            return "wait", self._segment_id, None, ""

    def _run_two_pass_reconcile(self) -> bool:
        full_audio, beam_override = self._take_two_pass_audio()
        if full_audio is None:
            return False
        try:
            use_vad = len(full_audio) > self.sample_rate * 12
            full_text = self._transcribe_audio(
                full_audio,
                vad_filter=use_vad,
                beam_size=beam_override,
            )
        except Exception:
            return False
        with self._lock:
            if self._cancelled:
                return True
        if full_text and self.on_reconcile is not None:
            self.on_reconcile(full_text)
            return True
        return False

    def _run(self) -> None:
        last_partial_time = 0.0
        try:
            while True:
                self._wakeup.clear()
                self._drain_pending_frames(allow_while_finishing=True)
                now = time.monotonic()
                allow_partial = (now - last_partial_time) >= self.step_interval
                kind, seg_id, audio, cached_text = self._take_work(allow_partial=allow_partial)
                if kind == "stop":
                    return
                if kind == "reconcile_with_tail":
                    if self._run_two_pass_reconcile():
                        with self._lock:
                            self._active_frames = []
                            self._active_count = 0
                            self._speech_count = 0
                            self._in_speech = False
                        return
                    # Fallback if Pass 2 produced no text: decode the trailing segment normally.
                    continue
                if kind == "done":
                    self._run_two_pass_reconcile()
                    return
                if kind == "wait":
                    remaining = self.step_interval - (now - last_partial_time)
                    timeout = max(0.02, remaining) if remaining > 0 else self.step_interval
                    self._wakeup.wait(timeout=timeout)
                    continue

                if kind == "commit" and cached_text:
                    text = cached_text
                else:
                    try:
                        use_vad = kind == "commit_fallback" or (
                            audio is not None and len(audio) > self.sample_rate * 12
                        )
                        beam = 2 if kind == "commit_hq" else None
                        text = self._transcribe_audio(
                            audio,
                            vad_filter=use_vad,
                            beam_size=beam,
                        )
                    except Exception as exc:
                        with self._lock:
                            if not self._error:
                                self._error = str(exc)
                        if kind != "partial":
                            continue
                        last_partial_time = time.monotonic()
                        continue

                with self._lock:
                    if self._cancelled:
                        return
                    if kind == "partial":
                        self._last_decoded_seg_id = seg_id
                        self._last_decoded_samples = len(audio) if audio is not None else 0
                        self._last_decoded_text = text
                        self._partial_count += 1

                if kind == "partial":
                    last_partial_time = time.monotonic()
                    if text and self.on_partial is not None:
                        self.on_partial(seg_id, text)
                else:
                    if text and self.on_commit is not None:
                        self.on_commit(seg_id, text)
        finally:
            self._emit_silence_progress(0.0)
            with self._lock:
                cancelled = self._cancelled
                error = self._error
            if not cancelled and self.on_finished is not None:
                self.on_finished(error)
