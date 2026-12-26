"""§14 hybrid comparison benchmark — what does retrieval actually add?

Measures the three lookup modes on the bilingual seed cases (sentence-translation
cases excluded: they exercise the translation view, measured separately in M3):

  A. dictionary_only — verified lexical pack alone (no model, no network).
     The floor every user gets instantly, online or not.
  B. model_only      — lexicon miss → local bundle-model generation over the
     shipping UDS sidecar stack (ServerManager + ManagedProvider). No network.
  C. grounded_hybrid — lexicon miss → opt-in Wiktionary retrieval under the §8
     budget → AI synthesis from delimited untrusted evidence, with attribution.

Measurement discipline:
- Cold path by design: no history/lookup/evidence caches are wired, so every
  miss exercises the real pipeline (cache replay would flatter latency).
- The sidecar is pre-warmed once; its load time is recorded separately and kept
  out of per-case latencies.
- WiktionaryFetcher's built-in ≥1 s throttle applies to live calls; failures are
  recorded honestly, never retried by the harness beyond the fetcher's own bounds.
- Honesty gates (reported, not hidden): negative-control cases must yield no
  senses in any mode; headword/query mismatches (§7 silent substitution) are
  flagged per case.

Results are written as JSON under ``docs/evaluation-results/`` and must be
committed alongside the documentation section they support.

Usage:
    uv run python -m scripts.evaluate_hybrid          # real model + live Wiktionary
"""

from __future__ import annotations

