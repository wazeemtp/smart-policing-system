"""Shared types, error mapping and secret redaction for LLM adapters."""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator

import requests

CONNECT_TIMEOUT_S = 5
# Chat messages in the common {"role": ..., "content": ...} shape; adapters convert as needed.
Messages = list[dict[str, str]]
SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"nvapi-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"),
    re.compile(r"(?i)(x-api-key['\"]?\s*[:=]\s*['\"]?)[A-Za-z0-9._\-]{8,}"),
]


def redact(text: Any, secrets: Iterable[str] = ()) -> Any:
    """Remove API keys and key-like tokens from text destined for users or logs."""
    if not text:
        return text
    text = str(text)
    for s in secrets:
        if s and len(s) >= 4:
            text = text.replace(s, "[REDACTED]")
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(lambda m: (m.group(1) if m.groups() else "") + "[REDACTED]", text)
    return text


class LLMError(Exception):
    """User-presentable provider failure. ``code`` is a stable machine-readable reason."""

    def __init__(self, code: str, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class Cancelled(LLMError):
    def __init__(self) -> None:
        super().__init__("cancelled", "The request was cancelled.", status=499)


@dataclass
class ProviderConfig:
    provider: str
    base_url: str
    model: str = ""
    api_key: str = ""
    timeout_s: int = 180
    temperature: float = 0.2
    extra: dict = field(default_factory=dict)


class Provider:
    name = "base"

    def __init__(self, cfg: ProviderConfig, session: requests.Session | None = None) -> None:
        self.cfg = cfg
        self.session = session or requests.Session()

    @property
    def label(self) -> str:
        return self.name

    # -- helpers -----------------------------------------------------------------
    def _secrets(self) -> list[str]:
        return [self.cfg.api_key] if self.cfg.api_key else []

    def _safe(self, text: Any) -> Any:
        return redact(text, self._secrets())

    def _request(self, method: str, url: str, *, read_timeout: float | None = None, stream: bool = False,
                 **kwargs: Any) -> requests.Response:
        timeout = (CONNECT_TIMEOUT_S, read_timeout or self.cfg.timeout_s)
        try:
            resp = self.session.request(method, url, timeout=timeout, stream=stream, **kwargs)
        except requests.exceptions.ConnectTimeout:
            raise LLMError("unreachable", f"Connection to {self.label} at {self._host()} timed out. "
                                          f"Check that the service is running and the URL is correct.") from None
        except requests.exceptions.ReadTimeout:
            raise LLMError("timeout", f"{self.label} did not respond within {timeout[1]} seconds.", 504) from None
        except requests.exceptions.SSLError:
            raise LLMError("tls_error", f"TLS/SSL error while connecting to {self._host()}.") from None
        except requests.exceptions.ConnectionError:
            raise LLMError("unreachable", f"Cannot connect to {self.label} at {self._host()}. "
                                          f"Check that it is running and reachable.") from None
        except requests.exceptions.RequestException as exc:
            raise LLMError("network_error", self._safe(f"Network error: {exc.__class__.__name__}")) from None
        if resp.status_code >= 400:
            self._raise_for_status(resp)
        return resp

    def _host(self) -> str:
        from urllib.parse import urlparse
        p = urlparse(self.cfg.base_url)
        return f"{p.scheme}://{p.netloc}" if p.netloc else self.cfg.base_url

    def _error_detail(self, resp: requests.Response) -> str:
        try:
            body = resp.json()
        except ValueError:
            return self._safe(resp.text[:300]) if resp.text else ""
        err = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict):
            return self._safe(str(err.get("message") or err.get("type") or "")[:300])
        if isinstance(err, str):
            return self._safe(err[:300])
        if isinstance(body, dict) and body.get("detail"):
            return self._safe(str(body["detail"])[:300])
        return ""

    def _raise_for_status(self, resp: requests.Response) -> None:
        detail = self._error_detail(resp)
        suffix = f" Detail: {detail}" if detail else ""
        code = resp.status_code
        if code in (401, 403):
            raise LLMError("auth_failed", f"{self.label} rejected the credentials (HTTP {code}). "
                                          f"Check the API key in Settings.{suffix}", 502)
        if code == 404:
            raise LLMError("not_found", f"{self.label} returned 404 (model or endpoint not found).{suffix}", 502)
        if code == 429:
            raise LLMError("rate_limited", f"{self.label} rate limit or quota reached (HTTP 429).{suffix}", 502)
        if code == 400:
            raise LLMError("bad_request", f"{self.label} rejected the request (HTTP 400).{suffix}", 502)
        raise LLMError("provider_error", f"{self.label} returned HTTP {code}.{suffix}", 502)

    def _require_model(self, model: str | None = None) -> str:
        model = (model or self.cfg.model or "").strip()
        if not model:
            raise LLMError("no_model", "No model is selected. Choose a model in Settings.", 400)
        return model

    @staticmethod
    def _check_deadline(deadline: float | None, cancel_event: threading.Event | None) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise Cancelled()
        if deadline is not None and time.monotonic() > deadline:
            raise LLMError("timeout", "The AI request exceeded the configured time limit.", 504)

    @staticmethod
    def _json(resp: requests.Response, what: str) -> Any:
        try:
            return resp.json()
        except ValueError:
            raise LLMError("malformed_response", f"Malformed response from {what} (not JSON).") from None

    # -- interface ---------------------------------------------------------------
    def health(self) -> dict[str, Any]:
        raise NotImplementedError

    def list_models(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def chat_stream(self, messages: Messages, model: str | None = None, cancel_event: threading.Event | None = None,
                    deadline: float | None = None, max_tokens: int = 800) -> Iterator[str]:
        raise NotImplementedError

    def complete(self, messages: Messages, model: str | None = None, json_schema: dict[str, Any] | None = None,
                 max_tokens: int = 1200, deadline: float | None = None) -> str:
        raise NotImplementedError


def iter_sse(resp: requests.Response, cancel_event: threading.Event | None = None,
             deadline: float | None = None) -> Iterator[tuple[str | None, str]]:
    """Yield (event, data) tuples from a text/event-stream response."""
    event, data_lines = None, []
    for raw in resp.iter_lines(decode_unicode=True):
        Provider._check_deadline(deadline, cancel_event)
        if raw is None:
            continue
        line = raw.rstrip("\r")
        if not line:
            if data_lines:
                yield event, "\n".join(data_lines)
            event, data_lines = None, []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    if data_lines:
        yield event, "\n".join(data_lines)


def loads_or_error(text: str, what: str) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        raise LLMError("malformed_response", f"Malformed streaming data from {what}.") from None
