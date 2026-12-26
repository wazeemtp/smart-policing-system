"""Flask application factory: page routes, error pages, logging and the /api blueprint."""
from __future__ import annotations

import logging
import mimetypes
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from . import APP_ID, APP_NAME, APP_VERSION
from .config import MAX_REQUEST_BYTES, default_data_dir, env_host, project_root
from .security import (
    LOCAL_HOSTS,
    RedactingFilter,
    apply_headers,
    check_request,
    new_csrf_token,
)
from .services import Services

# Windows sometimes maps .js to text/plain in the registry, which breaks ES modules.
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")

log = logging.getLogger("sps")


def _configure_logging(services: Services, testing: bool) -> None:
    logger = logging.getLogger("sps")
    logger.setLevel(logging.INFO)
    for h in list(logger.handlers):
        logger.removeHandler(h)
    redactor = RedactingFilter(services.secrets.all_values)
    if not testing:
        services.log_dir.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(services.log_dir / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        fh.addFilter(redactor)
        logger.addHandler(fh)
    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    sh.addFilter(redactor)
    logger.addHandler(sh)
    logger.propagate = False


def create_app(config_overrides: dict[str, Any] | None = None) -> Flask:
    root = project_root()
    app = Flask(APP_ID, root_path=str(root), static_folder=str(root / "static"),
                template_folder=str(root / "templates"))
    cfg = dict(config_overrides or {})
    data_dir = Path(cfg.pop("DATA_DIR", None) or default_data_dir())
    data_dir.mkdir(parents=True, exist_ok=True)
    allowed = set(LOCAL_HOSTS)
    host = env_host()
    if host not in ("0.0.0.0", "::"):
        allowed.add(host.lower())
    app.config.update(
        MAX_CONTENT_LENGTH=MAX_REQUEST_BYTES,
        CSRF_TOKEN=new_csrf_token(),
        ALLOWED_HOSTS=allowed,
        TESTING=False,
        SEND_FILE_MAX_AGE_DEFAULT=300,
    )
    app.config.update(cfg)
    app.json.sort_keys = False
    app.json.ensure_ascii = False

    services = Services(data_dir)
    services.db.initialize()
    app.extensions["sps"] = services
    _configure_logging(services, app.config["TESTING"])

    app.before_request(check_request)
    app.after_request(apply_headers)

    from .routes import bp as api_bp
    app.register_blueprint(api_bp)

    @app.get("/")
    def index():
        return render_template("index.html", app_name=APP_NAME, version=APP_VERSION,
                               csrf_token=app.config["CSRF_TOKEN"])

    @app.get("/fir/<int:incident_id>")
    def fir_view(incident_id: int):
        from . import fir
        from . import incidents as repo
        try:
            incident = repo.get(services.db, incident_id)
        except repo.NotFound:
            return render_template("error.html", title="Not found",
                                   message="That incident does not exist."), 404
        draft = repo.get_fir_draft(services.db, incident_id)
        ctx = fir.build_context(incident, draft["data"] if draft else None)
        return render_template("fir_print.html", app_name=APP_NAME, version=APP_VERSION, **ctx)

    @app.errorhandler(HTTPException)
    def _http_error(exc):
        if request.path.startswith("/api/"):
            code = {400: "bad_request", 403: "forbidden", 404: "not_found", 405: "method_not_allowed",
                    413: "too_large", 415: "unsupported_media_type"}.get(exc.code, "http_error")
            message = exc.description if exc.code != 413 else "The request is too large (limit about 6 MB)."
            return jsonify(error={"code": code, "message": message}), exc.code
        return render_template("error.html", title=f"{exc.code} {exc.name}", message=exc.description), exc.code

    @app.errorhandler(Exception)
    def _unhandled(exc):
        log.exception("Unhandled error on %s %s", request.method, request.path)
        if request.path.startswith("/api/"):
            return jsonify(error={"code": "internal_error",
                                  "message": "An internal error occurred. Details were written to the log file."}), 500
        return render_template("error.html", title="Error", message="An internal error occurred."), 500

    log.info("%s %s started; data directory: %s", APP_NAME, APP_VERSION, data_dir)
    if os.environ.get("SPS_HOST") and env_host() not in LOCAL_HOSTS:
        log.warning("SPS_HOST=%s: the server is reachable beyond this computer. Not recommended.", env_host())
    return app
