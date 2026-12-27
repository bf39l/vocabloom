# Smoke/UI tests deliberately reach into widget internals until the view layer
# stabilises; this exception is scoped to this file only.
# pyright: reportPrivateUsage=false
"""UI tests for the Compose tab (plan §11 amendment 2026-12-27b).

Chat-style rewrite view: conversation bubbles, expandable thinking process,
plain-text-only composer, seeding from persistent history. Local fake provider
returns a canned ModelRewriteDraft with reasoning — no model binary, no network.
Synchronization follows the bridge-race lesson: wait on signals/state, never
assume emission ordering against the initial refresh.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TypeVar, cast

from pydantic import BaseModel
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from ai_dictionary.bootstrap import build_services
from ai_dictionary.domain.models import GenerationRequest, ModelRewriteDraft
from ai_dictionary.domain.protocols import LLMProvider
from ai_dictionary.infrastructure.storage.app_state import AppStateRepository
from ai_dictionary.testing.fakes import DEMO_ENTRIES, InMemoryLexiconRepository
from ai_dictionary.ui.main_window import MainWindow

T = TypeVar("T", bound=BaseModel)


class _FakeRewriteProvider:
    def __init__(self, *, reasoning: str | None = "Deliberating about tone…") -> None:
        self._draft = ModelRewriteDraft(
            rewritten="Dear team,\n\nFollowing up on our discussion…", note=None
        )
        self._reasoning = reasoning

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
        assert response_model is ModelRewriteDraft
        return cast(T, self._draft)

    async def generate_with_reasoning(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        if request.on_reasoning_delta is not None:
            # Simulate a streaming backend feeding the live hook.
            request.on_reasoning_delta("Deliberating…")
        draft = await self.generate(request, response_model)
        return draft, self._reasoning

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


def _show_compose(window: MainWindow) -> None:
    """Make Compose current AND show the window so isVisible() assertions are
    meaningful — widgets on hidden pages (or in never-shown windows) report
    not-visible regardless of our logic. Offscreen platform handles rendering."""
    for index in range(window._tabs.count()):
        if window._tabs.tabText(index) == "Compose":
            window._tabs.setCurrentIndex(index)
            break
    else:
        raise AssertionError("Compose tab missing")
    window.show()


def _bubble_frames(window: MainWindow) -> int:
    # Count only direct bubble widgets in the conversation column —
    # findChildren(QFrame) would also match nested frames inside bubbles.
    count = 0
    for index in range(window._compose_column.count()):
        item = window._compose_column.itemAt(index)
        widget = item.widget() if item is not None else None
        if widget is not None and widget is not window._compose_hint:
            count += 1
    return count


def _conversation_text(window: MainWindow) -> str:
    from PySide6.QtWidgets import QLabel

    return "\n".join(label.text() for label in window._compose_host.findChildren(QLabel))


def test_compose_tab_exists_and_sources_merged(qtbot: QtBot, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    texts = [window._tabs.tabText(i) for i in range(window._tabs.count())]
    assert "Compose" in texts
    # ADR-0005: Lookup and Translate merged; Compose follows the Lookup tab.
    assert "Lookup" in texts
    assert texts.index("Compose") == texts.index("Lookup") + 1
    # Amendment 2026-12-27b: Sources & privacy merged into Settings.
    assert "Sources & privacy" not in texts
    window.close()


def test_composer_is_plain_text_only(qtbot: QtBot, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    # Pasting keeps characters/URLs but never carries source styling.
    assert window._compose_input.acceptRichText() is False
    window.close()


def test_composer_input_is_docked_in_the_compose_tab(qtbot: QtBot, tmp_path: Path) -> None:
    # Regression (screenshot audit): the input was created but never added to a
    # layout — an orphaned widget floats over the window instead of docking.
    window = _window(qtbot, tmp_path)
    compose_widget: QWidget | None = None
    for index in range(window._tabs.count()):
        if window._tabs.tabText(index) == "Compose":
            compose_widget = window._tabs.widget(index)
            break
    assert compose_widget is not None
    # Docked inside the Compose tab: walk the parent chain to prove it (the
    # composer now lives in a splitter pane, so direct-parent equality no
    # longer holds — ancestry does).
    ancestor = window._compose_input.parent()
    while ancestor is not None and ancestor is not compose_widget:
        ancestor = ancestor.parent()
    assert ancestor is compose_widget
    # Height-resizable via the vertical splitter (field feedback 2026-12-27):
    # no artificial cap, and dragging the handle changes the input's height.
    assert window._compose_input.maximumHeight() >= 1000
    _show_compose(window)
    before = window._compose_input.height()
    window._compose_split.setSizes([300, 400])
    qtbot.waitUntil(lambda: window._compose_input.height() > before + 40, timeout=5000)
    window.close()


def test_rewrite_flow_appends_bubbles_with_thinking_expander(qtbot: QtBot, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QPushButton

    provider = _FakeRewriteProvider()
    window = _window(qtbot, tmp_path, provider=provider)
    _show_compose(window)

    window._compose_input.setPlainText("hey guys need to follow up on stuff asap")
    with qtbot.waitSignal(window._worker.rewrite_ready, timeout=5000):
        window._on_rewrite()
    # Live appends: user bubble + thinking panel (between the bubbles,
    # amendment 2026-12-27g) + assistant bubble.
    qtbot.waitUntil(lambda: _bubble_frames(window) == 3, timeout=5000)

    conversation = _conversation_text(window)
    assert "Following up" in conversation
    assert "AI-generated — unverified" in conversation
    assert window._compose_hint.isVisible() is False

    # Expandable thinking process: toggle reveals the deliberation text.
    from PySide6.QtWidgets import QTextEdit

    toggles = [
        b for b in window._compose_host.findChildren(QPushButton) if "Thinking process" in b.text()
    ]
    assert len(toggles) == 1
    # Placement (amendment 2026-12-27g): the deliberation panel sits BETWEEN the
    # user bubble and the assistant bubble — column order is hint, you, thinking,
    # assistant, stretch.
    thinking_frame = toggles[0].parentWidget()
    assert thinking_frame is not None
    assert window._compose_column.indexOf(thinking_frame) == 2
    thinking_view = next(
        v for v in window._compose_host.findChildren(QTextEdit) if "Deliberating" in v.toPlainText()
    )
    assert thinking_view.isVisible() is False
    toggles[0].click()
    # Queued layout settles visibility; poll instead of assuming.
    qtbot.waitUntil(lambda: thinking_view.isVisible(), timeout=2000)
    assert "▾" in toggles[0].text()
    window.close()


def test_live_thinking_section_streams_then_collapses(qtbot: QtBot, tmp_path: Path) -> None:
    # Amendment 2026-12-27d: deltas stream into a live expandable section while
    # generating; on completion it is removed and reasoning lives in the bubble.
    provider = _FakeRewriteProvider()
    window = _window(qtbot, tmp_path, provider=provider)
    _show_compose(window)

    seen_deltas: list[str] = []
    window._worker.reasoning_delta.connect(seen_deltas.append)

    window._compose_input.setPlainText("hey team, deadline moved to march 14")
    with qtbot.waitSignal(window._worker.rewrite_ready, timeout=5000):
        window._on_rewrite()

    # The live section streamed the delta during generation.
    qtbot.waitUntil(lambda: bool(seen_deltas), timeout=5000)
    assert "Deliberating" in seen_deltas[0]

    # After the result lands: live frame gone, reasoning in the bubble expander.
    qtbot.waitUntil(lambda: window._live_thinking_frame is None, timeout=5000)
    from PySide6.QtWidgets import QTextEdit

    views = [
        v for v in window._compose_host.findChildren(QTextEdit) if "Deliberating" in v.toPlainText()
    ]
    assert len(views) == 1  # the collapsed expander view inside the assistant bubble
    window.close()


def test_rewrite_without_provider_is_honest(qtbot: QtBot, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path, provider=None)

    window._compose_input.setPlainText("Some email text")
    with qtbot.waitSignal(window._worker.rewrite_ready, timeout=5000):
        window._on_rewrite()
    qtbot.wait(100)

    assert _bubble_frames(window) == 0  # nothing invented, no bubbles
    assert "No local model" in window._compose_status.text()
    window.close()


def test_clear_history_arms_then_empties(qtbot: QtBot, tmp_path: Path) -> None:
    # Amendment 2026-12-27f: two-step in-place confirmation — the blocking modal
    # never returned Yes reliably in field use, so clear appeared to do nothing.
    provider = _FakeRewriteProvider()
    window = _window(qtbot, tmp_path, provider=provider)
    _show_compose(window)

    window._compose_input.setPlainText("hey team, deadline moved to march 14")
    with qtbot.waitSignal(window._worker.rewrite_ready, timeout=5000):
        window._on_rewrite()
    qtbot.waitUntil(lambda: _bubble_frames(window) == 3, timeout=5000)

    # First click arms; nothing is destroyed yet.
    window._clear_rewrites_button.click()
    assert window._clear_rewrites_button.text() == "Confirm clear?"
    assert _bubble_frames(window) == 3

    # Second click within the arm window executes the wipe + full view reset.
    window._clear_rewrites_button.click()
    qtbot.waitUntil(lambda: _bubble_frames(window) == 0, timeout=5000)
    assert window._compose_hint.isVisible() is True
    assert window._compose_input.toPlainText() == ""
    assert window._clear_rewrites_button.text() == "Clear history"
    window.close()


def test_clear_history_disarms_after_timeout(qtbot: QtBot, tmp_path: Path) -> None:
    provider = _FakeRewriteProvider()
    window = _window(qtbot, tmp_path, provider=provider)
    _show_compose(window)

    window._clear_rewrites_button.click()  # arm
    assert window._clear_rewrites_button.text() == "Confirm clear?"
    # Fast-forward past the 4 s arm window without a second click.
    assert window._clear_timer is not None
    window._clear_timer.setInterval(10)
    qtbot.waitUntil(lambda: window._clear_rewrites_button.text() == "Clear history", timeout=5000)
    assert _bubble_frames(window) == 0  # nothing was ever generated
    window.close()


def test_seeds_from_persistent_history(qtbot: QtBot, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QPushButton

    app_state = AppStateRepository(tmp_path / "app.sqlite")
    asyncio.run(
        app_state.record_rewrite(
            original_text="hey team, deadline moved to march 14",
            tone="neutral",
            rewritten="Hello team,\n\nThe deadline has moved to March 14.",
            note=None,
            cached=False,
        )
    )

    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        provider=_FakeRewriteProvider(),
        app_state=app_state,
    )
    window = MainWindow(services)
    qtbot.addWidget(window)

    # Startup refresh seeds the conversation from history (oldest first).
    qtbot.waitUntil(lambda: _bubble_frames(window) == 2, timeout=5000)
    conversation = _conversation_text(window)
    assert "deadline moved" in conversation
    # Slack-style meta line (ADR-0002): seeded rows show the recorded time.
    import re

    assert re.search(r"\d{2}:\d{2}", conversation), conversation
    assert "Hello team" in conversation

    # Refine loads the stored original back into the composer.
    refine_buttons = [
        b for b in window._compose_host.findChildren(QPushButton) if b.text() == "Refine"
    ]
    assert len(refine_buttons) == 1
    refine_buttons[0].click()
    assert "deadline moved" in window._compose_input.toPlainText()
    assert "Loaded" in window._compose_status.text()
    window.close()


def test_every_dropdown_fits_its_widest_item(qtbot: QtBot, tmp_path: Path) -> None:
    # Regression guard (field feedback 2026-12-27): dropdown popups inherit the
    # combo's width, so any combo whose popup would ellipsize its longest label
    # fails here — new combos must go through _fit_combo_to_items.
    from PySide6.QtWidgets import QComboBox

    window = _window(qtbot, tmp_path, provider=_FakeRewriteProvider())
    _show_compose(window)
    qtbot.waitExposed(window)

    combos = window.findChildren(QComboBox)
    # Five after ADR-0005/0006 merged tabs and dropped the duplicate direction
    # combo; a further drop means wiring broke.
    assert len(combos) >= 5
    for combo in combos:
        metrics = combo.fontMetrics()
        widest = max(
            (metrics.horizontalAdvance(combo.itemText(i)) for i in range(combo.count())),
            default=0,
        )
        assert combo.width() >= widest + 24, f"popup would clip {combo.itemText(0)!r}"
    window.close()


def test_compose_turns_separated_by_divider(qtbot: QtBot, tmp_path: Path) -> None:
    # Field feedback 2026-12-27: whitespace-only separation read as "no
    # structure" — each conversation turn gets an explicit hairline rule.
    from PySide6.QtWidgets import QFrame

    from ai_dictionary.domain.enums import EvidenceKind, LookupStatus
    from ai_dictionary.domain.models import RewriteResult

    window = _window(qtbot, tmp_path, provider=_FakeRewriteProvider())
    _show_compose(window)

    def mk(orig: str, rew: str) -> RewriteResult:
        return RewriteResult(
            original_text=orig,
            tone="neutral",
            status=LookupStatus.FOUND,
            rewritten=rew,
            evidence_kind=EvidenceKind.AI_GENERATED,
            cached=False,
        )

    window._current_rewrite_request_id = 1
    window._on_rewrite_result(1, mk("first message", "First reply."))
    window._current_rewrite_request_id = 2
    window._on_rewrite_result(2, mk("second message", "Second reply."))

    dividers = [w for w in window.findChildren(QFrame) if w.objectName() == "messageDivider"]
    assert len(dividers) == 1  # one rule between the two turns, none before turn 1
    window.close()


def test_tab_bar_never_elides_labels(qtbot: QtBot, tmp_path: Path) -> None:
    # Field feedback 2026-12-27: the history tab's full label was unreadable at
    # startup width. ElideNone means labels are never truncated; cramped bars
    # scroll with arrows instead. The escaped ampersand renders literally.
    from PySide6.QtCore import Qt

    window = _window(qtbot, tmp_path)
    assert window._tabs.elideMode() == Qt.TextElideMode.ElideNone
    assert window._tabs.usesScrollButtons() is True
    texts = [window._tabs.tabText(i) for i in range(window._tabs.count())]
    assert any("favourites" in t.lower() for t in texts)
    window.close()
