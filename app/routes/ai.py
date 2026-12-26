"""AI assistant chat (streamed NDJSON), complaint analysis, review-then-save, FIR drafts."""
from __future__ import annotations

import json
import logging
import re
import secrets
import time
from typing import Any, Iterator

from flask import Response, jsonify

from .. import ai_assistant, complaint_analysis, fir
from .. import incidents as repo
from ..config import MAX_CHAT_MESSAGE_CHARS, MAX_NARRATIVE_CHARS
from ..filters import IncidentFilter
from ..llm import LLMError
from ..settings_store import PROVIDERS
from ..validation import ValidationError, validate_incident
from .common import (
    active_provider,
    body_json,
    bp,
    error,
    provider_public,
    run_hotspots,
    svc,
)

log = logging.getLogger("sps.api")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def _consent_check(name: str, payload: dict[str, Any]):
    """Cloud providers need ``cloud_consent: true`` on every request that sends content."""
    if PROVIDERS[name]["kind"] == "cloud" and payload.get("cloud_consent") is not True:
        pub = provider_public(svc().settings.all(), name)
        return error("consent_required",
                     f"This request would be sent to {pub['label']} at {pub['host']}. Confirm to continue.", 409,
                     destination={"label": pub["label"], "host": pub["host"], "model": pub["model"]})
    return None


def _ndjson(obj: dict[str, Any]) -> str:
    return json.dumps(obj) + "\n"


@bp.post("/ai/chat")
def ai_chat():
    payload = body_json()
    question = payload.get("question")
    if not isinstance(question, str) or not question.strip():
        raise ValidationError({"question": "Enter a question."})
    question = question.strip()
    if len(question) > MAX_CHAT_MESSAGE_CHARS:
        raise ValidationError({"question": f"Questions are limited to {MAX_CHAT_MESSAGE_CHARS} characters."})
    s = svc()
    settings = s.settings.all()
    name = settings["llm.provider"]
    consent = _consent_check(name, payload)
    if consent:
        return consent
    filters = payload.get("filters") or {}
    if not isinstance(filters, dict):
        raise ValidationError({"filters": "Filters must be an object."})
    flt = IncidentFilter.from_args(filters)
    # Numbers are computed here; the model only explains them.
    facts = ai_assistant.build_facts(s.db, flt, run_hotspots(flt, filters), question)
    include_narratives = PROVIDERS[name]["kind"] == "local" or bool(settings["cloud.include_narratives"])
    messages = ai_assistant.build_messages(question, payload.get("history"), facts, include_narratives)
    request_id = payload.get("request_id")
    if not isinstance(request_id, str) or not _REQUEST_ID.match(request_id):
        request_id = secrets.token_hex(8)
    provider = active_provider(name)
    cancels = s.cancels
    cancel_event = cancels.register(request_id)
    deadline = time.monotonic() + int(settings["ai.timeout_s"])
    pub = provider_public(settings, name)
    meta = {"type": "meta", "request_id": request_id, "provider": name, "provider_label": pub["label"],
            "kind": pub["kind"], "model": pub["model"], "headline": facts["headline"], "facts": facts["facts"],
            "intents": facts["intents"], "narratives_shared": include_narratives,
            "records_in_context": len(facts["records"])}

    def generate() -> Iterator[str]:
        yield _ndjson(meta)
        chars = 0
        try:
            for chunk in provider.chat_stream(messages, cancel_event=cancel_event, deadline=deadline, max_tokens=700):
                chars += len(chunk)
                yield _ndjson({"type": "delta", "text": chunk})
            if chars == 0:
                yield _ndjson({"type": "error", "code": "empty_output", "message": "The model returned an empty response."})
            else:
                yield _ndjson({"type": "done"})
        except LLMError as exc:
            yield _ndjson({"type": "error", "code": exc.code, "message": exc.message})
        except GeneratorExit:
            cancel_event.set()
            raise
        except Exception:  # noqa: BLE001
            log.exception("chat stream failed")
            yield _ndjson({"type": "error", "code": "internal_error", "message": "The AI request failed unexpectedly."})
        finally:
            cancels.remove(request_id)

    return Response(generate(), mimetype="application/x-ndjson",
                    headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@bp.post("/ai/cancel")
def ai_cancel():
    request_id = body_json().get("request_id")
    if not isinstance(request_id, str) or not _REQUEST_ID.match(request_id):
        return error("invalid_request_id", "Invalid request id.")
    return jsonify(cancelled=svc().cancels.cancel(request_id))


@bp.post("/ai/analyze")
def ai_analyze():
    payload = body_json()
    narrative = payload.get("narrative")
    if not isinstance(narrative, str) or len(narrative.strip()) < 20:
        raise ValidationError({"narrative": "Enter a narrative of at least 20 characters."})
    narrative = narrative.strip()
    if len(narrative) > MAX_NARRATIVE_CHARS:
        raise ValidationError({"narrative": f"Narratives are limited to {MAX_NARRATIVE_CHARS} characters."})
    s = svc()
    name = s.settings.get("llm.provider")
    consent = _consent_check(name, payload)
    if consent:
        return consent
    provider = active_provider(name)
    started = time.monotonic()
    deadline = started + int(s.settings.get("ai.timeout_s"))
    try:
        result = complaint_analysis.analyze(provider, narrative, deadline=deadline)
    except complaint_analysis.AnalysisError as exc:
        return error(exc.code, exc.message + " The narrative was not changed; you can retry or enter fields manually.",
                     422, raw_output=(exc.raw or "")[:1500] or None)
    result["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    result["provider_label"] = PROVIDERS[name]["label"]
    return jsonify(result)


@bp.post("/ai/analysis/save")
def ai_analysis_save():
    """Explicit user action after review: nothing from the model is stored before this."""
    payload = body_json()
    incident = payload.get("incident")
    if not isinstance(incident, dict):
        raise ValidationError({"_": "Missing incident fields."})
    data = validate_incident(incident)
    try:
        analysis = complaint_analysis.sanitize_stored_analysis(payload.get("analysis"))
    except ValueError as exc:
        raise ValidationError({"analysis": str(exc)}) from None
    if analysis is not None:
        analysis["reviewed_by_user"] = True
    created = repo.create(svc().db, data, source="ai_analysis", analysis=analysis)
    log.info("incident created from analysis %s", created["ref"])
    return jsonify(created), 201


@bp.get("/fir/<int:incident_id>")
def get_fir(incident_id: int):
    incident = repo.get(svc().db, incident_id)
    draft = repo.get_fir_draft(svc().db, incident_id)
    return jsonify(incident_id=incident_id, ref=incident["ref"], template_version=fir.TEMPLATE_VERSION,
                   disclaimer=fir.DISCLAIMER, fields={k: v[0] for k, v in fir.DRAFT_FIELDS.items()},
                   draft=draft, suggestions=fir.suggestions_from_analysis(incident))


@bp.put("/fir/<int:incident_id>")
def put_fir(incident_id: int):
    data = fir.validate_draft(body_json())
    repo.get(svc().db, incident_id)  # 404 for unknown incidents
    repo.save_fir_draft(svc().db, incident_id, fir.TEMPLATE_VERSION, data)
    return jsonify(draft=repo.get_fir_draft(svc().db, incident_id))
