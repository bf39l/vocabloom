---
name: Project decisions
description: Key architectural and tooling decisions for the AI Dictionary repo, with rationale
type: decision-log
---

# Decisions

## License: MIT (user-approved 2026-12-25)

**Why:** User chose MIT over Apache-2.0/deferral when asked during M0 setup.
Maximally permissive alongside PySide6 (LGPL) and future bundled GGUF models /
lexical datasets, which keep their own licenses.

**How to apply:** `LICENSE` is MIT; pyproject declares `license = "MIT"`. Bundled
model/dataset artifacts must still carry their own license notices — see
`docs/data-licenses.md`; the app license does not cover them.

## Python 3.15 (latest stable) pinned via uv `.python-version`

**Why:** User directed "use latest python version" (2026-12-25), superseding the
original plan §3 target of 3.13. Verified feasible: full dependency stack
(pydantic, PySide6 6.12.1, pytest-qt, …) installs and resolves on 3.15.3;
stable CPython 3.15.3 standalone builds exist upstream in python-build-standalone
(release 20261215) for macOS/Windows/Linux.

**Gotcha:** local uv 0.11.15 ships a stale catalog that only knows 3.15.0b1 —
`uv python install 3.15` fetches the BETA. Locally this is fine: uv discovers
Homebrew's stable 3.15.3 for `.python-version=3.15`. CI relies on setup-uv
installing a *current* uv (unpinned) whose catalog has stable 3.15.

**How to apply:** Always `uv run`/`uv sync`; never invoke bare system python.
Do not raise to a newer minor without verifying dependency wheels + standalone
build availability on all target platforms first. Optional follow-up (needs user
approval — touches user-level tooling): update local uv so managed installs also
carry stable 3.15.

## Build backend: hatchling (src layout)

**Why:** Stable, well-understood; wheel packages `src/ai_dictionary`. Resources
under the package ship automatically via importlib.resources.

## Ruff: ambiguous-Unicode rules disabled project-wide

**Why:** RUF001/RUF002/RUF003 flag IPA phonetic symbols and CJK punctuation as
"confusable" — core content for a dictionary app, not typos. Documented in
pyproject.toml next to the ignore list.

## Pyright: inline file-scoped pragmas over config overrides

**Why:** `[[tool.pyright.override]]` with `include = ["tests"]` did not suppress
reportPrivateUsage in pyright 1.1.414 (verified empirically). UI smoke tests use
a documented `# pyright: reportPrivateUsage=false` pragma scoped to the single
test file instead.

**How to apply:** Prefer inline pragmas with an explanatory comment for narrow
exceptions; keep global strict mode untouched.

## Worker bridge pattern (plan §11)

**Why:** One QThread owning one asyncio loop; all mutable worker state lives on
that loop, UI thread only schedules via `call_soon_threadsafe` — no locks.
Superseded requests are cancelled and stale results discarded by request ID.
Provider errors are handled inside the coordinator (honest NOT_FOUND), so the
worker's `failed` signal is reserved for exceptions escaping the coordinator
(e.g. InvalidQueryError).

**How to apply:** M1 translation/history workers follow the same pattern; never
mutate widgets off the UI thread.

## Official-models-only policy — WITHDRAWN 2026-12-25 (superseded below)

**Original Why:** User directed "update plan only use official models" during M0
benchmark setup. Only first-party artifacts were benchmarked/shipped: Qwen-org
repos or the ggml-org conversions sanctioned by plan §4.

**Withdrawal:** During M3 bundling discussion (translation benchmark), user said
"try some community models? withdraw the official models only" — community
conversions and non-official model families are now in scope for evaluation and
bundling. Licensing/redistribution due diligence still applies per candidate
(weights license must permit redistribution; conversion repo terms noted).
Original M0 evidence (official candidates) remains valid as measured history.

**Effect:** Qwen3.5-2B and Qwen3-4B-Instruct-2507 have NO first-party GGUF in
this environment (verified via HF API + search 2026-12-25) → deferred. Benchmark
covers qwen3.5-4b-q4km (ggml-org) and qwen3-4b-q4km (Qwen), both Apache-2.0.
Resolved metadata pinned in `docs/model-evaluation.md` and
`scripts/download_models.py`.

**How to apply (superseded):** Community models may be evaluated and bundled
after per-candidate license verification; record the verification evidence in
docs/data-licenses.md or docs/model-evaluation.md before shipping. Deferred
candidates (Qwen3.5-2B, Qwen3-4B-Instruct-2507) may now be reconsidered via
community conversions if they pass gates.

## V1 primary model: qwen3.5-4b-q4km (user-confirmed 2026-12-25)

**Why:** M0 benchmark (both official candidates, 100% schema compliance in
json_schema mode with enable_thinking=false): qwen3.5-4b has clearly richer
bilingual output (usage notes, more senses on ambiguous inputs) and is the only
candidate that knows "enshittification" (plan §8 showcase). User chose it over
the stricter-but-sparser qwen3-4b.

**Conditions:** app layer must flag headword/query mismatches (§7 substitution
UI — model silently corrected "resilientt") and treat empty-shell senses as no
core meaning. Do NOT advertise for 8 GB systems: measured peak RSS 6.5 GB
(lower bound; Metal unified memory not fully captured by ps).

**Fallback:** qwen3-4b-q4km (p50 1229ms, RSS 4.0GB, strict honest empties) for
low-memory machines.

**Update 2026-12-25 (M3 bundling):** superseded as the SHIPPING model — user
confirmed UD-Q3_K_XL community quant as the release bundle (entry below);
qwen3.5-4b remains an optional quality upgrade, not bundled in V1.

**How to apply:** M1 wires LlamaServerProvider with chat_template_kwargs
{"enable_thinking": False} for this profile; release manifest (M3) must carry
the pinned revision/hash from docs/model-evaluation.md.

## Lexical data licensing (verified 2026-12-25; ECDICT gate open)

**CC-CEDICT — VERIFIED CC BY-SA 4.0** (official wiki cc-cedict.org/wiki;
share-alike extends to derived dictionary/search files per redistribution
NOTICE evidence). Consequence: the lexical pack ships as a SEPARATE artifact
under CC BY-SA 4.0 with license text + attribution inside; app code stays MIT.
Ingestion must pin source URL/date/SHA-256 and stamp `source_id="cc-cedict"`
(plan §7). Evidence + obligations: `docs/data-licenses.md`.

**ECDICT — repo MIT confirmed, field-level provenance undocumented.** Single
MIT LICENSE (c) 2025 Linwei, no data carve-out; issue #134 closed with "MIT"
answer + maintainer "爱用不用" (no restriction stated), but a community
compliance checklist in-thread warns data assets may carry separate licensing.
CSV content shows compilation markers ([网络] tags etc.) without field-level
rights docs. Excluding it breaks plan §1 EN→ZH coverage (CC-CEDICT is
Chinese-headword-centric).

