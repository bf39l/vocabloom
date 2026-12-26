# Smoke/UI tests deliberately reach into widget internals until the view layer
# stabilises; this exception is scoped to this file only.
# pyright: reportPrivateUsage=false
"""UI tests for the Rewrite tab (plan §11 amendment 2026-12-26).

Local fake provider returns a canned ModelRewriteDraft — no model binary, no
network. Synchronization follows the established bridge-race lesson: wait on
signals/state, never assume emission ordering against the initial refresh.
"""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar, cast

from pydantic import BaseModel
from pytestqt.qtbot import QtBot

from ai_dictionary.bootstrap import build_services
from ai_dictionary.domain.models import GenerationRequest, ModelRewriteDraft
from ai_dictionary.domain.protocols import LLMProvider
from ai_dictionary.infrastructure.storage.app_state import AppStateRepository
from ai_dictionary.testing.fakes import (
    DEMO_ENTRIES,
    InMemoryLexiconRepository,
)
from ai_dictionary.ui.main_window import MainWindow

T = TypeVar("T", bound=BaseModel)


class _FakeRewriteProvider:
    def __init__(self, *, draft: ModelRewriteDraft | None = None) -> None:
        self._draft = draft or ModelRewriteDraft(
            rewritten="Dear team,\n\nFollowing up on our discussion…", note=None
        )

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
        assert response_model is ModelRewriteDraft
        return cast(T, self._draft)

    async def generate_with_reasoning(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        return await self.generate(request, response_model), "Deliberating…"

    async def close(self) -> None:
        pass


def _window(qtbot: QtBot, tmp_path: Path, provider: LLMProvider | None = None) -> MainWindow:
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        provider=provider,
        app_state=AppStateRepository(tmp_path / "app.sqlite"),
    )
    window = MainWindow(services)
    qtbot.addWidget(window)
    return window


def test_rewrite_tab_exists_between_translate_and_history(qtbot: QtBot, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    texts = [window._tabs.tabText(i) for i in range(window._tabs.count())]
    assert "Rewrite" in texts
    assert texts.index("Rewrite") == texts.index("Translate") + 1
    window.close()


def test_rewrite_flow_renders_output_with_provenance(qtbot: QtBot, tmp_path: Path) -> None:
    provider = _FakeRewriteProvider()
    window = _window(qtbot, tmp_path, provider=provider)

    window._rewrite_input.setPlainText("hey guys need to follow up on stuff asap")
    with qtbot.waitSignal(window._worker.rewrite_ready, timeout=5000):
        window._on_rewrite()
    # Let the queued slot land before asserting widget state.
    qtbot.wait(100)

    assert "Following up" in window._rewrite_output.toPlainText()
    assert "AI-generated — unverified" in window._rewrite_status.text()
    window.close()


def test_rewrite_without_provider_is_honest(qtbot: QtBot, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path, provider=None)

    window._rewrite_input.setPlainText("Some email text")
    with qtbot.waitSignal(window._worker.rewrite_ready, timeout=5000):
        window._on_rewrite()
    qtbot.wait(100)

    assert window._rewrite_output.toPlainText() == ""  # nothing invented
    assert "No local model" in window._rewrite_status.text()
    window.close()


def test_rewrite_records_and_lists_history(qtbot: QtBot, tmp_path: Path) -> None:
    provider = _FakeRewriteProvider()
    window = _window(qtbot, tmp_path, provider=provider)

    window._rewrite_input.setPlainText("hey team, deadline moved to march 14")
    with qtbot.waitSignal(window._worker.rewrite_ready, timeout=5000):
        window._on_rewrite()
    # The worker refreshes app state right after a recorded rewrite; poll for
    # the list rather than assuming emission ordering (bridge-race lesson).
    qtbot.waitUntil(lambda: window._rewrite_history_list.count() == 1, timeout=5000)

    row = window._rewrite_history_list.item(0)
    assert row is not None
    assert "neutral" in row.text()
    # Click-to-load feeds the refinement flow.
    window._on_rewrite_history_item_clicked(row)
    assert "deadline moved" in window._rewrite_input.toPlainText()
    assert "Loaded from history" in window._rewrite_status.text()

    # Delete removes it and re-emits the (now empty) list.
    window._rewrite_history_list.setCurrentRow(0)
    with qtbot.waitSignal(window._worker.rewrite_history_updated, timeout=5000):
        window._on_delete_rewrite()
    qtbot.waitUntil(lambda: window._rewrite_history_list.count() == 0, timeout=5000)
    window.close()


def test_rewrite_copy_flashes_confirmation(qtbot: QtBot, tmp_path: Path) -> None:
    provider = _FakeRewriteProvider()
    window = _window(qtbot, tmp_path, provider=provider)

    window._rewrite_input.setPlainText("hello there")
    with qtbot.waitSignal(window._worker.rewrite_ready, timeout=5000):
        window._on_rewrite()
    qtbot.wait(100)

    window._copy_rewrite_button.click()
    assert window._copy_rewrite_button.text() == "Copied ✓"
    window.close()
