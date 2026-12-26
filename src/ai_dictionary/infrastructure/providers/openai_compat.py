"""``LLMProvider`` over any OpenAI-compatible ``/chat/completions`` endpoint.

Covers OpenAI itself plus Ollama, LM Studio, vLLM and self-hosted llama.cpp
servers via base-URL override (ADR-0001). Structured output uses the native
json_schema response format with ``strict=False`` for broad compatibility; the
pydantic validation layer guarantees correctness regardless of what an endpoint
actually enforces — unvalidated payloads are never returned.

Test seam: inject ``client=httpx.AsyncClient(base_url=..., transport=MockTransport(...))``;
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
    validate_json,
)

T = TypeVar("T", bound=BaseModel)


class _MessageEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    content: str | None = None


class _ChoiceEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message: _MessageEnvelope


class _ChatCompletionEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    choices: tuple[_ChoiceEnvelope, ...] = Field(min_length=1)


class OpenAICompatibleProvider:
    """Structured-output client for OpenAI-compatible chat completions APIs."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.1,
        timeout_seconds: float = 60.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._model = model
        self._temperature = temperature
        self._timeout_seconds = timeout_seconds
        # An injected client (tests) carries its own transport and base_url;
        # otherwise build one pinned to the configured endpoint. The API key is
        # a header only — never logged, never in URLs.
        self._client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_seconds,
        )

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "max_tokens": request.max_output_tokens,
            "temperature": self._temperature,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": response_model.__name__,
                    "schema": response_model.model_json_schema(),
                    # strict=False: broad compatibility (Ollama/vLLM/self-hosted);
                    # local validation is the correctness guarantee either way.
                    "strict": False,
                },
            },
        }
        try:
            response = await self._client.post("/chat/completions", json=payload)
        except httpx.TimeoutException as exc:
            raise InferenceTimeoutError(
                f"{self._model}: generation exceeded {self._timeout_seconds}s budget"
            ) from exc
        except httpx.HTTPError as exc:
            raise InferenceUnavailableError(f"provider unreachable: {exc}") from exc

        if response.status_code != 200:
            raise map_http_error(response, provider=self._model)

        try:
            envelope = _ChatCompletionEnvelope.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise ProviderError(f"{self._model}: malformed completion envelope") from exc

        content = envelope.choices[0].message.content
        if not content:
            raise InvalidModelOutputError("provider returned an empty completion content")
        return validate_json(content, response_model)

    async def generate_with_reasoning(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        # Remote reasoning channels vary per server (reasoning_content fields,
        # thinking blocks, …); surfacing them is a backlog item — degrade
        # honestly to None rather than guess at envelope shapes.
        return await self.generate(request, response_model), None

    async def close(self) -> None:
        await self._client.aclose()
