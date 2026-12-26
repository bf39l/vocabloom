"""Remote LLM providers behind the domain ``LLMProvider`` protocol (ADR-0001).

Users may point the app at their own API provider instead of downloading a
local model. Both clients validate every payload against ``response_model``
and raise :class:`InvalidModelOutputError` on mismatch — unvalidated payloads
are never returned, exactly like the local sidecar provider.
"""

from ai_dictionary.infrastructure.providers.anthropic import AnthropicProvider
from ai_dictionary.infrastructure.providers.factory import (
    ANTHROPIC,
    OPENAI_COMPAT,
    RemoteProviderConfig,
    build_remote_provider,
)
from ai_dictionary.infrastructure.providers.openai_compat import OpenAICompatibleProvider

__all__ = [
    "ANTHROPIC",
    "OPENAI_COMPAT",
    "AnthropicProvider",
    "OpenAICompatibleProvider",
    "RemoteProviderConfig",
    "build_remote_provider",
]
