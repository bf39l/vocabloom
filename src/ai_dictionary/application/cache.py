"""Cache-key computation (plan §12).

The cache key includes query normalization, language direction, task, model
ID/revision/quantization, prompt version, schema version and lexical dataset
version. Any component change yields a different key — that is the intended
invalidation mechanism for offline caches (no TTL needed; web-cache TTLs are
an M2 concern).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from ai_dictionary.domain.enums import Language

#: Domain result-schema version — part of every §12 cache key. Bump on any
#: breaking change to LookupResult/TranslationResult shapes so stale cached
#: results invalidate automatically.
DOMAIN_SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class CacheContext:
    """Cache-key components beyond query + direction (plan §12).

    ``model_fingerprint`` identifies the inference artifact (profile id; M3
    release manifests will carry revision/quantization formally).
    ``dataset_version`` tracks the lexical pack so a rebuilt pack invalidates
    cached results automatically.
    """

    model_fingerprint: str
    prompt_version: str
    schema_version: int
    dataset_version: str


def compute_cache_key(
    *,
    task: str,
    query_norm: str,
    context: CacheContext,
    source_language: Language | None = None,
    target_language: Language | None = None,
) -> str:
    """Stable sha256 over the canonical JSON of all §12 key components.

    Direction languages are optional: monolingual tasks (rewrite) omit them
    rather than fabricating a direction. Existing callers pass both and keep
    byte-identical keys, so cached entries remain valid across this change.
    """
    payload: dict[str, object] = {
        "task": task,
        "query_norm": query_norm,
        "model_fingerprint": context.model_fingerprint,
        "prompt_version": context.prompt_version,
        "schema_version": context.schema_version,
        "dataset_version": context.dataset_version,
    }
    if source_language is not None:
        payload["source_language"] = str(source_language)
    if target_language is not None:
        payload["target_language"] = str(target_language)
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
