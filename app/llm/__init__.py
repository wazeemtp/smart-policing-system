"""LLM provider adapters (local Ollama and optional cloud providers)."""
from .base import LLMError, ProviderConfig
from .registry import build_provider

__all__ = ["LLMError", "ProviderConfig", "build_provider"]
