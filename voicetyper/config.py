"""Portable JSON settings and history storage."""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "hotkey": "f9",
    "mode": "push_to_talk",
    "language": "pl",
    "microphone": None,
    "model": "tiny",
    "autostart": False,
    "history": [],
}


def app_directory() -> Path:
    # Keep config portable next to the project/script (and next to a packaged exe).
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


class SettingsStore:
    def __init__(self, path: Path | None = None):
        self._portable = path is None
        self.path = path or app_directory() / "config.json"
        self._lock = threading.RLock()
        self.data = dict(DEFAULTS)
        try:
            self.load()
        except OSError:
            if not self._portable:
                raise
            self.path = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "VoiceTyper" / "config.json"
            self.data = dict(DEFAULTS)
            self.load()

    def load(self) -> dict[str, Any]:
        with self._lock:
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data.update(loaded)
            except (OSError, json.JSONDecodeError):
                pass
            if not isinstance(self.data.get("history"), list):
                self.data["history"] = []
            self.data["history"] = [item for item in self.data["history"] if isinstance(item, dict) and isinstance(item.get("text"), str)][:20]
            if self.data.get("mode") not in ("push_to_talk", "toggle"):
                self.data["mode"] = DEFAULTS["mode"]
            if self.data.get("language") not in ("pl", "en"):
                self.data["language"] = DEFAULTS["language"]
            if not isinstance(self.data.get("hotkey"), str) or not self.data["hotkey"]:
                self.data["hotkey"] = DEFAULTS["hotkey"]
            if not isinstance(self.data.get("model"), str) or not self.data["model"]:
                self.data["model"] = DEFAULTS["model"]
            if not isinstance(self.data.get("autostart"), bool):
                self.data["autostart"] = DEFAULTS["autostart"]
            if self.data.get("microphone") is not None and not isinstance(self.data.get("microphone"), str):
                self.data["microphone"] = None
            if not self.path.exists():
                self.save()
            return self.data

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self.data[key] = value
            self.save()

    def add_history(self, text: str) -> None:
        with self._lock:
            self.data["history"] = ([{"text": text}] + self.data.get("history", []))[:20]
            self.save()

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, self.path)
