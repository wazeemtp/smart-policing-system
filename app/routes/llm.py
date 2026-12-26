"""LLM provider status, model discovery and connection tests."""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from flask import jsonify, request

from ..llm import LLMError
from ..settings_store import PROVIDERS, mask_secret
from .common import active_provider, bp, error, model_listed, provider_public, svc


@bp.get("/llm/status")
def llm_status():
    s = svc()
    settings = s.settings.all()
    active = provider_public(settings, settings["llm.provider"])
    out: dict[str, Any] = {**active, "reachable": None, "error": None,
                           "narratives_shared": active["kind"] == "local" or bool(settings["cloud.include_narratives"])}
    if active["provider"] == "ollama":
        try:
            prov = active_provider("ollama")
            prov.cfg.timeout_s = 3
            version = prov.health().get("version")
            names = [m["name"] for m in prov.list_models()]
            out.update(reachable=True, version=version, models=names,
                       model_installed=model_listed(active["model"], names))
            if not names:
                out["error"] = "Ollama is running but no models are installed."
            elif not active["model"]:
                out["error"] = "No model selected. Choose one in Settings."
            elif not out["model_installed"]:
                out["error"] = f"Selected model '{active['model']}' is not installed."
        except LLMError as exc:
            out.update(reachable=False, error=exc.message)
    else:
        key = s.secrets.get(active["provider"])
        last = s.llm_test_results.get(active["provider"])
        out.update(api_key_configured=bool(key), api_key_masked=mask_secret(key), last_test=last)
        if not key:
            out["error"] = "No API key configured."
        elif not active["model"]:
            out["error"] = "No model name entered."
        elif last:
            out["reachable"] = last["ok"]
            out["error"] = None if last["ok"] else last["message"]
    return jsonify(out)


@bp.get("/llm/models")
def llm_models():
    name = request.args.get("provider") or svc().settings.get("llm.provider")
    if name not in PROVIDERS:
        return error("unknown_provider", "Unknown provider.")
    prov = active_provider(name)
    if name == "ollama":
        prov.cfg.timeout_s = 10
    models = prov.list_models()
    return jsonify(provider=name, models=models, count=len(models))


@bp.post("/llm/test")
def llm_test():
    payload = request.get_json(silent=True) or {}
    name = payload.get("provider") or svc().settings.get("llm.provider")
    if name not in PROVIDERS:
        return error("unknown_provider", "Unknown provider.")
    prov = active_provider(name)
    prov.cfg.timeout_s = 15
    started = time.monotonic()
    tested_at = datetime.now().isoformat(timespec="seconds")
    try:
        info = prov.health()
        names = {m["name"] for m in prov.list_models()}
        model = prov.cfg.model
        listed = model_listed(model, names) if model and names else None
        result: dict[str, Any] = {"ok": True, "message": "Connection successful.", "models_visible": len(names),
                                  "model_listed": listed, "version": info.get("version"),
                                  "latency_ms": int((time.monotonic() - started) * 1000), "tested_at": tested_at}
        if name == "ollama" and not names:
            result["message"] = "Connected, but no models are installed in Ollama."
        elif model and listed is False:
            result["message"] = f"Connected, but model '{model}' was not found in the provider's model list."
    except LLMError as exc:
        result = {"ok": False, "code": exc.code, "message": exc.message, "tested_at": tested_at}
    if name != "ollama":
        svc().llm_test_results[name] = result
    return jsonify(provider=name, **result)
