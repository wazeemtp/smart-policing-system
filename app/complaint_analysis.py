"""Structured complaint analysis: prompt, JSON schema, parsing/repair and validation.

The model is asked for a flat JSON object (easy for small local models). The
application then validates it into the versioned result schema
``complaint-analysis/1.0``:

* unknown keys are rejected and reported;
* wrong types become "unknown";
* every extracted value is checked against the narrative text (grounding);
  values that are not supported are marked "needs_review";
* evidence quotes that do not occur in the narrative are discarded and the
  application looks for a supporting sentence itself;
* legal sections, FIR/GD numbers, police-station names and coordinates that do
  not appear in the narrative are removed (the model must never invent them);
* priority is always a provisional triage suggestion.
"""
from __future__ import annotations

import ast
import json
import re
from datetime import datetime, timezone
from typing import Any

from .llm.base import Provider
from .validation import CATEGORIES

SCHEMA_ID = "complaint-analysis/1.0"
PROMPT_VERSION = "extract-prompt/1.0"
PRIORITY_VALUES = ("high", "medium", "low", "unknown")
FIELD_KEYS = ("summary", "category", "location", "date_time", "persons", "property", "priority",
              "priority_reason", "missing_information", "uncertain_statements", "evidence")
EVIDENCE_KEYS = ("summary", "category", "location", "date_time", "priority")

MODEL_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "category": {"type": "string", "enum": list(CATEGORIES) + ["unknown"]},
        "location": {"type": "string"},
        "date_time": {"type": "string"},
        "persons": {"type": "array", "items": {"type": "object", "properties": {
            "role": {"type": "string"}, "description": {"type": "string"}}, "required": ["role", "description"]}},
        "property": {"type": "array", "items": {"type": "object", "properties": {
            "item": {"type": "string"}, "value": {"type": "string"}}, "required": ["item", "value"]}},
        "priority": {"type": "string", "enum": list(PRIORITY_VALUES)},
        "priority_reason": {"type": "string"},
        "missing_information": {"type": "array", "items": {"type": "string"}},
        "uncertain_statements": {"type": "array", "items": {"type": "string"}},
        "evidence": {"type": "object", "properties": {k: {"type": "string"} for k in EVIDENCE_KEYS},
                     "required": list(EVIDENCE_KEYS)},
    },
    "required": list(FIELD_KEYS),
}

SYSTEM_PROMPT = (
    "You extract facts from a complaint narrative for a records-review tool. "
    "Respond with ONE JSON object only, no prose and no markdown.\n"
    "Rules:\n"
    "- Use only information written in the narrative. Never guess.\n"
    "- If something is not stated, use an empty string \"\" or an empty list [].\n"
    "- Never invent names, phone numbers, coordinates, legal sections, police stations, FIR numbers, "
    "or police actions.\n"
    "- persons: list people by role only (for example complainant, witness, unidentified person) and "
    "describe them only with words from the narrative.\n"
    "- category must be one of: " + ", ".join(CATEGORIES) + ", unknown.\n"
    "- priority is a provisional triage suggestion: high = violence, weapon, injury, threat to life or a "
    "missing vulnerable person; medium = property loss or damage with some urgency; low = minor issue; "
    "unknown = cannot tell.\n"
    "- evidence: for summary, category, location, date_time and priority, copy the exact words from the "
    "narrative that support the value, or \"\".\n"
    "JSON keys: summary, category, location, date_time, persons [{role, description}], "
    "property [{item, value}], priority, priority_reason, missing_information [strings], "
    "uncertain_statements [strings], evidence {summary, category, location, date_time, priority}."
)

REPAIR_PROMPT = (
    "Your previous reply was not a valid JSON object with the required keys. Reply again with ONLY the "
    "JSON object (keys: summary, category, location, date_time, persons, property, priority, "
    "priority_reason, missing_information, uncertain_statements, evidence). No other text."
)

DISCLAIMER = ("AI-generated extraction. Verify every field against the original narrative. Priority is a "
              "provisional triage suggestion, not an official decision.")

_STOPWORDS = set("""a an the and or of to in on at for from with by near was were is are be been it its this that
these those he she they them his her their there here as into over under after before about while who whom
which what when where why how not no yes but if then than so very some any all one two also has have had
did does do said stated reported complainant""".split())

