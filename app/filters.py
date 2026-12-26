"""Shared incident filters -> parameterised SQL WHERE clauses."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Mapping

from .db import EVENT_TIME_SQL
from .validation import CATEGORIES, PRIORITIES, SOURCES, STATUSES


class FilterError(ValueError):
    pass


def _parse_day(value: Any, name: str) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        raise FilterError(f"{name} must be YYYY-MM-DD.") from None


def _parse_list(value: Any, allowed: Mapping[str, str], name: str) -> list[str]:
    if value is None or value == "":
        return []
    items = value if isinstance(value, (list, tuple)) else str(value).split(",")
    items = [str(i).strip() for i in items if str(i).strip()]
    bad = [i for i in items if i not in allowed]
    if bad:
        raise FilterError(f"Unknown {name}: {', '.join(bad[:5])}")
    return items


@dataclass
class IncidentFilter:
    date_from: date = None
    date_to: date = None
    categories: list = field(default_factory=list)
    priorities: list = field(default_factory=list)
    statuses: list = field(default_factory=list)
    sources: list = field(default_factory=list)
    search: str = ""
    has_coords: str = ""        # "", "yes", "no"
    ids: list = field(default_factory=list)

    @classmethod
    def from_args(cls, args: Mapping[str, Any]) -> IncidentFilter:
        get = args.get
        f = cls(
            date_from=_parse_day(get("date_from"), "date_from"),
            date_to=_parse_day(get("date_to"), "date_to"),
            categories=_parse_list(get("category"), CATEGORIES, "category"),
            priorities=_parse_list(get("priority"), PRIORITIES, "priority"),
            statuses=_parse_list(get("status"), STATUSES, "status"),
            sources=_parse_list(get("source"), SOURCES, "source"),
            search=(get("q") or "").strip()[:200],
            has_coords=(get("has_coords") or "").strip().lower(),
        )
        raw_ids = get("ids")
        if raw_ids:
            try:
                ids = raw_ids if isinstance(raw_ids, list) else str(raw_ids).split(",")
                f.ids = [int(i) for i in ids if str(i).strip()][:5000]
            except ValueError:
                raise FilterError("ids must be a comma-separated list of integers.") from None
        if f.has_coords not in ("", "yes", "no"):
            raise FilterError("has_coords must be yes or no.")
        if f.date_from and f.date_to and f.date_from > f.date_to:
            raise FilterError("date_from must be on or before date_to.")
        return f

    def with_dates(self, date_from: date | None, date_to: date | None) -> IncidentFilter:
        clone = IncidentFilter(**self.__dict__)
        clone.date_from, clone.date_to = date_from, date_to
        return clone

    def where(self) -> tuple[str, list[Any]]:
        clauses, params = [], []
        if self.date_from:
            clauses.append(f"{EVENT_TIME_SQL} >= ?")
            params.append(self.date_from.strftime("%Y-%m-%dT00:00"))
        if self.date_to:
            clauses.append(f"{EVENT_TIME_SQL} < ?")
            params.append((self.date_to + timedelta(days=1)).strftime("%Y-%m-%dT00:00"))
        for column, values in (("category", self.categories), ("priority", self.priorities),
                               ("status", self.statuses), ("source", self.sources)):
            if values:
                clauses.append(f"{column} IN ({','.join('?' * len(values))})")
                params.extend(values)
        if self.search:
            like = "%" + self.search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            clauses.append("(narrative LIKE ? ESCAPE '\\' OR location_text LIKE ? ESCAPE '\\' "
                           "OR ref LIKE ? ESCAPE '\\' OR external_ref LIKE ? ESCAPE '\\')")
            params.extend([like] * 4)
        if self.has_coords == "yes":
            clauses.append("latitude IS NOT NULL AND longitude IS NOT NULL")
        elif self.has_coords == "no":
            clauses.append("(latitude IS NULL OR longitude IS NULL)")
        if self.ids:
            clauses.append(f"id IN ({','.join('?' * len(self.ids))})")
            params.extend(self.ids)
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params

    def describe(self) -> dict[str, Any]:
        return {
            "date_from": self.date_from.isoformat() if self.date_from else None,
            "date_to": self.date_to.isoformat() if self.date_to else None,
            "category": self.categories,
            "priority": self.priorities,
            "status": self.statuses,
            "source": self.sources,
            "q": self.search or None,
            "has_coords": self.has_coords or None,
        }
