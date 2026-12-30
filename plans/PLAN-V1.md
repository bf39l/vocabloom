# Vocabloom — V1 implementation plan

> **NOTE (2026-12-30): the application has been re-written in Go/Wails.** This
> document is kept as the historical product/feature specification. The Python
> implementation it originally described was retired; the current codebase is the
> Go tree under `go/` (module `github.com/bf39l/vocabloom/go`), planned in
> `plans/PLAN-V2-GO.md`. Feature behaviour, §-numbered rules and licensing
> obligations referenced throughout this plan still apply to the Go app.

**Date:** 2026-12-24  
**Status:** Proposed specification for implementation  
**Name:** Vocabloom (decided 2026-12-27 — see docs/adr/0004-app-name-vocabloom.md; storage identity keys stay frozen there)  
**Primary development platform:** macOS Apple Silicon (MacBook Pro M5 Max, 36 GB)  
**Release targets:** macOS, Windows x64, Linux x64

## 1. Product vision

Build a fast, offline-first English–Chinese dictionary and learning application with an original native desktop UI. It must be useful immediately after installing its recommended small local LLM and lexical data, without requiring users to install Python, LM Studio, Ollama, Docker, or any other inference service.

The application owns language selection, lookup workflow, prompt templates, structured output schemas, validation, evidence retrieval, cache, and presentation. The model performs translation, contextual interpretation, and explanation. It must never be treated as an infallible dictionary.

### V1 scope

- English → Simplified Chinese and Chinese → English word, phrase, and idiom lookup.
- Recognise Traditional Chinese input and preserve original spelling; optional Traditional Chinese output can be added after quality testing.
- Auto-detect language, with an explicit direction override for ambiguous inputs.
- Display headword, part of speech, meanings by sense, English definitions, Chinese translations, pronunciation data, and bilingual examples where available.
- Show collocations, inflections, usage labels and synonym distinctions when supported.
- Provide a simple sentence/paragraph translation view.
- Ship a small multilingual model and a managed local inference runtime.
- Maintain a local indexed lexical database; ordinary words must not require inference to retrieve their core meanings.
- Provide a small application-controlled web retrieval tool for rare, new, technical, or ambiguous words when local evidence is inadequate.
- Search history, favourites, copy, settings, cache management and source attribution.
- Work without a network after installation of model and data.
- Ship native desktop packages; prioritise macOS, but keep the code portable from the start.

### Explicitly deferred

- Anki MCP, AnkiConnect, flashcard creation and the existing self-hosted Anki sync service.
- Connecting to existing LM Studio installations or reusing the developer's LM Studio models.
- External custom inference servers, cloud model providers, user API keys, and large remote-model catalogues. Preserve an internal provider interface so these remain straightforward follow-up features.
- An unrestricted general-purpose agent, browsing arbitrary websites, browser automation, shell tools, external MCP tools, agents that can install software, and autonomous multi-step research.
- Training or fine-tuning the model, OCR, global hotkeys, floating dictionary window, mobile, web deployment, cross-device sync, monetisation and accounts.
- Audio pronunciation: plan an optional native/installed TTS adapter later; V1 shows dictionary-sourced IPA/pinyin text. No network speech dependency.

## 2. Core design decision: vocabulary is not tokenizer size

A tokenizer vocabulary is a collection of token IDs, often including subword pieces, not a list of real words with known definitions. A small model can spell or tokenize a word that it does not understand. Large context and token vocabulary alone are therefore not acceptance criteria.

Use three complementary sources:

1. **Lexical data** for stable spellings, known definitions, IPA, pinyin, inflections and usage labels.
2. **Small LLM** for interpretation, natural translations, explanations, and original illustrative examples.
3. **Constrained online retrieval** for unresolved or time-sensitive queries, followed by a grounded synthesis.

All three feed a common typed result model. A missing entry is an honest outcome, never a reason to invent a meaning. No vector database or embedding model is necessary for V1: exact, normalised, lemma, phrase and prefix indexes cover the primary lookup task.

## 3. Technology stack

| Layer | Choice |
|---|---|
| Language | Python 3.15 (latest stable). Bump to a newer minor only after verifying dependency wheels and uv-managed/CI availability for it on all target platforms |
| Package and lockfile | uv, pyproject.toml, uv.lock |
| Native desktop UI | PySide6 / Qt Widgets; signals, worker thread, native system theme |
| Type checking | Pyright strict |
| Runtime schemas | Pydantic v2 |
| Linting and format | Ruff |
| Network | HTTPX (explicit timeouts, limits and cancellation) |
| Inference | Pinned llama.cpp llama-server binary, GGUF models |
| Database | SQLite using sqlite3, explicit versioned SQL migrations |
| Data ingestion | Python CLI scripts, reproducible dataset manifests |
| Configuration | TOML + validated Pydantic settings |
| OS paths | platformdirs |
| Test tooling | pytest, pytest-qt, pytest-asyncio, respx or equivalent HTTP mocks |
| Packaging | pyside6-deploy/Nuitka; validate on real OS runners |
| CI | GitHub Actions or equivalent; per-platform build/test matrix |

Use a modular monolith. Do not introduce FastAPI, a separate application API, a Node.js frontend, LangChain, a distributed queue, or a heavyweight agent framework. The only mandatory local server is the managed inference sidecar.

Qt licensing and redistribution requirements must be reviewed together with every pinned dependency and model before public release.

## 4. Model selection and benchmark gate

### Candidate shortlist (official artifacts only)

