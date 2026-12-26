"""Blueprint, error handlers and helpers shared by every API module."""
from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import urlparse

from flask import Blueprint, Response, current_app, jsonify, request

from .. import incidents as repo
from ..filters import FilterError, IncidentFilter
from ..hotspots import HotspotParamError, compute_hotspots, validate_params
from ..llm import LLMError, build_provider
from ..llm.base import Provider
from ..llm.registry import provider_config
from ..services import Services
from ..settings_store import PROVIDERS, SettingsError
from ..validation import ValidationError

bp = Blueprint("api", __name__, url_prefix="/api")

HOTSPOT_PARAM_KEYS = ("method", "radius_m", "cell_m", "min_points", "medium_at", "high_at")


def svc() -> Services:
    return current_app.extensions["sps"]


def error(code: str, message: str, status: int = 400, **extra: Any) -> tuple[Response, int]:
    return jsonify(error={"code": code, "message": message, **extra}), status


def body_json() -> Any:
    data = request.get_json(silent=True)
    if data is None:
        raise ValidationError({"_": "Expected a JSON request body."})
    return data


@bp.errorhandler(ValidationError)
def _validation(exc: ValidationError):
    return error("validation_failed", "Please correct the highlighted fields.", 422, fields=exc.errors)


@bp.errorhandler(FilterError)
def _filter(exc: FilterError):
    return error("invalid_filter", str(exc), 400)


@bp.errorhandler(HotspotParamError)
def _hotspot(exc: HotspotParamError):
    return error("invalid_hotspot_params", str(exc), 400)


@bp.errorhandler(SettingsError)
def _settings(exc: SettingsError):
    return error("invalid_settings", "Please correct the highlighted settings.", 422, fields=exc.errors)


@bp.errorhandler(repo.NotFound)
def _not_found(_exc: repo.NotFound):
    return error("not_found", "Incident not found.", 404)


@bp.errorhandler(LLMError)
def _llm(exc: LLMError):
    return error(exc.code, exc.message, exc.status if 400 <= exc.status < 600 else 502)


def hotspot_params_from(args: Mapping[str, Any]) -> dict[str, Any]:
    """Saved hotspot parameters overridden by any present in the request."""
    base = dict(svc().settings.get("hotspot.params"))
    for key in HOTSPOT_PARAM_KEYS:
        if args.get(key) not in (None, ""):
            base[key] = args.get(key)
    return validate_params(base)


def run_hotspots(flt: IncidentFilter, args: Mapping[str, Any]) -> dict[str, Any]:
    params = hotspot_params_from(args)
    records = repo.points(svc().db, flt)
    window = flt.describe()
    return compute_hotspots(records, params,
                            time_window={"date_from": window["date_from"], "date_to": window["date_to"]})


def active_provider(provider_name: str | None = None) -> Provider:
    s = svc()
    return build_provider(provider_config(s.settings.all(), s.secrets, provider_name))


def provider_public(settings: Mapping[str, Any], name: str) -> dict[str, Any]:
    """Non-secret description of a provider for the browser."""
    meta = PROVIDERS[name]
    url = settings["ollama.url"] if name == "ollama" else settings[f"{name}.base_url"]
    return {"provider": name, "label": meta["label"], "kind": meta["kind"],
            "model": settings[f"{name}.model"],
            "base_url": url, "host": urlparse(url).netloc}


def model_listed(model: str, names: set[str] | list[str]) -> bool:
    """Ollama lists 'name:tag'; a bare name means ':latest'."""
    return bool(model) and (model in names or f"{model}:latest" in names)
