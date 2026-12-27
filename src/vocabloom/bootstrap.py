"""Composition root: constructs and injects adapters (plan §5).

Milestone M0 wired test/demo doubles only; M1 adds the real lexical repository,
the managed llama-server provider and app-state persistence (history/caches,
plan §12). Retrieval (M2) and release manifests (M3) extend this further.
"""

from __future__ import annotations

from dataclasses import dataclass

from vocabloom.application.audio import PronunciationCoordinator
from vocabloom.application.cache import CacheContext
from vocabloom.application.lookup import LookupCoordinator
from vocabloom.application.prompts import PromptEngine
from vocabloom.application.retrieval import RetrievalPolicy
from vocabloom.application.rewrite import RewriteCoordinator
from vocabloom.application.translation import TranslationCoordinator
from vocabloom.domain.protocols import (
    EvidenceCacheStore,
    EvidenceFetcher,
    LexiconRepository,
    LLMProvider,
)
from vocabloom.infrastructure.runtime.model_management import ModelManagement
from vocabloom.infrastructure.secrets import KeyStore
from vocabloom.infrastructure.storage.app_state import AppStateRepository


@dataclass(frozen=True, slots=True)
class ApplicationServices:
    """Typed service bundle handed to the UI layer.

    ``app_state`` is None in demo/storage-less mode; the UI degrades
    gracefully (history/favourites views stay empty).
    """

    lexicon: LexiconRepository
    coordinator: LookupCoordinator
    translation: TranslationCoordinator
    app_state: AppStateRepository | None = None
    #: §8 retrieval policy (default OFF); the UI toggle mutates it on the worker loop.
    retrieval_policy: RetrievalPolicy | None = None
    #: ADR-0007 pronunciation audio; None in demo/storage-less mode.
    audio: PronunciationCoordinator | None = None
    #: §13 bundle-model management (status/verify/download-repair); None in demo mode.
    model_management: ModelManagement | None = None
    #: ADR-0001 credential store for user-supplied remote provider API keys;
    #: None in demo/storage-less mode (remote config UI degrades honestly).
    keystore: KeyStore | None = None
    #: §11 amendment 2026-12-26: monolingual rewrite/rephrase coordinator.
    rewrite: RewriteCoordinator | None = None


def build_services(
    *,
    lexicon: LexiconRepository,
    provider: LLMProvider | None = None,
    prompts: PromptEngine | None = None,
    app_state: AppStateRepository | None = None,
    cache_context: CacheContext | None = None,
    fetcher: EvidenceFetcher | None = None,
    evidence_cache: EvidenceCacheStore | None = None,
    retrieval_policy: RetrievalPolicy | None = None,
    audio: PronunciationCoordinator | None = None,
    model_management: ModelManagement | None = None,
    keystore: KeyStore | None = None,
) -> ApplicationServices:
    """Construct the application graph.

    ``provider=None`` means dictionary-only mode: lookups never touch a model
    and unknown terms are reported honestly as not found (plan §11).

    ``app_state`` (when provided) wires history recording and the offline
    lookup/translation caches per plan §12; ``cache_context`` supplies the
    model/prompt/schema/dataset components of every cache key. Without a
    cache context, caching is disabled even if storage exists.
    """
    engine = prompts if prompts is not None else PromptEngine()
    coordinator = LookupCoordinator(
        lexicon=lexicon,
        provider=provider,
        prompts=engine,
        history=app_state,
        lookup_cache=app_state,
        cache_context=cache_context,
        fetcher=fetcher,
        evidence_cache=evidence_cache if evidence_cache is not None else app_state,
        retrieval_policy=retrieval_policy,
    )
    translation = TranslationCoordinator(
        provider=provider,
        prompts=engine,
        cache=app_state,
        history=app_state,
        cache_context=cache_context,
    )
    rewrite = RewriteCoordinator(
        provider=provider,
        prompts=engine,
        cache=app_state,
        history=app_state,
        cache_context=cache_context,
    )
    return ApplicationServices(
        lexicon=lexicon,
        coordinator=coordinator,
        translation=translation,
        app_state=app_state,
        retrieval_policy=retrieval_policy,
        audio=audio,
        model_management=model_management,
        keystore=keystore,
        rewrite=rewrite,
    )