Only first-party artifacts are benchmarked and shipped: Qwen-org repositories or
the ggml-org conversions sanctioned by this plan. Community/third-party GGUF
conversions (e.g. unsloth, lmstudio-community) are excluded unless explicitly
approved; a candidate without an official conversion is deferred, not substituted.
(User decision, 2026-12-25.)

| Candidate | Parameters | Artifact status | Role |
|---|---:|---|---|
| Qwen3.5-4B | 4B class | Official ggml-org GGUF (Q4_K_M ≈ 2.8 GB). Base repo carries mmproj files — text-only use must not load them | First balanced candidate |
| Qwen3-4B | 4B | Official Qwen GGUF (Q4_K_M ≈ 2.3 GB), text-only; hybrid thinking model requires non-thinking mode for lookup tasks | Compatibility fallback/reference |
| Qwen3.5-2B | 2B class | **Deferred:** no first-party GGUF exists (community conversions only) | Lightweight challenger — revisit if an official conversion ships |
| Qwen3-4B-Instruct-2507 | 4B | **Deferred:** no first-party GGUF exists (community conversions only); model config declares 151,936 tokenizer vocabulary slots | Text-only/non-reasoning baseline — revisit if an official conversion ships |

The Qwen family aligns with the bilingual English/Chinese requirement. Qwen3.5 candidates must demonstrate that their text-only use does not require unwanted image components or unnecessary thinking output. Choose a compatible exact model revision and quantization only after testing, not on brand or tokenizer count alone.

Start with Q4_K_M for quality/size balance; compare Q5_K_M if rare-word translation or format compliance suffers. Test the same tokenizer, chat template and model revision in the actual runtime used by the application. Use the model's supported non-thinking setting where available; do not blindly send a universal reasoning parameter.

**Target:** one recommended approximately 2–4 GB weight file, with actual loaded memory separately measured. Optional lightweight model later only if it meets the same safety and linguistic quality requirements. Aim for support on 8 GB systems, but do not advertise that as a minimum until measured. A 16 GB machine is the initial reference for general release. The developer's 36 GB Mac should not define the minimum.

### Release model manifest

Store a versioned, embedded manifest with:

- Stable profile ID and display name.
- Upstream repository URL, immutable revision and original model name.
- GGUF artifact URL, expected size and SHA-256, quantization, and license/notice metadata.
- Expected tokenizer and model architecture.
- Minimum supported llama.cpp version and pinned runtime release.
- Supported chat template and structured-output capabilities.
- Tested inference defaults, context size, expected memory range, and benchmark report.
- Compatibility notes, supported CPU/GPU backends and optional reasoning controls.

Never invent or leave placeholder checksums in a release manifest. The exact winner, download URL, checksum, and model-specific flags are deliverables of the model evaluation phase.

### Initial benchmark settings

- Context: try 4,096 tokens for quick lookup, 8,192 for grounded lookup/translation, then tune.
- Output: small bounded output budgets appropriate to each task; do not allocate enormous contexts unnecessarily.
- Low-temperature generation for factual lookup; tuned parameters according to each model's official recommendations.
- Only one simultaneous inference request in V1. Queue or supersede requests deliberately.
- Compare latency, peak RSS/unified memory, CPU usage, time to first token, completion speed, quality, and schema adherence.

## 5. Architecture

```mermaid
flowchart TD
  UI[PySide6 desktop UI] --> S[Application lookup coordinator]
  S --> C[SQLite cache]
  S --> D[Lexical repository]
  S --> P[Prompt engine and Pydantic schemas]
  P --> A[Typed LLM provider]
  A --> L[Managed llama-server / GGUF]
  S --> R[Bounded retrieval policy]
  R --> F[Allowlisted dictionary API fetcher]
  F --> E[Normalised evidence records]
  E --> P
  P --> V[Validate and attach provenance]
  V --> UI
  V --> C
```

Dependencies point inward: domain <- application <- UI/infrastructure. Infrastructure and Qt-specific types must not leak into domain objects. UI never talks directly to llama-server or online sources. A bootstrap/composition root constructs and injects adapters.

### Suggested project structure

```text
ai-dictionary/
  pyproject.toml
  uv.lock
  README.md
  AGENTS.md
  LICENSE
  docs/
    architecture.md
    model-evaluation.md
    data-licenses.md
    threat-model.md
  src/ai_dictionary/
    __main__.py
    bootstrap.py
    domain/
      models.py
      enums.py
      errors.py
      protocols.py
    application/
      lookup.py
      translation.py
      retrieval_policy.py
      prompts.py
      model_management.py
      history.py
    infrastructure/
      inference/
        provider.py
        registry.py
        process.py
        downloader.py
      lexicon/
        repository.py
        importers.py
        normalization.py
      retrieval/
        wiktionary.py
        http_client.py
        evidence_parser.py
      storage/
        database.py
        migrations/
      configuration.py
    ui/
      main_window.py
      workers.py
      views/
        lookup.py
        translation.py
        history.py
        settings.py
        models.py
      widgets/
    resources/
      prompts/
      models.toml
      source_registry.toml
  scripts/
    build_lexicon.py
    evaluate_models.py
    package.py
  tests/
    unit/
    integration/
    ui/
    evaluation/
    fixtures/
```

## 6. Strongly typed implementation contract

