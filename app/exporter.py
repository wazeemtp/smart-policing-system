"""CSV / JSON export of incident records."""
from __future__ import annotations

import csv
import io
import json
from typing import Any

from . import APP_NAME, APP_VERSION
from .db import utc_now

EXPORT_FIELDS = ["ref", "external_ref", "category", "priority", "status", "occurred_at", "reported_at",
                 "location_text", "latitude", "longitude", "source", "source_detail", "narrative",
                 "created_at", "updated_at"]


def _safe_cell(value: Any) -> str:
    """Neutralise spreadsheet formula injection (cells starting with = + - @ tab CR)."""
    if value is None:
        return ""
    text = str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r") and not _is_number(text):
        return "'" + text
    return text


def _is_number(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def to_csv(records: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(EXPORT_FIELDS)
    for r in records:
        writer.writerow([_safe_cell(r.get(f)) for f in EXPORT_FIELDS])
    return "﻿" + buf.getvalue()   # BOM so Excel on Windows detects UTF-8


def to_json(records: list[dict[str, Any]], filters: dict[str, Any] | None = None) -> str:
    payload = {
        "exported_by": f"{APP_NAME} {APP_VERSION}",
        "exported_at": utc_now(),
        "filters": filters or {},
        "count": len(records),
        "note": "Records with source='demo' are SYNTHETIC DEMO DATA — NOT REAL POLICE RECORDS.",
        "incidents": [{f: r.get(f) for f in EXPORT_FIELDS} | {"analysis": r.get("analysis")} for r in records],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)
