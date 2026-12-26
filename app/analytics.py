"""Deterministic statistics computed with SQL over the filtered incident set."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from .db import EVENT_TIME_SQL
from .validation import CATEGORIES, PRIORITIES, REVIEW_STATUSES, SOURCES, STATUSES

if TYPE_CHECKING:
    from .db import Database
    from .filters import IncidentFilter



def _group(db: Database, column: str, flt: IncidentFilter, labels: dict[str, str]) -> list[dict[str, Any]]:
    where, params = flt.where()
    rows = db.query(f"SELECT {column} AS k, COUNT(*) AS n FROM incidents{where} GROUP BY {column}", params)
    found = {r["k"]: r["n"] for r in rows}
    return [{"key": k, "label": label, "count": found.get(k, 0)} for k, label in labels.items()]


def kpis(db: Database, flt: IncidentFilter) -> dict[str, int]:
    where, params = flt.where()
    review = ",".join("?" * len(REVIEW_STATUSES))
    row = db.query_one(
        f"SELECT COUNT(*) AS total, "
        f"SUM(priority = 'high') AS high_priority, "
        f"SUM(status IN ({review})) AS requires_review, "
        f"SUM(latitude IS NULL OR longitude IS NULL) AS missing_coords "
        f"FROM incidents{where}", list(REVIEW_STATUSES) + params)
    return {k: (row[k] or 0) for k in row.keys()}


def _bucket_for(span_days: int) -> str:
    if span_days <= 62:
        return "day"
    if span_days <= 400:
        return "week"
    return "month"


def timeseries(db: Database, flt: IncidentFilter, bucket: str | None = None) -> dict[str, Any]:
    """Counts per day/week/month across the filter window (or the data's own range)."""
    where, params = flt.where()
    bounds = db.query_one(
        f"SELECT MIN({EVENT_TIME_SQL}) AS lo, MAX({EVENT_TIME_SQL}) AS hi FROM incidents{where}", params)
    start = flt.date_from or (_to_date(bounds["lo"]) if bounds["lo"] else None)
    end = flt.date_to or (_to_date(bounds["hi"]) if bounds["hi"] else None)
    if not start or not end:
        return {"bucket": bucket or "day", "points": []}
    bucket = bucket or _bucket_for((end - start).days + 1)
    rows = db.query(f"SELECT substr({EVENT_TIME_SQL}, 1, 10) AS d, COUNT(*) AS n FROM incidents{where} "
                    f"GROUP BY d", params)
    per_day = {r["d"]: r["n"] for r in rows}
    out = {}
    cursor = start
    while cursor <= end:
        key = _bucket_key(cursor, bucket)
        out.setdefault(key, 0)
        out[key] += per_day.get(cursor.isoformat(), 0)
        cursor += timedelta(days=1)
    return {"bucket": bucket, "points": [{"period": k, "count": v} for k, v in out.items()]}


def _to_date(text: str) -> date:
    return datetime.strptime(text[:10], "%Y-%m-%d").date()


def _bucket_key(day: date, bucket: str) -> str:
    if bucket == "day":
        return day.isoformat()
    if bucket == "week":
        monday = day - timedelta(days=day.weekday())
        return monday.isoformat()
    return day.strftime("%Y-%m")


def period_comparison(db: Database, flt: IncidentFilter, today: date | None = None) -> dict[str, Any]:
    """Selected period vs the immediately preceding period of equal length.

    Without an explicit date range the last 30 days (ending today) are used.
    """
    today = today or date.today()
    if flt.date_from and flt.date_to:
        start, end, basis = flt.date_from, flt.date_to, "selected date range"
    elif flt.date_from:
        start, end, basis = flt.date_from, today, "selected start date to today"
    elif flt.date_to:
        start, end, basis = flt.date_to - timedelta(days=29), flt.date_to, "30 days ending at selected end date"
    else:
        start, end, basis = today - timedelta(days=29), today, "last 30 days (no date range selected)"
    length = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=length - 1)
    current = kpis(db, flt.with_dates(start, end))["total"]
    previous = kpis(db, flt.with_dates(prev_start, prev_end))["total"]
    change = current - previous
    pct = round(change / previous * 100, 1) if previous else None
    by_cat_cur = {c["key"]: c["count"] for c in _group(db, "category", flt.with_dates(start, end), CATEGORIES)}
    by_cat_prev = {c["key"]: c["count"] for c in _group(db, "category", flt.with_dates(prev_start, prev_end), CATEGORIES)}
    categories = [
        {"key": k, "label": CATEGORIES[k], "current": by_cat_cur[k], "previous": by_cat_prev[k],
         "change": by_cat_cur[k] - by_cat_prev[k]}
        for k in CATEGORIES if by_cat_cur[k] or by_cat_prev[k]
    ]
    return {
        "basis": basis,
        "days": length,
        "current": {"from": start.isoformat(), "to": end.isoformat(), "count": current},
        "previous": {"from": prev_start.isoformat(), "to": prev_end.isoformat(), "count": previous},
        "change": change,
        "change_pct": pct,
        "categories": categories,
        "note": None if previous else "The previous period has no records, so a percentage change cannot be computed.",
    }


def summary(db: Database, flt: IncidentFilter, hotspot_result: dict[str, Any] | None = None) -> dict[str, Any]:
    data = {
        "filters": flt.describe(),
        "kpis": kpis(db, flt),
        "by_category": _group(db, "category", flt, CATEGORIES),
        "by_priority": _group(db, "priority", flt, PRIORITIES),
        "by_status": _group(db, "status", flt, STATUSES),
        "by_source": _group(db, "source", flt, SOURCES),
        "timeseries": timeseries(db, flt),
        "comparison": period_comparison(db, flt),
    }
    k = data["kpis"]
    data["spatial"] = {"with_coords": k["total"] - k["missing_coords"], "missing_coords": k["missing_coords"]}
    if hotspot_result is not None:
        data["kpis"]["active_hotspots"] = hotspot_result["summary"]["hotspot_count"]
        data["hotspots"] = {
            "summary": hotspot_result["summary"],
            "params": hotspot_result["params"],
            "rules": hotspot_result["rules"],
            "top": [{k2: h[k2] for k2 in ("id", "count", "intensity", "centroid", "top_location",
                                           "categories", "time_window")}
                    for h in hotspot_result["hotspots"][:10]],
        }
    return data