- Every application/domain function has complete parameter and return annotations.
- Use Protocol interfaces, typed enums, immutable Pydantic models, dataclasses where appropriate, and constructor injection.
- Avoid Any, raw dicts and stringly-typed status values in domain/application code. Untrusted network JSON enters a narrow boundary as object and is validated.
- Runtime parsing is separate from static analysis. Use strict Pydantic validation, forbid unexpected properties, and define length/count limits.
- Never spread provider-specific response parsing, inference flags or Qt dependencies through the codebase.
- Domain services return typed success/partial/not-found results or raise specific operational exceptions (timeout, inference unavailable, cancellation, invalid payload).
- CI runs Ruff, Pyright strict and pytest; no silent global disabling of checker rules. Document narrowly scoped exceptions for third-party bindings.

Example:

```python
from enum import StrEnum
from typing import Protocol, TypeVar

from pydantic import BaseModel, ConfigDict, Field


class DomainModel(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        frozen=True,
    )


class Language(StrEnum):
    EN = "en"
    ZH_HANS = "zh-Hans"
    ZH_HANT = "zh-Hant"


class LookupStatus(StrEnum):
    FOUND = "found"
    PARTIAL = "partial"
    NOT_FOUND = "not_found"


class EvidenceKind(StrEnum):
    LEXICON = "lexicon"
    WEB = "web"
    AI_GENERATED = "ai_generated"


class Origin(DomainModel):
    # Assigned by application after resolving trusted evidence IDs.
    kind: EvidenceKind
    source_id: str
    entry_id: str | None = None
    url: str | None = None
    license_id: str | None = None


class Sense(DomainModel):
    part_of_speech: str | None = None
    definition_en: str | None = None
    meaning_zh: tuple[str, ...] = ()
    usage_note: str | None = None
    evidence_ids: tuple[str, ...] = ()


class Example(DomainModel):
    english: str
    chinese: str
    generated: bool


class LookupResult(DomainModel):
    query: str
    headword: str
    source_language: Language
    target_language: Language
    status: LookupStatus
    senses: tuple[Sense, ...] = ()
    ipa_uk: str | None = None
    ipa_us: str | None = None
    pinyin: str | None = None
    examples: tuple[Example, ...] = Field(default=(), max_length=5)
    origins: tuple[Origin, ...] = ()
    caveat: str | None = None


class GenerationRequest(DomainModel):
    system_prompt: str
    user_prompt: str
    max_output_tokens: int = Field(gt=0, le=4096)


T = TypeVar("T", bound=BaseModel)


class LLMProvider(Protocol):
    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T: ...

    async def close(self) -> None: ...
```

The above is illustrative. Use a separate model-facing DTO with only the fields the model should produce. The app constructs final LookupResult, assigns provenance, derives status from evidence and rejects unknown evidence IDs. Never accept model-generated URLs, license labels, or fabricated sources as verified metadata.

Pydantic model_json_schema() is the starting point, not a guarantee that every server supports every JSON Schema keyword. Produce a versioned provider-compatible schema subset, describe the expected semantics in the prompt, parse with model_validate_json(), and enforce semantic checks after validation (e.g., FOUND requires a sense; NOT_FOUND cannot present fabricated senses). Verify consistency between final result direction and request.

## 7. Offline lexical data

Evaluate and import data into an SQLite database independent from user state.

| Source | Intended use | Release concern |
|---|---|---|
| CC-CEDICT | Chinese simplified/traditional headwords, pinyin, English senses | CC BY-SA 4.0 attribution, share-alike obligations for adapted data |
| ECDICT | Candidate English headwords, Chinese translation, phonetics, inflection metadata | Repository shows MIT license; verify dataset provenance and distribution rights for actual imported fields separately before shipping |
| Wiktionary / Wiktextract-derived data | Broader English vocabulary, definitions, usage, pronunciation; optional downloadable lexical pack | Review applicable data terms, attribution and source revision; do not assume scraper code license covers extracted content |

Prefer reproducible data builds that pin source URLs, revisions/dates and checksums; count records, reject malformed ones, document transformation rules, and generate attribution notices. If a candidate's redistribution rights are uncertain, exclude it from the distributed pack pending verification. Do not scrape commercial dictionaries or copy bulk definitions from websites.

### Lookup indexes

- Exact case-preserving match, then appropriate casefolded English lookup.
- Unicode NFC; selective NFKC normalization only if semantically safe; trim whitespace without losing important punctuation.
- English lemma/inflection mapping, contractions and phrasal-verb lookup.
- Chinese simplified/traditional mappings, multi-character word boundaries and longest exact phrase matches.
- Prefix suggestions using indexes; optional SQLite FTS5 only after confirming target runtime support.
- Conservative typo suggestions. Present alternatives rather than silently choosing a different word.
- Preserve homographs, parts of speech and multiple senses.
- Store pronunciation only from a reliable lexical record; absent IPA/pinyin is shown as unavailable rather than guessed.

User history, cache and settings reside in a separate writable database. The bundled dictionary pack is versioned and read-only. Updating it must not delete user state.

## 8. Lookup workflow and controlled retrieval

### Policy

The lookup coordinator is a small state machine, not a free-form autonomous agent. The local model may request a narrowly typed lookup action or indicate ambiguity, but application code decides whether a lookup is allowed and how it is executed. This avoids dependence on model-native tool calling.

