"""Persistent, validated application settings (non-secret) and backend-only secrets.

Non-secret settings live in the SQLite ``settings`` table. API keys live in
``secrets.json`` inside the per-user data directory (file mode 0600 where the
OS supports it) or in environment variables, which take precedence. Keys are
never returned to the browser - only a masked hint.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .config import env_ollama_url
from .db import Database, utc_now
from .hotspots import HotspotParamError, validate_params

PROVIDERS = {
    "ollama": {"label": "Local Ollama", "kind": "local"},
    "openai": {"label": "OpenAI-compatible API", "kind": "cloud"},
    "anthropic": {"label": "Anthropic Claude", "kind": "cloud"},
    "nvidia": {"label": "NVIDIA API (OpenAI-compatible)", "kind": "cloud"},
}
CLOUD_DEFAULT_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "nvidia": "https://integrate.api.nvidia.com/v1",
}
SECRET_ENV = {
    "openai": "SPS_OPENAI_API_KEY",
    "anthropic": "SPS_ANTHROPIC_API_KEY",
    "nvidia": "SPS_NVIDIA_API_KEY",
}
DEFAULT_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
DEFAULT_TILE_ATTRIBUTION = "&copy; OpenStreetMap contributors"


def defaults() -> dict[str, Any]:
    return {
        "llm.provider": "ollama",
        "ollama.url": env_ollama_url(),
        "ollama.model": "",
        "openai.base_url": CLOUD_DEFAULT_URLS["openai"],
        "openai.model": "",
        "anthropic.base_url": CLOUD_DEFAULT_URLS["anthropic"],
        "anthropic.model": "",
        "nvidia.base_url": CLOUD_DEFAULT_URLS["nvidia"],
        "nvidia.model": "",
        "ai.timeout_s": 180,
        "ai.temperature": 0.2,
        "cloud.include_narratives": False,
        "map.tile_url": DEFAULT_TILE_URL,
        "map.tile_attribution": DEFAULT_TILE_ATTRIBUTION,
        "hotspot.params": validate_params({}),
    }


class SettingsError(ValueError):
    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("invalid settings")
        self.errors = errors


def _valid_http_url(value: Any, field: str, errors: dict[str, str], allow_template: bool = False) -> str | None:
    if not isinstance(value, str) or not value.strip():
        errors[field] = "A URL is required."
        return None
    value = value.strip().rstrip("/")
    if len(value) > 300:
        errors[field] = "URL is too long."
        return None
    probe = value.replace("{s}", "a").replace("{z}", "1").replace("{x}", "1").replace("{y}", "1").replace("{r}", "")
    parsed = urlparse(probe)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password:
        errors[field] = "Use an http:// or https:// URL without embedded credentials."
        return None
    if allow_template and not all(t in value for t in ("{z}", "{x}", "{y}")):
        errors[field] = "Tile URL must contain {z}, {x} and {y}."
        return None
    return value


def _model_name(value: Any, field: str, errors: dict[str, str]) -> str | None:
    value = (value or "").strip() if isinstance(value, str) else ""
    if value and not re.fullmatch(r"[A-Za-z0-9._:/@+\-]{1,200}", value):
        errors[field] = "Model names may contain letters, digits and . _ : / @ + - only."
        return None
    return value


def validate_settings(changes: Any) -> dict[str, Any]:
    if not isinstance(changes, dict):
        raise SettingsError({"_": "Expected an object."})
    known = defaults()
    errors, out = {}, {}
    for key, value in changes.items():
        if key not in known:
            errors[key] = "Unknown setting."
            continue
        if key == "llm.provider":
            if value not in PROVIDERS:
                errors[key] = "Unknown provider."
            else:
                out[key] = value
        elif key in ("ollama.url", "openai.base_url", "anthropic.base_url", "nvidia.base_url"):
            v = _valid_http_url(value, key, errors)
            if v:
                out[key] = v
        elif key.endswith(".model"):
            v = _model_name(value, key, errors)
            if v is not None:
                out[key] = v
        elif key == "ai.timeout_s":
            try:
                v = int(value)
                if not 10 <= v <= 900:
                    raise ValueError
                out[key] = v
            except (TypeError, ValueError):
                errors[key] = "Timeout must be between 10 and 900 seconds."
        elif key == "ai.temperature":
            try:
                v = float(value)
                if not 0 <= v <= 1.5:
                    raise ValueError
                out[key] = round(v, 2)
            except (TypeError, ValueError):
                errors[key] = "Temperature must be between 0 and 1.5."
        elif key == "cloud.include_narratives":
            if not isinstance(value, bool):
                errors[key] = "Must be true or false."
            else:
                out[key] = value
        elif key == "map.tile_url":
            v = _valid_http_url(value, key, errors, allow_template=True)
            if v:
                out[key] = v
        elif key == "map.tile_attribution":
            if not isinstance(value, str) or len(value) > 300:
                errors[key] = "Attribution must be text up to 300 characters."
            else:
                out[key] = value.strip()
        elif key == "hotspot.params":
            try:
                out[key] = validate_params(value)
            except HotspotParamError as exc:
                errors[key] = str(exc)
    if errors:
        raise SettingsError(errors)
    return out


class SettingsStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def all(self) -> dict[str, Any]:
        values = defaults()
        for row in self.db.query("SELECT key, value_json FROM settings"):
            if row["key"] in values:
                try:
                    values[row["key"]] = json.loads(row["value_json"])
                except json.JSONDecodeError:
                    pass
        return values

    def get(self, key: str) -> Any:
        return self.all()[key]

    def update(self, changes: Any) -> dict[str, Any]:
        clean = validate_settings(changes)
        now = utc_now()
        with self.db.transaction() as conn:
            for key, value in clean.items():
                conn.execute(
                    "INSERT INTO settings (key, value_json, updated_at) VALUES (?,?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
                    (key, json.dumps(value), now))
        return self.all()


def mask_secret(value: str | None) -> str:
    if not value:
        return ""
    tail = value[-4:] if len(value) >= 12 else ""
    return "••••••••" + tail


class SecretStore:
    """API keys kept server-side only. Environment variables override the file."""

    def __init__(self, data_dir: Path) -> None:
        self.path = Path(data_dir) / "secrets.json"
        self._lock = threading.Lock()

    def _read(self) -> dict[str, str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _write(self, data: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def get(self, provider: str) -> str:
        env_name = SECRET_ENV.get(provider)
        if env_name and os.environ.get(env_name, "").strip():
            return os.environ[env_name].strip()
        return self._read().get(provider) or ""

    def source(self, provider: str) -> str | None:
        env_name = SECRET_ENV.get(provider)
        if env_name and os.environ.get(env_name, "").strip():
            return "environment"
        return "file" if self._read().get(provider) else None

    def set(self, provider: str, key: Any) -> None:
        if provider not in SECRET_ENV:
            raise SettingsError({"provider": "Unknown cloud provider."})
        key = (key or "").strip()
        if not key or len(key) > 500 or any(c.isspace() for c in key) or not key.isprintable():
            raise SettingsError({"api_key": "Enter a valid API key (no spaces, up to 500 characters)."})
        with self._lock:
            data = self._read()
            data[provider] = key
            self._write(data)

    def clear(self, provider: str | None = None) -> None:
        with self._lock:
            data = self._read()
            if provider:
                data.pop(provider, None)
            else:
                data = {}
            if data:
                self._write(data)
            elif self.path.exists():
                self.path.unlink()

    def all_values(self) -> list[str]:
        values = [self.get(p) for p in SECRET_ENV]
        return [v for v in values if v]

    def status(self) -> dict[str, dict[str, Any]]:
        return {p: {"configured": bool(self.get(p)), "masked": mask_secret(self.get(p)), "source": self.source(p),
                    "env_var": SECRET_ENV[p]} for p in SECRET_ENV}
