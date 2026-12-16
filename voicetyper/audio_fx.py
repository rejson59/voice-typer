"""Zero-dependency subtle audio cues (start/stop) and safe Windows media audio ducking."""
from __future__ import annotations

import ctypes
import io
import math
import sys
import threading
import wave

import numpy as np

_SND_ASYNC = 0x0001
_SND_NODEFAULT = 0x0002
_SND_MEMORY = 0x0004
_CUE_CACHE: dict[str, bytes] = {}
_CUE_LOCK = threading.Lock()


def synthesize_cue_wav(kind: str, sample_rate: int = 22050) -> bytes:
    """Generate a gentle, click-free in-memory WAV tone with a Hann envelope."""
    if kind == "start":
        # Soft rising two-tone chime (~55 ms)
        segments = [(660.0, 0.026, 0.14), (880.0, 0.032, 0.16)]
    elif kind == "stop":
        # Soft falling tone (~55 ms)
        segments = [(740.0, 0.025, 0.13), (520.0, 0.032, 0.13)]
    elif kind == "done":
        # Subtle bright confirmation (~48 ms)
        segments = [(987.77, 0.048, 0.12)]
    elif kind == "error":
        # Low muted double pulse (~90 ms)
        segments = [(310.0, 0.040, 0.15), (0.0, 0.015, 0.0), (260.0, 0.045, 0.15)]
    else:
        segments = [(660.0, 0.040, 0.12)]

    parts: list[np.ndarray] = []
    for freq, dur, amp in segments:
        count = max(1, int(sample_rate * dur))
        if freq <= 0.0 or amp <= 0.0:
            parts.append(np.zeros(count, dtype=np.float32))
            continue
        t = np.arange(count, dtype=np.float32) / float(sample_rate)
        envelope = 0.5 * (1.0 - np.cos(2.0 * math.pi * np.arange(count, dtype=np.float32) / max(1, count - 1)))
        tone = np.sin(2.0 * math.pi * freq * t) * envelope * amp
        parts.append(tone.astype(np.float32))

    samples = np.concatenate(parts)
    pcm16 = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm16.tobytes())
    return buffer.getvalue()


def _get_cue_bytes(kind: str) -> bytes:
    with _CUE_LOCK:
        cached = _CUE_CACHE.get(kind)
        if cached is None:
            cached = synthesize_cue_wav(kind)
            _CUE_CACHE[kind] = cached
        return cached


def play_cue(kind: str) -> bool:
    """Play a subtle non-blocking feedback tone on Windows (no-op on other OSes)."""
    if sys.platform != "win32":
        return False
    try:
        wav_bytes = _get_cue_bytes(kind)
        # Keep wav_bytes referenced in _CUE_CACHE so SND_ASYNC memory remains valid.
        winmm = ctypes.windll.winmm
        winmm.PlaySoundW.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_uint32]
        winmm.PlaySoundW.restype = ctypes.c_int
        return bool(winmm.PlaySoundW(wav_bytes, None, _SND_MEMORY | _SND_ASYNC | _SND_NODEFAULT))
    except Exception:
        return False


# Minimal Win32 Core Audio COM interfaces via ctypes for safe master-volume ducking.
class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text: str) -> _GUID:
    parts = text.strip("{}").split("-")
    d1 = int(parts[0], 16)
    d2 = int(parts[1], 16)
    d3 = int(parts[2], 16)
    tail = bytes.fromhex(parts[3] + parts[4])
    return _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*tail))


_CLSID_MMDeviceEnumerator = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
_IID_IMMDeviceEnumerator = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
_IID_IAudioEndpointVolume = _guid("5CDF2C82-841E-4546-9722-0CF74078229A")
_CLSCTX_ALL = 23
_E_RENDER = 0
_E_CONSOLE = 0