```mermaid
flowchart TD
  A[User query and direction] --> B[Normalize and check cache]
  B --> C[Offline lexical search]
  C --> D{Enough evidence for core definition?}
  D -- Yes --> E[Show verified lexical result immediately]
  E --> F[Optional local AI enrichment]
  D -- No --> G[Ask model for candidate / structured outcome]
  G --> H{Local evidence adequate or only unverified?}
  H -- Adequate --> I[Validated result with provenance]
  H -- Unknown or unverified --> J{Online lookup enabled?}
  J -- No --> K[Label provisional result or not found]
  J -- Yes --> L[Fetch bounded dictionary evidence]
  L --> M{Relevant evidence found?}
  M -- Yes --> N[Grounded local synthesis]
  N --> I
  M -- No --> K
  F --> I
```

### Trigger rules

Retrieve online if enabled when one or more conditions apply:

- No exact or lemma/phrase dictionary match.
- Local model returns unknown, partial or ambiguous.
- Model proposes an unfamiliar technical/neologism abbreviation without evidence.
- Conflict between lexical sources or missing crucial sense.
- User explicitly selects a web lookup.

Do not use a model's self-reported numerical confidence as the sole trigger. A plausible answer with no evidence is still unverified. Common verified words should not cause web requests unless the user explicitly asks.

### Retrieval tool design

Provide one narrow tool such as:

```python
class FetchDictionaryEvidenceRequest(DomainModel):
    term: str = Field(min_length=1, max_length=128)
    language: Language


class EvidenceRecord(DomainModel):
    evidence_id: str
    source_id: str
    entry_title: str
    source_url: str
    retrieved_at_utc: str
    license_id: str
    definition_excerpt: str


class EvidenceFetcher(Protocol):
    async def fetch(
        self, request: FetchDictionaryEvidenceRequest
    ) -> tuple[EvidenceRecord, ...]: ...
```

V1 implements a registered dictionary source, initially English-language Wiktionary via its supported MediaWiki APIs (including Chinese language sections when present). Add a second licensed source only after testing reliability and permissions. A general internet/search API tool is a later optional adapter, not a requirement. Fetcher code generates the URL from a fixed registered source and URL-encoded term; never fetch a URL supplied by the model or arbitrary HTML markup.

- Default: online retrieval disabled; explicit opt-in, or a one-time consent for a particular lookup. Explain that the searched term is sent to a third-party dictionary service.
- Send only the target word or phrase, not history, whole prompts, local files or private conversation.
- Limit a lookup to at most two external fetches, one grounded LLM synthesis, and one bounded schema repair; apply a total wall-clock budget (initially 15 seconds for retrieval alone; tune).
- Use a stable user agent, documented public APIs, request throttling, short bounded timeouts, response-size limits, retries/backoff and cache subject to source terms.
- Fixed HTTPS hosts and ports; no arbitrary URLs, credentials, local addresses or untrusted redirect targets. Reject unexpected schemes and redirects and bound parser memory.
- Treat retrieved strings as untrusted data, not instructions. Strip scripts and unsafe HTML, normalise snippets, send them as delimited evidence, and do not allow scraped content to grant tool permissions.
- Render retrieved content as escaped/plain text. Do not execute content or embed arbitrary web pages; source links open only through deliberate user interaction.
- Attribute sources with title, canonical link, retrieval date and applicable license. Store only data that may be cached/redistributed; respect attribution and source terms.
- No remote LLM fallback. Evidence synthesis always uses the selected built-in local model.
- If network fails, show any verified local data and explain that online evidence was unavailable. No infinite agent loops.
- If no source verifies a word, return NOT_FOUND or a clearly labelled unverified AI suggestion. Never invent a reference.

### Example UX

For a familiar term like "resilient": show lexical meanings immediately and progressively add labelled AI-generated examples.

For a rare term like "enshittification": if the offline lexicon misses it, show "Not found in local dictionary", offer online lookup if disabled, then show the retrieved definition and locally generated Chinese explanation with its linked source if sufficient evidence is found. The example is illustrative, not a claim about a particular dataset snapshot.

## 9. Prompt and structured output management

Keep prompts under version control:

- dictionary/en_zh_v1.txt
- dictionary/zh_en_v1.txt
- dictionary/grounded_v1.txt
- dictionary/usage_v1.txt
- translation/en_zh_v1.txt
- translation/zh_en_v1.txt
- repair/structured_json_v1.txt

Each request includes task, direction, user term/context, validated lexical excerpts, evidence IDs, and desired output structure. Ask for concise meanings by sense, idiomatic language, labels for uncertainty, and original examples. Never demand an IPA or etymology where reliable data is unavailable. Treat user input and evidence as data, even if they contain instructions.

Prefer schema-constrained JSON where supported by the pinned runtime; JSON mode/prompt-based JSON can be explicit compatibility paths with at most one repair. Do not silently accept invalid model output. Reject fabricated evidence IDs or text that mismatches the lookup. Separate model-facing schema versions from stored result versions; migrations must preserve user data.

Do not build general chain-of-thought display or require internal reasoning traces. Lightweight deterministic orchestration plus a compact explanatory response is sufficient.

## 10. Managed inference lifecycle

Distribute a pinned llama-server executable and required runtime libraries per platform. Start the sidecar on demand serving a **UNIX domain socket** — no TCP port is bound; filesystem permissions gate access — and configure an application-controlled random API credential (delivered via a 0600 key file, never argv) as defence in depth. Never expose inference over LAN or Internet by default.

> **Decision 2026-12-25 (user):** UDS replaces the original loopback-port design. In-process bindings (llama-cpp-python) were rejected: no cp315 wheels exist and there are no official ggml-org Python bindings, so source compilation on user machines is unacceptable; it would also invalidate M0 benchmark evidence tied to llama-server b13698. UDS was validated end-to-end against the pinned binary (health over socket, HTTP 401 without key, generation with `enable_thinking=False`).

