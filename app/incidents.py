"""Incident repository: all SQL for incidents lives here (parameterised only)."""
from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .db import EVENT_TIME_SQL, utc_now
from .validation import CATEGORIES, PRIORITIES, SOURCES, STATUSES

if TYPE_CHECKING:
    from .db import Database
    from .filters import IncidentFilter


COLUMNS = ("id, ref, external_ref, narrative, category, occurred_at, reported_at, location_text, "
           "latitude, longitude, source, source_detail, priority, status, analysis_json, "
           "created_at, updated_at")

SORTS = {
    "event_desc": f"{EVENT_TIME_SQL} DESC, id DESC",
    "event_asc": f"{EVENT_TIME_SQL} ASC, id ASC",
    "priority": "CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 WHEN 'low' THEN 2 ELSE 3 END, "
                f"{EVENT_TIME_SQL} DESC",
    "updated_desc": "updated_at DESC, id DESC",
    "ref": "ref ASC",
}


class NotFound(Exception):
    pass


def row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["analysis"] = json.loads(d.pop("analysis_json")) if d.get("analysis_json") else None
    d["event_time"] = d.get("occurred_at") or d.get("reported_at")
    d["has_coords"] = d.get("latitude") is not None and d.get("longitude") is not None
    d["category_label"] = CATEGORIES.get(d["category"], d["category"])
    d["priority_label"] = PRIORITIES.get(d["priority"], d["priority"])
    d["status_label"] = STATUSES.get(d["status"], d["status"])
    d["source_label"] = SOURCES.get(d["source"], d["source"])
    return d


def new_ref(conn: sqlite3.Connection, prefix: str = "INC") -> str:
    stamp = datetime.now().strftime("%Y%m%d")
    for _ in range(20):
        ref = f"{prefix}-{stamp}-{secrets.token_hex(2).upper()}"
        if not conn.execute("SELECT 1 FROM incidents WHERE ref = ?", (ref,)).fetchone():
            return ref
    raise RuntimeError("Could not allocate a unique incident reference.")


def insert(conn: sqlite3.Connection, data: dict[str, Any], source: str, source_detail: str | None = None,
           ref: str | None = None, analysis: dict[str, Any] | None = None) -> int:
    now = utc_now()
    ref = ref or new_ref(conn)
    cur = conn.execute(
        "INSERT INTO incidents (ref, external_ref, narrative, category, occurred_at, reported_at, "
        "location_text, latitude, longitude, source, source_detail, priority, status, analysis_json, "
        "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ref, data.get("external_ref"), data["narrative"], data["category"], data.get("occurred_at"),
         data["reported_at"], data.get("location_text"), data.get("latitude"), data.get("longitude"),
         source, source_detail, data.get("priority") or "unassessed", data.get("status") or "new",
         json.dumps(analysis) if analysis else None, now, now),
    )
    return cur.lastrowid


def create(db: Database, data: dict[str, Any], source: str = "user",
           analysis: dict[str, Any] | None = None) -> dict[str, Any]:
    with db.transaction() as conn:
        new_id = insert(conn, data, source, analysis=analysis)
    return get(db, new_id)


def get(db: Database, incident_id: int) -> dict[str, Any]:
    row = db.query_one(f"SELECT {COLUMNS} FROM incidents WHERE id = ?", (incident_id,))
    if not row:
        raise NotFound(incident_id)
    return row_to_dict(row)


def update(db: Database, incident_id: int, data: dict[str, Any]) -> dict[str, Any]:
    if not data:
        return get(db, incident_id)
    with db.transaction() as conn:
        current = conn.execute("SELECT occurred_at, reported_at FROM incidents WHERE id = ?",
                               (incident_id,)).fetchone()
        if not current:
            raise NotFound(incident_id)
        occurred = data.get("occurred_at", current["occurred_at"])
        reported = data.get("reported_at", current["reported_at"])
        if occurred and reported and occurred > reported:
            from .validation import ValidationError
            raise ValidationError({"occurred_at": "Occurrence cannot be after the reported time."})
        fields = sorted(data)
        assignments = ", ".join(f"{f} = ?" for f in fields)  # field names come from a fixed allow-list
        conn.execute(f"UPDATE incidents SET {assignments}, updated_at = ? WHERE id = ?",
                     [data[f] for f in fields] + [utc_now(), incident_id])
    return get(db, incident_id)


def delete(db: Database, incident_id: int) -> None:
    with db.transaction() as conn:
        cur = conn.execute("DELETE FROM incidents WHERE id = ?", (incident_id,))
        if cur.rowcount == 0:
            raise NotFound(incident_id)


def list_incidents(db: Database, flt: IncidentFilter, sort: str = "event_desc", limit: int = 50,
                   offset: int = 0) -> tuple[int, list[dict[str, Any]]]:
    where, params = flt.where()
    order = SORTS.get(sort, SORTS["event_desc"])
    total = db.query_one(f"SELECT COUNT(*) AS n FROM incidents{where}", params)["n"]
    rows = db.query(f"SELECT {COLUMNS} FROM incidents{where} ORDER BY {order} LIMIT ? OFFSET ?",
                    params + [int(limit), int(offset)])
    return total, [row_to_dict(r) for r in rows]


def all_matching(db: Database, flt: IncidentFilter, sort: str = "event_desc",
                 max_rows: int = 20000) -> list[dict[str, Any]]:
    where, params = flt.where()
    order = SORTS.get(sort, SORTS["event_desc"])
    rows = db.query(f"SELECT {COLUMNS} FROM incidents{where} ORDER BY {order} LIMIT ?", params + [max_rows])
    return [row_to_dict(r) for r in rows]


def points(db: Database, flt: IncidentFilter) -> list[dict[str, Any]]:
    """Lightweight rows for the map and hotspot engine (only records with coordinates)."""
    where, params = flt.where()
    rows = db.query(
        f"SELECT id, ref, category, priority, status, location_text, latitude, longitude, "
        f"{EVENT_TIME_SQL} AS event_time FROM incidents{where}", params)
    return [dict(r) for r in rows]


def counts(db: Database) -> dict[str, int]:
    row = db.query_one(
        "SELECT COUNT(*) AS total, "
        "SUM(source='demo') AS demo, SUM(source='user') AS user, SUM(source='import') AS imported, "
        "SUM(source='ai_analysis') AS ai_analysis FROM incidents")
    return {k: (row[k] or 0) for k in row.keys()}


def get_fir_draft(db: Database, incident_id: int) -> dict[str, Any] | None:
    row = db.query_one("SELECT template_version, data_json, updated_at FROM fir_drafts WHERE incident_id = ?",
                       (incident_id,))
    if not row:
        return None
    return {"template_version": row["template_version"], "data": json.loads(row["data_json"]),
            "updated_at": row["updated_at"]}


def save_fir_draft(db: Database, incident_id: int, template_version: str, data: dict[str, str]) -> None:
    get(db, incident_id)  # raises NotFound
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO fir_drafts (incident_id, template_version, data_json, updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT(incident_id) DO UPDATE SET template_version = excluded.template_version, "
            "data_json = excluded.data_json, updated_at = excluded.updated_at",
            (incident_id, template_version, json.dumps(data), utc_now()))
