"""Composition root: constructs and injects adapters (plan §5).

Milestone M0 wires test/demo doubles only; real lexical ingestion (M1), the
managed llama-server provider (M1) and retrieval (M2) replace these later.
"""

from __future__ import annotations

from dataclasses import dataclass

from ai_dictionary.application.lookup import LookupCoordinator
from ai_dictionary.application.prompts import PromptEngine
from ai_dictionary.domain.protocols import LexiconRepository, LLMProvider


@dataclass(frozen=True, slots=True)
class ApplicationServices:
    """Typed service bundle handed to the UI layer."""

    lexicon: LexiconRepository
    coordinator: LookupCoordinator


def build_services(
    *,
    lexicon: LexiconRepository,
    provider: LLMProvider | None = None,
    prompts: PromptEngine | None = None,
) -> ApplicationServices:
    """Construct the application graph.

    ``provider=None`` means dictionary-only mode: lookups never touch a model
    and unknown terms are reported honestly as not found (plan §11).
    """
    coordinator = LookupCoordinator(lexicon=lexicon, provider=provider, prompts=prompts)
    return ApplicationServices(lexicon=lexicon, coordinator=coordinator)