**DECIDED 2026-12-25 (user): INCLUDE with attribution + documented caveat.**
Import under repo MIT; pin CSV revision/checksum; record residual
field-provenance uncertainty in THIRD_PARTY_NOTICES at packaging time. Pack is
swappable if a rights issue ever surfaces.

**How to apply:** Never bundle either dataset before its obligations in
docs/data-licenses.md are implemented in the build script. Wiktionary stays
M2-retrieval-only until terms reviewed.

## Demo/test data labelling

**Why:** Plan §7/§16 forbid presenting fixtures as dictionary content. All demo
entries use `source_id="demo-fixture"` and live in `src/ai_dictionary/testing/`.

**How to apply:** Real lexical ingestion (M1) must keep provenance fields
assigned at import time; models never supply them.

## Inference runtime: UNIX domain socket sidecar (user decision 2026-12-25)

**Why:** User rejected running llama-server with a TCP port. In-process
bindings are blocked: llama-cpp-python has zero cp315 wheels (verified PyPI
2026-12-25) and ggml-org ships no official Python bindings — source-compiling
C++ per user machine is unacceptable, and it would invalidate M0 benchmark
evidence tied to b13698. The pinned binary supports `--host <sock>` (UDS);
httpx has first-class `AsyncHTTPTransport(uds=...)`. Validated end-to-end:
health over UDS, 401 without key, 200 with key, generation with
`enable_thinking=False` — no TCP port anywhere.

**How to apply:** ServerManager serves on a UID-scoped socket in tempdir;
API key per launch via `--api-key-file` (0600), never argv (`ps` visibility).
Stale sockets unlinked before bind (orphan recovery). Unit tests inject fake
spawn/probe/clock — CI never launches binaries or binds sockets. Plan §10
amended accordingly.

## M3 bundle model: UD-Q3_K_XL community quant (user-confirmed 2026-12-25)

**Why:** User withdrew official-only policy and asked for the best small model
for EN↔CN translation. Measured BOTH gates on three unsloth quants of the
proven Qwen3-4B base: IQ1_S (1.08 GB) dead — no structured output; IQ2_M
(1.53 GB) disqualified — hallucinates senses for invented words + silent
typo-correction (§7 honesty violation despite 14/14 raw compliance); UD-Q3_K_XL
(2.13 GB) passes both with honest behavior, best polysemy translation of six
models tested, lowest RSS of any gate-passer (3.7 GB → fits 8 GB machines).
Dominates official qwen3-4b on size and RAM at equal-or-better quality.
Evidence: docs/model-evaluation.md + docs/evaluation-results/m2-*20261225*.json.

**Conditions:** Pin revision `22c9fc8a…` + sha256 `fd11f2a0…`
(scripts/download_models.py); Apache-2.0 attribution in THIRD_PARTY_NOTICES at
packaging; re-verify the UD quant on llama.cpp upgrades (mixed precision).
qwen3.5-4b official = optional quality upgrade (not bundled); qwen3-4b official
+ 1.7B deferred/superseded by this evidence.

**How to apply:** M3 manifest/settings point the shipping default at the
Q3_K_XL profile; dev `default_profile()` switch is part of that work, not done
yet.

**Amended 2026-12-26 (ADR-0001):** Q3_K_XL remains the recommended opt-in
profile and all evaluation evidence stands — but it is NO LONGER bundled in
release archives nor a shipping default; acquisition is user-initiated via the
Settings download button, or users may configure their own remote provider. Lesson recorded: raw schema compliance is NOT sufficient gate evidence —
negative-control cases caught IQ2_M's hallucination.

Related: [[m2-status]], docs/model-evaluation.md, official-models-only entry above (withdrawn)

## Lite model candidate: Qwen3-1.7B-Q8_0 benchmarked — FAILS gate (2026-12-25)

**Why:** User approved evaluating a smaller official model as low-memory lite
option (dataset = dictionary of record → graceful degradation). Measured with
the existing harness: compliance 100%, p50 155ms, RSS 2.9GB — but **empty
sense lists on 10/16 positive cases** (common words + idioms) where both 4B
models produce senses. Valid-but-empty JSON defeats the enrichment purpose.
Q8_0 rules out quantization damage; it is a size-class limit.

**How to apply:** Keep qwen3.5-4b-q4km primary, qwen3-4b-q4km fallback. Do
NOT offer 1.7B as a lite profile on this evidence. Profile stays pinned in
download_models.py (sha256 `061b54da…`, verified) for future re-testing after
prompt iteration or fine-tuning. Full data: docs/model-evaluation.md +
evaluation-results/m0-benchmark-20261225.json.

Related: [[m0-status]], [[../plans/PLAN-V1.md]] §3, §6, §7, §10, §11, §16

## Lexical lookup: split indexed queries + traditional-character fallback (2026-12-26)

**Why:** The §14 hybrid benchmark surfaced two production defects on the real
896k-entry pack. (1) Correctness: all Chinese entries are stored under zh-Hans
with T/S variants (measured: zero zh-Hant headwords; 78,169 variant rows), but
the `e.language = ?` gate made correctly-tagged zh-Hant queries miss everything
— seed case 學習 failed in dictionary-only mode. The existing unit test masked
this by querying traditional forms under the ZH_HANS tag. (2) Performance: the
single OR/EXISTS lookup statement forced a full table scan per query
(EXPLAIN QUERY PLAN: `SCAN e`; measured 215 ms/query). Three split indexed
queries (exact / folded / variant — variants are stored FOLDED per schema v1,
so the variant branch matches the folded key) with merge-dedup and the original
(source_id, entry_id) ordering run in ~0.2–0.7 ms (~300–1000× faster).

**How to apply:** Never reintroduce OR-chained predicates across indexed
branches in pack queries — SQLite's planner defeats the indexes. Keep the
zh-Hant→zh-Hans fallback chain (`_FALLBACK_LANGUAGES`) when adding lookup
paths; CC-CEDICT treats T/S as equivalent headword forms and the coordinator's
query-preserves-input convention keeps the user's form visible. Regression
tests: test_traditional_input_resolves_under_zh_hant +
test_split_lookup_dedups_and_orders (fixture-pack, no real data). Evidence:
docs/hybrid-evaluation.md; benchmark harness scripts/evaluate_hybrid.py.

Related: [[m2-status]], [[../plans/PLAN-V1.md]] §7, §14

## ADR-0001: AI backends are a user choice — opt-in local download OR own remote provider (2026-12-26)

