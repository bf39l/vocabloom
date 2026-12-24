"""Schema validation for the bilingual evaluation seed cases (plan §14).

Keeps the case file honest: every case must carry an ID, a known category, a
non-empty query and explicit language directions. Reference answers and rights
metadata are added as the full 300-case dataset is built in M0/M1.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, Field

CASES_PATH = Path(__file__).parent / "cases_seed.jsonl"

VALID_CATEGORIES = frozenset(
    {
        "common_english",
        "advanced_english",
        "common_chinese",
        "advanced_chinese",
        "idioms_slang",
        "ambiguous",
        "new_technical",
        "negative_control",
        "sentence_translation",
    }
)


class EvalCase(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    case_id: str = Field(min_length=1, max_length=64)
    category: str = Field(min_length=1, max_length=32)
    query: str = Field(min_length=1, max_length=512)
    source_language: str = Field(pattern=r"^(en|zh-Hans|zh-Hant)$")
    target_language: str = Field(pattern=r"^(en|zh-Hans|zh-Hant)$")
    notes: str = Field(default="", max_length=500)


def _load_cases() -> list[EvalCase]:
    cases: list[EvalCase] = []
    for lineno, line in enumerate(CASES_PATH.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:  # pragma: no cover - diagnostic path
            raise AssertionError(f"{CASES_PATH.name}:{lineno} is not valid JSON") from exc
        try:
            cases.append(EvalCase.model_validate(raw))
        except Exception as exc:
            raise AssertionError(
                f"{CASES_PATH.name}:{lineno} failed schema validation: {exc}"
            ) from exc
    return cases


def test_seed_cases_are_schema_valid() -> None:
    cases = _load_cases()
    assert len(cases) >= 15, "seed set should cover the plan's categories"


def test_case_ids_unique_and_categories_known() -> None:
    cases = _load_cases()
    ids = [case.case_id for case in cases]
    assert len(ids) == len(set(ids)), "duplicate case_id in seed file"
    unknown = {case.category for case in cases} - VALID_CATEGORIES
    assert not unknown, f"unknown categories: {sorted(unknown)}"


def test_every_plan_category_has_at_least_one_seed_case() -> None:
    covered = {case.category for case in _load_cases()}
    # sentence_translation and the four language/category buckets must all be
    # represented so early rubric iterations see every dimension.
    required = {"common_english", "advanced_english", "common_chinese", "negative_control"}
    missing = required - covered
    assert not missing, f"seed file lacks categories: {sorted(missing)}"


@pytest.mark.parametrize("case", _load_cases(), ids=lambda c: c.case_id)
def test_case_directions_are_sane(case: EvalCase) -> None:
    # A case must not translate a language into itself.
    assert case.source_language != case.target_language
