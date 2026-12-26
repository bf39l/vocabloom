"""``LLMProvider`` over the Anthropic Messages API (ADR-0001).

Structured output uses forced tool use: a single ``emit_structured_output``
tool whose ``input_schema`` is the response model's JSON schema, with
``tool_choice`` pinning it. The tool_use block's input dict goes through the
same pydantic validation layer as every other provider — unvalidated payloads
are never returned (protocol contract).

Test seam: inject ``client=httpx.AsyncClient(transport=MockTransport(...))``;
CI never touches a live network.
"""

from __future__ import annotations

from typing import TypeVar

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_dictionary.domain.errors import (
    InferenceTimeoutError,
    InferenceUnavailableError,
    InvalidModelOutputError,
    ProviderError,
)
from ai_dictionary.domain.models import GenerationRequest
from ai_dictionary.infrastructure.providers.common import (
    map_http_error,
    validate_payload,
)

T = TypeVar("T", bound=BaseModel)

#: Pinned Messages API version (header required by the endpoint).
ANTHROPIC_VERSION = "2023-06-01"
_TOOL_NAME = "emit_structured_output"


class _ContentBlock(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: str
    name: str | None = None
    input: dict[str, object] | None = None  # Anthropic's own field name


class _MessagesEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    content: tuple[_ContentBlock, ...] = Field(default_factory=tuple)
    stop_reason: str | None = None


class AnthropicProvider:
    """Structured-output client for the Anthropic Messages API."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str = "https://api.anthropic.com",
        temperature: float = 0.1,
        timeout_seconds: float = 60.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._model = model
        self._temperature = temperature
        self._timeout_seconds = timeout_seconds
        # The API key is a header only — never logged, never in URLs.
        self._client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={
                "x-api-key": api_key,
                "anthropic-version": ANTHROPIC_VERSION,
            },
            timeout=timeout_seconds,
        )

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
        payload = {
            "model": self._model,
            "max_tokens": request.max_output_tokens,
            "system": request.system_prompt,
            "messages": [{"role": "user", "content": request.user_prompt}],
            "temperature": self._temperature,
            "tools": [
                {
                    "name": _TOOL_NAME,
                    "description": "Emit the structured result for this request.",
                    "input_schema": response_model.model_json_schema(),
                }
            ],
            "tool_choice": {"type": "tool", "name": _TOOL_NAME},
        }
        try:
            response = await self._client.post("/v1/messages", json=payload)
        except httpx.TimeoutException as exc:
            raise InferenceTimeoutError(
                f"{self._model}: generation exceeded {self._timeout_seconds}s budget"
            ) from exc
        except httpx.HTTPError as exc:
            raise InferenceUnavailableError(f"provider unreachable: {exc}") from exc

        if response.status_code != 200:
            raise map_http_error(response, provider=self._model)

        try:
            envelope = _MessagesEnvelope.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise ProviderError(f"{self._model}: malformed messages envelope") from exc

        for block in envelope.content:
            if block.type == "tool_use" and block.name == _TOOL_NAME and block.input is not None:
                return validate_payload(block.input, response_model)

        raise InvalidModelOutputError(
            f"{self._model}: model did not emit the structured tool call "
            f"(stop_reason={envelope.stop_reason!r})"
        )

    async def generate_with_reasoning(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        # Anthropic thinking requires an explicit extended-thinking API parameter
        # (budget_tokens) that this client does not send; surfacing reasoning is
        # a backlog item — degrade honestly to None.
        return await self.generate(request, response_model), None

    async def close(self) -> None:
        await self._client.aclose()
