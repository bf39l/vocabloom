# Smoke tests deliberately reach into widget internals until M1 replaces them
# with proper view wiring; this exception is scoped to this file only.
# pyright: reportPrivateUsage=false
"""Smoke test: the M0 main window constructs, searches and closes cleanly."""

from __future__ import annotations

from pytestqt.qtbot import QtBot

from ai_dictionary.application.lookup import LookupCoordinator
from ai_dictionary.domain.enums import Language, LookupStatus
from ai_dictionary.domain.models import LookupResult
from ai_dictionary.testing.fakes import DEMO_ENTRIES, InMemoryLexiconRepository
from ai_dictionary.ui.main_window import MainWindow, format_lookup_result


def test_main_window_search_and_close(qtbot: QtBot) -> None:
    coordinator = LookupCoordinator(lexicon=InMemoryLexiconRepository(DEMO_ENTRIES))
    window = MainWindow(coordinator)
    qtbot.addWidget(window)

    # Smoke test reaches into widgets deliberately; M1 replaces this with the
    # real view wiring.
    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()

    assert "resilient" in window._result_view.toPlainText()
    window.close()


def test_format_lookup_result_includes_status_and_caveat() -> None:
    result = LookupResult(
        query="zzz",
        headword="zzz",
        source_language=Language.EN,
        target_language=Language.ZH_HANS,
        status=LookupStatus.NOT_FOUND,
        caveat="No local dictionary entry is available for this term.",
    )
    text = format_lookup_result(result)
    assert "not_found" in text
    assert "No local dictionary entry" in text
