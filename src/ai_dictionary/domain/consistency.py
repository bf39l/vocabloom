"""Domain invariants for assembled lookup results (plan §6, §8).

The application derives status from evidence; these checks make it impossible
to present a fabricated or inconsistent result to the user. They run on every
result before it leaves the coordinator.
"""

from ai_dictionary.domain.enums import LookupStatus
from ai_dictionary.domain.errors import ResultConsistencyError
from ai_dictionary.domain.models import LookupResult


def _has_core_meaning(lookup_result: LookupResult) -> bool:
    return any(sense.definition_en or sense.meaning_zh for sense in lookup_result.senses)


def check_lookup_result_consistency(result: LookupResult) -> None:
    """Raise :class:`ResultConsistencyError` if the result violates domain rules.

    Rules (initial set, extend with evaluation evidence):

    - FOUND requires at least one sense carrying a definition or meaning.
    - NOT_FOUND must not present senses or examples — an honest unknown is
      never padded with invented content.
    - PARTIAL without any sense must carry a caveat explaining the gap.
    """
    if result.status is LookupStatus.FOUND and not _has_core_meaning(result):
        raise ResultConsistencyError("FOUND result has no sense with a definition or meaning")
    if result.status is LookupStatus.NOT_FOUND and (result.senses or result.examples):
        raise ResultConsistencyError("NOT_FOUND result must not present senses or examples")
    if result.status is LookupStatus.PARTIAL and not result.senses and not result.caveat:
        raise ResultConsistencyError("PARTIAL result without senses requires a caveat")