def _vtable_call(com_ptr: ctypes.c_void_p, index: int, restype, *argtypes):
    vtable = ctypes.cast(com_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return fn_type(vtable[index])


def _com_release(com_ptr: ctypes.c_void_p) -> None:
    if com_ptr and com_ptr.value:
        try:
            release = _vtable_call(com_ptr, 2, ctypes.c_ulong)
            release(com_ptr)
        except Exception:
            pass


def _get_endpoint_volume() -> tuple[ctypes.c_void_p | None, bool]:
    """Return ``(IAudioEndpointVolume*, coinit_called)`` for the default Windows render device."""
    if sys.platform != "win32":
        return None, False
    ole32 = ctypes.windll.ole32
    hr_init = ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
    coinit = hr_init in (0, 1)
    enumerator = ctypes.c_void_p()
    device = ctypes.c_void_p()
    endpoint = ctypes.c_void_p()
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(_CLSID_MMDeviceEnumerator),
            None,
            _CLSCTX_ALL,
            ctypes.byref(_IID_IMMDeviceEnumerator),
            ctypes.byref(enumerator),
        )
        if hr != 0 or not enumerator.value:
            return None, coinit
        # IMMDeviceEnumerator::GetDefaultAudioEndpoint is vtable index 4
        get_default = _vtable_call(
            enumerator, 4, ctypes.c_long, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)
        )
        hr = get_default(enumerator, _E_RENDER, _E_CONSOLE, ctypes.byref(device))
        if hr != 0 or not device.value:
            return None, coinit
        # IMMDevice::Activate is vtable index 3
        activate = _vtable_call(
            device,
            3,
            ctypes.c_long,
            ctypes.POINTER(_GUID),
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        hr = activate(device, ctypes.byref(_IID_IAudioEndpointVolume), _CLSCTX_ALL, None, ctypes.byref(endpoint))
        if hr != 0 or not endpoint.value:
            return None, coinit
        return endpoint, coinit
    finally:
        _com_release(device)
        _com_release(enumerator)


class AudioDucker:
    """Temporarily lower Windows output volume during dictation and restore it reliably."""

    def __init__(self, duck_ratio: float = 0.25):
        self.duck_ratio = max(0.05, min(0.8, float(duck_ratio)))
        self._lock = threading.Lock()
        self._saved_volume: float | None = None
        self._ducked_volume: float | None = None

    def duck(self) -> bool:
        """Lower system volume to ``duck_ratio`` of its current level; idempotent."""
        if sys.platform != "win32":
            return False
        with self._lock:
            if self._saved_volume is not None:
                return True
            endpoint, coinit = _get_endpoint_volume()
            try:
                if not endpoint:
                    return False
                # IAudioEndpointVolume::GetMasterVolumeLevelScalar is vtable index 9
                get_vol = _vtable_call(endpoint, 9, ctypes.c_long, ctypes.POINTER(ctypes.c_float))
                set_vol = _vtable_call(endpoint, 7, ctypes.c_long, ctypes.c_float, ctypes.c_void_p)
                current = ctypes.c_float(0.0)
                if get_vol(endpoint, ctypes.byref(current)) != 0:
                    return False
                original = float(current.value)
                if original <= 0.05:
                    return False
                target = max(0.02, original * self.duck_ratio)
                if set_vol(endpoint, ctypes.c_float(target), None) == 0:
                    self._saved_volume = original
                    self._ducked_volume = target
                    return True
                return False
            except Exception:
                return False
            finally:
                _com_release(endpoint)
                if coinit:
                    try:
                        ctypes.windll.ole32.CoUninitialize()
                    except Exception:
                        pass

    def restore(self) -> bool:
        """Restore the previous output volume unless the user manually adjusted it."""
        with self._lock:
            original = self._saved_volume
            ducked = self._ducked_volume
            self._saved_volume = None
            self._ducked_volume = None
        if original is None or sys.platform != "win32":
            return False
        endpoint, coinit = _get_endpoint_volume()
        try:
            if not endpoint:
                return False
            get_vol = _vtable_call(endpoint, 9, ctypes.c_long, ctypes.POINTER(ctypes.c_float))
            set_vol = _vtable_call(endpoint, 7, ctypes.c_long, ctypes.c_float, ctypes.c_void_p)
            current = ctypes.c_float(0.0)
            if get_vol(endpoint, ctypes.byref(current)) == 0 and ducked is not None:
                # Respect manual volume changes made by the user during recording.
                if abs(float(current.value) - ducked) > 0.08:
                    return False
            return set_vol(endpoint, ctypes.c_float(original), None) == 0
        except Exception:
            return False
        finally:
            _com_release(endpoint)
            if coinit:
                try:
                    ctypes.windll.ole32.CoUninitialize()
                except Exception:
                    pass