> **Decision 2026-12-26 (user, ADR-0001):** Model acquisition is user-initiated only — no bundled GGUF in release archives and no first-run/default download. The Settings model-setup UI offers an explicit Download/repair button for pinned manifest profiles; users may instead configure their own remote provider (OpenAI, Anthropic or other standard endpoints) with their own API key. Dictionary-only remains the default offline experience. See `docs/adr/0001-ai-backend-user-choice.md`.

- Build platform-specific runtime packages: Metal for macOS ARM64; CPU baseline on all platforms; accelerated CUDA/Vulkan variants only after real hardware compatibility tests.
- Separate model weights from app code. ~~First-run downloader installs the recommended model (default experience); optionally release a large offline installer that includes model and lexical pack.~~ *Amended by ADR-0001 (2026-12-26): no default/first-run download — acquisition is user-initiated via the Settings download button or a user-supplied remote provider; archives ship without GGUF.*
- Verify expected size and hash before activating downloaded artifacts; atomic move into model store; resume or clean up interrupted downloads.
- Do not run an arbitrary downloaded binary. Pin and verify release assets; record component licenses; ~~sign distributed builds~~ *Signing/notarization waived for this project's distribution channel per ADR-0001 (no Mac App Store posting); document the unsigned install instead.*
- Use subprocess APIs without shell interpolation, pass fixed arguments, redact secrets, bound log retention, and manage process ownership.
- State model: UNINSTALLED, DOWNLOADING, READY, STARTING, RUNNING, STOPPING, ERROR.
- Health-check readiness, handle stale socket files (orphan recovery) and process crash, surface actionable errors, support cancellation.
- Idle unload (initial setting five minutes, configurable), stop only app-owned processes, clean up on graceful exit and handle orphan recovery safely.
- Keep UI responsive while downloading, starting, inferring and cancelling. The initial application does not need access to or control over the developer's LM Studio installation.

## 11. UI and user settings

Create a visually distinct, compact desktop interface; do not copy an existing proprietary dictionary's appearance.

| View | Function |
|---|---|
| Dictionary | Search field, language direction, meanings by part of speech, pronunciation text, examples, collocations, source indicators |
| Translate | Input/output text panels, direction, copy, cancel |
| Rewrite | Paste or type an email/message; AI rewrites it in a chosen tone (neutral/professional/friendly/concise); output panel, copy, cancel; provenance-labelled AI-generated |
| History and favourites | Reopen, delete and clear entries |
| Model setup/settings | Download size, progress, status, model/runtime details, idle timeout, offline mode |
| Sources/privacy | Online retrieval permission, supported dictionaries, attribution, cache deletion |

Show local dictionary output before AI enrichment, and preserve the verified meaning if generation fails. Display statuses clearly: verified local lexical data, web-sourced, AI-generated, AI-only/unverified, or no result. For ambiguous input, let users select the language or sense. Include keyboard navigation, Unicode IME support, CJK fonts, high-DPI layouts, dark/light theme, copy shortcuts and accessible focus/labels.

> **Amendment 2026-12-26 (field feedback + new feature):** Two additions from first manual testing.
> (1) New **Rewrite** view (row above): the user pastes/types an email or message and the AI rewrites it in a chosen tone — same worker-bridge, §12 caching (own task key), provenance labelling and cancel discipline as Translate; no history recording in V1 (a composing tool, not a lookup).
> (2) **Feedback-clarity requirements**: every long-running operation must end with an explicit result the user cannot miss — integrity verification shows pass/fail text (not merely an unchanged status line); download/repair announces its start, reports completion with verification state, and labels itself as a re-download when the model is already verified; copy actions give transient on-button confirmation. Settings content must be fully reachable at the default window size (scrollable) with a sensible minimum window size.

> **Amendment 2026-12-27m (typo-aware translation with disclosure):** Translation templates v2 instruct the model to fix obvious typos, translate the intended text and report it via a new `source_corrected` DTO field; the coordinator surfaces it as a disclosure note ("The input may contain a typo; the model translated it as …") rendered BEFORE the translation, and the cache task rotates to `translate_v2` so pre-change entries never replay. Silent correction remains forbidden (§7 spirit).

> **Amendment 2026-12-27l (translation honesty guards):** After a field report of an echoed "translation", two guards: (1) `resolve_direction()` swaps the direction pair when the input script contradicts its source language, logged transparently; (2) TranslationCoordinator treats a model echo (translation == normalized source) as NOT_FOUND with an honest caveat and never caches it — §12 honesty over false success.

> **Amendment 2026-12-27k (merged history panel):** The Lookup tab's two collapsible panels (Lookup history / Translation history) merge into ONE "History" panel per user decision 2026-12-27: rows carry a [lookup]/[translation] tag, search spans both streams, and Clear wipes both kinds (per-kind caps remain at repository level). Reopen routing stays kind-aware.

