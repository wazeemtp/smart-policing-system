"""Deterministic FIR-style draft renderer (fixed, versioned 15-section template).

Official identifiers and decisions are never generated: district, police
station, year, FIR number, Acts/Sections, General Diary reference, beat, action
taken, officer details and court despatch are always left blank. The
narrative is reproduced verbatim from the stored record. Optional complainant
details are entered by the user (synthetic data for demonstration only).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .validation import ValidationError, clean_text

TEMPLATE_VERSION = "FIR-STYLE-DRAFT/1.0"
DISCLAIMER = "ACADEMIC FIR-STYLE DRAFT — NOT AN OFFICIALLY REGISTERED FIR."

# User-editable draft fields: name -> (label, max length)
DRAFT_FIELDS = {
    "info_type": ("Type of information (written / oral)", 10),
    "complainant_name": ("Complainant name", 120),
    "complainant_relative": ("Father's / Husband's name", 120),
    "complainant_birth": ("Date / Year of birth", 20),
    "complainant_nationality": ("Nationality", 60),
    "complainant_passport": ("Passport No., date and place of issue", 120),
    "complainant_occupation": ("Occupation", 80),
    "complainant_address": ("Address", 300),
    "accused_details": ("Known / suspected / unknown accused", 1500),
    "delay_reason": ("Reasons for delay in reporting", 600),
    "properties": ("Particulars of properties stolen / involved", 1500),
    "properties_value": ("Total value of properties", 80),
}


def validate_draft(data: Any) -> dict[str, str]:
    if not isinstance(data, dict):
        raise ValidationError({"_": "Expected an object."})
    errors, out = {}, {}
    unknown = set(data) - set(DRAFT_FIELDS)
    if unknown:
        errors["_"] = "Unsupported field(s): " + ", ".join(sorted(unknown))
    for key, (_label, limit) in DRAFT_FIELDS.items():
        if key in data:
            value = clean_text(data.get(key), limit, key, errors)
            if key == "info_type" and value and value.lower() not in ("written", "oral"):
                errors[key] = "Choose written or oral, or leave blank."
            out[key] = value.lower() if (key == "info_type" and value) else value
    if errors:
        raise ValidationError(errors)
    return out


def suggestions_from_analysis(incident: dict[str, Any]) -> dict[str, str]:
    """Draft prefill suggestions derived from saved AI analysis (user must review)."""
    analysis = incident.get("analysis") or {}
    persons = analysis.get("persons") or []
    accused = [p for p in persons if any(w in (p.get("role") or "").lower()
                                         for w in ("suspect", "accused", "unidentified", "unknown", "offender"))]
    prop = analysis.get("property") or []
    out = {}
    if accused:
        out["accused_details"] = "; ".join(
            f"{p.get('role')}: {p.get('description') or 'no description'}" for p in accused)
    if prop:
        out["properties"] = "; ".join(p.get("item", "") + (f" (value stated: {p['value']})" if p.get("value") else "")
                                      for p in prop)
    return out


def _split_dt(value: str | None) -> dict[str, str]:
    if not value:
        return {"day": "", "date": "", "time": ""}
    dt = datetime.strptime(value, "%Y-%m-%dT%H:%M")
    return {"day": dt.strftime("%A"), "date": dt.strftime("%d/%m/%Y"), "time": dt.strftime("%H:%M")}


def build_context(incident: dict[str, Any], draft_data: dict[str, str] | None) -> dict[str, Any]:
    d = {k: (draft_data or {}).get(k) or "" for k in DRAFT_FIELDS}
    occurred = _split_dt(incident.get("occurred_at"))
    coords = ""
    if incident.get("has_coords"):
        coords = f"Recorded coordinates: {incident['latitude']:.6f}, {incident['longitude']:.6f}"
    return {
        "template_version": TEMPLATE_VERSION,
        "disclaimer": DISCLAIMER,
        "incident": incident,
        "occurred": occurred,
        "occurrence_known": bool(incident.get("occurred_at")),
        "address": incident.get("location_text") or "",
        "coords": coords,
        "draft": d,
        "generated_at": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "is_demo": incident.get("source") == "demo",
    }
