"""Unit tests for the ADR-0001 remote provider factory.

Pure construction logic: complete configs build the right client; incomplete
configs degrade honestly to (None, actionable warning) — never a fabricated
provider, and warnings never leak the API key.
"""

from __future__ import annotations

import pytest

from ai_dictionary.infrastructure.providers.anthropic import AnthropicProvider
from ai_dictionary.infrastructure.providers.factory import (
    ANTHROPIC,
    OPENAI_COMPAT,
    RemoteProviderConfig,
    build_remote_provider,
)
from ai_dictionary.infrastructure.providers.openai_compat import OpenAICompatibleProvider


def test_openai_compat_builds_with_default_base_url() -> None:
    provider, warning = build_remote_provider(
        RemoteProviderConfig(provider_type=OPENAI_COMPAT, model="gpt-4o-mini"),
        api_key="sk-test",
    )
    assert isinstance(provider, OpenAICompatibleProvider)
    assert warning is None


def test_anthropic_builds() -> None:
    provider, warning = build_remote_provider(
        RemoteProviderConfig(provider_type=ANTHROPIC, model="claude-3-5-haiku"),
        api_key="sk-ant-test",
    )
    assert isinstance(provider, AnthropicProvider)
    assert warning is None


def test_custom_base_url_is_respected() -> None:
    provider, _ = build_remote_provider(
        RemoteProviderConfig(
            provider_type=OPENAI_COMPAT,
            base_url="http://localhost:11434/v1",
            model="llama3",
        ),
        api_key="ollama",
    )
    assert isinstance(provider, OpenAICompatibleProvider)


@pytest.mark.parametrize(
    ("config", "key", "warning_fragment"),
    [
        (
            RemoteProviderConfig(provider_type="mystery", model="m"),
            "k",
            "unknown remote provider type",
        ),
        (RemoteProviderConfig(provider_type=OPENAI_COMPAT, model="  "), "k", "no model name"),
        (RemoteProviderConfig(provider_type=ANTHROPIC, model="m"), "", "no API key"),
        (RemoteProviderConfig(provider_type=ANTHROPIC, model="m"), None, "no API key"),
    ],
)
def test_incomplete_config_degrades_honestly(
    config: RemoteProviderConfig, key: str | None, warning_fragment: str
) -> None:
    provider, warning = build_remote_provider(config, api_key=key)
    assert provider is None
    assert warning is not None
    assert warning_fragment in warning


def test_warning_never_leaks_the_api_key() -> None:
    # A key that fails nothing here must still never appear in any message.
    _, warning = build_remote_provider(
        RemoteProviderConfig(provider_type=OPENAI_COMPAT, model=""), api_key="sk-secret-123"
    )
    assert warning is not None
    assert "sk-secret-123" not in warning
