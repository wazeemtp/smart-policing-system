"""JSON API under /api, split by area. All modules share one blueprint so URLs stay flat.

To add an endpoint: put it in the module for its area (or a new module imported below) and
decorate it with ``@bp.get/post/...``. Raise ValidationError / LLMError and the shared handlers
in ``common`` turn them into ``{"error": {...}}`` responses.
"""
from . import ai, incidents, llm, system  # noqa: F401  (registers the routes on bp)
from .common import bp

__all__ = ["bp"]
