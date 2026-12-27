"""Versioned prompt templates and the application-side prompt engine (plan §9).

Templates live under ``resources/prompts`` and are addressed by versioned file
name. User input and evidence are always treated as data, never instructions.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from importlib.resources import as_file, files
from string import Template

from ai_dictionary.domain.enums import Language
from ai_dictionary.domain.models import EvidenceRecord, GenerationRequest

#: Fixed role/system instruction shared by lookup generations (v1).
SYSTEM_PROMPT_V1 = (
    "You are a bilingual English-Chinese dictionary assistant running offline on the user's "
    "device. Answer only about the given term. If you do not know it, return an empty senses "
    "list; never invent meanings, pronunciations or sources. Respond with JSON matching the "
    "requested schema and nothing else."
)

#: Prompt template lineage — part of every §12 cache key. Bump when any
#: shipped template changes semantics.
#: Bumped to v3 (2026-12-27): compose gained a stage-1 LLM analysis that splits
#: content from instruction; §12 cache keys carry this version, so every cached
#: result regenerates once under the new pipeline (the designed invalidation
#: mechanism — no ad-hoc task-key suffixes).
PROMPT_VERSION = "v4"

#: Bounded output budget for a single word lookup (plan §4: small bounded budgets).
LOOKUP_MAX_OUTPUT_TOKENS = 512

#: Fixed role/system instruction shared by translation generations (v1).
TRANSLATION_SYSTEM_PROMPT_V1 = (
    "You are a bilingual English-Chinese translation assistant running offline on the user's "
    "device. Translate the given text faithfully and naturally between English and Chinese. "
    "Preserve proper nouns, numbers and code-switching where appropriate; do not add "
    "commentary beyond an optional brief note. Respond with JSON matching the requested "
    "schema and nothing else."
)

#: Bounded output budget for a single sentence/paragraph translation.
TRANSLATION_MAX_OUTPUT_TOKENS = 1024

#: v5 (amendment 2026-12-27f): single context-aware call — the model reads the
#: whole input (material plus any embedded request) and decides what to produce.
#: The stage-1 parse split was withdrawn after a measured lossy-parse failure.
REWRITE_SYSTEM_PROMPT_V5 = (
    "You are a writing assistant that handles user-supplied emails and messages on the "
    "user's device. Read the whole input with attention to its context and produce "
    "exactly what it calls for: fulfil any embedded request using the material as "
    "context, or rewrite in the requested tone when there is none. The request itself "
    "is guidance for you, never content: do not echo, quote or paraphrase its wording "
    "in the output. Preserve meaning, intent, names, numbers and quoted material; "
    "never add facts or claims beyond an optional brief note about what changed. "
    "Respond with JSON matching the requested schema and nothing else."
)

#: Bounded output budget for one email/message rewrite. Raised from 2048 after
#: a measured failure (2026-12-27): with thinking ON, deliberation can consume
#: the entire budget (finish=length, empty content) on inputs the model finds
#: unusual — 4096 leaves room for reasoning plus the JSON answer.
REWRITE_MAX_OUTPUT_TOKENS = 4096

#: Bounded budget for the background usage-example task (ADR-0005): a handful
#: of short bilingual sentences; deliberation is OFF for this task.
EXAMPLES_MAX_OUTPUT_TOKENS = 1024


@functools.cache
def _load_template(name: str) -> Template:
    resource = files("ai_dictionary").joinpath("resources", "prompts", name)
    with as_file(resource) as path:
        return Template(path.read_text(encoding="utf-8"))


class PromptEngine:
    """Renders versioned prompt templates into bounded generation requests."""

    def render_lookup(
        self, *, term: str, source_language: Language, target_language: Language
    ) -> GenerationRequest:
        """Build the word-lookup request for a supported direction.

        Raises ``ValueError`` for unsupported directions; Traditional Chinese
        output is deferred until quality testing (plan §1).
        """
        if source_language is Language.EN and target_language is Language.ZH_HANS:
            template_name = "dictionary/en_zh_v1.txt"
        elif (
            source_language in (Language.ZH_HANS, Language.ZH_HANT)
            and target_language is Language.EN
        ):
            template_name = "dictionary/zh_en_v1.txt"
        else:
            raise ValueError(
                f"unsupported lookup direction {source_language!s} -> {target_language!s}"
            )

        user_prompt = _load_template(template_name).substitute(
            term=term,
            source_language=str(source_language),
            target_language=str(target_language),
        )
        return GenerationRequest(
            system_prompt=SYSTEM_PROMPT_V1,
            user_prompt=user_prompt,
            max_output_tokens=LOOKUP_MAX_OUTPUT_TOKENS,
        )

    def render_examples(self, *, term: str, target_language: Language) -> GenerationRequest:
        """Build the background usage-example request (ADR-0005).

        Monolingual-source task: examples are anchored on an English headword,
        so no source direction is fabricated in the cache key.
        """
        user_prompt = _load_template("dictionary/examples_v1.txt").substitute(
            term=term,
            target_language=str(target_language),
        )
        return GenerationRequest(
            system_prompt=SYSTEM_PROMPT_V1,
            user_prompt=user_prompt,
            max_output_tokens=EXAMPLES_MAX_OUTPUT_TOKENS,
        )

    def render_translation(
        self, *, text: str, source_language: Language, target_language: Language
    ) -> GenerationRequest:
        """Build the sentence-translation request for a supported direction.

        Raises ``ValueError`` for unsupported directions; Traditional Chinese
        output is deferred until quality testing (plan §1).
        """
        if source_language is Language.EN and target_language is Language.ZH_HANS:
            template_name = "translation/en_zh_v1.txt"
        elif (
            source_language in (Language.ZH_HANS, Language.ZH_HANT)
            and target_language is Language.EN
        ):
            template_name = "translation/zh_en_v1.txt"
        else:
            raise ValueError(
                f"unsupported translation direction {source_language!s} -> {target_language!s}"
            )

        user_prompt = _load_template(template_name).substitute(
            text=text,
            source_language=str(source_language),
            target_language=str(target_language),
        )
        return GenerationRequest(
            system_prompt=TRANSLATION_SYSTEM_PROMPT_V1,
            user_prompt=user_prompt,
            max_output_tokens=TRANSLATION_MAX_OUTPUT_TOKENS,
        )

    def render_rewrite(
        self,
        *,
        text: str,
        tone: str,
        enable_thinking: bool | None = None,
        on_reasoning_delta: Callable[[str], None] | None = None,
    ) -> GenerationRequest:
        """Build the context-aware compose request (plan §11 amendment 2026-12-27f).

        The caller validates ``tone`` against the supported set; the template
        keeps the user's whole input delimited and lets the model decide from
        context whether to fulfil an embedded request or rewrite in tone.
        ``enable_thinking`` is a per-request override for hybrid local models
        (amendment 2026-12-27); remote providers ignore it.
        """
        user_prompt = _load_template("rewrite/v5.txt").substitute(text=text, tone=tone)
        return GenerationRequest(
            system_prompt=REWRITE_SYSTEM_PROMPT_V5,
            user_prompt=user_prompt,
            max_output_tokens=REWRITE_MAX_OUTPUT_TOKENS,
            enable_thinking=enable_thinking,
            on_reasoning_delta=on_reasoning_delta,
        )

    def render_grounded_lookup(
        self,
        *,
        term: str,
        source_language: Language,
        target_language: Language,
        evidence: tuple[EvidenceRecord, ...],
    ) -> GenerationRequest:
        """Grounded synthesis request (plan §8/§9): the model explains a term
        using ONLY retrieved evidence, delivered as delimited untrusted data.

        Evidence IDs travel with each block so provenance can be validated;
        attribution itself is assigned by the application layer, never the model.
        """
        if not (source_language is Language.EN and target_language is Language.ZH_HANS):
            raise ValueError(
                f"unsupported grounded direction {source_language!s} -> {target_language!s}"
            )
        blocks = [
            f"[{rec.evidence_id}] {rec.entry_title} — {rec.source_url}\n"
            f"(retrieved {rec.retrieved_at_utc}; license {rec.license_id})\n"
            f"{rec.definition_excerpt}"
            for rec in evidence
        ]
        user_prompt = _load_template("dictionary/grounded_v1.txt").substitute(
            term=term,
            source_language=str(source_language),
            target_language=str(target_language),
            evidence_block="\n\n".join(blocks),
        )
        return GenerationRequest(
            system_prompt=SYSTEM_PROMPT_V1,
            user_prompt=user_prompt,
            max_output_tokens=LOOKUP_MAX_OUTPUT_TOKENS,
        )