FORBIDDEN_PATTERNS = [
    ("legal section", re.compile(r"\b(sec(tion)?s?\.?\s*\d+[a-z]?|u/s\s*\d+|\bipc\b|\bbns\b|\bbnss\b|\bcr\.?p\.?c\b)", re.I)),
    ("FIR / diary number", re.compile(r"\b(fir|f\.i\.r\.?|gd|g\.d\.)\s*(no\.?|number|#)\s*[\w/-]+", re.I)),
    ("police station", re.compile(r"\b[\w-]+\s+police\s+station\b|\bp\.\s?s\.\s+[a-z]+", re.I)),
    ("coordinates", re.compile(r"-?\d{1,3}\.\d{3,}\s*,\s*-?\d{1,3}\.\d{3,}")),
    ("phone number", re.compile(r"(?<![\d-])\+?\d{2,4}[\s-]?\d{3,5}[\s-]?\d{4,6}(?![\d-])")),
]


class AnalysisError(Exception):
    def __init__(self, code: str, message: str, raw: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.raw = raw


# ---------------------------------------------------------------------------- parsing
def extract_json_object(text: Any) -> tuple[dict[str, Any], bool]:
    """Best-effort extraction of the first JSON object from model output.

    Returns (obj, repaired_flag). Raises AnalysisError when nothing usable is found.
    """
    if not isinstance(text, str) or not text.strip():
        raise AnalysisError("empty_output", "The model returned an empty response.")
    candidate = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", candidate, re.S | re.I)
    if fence:
        candidate = fence.group(1).strip()
    try:
        obj = json.loads(candidate)
        if isinstance(obj, dict):
            return obj, False
    except ValueError:
        pass
    start = candidate.find("{")
    if start == -1:
        if re.search(r"\b(i can(no|')t|i am unable|i'm unable|i won't|as an ai)\b", text, re.I):
            raise AnalysisError("refused", "The model declined or was unable to process the narrative.", text)
        raise AnalysisError("invalid_output", "The model output did not contain a JSON object.", text)
    stack, end, in_str, esc = [], None, False, False
    for i in range(start, len(candidate)):
        ch = candidate[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if stack:
                stack.pop()
            if not stack:
                end = i + 1
                break
    if end:
        body = candidate[start:end]
    else:
        # Output was cut off (e.g. token limit): close the open string and brackets in order.
        body = candidate[start:] + ('"' if in_str else "")
        body = re.sub(r"[,:\s]+$", "", body)
        body += "".join("}" if b == "{" else "]" for b in reversed(stack))
    for attempt in (body, _repair(body)):
        try:
            obj = json.loads(attempt)
            if isinstance(obj, dict):
                return obj, True
        except ValueError:
            pass
    try:
        obj = ast.literal_eval(_repair(body).replace("null", "None").replace("true", "True").replace("false", "False"))
        if isinstance(obj, dict):
            return obj, True
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        pass
    raise AnalysisError("invalid_output", "The model output was not valid JSON.", text)


def _repair(text: str) -> str:
    text = text.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    text = re.sub(r",\s*([}\]])", r"\1", text)                       # trailing commas
    text = re.sub(r"\bNone\b", "null", text)
    text = re.sub(r"\bTrue\b", "true", text)
    text = re.sub(r"\bFalse\b", "false", text)
    return text


# ---------------------------------------------------------------------------- grounding
def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower())).strip()


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > 4 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _content_words(text: str) -> list[str]:
    return [w for w in _norm_text(text).split() if len(w) >= 3 and w not in _STOPWORDS]


def grounding_score(value: str, narrative: str) -> float:
    """Fraction of the value's content words that occur in the narrative (0..1)."""
    words = _content_words(value)
    if not words:
        return 1.0 if _norm_text(value) and _norm_text(value) in _norm_text(narrative) else 0.0
    narrative_stems = {_stem(w) for w in _norm_text(narrative).split()}
    hits = sum(1 for w in words if _stem(w) in narrative_stems)
    return hits / len(words)


def invented_proper_nouns(value: str, narrative: str) -> list[str]:
    """Capitalised tokens in value that never appear in the narrative (possible invented names)."""
    narrative_lower = narrative.lower()
    out = []
    for i, token in enumerate(re.findall(r"\b[A-Z][a-z]{2,}\b", value)):
        if token.lower() in _STOPWORDS or token.lower() in narrative_lower:
            continue
        if i == 0 and value.strip().startswith(token):
            continue  # sentence-initial capital
        out.append(token)
    return out


