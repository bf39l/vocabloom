"""``LLMProvider`` over the managed sidecar lifecycle (plan §8/§10).

Bridges the application's provider protocol to a :class:`ServerManager`:
every generation ensures the server is up (starting it on demand), tracks
idle usage, and rebuilds its HTTP client when the per-launch API key rotates
after an idle unload + restart. Failures surface as domain errors so the
coordinator degrades honestly to dictionary-only results (plan §11).
"""

from __future__ import annotations

from typing import TypeVar

from pydantic import BaseModel

from ai_dictionary.domain.models import GenerationRequest
from ai_dictionary.infrastructure.inference.provider import (
    LlamaServerProvider,
    StructuredMode,
)
from ai_dictionary.infrastructure.runtime.server_manager import ServerManager

T = TypeVar("T", bound=BaseModel)


class ManagedProvider:
    """Lazy, lifecycle-aware provider wrapping :class:`LlamaServerProvider`."""

    def __init__(
        self,
        manager: ServerManager,
        *,
        temperature: float = 0.1,
        timeout_seconds: float = 60.0,
        structured_mode: StructuredMode = "json_schema",
        chat_template_kwargs: dict[str, bool] | None = None,
    ) -> None:
        self._manager = manager
        self._temperature = temperature
        self._timeout_seconds = timeout_seconds
        # Explicit annotation: pyright otherwise widens the Literal to str.
        self._structured_mode: StructuredMode = structured_mode
        self._chat_template_kwargs = chat_template_kwargs
        self._inner: LlamaServerProvider | None = None
        self._inner_key: str | None = None

    async def _client(self) -> LlamaServerProvider:
        await self._manager.ensure_running()
        key = self._manager.api_key
        if self._inner is None or self._inner_key != key:
            # Key rotates on every launch (idle unload + restart); the old
            # client would authenticate with a dead credential.
            if self._inner is not None:
                await self._inner.close()
            self._inner = LlamaServerProvider(
                uds_path=self._manager.socket_path,
                api_key=key,
                temperature=self._temperature,
                timeout_seconds=self._timeout_seconds,
                structured_mode=self._structured_mode,
                chat_template_kwargs=self._chat_template_kwargs,
            )
            self._inner_key = key
        return self._inner

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
        client = await self._client()
        return await client.generate(request, response_model)

    async def generate_with_reasoning(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        client = await self._client()
        return await client.generate_with_reasoning(request, response_model)

    async def close(self) -> None:
        """Close the HTTP client only — server lifecycle is app-owned."""
        if self._inner is not None:
            await self._inner.close()
            self._inner = None
            self._inner_key = None
