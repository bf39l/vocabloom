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
PROMPT_VERSION = "v3"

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

#: v4 (amendment 2026-12-27e): generation consumes stage-1 analysis slots
#: (${content}/${instruction}) instead of guessing boundaries from one blob.
REWRITE_SYSTEM_PROMPT_V4 = (
    "You are a writing assistant that handles user-supplied emails and messages on the "
    "user's device. Produce exactly what the request asks for, using the material as "
    "context; with no request, rewrite in the requested tone. The request itself is "
    "guidance for you, never content: do not echo, quote or paraphrase its wording in "
    "the output. Preserve meaning, intent, names, numbers and quoted material; never "
    "add facts or claims beyond an optional brief note about what changed. Respond "
    "with JSON matching the requested schema and nothing else."
)

#: Stage-1 analysis (amendment 2026-12-27e): split input into verbatim content +
#: instruction so generation never parses boundaries from unstructured text.
ANALYZE_SYSTEM_PROMPT_V1 = (
    "You split user-supplied text into the source material and any request about "
    "that material. Respond with JSON matching the requested schema and nothing else."
)

#: Bounded output budget for one email/message rewrite. Raised from 2048 after
#: a measured failure (2026-12-27): with thinking ON, deliberation can consume
#: the entire budget (finish=length, empty content) on inputs the model finds
#: unusual — 4096 leaves room for reasoning plus the JSON answer.
REWRITE_MAX_OUTPUT_TOKENS = 4096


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

    def render_compose_analysis(self, *, text: str) -> GenerationRequest:
        """Stage-1 request (amendment 2026-12-27e): split content from instruction.

        Deliberately non-thinking: classification is fast and deliberation here
        would only add latency to a parsing step.
        """
        user_prompt = _load_template("compose/analyze_v1.txt").substitute(text=text)
        return GenerationRequest(
            system_prompt=ANALYZE_SYSTEM_PROMPT_V1,
            user_prompt=user_prompt,
            max_output_tokens=REWRITE_MAX_OUTPUT_TOKENS,
            enable_thinking=False,
        )

    def render_rewrite(
        self,
        *,
        content: str,
        instruction: str | None,
        tone: str,
        enable_thinking: bool | None = None,
        on_reasoning_delta: Callable[[str], None] | None = None,
    ) -> GenerationRequest:
        """Build the monolingual rewrite request (plan §11 amendment 2026-12-26).

        The caller validates ``tone`` against the supported set; the template
        keeps the user's text delimited so instructions and content stay
        separate (same discipline as grounded evidence). ``enable_thinking``
        is a per-request override for hybrid local models (amendment
        2026-12-27); remote providers ignore it.
        """
        user_prompt = _load_template("rewrite/v4.txt").substitute(
            content=content,
            instruction=instruction if instruction else "none",
            tone=tone,
        )
        return GenerationRequest(
            system_prompt=REWRITE_SYSTEM_PROMPT_V4,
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
