"""Portable settings plus optional DPAPI-protected dictation history."""
from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any

from .ai_polish import DEFAULT_OLLAMA_URL, VALID_AI_PROVIDERS, sanitize_ai_base_url
from .snippets import sanitize_snippets
from .stats import empty_stats, record_dictation_stats, sanitize_stats
from .window_chrome import sanitize_window_geometry

DEFAULTS: dict[str, Any] = {
    "hotkey": "f9", "ai_edit_hotkey": "f10", "mode": "push_to_talk", "language": "pl",
    "microphone": None, "model": "tiny", "autostart": False, "history": [],
    "history_enabled": True, "history_retention_days": 30, "encrypt_history": False,
    "preview_before_paste": False, "live_preview": False, "streaming_chunks": True,
    "live_insert": False, "gboard_live_typing": True,
    "groq_api_key": "", "deepgram_api_key": "",
    "ai_polish": False, "ai_polish_model": "llama-3.1-8b-instant",
    "ai_provider": "groq", "ai_base_url": DEFAULT_OLLAMA_URL,
    "ai_api_key": "", "ai_custom_model": "qwen2.5:7b",
    "remove_fillers": True, "smart_chat_punctuation": True, "smart_spacing": True,
    "sound_cues": True, "duck_audio": False,
    "voice_commands": True, "voice_send_command": False,
    "auto_stop_silence": False, "auto_stop_seconds": 2.2,
    "format_mode": "plain", "dictionary": {}, "replacements": {}, "snippets": {}, "profiles": {},
    "stats": empty_stats(),
    "mic_gain": 1.0, "auto_gain": True, "noise_gate": 0.002,
    "pause_tolerance": "natural", "two_pass_finalize": True,
    "pill_preview": False, "pill_duration": 1.1,
    "onboarded": False, "release_channel": "stable", "fast_code_updates": True,
    "theme": "system",
    "close_to_tray": True,
    "minimize_to_tray": False,
    "start_minimized": True,
    "auto_check_updates": True,
    "update_source_url": "",
    "window_geometry": None,
}


def resolve_capture_options(settings: dict[str, Any], profile: dict[str, Any] | None = None) -> tuple[str, str]:
    """The explicitly selected language is global; app profiles may only change formatting."""
    profile = profile or {}
    language = settings.get("language", "pl")
    if language not in ("pl", "en", "auto"):
        language = "pl"
    format_mode = profile.get("format_mode", settings.get("format_mode", "plain"))
    if format_mode not in ("plain", "bullets", "code"):
        format_mode = settings.get("format_mode", "plain")
    return language, format_mode


def app_directory() -> Path:
    if getattr(sys, "frozen", False):
        local_app_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return local_app_data / "VoiceTyper"
    return Path(__file__).resolve().parent.parent


