"""Zero-dependency RFC 6455 WebSocket streaming client for Deepgram Nova-3 (~150 ms live STT)."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import socket
import ssl
import struct
import threading
import urllib.parse

import numpy as np

DEEPGRAM_WS_HOST = "api.deepgram.com"
DEEPGRAM_WS_PORT = 443
DEEPGRAM_WS_PATH = "/v1/listen"
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def build_deepgram_path(language: str | None = "pl", sample_rate: int = 16000) -> str:
    params = {
        "model": "nova-3",
        "encoding": "linear16",
        "sample_rate": str(int(sample_rate)),
        "channels": "1",
        "interim_results": "true",
        "punctuate": "true",
        "smart_format": "true",
        "endpointing": "350",
        "utterance_end_ms": "1000",
    }
    if language and language != "auto":
        params["language"] = language
    else:
        params["language"] = "multi"
    return f"{DEEPGRAM_WS_PATH}?{urllib.parse.urlencode(params)}"


def float32_to_pcm16(samples: np.ndarray) -> bytes:
    mono = np.asarray(samples, dtype=np.float32).reshape(-1)
    if mono.size == 0:
        return b""
    clipped = np.clip(mono, -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def encode_ws_frame(opcode: int, payload: bytes, mask_key: bytes | None = None) -> bytes:
    """Encode a single client-to-server masked RFC 6455 WebSocket frame."""
    key = mask_key if mask_key is not None else os.urandom(4)
    length = len(payload)
    header = bytearray()
    header.append(0x80 | (opcode & 0x0F))
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    header.extend(key)
    masked = bytes(b ^ key[i & 3] for i, b in enumerate(payload))
    return bytes(header) + masked


def _recv_exact(sock, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        part = sock.recv(size - len(chunks))
        if not part:
            raise EOFError("WebSocket closed")
        chunks.extend(part)
    return bytes(chunks)


def read_ws_frame(sock) -> tuple[int, bytes]:
    """Read and reassemble one server-to-client WebSocket message."""
    message = bytearray()
    first_opcode = None
    while True:
        head = _recv_exact(sock, 2)
        fin = bool(head[0] & 0x80)
        opcode = head[0] & 0x0F
        masked = bool(head[1] & 0x80)
        length = head[1] & 0x7F
        if length == 126:
            length = struct.unpack("!H", _recv_exact(sock, 2))[0]
        elif length == 127:
            length = struct.unpack("!Q", _recv_exact(sock, 8))[0]
        mask_key = _recv_exact(sock, 4) if masked else None
        payload = _recv_exact(sock, length) if length else b""
        if mask_key is not None:
            payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
        if opcode >= 0x08:
            # Control frames (PING/PONG/CLOSE) are never fragmented.
            return opcode, payload
        if first_opcode is None:
            first_opcode = opcode
        message.extend(payload)
        if fin:
            return first_opcode, bytes(message)


def parse_deepgram_message(raw_text: str) -> tuple[str, bool]:
    """Extract ``(transcript, is_final)`` from a Deepgram JSON WebSocket frame."""
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError:
        return "", False
    if not isinstance(payload, dict) or payload.get("type") != "Results":
        return "", False
    channel = payload.get("channel") or {}
    alternatives = channel.get("alternatives") or []
    if not alternatives or not isinstance(alternatives[0], dict):
        return "", False
    transcript = str(alternatives[0].get("transcript") or "").strip()
    is_final = bool(payload.get("is_final"))
    return transcript, is_final


def _open_deepgram_socket(api_key: str, path: str, timeout: float = 8.0) -> ssl.SSLSocket:
    ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
    expected_accept = base64.b64encode(
        hashlib.sha1((ws_key + _WS_GUID).encode("ascii")).digest()
    ).decode("ascii")

    raw_sock = socket.create_connection((DEEPGRAM_WS_HOST, DEEPGRAM_WS_PORT), timeout=timeout)
    context = ssl.create_default_context()
    tls_sock = context.wrap_socket(raw_sock, server_hostname=DEEPGRAM_WS_HOST)
    tls_sock.settimeout(timeout)

    request = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {DEEPGRAM_WS_HOST}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Authorization: Token {api_key}\r\n"
        f"Sec-WebSocket-Key: {ws_key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n"
        f"User-Agent: VoiceTyper\r\n\r\n"
    ).encode("ascii")
    tls_sock.sendall(request)

    response = bytearray()
    while b"\r\n\r\n" not in response:
        chunk = tls_sock.recv(1024)
        if not chunk:
            tls_sock.close()
            raise ConnectionError("Brak odpowiedzi podczas łączenia z Deepgram.")
        response.extend(chunk)
        if len(response) > 16384:
            tls_sock.close()
            raise ConnectionError("Nieprawidłowy nagłówek odpowiedzi Deepgram.")

    header_block = response.split(b"\r\n\r\n", 1)[0].decode("iso-8859-1", errors="replace")
    lines = header_block.split("\r\n")
    status_line = lines[0] if lines else ""
    if " 101 " not in status_line:
        tls_sock.close()
        if " 401 " in status_line or " 403 " in status_line:
            raise RuntimeError("Nieprawidłowy klucz Deepgram API (HTTP 401/403).")
        raise RuntimeError(f"Deepgram odrzucił połączenie WebSocket ({status_line}).")

    headers = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    if headers.get("sec-websocket-accept") != expected_accept:
        tls_sock.close()
        raise RuntimeError("Błąd weryfikacji handshake WebSocket Deepgram.")
    return tls_sock


class DeepgramLiveSession:
    """True bidirectional WebSocket streaming session matching ``RealtimeLiveSession``'s API."""

    def __init__(
        self,
        api_key: str,
        *,
        language: str | None = "pl",
        sample_rate: int = 16000,
        noise_gate: float = 0.002,
        auto_stop_silence_seconds: float | None = None,
        on_partial=None,
        on_commit=None,
        on_finished=None,
        on_auto_stop=None,
        socket_factory=None,
    ):
        self.api_key = (api_key or "").strip()
        self.language = language
        self.sample_rate = int(sample_rate)
        self.noise_gate = max(0.0, float(noise_gate))
        self.speech_rms = max(0.008, self.noise_gate * 2.5)
        self.auto_stop_samples = (
            max(1, int(self.sample_rate * float(auto_stop_silence_seconds)))
            if auto_stop_silence_seconds is not None and auto_stop_silence_seconds > 0
            else None
        )
        self.on_partial = on_partial
        self.on_commit = on_commit
        self.on_finished = on_finished
        self.on_auto_stop = on_auto_stop
        self._socket_factory = socket_factory or _open_deepgram_socket

        self._send_queue: queue.Queue[bytes | None] = queue.Queue(maxsize=400)
        self._lock = threading.Lock()
        self._sock = None
        self._cancelled = False
        self._finishing = False
        self._error = ""
        self._had_speech = False
        self._silence_samples = 0
        self._auto_stop_triggered = False
        self._segment_id = 0
        self._last_partial_text = ""

        self._worker = threading.Thread(
            target=self._run,
            name="VoiceTyper-deepgram-ws",
            daemon=True,
        )
        self._worker.start()

    def feed(self, frame: np.ndarray) -> None:
        samples = np.asarray(frame, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            return
        trigger_auto_stop = False
        with self._lock:
            if self._cancelled or self._finishing:
                return
            rms = float(np.sqrt(np.mean(samples * samples)))
            if rms >= self.speech_rms:
                self._had_speech = True
                self._silence_samples = 0
            elif self._had_speech:
                self._silence_samples += samples.size
                if (
                    self.auto_stop_samples is not None
                    and not self._auto_stop_triggered
                    and self._silence_samples >= self.auto_stop_samples
                ):
                    self._auto_stop_triggered = True
                    trigger_auto_stop = True

        pcm = float32_to_pcm16(samples)
        if pcm:
            try:
                self._send_queue.put_nowait(pcm)
            except queue.Full:
                pass
        if trigger_auto_stop and self.on_auto_stop is not None:
            self.on_auto_stop()

    def finish_async(self) -> None:
        with self._lock:
            if self._finishing:
                return
            self._finishing = True
        try:
            self._send_queue.put_nowait(None)
        except queue.Full:
            pass

    def finish(self, timeout: float | None = None) -> None:
        self.finish_async()
        self._worker.join(timeout=timeout)

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            self._finishing = True
            sock = self._sock
        try:
            self._send_queue.put_nowait(None)
        except queue.Full:
            pass
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

    def _sender_loop(self, sock) -> None:
        try:
            while True:
                item = self._send_queue.get()
                with self._lock:
                    if self._cancelled:
                        return
                if item is None:
                    # Flush any remaining audio in Deepgram and request graceful stream close.
                    sock.sendall(encode_ws_frame(0x1, b'{"type":"Finalize"}'))
                    sock.sendall(encode_ws_frame(0x1, b'{"type":"CloseStream"}'))
                    return
                sock.sendall(encode_ws_frame(0x2, item))
        except Exception:
            pass

    def _run(self) -> None:
        sock = None
        try:
            if not self.api_key:
                raise ValueError(
                    "Brak klucza Deepgram API. Wklej klucz z console.deepgram.com w Ustawieniach."
                )
            path = build_deepgram_path(self.language, self.sample_rate)
            sock = self._socket_factory(self.api_key, path, 8.0)
            with self._lock:
                if self._cancelled:
                    return
                self._sock = sock
            sock.settimeout(1.5)

            sender = threading.Thread(
                target=self._sender_loop,
                args=(sock,),
                name="VoiceTyper-deepgram-tx",
                daemon=True,
            )
            sender.start()

            while True:
                with self._lock:
                    if self._cancelled:
                        return
                    finishing = self._finishing
                try:
                    opcode, payload = read_ws_frame(sock)
                except socket.timeout:
                    if finishing:
                        # Grace window elapsed after CloseStream.
                        break
                    continue
                except (EOFError, OSError):
                    break

                if opcode == 0x8:  # CLOSE
                    break
                if opcode == 0x9:  # PING -> reply PONG
                    try:
                        sock.sendall(encode_ws_frame(0xA, payload))
                    except Exception:
                        break
                    continue
                if opcode != 0x1:  # Only handle JSON text frames
                    continue

                transcript, is_final = parse_deepgram_message(
                    payload.decode("utf-8", errors="replace")
                )
                if not transcript:
                    continue
                with self._lock:
                    if self._cancelled:
                        return
                    seg_id = self._segment_id
                    if is_final:
                        self._segment_id += 1
                        self._last_partial_text = ""
                    else:
                        self._last_partial_text = transcript
                if is_final:
                    if self.on_commit is not None:
                        self.on_commit(seg_id, transcript)
                else:
                    if self.on_partial is not None:
                        self.on_partial(seg_id, transcript)

            # If stream ended while an interim transcript was never promoted to final, commit it.
            with self._lock:
                dangling = self._last_partial_text
                seg_id = self._segment_id
                cancelled = self._cancelled
                self._last_partial_text = ""
            if dangling and not cancelled and self.on_commit is not None:
                self.on_commit(seg_id, dangling)
        except Exception as exc:
            with self._lock:
                if not self._cancelled:
                    self._error = str(exc)
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
            with self._lock:
                self._sock = None
                cancelled = self._cancelled
                error = self._error
            if not cancelled and self.on_finished is not None:
                self.on_finished(error)