**Why:** User decision after M3 completion: no forced multi-GB downloads and no
bundled GGUF in release archives; users decide their AI backend. The llama.cpp
UDS sidecar architecture is KEPT as the local backend (all M1–M3 infrastructure,
test seams and evaluation evidence remain valid); model acquisition becomes an
explicit Settings download button for pinned manifest profiles (qwen3-4b-ud-
q3kxl stays the recommended suggestion). NEW direction: user-supplied remote
providers — OpenAI, Anthropic, other standard endpoints via OpenAI-compatible
base-URL override (covers Ollama/LM Studio/vLLM/self-hosted llama.cpp) — behind
the existing `LLMProvider` protocol; API keys in an owner-only 0600 file under
user-data (user decision 2026-12-26 — zero deps, same posture as sidecar
credential; ADR amended, keychain = M4 revisit candidate), never logged, sent
only to the configured provider. Dictionary-only stays the default offline experience; §8 privacy posture and §12 provenance/cache extend
unchanged to remote results (AI_GENERATED-unverified labelling). No Apple
signing/notarization — user won't post to Mac App Store; §10 "sign distributed
builds" waived for this channel, unsigned install documented instead.
Authoritative record: `docs/adr/0001-ai-backend-user-choice.md` (first formal
ADR in the repo); plan §10/§11/§13 amended with dated notes.

**How to apply:** Implementation status:
(1) ~~package_release.py unbundling~~ DONE 2026-12-26 (~2.3 GB → ~274 MB
verified; manifest bundled=false guard; notices/INSTALL reworded).
(2) ~~Remote provider milestone~~ DONE 2026-12-26: OpenAI-compatible +
Anthropic clients behind LLMProvider, owner-only 0600 FileKeyStore (user
decision — ADR amended), Settings-tab backend selection UI, composition-root
resolution with honest degradation; cache fingerprint `remote:<type>:<model>`.
Backend/provider changes apply on next launch (live swap = polish backlog).
(3) Never re-introduce bundled/default-downloaded models or signing requirements
without a new user decision.

Related: [[m3-status]], "M3 bundle model" entry above (amended by this),
"Inference runtime: UNIX domain socket sidecar" entry (unchanged)

## Rewrite view: monolingual rephrase with tone-scoped caching (2026-12-26)

**Why:** User field-testing request — paste/type an email or message, AI
rewrites it in a chosen tone. Recorded as plan §11 amendment (view row +
feedback-clarity requirements); implemented mirroring TranslationCoordinator's
discipline with three deliberate differences:

1. **Monolingual** — rewrites keep the source language; `compute_cache_key`
   gained optional direction languages (existing callers byte-identical keys,
   cached entries stay valid) rather than fabricating a direction.
2. **Tone-scoped cache task key** (`rewrite:<tone>`) — same text in different
   tones never cross-replays (§12).
3. ~~**No history recording in V1**~~ — SUPERSEDED 2026-12-27 by user
   decision: persistent rewrite history (see next entry).

Also: `normalize_rewrite_text` preserves paragraph breaks (emails are
multi-line) — deliberately NOT the whitespace-collapsing `normalize_sentence`.
Input bound 4096 chars mirrors the result DTO; invalid tone/empty/oversize raise
InvalidQueryError. Migration 003_rewrite_cache.sql (app-state package is
idempotent CREATE TABLE IF NOT EXISTS).

**How to apply:** Rewrite flows through the same worker-bridge request-ID space
(stale-result rule), provenance labelling (AI-generated — unverified + cached
marker + note in status label), and honest degradation (provider None → caveat,
ProviderError → never cached). Tone list lives in `application/rewrite.py`
(REWRITE_TONES) shared by UI combo and coordinator validation.

Related: [[m3-status]], plan §11 amendment 2026-12-26, ADR-0001 (backend
selection applies to rewrite identically — local or remote provider).


## Rewrite thinking + persistent history (user decisions 2026-12-27)

**Why:** Field feedback after the Rewrite tab shipped: output quality and
memory. Two changes, both recorded in plan §11 amendment 2026-12-27 before
implementation.

1. **Thinking ON for rewrites only.** Measured on the real bundle model
   (Qwen3-4B UD-Q3_K_XL + llama-server b13698, UDS): JSON-schema compliance
   stays 100% with `enable_thinking=true`, reasoning surfaces in a separate
   `reasoning_content` field, ~4–5× latency on short inputs (534 vs 102
   completion tokens; deliberation dominates, scales sub-linearly). Accepted
   trade-off for a composing task. Mechanism: per-request override —
   `GenerationRequest.enable_thinking: bool | None`; LlamaServerProvider merges
   it over the server-level pin (manifest default stays False → lookups and
   translation keep their measured fast/compliant configuration). Remote
   providers ignore the field (thinking mechanisms differ per provider).
   Cache task key carries `:think` so pre-amendment entries never replay as
   thinking results.

2. **Persistent rewrite history** — revises the V1 no-history decision above.
   Dedicated `rewrite_history` table (migration 004): the shared `history`
   table's kind CHECK constraint would require a user-data rebuild to extend,
   and rewrite rows have different fields (tone vs language pair). Recording
   honours the §12 history toggle; only fresh completions are stored (replays
   return early, failures never reach recording). UI: Rewrite-tab list with
   click-to-load refinement + delete/clear; worker refreshes app state right
   after a recorded rewrite so the list is immediately current. Prior turns
   are NOT auto-injected into prompts — unrelated context would degrade
   quality and explode cache keys; refinement flows through load-and-adjust.

**How to apply:** Rewrite history rows carry provenance implicitly (the tab
labels output AI-generated—unverified). UI keeps `self._rewrite_history_items`
parallel to list rows 1:1 instead of Qt item data — `Qt.UserRole` fails
pyright strict under this PySide6 stub setup. If thinking is ever made
user-toggleable, extend the task key (e.g. `:think`/`:nothink`) so cache
namespaces never collide.

Related: [[m3-status]], plan §11 amendment 2026-12-27, "Rewrite view" entry above

## Compose chat view + process logs + tab merge (user decisions 2026-12-27)

**Why:** Field-feedback batch after the Rewrite tab shipped: (1) input boxes
must not carry rich-text styling from pasted emails (URLs/characters survive —
`setAcceptRichText(False)`); (2) "Rewrite" renamed **Compose** and rebuilt as a
chat-style interface; (3) every tab gets an expandable process log so users see
what the app is doing; (4) Sources & privacy merged into Settings (tab count
6→5). All recorded in plan §11 amendment 2026-12-27b before implementation.

