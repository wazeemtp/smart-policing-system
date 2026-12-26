"""OpenAI-compatible Chat Completions adapter (OpenAI, NVIDIA API, other compatible servers).

POST {base_url}/chat/completions with ``Authorization: Bearer <key>``;
GET {base_url}/models for model discovery / connection tests.
"""
from __future__ import annotations

import threading
from typing import Any, Iterator
from urllib.parse import urlparse

import requests

from .base import LLMError, Messages, Provider, ProviderConfig, iter_sse, loads_or_error


class OpenAICompatibleProvider(Provider):
    name = "openai"

    def __init__(self, cfg: ProviderConfig, session: requests.Session | None = None, flavor: str = "openai") -> None:
        super().__init__(cfg, session)
        self.flavor = flavor

    @property
    def label(self) -> str:
        return {"nvidia": "NVIDIA API", "openai": "OpenAI-compatible API"}.get(self.flavor, "OpenAI-compatible API")

    def _headers(self) -> dict[str, str]:
        if not self.cfg.api_key:
            raise LLMError("missing_api_key", f"No API key is configured for {self.label}. Add one in Settings.", 400)
        return {"Authorization": f"Bearer {self.cfg.api_key}", "Content-Type": "application/json",
                "Accept": "application/json"}

    def _url(self, path: str) -> str:
        return self.cfg.base_url.rstrip("/") + path

    def _is_official_openai(self) -> bool:
        return urlparse(self.cfg.base_url).netloc.endswith("api.openai.com")

    def _body(self, messages: Messages, model: str, stream: bool, max_tokens: int,
              json_mode: bool = False) -> dict[str, Any]:
        body = {"model": model, "messages": messages, "stream": stream}
        if self._is_official_openai():
            # Current OpenAI models use max_completion_tokens; some reject custom temperature.
            body["max_completion_tokens"] = int(max_tokens)
        else:
            body["max_tokens"] = int(max_tokens)
            body["temperature"] = self.cfg.temperature
        if json_mode and self._is_official_openai():
            body["response_format"] = {"type": "json_object"}
        return body

    def health(self) -> dict[str, Any]:
        models = self.list_models()
        return {"reachable": True, "models_visible": len(models)}

    def list_models(self) -> list[dict[str, Any]]:
        resp = self._request("GET", self._url("/models"), headers=self._headers(), read_timeout=20)
        data = self._json(resp, self.label)
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise LLMError("malformed_response", f"Unexpected model list format from {self.label}.")
        names = sorted({m.get("id") for m in items if isinstance(m, dict) and isinstance(m.get("id"), str)})
        return [{"name": n} for n in names]

    def chat_stream(self, messages: Messages, model: str | None = None, cancel_event: threading.Event | None = None,
                    deadline: float | None = None, max_tokens: int = 800) -> Iterator[str]:
        model = self._require_model(model)
        resp = self._request("POST", self._url("/chat/completions"), headers=self._headers(), stream=True,
                             json=self._body(messages, model, True, max_tokens))
        try:
            for _event, data in iter_sse(resp, cancel_event, deadline):
                if data.strip() == "[DONE]":
                    break
                chunk = loads_or_error(data, self.label)
                if isinstance(chunk, dict) and chunk.get("error"):
                    err = chunk["error"]
                    msg = err.get("message") if isinstance(err, dict) else str(err)
                    raise LLMError("provider_error", self._safe(f"{self.label} error: {msg}"[:400]))
                choices = chunk.get("choices") if isinstance(chunk, dict) else None
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                text = delta.get("content")
                if isinstance(text, str) and text:
                    yield text
        except requests.exceptions.RequestException:
            raise LLMError("network_error", f"The connection to {self.label} was interrupted.") from None
        finally:
            resp.close()

    def complete(self, messages: Messages, model: str | None = None, json_schema: dict[str, Any] | None = None,
                 max_tokens: int = 1200, deadline: float | None = None) -> str:
        model = self._require_model(model)
        resp = self._request("POST", self._url("/chat/completions"), headers=self._headers(),
                             json=self._body(messages, model, False, max_tokens, json_mode=json_schema is not None))
        data = self._json(resp, self.label)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise LLMError("malformed_response", f"{self.label} response did not contain a message.") from None
        if not isinstance(content, str):
            raise LLMError("malformed_response", f"{self.label} returned empty content.")
        return content
