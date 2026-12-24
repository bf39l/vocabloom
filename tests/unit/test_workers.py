"""Worker bridge tests: supersede/cancel semantics and failure reporting (plan §11).

Runs headless via QT_QPA_PLATFORM=offscreen (tests/conftest.py).
"""

from __future__ import annotations

from collections.abc import Callable

from pytestqt.qtbot import QtBot

from ai_dictionary.application.lookup import LookupCoordinator
from ai_dictionary.domain.enums import Language, LookupStatus
from ai_dictionary.domain.models import LookupResult, ModelLookupDraft, ModelSenseDraft
from ai_dictionary.testing.fakes import (
    FakeLLMProvider,
    InMemoryLexiconRepository,
    UnavailableProvider,
)
from ai_dictionary.ui.workers import LookupRequest, LookupWorker

EN = Language.EN
ZH = Language.ZH_HANS


def _coordinator(provider: FakeLLMProvider | None) -> LookupCoordinator:
    return LookupCoordinator(lexicon=InMemoryLexiconRepository(), provider=provider)


def _request(request_id: int, query: str) -> LookupRequest:
    return LookupRequest(request_id=request_id, query=query, source_language=EN, target_language=ZH)


def _slow_provider(delay_seconds: float = 0.5) -> FakeLLMProvider:
    draft = ModelLookupDraft(headword="zzzqqx", senses=(ModelSenseDraft(meaning_zh=("演示",)),))
    return FakeLLMProvider(drafts=(draft,), delay_seconds=delay_seconds)


def _result_collector(
    results: list[tuple[int, object]],
) -> Callable[[int, object], None]:
    def on_result(request_id: int, payload: object) -> None:
        results.append((request_id, payload))

    return on_result


def _id_collector(results: list[int]) -> Callable[[int, object], None]:
    def on_result(request_id: int, payload: object) -> None:
        results.append(request_id)

    return on_result


def _failure_collector(
    failures: list[tuple[int, str]],
) -> Callable[[int, str], None]:
    def on_failure(request_id: int, message: str) -> None:
        failures.append((request_id, message))

    return on_failure


class TestWorkerLifecycle:
    def test_result_delivered_for_current_request(self, qtbot: QtBot) -> None:
        worker = LookupWorker(_coordinator(_slow_provider(delay_seconds=0.05)))
        try:
            results: list[tuple[int, object]] = []
            worker.result_ready.connect(_result_collector(results))
            worker.submit(_request(1, "zzzqqx"))
            qtbot.waitUntil(lambda: len(results) == 1, timeout=5000)
            assert results[0][0] == 1
        finally:
            worker.close()

    def test_superseded_request_is_cancelled_and_not_emitted(self, qtbot: QtBot) -> None:
        worker = LookupWorker(_coordinator(_slow_provider(delay_seconds=0.5)))
        try:
            results: list[int] = []
            worker.result_ready.connect(_id_collector(results))
            worker.submit(_request(1, "aaa"))
            # Submit a second request immediately; the first must be superseded.
            worker.submit(_request(2, "bbb"))
            qtbot.waitUntil(lambda: len(results) == 1, timeout=5000)
            # Only the latest request may emit (stale-result rule).
            assert results == [2]
        finally:
            worker.close()

    def test_failure_emitted_for_invalid_query(self, qtbot: QtBot) -> None:
        # Operational errors that escape the coordinator (e.g. an empty query)
        # surface through the failed signal with a readable message.
        worker = LookupWorker(_coordinator(None))
        try:
            failures: list[tuple[int, str]] = []
            worker.failed.connect(_failure_collector(failures))
            worker.submit(_request(7, "   "))
            qtbot.waitUntil(lambda: len(failures) == 1, timeout=5000)
            assert failures[0][0] == 7
            assert "empty" in failures[0][1].lower()
        finally:
            worker.close()

    def test_provider_unavailable_degrades_to_not_found_result(self, qtbot: QtBot) -> None:
        # Provider failures are handled honestly by the coordinator (NOT_FOUND
        # with caveat), not surfaced as worker errors (plan §8).
        worker = LookupWorker(_coordinator(UnavailableProvider()))
        try:
            results: list[tuple[int, object]] = []
            worker.result_ready.connect(_result_collector(results))
            worker.submit(_request(8, "zzzqqx"))
            qtbot.waitUntil(lambda: len(results) == 1, timeout=5000)
            result = results[0][1]
            assert isinstance(result, LookupResult)
            assert result.status is LookupStatus.NOT_FOUND
            assert result.caveat is not None
        finally:
            worker.close()

    def test_close_is_idempotent(self) -> None:
        worker = LookupWorker(_coordinator(None))
        worker.close()
        worker.close()  # must not raise or hang