class SettingsStore:
    def __init__(self, path: Path | None = None):
        self._portable = path is None
        self.path = path or app_directory() / "config.json"
        self._lock = threading.RLock()
        self.data = deepcopy(DEFAULTS)
        if path is None and getattr(sys, "frozen", False):
            legacy = Path(sys.executable).resolve().parent / "config.json"
            if not self.path.exists() and legacy.is_file():
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(legacy, self.path)
                except OSError:
                    self.path = legacy
        try:
            self.load()
        except OSError:
            fallback = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "VoiceTyper" / "config.json"
            if not self._portable or self.path == fallback:
                raise
            self.path = fallback
            self.data = deepcopy(DEFAULTS)
            self.load()

    def load(self) -> dict[str, Any]:
        with self._lock:
            encrypted_history = None
            encrypted_groq_key = None
            encrypted_deepgram_key = None
            encrypted_ai_key = None
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    encrypted_history = loaded.pop("history_protected", None)
                    encrypted_groq_key = loaded.pop("groq_api_key_protected", None)
                    encrypted_deepgram_key = loaded.pop("deepgram_api_key_protected", None)
                    encrypted_ai_key = loaded.pop("ai_api_key_protected", None)
                    self.data.update(loaded)
            except (OSError, json.JSONDecodeError):
                pass
            if encrypted_history and self.data.get("encrypt_history"):
                self.data["history"] = self._unprotect_history(encrypted_history)
            if encrypted_groq_key:
                self.data["groq_api_key"] = self._unprotect_secret(encrypted_groq_key)
            if encrypted_deepgram_key:
                self.data["deepgram_api_key"] = self._unprotect_secret(encrypted_deepgram_key)
            if encrypted_ai_key:
                self.data["ai_api_key"] = self._unprotect_secret(encrypted_ai_key)
            self._sanitize()
            if not self.path.exists():
                self.save()
            return self.data

    def _sanitize(self):
        if not isinstance(self.data.get("history"), list):
            self.data["history"] = []
        history = []
        for item in self.data["history"]:
            if isinstance(item, str):
                item = {"text": item}
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                history.append(item)
        self.data["history"] = history[:20]
        valid = {
            "mode": ("push_to_talk", "toggle"),
            "language": ("pl", "en", "auto"),
            "format_mode": ("plain", "bullets", "code"),
            "model": (
                "tiny", "base", "small", "parakeet-v3",
                "large-v3-turbo", "groq-turbo", "deepgram-nova3",
            ),
            "release_channel": ("stable", "preview"),
            "theme": ("system", "dark", "light"),
            "pause_tolerance": ("short", "natural", "long"),
            "ai_polish_model": ("llama-3.1-8b-instant", "llama-3.3-70b-versatile"),
            "ai_provider": VALID_AI_PROVIDERS,
        }
        for key, choices in valid.items():
            if self.data.get(key) not in choices:
                self.data[key] = DEFAULTS[key]
        if not isinstance(self.data.get("hotkey"), str) or not self.data["hotkey"]:
            self.data["hotkey"] = DEFAULTS["hotkey"]
        if not isinstance(self.data.get("ai_edit_hotkey"), str):
            self.data["ai_edit_hotkey"] = DEFAULTS["ai_edit_hotkey"]
        for secret_key in ("groq_api_key", "deepgram_api_key", "ai_api_key"):
            if not isinstance(self.data.get(secret_key), str):
                self.data[secret_key] = ""
        self.data["ai_base_url"] = sanitize_ai_base_url(self.data.get("ai_base_url"), DEFAULT_OLLAMA_URL)
        custom_model = self.data.get("ai_custom_model")
        if not isinstance(custom_model, str) or not custom_model.strip():
            self.data["ai_custom_model"] = DEFAULTS["ai_custom_model"]
        else:
            self.data["ai_custom_model"] = custom_model.strip()
        source_url = self.data.get("update_source_url")
        if not isinstance(source_url, str):
            self.data["update_source_url"] = ""
        else:
            cleaned_url = source_url.strip()
            if cleaned_url and not cleaned_url.lower().startswith("https://"):
                self.data["update_source_url"] = ""
            else:
                self.data["update_source_url"] = cleaned_url
        for key in (
            "autostart", "history_enabled", "encrypt_history", "preview_before_paste",
            "live_preview", "streaming_chunks", "live_insert", "gboard_live_typing",
            "ai_polish", "sound_cues", "duck_audio", "voice_commands", "voice_send_command",
            "auto_stop_silence", "pill_preview", "onboarded", "fast_code_updates",
            "close_to_tray", "minimize_to_tray", "start_minimized", "auto_check_updates",
            "auto_gain", "two_pass_finalize",
            "remove_fillers", "smart_chat_punctuation", "smart_spacing",
        ):
            if not isinstance(self.data.get(key), bool):
                self.data[key] = DEFAULTS[key]
        self.data["window_geometry"] = sanitize_window_geometry(self.data.get("window_geometry"))
        if self.data.get("microphone") is not None and not isinstance(self.data.get("microphone"), str):
            self.data["microphone"] = None
        for key in ("dictionary", "replacements", "profiles"):
            if not isinstance(self.data.get(key), dict):
                self.data[key] = {}
        self.data["snippets"] = sanitize_snippets(self.data.get("snippets"))
        self.data["stats"] = sanitize_stats(self.data.get("stats"))
        self.data["history_retention_days"] = self._clamp_int(self.data.get("history_retention_days"), 30, 0, 365)
        self.data["mic_gain"] = self._clamp_float(self.data.get("mic_gain"), 1.0, 0.5, 3.0)
        gate = self._clamp_float(self.data.get("noise_gate"), 0.002, 0.0, 0.08)
        if abs(gate - 0.006) < 1e-9:
            gate = 0.002  # Replace the older aggressive default that clipped quiet syllables.
        self.data["noise_gate"] = gate
        self.data["pill_duration"] = self._clamp_float(self.data.get("pill_duration"), 1.1, 0.3, 5.0)
        self.data["auto_stop_seconds"] = self._clamp_float(self.data.get("auto_stop_seconds"), 2.2, 0.8, 6.0)
        self._prune_history()

    @staticmethod
    def _clamp_int(value, default, low, high):
        try:
            return max(low, min(high, int(value)))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _clamp_float(value, default, low, high):
        try:
            return max(low, min(high, float(value)))
        except (TypeError, ValueError):
            return default

    def _prune_history(self):
        days = self.data.get("history_retention_days", 30)
        if not days:
            return
        import time
        cutoff = time.time() - days * 86400
        self.data["history"] = [
            item for item in self.data["history"]
            if not isinstance(item.get("timestamp"), (int, float)) or item["timestamp"] >= cutoff
        ][:20]

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            previous = self.data.get(key, None)
            existed = key in self.data
            self.data[key] = value
            if key in ("history_retention_days", "history_enabled"):
                self._prune_history()
            try:
                self.save()
            except Exception:
                if existed:
                    self.data[key] = previous
                else:
                    self.data.pop(key, None)
                raise

    def reset(self, preserve_keys: tuple[str, ...] = ("history",)) -> dict[str, Any]:
        """Reset all settings to fresh defaults in a single atomic save."""
        with self._lock:
            previous = deepcopy(self.data)
            fresh = deepcopy(DEFAULTS)
            for key in preserve_keys:
                if key in previous:
                    fresh[key] = deepcopy(previous[key])
            self.data = fresh
            self._sanitize()
            try:
                self.save()
            except Exception:
                self.data = previous
                raise
            return self.data

    def add_history(self, text: str) -> None:
        with self._lock:
            if not self.data.get("history_enabled", True) or not text:
                return
            import time
            self.data["history"] = ([{"text": text, "timestamp": time.time()}] + self.data.get("history", []))[:20]
            self._prune_history()
            self.save()

    def delete_history(self, index: int) -> None:
        with self._lock:
            rows = self.data.get("history", [])
            if 0 <= index < len(rows):
                rows.pop(index)
                self.save()

    def clear_history(self) -> None:
        with self._lock:
            self.data["history"] = []
            self.save()

    def record_stats(self, text: str, model_name: str, latency_ms: int | None = None) -> dict[str, Any]:
        with self._lock:
            updated = record_dictation_stats(
                self.data.get("stats", empty_stats()),
                text=text,
                model_name=model_name,
                latency_ms=latency_ms,
            )
            self.data["stats"] = updated
            self.save()
            return updated

    def reset_stats(self) -> dict[str, Any]:
        with self._lock:
            self.data["stats"] = empty_stats()
            self.save()
            return self.data["stats"]

    def _unprotect_history(self, encoded: str) -> list:
        try:
            import win32crypt
            blob = base64.b64decode(encoded)
            _description, raw = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _unprotect_secret(self, encoded: str) -> str:
        try:
            import win32crypt
            blob = base64.b64decode(encoded)
            _description, raw = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
            return raw.decode("utf-8")
        except Exception:
            return ""

    def save(self) -> None:
        with self._lock:
            self._prune_history()
            payload = deepcopy(self.data)
            payload.pop("history_protected", None)
            payload.pop("groq_api_key_protected", None)
            payload.pop("deepgram_api_key_protected", None)
            payload.pop("ai_api_key_protected", None)
            for plain_key, protected_key, label in (
                ("groq_api_key", "groq_api_key_protected", "VoiceTyper Groq API key"),
                ("deepgram_api_key", "deepgram_api_key_protected", "VoiceTyper Deepgram API key"),
                ("ai_api_key", "ai_api_key_protected", "VoiceTyper custom AI API key"),
            ):
                secret = str(payload.get(plain_key) or "").strip()
                if secret and sys.platform == "win32":
                    try:
                        import win32crypt
                        encrypted = win32crypt.CryptProtectData(
                            secret.encode("utf-8"), label, None, None, None, 0
                        )
                        payload[protected_key] = base64.b64encode(encrypted).decode("ascii")
                        payload[plain_key] = ""
                    except Exception:
                        pass
            if payload.get("encrypt_history"):
                try:
                    import win32crypt
                    raw = json.dumps(payload.get("history", []), ensure_ascii=False).encode("utf-8")
                    encrypted = win32crypt.CryptProtectData(raw, "VoiceTyper history", None, None, None, 0)
                    payload["history_protected"] = base64.b64encode(encrypted).decode("ascii")
                    payload.pop("history", None)
                except Exception as exc:
                    raise RuntimeError(f"Nie można zaszyfrować historii Windows DPAPI: {exc}") from exc
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, self.path)