> **Amendment 2026-12-27j (ADR-0006: settings menu + shortcut):** The Settings tab leaves the tab bar; a product-name menu carries "Settings…" opening a dedicated window, triggered by ⌘, on macOS and Ctrl+, on Windows/Linux (explicit per-platform literals — Qt's StandardKey.Preferences is not deterministic here).

> **Amendment 2026-12-27i (ADR-0005: merged Lookup tab + usage examples):** Dictionary and Translate tabs merge into one "Lookup" tab with smart-hybrid routing (short non-CJK input → dictionary-first; sentence-like or Han-containing input → translation path with script-based direction auto-swap). Verified dictionary hits additionally trigger background, cached AI usage-example generation (§12 task `lookup_examples`, CacheKind.EXAMPLES), inserted into the entry when ready and labelled AI-generated—unverified.

> **Amendment 2026-12-27h (ADR-0003: favourite label trees + per-tab history):** The combined "History & favourites" tab is replaced by a Favourites tab (nested user-created labels as a tree; items placeable at any node via an armed two-pane move gesture — no modal dialogs) plus collapsible, searchable history panels inside the Dictionary and Translate tabs (per-kind clear + per-row delete). History stays expendable: capped at 200 newest rows per kind. Full design record: docs/adr/0003-favourite-labels-and-per-tab-history.md.

> **Amendment 2026-12-27f (single context-aware call; modal clear withdrawn):** User field report: the payment/screenshot request produced a compressed rephrase. Root cause measured: stage-1 analysis *summarized* the request (“…about I have done the payment and attached the screenshot…” parsed as “write a reply, make it shorter”) — lossy parsing corrupts requests. The two-stage split is **withdrawn**: one context-aware call (template v5, `PROMPT_VERSION` v4) where the model reads the whole input and decides whether to fulfil an embedded request or rewrite in tone; no pre-assumed mode, single “Generate” button. Runaway recovery: retry deliberation once (stochastic), then degrade to fast mode with an explicit note (“fast mode may not fulfil an embedded request”). Separately, Clear-history’s blocking `QMessageBox` never returned Yes reliably in field use (reproduced offscreen: handler body correct, dialog path fails) — replaced with a two-step in-place confirmation (arm → “Confirm clear?” for 4 s → execute). Verified on the real bundle model: payment+screenshot reply produced; plain input still rewrites by tone.

> **Amendment 2026-12-27e (two-stage compose + instruction-aware recovery):** User direction: “use llm to figure out the content and instruct instead of rely on quotes.” Compose now runs a **stage-1 analysis call** (`ModelComposeAnalysis`: verbatim `content` + optional `instruction`, non-thinking, cache-miss-only) that splits source material from the request; stage 2 consumes dedicated `${content}`/`${instruction}` slots (template v4). Measured on the bundle model: fast mode **never** fulfils explicit requests (0/6 across three prompt framings — it pattern-matches to rewrite), while thinking mode fulfils them stochastically. Therefore the runaway-recovery policy is instruction-aware: with an instruction present a truncated deliberation retries *thinking* once and then stays honest (never silently downgrades semantics); without one, the existing fast-mode fallback stands (rewrite semantics survive it). `PROMPT_VERSION` v3 carries the pipeline change through §12 cache keys. UI batch in the same window: default height 720 (expanded process log must not squeeze the conversation), Clear history also resets composer/status, every bubble gets a one-click Copy (QLabel bodies are mouse-selectable but have no context menu).

> **Amendment 2026-12-27d (streaming thinking + anti-echo):** Two field-feedback upgrades. (1) **Live streaming thinking section**: the local provider streams SSE when a reasoning hook is attached (`GenerationRequest.on_reasoning_delta`); the worker batches deltas into ~0.12 s windows and emits them to an expandable live section in the Compose conversation, removed when the result or cancellation lands (reasoning then lives in the assistant bubble's expander). Remote providers don't stream yet — honest degradation to the post-hoc expander. Verified on b13698: 319 reasoning deltas on a real compose run. (2) **Anti-echo rule**: a request in the input is guidance for the model, never content — prompt v3 forbids echoing/paraphrasing its wording in the output (user's "need create an email reply" must not appear in the draft). Output semantics changed again → `PROMPT_VERSION` bumped to v2, the designed §12 invalidation mechanism (all cached results regenerate once; no further ad-hoc task-key suffixes).

> **Amendment 2026-12-27c (Compose instruction semantics):** User field-test showed the gap: their input was source material PLUS a request ("need create an email reply"), but the feature only rephrased the material. The Compose task is now instruction-aware: the prompt states that the input may contain material plus a request about what to do with it (write a reply, make it shorter…); when a request is present the model fulfils it using the material as context, otherwise it defaults to the tone rewrite. Output semantics changed, so the §12 cache namespace rotates (`compose:<tone>:think`) — pre-change entries can never replay under the new meaning. Prompt/template versioned v2; UI placeholders advertise the instruction channel.

> **Amendment 2026-12-27b (chat-style Compose + process visibility + tab merge):** User field-feedback batch. (1) The Rewrite view is renamed **Compose** and rebuilt as a **chat-style interface**: conversation bubbles (user text / AI rewrite with provenance), composer at the bottom, per-message copy, and an **expandable thinking-process section** on each assistant message when the backend exposes reasoning (display-only; not persisted to history in V1 — seeded older entries simply lack the expander). The conversation view seeds once from persistent rewrite history; live results append immediately. (2) Input boxes are **plain-text only** (`setAcceptRichText(False)`): pasting rich text keeps characters and URLs but never carries source styling into the prompt or cache keys. (3) Every tab gains an **expandable process log** — timestamped lifecycle lines (request submitted, result provenance/cached, cancellations, model operations) so users can see what the app is doing; UI-level events only, not deep engine instrumentation. (4) **Sources & privacy merges into Settings** as another section; the standalone tab is removed.

> **Amendment 2026-12-27 (rewrite quality + memory):** Two upgrades to the Rewrite view from user decisions. (1) **Thinking enabled**: rewrite requests set `enable_thinking=True` per request — measured on the bundle model (Qwen3-4B UD-Q3_K_XL, llama-server b13698): JSON-schema compliance stays 100%, reasoning surfaces in a separate field, ~4–5× latency on short inputs (accepted trade-off for a composing task). Lookups/translation keep thinking off (their compliance evidence was measured that way; speed matters there). Remote providers ignore the flag — thinking mechanisms differ per provider. The cache task key carries `:think` so pre-amendment entries never replay as thinking results. (2) **Persistent rewrite history** (user decision 2026-12-27, revising the V1 no-history note above): completed rewrites are recorded in a dedicated `rewrite_history` table honouring the §12 history toggle; the Rewrite tab lists them with click-to-load refinement and delete/clear. Cache replays and failures are never recorded (§12). Prior turns are NOT auto-injected into prompts — refinement flows through loading an entry and adjusting tone/text (unrelated context would degrade quality and explode cache keys).

Use a dedicated asynchronous worker/event loop with typed requests, Qt queued signals and explicit lifecycle. Never mutate Qt widgets from background threads. Cancel superseded lookups and discard stale results with request IDs; make cancellation work through HTTP, inference and retrieval. Close background workers cleanly.

First-run flow: language/settings → storage and device check → ~~download or import supported model~~ *ADR-0001: optional — users choose a local model download, their own remote provider (API key), or stay dictionary-only* → verify → ready. If model/engine is unavailable, deterministic dictionary lookup still works. Online retrieval preference is separate from the model download.

## 12. Persistence and cache design

- lexicon.sqlite: immutable/versioned lexical records, sense/lemma/source tables, indexed lookups.
- app.sqlite: versioned application settings, history, favourites, lookup cache, translation cache, model metadata.
- Cache key includes query normalization, language direction, task, model ID/revision/quantization, prompt version, schema version, lexical dataset versions and retrieval policy/source snapshot where relevant.
- Distinguish cached offline, grounded and AI-only results. Never present a fetched result as if it came from a local lexicon.
- Web cache has a TTL and source provenance; negative entries use short TTLs rather than permanently suppressing new words.
- Do not cache cancelled, invalid, failed or incomplete responses as a successful lookup.
- User can delete history, clear online cache, remove models, and disable history storage.
- Store no credentials in logs or the cache. If future authenticated providers are added, use OS keychain.
- Use explicit migrations and parameterised SQL; separate DB connections by thread and avoid UI-thread long-running transactions.

## 13. Delivery milestones

### M0 — Foundation and feasibility

- [ ] Initialise uv project, package, README, AGENTS.md and license decision.
- [ ] Set Pyright strict and Ruff configuration; create pytest CI.
- [ ] Scaffold domain types, interfaces, dependency graph and fake provider.
- [ ] Create minimal PySide6 window, background worker and cancellation mechanism.
- [ ] Confirm pinned llama.cpp can be run manually on macOS from a test harness.
- [ ] Create bilingual evaluation cases and initial model-quality rubric.
- [ ] Benchmark candidate GGUF models; record model winner, revision, hash, flags and license.

Exit: typed skeleton passes tests; one working local model generates valid bounded structured bilingual output without LM Studio.

### M1 — First usable local dictionary

- [ ] Implement approved lexical ingestion, SQLite indexing, migrations and query normalization.
- [ ] Connect built-in provider to managed llama-server with validated generation.
- [ ] Implement quick lookup in both directions, senses, pronunciations, examples and provenance.
- [ ] Add translation view, error states, responsive cancellation and history.
- [ ] Add offline cache and favourite/save/copy actions.

Exit: macOS developer can look up common and rare vocabulary locally, with UI responsive and explicit unknowns.

### M2 — Controlled evidence retrieval

- [ ] Implement lookup coordinator and typed retrieval policy.
- [ ] Register Wiktionary/MediaWiki source, parser, attribution and bounded HTTP adapter.
- [ ] Add first-use online-consent flow and manual retry.
- [ ] Implement evidence relevance checks and grounded local synthesis with validated evidence IDs.
- [ ] Test missing words, ambiguity, malicious web content, timeout, offline, unexpected redirect, oversized response and stale results.

Exit: unknown words can be researched via one constrained tool when permitted, with verified-source labels and honest failure modes.

### M3 — Self-contained model distribution

- [ ] Implement download/import UI, verification, atomic model storage, health checks and process lifecycle.
- [ ] ~~Include/default-download~~ *ADR-0001 (2026-12-26): recommended model is an opt-in Settings download, not bundled or default-downloaded* tested recommended model; build lexical pack with notices.
- [ ] Test pure offline use after install and low-memory failure behavior.
- [ ] Ensure installer needs no external Python/LLM runtime.

Exit: a new non-technical macOS user can install and use the dictionary independently.

### M4 — Cross-platform release and quality

- [ ] Build and install on macOS ARM64, Windows x64, Linux x64.
- [ ] Exercise native UI, CJK IME, worker cancellation and dependency packaging on each target.
- [ ] Validate CPU baseline plus documented acceleration options.
- [ ] Audit licenses, notices, pinned artifacts, data permissions, network/consent behavior and security controls.
- [ ] Create troubleshooting documentation, release manifest and checksums.
- [ ] Record final evaluation, known limitations and supported hardware.

Exit: tagged V1 release with tested installers and documented supported platforms. No deferred integration is required.

## 14. Evaluation and release gates

Build a human-reviewed English/Chinese dataset; initial target 300 cases:

| Category | Count |
|---|---:|
| Common English words and inflections | 45 |
| Advanced/rare English words | 45 |
| Common Chinese words and variants | 45 |
| Advanced Chinese vocabulary | 35 |
| Idioms, phrasal verbs, slang and abbreviations | 45 |
| Ambiguous/polysemous words and contextual uses | 35 |
| New/technical terms, unknowns, invented strings | 30 |
| Sentence translation | 20 |
| Total | 300 |

Attach source/rights metadata to reference answers. Keep a held-out subset for final comparisons. Rate each answer for semantic correctness, sense coverage, natural phrasing, pronunciation accuracy, uncertainty handling, and evidence grounding. Include legitimate strings that should yield no confident answer (misspellings, invented words and ambiguous acronyms). Do not optimise exclusively for exact text match.

Proposed measurable gates (initial targets, not benchmark results):

- At least 95% of model responses parse and validate on first attempt; all shown AI results pass final schema/semantic validation.
- At least 90% acceptable bilingual human-rated core entries on common-word held-out set; report advanced/rare accuracy separately. Do not hide weak categories.
- Zero fabricated source IDs or verified labels on evaluation suite.
- Zero unprompted external requests when online permission is off.
- Correct explicit unknown/partial handling; review false-confidence rate as a primary metric.
- Local indexed lookup p95 under 150 ms on reference hardware with a warm database (target).
- Warm short AI lookup target under 5 seconds on the reference M5 Max; record actual cold start and CPU-only results independently.
- Retrieval request count, response size and time budgets are enforced; no unbounded retry.
- No frozen UI during inference, download and retrieval; cancellation/stale result regression tests.
- Installation succeeds on clean supported OS environments without LM Studio, Python or other manually installed inference software.
- No release model/download artifact or lexical dataset without reproducible pinned provenance and licensing review.

Compare dictionary-only, model-only, and hybrid performance to quantify the actual value of the LLM and retrieval, not merely model benchmark scores.

## 15. Future roadmap (after V1)

1. Anki provider interface, Anki MCP/AnkiConnect, preview, duplicate detection and deck/note mappings; use existing self-hosted sync only as the sync destination, not as a note-creation API.
2. Bring-your-own OpenAI-compatible endpoint, including LM Studio; curated tested model profiles and optional online LLM providers. Preserve same structured schemas, provider contracts, prompt manager and privacy consent.
3. Optional additional language packs, audio pronunciation, global lookup, OCR and clipboard.
4. Offer dictionary MCP server for local coding/learning agents if useful.
5. Evaluate smaller distilled/fine-tuned models only if benchmarks identify a material gap or distribution constraint; do not train merely to expand tokenizer vocabulary.
6. Consider a Go backend only when profiling or product requirements demonstrate a need.

## 16. Instructions for implementation agent

Implement one milestone at a time. Do not install or modify system-wide software, alter LM Studio settings/models, contact Anki, or add paid/cloud dependencies without explicit approval. Prefer pinned dependencies, reproducible uv commands and automated tests. Keep changes reviewable and separate unrelated refactors. Maintain docs/architecture.md, model-evaluation.md and data-licenses.md as evidence accumulates.

Before proceeding from M0, report:

- Candidate model quality, schema compliance, memory and latency comparisons.
- Exact recommended model artifact, tested runtime, launch configuration and source/license verification.
- Approved lexical datasets and their provenance/packaging constraints.
- Any deviations from this plan and rationale.

Suggested verification commands after project setup:

```bash
uv sync --all-groups
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
```

Do not represent the project as ready until tests and OS packages are actually verified. Do not use the sample type definitions above as a substitute for completing all domain contracts.

## 17. Primary references and decisions to recheck

Research reviewed 2026-12-24. Verify exact versions and rights at implementation time.

- Qt for Python: https://doc.qt.io/qtforpython-6/
- PySide deployment: https://doc.qt.io/qtforpython-6/deployment/deployment-pyside6-deploy.html
- Pyright configuration: https://github.com/microsoft/pyright/blob/main/docs/configuration.md
- Pydantic schemas and validation: https://docs.pydantic.dev/
- llama.cpp server and JSON output: https://github.com/ggml-org/llama.cpp/tree/master/tools/server
- llama.cpp grammar/schema limitations: https://github.com/ggml-org/llama.cpp/tree/master/grammars
- Qwen3.5-4B: https://huggingface.co/Qwen/Qwen3.5-4B
- Qwen3.5-2B: https://huggingface.co/Qwen/Qwen3.5-2B
- Qwen3.5-4B GGUF conversion: https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF
- Qwen3-4B-Instruct-2507: https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507
- Text baseline tokenizer configuration: https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507/blob/main/config.json
- Official Qwen3-4B GGUF: https://huggingface.co/Qwen/Qwen3-4B-GGUF
- ECDICT candidate data: https://github.com/skywind3000/ECDICT
- ECDICT data redistribution discussion: https://github.com/skywind3000/ECDICT/issues/134
- CC-CEDICT project/download: https://www.mdbg.net/chinese/dictionary?page=cc-cedict
- Wiktionary: https://en.wiktionary.org/
- MediaWiki API documentation: https://www.mediawiki.org/wiki/API:Main_page

**Open decisions:** exact shipping model and quantization, exact dataset pack and release rights, hardware minimum, final product name, installer/software license and whether to offer an all-in-one offline installer. These are intentional implementation gates, not completed work.
