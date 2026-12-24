# Model evaluation

Status: **pending** — no candidate model has been benchmarked yet. Nothing in
this file is a result; it records the rubric and what must be filled in before
a model can be recommended (plan §4, §13-M0, §14).

## Rules

- Never invent or leave placeholder checksums, revisions or benchmark numbers.
- The winner is chosen by measured evidence on the evaluation suite below, not
  by brand, parameter count or tokenizer vocabulary size (plan §2).
- Record: exact model artifact (repo + immutable revision), GGUF URL, expected
  size, SHA-256, quantization, license/notice metadata, tested llama.cpp
  release, launch flags, context size and measured memory/latency.

## Candidate shortlist (plan §4)

| Candidate | Role | Status |
|---|---|---|
| Qwen3.5-4B | first balanced candidate | not evaluated |
| Qwen3.5-2B | lightweight challenger | not evaluated |
| Qwen3-4B-Instruct-2507 | text-only baseline | not evaluated |
| Qwen3-4B | compatibility fallback | not evaluated |

## Evaluation suite (plan §14)

Seed cases: `tests/evaluation/cases_seed.jsonl` (~20 starter cases across the
plan's categories; full target is 300 human-reviewed cases with rights metadata
and a held-out subset). Schema validation test:
`tests/evaluation/test_eval_cases.py`.

## Rubric (initial, to be refined with evidence)

Rate each answer for: semantic correctness, sense coverage, natural phrasing,
pronunciation accuracy, uncertainty handling, evidence grounding. Include
legitimate strings that should yield no confident answer (misspellings,
invented words, ambiguous acronyms). Do not optimise exclusively for exact text
match.

## Measurable gates (plan §14 targets, not results)

- ≥95% first-attempt schema parse/validate; all shown AI results pass final validation.
- ≥90% acceptable bilingual human-rated core entries on common-word held-out set.
- Zero fabricated source IDs or verified labels.
- Zero unprompted external requests when online permission is off.
- Local indexed lookup p95 < 150 ms (warm DB, reference hardware).
- Warm short AI lookup < 5 s on the reference M5 Max; record cold start and
  CPU-only results independently.

## Runtime pinning status

### Feasibility verification (2026-12-25, macOS arm64 dev machine)

The pinned-runtime candidate below was downloaded and confirmed to execute on
the development machine. This is a feasibility check only — the final pin for
release is decided after model benchmarking (M0) and re-verified per platform
(M3/M4).

- Release: `ggml-org/llama.cpp` build **b13698** (prerelease asset; stable
  releases ship no binaries — binaries are distributed as b-numbered builds)
- Asset: `llama-b13698-bin-macos-arm64.tar.gz` (17,912,156 bytes)
- SHA-256: `d144adfb2f1e3d5854db659e43c958ee292e79e365831a5c3493d51d09a3d126`
- `llama-server --version`: `version: 1.2.0-dev (build 13698, commit
  38eff1303)`, built with AppleClang 21.0.0.21000101 for Darwin arm64;
  bundle includes Metal backend dylibs.
- Not yet exercised: serving a GGUF model (requires the benchmark phase).

Downloaded artifacts live under `tools/` and are gitignored; they must never be
committed.
