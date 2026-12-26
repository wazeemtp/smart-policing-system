"""Health, metadata, settings, credentials, backup and demo data."""
from __future__ import annotations

import logging
import os
import platform
import tempfile
import time
from datetime import datetime
from typing import Any

from flask import after_this_request, jsonify, send_file

from .. import APP_ID, APP_NAME, APP_VERSION, demo_data, fir
from .. import incidents as repo
from ..config import MAX_CHAT_MESSAGE_CHARS, MAX_NARRATIVE_CHARS
from ..hotspots import CAVEATS, DEFAULT_PARAMS, INTENSITY_RULES_TEXT
from ..llm import LLMError
from ..settings_store import PROVIDERS, SECRET_ENV, SettingsError
from ..validation import CATEGORIES, PRIORITIES, SOURCES, STATUSES
from .common import (
    active_provider,
    body_json,
    bp,
    error,
    model_listed,
    provider_public,
    svc,
)

log = logging.getLogger("sps.api")


@bp.get("/health")
def health():
    """Component availability only: never secrets or record contents."""
    s = svc()
    db_ok = True
    try:
        s.db.query_one("SELECT 1")
    except Exception:  # noqa: BLE001
        db_ok = False
    settings = s.settings.all()
    active = provider_public(settings, settings["llm.provider"])
    llm: dict[str, Any] = {"provider": active["provider"], "kind": active["kind"], "model": active["model"] or None}
    if active["provider"] == "ollama":
        try:
            prov = active_provider("ollama")
            prov.cfg.timeout_s = 3
            info = prov.health()
            names = {m["name"] for m in prov.list_models()}
            llm.update(reachable=True, version=info.get("version"), models_installed=len(names),
                       model_installed=model_listed(active["model"], names))
        except LLMError as exc:
            llm.update(reachable=False, error=exc.message)
    else:
        llm.update(api_key_configured=bool(s.secrets.get(active["provider"])),
                   last_test=s.llm_test_results.get(active["provider"]))
    return jsonify(app=APP_NAME, app_id=APP_ID, version=APP_VERSION, status="ok" if db_ok else "degraded",
                   pid=os.getpid(), components={"database": {"ok": db_ok}, "llm": llm},
                   time=datetime.now().isoformat(timespec="seconds"))


@bp.get("/meta")
def meta():
    settings = svc().settings.all()
    return jsonify(
        app=APP_NAME, version=APP_VERSION,
        categories=CATEGORIES, priorities=PRIORITIES, statuses=STATUSES, sources=SOURCES,
        demo_label=demo_data.DEMO_LABEL, fir_disclaimer=fir.DISCLAIMER,
        hotspot_defaults=DEFAULT_PARAMS, hotspot_params=settings["hotspot.params"],
        intensity_rules=INTENSITY_RULES_TEXT, caveats=CAVEATS,
        map={"tile_url": settings["map.tile_url"], "attribution": settings["map.tile_attribution"],
             "default_center": list(demo_data.CENTRE)},
        providers=PROVIDERS, active_provider=provider_public(settings, settings["llm.provider"]),
        limits={"narrative": MAX_NARRATIVE_CHARS, "chat": MAX_CHAT_MESSAGE_CHARS},
    )


# ---------------------------------------------------------------- settings and credentials
def _settings_payload() -> dict[str, Any]:
    s = svc()
    settings = s.settings.all()
    return {
        "settings": settings,
        "providers": {name: provider_public(settings, name) for name in PROVIDERS},
        "active_provider": provider_public(settings, settings["llm.provider"]),
        "secrets": s.secrets.status(),
        "system": {
            "version": APP_VERSION,
            "data_dir": str(s.data_dir),
            "database_path": str(s.db_path),
            "database_size_bytes": s.db_path.stat().st_size if s.db_path.exists() else 0,
            "schema_version": s.db.schema_version(),
            "integrity_ok": s.db.integrity_ok(),
            "log_dir": str(s.log_dir),
            "secrets_file": str(s.secrets.path),
            "python": platform.python_version(),
            "platform": platform.platform(terse=True),
            "counts": repo.counts(s.db),
        },
    }


@bp.get("/settings")
def get_settings():
    return jsonify(_settings_payload())


@bp.put("/settings")
def put_settings():
    payload = body_json()
    before = svc().settings.get("llm.provider")
    svc().settings.update(payload)
    after = svc().settings.get("llm.provider")
    if before != after:
        log.info("LLM provider changed by user: %s -> %s", before, after)
    return jsonify(_settings_payload())


@bp.post("/settings/secret")
def put_secret():
    payload = body_json()
    provider = payload.get("provider")
    if provider not in SECRET_ENV:
        raise SettingsError({"provider": "Choose a cloud provider."})
    svc().secrets.set(provider, payload.get("api_key"))
    svc().llm_test_results.pop(provider, None)
    log.info("API key stored for provider %s", provider)
    return jsonify(secrets=svc().secrets.status())


@bp.delete("/settings/secret/<provider>")
def delete_secret(provider: str):
    if provider not in SECRET_ENV and provider != "all":
        return error("unknown_provider", "Unknown provider.", 404)
    svc().secrets.clear(None if provider == "all" else provider)
    svc().llm_test_results.clear()
    log.info("API key removed for %s", provider)
    status = svc().secrets.status()
    env_left = [p for p, st in status.items() if st["source"] == "environment"]
    note = ("Keys set through environment variables cannot be removed from the app: "
            + ", ".join(SECRET_ENV[p] for p in env_left)) if env_left else None
    return jsonify(secrets=status, note=note)


# ---------------------------------------------------------------- backup and demo data
@bp.get("/backup")
def backup():
    fd, tmp = tempfile.mkstemp(prefix="sps-backup-", suffix=".db")
    os.close(fd)
    svc().db.backup_to(tmp)

    @after_this_request
    def _cleanup(response):
        response.call_on_close(lambda: _remove_quietly(tmp))
        return response

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return send_file(tmp, mimetype="application/vnd.sqlite3", as_attachment=True,
                     download_name=f"smart-policing-backup-{stamp}.db")


def _remove_quietly(path: str) -> None:
    # Windows may hold the file briefly after the response closes.
    for _ in range(5):
        try:
            os.remove(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.2)


@bp.post("/demo/load")
def demo_load():
    return jsonify(demo_data.load(svc().db))


@bp.post("/demo/reset")
def demo_reset():
    return jsonify(demo_data.reset(svc().db))


@bp.post("/demo/remove")
def demo_remove():
    return jsonify(removed=demo_data.remove(svc().db))
