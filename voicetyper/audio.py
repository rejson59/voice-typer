"""Low-overhead microphone capture using sounddevice; no audio is written to disk."""
from __future__ import annotations

import threading

import numpy as np
import sounddevice as sd

from .vad import AudioConditioner


class AudioCapture:
    sample_rate = 16000

    @staticmethod
    def input_devices() -> list[tuple[str, int]]:
        devices = []
        for index, item in enumerate(sd.query_devices()):
            if item.get("max_input_channels", 0) > 0:
                devices.append((str(item["name"]), index))
        return devices

    def __init__(
        self,
        device_name: str | None = None,
        level_callback=None,
        gain: float = 1.0,
        noise_gate: float = 0.006,
        frame_callback=None,
        store_chunks: bool = True,
        *,
        auto_gain: bool = False,
        soft_gate: bool = False,
        highpass: bool = False,
    ):
        self.device_name = device_name
        self.level_callback = level_callback
        self.frame_callback = frame_callback
        self.store_chunks = bool(store_chunks)
        self.gain = max(0.5, min(3.0, float(gain)))
        self.noise_gate = max(0.0, min(0.08, float(noise_gate)))
        self.auto_gain = bool(auto_gain)
        self.soft_gate = bool(soft_gate)
        self.highpass = bool(highpass)
        self._conditioner = (
            AudioConditioner(
                sample_rate=self.sample_rate,
                gain=self.gain,
                noise_gate=self.noise_gate,
                auto_gain=self.auto_gain,
                highpass_hz=80.0 if self.highpass else 0.0,
                soft_gate=self.soft_gate,
            )
            if (self.auto_gain or self.soft_gate or self.highpass)
            else None
        )
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._stream = None
        self._active = False

    def start(self) -> None:
        with self._lock:
            if self._active:
                return
            self._chunks = []
            if self._conditioner is not None:
                self._conditioner.reset()
        device_id = None
        if self.device_name:
            device_id = next((idx for name, idx in self.input_devices() if name == self.device_name), None)
            if device_id is None:
                raise RuntimeError(f"Nie znaleziono mikrofonu: {self.device_name}")

        def callback(indata, frames, time_info, status):
            mono = np.asarray(indata[:, 0], dtype=np.float32).copy()
            if self._conditioner is not None:
                mono, rms = self._conditioner.process(mono)
            else:
                rms = float(np.sqrt(np.mean(mono * mono))) if mono.size else 0.0
                if rms < self.noise_gate:
                    mono.fill(0.0)
                else:
                    np.clip(mono * self.gain, -1.0, 1.0, out=mono)
            with self._lock:
                active = self._active
                if active and self.store_chunks:
                    self._chunks.append(mono)
            if active and self.frame_callback:
                try:
                    self.frame_callback(mono)
                except Exception:
                    pass
            if self.level_callback:
                self.level_callback(min(1.0, rms * 8.0))

        stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            device=device_id,
            blocksize=800,
            latency="low",
            callback=callback,
        )
        with self._lock:
            self._active = True
            self._stream = stream
        try:
            stream.start()
        except Exception:
            with self._lock:
                self._active = False
                self._stream = None
            stream.close()
            raise

    def stop(self) -> np.ndarray:
        with self._lock:
            stream = self._stream
            self._stream = None
            self._active = False
        if stream is not None:
            stream.stop()
            stream.close()
        with self._lock:
            chunks = self._chunks
            self._chunks = []
        return np.concatenate(chunks) if chunks else np.empty(0, dtype=np.float32)

    def snapshot_tail(self, seconds: float = 10.0) -> np.ndarray:
        count = max(1, int(self.sample_rate * seconds))
        with self._lock:
            chunks = list(self._chunks)
        pieces, remaining = [], count
        for chunk in reversed(chunks):
            piece = chunk[-remaining:]
            pieces.append(piece)
            remaining -= len(piece)
            if remaining <= 0:
                break
        return np.concatenate(pieces[::-1]) if pieces else np.empty(0, dtype=np.float32)

    def health_snapshot(self):
        """Return audio conditioning health metrics (clipping / quiet signal) when enabled."""
        if self._conditioner is None:
            return None
        return self._conditioner.health_snapshot()

    def discard(self) -> None:
        self.stop()
