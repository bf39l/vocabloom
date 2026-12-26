"""Shared HTTP/validation conventions for remote providers (ADR-0001).

Error mapping mirrors the local sidecar provider's taxonomy so the coordinator
degrades identically regardless of backend: transport failures and timeouts are
:class:`ProviderError` subclasses, malformed envelopes are ``ProviderError``,
and schema-validation failures are ``InvalidModelOutputError``. Secrets never
appear in error messages or logs.
"""

from __future__ import annotations

import httpx
from pydantic import BaseModel, ValidationError

from ai_dictionary.domain.errors import (
    InvalidModelOutputError,
    ProviderError,
)


def map_http_error(response: httpx.Response, *, provider: str) -> ProviderError:
    """Map a non-200 response to the honest domain error (no secret leakage)."""
    if response.status_code in (401, 403):
        return ProviderError(
            f"{provider}: authentication failed (HTTP {response.status_code}) — "
            "check the configured API key"
        )
    return ProviderError(f"{provider} returned HTTP {response.status_code}: {response.text[:200]}")


def validate_json[T: BaseModel](content: str, response_model: type[T]) -> T:
    """Validate a JSON string payload; failures become InvalidModelOutputError."""
    try:
        return response_model.model_validate_json(content)
    except ValidationError as exc:
        raise InvalidModelOutputError(
            f"{response_model.__name__} validation failed: {exc}"
        ) from exc


def validate_payload[T: BaseModel](payload: object, response_model: type[T]) -> T:
    """Validate an already-parsed dict payload (Anthropic tool_use input)."""
    try:
        return response_model.model_validate(payload)  # type: ignore[arg-type]
    except ValidationError as exc:
        raise InvalidModelOutputError(
            f"{response_model.__name__} validation failed: {exc}"
        ) from exc
