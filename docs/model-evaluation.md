# Model evaluation

Status: **M0 machine benchmark complete (2026-12-25)** — both official candidates
measured. **User confirmed `qwen3.5-4b-q4km` as the primary V1 candidate**
(2026-12-25); `qwen3-4b-q4km` recorded as low-memory fallback. Human-rated
bilingual quality review and the full 300-case suite remain outstanding work
(plan §14).

## Benchmark results (measured, not estimated)

Run: `uv run python -m scripts.evaluate_models` on 2026-12-25 (UTC date in
artifact filename). Machine-readable per-case data:
`docs/evaluation-results/m0-benchmark-20261224.json`.

**Environment:** macOS 27.2.1 arm64 dev machine (M5 Max class), llama-server
`1.2.0-dev (build 13698, commit 38eff1303)`, ctx 4096, temperature 0.1,
`-ngl 99` (full Metal offload), `--jinja`, `enable_thinking=false` via chat
template kwargs for both models, structured mode `json_schema` (schema-constrained
grammar; no json_object fallback needed once thinking was disabled). 18 lookup
seed cases per model (sentence-translation category skipped — M1 view).

| Metric | qwen3.5-4b-q4km | qwen3-4b-q4km |
|---|---:|---:|
| First-attempt schema compliance | **100%** (18/18) | **100%** (18/18) |
| Latency p50 / p95 | 1682 ms / 3316 ms | **1229 ms / 1554 ms** |
| Completion throughput | 92.4 tok/s | **104.9 tok/s** |
| Peak RSS (ps-sampled) | 6519.6 MB | **4019.4 MB** |
| Cases producing ≥1 sense | 18/18 | 15/18 |

### Qualitative findings (sampled outputs, not yet human-rated)

**qwen3.5-4b-q4km** — richer output: usage notes, more senses on ambiguous
inputs (打: 4 senses vs 1; bank: 3 vs 2), natural idiomatic Chinese, and it
genuinely knows the neologism "enshittification" (the plan §8 showcase case).
Two honesty deviations observed:

1. Invented word "flurbleshooted": returned one all-null empty-shell sense
   instead of an empty list — no fabricated content, but not a clean unknown.
2. Misspelling "resilientt": **silently corrected** to headword "resilient"
   with full senses — violates plan §7's "present alternatives rather than
   silently choosing a different word" unless the app layer flags
   `headword != query` as a substitution.

**qwen3-4b-q4km** — strict honesty discipline: empty `{"headword": null,
"senses": [], "examples": []}` for both negative controls AND for
"enshittification" (unknown neologism → correctly routes to M2 web retrieval
by design). Correct but sparser on ambiguous/polysemous inputs; no usage notes.

### Measurement caveats

- Single run per model; 18 cases — p95 is noisy, no variance analysis yet.
- RSS via `ps` underestimates unified/GPU memory on Metal; treat as a lower
  bound. The 6.5 GB figure for qwen3.5-4b means it must NOT be advertised for
  8 GB systems until measured otherwise (plan §4).
- CPU-only and cold-start numbers not yet recorded independently (plan §14
  follow-up); time-to-first-token not measured.
- No human-rated bilingual quality pass yet; rubric above is the instrument.

## Rules

- Never invent or leave placeholder checksums, revisions or benchmark numbers.
- The winner is chosen by measured evidence on the evaluation suite below, not
  by brand, parameter count or tokenizer vocabulary size (plan §2).
- Record: exact model artifact (repo + immutable revision), GGUF URL, expected
  size, SHA-256, quantization, license/notice metadata, tested llama.cpp
  release, launch flags, context size and measured memory/latency.

## Candidate shortlist (plan §4, official artifacts only)

Policy (user decision 2026-12-25): benchmark and ship **first-party artifacts
only** — Qwen-org repos or the ggml-org conversions sanctioned by plan §4.
Community/third-party GGUF conversions are excluded unless explicitly approved;
a candidate without an official conversion is deferred, not substituted.

| Candidate | Role | Artifact status |
|---|---|---|
| Qwen3.5-4B | first balanced candidate | **resolved** — official ggml-org GGUF (below); base repo carries mmproj files, text-only use must not load them |
| Qwen3-4B | compatibility fallback/reference | **resolved** — official Qwen GGUF (below); hybrid thinking model needs non-thinking mode for lookups |
| Qwen3.5-2B | lightweight challenger | **deferred** — no first-party GGUF exists; community conversions (unsloth, lmstudio-community) excluded by policy |
| Qwen3-4B-Instruct-2507 | text-only baseline | **deferred** — no first-party GGUF exists; community conversions excluded by policy |

### Resolved official artifacts (metadata verified 2026-12-25 via HuggingFace API)