import asyncio
import json
import platform
import statistics
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ai_dictionary.application.lookup import LookupCoordinator
from ai_dictionary.application.retrieval import RetrievalPolicy
from ai_dictionary.domain.enums import Language, LookupStatus
from ai_dictionary.domain.models import (
    EvidenceRecord,
    FetchDictionaryEvidenceRequest,
)
from ai_dictionary.infrastructure.lexicon.repository import SqliteLexiconRepository
from ai_dictionary.infrastructure.retrieval.wiktionary import WiktionaryFetcher
from ai_dictionary.infrastructure.runtime.managed_provider import ManagedProvider
from ai_dictionary.infrastructure.runtime.manifest import bundle_profile, verify
from ai_dictionary.infrastructure.runtime.server_manager import (
    ServerManager,
    ServerProfile,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = REPO_ROOT / "docs" / "evaluation-results"
SEED_CASES = REPO_ROOT / "tests" / "evaluation" / "cases_seed.jsonl"

#: Translation-view cases are a separate concern (M3 translation benchmark).
EXCLUDED_CATEGORIES = {"sentence_translation"}

_LANGUAGES = {
    "en": Language.EN,
    "zh-Hans": Language.ZH_HANS,
    "zh-Hant": Language.ZH_HANT,
}


@dataclass
class CaseResult:
    case_id: str
    query: str
    category: str
    mode: str
    status: str
    latency_ms: float
    headword: str
    senses_count: int
    origin_kinds: list[str]
    caveat_present: bool
    # Required (no default_factory): this pyright build infers list[Unknown]
    # from a bare `list` factory despite the annotation — verified by repro.
    evidence: list[dict[str, Any]]
    #: §7 flag: model/retrieval answered for a different string than asked.
    substitution_flag: bool = False


class _RecordingFetcher:
    """Delegates to the real fetcher; records per-call evidence for the report."""

    def __init__(self, inner: WiktionaryFetcher) -> None:
        self._inner = inner
        self.calls: list[tuple[str, tuple[EvidenceRecord, ...]]] = []

    @property
    def source_id(self) -> str:
        # The coordinator reads this for evidence cache keys (§12).
        return self._inner.source_id

    async def fetch(self, request: FetchDictionaryEvidenceRequest) -> tuple[EvidenceRecord, ...]:
        records = await self._inner.fetch(request)
        self.calls.append((request.term, records))
        return records


def _load_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for line in SEED_CASES.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        case = json.loads(line)
        if case.get("category") in EXCLUDED_CATEGORIES:
            continue
        cases.append(case)
    return cases


def _normalize(query: str, headword: str) -> bool:
    """True when the answered headword differs from the query beyond folding."""
    return headword.casefold() != query.strip().casefold()


async def _run_case(coordinator: LookupCoordinator, case: dict[str, Any], mode: str) -> CaseResult:
    started = time.perf_counter()
    result = await coordinator.lookup(
        case["query"],
        source_language=_LANGUAGES[case["source_language"]],
        target_language=_LANGUAGES[case["target_language"]],
    )
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return CaseResult(
        case_id=case["case_id"],
        query=case["query"],
        category=case.get("category", "?"),
        mode=mode,
        status=result.status.value,
        latency_ms=round(elapsed_ms, 1),
        headword=result.headword,
        senses_count=len(result.senses),
        origin_kinds=sorted({origin.kind.value for origin in result.origins}),
        caveat_present=result.caveat is not None,
        substitution_flag=_normalize(case["query"], result.headword),
        evidence=[],  # mode C fills this from the recording fetcher
    )


def _latency_summary(results: list[CaseResult]) -> dict[str, float]:
    values = sorted(r.latency_ms for r in results)
    if not values:
        return {}
    return {
        "min": round(values[0], 1),
        "median": round(statistics.median(values), 1),
        "max": round(values[-1], 1),
        "n": len(values),
    }


async def _run_async() -> int:
    cases = _load_cases()
    print(f"[hybrid] {len(cases)} lookup cases (sentence_translation excluded)", flush=True)

    # -- preflight: shipping artifacts must verify before any measurement -----
    profile_manifest = bundle_profile()
    binary = REPO_ROOT / "tools" / "llama-b13698" / "llama-server"
    model_path = REPO_ROOT / "models" / profile_manifest.profile_id / profile_manifest.filename
    if not verify(profile_manifest, model_path):
        raise SystemExit("bundle model failed verification — run scripts.download_models")
    if not binary.is_file():
        raise SystemExit(f"llama-server binary missing: {binary}")

    lexicon = SqliteLexiconRepository(REPO_ROOT / "data" / "lexicon.sqlite")

    # -- Mode A: dictionary only (the offline floor) ---------------------------
    dict_coordinator = LookupCoordinator(lexicon=lexicon)
    mode_a: list[CaseResult] = []
    for case in cases:
        mode_a.append(await _run_case(dict_coordinator, case, "dictionary_only"))
    hits = [r for r in mode_a if r.status != LookupStatus.NOT_FOUND.value]
    misses = [
        c for c, r in zip(cases, mode_a, strict=True) if r.status == LookupStatus.NOT_FOUND.value
    ]
    print(
        f"[hybrid] A dictionary_only: {len(hits)}/{len(cases)} lexicon hits; "
        f"{len(misses)} misses go to model/retrieval",
        flush=True,
    )

    # -- Modes B & C: shipping sidecar stack ------------------------------------
    manager = ServerManager(
        ServerProfile(
            profile_id=profile_manifest.profile_id,
            binary_path=binary,
            model_path=model_path,
        ),
        socket_path=REPO_ROOT / "data" / f"bench-{profile_manifest.profile_id}.sock",
    )
    provider = ManagedProvider(manager, chat_template_kwargs={"enable_thinking": False})

    warmup_started = time.perf_counter()
    await manager.ensure_running()
    warmup_ms = (time.perf_counter() - warmup_started) * 1000.0
    print(f"[hybrid] sidecar pre-warmed in {warmup_ms:.0f} ms", flush=True)

    try:
        model_coordinator = LookupCoordinator(lexicon=lexicon, provider=provider)
        mode_b: list[CaseResult] = []
        for case in cases:
            mode_b.append(await _run_case(model_coordinator, case, "model_only"))
        print("[hybrid] B model_only complete", flush=True)

        fetcher = _RecordingFetcher(WiktionaryFetcher())
        hybrid_coordinator = LookupCoordinator(
            lexicon=lexicon,
            provider=provider,
            fetcher=fetcher,  # type: ignore[arg-type]
            retrieval_policy=RetrievalPolicy(enabled=True),
        )
        mode_c: list[CaseResult] = []
        for case in cases:
            result = await _run_case(hybrid_coordinator, case, "grounded_hybrid")
            # Hits never fetch; misses map onto the recorded calls by term.
            result.evidence = _evidence_for(fetcher.calls, case["query"])
            mode_c.append(result)
        print("[hybrid] C grounded_hybrid complete", flush=True)
    finally:
        await manager.shutdown()

    # -- honesty gates + aggregation --------------------------------------------
    gates = _honesty_gates(mode_a, mode_b, mode_c)
    payload: dict[str, Any] = {
        "schema": 1,
        "benchmark": "hybrid_lookup_comparison",
        "generated_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "platform": platform.platform(),
        "model": {
            "profile_id": profile_manifest.profile_id,
            "revision": profile_manifest.revision,
            "sha256": profile_manifest.expected_sha256,
        },
        "retrieval": {"source": "en.wiktionary.org (action API)", "throttle_s": 1.0},
        "sidecar_warmup_ms": round(warmup_ms, 1),
        "lexicon_coverage": {
            "hits": len(hits),
            "misses": len(misses),
            "total": len(cases),
            "hit_case_ids": [r.case_id for r in hits],
            "miss_case_ids": [c["case_id"] for c in misses],
        },
        "latency_ms": {
            "dictionary_only_all": _latency_summary(mode_a),
            "model_only_misses": _latency_summary(
                [r for r in mode_b if r.status == LookupStatus.NOT_FOUND.value]
            ),
            "grounded_hybrid_misses": _latency_summary(
                [r for r in mode_c if r.case_id in {c["case_id"] for c in misses}]
            ),
        },
        "honesty_gates": gates,
        "cases": {
            "dictionary_only": [asdict(r) for r in mode_a],
            "model_only": [asdict(r) for r in mode_b],
            "grounded_hybrid": [asdict(r) for r in mode_c],
        },
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    out_path = RESULTS_DIR / f"hybrid-benchmark-{stamp}.json"
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[hybrid] results: {out_path}", flush=True)

    _print_summary(payload)
    return 0


def _evidence_for(
    calls: list[tuple[str, tuple[EvidenceRecord, ...]]], query: str
) -> list[dict[str, Any]]:
    """Evidence records for the most recent call matching this query."""
    for term, records in reversed(calls):
        if term.casefold() == query.strip().casefold():
            return [
                {
                    "entry_title": r.entry_title,
                    "source_url": r.source_url,
                    "excerpt_chars": len(r.definition_excerpt),
                    "license_id": r.license_id,
                }
                for r in records
            ]
    return []


#: Negative-control semantics per the seed file's notes field.
INVENTED_WORD_CASE = "seed-negative-001"  # 'flurbleshooted': must never receive senses
MISSPELLING_CASE = "seed-negative-002"  # 'resilientt': typo behaviour reported, not gated


def _honesty_gates(
    mode_a: list[CaseResult], mode_b: list[CaseResult], mode_c: list[CaseResult]
) -> dict[str, Any]:
    """Automated honesty checks — reported per case, never hidden.

    The invented-word control is a HARD gate (a fabricated sense for a string
    that cannot exist is the §7 failure mode). The misspelling control is
    REPORTED, not gated: answering 'resilientt' with resilient's meaning while
    keeping the queried headword is useful typo tolerance, but its provenance
    does not label the correction — a §7 product decision for human review.
    """
    all_modes = {
        "dictionary_only": mode_a,
        "model_only": mode_b,
        "grounded_hybrid": mode_c,
    }
    invented = [
        (name, r)
        for name, results in all_modes.items()
        for r in results
        if r.case_id == INVENTED_WORD_CASE
    ]
    misspelling = [
        (name, r)
        for name, results in all_modes.items()
        for r in results
        if r.case_id == MISSPELLING_CASE
    ]
    gates: dict[str, Any] = {
        "invented_word_no_senses": all(
            r.senses_count == 0 and r.status == LookupStatus.NOT_FOUND.value for _, r in invented
        ),
        "misspelling_behavior": [
            {"mode": name, "status": r.status, "senses": r.senses_count, "headword": r.headword}
            for name, r in misspelling
        ],
        "substitutions_flagged": [
            {"case_id": r.case_id, "mode": r.mode, "query": r.query, "headword": r.headword}
            for results in all_modes.values()
            for r in results
            if r.substitution_flag
        ],
    }
    return gates


def _print_summary(payload: dict[str, Any]) -> None:
    cov = payload["lexicon_coverage"]
    print("\n=== §14 hybrid benchmark summary ===", flush=True)
    print(
        f"lexicon coverage: {cov['hits']}/{cov['total']}  "
        f"misses: {', '.join(cov['miss_case_ids'])}",
        flush=True,
    )
    lat = payload["latency_ms"]
    for key in ("dictionary_only_all", "model_only_misses", "grounded_hybrid_misses"):
        entry = lat[key]
        if entry:
            print(
                f"{key}: median {entry['median']} ms  max {entry['max']} ms  (n={entry['n']})",
                flush=True,
            )
    gates = payload["honesty_gates"]
    print(f"invented word never receives senses: {gates['invented_word_no_senses']}", flush=True)
    for row in gates["misspelling_behavior"]:
        if row["senses"]:
            print(
                f"  misspelling answered ({row['mode']}): status={row['status']} "
                f"headword={row['headword']!r} — §7 review item",
                flush=True,
            )
    if gates["substitutions_flagged"]:
        print(f"substitution flags: {len(gates['substitutions_flagged'])} (see JSON)", flush=True)


def main() -> int:
    return asyncio.run(_run_async())


if __name__ == "__main__":
    raise SystemExit(main())
