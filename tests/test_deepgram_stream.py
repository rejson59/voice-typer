import json
import socket
import struct
import threading
import unittest

import numpy as np

from voicetyper.deepgram_stream import (
    DeepgramLiveSession,
    build_deepgram_path,
    encode_ws_frame,
    float32_to_pcm16,
    parse_deepgram_message,
    read_ws_frame,
)


def _server_ws_frame(opcode: int, payload: bytes) -> bytes:
    """Build an unmasked server->client RFC 6455 frame."""
    header = bytearray([0x80 | opcode])
    n = len(payload)
    if n < 126:
        header.append(n)
    elif n < 65536:
        header.append(126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", n))
    return bytes(header) + payload


class DeepgramStreamTests(unittest.TestCase):
    def test_build_deepgram_path_and_pcm16_conversion(self):
        path_pl = build_deepgram_path("pl", 16000)
        self.assertIn("model=nova-3", path_pl)
        self.assertIn("language=pl", path_pl)
        self.assertIn("interim_results=true", path_pl)

        path_auto = build_deepgram_path("auto", 16000)
        self.assertIn("language=multi", path_auto)

        pcm = float32_to_pcm16(np.array([-1.5, 0.0, 1.5], dtype=np.float32))
        values = struct.unpack("<3h", pcm)
        self.assertEqual(values, (-32767, 0, 32767))

    def test_ws_frame_encode_and_decode_roundtrip_small_and_medium(self):
        for payload in (b"hello", b"x" * 300):
            s1, s2 = socket.socketpair()
            try:
                frame = encode_ws_frame(0x1, payload, mask_key=b"\x12\x34\x56\x78")
                s1.sendall(frame)
                opcode, decoded = read_ws_frame(s2)
                self.assertEqual(opcode, 0x1)
                self.assertEqual(decoded, payload)
            finally:
                s1.close()
                s2.close()

    def test_parse_deepgram_message(self):
        raw = json.dumps({
            "type": "Results",
            "is_final": True,
            "channel": {"alternatives": [{"transcript": "Dzień dobry"}]},
        })
        self.assertEqual(parse_deepgram_message(raw), ("Dzień dobry", True))
        self.assertEqual(parse_deepgram_message("not-json"), ("", False))
        self.assertEqual(parse_deepgram_message(json.dumps({"type": "Metadata"})), ("", False))

    def test_session_streams_pcm_and_emits_partial_commit_and_finish(self):
        client_sock, server_sock = socket.socketpair()
        partials = []
        commits = []
        finished = threading.Event()
        errors = []
        received_binary = bytearray()
        received_text = []

        def fake_server():
            try:
                sent_interim = False
                while True:
                    op, payload = read_ws_frame(server_sock)
                    if op == 0x2:
                        received_binary.extend(payload)
                        if not sent_interim:
                            sent_interim = True
                            interim = json.dumps({
                                "type": "Results",
                                "is_final": False,
                                "channel": {"alternatives": [{"transcript": "Cześć"}]},
                            }).encode("utf-8")
                            server_sock.sendall(_server_ws_frame(0x1, interim))
                    elif op == 0x1:
                        text = payload.decode("utf-8")
                        received_text.append(text)
                        if "CloseStream" in text:
                            final_msg = json.dumps({
                                "type": "Results",
                                "is_final": True,
                                "channel": {"alternatives": [{"transcript": "Cześć świecie"}]},
                            }).encode("utf-8")
                            server_sock.sendall(_server_ws_frame(0x1, final_msg))
                            server_sock.sendall(_server_ws_frame(0x8, b""))
                            break
                    elif op == 0x8:
                        break
            finally:
                server_sock.close()

        srv_thread = threading.Thread(target=fake_server, daemon=True)
        srv_thread.start()

        session = DeepgramLiveSession(
            "dg_test_key",
            language="pl",
            on_partial=lambda seg, txt: partials.append((seg, txt)),
            on_commit=lambda seg, txt: commits.append((seg, txt)),
            on_finished=lambda err: (errors.append(err), finished.set()),
            socket_factory=lambda _key, _path, _timeout: client_sock,
        )
        tone = np.full(1600, 0.25, dtype=np.float32)
        session.feed(tone)
        session.finish(timeout=3.0)
        self.assertTrue(finished.wait(timeout=3.0))

        srv_thread.join(timeout=2.0)
        self.assertEqual(errors, [""])
        self.assertGreater(len(received_binary), 0)
        self.assertTrue(any("CloseStream" in msg for msg in received_text))
        self.assertEqual(partials, [(0, "Cześć")])
        self.assertEqual(commits, [(0, "Cześć świecie")])

    def test_missing_api_key_reports_error_on_finish(self):
        errors = []
        done = threading.Event()
        session = DeepgramLiveSession(
            "",
            on_finished=lambda err: (errors.append(err), done.set()),
        )
        session.finish(timeout=2.0)
        self.assertTrue(done.wait(timeout=2.0))
        self.assertTrue(errors and "Deepgram" in errors[0])


if __name__ == "__main__":
    unittest.main()
