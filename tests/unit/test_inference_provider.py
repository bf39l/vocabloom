"""LlamaServerProvider tests: request shape, validation boundary, error mapping."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from ai_dictionary.domain.errors import (
    InferenceTimeoutError,
    InferenceUnavailableError,
    InvalidModelOutputError,
    ProviderError,
)
from ai_dictionary.domain.models import GenerationRequest, ModelLookupDraft
from ai_dictionary.infrastructure.inference.provider import LlamaServerProvider

BASE_URL = "http://testserver"
ENDPOINT = f"{BASE_URL}/v1/chat/completions"


def _request() -> GenerationRequest:
    return GenerationRequest(system_prompt="sys", user_prompt="usr", max_output_tokens=256)


def _envelope(content: str) -> dict[str, object]:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


VALID_CONTENT = json.dumps(
    {
        "headword": "resilient",
        "senses": [
            {
                "part_of_speech": "adjective",
                "definition_en": "able to recover quickly",
                "meaning_zh": ["有韧性的"],
                "usage_note": None,
            }
        ],
        "examples": [],
    }
)


class TestGenerateHappyPath:
    @respx.mock
    async def test_returns_validated_model_and_sends_schema_request(self) -> None:
        route = respx.post(ENDPOINT).mock(
            return_value=httpx.Response(200, json=_envelope(VALID_CONTENT))
        )
        provider = LlamaServerProvider(base_url=BASE_URL)
        try:
            draft = await provider.generate(_request(), ModelLookupDraft)
        finally:
            await provider.close()

        assert draft.headword == "resilient"
        assert draft.senses[0].meaning_zh == ("有韧性的",)

        sent = json.loads(route.calls[0].request.content)  # type: ignore[arg-type]
        assert sent["max_tokens"] == 256
        assert abs(float(sent["temperature"]) - 0.1) < 1e-9
        assert sent["response_format"]["type"] == "json_schema"
        schema = sent["response_format"]["json_schema"]["schema"]
        assert schema["properties"]["senses"]  # model JSON schema embedded
        assert [m["role"] for m in sent["messages"]] == ["system", "user"]

    @respx.mock
    async def test_json_object_mode_and_template_kwargs(self) -> None:
        route = respx.post(ENDPOINT).mock(
            return_value=httpx.Response(200, json=_envelope(VALID_CONTENT))
        )
        provider = LlamaServerProvider(
            base_url=BASE_URL,
            structured_mode="json_object",
            chat_template_kwargs={"enable_thinking": False},
        )
        try:
            await provider.generate(_request(), ModelLookupDraft)
        finally:
            await provider.close()

        sent = json.loads(route.calls[0].request.content)  # type: ignore[arg-type]
        assert sent["response_format"] == {"type": "json_object"}
        assert sent["chat_template_kwargs"] == {"enable_thinking": False}

    @respx.mock
    async def test_generate_with_reasoning_returns_separate_channel(self) -> None:
        # Plan §11 amendment 2026-12-27: thinking runs surface deliberation in
        # reasoning_content; the provider must pass it through alongside the draft.
        body = {
            "choices": [
                {"message": {"content": VALID_CONTENT, "reasoning_content": "Deliberating…"}}
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20},
        }
        respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=body))
        provider = LlamaServerProvider(base_url=BASE_URL)
        try:
            draft, reasoning = await provider.generate_with_reasoning(_request(), ModelLookupDraft)
        finally:
            await provider.close()

        assert draft.headword == "resilient"
        assert reasoning == "Deliberating…"

    @respx.mock
    async def test_streamed_generation_feeds_reasoning_hook(self) -> None:
        # Plan §11 amendment 2026-12-27d: SSE deltas reach the hook live and
        # the joined content validates exactly like the non-streamed path.
        import json as _json

        async def sse_body():
            chunks = [
                {"choices": [{"delta": {"reasoning_content": "Let me "}}]},
                {"choices": [{"delta": {"reasoning_content": "think…"}}]},
                {"choices": [{"delta": {"content": VALID_CONTENT}}]},
            ]
            for chunk in chunks:
                yield f"data: {_json.dumps(chunk)}\n\n".encode()
            yield b"data: [DONE]\n\n"

        respx.post(ENDPOINT).mock(return_value=httpx.Response(200, content=sse_body()))
        provider = LlamaServerProvider(base_url=BASE_URL)
        deltas: list[str] = []
        try:
            request = _request().model_copy(update={"on_reasoning_delta": deltas.append})
            draft, reasoning = await provider.generate_with_reasoning(request, ModelLookupDraft)
        finally:
            await provider.close()

        assert draft.headword == "resilient"
        assert reasoning == "Let me think…"
        assert deltas == ["Let me ", "think…"]  # live hook, in order

    @respx.mock
    async def test_per_request_thinking_override(self) -> None:
        # Plan §11 amendment 2026-12-27: rewrite requests think; the server-level
        # default still applies when a request carries no override.
        route = respx.post(ENDPOINT).mock(
            return_value=httpx.Response(200, json=_envelope(VALID_CONTENT))
        )
        provider = LlamaServerProvider(
            base_url=BASE_URL, chat_template_kwargs={"enable_thinking": False}
        )
        try:
            await provider.generate(_request(), ModelLookupDraft)
            thinking_request = _request().model_copy(update={"enable_thinking": True})
            await provider.generate(thinking_request, ModelLookupDraft)
        finally:
            await provider.close()

        first = json.loads(route.calls[0].request.content)  # type: ignore[arg-type]
        second = json.loads(route.calls[1].request.content)  # type: ignore[arg-type]
        assert first["chat_template_kwargs"] == {"enable_thinking": False}
        assert second["chat_template_kwargs"] == {"enable_thinking": True}


class TestValidationBoundary:
    @respx.mock
    async def test_invalid_content_raises_invalid_model_output(self) -> None:
        # headword must be a string under strict validation; an int fails.
        bad = json.dumps({"headword": 123, "senses": [], "examples": []})
        respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=_envelope(bad)))
        provider = LlamaServerProvider(base_url=BASE_URL)
        try:
            with pytest.raises(InvalidModelOutputError):
                await provider.generate(_request(), ModelLookupDraft)
        finally:
            await provider.close()

    @respx.mock
    async def test_non_json_content_raises_invalid_model_output(self) -> None:
        respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=_envelope("I don't know.")))
        provider = LlamaServerProvider(base_url=BASE_URL)
        try:
            with pytest.raises(InvalidModelOutputError):
                await provider.generate(_request(), ModelLookupDraft)
        finally:
            await provider.close()

    @respx.mock
    async def test_malformed_envelope_raises_provider_error(self) -> None:
        respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json={}))
        provider = LlamaServerProvider(base_url=BASE_URL)
        try:
            with pytest.raises(ProviderError):
                await provider.generate(_request(), ModelLookupDraft)
        finally:
            await provider.close()

    @respx.mock
    async def test_empty_content_raises_invalid_model_output(self) -> None:
        respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=_envelope("")))
        # Empty content fails JSON validation inside the provider boundary and
        # must surface as a typed error, never a crash or silent acceptance.
        provider = LlamaServerProvider(base_url=BASE_URL)
        try:
            with pytest.raises(InvalidModelOutputError):
                await provider.generate(_request(), ModelLookupDraft)
        finally:
            await provider.close()


class TestUsageTelemetry:
    @respx.mock
    async def test_generate_detailed_returns_usage_when_present(self) -> None:
        envelope = _envelope(VALID_CONTENT)
        envelope["usage"] = {"prompt_tokens": 120, "completion_tokens": 45}
        respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=envelope))
        provider = LlamaServerProvider(base_url=BASE_URL)
        try:
            draft, usage = await provider.generate_detailed(_request(), ModelLookupDraft)
        finally:
            await provider.close()

        assert draft.headword == "resilient"
        assert usage.prompt_tokens == 120
        assert usage.completion_tokens == 45

    @respx.mock
    async def test_generate_detailed_usage_defaults_when_absent(self) -> None:
        respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=_envelope(VALID_CONTENT)))
        provider = LlamaServerProvider(base_url=BASE_URL)
        try:
            _, usage = await provider.generate_detailed(_request(), ModelLookupDraft)
        finally:
            await provider.close()

        assert usage.prompt_tokens is None
        assert usage.completion_tokens is None


class TestOperationalErrors:
    @respx.mock
    async def test_http_error_maps_to_provider_error(self) -> None:
        respx.post(ENDPOINT).mock(return_value=httpx.Response(503, text="loading model"))
        provider = LlamaServerProvider(base_url=BASE_URL)
        try:
            with pytest.raises(ProviderError):
                await provider.generate(_request(), ModelLookupDraft)
        finally:
            await provider.close()

    @respx.mock
    async def test_connection_error_maps_to_unavailable(self) -> None:
        respx.post(ENDPOINT).mock(side_effect=httpx.ConnectError("refused"))
        provider = LlamaServerProvider(base_url=BASE_URL)
        try:
            with pytest.raises(InferenceUnavailableError):
                await provider.generate(_request(), ModelLookupDraft)
        finally:
            await provider.close()

    @respx.mock
    async def test_timeout_maps_to_inference_timeout(self) -> None:
        respx.post(ENDPOINT).mock(side_effect=httpx.ReadTimeout("too slow"))
        provider = LlamaServerProvider(base_url=BASE_URL, timeout_seconds=1.0)
        try:
            with pytest.raises(InferenceTimeoutError):
                await provider.generate(_request(), ModelLookupDraft)
        finally:
            await provider.close()