def _sentences(narrative: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", narrative)
    return [p.strip() for p in parts if p.strip()]


def find_evidence(value: str, narrative: str) -> str | None:
    best, best_score = None, 0.0
    words = set(_stem(w) for w in _content_words(value))
    if not words:
        return None
    for s in _sentences(narrative):
        sw = set(_stem(w) for w in _content_words(s))
        score = len(words & sw) / len(words)
        if score > best_score:
            best, best_score = s, score
    return best if best_score >= 0.5 else None


def evidence_in_narrative(quote: str, narrative: str) -> bool:
    q = _norm_text(quote)
    return bool(q) and len(q) >= 3 and q in _norm_text(narrative)


def _scrub_forbidden(value: str, narrative: str, removed: list[dict[str, str]], field: str) -> str:
    for label, pattern in FORBIDDEN_PATTERNS:
        for m in list(pattern.finditer(value)):
            fragment = m.group(0)
            if _norm_text(fragment) and _norm_text(fragment) in _norm_text(narrative):
                continue
            removed.append({"field": field, "type": label, "text": fragment[:80]})
            value = value.replace(fragment, "[removed]")
    return value


# ---------------------------------------------------------------------------- validation
def _as_text(value: Any, limit: int = 600) -> str | None:
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, str):
        return value.strip()[:limit]
    return None  # wrong type


_UNKNOWN_WORDS = {"", "unknown", "not stated", "not mentioned", "none", "n/a", "na", "null", "not specified",
                  "not provided", "not available", "unspecified", "nil", "-"}


def _is_unknown(text: str | None) -> bool:
    return text is None or text.strip().lower().rstrip(".") in _UNKNOWN_WORDS


def _text_field(raw_value: Any, raw_evidence: Any, narrative: str, removed: list[dict[str, str]], field: str,
                threshold: float = 0.5, allow_any: bool = False) -> dict[str, Any]:
    notes = []
    text = _as_text(raw_value)
    if text is None:
        return {"value": None, "status": "unknown", "evidence": None, "evidence_source": "none",
                "notes": ["The model returned an unsupported type for this field."]}
    text = _scrub_forbidden(text, narrative, removed, field)
    if _is_unknown(text) or text == "[removed]":
        return {"value": None, "status": "unknown", "evidence": None, "evidence_source": "none", "notes": notes}
    status = "extracted"
    if not allow_any:
        score = grounding_score(text, narrative)
        if score < threshold:
            status = "needs_review"
            notes.append("Value is not clearly supported by the narrative text.")
    invented = invented_proper_nouns(text, narrative)
    if invented:
        status = "needs_review"
        notes.append("Contains names not found in the narrative: " + ", ".join(invented[:5]))
    evidence, source = None, "none"
    ev = _as_text(raw_evidence) if raw_evidence is not None else None
    if ev and evidence_in_narrative(ev, narrative):
        evidence, source = ev, "model"
    else:
        found = find_evidence(text, narrative)
        if found:
            evidence, source = found, "application"
        elif ev:
            notes.append("The model's evidence quote does not appear in the narrative and was discarded.")
    if status == "extracted" and evidence is None and not allow_any:
        status = "needs_review"
        notes.append("No supporting text was found in the narrative.")
    return {"value": text, "status": status, "evidence": evidence, "evidence_source": source, "notes": notes}


def _value_in_narrative(value: str, narrative: str) -> bool:
    """A stated value is kept only if its number (or its words) occur in the narrative."""
    numbers = re.findall(r"\d+", value.replace(",", ""))
    if numbers:
        narrative_numbers = set(re.findall(r"\d+", narrative.replace(",", "")))
        return all(n in narrative_numbers for n in numbers)
    return grounding_score(value, narrative) >= 0.5


def _list_of_text(raw: Any, narrative: str, removed: list[dict[str, str]], field: str,
                  limit: int = 12) -> list[dict[str, Any]]:
    out = []
    if not isinstance(raw, list):
        return out
    for item in raw[:limit]:
        text = _as_text(item, 300)
        if not text or _is_unknown(text):
            continue
        out.append(_scrub_forbidden(text, narrative, removed, field))
    return out


