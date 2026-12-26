"""Request hardening: host allow-list, CSRF token, security headers, log redaction."""
from __future__ import annotations

import hmac
import logging
import secrets
from typing import Callable, Iterable
from urllib.parse import urlparse

from flask import Response, abort, current_app, jsonify, request

from .llm.base import redact

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def _hostname(host_header: str | None) -> str:
    host = (host_header or "").strip().lower()
    if host.startswith("["):
        return host.split("]")[0] + "]"
    return host.rsplit(":", 1)[0] if ":" in host else host


def check_request():  # -> None | (Response, status)
    """before_request hook."""
    allowed = current_app.config["ALLOWED_HOSTS"]
    if _hostname(request.host) not in allowed:
        # Protects against DNS-rebinding: only local host names may reach the app.
        abort(400, description="Host not allowed.")
    if request.method in SAFE_METHODS or not request.path.startswith("/api/"):
        return None
    origin = request.headers.get("Origin")
    if origin and origin != "null":
        if _hostname(urlparse(origin).netloc) not in allowed:
            return jsonify(error={"code": "bad_origin", "message": "Cross-origin request rejected."}), 403
    token = request.headers.get("X-CSRF-Token", "")
    if not hmac.compare_digest(token, current_app.config["CSRF_TOKEN"]):
        return jsonify(error={"code": "csrf_failed",
                              "message": "Security token missing or expired. Reload the page and try again."}), 403
    return None


def tile_origins(tile_url: str) -> str:
    p = urlparse(tile_url.replace("{z}", "0").replace("{x}", "0").replace("{y}", "0").replace("{r}", ""))
    host = p.netloc.replace("{s}.", "*.").replace("{s}", "*")
    return f"{p.scheme}://{host}" if host else ""


def apply_headers(response: Response) -> Response:
    """after_request hook."""
    tiles = tile_origins(current_app.extensions["sps"].settings.get("map.tile_url"))
    csp = ("default-src 'self'; "
           "script-src 'self'; "
           "style-src 'self' 'unsafe-inline'; "
           f"img-src 'self' data: blob: {tiles}; "
           "connect-src 'self'; "
           "font-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
           "frame-ancestors 'self'")
    response.headers.setdefault("Content-Security-Policy", csp)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), camera=(), microphone=()")
    if request.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


class RedactingFilter(logging.Filter):
    """Strips API keys (configured values and key-like patterns) from every log record."""

    def __init__(self, secret_source: Callable[[], Iterable[str]]) -> None:
        super().__init__()
        self.secret_source = secret_source

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - never break logging
            return True
        cleaned = redact(message, self.secret_source())
        if cleaned != message:
            record.msg, record.args = cleaned, ()
        return True
