"""Bounded, deterministic context for the AI assistant.

Numbers are computed here with SQL / the hotspot engine. The LLM only receives
these computed facts plus a small number of record lines and is told to explain
them. The computed facts are also returned to the browser and shown separately
from the AI text, so a weak model cannot change the figures the user sees.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from . import analytics
from . import incidents as repo
from .db import Database
from .filters import IncidentFilter
from .validation import CATEGORIES, PRIORITIES

MAX_RECORD_LINES = 10   # summaries; other questions get 5 (keeps prompts small for local models)
MAX_HISTORY_TURNS = 6

SYSTEM_PROMPT = (
    "You are the analysis assistant of SMART POLICING SYSTEM, a local records-analysis tool. "
    "Answer using ONLY the COMPUTED FACTS and RECORDS provided below.\n"
    "- The numbers were calculated by the application. Repeat them exactly; never estimate, add up, or invent "
    "counts, places, dates, trends or incidents.\n"
    "- If the facts do not answer the question, say that the data provided does not show it.\n"
    "- Hotspots describe where incidents were recorded; they are not predictions and do not mean a place or "
    "group is inherently criminal. Mention reporting bias or small samples when relevant.\n"
    "- Frame suggestions as optional analyses, never as official police instructions or legal conclusions.\n"
    "- Be concise: at most about 180 words, plain text."
)


def detect_intents(question: str) -> list[str]:
    q = question.lower()
    intents = set()
    if re.search(r"\b(this|last|past|current)\s+week\b|\bweekly\b|\b7\s*days\b", q):
        intents.add("week")
    if "hotspot" in q or "hot spot" in q or "cluster" in q or "highest" in q:
        intents.add("hotspots")
    if re.search(r"compar|previous|prior period|trend|increase|decrease|change", q):
        intents.add("comparison")
    if re.search(r"limit|bias|reliab|accura|caveat|quality|missing|trust|heatmap|heat map", q):
        intents.add("limitations")
    if re.search(r"summar|overview|recorded|what happened", q):
        intents.add("summary")
    if re.search(r"suggest|recommend|next step|further analys|additional analys", q):
        intents.add("suggestions")
    if not intents:
        intents.add("summary")
    return sorted(intents)


def _top(groups: list[dict[str, Any]], n: int = 5) -> list[tuple[str, int]]:
    return [(g["label"], g["count"]) for g in sorted(groups, key=lambda g: -g["count"]) if g["count"]][:n]


def _fmt_pairs(pairs: list[tuple[str, int]]) -> str:
    return ", ".join(f"{label}: {count}" for label, count in pairs) or "none"


def build_facts(db: Database, flt: IncidentFilter, hotspot_result: dict[str, Any], question: str,
                today: date | None = None) -> dict[str, Any]:
    today = today or date.today()
    intents = detect_intents(question)
    summary = analytics.summary(db, flt, hotspot_result)
    k = summary["kpis"]
    lines, headline = [], []
    window = summary["filters"]
    span = f"{window['date_from'] or 'earliest record'} to {window['date_to'] or 'latest record'}"
    active = [f"{name}={','.join(v)}" for name, v in (("category", flt.categories), ("priority", flt.priorities),
                                                         ("status", flt.statuses), ("source", flt.sources)) if v]
    lines.append(f"Current dashboard filter: dates {span}; {'; '.join(active) if active else 'no other filters'}.")
    lines.append(f"Total incidents in filter: {k['total']}. High priority: {k['high_priority']}. "
                 f"Requiring review (new or under review): {k['requires_review']}. "
                 f"Without coordinates: {k['missing_coords']}.")
    lines.append("By category: " + _fmt_pairs(_top(summary["by_category"], 8)) + ".")
    lines.append("By priority: " + _fmt_pairs(_top(summary["by_priority"], 4)) + ".")
    lines.append("By status: " + _fmt_pairs(_top(summary["by_status"], 4)) + ".")
    hs = hotspot_result["summary"]
    lines.append(f"Calculated hotspots: {hs['hotspot_count']} (high {hs['intensity']['high']}, medium "
                 f"{hs['intensity']['medium']}, low {hs['intensity']['low']}); method "
                 f"{hotspot_result['method']}; {hs['records_in_hotspots']} records in hotspots, "
                 f"{hs['isolated_records']} isolated.")
    if "summary" in intents and "week" not in intents:
        headline.append(f"{k['total']} incidents match the current filter ({span}); "
                        f"{k['high_priority']} high priority, {k['requires_review']} requiring review.")

    if "week" in intents:
        start = today - timedelta(days=6)
        wk = flt.with_dates(start, today)
        wk_k = analytics.kpis(db, wk)
        wk_cat = _top(analytics._group(db, "category", wk, CATEGORIES), 6)
        wk_pri = _top(analytics._group(db, "priority", wk, PRIORITIES), 4)
        lines.append(f"Last 7 days ({start.isoformat()} to {today.isoformat()}): {wk_k['total']} incidents; "
                     f"by category {_fmt_pairs(wk_cat)}; by priority {_fmt_pairs(wk_pri)}.")
        headline.append(f"Last 7 days ({start.isoformat()} to {today.isoformat()}): {wk_k['total']} incidents"
                        + (f", most often {wk_cat[0][0]} ({wk_cat[0][1]})." if wk_cat else "."))

    if "hotspots" in intents:
        top = hotspot_result["hotspots"][:5]
        if top:
            for h in top:
                cats = ", ".join(f"{CATEGORIES.get(c, c)} {n}" for c, n in list(h["categories"].items())[:3])
                lines.append(f"Hotspot {h['id']}: {h['count']} incidents, {h['intensity']} intensity, near "
                             f"{h['top_location'] or 'unnamed location'} (centre {h['centroid']['lat']}, "
                             f"{h['centroid']['lon']}); categories {cats}; first {h['time_window']['first']}, "
                             f"last {h['time_window']['last']}.")
            h = top[0]
            ties = [x["id"] for x in hotspot_result["hotspots"] if x["count"] == h["count"]]
            headline.append(f"Highest-count hotspot: {h['id']} with {h['count']} incidents ({h['intensity']} "
                            f"intensity) near {h['top_location'] or 'an unnamed location'}"
                            + (f"; tied with {', '.join(ties[1:])}." if len(ties) > 1 else "."))
        else:
            headline.append("No hotspots meet the current thresholds for this filter.")
        lines.append("Intensity rules: " + hotspot_result["rules"])

    if "comparison" in intents:
        c = summary["comparison"]
        pct = f"{c['change_pct']:+.1f}%" if c["change_pct"] is not None else "not computable (previous period is zero)"
        lines.append(f"Period comparison ({c['basis']}): current {c['current']['from']} to {c['current']['to']} = "
                     f"{c['current']['count']}; previous {c['previous']['from']} to {c['previous']['to']} = "
                     f"{c['previous']['count']}; change {c['change']:+d} ({pct}).")
        movers = sorted(c["categories"], key=lambda x: -abs(x["change"]))[:4]
        if movers:
            lines.append("Largest category changes: " + ", ".join(
                f"{m['label']} {m['previous']}->{m['current']}" for m in movers) + ".")
        headline.append(f"{c['current']['count']} incidents in {c['current']['from']}–{c['current']['to']} vs "
                        f"{c['previous']['count']} in {c['previous']['from']}–{c['previous']['to']} "
                        f"(change {c['change']:+d}, {pct}).")

    if "limitations" in intents:
        by_source = {g["key"]: g["count"] for g in summary["by_source"]}
        lines.append(f"Data provenance: synthetic demo {by_source.get('demo', 0)}, user-created "
                     f"{by_source.get('user', 0)}, imported {by_source.get('import', 0)}, from AI analysis "
                     f"{by_source.get('ai_analysis', 0)}.")
        lines.append(f"Records excluded from the map/hotspots: {hs['missing_coords']} without coordinates, "
                     f"{hs['invalid_coords']} with invalid coordinates.")
        lines.append("Known limitations: the heatmap shows recorded incidents only; it depends on what was "
                     "reported and entered, on coordinate accuracy, and on sample size. It is not a forecast.")
        headline.append(f"{hs['missing_coords']} of {k['total']} filtered records have no coordinates and are not "
                        f"on the map; {by_source.get('demo', 0)} records are synthetic demo data.")

    wants_records = bool({"summary", "week"} & set(intents))
    records = repo.all_matching(db, flt, max_rows=MAX_RECORD_LINES if wants_records else 5)
    return {"intents": intents, "headline": headline, "facts": lines, "records": records, "kpis": k}


def record_lines(records: list[dict[str, Any]], include_narratives: bool) -> list[str]:
    out = []
    for r in records:
        line = (f"{r['ref']} | {r['event_time']} | {r['category_label']} | {r['priority_label']} priority | "
                f"{r['status_label']} | {r.get('location_text') or 'location not recorded'}")
        if include_narratives:
            text = re.sub(r"\s+", " ", r["narrative"])[:100]
            line += f" | {text}"
        out.append(line)
    return out


def build_messages(question: str, history: Any, facts: dict[str, Any], include_narratives: bool) -> list[dict[str, str]]:
    context = ["COMPUTED FACTS (from the application database):"] + [f"- {f}" for f in facts["facts"]]
    if facts["records"]:
        context.append(f"RECORDS (most recent {len(facts['records'])} in the current filter):")
        context += [f"- {line}" for line in record_lines(facts["records"], include_narratives)]
    messages = [{"role": "system", "content": SYSTEM_PROMPT + "\n\n" + "\n".join(context)}]
    turns = [t for t in (history or [])[-MAX_HISTORY_TURNS:]
             if isinstance(t, dict) and t.get("role") in ("user", "assistant") and isinstance(t.get("content"), str)
             and t["content"].strip()]
    while turns and turns[0]["role"] != "user":   # conversations must start with a user turn
        turns.pop(0)
    for turn in turns:
        messages.append({"role": turn["role"], "content": turn["content"][:1500]})
    # Repeating the key computed figures next to the question helps small local models stay grounded.
    if facts["headline"]:
        question = (question + "\n\nKey figures computed by the application for this question (use them exactly):\n"
                    + "\n".join(f"- {line}" for line in facts["headline"]))
    messages.append({"role": "user", "content": question})
    return messages
