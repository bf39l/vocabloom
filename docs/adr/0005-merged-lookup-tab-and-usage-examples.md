# ADR-0005: Merged Lookup tab + background AI usage examples

**Date:** 2026-12-27
**Status:** Accepted (user decisions, confirmed via structured questions)
**Amends:** plans/PLAN-V1.md §11 view table; supersedes the separate Dictionary and Translate tabs

## Decision 1 — one "Lookup" tab with smart-hybrid routing

The Dictionary and Translate tabs merge into a single **Lookup** tab (tab order:
Lookup | Compose | Favourites | Settings). One input box, one result area, one
provenance line. Routing per submitted input:

| Input shape | Path | Notes |
|---|---|---|
| Single line, ≤ 4 words, no CJK characters | Dictionary-first | Verified lexicon hit renders the entry immediately (§8 latency posture unchanged); a miss falls back to the existing AI/grounded flow with honest provenance |
| Anything else (sentence-like input or contains Han characters) | Translation path | Direction from the tab's pair selector; **script auto-swap**: Han-dominant input with an EN-source pair runs ZH→EN instead, so CJK paste never mistranslates against a stale direction |

The routing predicate is a pure module-level function (`route_input`) so it is
unit-testable without Qt. The favourite button stays enabled only for
dictionary-path results (favourites are words; translating a sentence is not a
word). Both per-kind collapsible history panels (ADR-0003) live inside the merged
tab, and reopening a row renders into the unified result area by kind.

## Decision 2 — AI usage examples: background + cached

After a **verified dictionary hit** with an AI backend available, the worker
generates 2–4 bilingual usage examples in the background and inserts them into
the rendered entry when ready (labelled *AI-generated — unverified*). Results are
cached per headword under §12 (`task="lookup_examples"`, new `CacheKind.EXAMPLES`);
failures and cancellations are never cached, and with no backend configured the
feature silently skips (a log line records it) rather than spamming caveats.

Rationale for background over synchronous: every lookup paying model latency to
show examples would break the §8 posture that dictionary hits render instantly;
rationale for on-demand rejection: the user explicitly chose automatic generation.

## Consequences

- Tab indices shift (Compose/Favourites/Settings move down one); UI tests updated in lockstep.
- The Translate tab's direction selector survives inside the Lookup tab as the translation pair control.
- `Example.generated` already distinguishes AI-authored examples from lexical ones — no schema change needed for display.
- Examples cache entries share the lookup_cache table with a distinct kind string; no migration required (kind is free text).

## Related

plans/PLAN-V1.md §8, §11, §12; ADR-0003 (history panels); docs/model-evaluation.md (§8 latency evidence)
