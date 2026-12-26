"""Incident schema and server-side validation."""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta
from typing import Any

from .config import MAX_NARRATIVE_CHARS

CATEGORIES = {
    "theft": "Theft",
    "burglary": "Burglary",
    "robbery": "Robbery",
    "assault": "Assault",
    "vehicle_theft": "Vehicle theft",
    "cyber_fraud": "Fraud / cyber crime",
    "vandalism": "Vandalism",
    "public_disorder": "Public disorder",
    "traffic_incident": "Traffic incident",
    "missing_person": "Missing person",
    "other": "Other",
}
PRIORITIES = {"high": "High", "medium": "Medium", "low": "Low", "unassessed": "Unassessed"}
STATUSES = {"new": "New", "under_review": "Under review", "verified": "Verified", "closed": "Closed"}
SOURCES = {"user": "User-created", "import": "Imported", "demo": "Synthetic demo", "ai_analysis": "From AI analysis"}
REVIEW_STATUSES = ("new", "under_review")

EDITABLE_FIELDS = (
    "narrative", "category", "occurred_at", "reported_at", "location_text",
    "latitude", "longitude", "priority", "status", "external_ref",
)

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DT_FORMATS = ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
               "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M")
_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y")


class ValidationError(Exception):
    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("validation failed")
        self.errors = errors  # {field: message}


def clean_text(value: Any, max_len: int, field: str, errors: dict[str, str], required: bool = False) -> str | None:
    if value is None:
        value = ""
    if not isinstance(value, str):
        value = str(value)
    value = _CONTROL_CHARS.sub("", value).replace("\r\n", "\n").strip()
    if required and not value:
        errors[field] = "This field is required."
        return None
    if len(value) > max_len:
        errors[field] = f"Must be at most {max_len} characters."
        return None
    return value or None


def parse_datetime(value: Any) -> str | None:
    """Return 'YYYY-MM-DDTHH:MM' or raise ValueError. Accepts ISO strings (tz ignored)."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    text = re.sub(r"(Z|[+-]\d{2}:?\d{2})$", "", text)  # drop timezone suffix
    text = re.sub(r"\.\d+$", "", text)                  # drop fractional seconds
    for fmt in _DT_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%dT%H:%M")
        except ValueError:
            continue
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%dT00:00")
        except ValueError:
            continue
    raise ValueError("Use the format YYYY-MM-DD HH:MM.")


def parse_coordinate(value: Any, low: float, high: float) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValueError("Must be a number.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError("Must be a number.") from None
    if not math.isfinite(number) or number < low or number > high:
        raise ValueError(f"Must be between {low} and {high}.")
    return round(number, 6)


def normalize_choice(value: Any, choices: dict[str, str], field: str, errors: dict[str, str],
                     default: str | None = None) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if default is None:
            errors[field] = "This field is required."
        return default
    key = str(value).strip().lower().replace(" ", "_").replace("-", "_").replace("/", "_")
    if key in choices:
        return key
    for k, label in choices.items():
        if str(value).strip().lower() == label.lower():
            return k
    errors[field] = "Must be one of: " + ", ".join(choices.values()) + "."
    return None


def validate_incident(data: Any, partial: bool = False, now: datetime | None = None) -> dict[str, Any]:
    """Validate a create (partial=False) or update (partial=True) payload.

    Returns a dict containing only recognised, cleaned fields. Raises
    ValidationError with per-field messages.
    """
    if not isinstance(data, dict):
        raise ValidationError({"_": "Expected a JSON object."})
    now = now or datetime.now()
    errors, out = {}, {}

    unknown = set(data) - set(EDITABLE_FIELDS)
    if unknown:
        errors["_"] = "Unsupported field(s): " + ", ".join(sorted(unknown))

    def has(field: str) -> bool:
        return (not partial) or field in data

    if has("narrative"):
        out["narrative"] = clean_text(data.get("narrative"), MAX_NARRATIVE_CHARS, "narrative", errors, required=True)
    if has("category"):
        out["category"] = normalize_choice(data.get("category"), CATEGORIES, "category", errors)
    if has("priority"):
        out["priority"] = normalize_choice(data.get("priority"), PRIORITIES, "priority", errors,
                                           default=None if partial else "unassessed")
    if has("status"):
        out["status"] = normalize_choice(data.get("status"), STATUSES, "status", errors,
                                         default=None if partial else "new")
    if has("location_text"):
        out["location_text"] = clean_text(data.get("location_text"), 300, "location_text", errors)
    if has("external_ref"):
        out["external_ref"] = clean_text(data.get("external_ref"), 64, "external_ref", errors)

    for field in ("occurred_at", "reported_at"):
        if has(field):
            try:
                out[field] = parse_datetime(data.get(field))
            except ValueError as exc:
                errors[field] = str(exc)
    if not partial and not out.get("reported_at") and "reported_at" not in errors:
        out["reported_at"] = now.strftime("%Y-%m-%dT%H:%M")
    if partial and "reported_at" in out and out["reported_at"] is None:
        errors["reported_at"] = "Reported date/time cannot be empty."
    limit = (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    for field in ("occurred_at", "reported_at"):
        if out.get(field) and out[field] > limit:
            errors[field] = "Date/time cannot be in the future."
    if out.get("occurred_at") and out.get("reported_at") and out["occurred_at"] > out["reported_at"]:
        errors["occurred_at"] = "Occurrence cannot be after the reported time."

    if has("latitude") or has("longitude"):
        lat = lon = None
        try:
            lat = parse_coordinate(data.get("latitude"), -90, 90)
        except ValueError as exc:
            errors["latitude"] = str(exc)
        try:
            lon = parse_coordinate(data.get("longitude"), -180, 180)
        except ValueError as exc:
            errors["longitude"] = str(exc)
        if "latitude" not in errors and "longitude" not in errors:
            if (lat is None) != (lon is None):
                errors["latitude" if lat is None else "longitude"] = "Provide both latitude and longitude, or neither."
            elif lat == 0 and lon == 0:
                errors["latitude"] = "0,0 is a placeholder, not a real location. Leave coordinates empty if unknown."
            else:
                out["latitude"], out["longitude"] = lat, lon

    if errors:
        raise ValidationError(errors)
    return out


def valid_coordinate_pair(lat: Any, lon: Any) -> bool:
    """Used by the hotspot engine: True only for finite, in-range, non-placeholder pairs."""
    try:
        lat = float(lat)
        lon = float(lon)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return False
    if lat < -90 or lat > 90 or lon < -180 or lon > 180:
        return False
    return not (lat == 0 and lon == 0)
