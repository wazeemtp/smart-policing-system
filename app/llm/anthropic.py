"""Anthropic Claude Messages API adapter.

POST {base_url}/v1/messages with headers ``x-api-key`` and
``anthropic-version: 2023-06-01``; streaming uses server-sent events with
``content_block_delta`` / ``text_delta`` events. GET {base_url}/v1/models lists models.
"""
from __future__ import annotations

import threading
from typing import Any, Iterator

import requests

from .base import LLMError, Messages, Provider, iter_sse, loads_or_error

ANTHROPIC_VERSION = "2023-06-01"


class AnthropicProvider(Provider):
    name = "anthropic"

    @property
    def label(self) -> str:
        return "Anthropic Claude"

    def _headers(self) -> dict[str, str]:
        if not self.cfg.api_key:
            raise LLMError("missing_api_key", "No API key is configured for Anthropic Claude. Add one in Settings.", 400)
        return {"x-api-key": self.cfg.api_key, "anthropic-version": ANTHROPIC_VERSION,
                "content-type": "application/json", "accept": "application/json"}

    def _url(self, path: str) -> str:
        base = self.cfg.base_url.rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        return base + path

    @staticmethod
    def _split_system(messages: Messages) -> tuple[str, Messages]:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        rest = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] in ("user", "assistant")]
        return system, rest

    def _body(self, messages: Messages, model: str, stream: bool, max_tokens: int) -> dict[str, Any]:
        system, rest = self._split_system(messages)
        # No sampling parameters: current Claude models reject non-default temperature/top_p.
        body = {"model": model, "max_tokens": int(max_tokens), "messages": rest, "stream": stream}
        if system:
            body["system"] = system
        return body

    def health(self) -> dict[str, Any]:
        models = self.list_models()
        return {"reachable": True, "models_visible": len(models)}

    def list_models(self) -> list[dict[str, Any]]:
        resp = self._request("GET", self._url("/v1/models"), headers=self._headers(),
                             params={"limit": 100}, read_timeout=20)
        data = self._json(resp, self.label)
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise LLMError("malformed_response", "Unexpected model list format from Anthropic.")
        return [{"name": m["id"], "display_name": m.get("display_name")}
                for m in items if isinstance(m, dict) and isinstance(m.get("id"), str)]

    def chat_stream(self, messages: Messages, model: str | None = None, cancel_event: threading.Event | None = None,
                    deadline: float | None = None, max_tokens: int = 800) -> Iterator[str]:
        model = self._require_model(model)
        resp = self._request("POST", self._url("/v1/messages"), headers=self._headers(), stream=True,
                             json=self._body(messages, model, True, max_tokens))
        try:
            for event, data in iter_sse(resp, cancel_event, deadline):
                payload = loads_or_error(data, self.label)
                etype = payload.get("type") if isinstance(payload, dict) else None
                if etype == "error" or event == "error":
                    err = payload.get("error") or {}
                    raise LLMError("provider_error", self._safe(
                        f"Anthropic error: {err.get('type', '')} {err.get('message', '')}".strip()[:400]))
                if etype == "content_block_delta":
                    delta = payload.get("delta") or {}
                    if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                        yield delta["text"]
                elif etype == "message_delta" and (payload.get("delta") or {}).get("stop_reason") == "refusal":
                    raise LLMError("refused", "The model declined to continue this request.")
                elif etype == "message_stop":
                    break
        except requests.exceptions.RequestException:
            raise LLMError("network_error", "The connection to Anthropic was interrupted.") from None
        finally:
            resp.close()

    def complete(self, messages: Messages, model: str | None = None, json_schema: dict[str, Any] | None = None,
                 max_tokens: int = 1200, deadline: float | None = None) -> str:
        model = self._require_model(model)
        resp = self._request("POST", self._url("/v1/messages"), headers=self._headers(),
                             json=self._body(messages, model, False, max_tokens))
        data = self._json(resp, self.label)
        blocks = data.get("content") if isinstance(data, dict) else None
        if not isinstance(blocks, list):
            raise LLMError("malformed_response", "Anthropic response did not contain content blocks.")
        text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        if data.get("stop_reason") == "refusal" and not text:
            raise LLMError("refused", "The model declined to process this request.")
        return text