def validate_model_output(obj: dict[str, Any], narrative: str, provider: str | None = None, model: str | None = None,
                          repaired: bool = False, attempts: int = 1) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise AnalysisError("invalid_output", "The model output was not a JSON object.")
    removed, warnings = [], []
    rejected = sorted(k for k in obj if k not in FIELD_KEYS)
    evidence = obj.get("evidence") if isinstance(obj.get("evidence"), dict) else {}
    present = [k for k in FIELD_KEYS if k in obj]
    if len(present) < 3:
        raise AnalysisError("invalid_output", "The model output did not follow the required structure "
                                              f"(found keys: {', '.join(sorted(obj)[:10]) or 'none'}).")

    fields = {}
    fields["summary"] = _text_field(obj.get("summary"), evidence.get("summary"), narrative, removed, "summary",
                                    threshold=0.4)
    if fields["summary"]["status"] == "needs_review" and fields["summary"]["evidence_source"] == "application":
        fields["summary"]["notes"] = [n for n in fields["summary"]["notes"] if "No supporting" not in n]

    cat_raw = _as_text(obj.get("category"))
    cat_key = None
    if cat_raw:
        norm = cat_raw.strip().lower().replace(" ", "_").replace("-", "_").replace("/", "_")
        if norm in CATEGORIES:
            cat_key = norm
        else:
            for k, label in CATEGORIES.items():
                if cat_raw.strip().lower() == label.lower():
                    cat_key = k
    cat_ev = _as_text(evidence.get("category")) if evidence.get("category") is not None else None
    cat_ev_ok = bool(cat_ev) and evidence_in_narrative(cat_ev, narrative)
    if cat_key and cat_key != "other":
        fields["category"] = {"value": cat_key, "label": CATEGORIES[cat_key], "status": "extracted",
                              "evidence": cat_ev if cat_ev_ok else None,
                              "evidence_source": "model" if cat_ev_ok else "none", "notes": []}
        if not cat_ev_ok:
            fields["category"]["status"] = "needs_review"
            fields["category"]["notes"].append("No supporting quote; confirm the category.")
    elif cat_key == "other":
        fields["category"] = {"value": "other", "label": CATEGORIES["other"], "status": "needs_review",
                              "evidence": cat_ev if cat_ev_ok else None,
                              "evidence_source": "model" if cat_ev_ok else "none",
                              "notes": ["Generic category; choose a specific one if possible."]}
    else:
        fields["category"] = {"value": None, "label": None, "status": "unknown", "evidence": None,
                              "evidence_source": "none",
                              "notes": [f"Unsupported category value: {cat_raw[:40]}"] if cat_raw and not _is_unknown(cat_raw) else []}

    fields["location"] = _text_field(obj.get("location"), evidence.get("location"), narrative, removed, "location")
    fields["date_time"] = _text_field(obj.get("date_time"), evidence.get("date_time"), narrative, removed,
                                      "date_time", threshold=0.6)

    pr = (_as_text(obj.get("priority")) or "").lower()
    pr = pr if pr in PRIORITY_VALUES else "unknown"
    reason = _as_text(obj.get("priority_reason")) or ""
    reason = _scrub_forbidden(reason, narrative, removed, "priority_reason")
    pr_ev = _as_text(evidence.get("priority")) if evidence.get("priority") is not None else None
    pr_ev_ok = bool(pr_ev) and evidence_in_narrative(pr_ev, narrative)
    fields["priority"] = {
        "value": None if pr == "unknown" else pr,
        "status": "unknown" if pr == "unknown" else ("extracted" if pr_ev_ok else "needs_review"),
        "provisional": True,
        "reason": reason or None,
        "evidence": pr_ev if pr_ev_ok else None,
        "evidence_source": "model" if pr_ev_ok else "none",
        "notes": ["Provisional triage suggestion only; a person must decide the priority."],
    }

    persons = []
    for p in (obj.get("persons") if isinstance(obj.get("persons"), list) else [])[:12]:
        if isinstance(p, str):
            p = {"role": p, "description": ""}
        if not isinstance(p, dict):
            continue
        role = _as_text(p.get("role"), 80) or ""
        desc = _as_text(p.get("description"), 300) or ""
        role = _scrub_forbidden(role, narrative, removed, "persons")
        desc = _scrub_forbidden(desc, narrative, removed, "persons")
        if _is_unknown(role) and _is_unknown(desc):
            continue
        notes, status = [], "extracted"
        invented = invented_proper_nouns(role + " " + desc, narrative)
        if invented:
            status = "needs_review"
            notes.append("Possible invented identity removed: " + ", ".join(invented[:5]))
            for name in invented:
                role = role.replace(name, "[name not in narrative]")
                desc = desc.replace(name, "[name not in narrative]")
        if desc and grounding_score(desc, narrative) < 0.5:
            status = "needs_review"
            notes.append("Description is not clearly supported by the narrative.")
        persons.append({"role": role or "unspecified", "description": desc or None, "status": status, "notes": notes})

    prop = []
    for p in (obj.get("property") if isinstance(obj.get("property"), list) else [])[:20]:
        if isinstance(p, str):
            p = {"item": p, "value": ""}
        if not isinstance(p, dict):
            continue
        item = _as_text(p.get("item"), 200) or ""
        value = _as_text(p.get("value"), 100) or ""
        if _is_unknown(item):
            continue
        status, notes = "extracted", []
        if grounding_score(item, narrative) < 0.5:
            status = "needs_review"
            notes.append("Item is not clearly mentioned in the narrative.")
        if value and not _is_unknown(value) and not _value_in_narrative(value, narrative):
            notes.append("Value not found in the narrative; removed.")
            value = ""
        prop.append({"item": item, "value": None if _is_unknown(value) else value, "status": status, "notes": notes})

    missing = _list_of_text(obj.get("missing_information"), narrative, removed, "missing_information")
    for key, label in (("location", "Exact location of occurrence"), ("date_time", "Date and time of occurrence")):
        if fields[key]["status"] == "unknown" and label not in missing:
            missing.append(label)
    if not persons and "Description of persons involved" not in missing:
        missing.append("Description of persons involved")
    uncertain = _list_of_text(obj.get("uncertain_statements"), narrative, removed, "uncertain_statements")

    if rejected:
        warnings.append("Unsupported fields from the model were rejected: " + ", ".join(rejected[:10]))
    if removed:
        warnings.append(f"{len(removed)} fragment(s) not present in the narrative were removed "
                        "(legal sections, identifiers, stations, numbers or coordinates).")
    review_needed = [k for k, v in fields.items() if v["status"] == "needs_review"]
    review_needed += ["persons"] if any(p["status"] == "needs_review" for p in persons) else []
    review_needed += ["property"] if any(p["status"] == "needs_review" for p in prop) else []

    return {
        "schema": SCHEMA_ID,
        "prompt_version": PROMPT_VERSION,
        "provider": provider,
        "model": model,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "fields": fields,
        "persons": persons,
        "property": prop,
        "missing_information": missing[:15],
        "uncertain_statements": uncertain[:15],
        "validation": {"repaired_json": repaired, "attempts": attempts, "rejected_fields": rejected,
                       "removed_content": removed[:30], "warnings": warnings, "fields_needing_review": review_needed},
        "disclaimer": DISCLAIMER,
    }


