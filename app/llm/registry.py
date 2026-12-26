"""Build the active provider from settings + secrets."""
from __future__ import annotations

from typing import Any, Mapping

import requests

from ..settings_store import SecretStore
from .anthropic import AnthropicProvider
from .base import Provider, ProviderConfig
from .ollama import OllamaProvider
from .openai_compat import OpenAICompatibleProvider


def provider_config(settings: Mapping[str, Any], secrets: SecretStore, provider: str | None = None) -> ProviderConfig:
    provider = provider or settings["llm.provider"]
    if provider == "ollama":
        url, model, key = settings["ollama.url"], settings["ollama.model"], ""
    else:
        url, model = settings[f"{provider}.base_url"], settings[f"{provider}.model"]
        key = secrets.get(provider)
    return ProviderConfig(provider=provider, base_url=url, model=model, api_key=key,
                          timeout_s=int(settings["ai.timeout_s"]), temperature=float(settings["ai.temperature"]))


def build_provider(cfg: ProviderConfig, session: requests.Session | None = None) -> Provider:
    if cfg.provider == "ollama":
        return OllamaProvider(cfg, session)
    if cfg.provider == "anthropic":
        return AnthropicProvider(cfg, session)
    if cfg.provider in ("openai", "nvidia"):
        return OpenAICompatibleProvider(cfg, session, flavor=cfg.provider)
    raise ValueError(f"unknown provider {cfg.provider}")
