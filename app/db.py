"""SQLite storage with versioned schema migrations.

Schema (version 1)
------------------
incidents        one row per recorded incident (see docs in README_FIRST.txt)
  id             INTEGER primary key (internal)
  ref            TEXT unique, application-generated reference (INC-..., DEMO-...)
  external_ref   TEXT, optional reference carried over from an imported file
  narrative      TEXT, the original narrative, stored verbatim
  category       TEXT, one of app.validation.CATEGORIES
  occurred_at    TEXT 'YYYY-MM-DDTHH:MM' local time, NULL when unknown
  reported_at    TEXT 'YYYY-MM-DDTHH:MM' local time
  location_text  TEXT, free-text location description
  latitude       REAL NULL / longitude REAL NULL (both or neither)
  source         TEXT user | import | demo | ai_analysis (provenance)
  source_detail  TEXT, e.g. import batch label
  priority       TEXT high | medium | low | unassessed
  status         TEXT new | under_review | verified | closed
  analysis_json  TEXT NULL, validated structured analysis metadata
  created_at / updated_at  TEXT ISO-8601 UTC timestamps
fir_drafts       optional FIR-style draft details per incident (JSON)
settings         non-secret application settings (JSON values)
import_batches   audit of CSV/JSON imports
schema_version   applied migration version

"Event time" used for date filtering is COALESCE(occurred_at, reported_at).
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

SCHEMA_VERSION = 1

EVENT_TIME_SQL = "COALESCE(occurred_at, reported_at)"

_MIGRATIONS = {
    1: [
        """
        CREATE TABLE IF NOT EXISTS incidents (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            ref           TEXT NOT NULL UNIQUE,
            external_ref  TEXT,
            narrative     TEXT NOT NULL,
            category      TEXT NOT NULL,
            occurred_at   TEXT,
            reported_at   TEXT NOT NULL,
            location_text TEXT,
            latitude      REAL,
            longitude     REAL,
            source        TEXT NOT NULL CHECK (source IN ('user','import','demo','ai_analysis')),
            source_detail TEXT,
            priority      TEXT NOT NULL CHECK (priority IN ('high','medium','low','unassessed')),
            status        TEXT NOT NULL CHECK (status IN ('new','under_review','verified','closed')),
            analysis_json TEXT,
            created_at    TEXT NOT NULL,
            updated_at    TEXT NOT NULL,
            CHECK ((latitude IS NULL AND longitude IS NULL) OR
                   (latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180))
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_incidents_event_time ON incidents (COALESCE(occurred_at, reported_at))",
        "CREATE INDEX IF NOT EXISTS ix_incidents_category ON incidents (category)",
        "CREATE INDEX IF NOT EXISTS ix_incidents_priority ON incidents (priority)",
        "CREATE INDEX IF NOT EXISTS ix_incidents_status ON incidents (status)",
        "CREATE INDEX IF NOT EXISTS ix_incidents_source ON incidents (source)",
        "CREATE INDEX IF NOT EXISTS ix_incidents_coords ON incidents (latitude, longitude)",
        """
        CREATE TABLE IF NOT EXISTS fir_drafts (
            incident_id      INTEGER PRIMARY KEY REFERENCES incidents(id) ON DELETE CASCADE,
            template_version TEXT NOT NULL,
            data_json        TEXT NOT NULL,
            updated_at       TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS settings (
            key        TEXT PRIMARY KEY,
            value_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS import_batches (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            label      TEXT NOT NULL,
            file_type  TEXT NOT NULL,
            total_rows INTEGER NOT NULL,
            imported   INTEGER NOT NULL,
            rejected   INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
    ],
}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Database:
    """Thin wrapper that hands out one connection per thread."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._local = threading.local()

    def connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), timeout=10, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 10000")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            self._local.conn = conn
        return conn

    def close_thread_connection(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """BEGIN IMMEDIATE ... COMMIT, rolling back on any exception."""
        conn = self.connect()
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        return self.connect().execute(sql, params).fetchall()

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Row | None:
        return self.connect().execute(sql, params).fetchone()

    def initialize(self) -> int:
        """Create or migrate the schema. Never drops user data."""
        conn = self.connect()
        conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
        row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
        current = row["v"] or 0
        if current > SCHEMA_VERSION:
            raise RuntimeError(
                f"Database schema version {current} is newer than this application "
                f"supports ({SCHEMA_VERSION}). Use a newer release or restore a backup."
            )
        for version in range(current + 1, SCHEMA_VERSION + 1):
            with self.transaction() as tx:
                for statement in _MIGRATIONS[version]:
                    tx.execute(statement)
                tx.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
        return self.schema_version()

    def schema_version(self) -> int:
        row = self.query_one("SELECT MAX(version) AS v FROM schema_version")
        return row["v"] or 0

    def integrity_ok(self) -> bool:
        row = self.query_one("PRAGMA quick_check")
        return bool(row) and row[0] == "ok"

    def backup_to(self, dest_path: str | Path) -> None:
        """Consistent online copy using SQLite's backup API."""
        dest = sqlite3.connect(str(dest_path))
        try:
            self.connect().backup(dest)
        finally:
            dest.close()
