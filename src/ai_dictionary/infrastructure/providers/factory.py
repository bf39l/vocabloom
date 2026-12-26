"""Remote backend resolution for user-supplied providers (ADR-0001).

Pure construction logic shared by the composition root and tests: given the
persisted settings and a stored API key, build the matching ``LLMProvider`` —
or degrade honestly to dictionary-only with an actionable warning when the
configuration is incomplete. Never raises for missing config; never fabricates
a provider.
"""

from __future__ import annotations

from dataclasses import dataclass

from ai_dictionary.domain.protocols import LLMProvider
from ai_dictionary.infrastructure.providers.anthropic import AnthropicProvider
from ai_dictionary.infrastructure.providers.openai_compat import OpenAICompatibleProvider

#: Provider type ids persisted in app settings.
OPENAI_COMPAT = "openai_compat"
ANTHROPIC = "anthropic"

DEFAULT_BASE_URLS: dict[str, str] = {
    OPENAI_COMPAT: "https://api.openai.com/v1",
    ANTHROPIC: "https://api.anthropic.com",
}


@dataclass(frozen=True)
class RemoteProviderConfig:
    """The persisted remote-provider selection (settings keys are strings)."""

    provider_type: str = OPENAI_COMPAT
    base_url: str = ""
    model: str = ""


def api_key_name(provider_type: str) -> str:
    """Credential-store name for a provider type's API key (single source of
    truth shared by the composition root and the worker bridge)."""
    return f"{provider_type}.api_key"


def build_remote_provider(
    config: RemoteProviderConfig, *, api_key: str | None
) -> tuple[LLMProvider | None, str | None]:
    """Build the configured provider; ``(None, warning)`` degrades honestly.

    The API key is used in-memory only (header auth); it never appears in the
    returned warning text or any log line.
    """
    if config.provider_type not in DEFAULT_BASE_URLS:
        return None, f"unknown remote provider type {config.provider_type!r}"
    model = config.model.strip()
    if not model:
        return None, (
            "remote AI selected but no model name is configured — "
            "set one under Settings → AI backend"
        )
    if not api_key:
        return None, (
            "remote AI selected but no API key is stored — add one under Settings → AI backend"
        )
    base_url = config.base_url.strip() or DEFAULT_BASE_URLS[config.provider_type]
    if config.provider_type == ANTHROPIC:
        return AnthropicProvider(api_key=api_key, model=model, base_url=base_url), None
    return OpenAICompatibleProvider(base_url=base_url, api_key=api_key, model=model), None
