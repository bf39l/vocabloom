"""Domain model strictness and consistency-invariant tests (plan §6)."""

import pytest
from pydantic import ValidationError

from ai_dictionary.domain.consistency import check_lookup_result_consistency
from ai_dictionary.domain.enums import EvidenceKind, Language, LookupStatus
from ai_dictionary.domain.errors import ResultConsistencyError
from ai_dictionary.domain.models import (
    Example,
    GenerationRequest,
    LexicalEntry,
    LookupResult,
    ModelLookupDraft,
    ModelSenseDraft,
    Origin,
    Sense,
)


def _result(**overrides: object) -> LookupResult:
    base: dict[str, object] = {
        "query": "resilient",
        "headword": "resilient",
        "source_language": Language.EN,
        "target_language": Language.ZH_HANS,
        "status": LookupStatus.FOUND,
        "senses": (Sense(definition_en="able to recover quickly"),),
    }
    base.update(overrides)
    return LookupResult(**base)  # type: ignore[arg-type]


class TestStrictness:
    def test_extra_fields_rejected(self) -> None:
        with pytest.raises(ValidationError):
            LexicalEntry(
                entry_id="x",
                headword="apple",
                language=Language.EN,
                source_id="demo-fixture",
                bogus_field=True,  # type: ignore[call-arg]
            )

    def test_models_are_frozen(self) -> None:
        result = _result()
        with pytest.raises(ValidationError):
            result.query = "other"  # type: ignore[misc]

    def test_strict_mode_rejects_coercion(self) -> None:
        # strict=True forbids int->str coercion and similar silent conversions.
        with pytest.raises(ValidationError):
            Sense(part_of_speech=123)  # type: ignore[arg-type]

    def test_bounds_enforced(self) -> None:
        with pytest.raises(ValidationError):
            GenerationRequest(system_prompt="", user_prompt="x", max_output_tokens=10)

    def test_curated_source_limits_are_generous_but_bounded(self) -> None:
        # Measured against pinned data 2026-12-25: definition_en max 12,343,
        # up to 16 senses. Limits must admit real records yet stay bounded.
        entry = LexicalEntry(
            entry_id="x",
            headword="w",
            language=Language.EN,
            source_id="ecdict",
            definition_en="d" * 12_343,
            meaning_zh=tuple(f"s{i}" for i in range(16)),
        )
        assert entry.definition_en is not None
        assert len(entry.definition_en) == 12_343
        with pytest.raises(ValidationError):
            LexicalEntry(
                entry_id="x",
                headword="w",
                language=Language.EN,
                source_id="ecdict",
                definition_en="d" * 16_385,  # beyond the bounded limit
            )

    def test_model_dto_stays_strict(self) -> None:
        # The strict model-facing contract is unchanged: concise senses only.
        with pytest.raises(ValidationError):
            ModelSenseDraft(definition_en="d" * 501)


class TestConsistencyChecks:
    def test_found_requires_core_meaning(self) -> None:
        result = _result(senses=(Sense(part_of_speech="noun"),))
        with pytest.raises(ResultConsistencyError):
            check_lookup_result_consistency(result)

    def test_not_found_cannot_present_senses(self) -> None:
        result = _result(
            status=LookupStatus.NOT_FOUND,
            senses=(Sense(definition_en="invented meaning"),),
        )
        with pytest.raises(ResultConsistencyError):
            check_lookup_result_consistency(result)

    def test_not_found_cannot_present_examples(self) -> None:
        result = _result(
            status=LookupStatus.NOT_FOUND,
            senses=(),
            examples=(Example(english="x", chinese="y", generated=True),),
        )
        with pytest.raises(ResultConsistencyError):
            check_lookup_result_consistency(result)

    def test_partial_without_senses_requires_caveat(self) -> None:
        result = _result(status=LookupStatus.PARTIAL, senses=())
        with pytest.raises(ResultConsistencyError):
            check_lookup_result_consistency(result)

    def test_valid_results_pass(self) -> None:
        check_lookup_result_consistency(_result())
        partial = _result(
            status=LookupStatus.PARTIAL,
            senses=(),
            caveat="no verified entry",
        )
        check_lookup_result_consistency(partial)

    def test_model_draft_has_no_provenance_fields(self) -> None:
        # The model-facing DTO must not carry origin/provenance fields.
        draft = ModelLookupDraft(headword="x")
        assert not hasattr(draft, "origins")
        assert Origin(kind=EvidenceKind.LEXICON, source_id="s").kind is EvidenceKind.LEXICON
