"""Low-overhead microphone capture using sounddevice; no audio is written to disk."""
from __future__ import annotations

import threading

import numpy as np
import sounddevice as sd


class AudioCapture:
    sample_rate = 16000

    @staticmethod
    def input_devices() -> list[tuple[str, int]]:
        devices = []
        for index, item in enumerate(sd.query_devices()):
            if item.get("max_input_channels", 0) > 0:
                devices.append((str(item["name"]), index))
        return devices

    def __init__(self, device_name: str | None = None, level_callback=None):
        self.device_name = device_name
        self.level_callback = level_callback
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._stream = None
        self._active = False

    def start(self) -> None:
        with self._lock:
            if self._active:
                return
            self._chunks = []
        device_id = None
        if self.device_name:
            device_id = next((idx for name, idx in self.input_devices() if name == self.device_name), None)
            if device_id is None:
                raise RuntimeError(f"Nie znaleziono mikrofonu: {self.device_name}")

        def callback(indata, frames, time_info, status):
            mono = np.asarray(indata[:, 0], dtype=np.float32).copy()
            with self._lock:
                if self._active:
                    self._chunks.append(mono)
            if self.level_callback:
                rms = float(np.sqrt(np.mean(mono * mono))) if mono.size else 0.0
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

    def discard(self) -> None:
        self.stop()
