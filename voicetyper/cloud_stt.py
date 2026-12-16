"""Optional ultra-fast cloud transcription via Groq Whisper Large v3 Turbo (~150 ms)."""
from __future__ import annotations

import io
import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave

import numpy as np

GROQ_TRANSCRIPTION_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_MODEL_NAME = "whisper-large-v3-turbo"
DEEPGRAM_LISTEN_URL = "https://api.deepgram.com/v1/listen"
USER_AGENT = "VoiceTyper"


def encode_wav_pcm16(samples: np.ndarray, sample_rate: int = 16000) -> bytes:
    """Encode mono float32 samples [-1, 1] into compact 16-bit PCM WAV bytes."""
    mono = np.asarray(samples, dtype=np.float32).reshape(-1)
    pcm = np.clip(mono, -1.0, 1.0)
    pcm16 = (pcm * 32767.0).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(int(sample_rate))
        wav.writeframes(pcm16.tobytes())
    return buffer.getvalue()


def _build_multipart(fields: dict[str, str], filename: str, wav_bytes: bytes) -> tuple[bytes, str]:
    boundary = f"----VoiceTyper{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )
    chunks.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: audio/wav\r\n\r\n".encode("utf-8")
    )
    chunks.append(wav_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def cloud_urlopen(request, timeout: float = 12.0):
    return urllib.request.urlopen(request, timeout=timeout)


def transcribe_groq(
    samples: np.ndarray,
    api_key: str,
    *,
    language: str | None = "pl",
    prompt: str | None = None,
    sample_rate: int = 16000,
    timeout: float = 12.0,
) -> str:
    """Send a single short utterance to Groq LPU Whisper Large v3 Turbo."""
    key = (api_key or "").strip()
    if not key:
        raise ValueError("Brak klucza Groq API. Wklej bezpłatny klucz w Ustawieniach → Głos i model.")
    parsed = urllib.parse.urlparse(GROQ_TRANSCRIPTION_URL)
    if parsed.scheme != "https" or parsed.hostname != "api.groq.com":
        raise ValueError("Nieprawidłowy adres usługi Groq.")

    wav_bytes = encode_wav_pcm16(samples, sample_rate=sample_rate)
    fields: dict[str, str] = {
        "model": GROQ_MODEL_NAME,
        "response_format": "json",
        "temperature": "0",
    }
    if language and language != "auto":
        fields["language"] = language
    if prompt:
        fields["prompt"] = prompt[:220]

    body, content_type = _build_multipart(fields, "audio.wav", wav_bytes)
    request = urllib.request.Request(
        GROQ_TRANSCRIPTION_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": content_type,
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with cloud_urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise RuntimeError("Nieprawidłowy klucz Groq API (HTTP 401).") from exc
        if exc.code == 429:
            raise RuntimeError("Przekroczono chwilowy limit zapytań Groq API (HTTP 429).") from exc
        raise RuntimeError(f"Błąd Groq API (HTTP {exc.code}).") from exc
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("text") or "").strip()


def transcribe_deepgram_http(
    samples: np.ndarray,
    api_key: str,
    *,
    language: str | None = "pl",
    sample_rate: int = 16000,
    timeout: float = 12.0,
) -> str:
    """Fallback single-shot HTTPS transcription for Deepgram Nova-3 (used when WS streaming is off)."""
    key = (api_key or "").strip()
    if not key:
        raise ValueError("Brak klucza Deepgram API. Wklej klucz z console.deepgram.com w Ustawieniach.")
    params = {
        "model": "nova-3",
        "punctuate": "true",
        "smart_format": "true",
        "language": language if (language and language != "auto") else "multi",
    }
    url = f"{DEEPGRAM_LISTEN_URL}?{urllib.parse.urlencode(params)}"
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "api.deepgram.com":
        raise ValueError("Nieprawidłowy adres usługi Deepgram.")
    wav_bytes = encode_wav_pcm16(samples, sample_rate=sample_rate)
    request = urllib.request.Request(
        url,
        data=wav_bytes,
        headers={
            "Authorization": f"Token {key}",
            "Content-Type": "audio/wav",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with cloud_urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise RuntimeError(f"Nieprawidłowy klucz Deepgram API (HTTP {exc.code}).") from exc
        if exc.code == 429:
            raise RuntimeError("Przekroczono limit zapytań Deepgram API (HTTP 429).") from exc
        raise RuntimeError(f"Błąd Deepgram API (HTTP {exc.code}).") from exc
    try:
        return str(
            payload["results"]["channels"][0]["alternatives"][0]["transcript"]
        ).strip()
    except (KeyError, IndexError, TypeError):
        return ""