**Chat view model:** conversation bubbles seed ONCE from persistent rewrite
history, then live results append immediately (`_compose_seeded` flag +
`_compose_live_keys` dedup set — the first history emission can arrive AFTER a
fast live result; without the key-set race the just-recorded rewrite seeds twice.
Caught by instrumented diagnosis, not by reading code). Per-assistant-bubble
Copy (reuses `_flash_copied`); seeded user bubbles get Refine (load-to-composer);
Clear history confirms via QMessageBox then wipes DB + view. Per-item delete was
dropped from the UI (chat metaphor) — worker/repository API and tests remain.

**Thinking display:** assistant bubbles with `result.reasoning` get a
"Thinking process ▸/▾" toggle over a read-only view. Reasoning is display-only:
NOT persisted to history in V1, so seeded older entries simply lack the expander
(deliberately consistent, no migration 005).

**Process logs:** `ui/process_log.py` ProcessLogPanel — collapsed by default,
timestamped lines capped at 200 (oldest trimmed), rendered on expand. Fed by
UI-level lifecycle events only (submit/result/cancel/failure per op tab + model
operations in Settings) — NOT deep engine instrumentation; the plan amendment
says so explicitly.

**How to apply (Qt testing lessons from this batch):** `isVisible()` is False
for every widget unless the window was `.show()`n AND its tab page is current —
tests asserting visibility must `_show_compose(window)` (switch tab + show).
`findChildren(QFrame)` is RECURSIVE — it counts nested frames inside QTextEdit
internals; count direct column widgets instead. When a UI race is suspected,
instrument with traced wrappers and print call sequences before redesigning.

Related: [[m3-status]], plan §11 amendment 2026-12-27b, "Rewrite thinking +
persistent history" entry above (reasoning channel feeds the expander)

**Screenshot-audit addendum (2026-12-27):** user reported the "Paste or type"
placeholder floating in a wrong place. Root cause: `_compose_input` was created
but never added to any layout — an orphaned Qt widget floats over the window at
its default position instead of docking. Unit tests passed because they only
touch the widget object, not its placement. Fix + regression test (input's
parent must be the Compose tab widget; it sits between conversation and button
row). **Lesson: after any Qt layout restructure, verify visually** — build the
window offscreen, `window.grab().save(png)` per tab, read the images. Catches
orphaned/misplaced widgets that object-level assertions cannot see.

Related: "Compose chat view" entry above.

## Compose instruction semantics (user field-test gap, 2026-12-27)

**Why:** User's real input was source material PLUS a request ("need create an
email reply" appended to the NZPost email), but the feature only rephrased the
material — the model had no way to know the trailing line was a request. Plan
§11 amendment 2026-12-27c records the fix before implementation.

**How:** The Compose task is now instruction-aware: prompt v2 (system +
template `rewrite/v2.txt`, v1 deleted) states the input may contain material
plus a request about what to do with it; when present the model fulfils it
using the material as context, otherwise tone-rewrite remains the default.
Output semantics changed → §12 cache namespace rotated to
`compose:<tone>:think` so pre-change rewrite-only entries can never replay
under the new meaning (task-string rotation is the surgical invalidation;
PROMPT_VERSION stays global). UI placeholders/hint advertise the instruction
channel ("plus what you need, e.g. 'write a reply'").

**Verified empirically** on the real bundle model with the user's exact input:
output is a proper email reply (greeting + acknowledgment of the $5.23 quote +
sign-off), not a rephrase. STATUS found, no caveat.

**How to apply:** `ModelRewriteDraft.rewritten` now holds "the produced text"
(reply or rewrite) — field name kept for DTO stability; document rather than
rename. If instruction-following ever misfires (model answers questions inside
quoted material instead of replying), the fix is prompt v3 + another namespace
rotation, not parser surgery on user input.

Related: [[m3-status]], plan §11 amendments 2026-12-27b/c, "Compose chat view" entry above

## Streaming thinking section + anti-echo rule (user decisions 2026-12-27)

**Why:** Two field-feedback items after the Compose chat view shipped:
(1) "expandable stream section in output about thinking content" — users want to
watch deliberation live, not find it collapsed afterwards; (2) when generating a
reply from material + instruction ("need create an email reply"), the output must
not parrot the instruction wording. Plan §11 amendment 2026-12-27d records both.

**How:**
1. **Streaming**: `GenerationRequest.on_reasoning_delta: Callable[[str], None] | None`
   (excluded from serialization) is the streaming hook — a DTO field rather than a
   new protocol method, so remote providers/fakes ignore it with zero churn.
   LlamaServerProvider._generate_streamed parses SSE via typed pydantic envelopes
   (_SSEChunk/_SSEChoice/_SSEDelta — same strictness discipline as the completion
   envelope), invokes the hook per reasoning delta, joins content and validates
   exactly like the non-streamed path. Worker batches deltas into ~0.12 s windows
   (per-token Qt signals would flood the event loop) → `reasoning_delta` signal →
   UI live expandable section in the conversation; removed on result/cancel with
   **immediate detach** (`setParent(None)` before deleteLater — deferred deletion
   left findable child widgets and broke a test). Remote providers don't stream:
   honest degradation to the post-hoc expander. Verified on b13698: 319 deltas.
2. **Anti-echo**: prompt/template v3 states the request is guidance, never content;
   verified empirically (NZPost input → clean reply, no echoed wording).
3. **PROMPT_VERSION bumped v1→v2** — the designed §12 invalidation mechanism for
   output-semantics changes; stops the ad-hoc task-key suffix proliferation
   (`:think` was already one rotation). All cached results regenerate once.

**How to apply:** If streaming is ever extended to remote providers, the hook
signature stays; only their generate_with_reasoning implementations change. The
live section is per-generation (one frame); a second submit while one is in flight
supersedes via the existing request-ID rule and _start_live_thinking no-ops.

Related: [[m3-status]], plan §11 amendment 2026-12-27d, "Compose instruction
semantics" + "Compose chat view" entries above

## Two-stage compose + instruction-aware runaway recovery (2026-12-27)

**Why:** User direction: "use llm to figure out the content and instruct instead
of rely on quotes" — boundary-guessing from one blob was fragile. Stage 1 now
splits input into verbatim `content` + optional `instruction`
(`ModelComposeAnalysis`, non-thinking, runs only on cache miss); stage 2 fills
dedicated `${content}`/`${instruction}` slots (template v4).

**Measured evidence that shaped the recovery policy** (bundle model, Q3_K_XL):
- Fast mode NEVER fulfils an explicit request — 0/6 across three prompt
  framings (v4 slots, request-first, TASK-first imperative); it pattern-matches
  material+rules into a rewrite.
- Thinking mode fulfils stochastically (replies on some runs; deliberation can
  also run away and exhaust the token budget).
