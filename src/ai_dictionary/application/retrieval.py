"""Retrieval policy and evidence-cache keys (plan §8 trigger/budget rules).

Policy defaults encode the privacy posture: online retrieval is DISABLED by
default — explicit opt-in only (§8/§11). TTLs follow §12: positive evidence is
cached conservatively; negative entries use a short TTL rather than permanently
suppressing new words. The wall-clock budget bounds retrieval alone (§8 initial
value, tunable); the coordinator enforces it with ``asyncio.wait_for`` so
cancellation and stale-result rules keep working through the worker bridge.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from ai_dictionary.domain.enums import Language


@dataclass(slots=True)
class RetrievalPolicy:
    """Mutable retrieval policy; toggled on the worker loop only (bridge rule)."""

    enabled: bool = False  # §8 default OFF — explicit opt-in required
    #: Positive-evidence TTL. CC BY-SA permits caching with attribution; seven
    #: days is a conservative choice pending source-terms review.
    positive_ttl_seconds: float = 7 * 24 * 3600
    #: Negative entries use a short TTL rather than permanently suppressing
    #: new words (§12).
    negative_ttl_seconds: float = 24 * 3600
    #: Wall-clock budget for retrieval alone (§8 initial value, tune later).
    wall_clock_budget_seconds: float = 15.0


def compute_evidence_cache_key(source_id: str, language: Language, term_norm: str) -> str:
    """Stable key over source + language + normalised term.

    Source-agnostic by design so future registered sources (§8: a second
    licensed source only after testing) slot in without key-scheme changes.
    """
    canonical = f"{source_id}\0{language!s}\0{term_norm}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
