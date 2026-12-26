"""Per-application service container (database, settings, secrets, AI cancellation)."""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from .db import Database
from .settings_store import SecretStore, SettingsStore


class CancelRegistry:
    """Tracks in-flight AI requests so the browser can cancel them."""

    def __init__(self) -> None:
        self._events: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def register(self, request_id: str) -> threading.Event:
        event = threading.Event()
        with self._lock:
            self._events[request_id] = event
        return event

    def cancel(self, request_id: str) -> bool:
        with self._lock:
            event = self._events.get(request_id)
        if event:
            event.set()
            return True
        return False

    def remove(self, request_id: str) -> None:
        with self._lock:
            self._events.pop(request_id, None)


class Services:
    """Everything a request handler needs; stored in ``app.extensions["sps"]``."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.db_path = data_dir / "smart_policing.db"
        self.log_dir = data_dir / "logs"
        self.db = Database(self.db_path)
        self.settings = SettingsStore(self.db)
        self.secrets = SecretStore(data_dir)
        self.cancels = CancelRegistry()
        # Last connection-test result per cloud provider (never contains secrets).
        self.llm_test_results: dict[str, dict[str, Any]] = {}