→ Policy: WITH instruction, a truncated deliberation retries THINKING once, then
stays honest ("truncated twice — try again or simplify"); it must NOT fall back
to fast mode (silent semantic downgrade). WITHOUT instruction, the existing
fast-mode fallback stands with its note marker.

**How to apply:** Don't "fix" instruction-ignoring by rewording templates alone —
the model class needs deliberation for request-fulfilment; template roulette was
measured and lost three times. If a future model handles fast-mode instructions,
revisit the policy with fresh measurements. PROMPT_VERSION v3 carries the
pipeline change through §12 cache keys (no ad-hoc task-key suffixes).

UI batch same window: default height 720 (expanded process log must not squeeze
the conversation); Clear history also resets composer+status; every bubble gets
a one-click Copy button (QLabel bodies are mouse-selectable but have no context
menu — selection alone wasn't discoverable enough).

Related: [[m3-status]], plan §11 amendment 2026-12-27e, "Streaming thinking" +
"Compose instruction semantics" entries above

## Single context-aware compose call; modal clear withdrawn (2026-12-27, supersedes 27e stage-1)

**Why:** Field report: "Please help me draft an email reply about I have done the
payment and attached the screenshot" produced a compressed rephrase. Measured root
cause: stage-1 analysis SUMMARIZED the request into "write a reply, make it
shorter" — lossy parsing corrupts requests before generation ever sees them. The
two-stage split (amendment 27e) is withdrawn per user direction ("don't pre-fill
the request is rewrite or draft/compose; let the model read the content and be
aware of the context"): ONE call, template v5, whole input delimited, model
decides fulfil-vs-rewrite from context. PROMPT_VERSION v4 invalidates caches.

**Runaway policy (unchanged evidence):** deliberation stochastic → retry thinking
once on truncation; only then fast mode, with note "fast mode may not fulfil an
embedded request" (fast never fulfils requests: measured 0/6).

**Clear-history modal withdrawn:** reproduced offscreen — handler body clears
correctly when question() returns Yes, but the blocking QMessageBox path never
returned Yes reliably in field use (user reported twice; my auto-dismiss repro
showed bubbles surviving). Replaced with two-step in-place confirmation: first
click arms ("Confirm clear?", 4 s timer), second click executes. No modal window
in the destructive path anymore.

**How to apply:** Never reintroduce a parse/analysis stage ahead of generation —
the model reads context better than a small quantized parser does. If compose
quality regresses, iterate template v5 wording + PROMPT_VERSION bump, not extra
stages. Destructive actions: prefer in-place two-step confirmation over modal
dialogs (field-verified failure mode).

Related: [[m3-status]], plan §11 amendment 2026-12-27f, "Two-stage compose" entry
above (superseded), "Compose instruction semantics" entry above

## ADR-0002: modern flat GUI — Darcula dark, flat light, Slack-style rows (2026-12-27)

**Why:** User decision after field feedback on the Compose view: framed bubbles
read as dated chrome; deliberation expander at bubble bottom "read as an
afterthought"; no time context. Direction: modern + flat; dark = Darcula; light =
"anything suitable"; Slack-style messages with human-readable timestamps.

**How to apply:** `_flat_stylesheet(dark)` in ui/main_window.py applied app-wide
in `_apply_palette` (covers System/Light/Dark + live OS scheme changes). Dark:
#3C3F41 panels / #2B2B2B inputs / #4B6EAF selection. Light: #F6F8FA window /
#0969DA accent / #D0D7DE borders. Muted meta labels MUST set dynamic properties
`timeLabel`/`noteLabel` (QSS selectors) or they render unthemed. Message rows are
chrome-less QWidget rows (bold sender + muted time meta line); thinking panel is
a standalone NoFrame QFrame objectName="thinkingPanel" BETWEEN the two rows.
Timestamps via `_format_timestamp(moment, now=...)` (injectable for tests) and
`_humanize_utc(iso)` for seeded history.

**Latent race fixed alongside:** `_set_retrieval_enabled_locked` flipped the
in-memory policy BEFORE committing consent to SQLite — observers of
policy.enabled raced the uncommitted write (surfaced consistently once startup
timing shifted). Now persists first, then mutates: failed writes leave memory
and storage consistent. Rule for future bridge setters: persist before flipping
shared in-memory state that signals/tests observe.

**Follow-up (user decision 2026-12-27):** dark palette stays authentic Darcula
slate — the perceived "blueish" came from macOS-native focus rings. Rings are
suppressed app-wide (`WA_MacShowFocusRect` off on all window children); keyboard
focus is signalled by `:focus` accent borders in the stylesheet instead. Also
fixed same day: tone combo sized from fontMetrics so the dropdown popup (which
inherits combo width) renders "Professional" fully.

**Follow-up 2 (field feedback + user answers):** compose turns get an explicit
hairline divider (`QFrame#messageDivider`, theme-tuned brighter than borders) —
whitespace-only separation read as "no structure". Panel backgrounds are now
EXPLICIT per theme in the stylesheet (QListWidget / QScrollArea /
QWidget#composeHost) after the user reported compose card + settings/history
panels looking wrong on their machine while offscreen sweeps looked consistent:
never rely on platform-native defaults for panel fills. **Composer resize (field feedback 2026-12-27):** the compose input lives in a
vertical QSplitter pane (`_compose_split`, conversation stretch 3 / composer 1,
non-collapsible) — drag the handle to give long emails room; the old 90 px cap
is gone (min 72). Docking regression test now walks the parent chain instead of
asserting direct-parent equality (the input sits in a splitter pane).

**Title bar limitation:**
macOS native window chrome follows OS appearance; no pure-Qt override exists —
documented in ADR-0002, not fixable without pyobjc (rejected).

**Style-divergence gotcha (field feedback 2026-12-27):** offscreen verification
runs the Fusion style; a real `uv run python -m ai_dictionary` on macOS ran the
NATIVE macOS style, which ignores QPalette for many elements — so the user's app
diverged from every verified screenshot (light-looking panels, native chrome).
Fix: `QApplication.setStyle("Fusion")` at startup in __main__ so palette +
ADR-0002 stylesheet fully control rendering everywhere. RULE: any visual claim
must be checked against the style the user actually runs; when in doubt force a
cross-platform style rather than trusting platform-native rendering.

Related: [[m3-status]], docs/adr/0002-modern-flat-theme.md, plan §11 amendment
2026-12-27g

## ADR-0003: favourite label trees + per-tab searchable history (2026-12-27)

**Why:** User feature direction: split history from favourites; dictionary and
translation history become expandable+searchable panels in their own tabs;
favourites gain user-created NESTED labels (Games/Fire Emblem/xxx) with items
placeable at any node including the unlabelled root.

**How to apply:** Migration 005 adds favourite_labels (name unique per parent via
expression index over COALESCE(parent_id,-1); paths computed from the chain, never
stored) + nullable favourites.label_id. Repository: create/rename/delete label
(delete re-parents children AND moves items up — nothing destroyed), set_favourite_
label, history search with escaped LIKE wildcards + kind filter; HISTORY_CAP_PER_KIND=200
pruned on insert (history is expendable). UI: HistoryPanel widget (ui/history_panel.py)
embedded per tab (collapsed by default, search + Delete + Clear); Favourites tab =
QTreeWidget labels + item list + inline label editor box (toggles as ONE container —
an always-visible OK/Cancel pair read as dead controls in screenshot audit) + armed
move gesture ("Move to…" then click target node; tree rebuilds on every emission so
tests must capture ids up front and re-fetch nodes by path). Worker emits atomic
FavouritesState(labels, items); validation errors surface via favourites_error signal.

**Gotchas hit:** isVisible() is False for everything unless window.show() was called
(hit me twice this session — always show before visibility assertions in scripts);
QLayout double-parent warning when a layout is both setLayout on a box and addLayout
into another container; tree node C++ objects are deleted by rebuilds (capture ids).

Related: [[m3-status]], docs/adr/0003-favourite-labels-and-per-tab-history.md,
plan §11 amendment 2026-12-27h

## Favourite feedback + auto-refreshing history panels (user field report 2026-12-27)

**Why:** Three field findings after ADR-0003 shipped: (1) lookup/translation
history panels stayed empty until restart — refresh_app_state() was called ONLY
at startup; old tests masked it by calling refresh manually. (2) The favourite
button silently added to root with zero feedback. (3) Favourite rows showed a
bare word, not the word's detail.

**How to apply:** Every completed operation (_on_result / _on_translation_result /
_on_rewrite_result) now schedules refresh_app_state() so panels self-update —
regression tests wait on panel counts WITHOUT manual refresh. The favourite button
opens a QMenu label picker mirroring the tree (root action + nested submenus);
picking a label MOVES the single row when already favourited (one row per word,
no duplicates). Feedback: lit gold "★ Favourited" button + status line suffix
"· ★ <label path>" recomputed on every favourites emission (_refresh_favourite_
feedback called from _on_result AND _on_favourites_updated — the latter matters
because the add/move emission lands after the result). Favourite rows are a
QTreeWidget: expanding a row lazily fetches lexical detail via worker
load_favourite_detail (lookup_exact + EN lemma fallback, emitted as
favourite_details_ready; empty tuple = honest "No lexical entry in the bundled
pack"); once-per-row markers live in item data roles UserRole+1/+2.

**Gotchas:** offscreen grab() never includes QMenu popups (separate top-level) —
verify menu structure via actions()/isinstance(QMenu), not screenshots; a test
that waits on an already-true condition (len==1 before the move lands) races the
mutation emission — wait for the POST-mutation field instead.

Related: [[m3-status]], ADR-0003, plan §11 amendment 2026-12-27h

## Favourites rows: reachable detail + picker-based multi-move (user report 2026-12-27)

**Why:** Field feedback after ADR-0003 stage 2: (1) favourited words showed only
"xxx (en)" — the expandable-detail feature was UNREACHABLE by mouse because this
PySide6 build exposes no Qt.ItemIsExpandable flag and Qt draws branch arrows only
for rows with children; my test expanded programmatically and missed it. (2) "Move
to…" used an armed two-pane gesture inconsistent with the favourite button's label
picker, and its log line said bare "moved" without a destination. (3) Users want
multi-select moves and per-row translation.

**How to apply:** Placeholder child "(expand for detail)" is the expand affordance;
_on_fav_details clears children before inserting real rows (pronunciation / POS+
definition [source] / 中文 meanings from the verified pack). Double-click toggles
expansion. "Move to…" opens the SAME label picker (_populate_label_menu shared by
favourite button and move menu) over the multi-selection; log lines name the
destination path ("moved to Games/Fire Emblem"). Remove also applies to the whole
selection. Per-row Translate button (column 1, column 0 stretched via QHeaderView)
submits through the SHARED request-ID space but routes by _fav_translate_requests
dict BEFORE the stale gate in _on_translation_result — favourites translations must
never touch the Translate tab output; results insert as child rows labelled
AI-generated—unverified (+cached), honest caveat row on failure.

**Gotchas:** this PySide6 build's enum members differ from C++ docs (ExtendedSelection,
not Extended) and ItemIsExpandable does not exist at all — probe with hasattr before
using Qt enums; QTreeWidgetItem has no .index() (use view.indexFromItem); menu-based
moves do NOT change label-tree selection, so tests must select the destination label
node before asserting on the item list.

Related: [[m3-status]], ADR-0003, "Favourite feedback + auto-refreshing history" entry above

## Merged Lookup tab + background usage examples (ADR-0005, user decisions 2026-12-27)

**Why:** User asked to merge Dictionary+Translate into one "Lookup" tab with
auto-detection, and to generate AI usage examples after verified dictionary hits.
Confirmed via structured questions: smart-hybrid routing + background/cached
examples (not on-demand, not synchronous).

**How to apply:** `route_input(text)` is a PURE module-level predicate in
ui/main_window.py (unit-tested without Qt): Han chars or sentence punctuation
(.,!?;:) or newline or >3 words → translate; else dictionary-first. Translation
path script-auto-swaps Han-dominant input against an EN-source pair to ZH→EN.
One input (`_search_edit`), one result view, one status label; `_translate_input/
_output/_status/_log` and the duplicate direction combo are GONE (combo count 6→5).
Favourites enable only for lookup-path results (`_last_result_kind`). Examples:
worker.request_examples on verified LEXICON hits → coordinator.generate_examples
(honest () on no backend/error; cached under CacheKind.EXAMPLES, migration 007
rebuilds the lookup_cache CHECK) → examples_ready signal inserts bullet lines
labelled AI-generated—unverified when headword still matches.

**Gotchas:** handler slices that replace a method range can swallow neighbouring
methods (_on_translation_result and _open_settings_window were both lost once —
always re-grep for references after slicing); construction order matters when a
layout consumes a widget created later (HistoryPanel AttributeError crash-looped
the UI suite until creation moved above dict_layout assembly).

Related: [[m3-status]], ADR-0005, plan §11 amendment 2026-12-27i

## Full package rename to vocabloom + repo dir move (user decision 2026-12-27)

**Why:** User ordered full consistency: `uv run python -m vocabloom` must work and
the checkout itself lives at ~/github/bf39l/vocabloom. This executes the chore
ADR-0004 had deferred.

**How to apply:** src/ai_dictionary → src/vocabloom (69 files rewritten: imports,
files('vocabloom') resource lookups, scripts, CI paths, pyproject packages).
Storage keys APP_NAME/APP_AUTHOR renamed to vocabloom/Vocabloom WITH a one-time
legacy migration in default_app_paths() (_migrate_legacy_user_data moves the old
platformdirs dir once; failure-tolerant; tested). Historical records (plans/, docs/
adr/) keep their wording; ADR-0004 carries amendment 2.

**Session state at move time:** repo dir renamed on disk; git clean at HEAD 26c9f4b;
suite was 299 green ×3 immediately before the move and `-m vocabloom --demo` booted
from the new path. The pi session's workspace root still pointed at the old path,
so shell tools died mid-task.

**RESOLVED 2026-12-27:** after reopening at the new directory, `uv sync` alone was
NOT enough — `.venv/bin/*` script shebangs still named the dead llm-dict path
("Failed to spawn: pytest"). Fix: `rm -rf .venv && uv sync --all-groups`. Verified
afterwards from ~/github/bf39l/vocabloom: ruff + pyright clean, 299 green ×3, and
BOTH launch paths boot (`uv run python -m vocabloom --demo` and the `vocabloom`
console script). Lesson: moving a checkout invalidates venv script shebangs; a
plain uv sync checks package metadata but does not rewrite them.

Related: [[m3-status]], ADR-0004 amendment 2

## Bookmark rename + tab order (user decision 2026-12-27)

**Why:** User renamed the favourites collection user-facing to "Bookmark" and
fixed tab order Lookup | Bookmark | Compose. Internal identifiers (FavouriteItem,
_favourite_button, worker signals, migrations) intentionally keep the old name —
the rename is UI-surface only; docs/ADR-0003 remain the historical record.

**How to apply:** Every user-visible string renamed: tab label, tree root node,
button "☆ Bookmark"/"★ Bookmarked", picker root action, status/log lines
("Bookmark 'x' moved to …"), _label_path fallback, new-label hint. Tests assert
exact order texts[:3] == ["Lookup","Bookmark","Compose"]. When renaming UI text,
grep quoted strings in ui/*.py — docstrings/comments may keep old terminology but
status/hint strings must not slip through (one did: "Favourites (root)").

Related: [[m3-status]], ADR-0005/0006, plan §11 amendments 27i/27j

## Merged single History panel (user decision 2026-12-27)

**Why:** After the Lookup-tab merge, two collapsible panels (Lookup history /
Translation history) were redundant; user asked for one.

**How to apply:** One `HistoryPanel("History")` in the Lookup tab fed by a single
set_items(items) call with kind="" (mixed mode). Rows carry a [lookup]/[translation]
tag so streams stay distinguishable; search spans both; Delete works per row on
either kind; Clear wipes BOTH kinds via worker.clear_history() (no kind arg).
Reopen routing stays kind-aware (_on_history_activate dispatches to the existing
per-kind handlers). Per-kind 200-row caps remain at repository level. Plan §11
amendment 27k records it.

Related: [[m3-status]], ADR-0003, plan amendment 2026-12-27k

## Translation echo guards (user report 2026-12-27)

**Why:** User saw "[found] Provenance: AI-generated — unverified / hello, world" —
the model echoed its input as the "translation". Reproduced against the real pinned
model with EN→ZH + thinking OFF: correct output ('你好，世界'), so the echo came from
a misconfigured direction (stale combo) or a weak remote backend. The app must never
present an echo as success regardless of cause.

**How to apply:** Two guards, both tested: `resolve_direction(text, pair)` (pure, in
ui/main_window.py) swaps mismatched script/direction pairs with a process-log line;
TranslationCoordinator returns NOT_FOUND + caveat "The model returned the input
unchanged" when draft.translation equals the normalized source, and skips caching.
Plan §11 amendment 27l records it.

**Gotcha:** when reproducing runtime bugs, drive the REAL stack (ServerManager +
ManagedProvider + PromptEngine) before theorising — five minutes of evidence beat
an hour of speculation about which config broke.

Related: [[m3-status]], plan amendment 2026-12-27l

## Typo-aware translation with disclosure (user decision 2026-12-27)

**Why:** User wants "hello, worlt" to yield a correction mention ("world may be
misspelled; model guessed hello, world") plus the translation — intelligence WITH
transparency, not silent fixing.

**How to apply:** TranslationDraft.source_corrected (optional) carries the corrected
source when the model fixed an obvious typo; templates translation/*_v2.txt state
the rule and are selected by render_translation (v1 deleted per rewrite precedent);
cache task rotated "translate"→"translate_v2" so old entries never replay under new
semantics. Coordinator composes the disclosure into result.note; format_translation_
result renders Note BEFORE translation (disclosure first). Echo guard from 27l still
applies before this mapping.

Related: [[m3-status]], plan amendment 2026-12-27m, echo-guards entry above

## Pronunciation audio UI (ADR-0007 stage B, 2026-12-27)

**Why:** Stage A built the fetcher/cache; users need audible playback with UK+US
variants and per-file license attribution visible at play time.

**How to apply:** Verified dictionary hits trigger worker.request_pronunciations →
PronunciationCoordinator (consent-gated, cache-first). pronunciation_ready signal
renders "🔊 UK"/"🔊 US" buttons in the Lookup action row; tooltip carries the
Commons license short name + artist. Playback via lazily-constructed QMediaPlayer
(QtMultimedia ships inside the PySide6 wheel — no new dependency); source is the
cached user-data/audio file, so playback works offline forever after first fetch.
audio=None (demo mode) degrades to no buttons, tested both ways.

**Gotcha:** QUrl lives in QtCore, not QtMultimedia; takeAt() returns Optional and
widget() needs a local-variable narrowing for pyright strict.

Related: [[m3-status]], ADR-0007, stage-A entry above

## Pronunciation consent surface (user decision 2026-12-27)

**Why:** Stage A gated audio behind `retrieval_enabled` (§8 web-evidence opt-in);
users who never enabled web lookup saw no speaker buttons at all ("no button" on a
verified hello hit). Wiring was proven fine — the gate was the cause.

**How to apply:** 🔊 Pronounce renders on every verified hit with zero network;
first click shows a one-time QMessageBox (Yes persists `audio_enabled=1`, its own
setting, NOT coupled to retrieval consent); decline ⇒ no request, no persistence.
Coordinator policy gate kept as defense-in-depth. Tests: prompt-then-play,
decline-makes-no-request, honest absence without coordinator.

Related: ADR-0007 amendment, stage-A/B entries above

## Audio "no sound" report + diagnostics (2026-12-27, OPEN pending user retry)

**Why:** User's FFmpeg log proved both ogg clips decode (uk+us opened cleanly) yet
nothing was heard; downloads also gave no visible progress. Offscreen tests cannot
reproduce macOS CoreAudio output, so the fix is diagnostic-first: eager QMediaPlayer
construction at window init (first click no longer races backend init), errorOccurred +
PlayingState lines in the Dictionary process log, worker `audio_feedback` signal
(fetching / ready-with-variants / none-found / failure) wired to that log, and a
"🔊 Fetching…" button state while in flight.

**RESOLVED 2026-12-27 — stale output-device binding (code fix shipped).** Evidence
chain: cached oggs contain real speech (-14.5 dB mean), system volume 38/unmuted,
Qt reaches PlayingState with full position advance and zero errors, silence on BOTH
AirPods and speakers — while `afplay` of the same file IS audible. Root cause: Qt
caches the audio output device when the backend initialises; the app launched while
idle AirPods were default and kept writing into them after the user switched system
output (afplay, a fresh process, picks the current default). Fix in `_play_audio`:
rebind via `QAudioOutput(QMediaDevices.defaultAudioOutput())` whenever the default
device id changes (cached sink + QByteArray→str key; PySide6 stubs type
`QByteArray.data()` as memoryview but it is bytes at runtime — cast required for
pyright strict). Diagnostic recipe kept: cocoa-platform QMediaPlayer states/errors/
position + `QMediaDevices.audioOutputs()`, plus an afplay A/B to split Qt from macOS.

**How to apply:** If silence is ever reported again, run that diagnostic FIRST —
it distinguishes pipeline failure (errors/stalled position) from routing (playing
into an unexpected default device) in one shot. Do not guess fixes without it.

Related: ADR-0007, stage-B + consent entries above


## Bookmark interchange: txt/json/csv now, apkg deferred (user decision 2026-12-28)

**Why:** User asked for export to text/json/apkg/csv + Anki-notes import with deck→label
mapping (`English::Gaming::xxx` → `Bookmark (root)/English/Gaming/xxx`). Stage A shipped
txt (Anki Notes-in-Plain-Text shape with `#deck column:3`), JSON, CSV and notes-format
import creating idempotent label chains. apkg deferred after sample archaeology showed
collection.anki21b packs note-type templates as binary protobuf-style blobs (unverifiable
without importing into real Anki — forbidden by repo rules) and Anki is AGPL (no schema
blob copying into this MIT repo). User chose "ship txt now, defer apkg".

**How to apply:** Round trip = Export… (.txt) → Anki File→Import; Import Anki notes… maps
deck columns back to label chains. Cards-in-plain-text unsupported in V1 (no note identity).
If apkg is ever revisited: legacy collection.anki2-only attempt first, user as verifier.

Related: stage-A commit 6c3895b, application/bookmarks.py docstring

## Anki apkg interop (user request 2026-12-28; format facts from Anki's proto)

**Why:** User asked whether we can import anki2 apkg and export for Anki. Research
from ankitects/anki open source (sparse clone, read-only — no AGPL code copied into
this MIT repo): package metadata is protobuf `PackageMetadata{version}`; LEGACY_1=1
(no meta + collection.anki2), LEGACY_2=2 (meta \x08\x02 + plain-SQLite
collection.anki21, schema V11), LATEST=3 (zstd collection.anki21b, V18). Anki's own
exporter has a legacy option and their round-trip tests exercise it → legacy-only
packages are a supported format.

**How to apply:** `infrastructure/anki/apkg.py`: read_apkg handles all three member
names (registers Anki's unicase collation; temp-file materialisation because
deserialize-on-memory fails); write_apkg emits the LEGACY shape with our own schema-11
CREATE statements + JSON col.models/col.decks (plain strings, no binary template
blobs) and honestly empty dconf/tags. Serialization MUST use conn.backup() — iterdump
yields SQL text, not a SQLite image (caught by round-trip test). Verified: user's real
sample reads 451 notes / 416+35 per deck; write→read round trip green. FINAL ACCEPTANCE
for export = one import click in the user's real Anki; if it rejects, iterate on its
error message (do not guess further format details).

Related: bookmark interchange entry above, ADR-0007-era audio entries unrelated

## Label deletion: destructive subtree + warning (user decision 2026-12-28)

**Why:** Deleting a label crashed with `UNIQUE constraint failed:
idx_favourite_label_name_per_parent` — the ADR-0003 re-parenting design collides
when a child's name matches an existing sibling under the target parent (imported
trees make this easy). User chose simpler semantics: removing a label removes all
bookmarks under it (and its sub-labels), with a confirmation warning whenever the
subtree is non-empty. Subtree deletion makes collision impossible by construction.

**How to apply:** `_delete_label_sync` deletes favourites first, then labels
DEEPEST-FIRST level by level. The deeper lesson (2026-12-28): connect() enables
foreign_keys=ON and favourite_labels.parent_id carries ON DELETE SET NULL — deleting
a subtree in ONE statement re-parents children to NULL mid-statement via the FK
cascade, so a child named like an existing top-level label violates the unique index.
My first "fix" (single CTE delete) still crashed on the user's DB shape (top-level
'Gaming' + English>Gaming); isolated statement tests passed only because that harness
had FK enforcement OFF. RULE: storage tests must run with production pragmas
(connect()), never a bare sqlite3.connect(). UI confirms via QMessageBox.question
with exact counts (No = default); empty labels delete silently. Worker's
_label_mutation catches ALL exceptions into favourites_error. Bookmark panes sit in a
QSplitter whose handle was stuck because the button row forced a huge minimum width;
buttons split into two rows, pane minimumWidth(0), handleWidth(6) + tooltip.

Related: ADR-0003 (superseded on deletion semantics), bookmark interchange entries

## Commit attribution trailers (user-approved 2026-12-28)

**Why:** User asked how pi/qwen agents name co-authors on GitHub, then approved the
convention for this repo: `Co-authored-by: pi <noreply@pi.dev>` plus
`Agent-Model: local/qwen4-35b-a3b`. Survey evidence: qwen-code uses a fixed product
identity (`Qwen-Coder <qwen-coder@alibabacloud.com>`, no model trailer); pi community
extensions use `pi <noreply@pi.dev>` + optional `Agent-Model: provider/id`.

**How to apply:** Append both trailers as the final block of every agent-created commit
message in this repo (documented in AGENTS.md). Do not rewrite existing history; do not
add trailers to human-only commits. If the backing model changes, update the Agent-Model
value only for new commits.

Related: [[m3-status]], AGENTS.md "Commit attribution"