def build_messages(narrative: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "Narrative (fictional):\n\"\"\"\n" + narrative + "\n\"\"\"\nReturn the JSON object."},
    ]


def analyze(provider: Provider, narrative: str, deadline: float | None = None) -> dict[str, Any]:
    """Run extraction with one repair retry. Returns the validated result dict."""
    messages = build_messages(narrative)
    raw = provider.complete(messages, json_schema=MODEL_JSON_SCHEMA, max_tokens=1200, deadline=deadline)
    attempts = 1
    try:
        obj, repaired = extract_json_object(raw)
        return validate_model_output(obj, narrative, provider.cfg.provider, provider.cfg.model, repaired, attempts)
    except AnalysisError as first:
        if first.code == "refused":
            raise
        attempts = 2
        retry = messages + [{"role": "assistant", "content": (raw or "")[:2000]},
                            {"role": "user", "content": REPAIR_PROMPT}]
        raw2 = provider.complete(retry, json_schema=MODEL_JSON_SCHEMA, max_tokens=1200, deadline=deadline)
        try:
            obj, repaired = extract_json_object(raw2)
            return validate_model_output(obj, narrative, provider.cfg.provider, provider.cfg.model, True, attempts)
        except AnalysisError as second:
            second.raw = (raw2 or raw or "")[:1500]
            raise second from None


def sanitize_stored_analysis(analysis: Any) -> dict[str, Any] | None:
    """Accept only a previously validated result shape when saving with an incident."""
    if analysis is None:
        return None
    if not isinstance(analysis, dict) or analysis.get("schema") != SCHEMA_ID:
        raise ValueError("Analysis metadata must be a validated complaint-analysis/1.0 result.")
    allowed = {"schema", "prompt_version", "provider", "model", "generated_at", "fields", "persons", "property",
               "missing_information", "uncertain_statements", "validation", "disclaimer", "reviewed_by_user"}
    clean = {k: v for k, v in analysis.items() if k in allowed}
    encoded = json.dumps(clean)
    if len(encoded) > 60000:
        raise ValueError("Analysis metadata is too large.")
    return json.loads(encoded)
