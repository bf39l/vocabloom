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
