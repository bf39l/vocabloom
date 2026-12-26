"""Unit tests for the ADR-0001 remote provider clients.

No live network — httpx.MockTransport for both providers (the established CI
pattern from the retrieval suite). Coverage: happy paths through real payload
construction, the validation contract (InvalidModelOutputError on bad/empty
output), and honest error mapping (auth, HTTP status, transport, timeout) that
lets the coordinator degrade identically to the local sidecar backend.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from ai_dictionary.domain.errors import (
    InferenceTimeoutError,
    InferenceUnavailableError,
    InvalidModelOutputError,
    ProviderError,
)
from ai_dictionary.domain.models import GenerationRequest
from ai_dictionary.infrastructure.providers.anthropic import AnthropicProvider
from ai_dictionary.infrastructure.providers.openai_compat import OpenAICompatibleProvider


class _Draft(BaseModel):
    """Minimal structured-output target mirroring the draft-model contract."""

    headword: str
    senses: tuple[str, ...]


_REQUEST = GenerationRequest(
    system_prompt="You are a dictionary assistant.",
    user_prompt='Define "resilient" in Chinese.',
    max_output_tokens=512,
)


def _client(handler: Any, base_url: str = "https://provider.test") -> httpx.AsyncClient:
    # An injected client carries its own base_url — the provider constructor's
    # base_url/api_key are ignored when a client is supplied (test seam).
    return httpx.AsyncClient(base_url=base_url, transport=httpx.MockTransport(handler))


# -- OpenAI-compatible ---------------------------------------------------------------


async def test_openai_compat_happy_path() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps({"headword": "resilient", "senses": ["有弹性的"]})
                        }
                    }
                ]
            },
        )

    provider = OpenAICompatibleProvider(
        base_url="https://provider.test/v1",
        api_key="sk-test",
        model="gpt-4o-mini",
        client=_client(handler, "https://provider.test/v1"),
    )
    result = await provider.generate(_REQUEST, _Draft)

    assert result.headword == "resilient"
    assert captured["url"] == "https://provider.test/v1/chat/completions"
    body = captured["body"]
    assert body["model"] == "gpt-4o-mini"
    assert body["messages"][0]["role"] == "system"
    assert body["response_format"]["type"] == "json_schema"
    assert body["max_tokens"] == 512


async def test_openai_compat_invalid_output_raises_typed_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "{not json"}}]})

    provider = OpenAICompatibleProvider(
        base_url="https://p.test", api_key="k", model="m", client=_client(handler)
    )
    with pytest.raises(InvalidModelOutputError):
        await provider.generate(_REQUEST, _Draft)


async def test_openai_compat_empty_content_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": None}}]})

    provider = OpenAICompatibleProvider(
        base_url="https://p.test", api_key="k", model="m", client=_client(handler)
    )
    with pytest.raises(InvalidModelOutputError, match="empty"):
        await provider.generate(_REQUEST, _Draft)


async def test_openai_compat_auth_failure_is_honest() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "invalid key"}})

    provider = OpenAICompatibleProvider(
        base_url="https://p.test", api_key="k", model="m", client=_client(handler)
    )
    with pytest.raises(ProviderError, match="authentication failed"):
        await provider.generate(_REQUEST, _Draft)


async def test_openai_compat_transport_and_timeout_mapping() -> None:
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    unavailable = OpenAICompatibleProvider(
        base_url="https://p.test", api_key="k", model="m", client=_client(unreachable)
    )
    with pytest.raises(InferenceUnavailableError, match="unreachable"):
        await unavailable.generate(_REQUEST, _Draft)

    timeout = OpenAICompatibleProvider(
        base_url="https://p.test", api_key="k", model="m", client=_client(slow)
    )
    with pytest.raises(InferenceTimeoutError):
        await timeout.generate(_REQUEST, _Draft)


# -- Anthropic ------------------------------------------------------------------------


def _anthropic_response(
    tool_input: dict[str, Any] | None, *, text_only: bool = False
) -> httpx.Response:
    if text_only:
        content = [{"type": "text", "text": "Sure! Here is the definition…"}]
    else:
        content = [
            {
                "type": "tool_use",
                "id": "tu_1",
                "name": "emit_structured_output",
                "input": tool_input,
            }
        ]
    return httpx.Response(200, json={"content": content, "stop_reason": "tool_use"})


async def test_anthropic_happy_path_forced_tool_use() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return _anthropic_response({"headword": "resilient", "senses": ["有弹性的"]})

    provider = AnthropicProvider(
        api_key="sk-ant-test",
        model="claude-3-5-haiku",
        client=_client(handler, "https://api.anthropic.com"),
    )
    result = await provider.generate(_REQUEST, _Draft)

    assert result.senses == ("有弹性的",)
    assert captured["url"] == "https://api.anthropic.com/v1/messages"
    body = captured["body"]
    assert body["system"] == _REQUEST.system_prompt  # Anthropic separates system
    assert body["tool_choice"]["type"] == "tool"
    assert body["tools"][0]["input_schema"]["properties"]["headword"]


async def test_anthropic_text_only_response_is_invalid_output() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _anthropic_response(None, text_only=True)

    provider = AnthropicProvider(api_key="k", model="m", client=_client(handler))
    with pytest.raises(InvalidModelOutputError, match="did not emit"):
        await provider.generate(_REQUEST, _Draft)


async def test_anthropic_wrong_shape_input_raises_typed_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _anthropic_response({"wrong": "shape"})

    provider = AnthropicProvider(api_key="k", model="m", client=_client(handler))
    with pytest.raises(InvalidModelOutputError, match="validation failed"):
        await provider.generate(_REQUEST, _Draft)


async def test_anthropic_auth_and_status_mapping() -> None:
    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"message": "bad key"}})

    def server_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(529, json={"error": {"message": "overloaded"}})

    auth = AnthropicProvider(api_key="k", model="m", client=_client(unauthorized))
    with pytest.raises(ProviderError, match="authentication failed"):
        await auth.generate(_REQUEST, _Draft)

    overloaded = AnthropicProvider(api_key="k", model="m", client=_client(server_error))
    with pytest.raises(ProviderError, match="HTTP 529"):
        await overloaded.generate(_REQUEST, _Draft)
