"""CSV / JSON import with explicit field mapping and per-row validation.

Workflow: preview(file) -> the user reviews/edits the suggested column mapping
-> commit(token, mapping, dry_run). Invalid rows are reported with reasons and
never inserted. Valid rows are inserted in one transaction with source='import'.
The uploaded file name is only used as a display label; nothing is written to
disk based on user input.
"""
from __future__ import annotations

import csv
import io
import json
import re
import secrets
import threading
import time
from typing import TYPE_CHECKING, Any

from . import incidents as repo
from .config import MAX_IMPORT_ROWS
from .db import utc_now
from .validation import ValidationError, validate_incident

if TYPE_CHECKING:
    from .db import Database


TARGET_FIELDS = {
    "narrative": "Narrative / description (required)",
    "category": "Category (required)",
    "occurred_at": "Occurred at",
    "reported_at": "Reported at",
    "location_text": "Location description",
    "latitude": "Latitude",
    "longitude": "Longitude",
    "priority": "Priority",
    "status": "Status",
    "external_ref": "External reference",
}
SYNONYMS = {
    "narrative": ["narrative", "description", "details", "summary", "complaint", "text", "desc"],
    "category": ["category", "type", "incident_type", "crime_type", "offence", "offense"],
    "occurred_at": ["occurred_at", "occurred", "date_of_occurrence", "incident_date", "datetime", "date", "time_of_incident"],
    "reported_at": ["reported_at", "reported", "date_reported", "report_date"],
    "location_text": ["location_text", "location", "address", "place", "area"],
    "latitude": ["latitude", "lat", "y"],
    "longitude": ["longitude", "lon", "lng", "long", "x"],
    "priority": ["priority", "severity"],
    "status": ["status", "review_status", "state"],
    "external_ref": ["external_ref", "ref", "reference", "id", "incident_id", "case_id"],
}

_PENDING = {}
_LOCK = threading.Lock()
_TTL_SECONDS = 1800


class ImportError_(ValueError):
    pass


def _norm(name: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ImportError_("Could not decode the file as text.")


def parse_file(filename: str | None, raw: bytes) -> tuple[str, list[str], list[dict[str, Any]]]:
    name = (filename or "").lower()
    text = _decode(raw)
    if name.endswith(".json") or text.lstrip().startswith(("[", "{")):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ImportError_(f"Invalid JSON: {exc.msg} (line {exc.lineno}).") from None
        if isinstance(data, dict):
            data = data.get("incidents") or data.get("records") or data.get("data")
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise ImportError_("JSON must be a list of objects, or an object with an 'incidents' list.")
        rows = [{str(k): ("" if v is None else v) for k, v in r.items()} for r in data]
        file_type = "json"
    elif name.endswith(".csv") or "," in text or ";" in text or "\t" in text:
        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
        if not reader.fieldnames:
            raise ImportError_("The CSV file has no header row.")
        rows = []
        for r in reader:
            rows.append({str(k): (v if v is not None else "") for k, v in r.items() if k is not None})
        file_type = "csv"
    else:
        raise ImportError_("Unsupported file type. Use .csv or .json.")
    if not rows:
        raise ImportError_("The file contains no records.")
    if len(rows) > MAX_IMPORT_ROWS:
        raise ImportError_(f"Too many rows ({len(rows)}). The limit is {MAX_IMPORT_ROWS} per import.")
    columns = []
    for r in rows:
        for k in r:
            if k not in columns:
                columns.append(k)
    return file_type, columns[:100], rows


def suggest_mapping(columns: list[str]) -> dict[str, str]:
    normalized = {_norm(c): c for c in columns}
    mapping = {}
    used = set()
    for target, names in SYNONYMS.items():
        for n in names:
            col = normalized.get(n)
            if col and col not in used:
                mapping[target] = col
                used.add(col)
                break
    return mapping


def _cleanup() -> None:
    now = time.time()
    for token in [t for t, p in _PENDING.items() if now - p["created"] > _TTL_SECONDS]:
        _PENDING.pop(token, None)


def preview(filename: str | None, raw: bytes) -> dict[str, Any]:
    file_type, columns, rows = parse_file(filename, raw)
    label = re.sub(r"[^\w .()-]+", "_", (filename or "upload"))[:80]
    token = secrets.token_urlsafe(16)
    with _LOCK:
        _cleanup()
        while len(_PENDING) >= 5:
            _PENDING.pop(next(iter(_PENDING)))
        _PENDING[token] = {"rows": rows, "columns": columns, "label": label, "file_type": file_type,
                           "created": time.time()}
    sample = [{c: str(r.get(c, ""))[:200] for c in columns} for r in rows[:5]]
    return {"token": token, "file_type": file_type, "label": label, "row_count": len(rows),
            "columns": columns, "sample": sample, "suggested_mapping": suggest_mapping(columns),
            "target_fields": TARGET_FIELDS}


def commit(db: Database, token: str, mapping: dict[str, str], dry_run: bool = False) -> dict[str, Any]:
    with _LOCK:
        pending = _PENDING.get(token)
    if not pending:
        raise ImportError_("This import preview has expired. Upload the file again.")
    if not isinstance(mapping, dict):
        raise ImportError_("Mapping must be an object of target field -> source column.")
    bad_targets = [t for t in mapping if t not in TARGET_FIELDS]
    if bad_targets:
        raise ImportError_("Unknown target field(s): " + ", ".join(bad_targets))
    bad_columns = [c for c in mapping.values() if c and c not in pending["columns"]]
    if bad_columns:
        raise ImportError_("Unknown source column(s): " + ", ".join(map(str, bad_columns)))
    for required in ("narrative", "category"):
        if not mapping.get(required):
            raise ImportError_(f"Map a source column to the required field '{required}'.")

    existing_refs = {r["external_ref"] for r in db.query(
        "SELECT external_ref FROM incidents WHERE external_ref IS NOT NULL")}
    valid, errors, seen_refs = [], [], set()
    for index, row in enumerate(pending["rows"], start=1):
        payload = {target: row.get(col, "") for target, col in mapping.items() if col}
        try:
            clean = validate_incident(payload)
        except ValidationError as exc:
            errors.append({"row": index, "errors": exc.errors})
            continue
        ref = clean.get("external_ref")
        if ref and (ref in existing_refs or ref in seen_refs):
            errors.append({"row": index, "errors": {"external_ref": f"Duplicate reference '{ref}' (already imported)."}})
            continue
        if ref:
            seen_refs.add(ref)
        valid.append(clean)

    result = {"dry_run": bool(dry_run), "total_rows": len(pending["rows"]), "valid_rows": len(valid),
              "rejected_rows": len(errors), "errors": errors[:500], "imported": 0}
    if dry_run or not valid:
        return result
    with db.transaction() as conn:
        cur = conn.execute(
            "INSERT INTO import_batches (label, file_type, total_rows, imported, rejected, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (pending["label"], pending["file_type"], len(pending["rows"]), len(valid), len(errors), utc_now()))
        batch_label = f"Import #{cur.lastrowid}: {pending['label']}"
        for clean in valid:
            repo.insert(conn, clean, "import", source_detail=batch_label)
    with _LOCK:
        _PENDING.pop(token, None)
    result["imported"] = len(valid)
    result["batch"] = batch_label
    return result
