"""Typed LLM provider over a running llama-server (OpenAI-compatible API).

M0 benchmark scope: a minimal HTTP client with schema-constrained generation.
Process lifecycle management (download, health state machine, idle unload) is
milestone M3 — this module only talks to an already-running server URL and
never spawns processes itself.

Untrusted network JSON enters through the narrow envelope DTOs below and is
validated before use (plan §6); model content is validated against the caller's
response model, with failures raised as :class:`InvalidModelOutputError` —
invalid output is never silently accepted (plan §9).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeVar

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_dictionary.domain.errors import (
    InferenceTimeoutError,
    InferenceUnavailableError,
    InvalidModelOutputError,
    ProviderError,
)
from ai_dictionary.domain.models import GenerationRequest

T = TypeVar("T", bound=BaseModel)

#: Structured-output modes (plan §9): prefer schema-constrained JSON where the
#: pinned runtime supports it; ``json_object`` is the explicit compatibility path.
StructuredMode = Literal["json_schema", "json_object"]


# -- narrow envelope DTOs for the untrusted server response ------------------


class _MessageEnvelope(BaseModel):
    # extra="ignore": servers legitimately add fields (finish_reason, usage…).
    model_config = ConfigDict(extra="ignore")

    content: str | None = None
    #: Qwen3-style deliberation text, surfaced separately when thinking is on.
    reasoning_content: str | None = None


class _ChoiceEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message: _MessageEnvelope


class _UsageEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class _SSEDelta(BaseModel):
    model_config = ConfigDict(extra="ignore")

    reasoning_content: str | None = None
    content: str | None = None


class _SSEChoice(BaseModel):
    model_config = ConfigDict(extra="ignore")

    delta: _SSEDelta | None = None


class _SSEChunk(BaseModel):
    """Typed SSE chunk envelope — same strictness discipline as the
    non-streamed completion envelope (servers may add fields; malformed
    shapes fail loudly instead of leaking untyped data into generation)."""

    model_config = ConfigDict(extra="ignore")

    choices: tuple[_SSEChoice, ...] = ()


class _CompletionEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")

    choices: tuple[_ChoiceEnvelope, ...] = Field(min_length=1)
    usage: _UsageEnvelope | None = None


@dataclass(frozen=True, slots=True)
class GenerationUsage:
    """Token accounting reported by the server, when available.

    Telemetry for benchmarking/observability (plan §4 completion-speed metric);
    not part of the domain LLMProvider protocol.
    """

    prompt_tokens: int | None = None
    completion_tokens: int | None = None


# -- provider ------------------------------------------------------------------


class LlamaServerProvider:
    """``LLMProvider`` implementation for a pinned llama-server instance.

    Parameters:
        base_url: TCP server root, e.g. ``http://127.0.0.1:<port>`` (loopback
            only). Mutually exclusive with ``uds_path``.
        uds_path: UNIX domain socket path — the managed runtime's default
            transport (plan §10): no TCP port is bound anywhere. httpx routes
            every request through the socket transport; ``base_url`` becomes a
            placeholder host that never reaches the network.
        api_key: optional bearer token when the server requires one.
        temperature: low by default for factual lookup (plan §4); tune per model.
        timeout_seconds: wall-clock budget for a single generation request.
        structured_mode: ``json_schema`` (preferred) or ``json_object`` fallback.
        chat_template_kwargs: e.g. ``{"enable_thinking": False}`` for hybrid
            thinking models used in non-thinking mode (plan §4).
    """

    def __init__(
        self,
        *,
        base_url: str | None = None,
        uds_path: str | Path | None = None,
        api_key: str | None = None,
        temperature: float = 0.1,
        timeout_seconds: float = 60.0,
        structured_mode: StructuredMode = "json_schema",
        chat_template_kwargs: dict[str, bool] | None = None,
    ) -> None:
        if (base_url is None) == (uds_path is None):
            raise ValueError("exactly one of base_url / uds_path is required")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        transport = httpx.AsyncHTTPTransport(uds=str(uds_path)) if uds_path is not None else None
        self._client = httpx.AsyncClient(
            base_url=base_url or "http://llama-server.uds",
            transport=transport,
            headers=headers,
            timeout=timeout_seconds,
        )
        self._temperature = temperature
        self._structured_mode = structured_mode
        self._chat_template_kwargs = chat_template_kwargs

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
        """Generate one validated structured response; raise on any failure."""
        draft, _usage, _reasoning = await self._generate_full(request, response_model)
        return draft

    async def generate_detailed(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, GenerationUsage]:
        """Like :meth:`generate`, but also returns server token accounting."""
        draft, usage, _reasoning = await self._generate_full(request, response_model)
        return draft, usage

    async def generate_with_reasoning(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        """Like :meth:`generate`, but also returns the server's reasoning text.

        When the request carries an ``on_reasoning_delta`` hook (plan §11
        amendment 2026-12-27d), generation streams over SSE and invokes it per
        reasoning delta so callers can show a live thinking section; the final
        draft is validated exactly like the non-streamed path.
        """
        if request.on_reasoning_delta is not None:
            return await self._generate_streamed(request, response_model)
        draft, _usage, reasoning = await self._generate_full(request, response_model)
        return draft, reasoning

    async def _generate_streamed(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        """SSE streaming path: deltas feed the hook; content is joined and validated."""
        payload: dict[str, object] = {
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "max_tokens": request.max_output_tokens,
            "temperature": self._temperature,
            "response_format": self._response_format(response_model),
            "stream": True,
        }
        if self._chat_template_kwargs:
            payload["chat_template_kwargs"] = dict(self._chat_template_kwargs)
        if request.enable_thinking is not None:
            merged = dict(self._chat_template_kwargs or {})
            merged["enable_thinking"] = request.enable_thinking
            payload["chat_template_kwargs"] = merged

        on_delta = request.on_reasoning_delta
        if on_delta is None:  # pragma: no cover — generate_with_reasoning guards this
            raise ProviderError("streamed generation requires a reasoning hook")

        reasoning_parts: list[str] = []
        content_parts: list[str] = []
        try:
            async with self._client.stream(
                "POST", "/v1/chat/completions", json=payload
            ) as response:
                if response.status_code != 200:
                    body = (await response.aread()).decode("utf-8", "replace")[:200]
                    raise ProviderError(
                        f"llama-server returned HTTP {response.status_code}: {body}"
                    )
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[len("data:") :].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = _SSEChunk.model_validate(json.loads(data))
                    except (ValueError, ValidationError) as exc:
                        raise ProviderError("malformed SSE chunk from llama-server") from exc
                    delta = chunk.choices[0].delta if chunk.choices else None
                    reasoning_delta = delta.reasoning_content if delta else None
                    content_delta = delta.content if delta else None
                    if reasoning_delta:
                        reasoning_parts.append(reasoning_delta)
                        on_delta(reasoning_delta)
                    if content_delta:
                        content_parts.append(content_delta)
        except httpx.TimeoutException as exc:
            raise InferenceTimeoutError(
                f"generation exceeded {self._client.timeout} budget"
            ) from exc
        except httpx.HTTPError as exc:
            raise InferenceUnavailableError(f"llama-server unreachable: {exc}") from exc

        content = "".join(content_parts)
        if not content:
            raise InvalidModelOutputError("server returned an empty completion content")
        try:
            draft = response_model.model_validate_json(content)
        except ValidationError as exc:
            raise InvalidModelOutputError(
                f"{response_model.__name__} validation failed: {exc}"
            ) from exc
        reasoning = "".join(reasoning_parts) or None
        return draft, reasoning

    async def _generate_full(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, GenerationUsage, str | None]:
        """Shared implementation: payload → post → envelope → validated draft."""
        payload: dict[str, object] = {
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            "max_tokens": request.max_output_tokens,
            "temperature": self._temperature,
            "response_format": self._response_format(response_model),
        }
        if self._chat_template_kwargs:
            payload["chat_template_kwargs"] = dict(self._chat_template_kwargs)
        if request.enable_thinking is not None:
            # Per-request override (plan §11 amendment 2026-12-27): rewrite
            # thinks; lookups/translation keep the server-level default.
            merged = dict(self._chat_template_kwargs or {})
            merged["enable_thinking"] = request.enable_thinking
            payload["chat_template_kwargs"] = merged

        try:
            response = await self._client.post("/v1/chat/completions", json=payload)
        except httpx.TimeoutException as exc:
            raise InferenceTimeoutError(
                f"generation exceeded {self._client.timeout} budget"
            ) from exc
        except httpx.HTTPError as exc:
            raise InferenceUnavailableError(f"llama-server unreachable: {exc}") from exc

        if response.status_code != 200:
            raise ProviderError(
                f"llama-server returned HTTP {response.status_code}: {response.text[:200]}"
            )

        try:
            envelope = _CompletionEnvelope.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise ProviderError("malformed completion envelope from llama-server") from exc

        content = envelope.choices[0].message.content
        if content is None:
            raise InvalidModelOutputError("server returned an empty completion content")

        try:
            draft = response_model.model_validate_json(content)
        except ValidationError as exc:
            raise InvalidModelOutputError(
                f"{response_model.__name__} validation failed: {exc}"
            ) from exc

        usage_envelope = envelope.usage
        usage = (
            GenerationUsage(
                prompt_tokens=usage_envelope.prompt_tokens,
                completion_tokens=usage_envelope.completion_tokens,
            )
            if usage_envelope is not None
            else GenerationUsage()
        )
        return draft, usage, envelope.choices[0].message.reasoning_content

    async def close(self) -> None:
        await self._client.aclose()

    # -- internals -------------------------------------------------------------

    def _response_format(self, response_model: type[BaseModel]) -> dict[str, object]:
        if self._structured_mode == "json_object":
            return {"type": "json_object"}
        return {
            "type": "json_schema",
            "json_schema": {
                "name": response_model.__name__,
                "schema": response_model.model_json_schema(),
                "strict": True,
            },
        }
