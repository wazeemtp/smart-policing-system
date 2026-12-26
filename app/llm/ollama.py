"""Ollama adapter (documented HTTP API: /api/version, /api/tags, /api/chat)."""
from __future__ import annotations

import json
import threading
from typing import Any, Iterator

import requests

from .base import LLMError, Messages, Provider


class OllamaProvider(Provider):
    name = "ollama"

    @property
    def label(self) -> str:
        return "Ollama"

    def _url(self, path: str) -> str:
        return self.cfg.base_url.rstrip("/") + path

    def health(self) -> dict[str, Any]:
        resp = self._request("GET", self._url("/api/version"), read_timeout=5)
        version = self._json(resp, "Ollama").get("version")
        return {"reachable": True, "version": version}

    def list_models(self) -> list[dict[str, Any]]:
        resp = self._request("GET", self._url("/api/tags"), read_timeout=10)
        return parse_tags(self._json(resp, "Ollama"))

    def _check_model_installed(self, model: str) -> None:
        names = {m["name"] for m in self.list_models()}
        if not names:
            raise LLMError("no_models", "Ollama is running but no models are installed. "
                                        "Install one with 'ollama pull <model>' and refresh models in Settings.", 400)
        if model not in names and f"{model}:latest" not in names:
            raise LLMError("model_not_found", f"Model '{model}' is not installed in Ollama. "
                                              f"Refresh models in Settings and select an installed one.", 400)

    def _payload(self, messages: Messages, model: str, stream: bool, fmt: Any = None,
                 max_tokens: int | None = None) -> dict[str, Any]:
        options = {"temperature": self.cfg.temperature}
        if max_tokens:
            options["num_predict"] = int(max_tokens)
        body = {"model": model, "messages": messages, "stream": stream, "options": options}
        if fmt is not None:
            body["format"] = fmt
        return body

    def _raise_for_status(self, resp: requests.Response) -> None:
        detail = self._error_detail(resp)
        if resp.status_code == 404 and "not found" in detail.lower():
            raise LLMError("model_not_found", f"Ollama: {detail}. Pull the model or select another one.", 400)
        super()._raise_for_status(resp)

    def chat_stream(self, messages: Messages, model: str | None = None, cancel_event: threading.Event | None = None,
                    deadline: float | None = None, max_tokens: int = 800) -> Iterator[str]:
        model = self._require_model(model)
        self._check_model_installed(model)
        resp = self._request("POST", self._url("/api/chat"), stream=True,
                             json=self._payload(messages, model, True, max_tokens=max_tokens),
                             read_timeout=self.cfg.timeout_s)
        try:
            for line in resp.iter_lines(decode_unicode=True):
                self._check_deadline(deadline, cancel_event)
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except ValueError:
                    raise LLMError("malformed_response", "Malformed streaming data from Ollama.") from None
                if chunk.get("error"):
                    raise LLMError("provider_error", "Ollama error: " + self._safe(str(chunk["error"])[:300]))
                text = (chunk.get("message") or {}).get("content") or ""
                if text:
                    yield text
                if chunk.get("done"):
                    break
        except requests.exceptions.ReadTimeout:
            raise LLMError("timeout", f"Ollama stopped responding for more than {self.cfg.timeout_s} seconds.", 504) from None
        except requests.exceptions.RequestException:
            raise LLMError("network_error", "The connection to Ollama was interrupted.") from None
        finally:
            resp.close()

    def complete(self, messages: Messages, model: str | None = None, json_schema: dict[str, Any] | None = None,
                 max_tokens: int = 1200, deadline: float | None = None) -> str:
        model = self._require_model(model)
        self._check_model_installed(model)
        resp = self._request("POST", self._url("/api/chat"),
                             json=self._payload(messages, model, False, fmt=json_schema, max_tokens=max_tokens),
                             read_timeout=self.cfg.timeout_s)
        data = self._json(resp, "Ollama")
        if data.get("error"):
            raise LLMError("provider_error", "Ollama error: " + self._safe(str(data["error"])[:300]))
        content = (data.get("message") or {}).get("content")
        if not isinstance(content, str):
            raise LLMError("malformed_response", "Ollama response did not contain message content.")
        return content


def parse_tags(data: Any) -> list[dict[str, Any]]:
    """Parse /api/tags into a sorted list of model descriptors."""
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        raise LLMError("malformed_response", "Unexpected model list format from Ollama.")
    models = []
    for m in data["models"]:
        if not isinstance(m, dict):
            continue
        name = m.get("name") or m.get("model")
        if not isinstance(name, str) or not name:
            continue
        details = m.get("details") if isinstance(m.get("details"), dict) else {}
        models.append({
            "name": name,
            "size_bytes": m.get("size") if isinstance(m.get("size"), int) else None,
            "parameter_size": details.get("parameter_size"),
            "family": details.get("family"),
            "quantization": details.get("quantization_level"),
            "capabilities": m.get("capabilities") if isinstance(m.get("capabilities"), list) else None,
        })
    models.sort(key=lambda x: x["name"])
    return models