| Profile | Repo @ revision | File | Size (bytes) | SHA-256 | License |
|---|---|---|---:|---|---|
| `qwen3.5-4b-q4km` | `ggml-org/Qwen3.5-4B-GGUF` @ `8d43d974efc48399cb58957ad49c8b26bf5a109c` | `Qwen3.5-4B-Q4_K_M.gguf` | 3,032,091,584 | `217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14` | Apache-2.0 |
| `qwen3-4b-q4km` | `Qwen/Qwen3-4B-GGUF` @ `bc640142c66e1fdd12af0bd68f40445458f3869b` | `Qwen3-4B-Q4_K_M.gguf` | 2,497,280,256 | `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5` | Apache-2.0 |

Downloads are pinned to the immutable revision above and SHA-256-verified before
use (`scripts/download_models.py`). Excluded community conversions (recorded for
traceability, NOT downloaded): `unsloth/Qwen3.5-2B-GGUF` @
`f6d5376be1edb4d416d56da11e5397a961aca8ae`, `unsloth/Qwen3-4B-Instruct-2507-GGUF`
@ `a06e946bb6b655725eafa393f4a9745d460374c9`.

## Evaluation suite (plan §14)

Seed cases: `tests/evaluation/cases_seed.jsonl` (~20 starter cases across the
plan's categories; full target is 300 human-reviewed cases with rights metadata
and a held-out subset). Schema validation test:
`tests/evaluation/test_eval_cases.py`.

## Recommendation (user-confirmed 2026-12-25)

**Primary candidate: `qwen3.5-4b-q4km`** (ggml-org/Qwen3.5-4B-GGUF @
`8d43d974efc4…`, Q4_K_M, 2.82 GiB, Apache-2.0) — best linguistic quality and
the only candidate covering the plan's neologism showcase; both observed
honesty deviations are mitigable in the application layer (empty-shell senses
fail the core-meaning consistency check → PARTIAL with caveat; headword/query
mismatch → "did you mean" substitution UI per plan §7).

**Low-memory fallback: `qwen3-4b-q4km`** (Qwen/Qwen3-4B-GGUF @
`bc640142c66e…`, Q4_K_M, 2.33 GiB, Apache-2.0) — faster, ~2.5 GB less memory,
strictest unknown-handling; sparser output compensated by lexical-first design
and M2 retrieval.

User confirmed the primary candidate on 2026-12-25 (plan §17 gate resolved for
the V1 candidate; final release verification still required in M3/M4).
Conditions attached to qwen3.5-4b: app-layer substitution flagging for
headword/query mismatches and empty-shell-sense handling must land with the
M1 lookup UI.

## Lite candidate evaluation — Qwen3-1.7B-Q8_0 (measured 2026-12-25)

User decision 2026-12-25: evaluate a smaller official model as a low-memory
"lite" option, on the premise that the dataset — not the LLM — is the
dictionary of record. Official-only policy: `Qwen/Qwen3-1.7B-GGUF` ships Q8_0
exclusively (no community Q4_K_M). Pinned revision `90862c4b…`, sha256
`061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a`,
1,834,426,016 bytes — verified by `scripts/download_models.py`.

Harness: identical seed cases (18 lookup categories), json_schema mode,
`enable_thinking=False`, temperature 0.1, ctx 4096, full Metal offload.
Raw data: `docs/evaluation-results/m0-benchmark-20261225.json`.

| Metric | qwen3-1.7b-q8_0 | qwen3.5-4b (primary) | qwen3-4b (fallback) |
|---|---|---|---|
| Schema compliance | 100% | 100% | 100% |
| p50 latency | **155 ms** | 1682 ms | 1229 ms |
| p95 latency | 1215 ms | — | — |
| Peak RSS | **2.9 GB** | 6.5 GB | 4.0 GB |
| Positive cases with ≥1 sense | **6/16** | 16/16 | 15/16 |

### Verdict: FAILS the quality gate as an enricher — do not ship as lite profile

The 1.7B is schema-compliant on every case (valid JSON, 100%) but returns
**empty sense lists for 10 of 16 positive cases** — including common English
words and idioms where both 4B models produce senses. Valid-but-empty output
is the "honest empty" failure mode; at this rate AI enrichment is useless for
ordinary words, which defeats its purpose (§8 showcase expectations).

- Q8_0 quantization rules out quantization damage as an explanation — this is
  a size-class capability limit on bilingual dictionary enrichment.
- The performance/memory wins are real (≈10× faster, 2.9 GB peak RSS vs 6.5):
  if quality can be fixed (prompt iteration, future fine-tune), it would be an
  excellent low-memory candidate. The profile stays pinned in
  `download_models.py` for re-testing; prompt-iteration follow-ups are M0-list.
- **Decision: keep qwen3.5-4b-q4km primary and qwen3-4b-q4km fallback.**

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
