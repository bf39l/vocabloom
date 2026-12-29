# Smoke/UI tests deliberately reach into widget internals until the view layer
# stabilises; this exception is scoped to this file only.
# pyright: reportPrivateUsage=false
"""UI tests: tabs, lookup/translate flows, provenance display, history/favourites.

All SQLite I/O goes through a real AppStateRepository on tmp_path (per-op
connections — safe across the worker thread); providers are shipped fakes. No
model binary or network is involved.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import TypeVar, cast

import pytest
from pydantic import BaseModel
from pytestqt.qtbot import QtBot

from vocabloom.application.retrieval import RetrievalPolicy
from vocabloom.bootstrap import ApplicationServices, build_services
from vocabloom.domain.enums import EvidenceKind, Language, LookupStatus
from vocabloom.domain.models import (
    GenerationRequest,
    LookupResult,
    Origin,
    TranslationDraft,
    TranslationResult,
)
from vocabloom.domain.protocols import LLMProvider
from vocabloom.infrastructure.storage.app_state import AppStateRepository
from vocabloom.testing.fakes import (
    DEMO_ENTRIES,
    FakeLLMProvider,
    FakeTranslationProvider,
    InMemoryLexiconRepository,
)
from vocabloom.ui.main_window import (
    MainWindow,
    format_lookup_result,
    format_translation_result,
    provenance_label,
)

T = TypeVar("T", bound=BaseModel)


class _DualProvider:
    """Routes canned drafts by response model (lookup vs translation)."""

    def __init__(self) -> None:
        self._lookup = FakeLLMProvider()
        self._translation = FakeTranslationProvider(
            drafts=(TranslationDraft(translation="你好，世界"),)
        )

    async def generate(self, request: GenerationRequest, response_model: type[T]) -> T:
        inner = self._translation if response_model is TranslationDraft else self._lookup
        # Cast: pyright cannot unify the two fakes' independent generic scopes.
        return cast(T, await inner.generate(request, response_model))

    async def generate_with_reasoning(
        self, request: GenerationRequest, response_model: type[T]
    ) -> tuple[T, str | None]:
        # Neither inner fake has a reasoning channel; degrade honestly.
        return await self.generate(request, response_model), None

    async def close(self) -> None:
        pass


def _services(tmp_path: Path, *, provider: LLMProvider | None = None) -> ApplicationServices:
    app_state = AppStateRepository(tmp_path / "app.sqlite")
    return build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        provider=provider,
        app_state=app_state,
    )


# -- pure formatting/provenance ------------------------------------------------------------------


def test_provenance_labels() -> None:
    lexical = LookupResult(
        query="run",
        headword="run",
        source_language=Language.EN,
        target_language=Language.ZH_HANS,
        status=LookupStatus.FOUND,
        origins=(Origin(kind=EvidenceKind.LEXICON, source_id="ecdict"),),
    )
    assert provenance_label(lexical) == "Verified local dictionary data"

    ai = LookupResult(
        query="flurb",
        headword="flurb",
        source_language=Language.EN,
        target_language=Language.ZH_HANS,
        status=LookupStatus.PARTIAL,
        origins=(Origin(kind=EvidenceKind.AI_GENERATED, source_id="local-model"),),
    )
    assert provenance_label(ai) == "AI-generated — unverified"

    cached = ai.model_copy(update={"cached": True})
    assert provenance_label(cached) == "AI-generated — unverified (cached)"

    missing = LookupResult(
        query="zzz",
        headword="zzz",
        source_language=Language.EN,
        target_language=Language.ZH_HANS,
        status=LookupStatus.NOT_FOUND,
    )
    assert provenance_label(missing) == "No result"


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
    assert "Provenance: No result" in text
    assert "No local dictionary entry" in text


def test_format_translation_result_shows_provenance() -> None:
    found = TranslationResult(
        source_text="hello",
        source_language=Language.EN,
        target_language=Language.ZH_HANS,
        status=LookupStatus.FOUND,
        translation="你好",
    )
    text = format_translation_result(found)
    assert "AI-generated — unverified" in text
    assert "你好" in text

    failed = TranslationResult(
        source_text="hello",
        source_language=Language.EN,
        target_language=Language.ZH_HANS,
        status=LookupStatus.NOT_FOUND,
        caveat="No local model is available for translation.",
    )
    assert "Caveat:" in format_translation_result(failed)


# -- dictionary flow ------------------------------------------------------------------------------


def test_dictionary_search_and_close(qtbot: QtBot, tmp_path: Path) -> None:
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()

    assert "resilient" in window._result_view.toPlainText()
    assert "Verified local dictionary data" in window._status_label.text()
    # A successful result enables the favourite action.
    assert window._favourite_button.isEnabled()
    window.close()


def test_cancel_discards_result(qtbot: QtBot, tmp_path: Path) -> None:
    provider = FakeLLMProvider(delay_seconds=0.5)
    window = MainWindow(_services(tmp_path, provider=provider))
    qtbot.addWidget(window)

    emitted: list[object] = []

    def _collect(_rid: int, payload: object) -> None:
        emitted.append(payload)

    window._worker.result_ready.connect(_collect)

    window._search_edit.setText("resilient")
    window._on_search()
    window._worker.cancel_current()  # supersede before the delay elapses
    qtbot.wait(800)  # longer than the fake's delay

    assert emitted == []  # stale result never surfaces (plan §11)
    window.close()


# -- translate flow ----------------------------------------


def test_translate_flow(qtbot: QtBot, tmp_path: Path) -> None:
    window = MainWindow(_services(tmp_path, provider=_DualProvider()))
    qtbot.addWidget(window)

    # ADR-0005: sentence-shaped input routes to the translation path through
    # the single merged Lookup input.
    window._search_edit.setText("Hello, world")
    with qtbot.waitSignal(window._worker.translation_ready, timeout=5000):
        window._on_search()

    assert "你好，世界" in window._result_view.toPlainText()
    assert "AI-generated — unverified" in window._status_label.text()

    # The successful translation reached history (§12) and shows in the merged
    # History panel WITHOUT any manual refresh (user report).
    qtbot.waitUntil(
        lambda: sum(1 for i in window._history_panel.shown_items() if i.kind == "translation") == 1,
        timeout=5000,
    )
    window.close()


# -- history & favourites ------------------------------


def test_history_delete_and_clear(qtbot: QtBot, tmp_path: Path) -> None:
    # ADR-0003: lookup history lives in the Dictionary tab's panel with
    # per-row delete and one-kind clear.
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    for term in ("resilient", "run"):
        window._search_edit.setText(term)
        with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
            window._on_search()

    panel = window._history_panel
    window._worker.refresh_app_state()
    qtbot.waitUntil(lambda: len(panel.shown_items()) == 2, timeout=5000)

    panel._list.setCurrentRow(0)
    panel._on_delete_clicked()
    qtbot.waitUntil(lambda: len(panel.shown_items()) == 1, timeout=5000)

    panel.clear_requested.emit()
    qtbot.waitUntil(lambda: len(panel.shown_items()) == 0, timeout=5000)
    window.close()


def test_history_toggle_disables_recording(qtbot: QtBot, tmp_path: Path) -> None:
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    # Baseline: one recorded lookup while history is enabled.
    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()
    window._worker.refresh_app_state()
    panel = window._history_panel
    qtbot.waitUntil(lambda: len(panel.shown_items()) == 1, timeout=5000)

    # Disable storage (§12 user control). Handshake on settings_updated: the
    # worker emits it only AFTER the setting write commits on its loop, so a
    # loaded runner can no longer slip lookup #2's record in ahead of the
    # toggle (macOS CI failure 2026-12-29 was exactly that race).
    window._history_checkbox.setChecked(False)  # fires toggled → set_history_enabled
    # Drain queued refresh emissions (they carry the pre-toggle value), then
    # handshake on the False emission: the worker emits it only AFTER the
    # setting write commits on its loop, so a loaded runner can no longer slip
    # lookup #2's record in ahead of the toggle (macOS CI race 2026-12-29).
    saw_disabled = False
    deadline = time.monotonic() + 5.0
    while not saw_disabled and time.monotonic() < deadline:
        try:
            with qtbot.waitSignal(window._worker.settings_updated, timeout=1000) as blocker:
                pass
        except Exception:  # no further emissions; fall through to the assert
            break
        # pytest-qt's blocker.args is loosely typed; the comparison below is the
        # whole point of the handshake, so silence only the unknown-type rules.
        if list(blocker.args or []) == [False]:  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            saw_disabled = True
    assert saw_disabled, "history-disabled emission never arrived"

    # A second lookup must NOT be recorded — count stays at the baseline.
    window._search_edit.setText("run")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()
    window._worker.refresh_app_state()
    qtbot.wait(200)  # give a wrongful record time to land if the toggle failed
    assert len(panel.shown_items()) == 1
    window.close()


def test_favourite_add_and_remove(qtbot: QtBot, tmp_path: Path) -> None:
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()

    # waitUntil (not waitSignal): the initial refresh_app_state emission can
    # race the click; polling the populated state is deterministic.
    # Clicking the button opens the label picker; picking root adds unlabelled.
    window._open_favourite_menu()
    window._on_pick_favourite_label(None)
    qtbot.waitUntil(lambda: len(window._favourite_state.items) == 1, timeout=5000)
    assert window._favourite_state.items[0].headword == "resilient"

    # The item shows under the unlabelled root bucket of the Favourites tab.
    qtbot.waitUntil(lambda: window._fav_item_tree.topLevelItemCount() == 1, timeout=5000)
    first_row = window._fav_item_tree.topLevelItem(0)
    assert first_row is not None
    window._fav_item_tree.setCurrentItem(first_row)
    window._on_remove_favourite()
    qtbot.waitUntil(lambda: len(window._favourite_state.items) == 0, timeout=5000)
    window.close()


def test_reopen_history_switches_tab(qtbot: QtBot, tmp_path: Path) -> None:
    window = MainWindow(_services(tmp_path, provider=_DualProvider()))
    qtbot.addWidget(window)

    # Record one lookup and one translation.
    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()
    # Punctuation routes the input to the translation path (ADR-0005).
    window._search_edit.setText("Hello, world")
    with qtbot.waitSignal(window._worker.translation_ready, timeout=5000):
        window._on_search()

    window._worker.refresh_app_state()
    panel = window._history_panel
    qtbot.waitUntil(lambda: len(panel.shown_items()) == 2, timeout=5000)

    # Reopen the translation entry (newest first) → Lookup tab populated.
    window._tabs.setCurrentIndex(0)
    panel._list.setCurrentRow(0)
    panel._emit_current()
    assert window._tabs.currentIndex() == 0
    assert "你好，世界" in window._result_view.toPlainText()

    # Reopen the lookup entry → same merged tab, dictionary rendering.
    shown = panel.shown_items()
    lookup_row = next(i for i, item in enumerate(shown) if item.kind == "lookup")
    panel._list.setCurrentRow(lookup_row)
    panel._emit_current()
    assert window._tabs.currentIndex() == 0
    assert "resilient" in window._result_view.toPlainText()
    window.close()


def test_settings_tab_unavailable_without_management(qtbot: QtBot, tmp_path: Path) -> None:
    """Demo/dictionary-only mode: honest unavailability, no dead controls."""
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        app_state=AppStateRepository(tmp_path / "app.sqlite"),
    )
    window = MainWindow(services)
    qtbot.addWidget(window)

    # Five tabs: Sources & privacy merged into Settings (amendment 2026-12-27b).
    assert window._tabs.count() == 3
    assert window._model_verify_button.isEnabled() is False
    assert window._model_download_button.isEnabled() is False
    assert "unavailable" in window._model_status_label.text().lower()
    window.close()


def test_settings_tab_reflects_missing_bundle_model(qtbot: QtBot, tmp_path: Path) -> None:
    """Startup status emission drives the Settings view (stat-only, no network)."""
    from vocabloom.infrastructure.runtime.downloader import ModelDownloader
    from vocabloom.infrastructure.runtime.manifest import bundle_profile
    from vocabloom.infrastructure.runtime.model_management import ModelManagement

    management = ModelManagement(
        profile=bundle_profile(),
        model_file=tmp_path / "models" / "absent.gguf",  # MISSING — never hashed
        downloader=ModelDownloader(),
    )
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        app_state=AppStateRepository(tmp_path / "app.sqlite"),
        model_management=management,
    )
    window = MainWindow(services)
    qtbot.addWidget(window)

    # The startup refresh emits status; the label must reflect MISSING honestly.
    qtbot.waitUntil(
        lambda: "not installed" in window._model_status_label.text().lower(),
        timeout=5000,
    )
    assert window._model_download_button.isEnabled() is True
    # Nothing to verify while the artifact is absent.
    assert window._model_verify_button.isEnabled() is False
    window.close()


def test_sources_tab_retrieval_toggle_persists(qtbot: QtBot, tmp_path: Path) -> None:
    """§8 privacy default OFF; explicit opt-in flips policy + persists consent."""
    policy = RetrievalPolicy(enabled=False)
    app_state = AppStateRepository(tmp_path / "app.sqlite")
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        app_state=app_state,
        retrieval_policy=policy,
    )
    window = MainWindow(services)
    qtbot.addWidget(window)

    # Sources & privacy lives inside Settings now; checkbox reflects the default.
    assert window._tabs.count() == 3
    with qtbot.waitSignal(window._worker.retrieval_updated, timeout=5000):
        window._worker.refresh_app_state()
    assert window._retrieval_checkbox.isChecked() is False

    # Opt in → policy flips on the worker loop and consent persists (§8).
    window._retrieval_checkbox.setChecked(True)
    qtbot.waitUntil(lambda: policy.enabled, timeout=5000)
    stored = asyncio.run(app_state.get_setting("retrieval_enabled", "0"))
    assert stored == "1"
    window.close()


def test_format_timestamp_human_readable() -> None:
    # ADR-0002 meta line: clock time today, month-day otherwise.
    from datetime import datetime

    from vocabloom.ui.main_window import _format_timestamp

    now = datetime(2026, 12, 27, 14, 32)
    assert _format_timestamp(datetime(2026, 12, 27, 9, 5), now=now) == "09:05"
    assert _format_timestamp(datetime(2026, 12, 1, 8, 0), now=now) == "Dec 1, 08:00"
    assert _format_timestamp(datetime(2025, 3, 4, 7, 30), now=now) == "Mar 4, 2025 07:30"


from collections.abc import Iterator  # noqa: E402

from PySide6.QtWidgets import QMenu as _QMenu  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QPushButton,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
)


def test_favourites_tree_nesting_and_armed_move(qtbot: QtBot, tmp_path: Path) -> None:
    # ADR-0003: nested user labels render as a tree; moving is an armed
    # two-pane gesture (select item → "Move to…" → click target node).
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    window._worker.create_label("Games")
    qtbot.waitUntil(lambda: len(window._favourite_state.labels) == 1, timeout=5000)
    games_id = window._favourite_state.labels[0].id
    window._worker.create_label("Fire Emblem", parent_id=games_id)
    qtbot.waitUntil(lambda: len(window._favourite_state.labels) == 2, timeout=5000)

    # Favourite a word through the real UI path (root bucket by default).
    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()
    # Clicking the button opens the label picker; picking root adds unlabelled.
    window._open_favourite_menu()
    window._on_pick_favourite_label(None)
    qtbot.waitUntil(lambda: len(window._favourite_state.items) == 1, timeout=5000)

    # Tree shows the nesting under the root bucket.
    from PySide6.QtCore import Qt

    assert window._fav_tree.topLevelItemCount() == 1
    root_node = window._fav_tree.topLevelItem(0)
    games_node = root_node.child(0) if root_node is not None else None
    assert games_node is not None
    assert games_node.text(0) == "Games"
    assert games_node.childCount() == 1

    # Move via the label picker (same menu as the favourite button). Node
    # objects are rebuilt on every emission, so ids are captured up front and
    # nodes re-fetched by path afterwards.
    fe_child = games_node.child(0)
    assert fe_child is not None
    fe_id = fe_child.data(0, Qt.ItemDataRole.UserRole)
    window._tabs.setCurrentIndex(1)
    qtbot.waitUntil(lambda: window._fav_item_tree.topLevelItemCount() == 1, timeout=5000)
    first_row = window._fav_item_tree.topLevelItem(0)
    assert first_row is not None
    window._fav_item_tree.setCurrentItem(first_row)
    # The picker menu mirrors the label tree for moves too.
    window._on_move_to_clicked()
    titles = [
        m.title() if isinstance(m, _QMenu) else ""
        for m in (a.menu() for a in window._move_menu.actions())
    ]
    assert "Games" in titles
    window._on_pick_move_label(fe_id)
    qtbot.waitUntil(lambda: window._favourite_state.items[0].label_id is not None, timeout=5000)
    assert window._favourite_state.items[0].label_id == fe_id

    # The move landed (menu pick does not change the label-tree selection).
    qtbot.waitUntil(lambda: window._favourite_state.items[0].label_id == fe_id, timeout=5000)

    # Root bucket no longer holds it; re-selecting root shows an empty list.
    r2 = window._fav_tree.topLevelItem(0)
    assert r2 is not None
    g2 = r2.child(0)
    f2 = g2.child(0) if g2 is not None else None
    assert f2 is not None
    window._fav_tree.setCurrentItem(r2)
    qtbot.waitUntil(lambda: window._fav_item_tree.topLevelItemCount() == 0, timeout=5000)
    window._fav_tree.setCurrentItem(f2)
    qtbot.waitUntil(lambda: window._fav_item_tree.topLevelItemCount() == 1, timeout=5000)
    window.close()


def test_lookup_history_updates_without_manual_refresh(qtbot: QtBot, tmp_path: Path) -> None:
    # User report: the Dictionary history panel stayed empty after lookups —
    # refresh used to happen only at startup. Regression guard for both panels.
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()

    panel = window._history_panel
    qtbot.waitUntil(lambda: len(panel.shown_items()) == 1, timeout=5000)
    assert "resilient" in panel.shown_items()[0].title
    window.close()


def test_favourite_menu_picks_label_and_lights_star(qtbot: QtBot, tmp_path: Path) -> None:
    # Field feedback 2026-12-27: the favourite button opens a label picker and
    # shows lit-star + label path once the word is favourited.
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    window._worker.create_label("Games")
    qtbot.waitUntil(lambda: len(window._favourite_state.labels) == 1, timeout=5000)
    games_id = window._favourite_state.labels[0].id

    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()

    # The picker menu mirrors the label tree (root + nested submenus).
    window._open_favourite_menu()
    texts = [a.text() for a in window._favourite_menu.actions()]
    assert "Bookmark (no label)" in texts
    titles = [
        m.title() if isinstance(m, _QMenu) else ""
        for m in (a.menu() for a in window._favourite_menu.actions())
    ]
    assert "Games" in titles

    # Pick the nested label through the real handler path.
    window._on_pick_favourite_label(games_id)
    qtbot.waitUntil(lambda: len(window._favourite_state.items) == 1, timeout=5000)
    assert window._favourite_state.items[0].label_id == games_id

    # Feedback: lit star on the button + label path in the status line.
    qtbot.waitUntil(lambda: "Bookmarked" in window._favourite_button.text(), timeout=5000)
    assert "Games" in window._status_label.text()

    # Picking another label MOVES the single row (no duplicate).
    window._on_pick_favourite_label(None)
    qtbot.waitUntil(
        lambda: (
            len(window._favourite_state.items) == 1
            and window._favourite_state.items[0].label_id is None
        ),
        timeout=5000,
    )
    window.close()


def test_favourite_row_expands_to_lexical_detail(qtbot: QtBot, tmp_path: Path) -> None:
    # Field feedback 2026-12-27: favourites rows expand to show the word's
    # detail (definition + source tag), not just the headword.
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    from vocabloom.domain.enums import Language as _Lang

    repo = AppStateRepository(tmp_path / "app.sqlite")
    asyncio.run(repo.add_favourite("resilient", _Lang.EN))
    window._worker.refresh_app_state()
    qtbot.waitUntil(lambda: len(window._favourite_state.items) == 1, timeout=5000)
    qtbot.wait(300)  # let any duplicate startup emission rebuild before fetching

    node = window._fav_item_tree.topLevelItem(0)
    assert node is not None
    node.setExpanded(True)
    qtbot.waitUntil(
        lambda: (
            node.childCount() >= 1
            and (c := node.child(0)) is not None
            and c.text(0) != "(expand for detail)"
        ),
        timeout=5000,
    )
    child = node.child(0)
    assert child is not None
    widget = window._fav_item_tree.itemWidget(child, 0)
    assert isinstance(widget, QTextEdit)
    joined = widget.toPlainText()
    assert "able to recover quickly" in joined
    assert "demo-fixture" in joined
    window.close()


def test_favourite_multi_select_move_and_remove(qtbot: QtBot, tmp_path: Path) -> None:
    # Field feedback 2026-12-27: several favourites move (or remove) together.
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    from vocabloom.domain.enums import Language as _Lang

    repo = AppStateRepository(tmp_path / "app.sqlite")

    async def seed() -> int:
        games = await repo.create_label("Games")
        for word in ("hello", "plateau"):
            await repo.add_favourite(word, _Lang.EN)
        return games

    games_id = asyncio.run(seed())
    window._worker.refresh_app_state()
    qtbot.waitUntil(lambda: len(window._favourite_state.items) == 2, timeout=5000)
    qtbot.wait(300)

    tree = window._fav_item_tree
    assert tree.topLevelItemCount() == 2
    # Placeholder child makes the row expandable by mouse (no ItemIsExpandable
    # flag in this PySide6 build).
    first = tree.topLevelItem(0)
    assert first is not None
    assert first.childCount() == 1

    model = tree.selectionModel()
    assert model is not None
    from PySide6.QtCore import QItemSelectionModel

    for index in range(tree.topLevelItemCount()):
        node = tree.topLevelItem(index)
        if node is not None:
            idx = tree.indexFromItem(node)
            model.select(
                idx,
                QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
            )
    assert len(window._selected_fav_items()) == 2

    window._on_pick_move_label(games_id)
    qtbot.waitUntil(
        lambda: all(i.label_id == games_id for i in window._favourite_state.items),
        timeout=5000,
    )

    # Multi-remove clears both rows — first show them by selecting the label.
    label_root = window._fav_tree.topLevelItem(0)
    assert label_root is not None
    games_label_node = label_root.child(0)
    assert games_label_node is not None
    window._fav_tree.setCurrentItem(games_label_node)
    qtbot.waitUntil(lambda: tree.topLevelItemCount() == 2, timeout=5000)
    for index in range(tree.topLevelItemCount()):
        node = tree.topLevelItem(index)
        if node is not None:
            idx = tree.indexFromItem(node)
            model.select(
                idx,
                QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
            )
    window._on_remove_favourite()
    qtbot.waitUntil(lambda: len(window._favourite_state.items) == 0, timeout=5000)
    window.close()


def test_favourite_expands_stored_snapshot(qtbot: QtBot, tmp_path: Path) -> None:
    # User decision 2026-12-27: favouriting clones the displayed result (here a
    # verified dictionary hit); expanding shows it without any further fetch.
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()
    window._open_favourite_menu()
    window._on_pick_favourite_label(None)
    qtbot.waitUntil(lambda: len(window._favourite_state.items) == 1, timeout=5000)
    assert window._favourite_state.items[0].result_json is not None

    node = window._fav_item_tree.topLevelItem(0)
    assert node is not None
    node.setExpanded(True)
    qtbot.waitUntil(
        lambda: (
            node.childCount() >= 1
            and (c := node.child(0)) is not None
            and c.text(0) != "(expand for detail)"
        ),
        timeout=5000,
    )
    # Expanded detail is ONE read-only text area, not per-line items.
    child = node.child(0)
    assert child is not None
    widget = window._fav_item_tree.itemWidget(child, 0)
    assert isinstance(widget, QTextEdit)
    joined = widget.toPlainText()
    assert "Verified local dictionary data" in joined
    assert "able to recover quickly" in joined

    # Regression (user report 2026-12-28): keyboard copy must work inside the
    # expanded detail. The area used FocusPolicy.NoFocus, so mouse selection
    # worked but Cmd/Ctrl+C never reached it; right-click→Copy did. Clicking
    # now focuses the area and Ctrl+A / Ctrl+C behave like any text widget.
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    # Regression guard: the detail area must accept keyboard focus (the old
    # NoFocus policy made mouse-select + Cmd/Ctrl+C dead). Offscreen platforms
    # don't grant real focus reliably, so assert the policy and dispatch the
    # key event straight to the widget — QTextEdit's native copy path runs.
    assert widget.focusPolicy() == Qt.FocusPolicy.ClickFocus
    widget.selectAll()
    QApplication.clipboard().setText("")
    QApplication.sendEvent(
        widget,
        QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier),
    )
    assert QApplication.clipboard().text() == joined
    window.close()


def test_settings_menu_action_and_shortcut(qtbot: QtBot, tmp_path: Path) -> None:
    # ADR-0006: Settings lives in the product menu + a dedicated window with the
    # platform shortcut (⌘, on macOS, Ctrl+, elsewhere).
    import sys

    from PySide6.QtGui import QKeySequence

    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    expected = "Cmd+," if sys.platform == "darwin" else "Ctrl+,"
    assert window._settings_action.shortcut() == QKeySequence(expected)

    # The settings tab is gone from the bar; the window opens on trigger.
    texts = [window._tabs.tabText(i) for i in range(window._tabs.count())]
    assert "Settings" not in texts
    window._settings_action.trigger()
    qtbot.waitUntil(lambda: window._settings_window.isVisible(), timeout=2000)
    window.close()


def test_route_input_smart_hybrid() -> None:
    # ADR-0005 routing predicate (pure function).
    from vocabloom.ui.main_window import route_input

    assert route_input("resilient") == "lookup"
    assert route_input("fire emblem") == "lookup"  # short phrase, no punctuation
    assert route_input("Hello, world") == "translate"  # sentence punctuation
    assert route_input("how are you today") == "translate"  # >3 words
    assert route_input("你好") == "translate"  # Han script
    assert route_input("line one\nline two") == "translate"


def test_resolve_direction_script_guard() -> None:
    # User report 2026-12-27: a stale combo direction made the model echo its
    # input; the script-aware guard swaps mismatched pairs.
    from vocabloom.ui.main_window import resolve_direction

    en_zh = (Language.EN, Language.ZH_HANS)
    zh_en = (Language.ZH_HANS, Language.EN)

    assert resolve_direction("hello, world", en_zh) == en_zh  # already correct
    assert resolve_direction("hello, world", zh_en) == en_zh  # Latin input swaps
    assert resolve_direction("你好，世界", en_zh) == zh_en  # Han input swaps
    assert resolve_direction("你好，世界", zh_en) == zh_en  # already correct


class _StubAudioCoordinator:
    """ADR-0007 test double: returns canned clips, records calls + consent."""

    def __init__(self, clips: tuple[object, ...], *, enabled: bool = False) -> None:
        self._clips = clips
        self.calls: list[str] = []
        self.enabled = enabled

    def set_enabled(self, value: bool) -> None:
        self.enabled = value

    async def pronunciations(self, headword: str, language: object) -> tuple[object, ...]:
        self.calls.append(headword)
        return self._clips


def _pronounce_button(window: MainWindow) -> QPushButton | None:
    return next((b for b in window.findChildren(QPushButton) if b.text().startswith("🔊")), None)


def test_pronunciation_consent_prompt_then_play(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ADR-0007 consent flow: speaker button appears on verified hits WITHOUT
    # network; first click asks once (Yes persists), then clips render with
    # per-file license attribution and play from the cached file.
    from vocabloom.bootstrap import build_services
    from vocabloom.domain.models import AudioClip
    from vocabloom.ui import main_window as mw

    audio_file = tmp_path / "en-uk-hello.ogg"
    audio_file.write_bytes(b"OGGS")
    clip = AudioClip(
        variant="uk",
        filename="en-uk-hello.ogg",
        url="https://upload.wikimedia.org/x/en-uk-hello.ogg",
        license_short="CC BY 3.0 us",
        artist="Speaker",
        local_path=str(audio_file),
    )
    stub = _StubAudioCoordinator((clip,))

    app_state = AppStateRepository(tmp_path / "app.sqlite")
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        provider=None,
        app_state=app_state,
        audio=stub,  # type: ignore[arg-type]
    )
    window = MainWindow(services)
    qtbot.addWidget(window)

    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()

    # Button visible immediately; NO fetch happened yet (consent gate).
    button = _pronounce_button(window)
    assert button is not None
    assert button.text() == "🔊 Pronounce"
    qtbot.wait(150)
    assert stub.calls == []

    prompts: list[str] = []
    monkeypatch.setattr(
        mw.QMessageBox,
        "question",
        staticmethod(
            lambda *a: (
                (prompts.append(str(a[2])) if len(a) > 2 else None)
                or mw.QMessageBox.StandardButton.Yes
            )
        ),
    )
    button.click()
    qtbot.waitUntil(lambda: len(stub.calls) == 1, timeout=5000)
    assert prompts
    assert "resilient" in prompts[0]

    # Consent persisted + per-variant buttons with license attribution.
    stored = asyncio.run(app_state.get_setting("audio_enabled", "0"))
    assert stored == "1"
    qtbot.waitUntil(
        lambda: any(b.text() == "🔊 UK" for b in window.findChildren(QPushButton)),
        timeout=5000,
    )
    uk = next(b for b in window.findChildren(QPushButton) if b.text() == "🔊 UK")
    assert "CC BY 3.0 us" in uk.toolTip()

    uk.click()
    qtbot.wait(100)
    assert window._audio_player is not None
    assert audio_file.name in (window._audio_player.source().toString())
    window.close()


def test_pronunciation_consent_decline_makes_no_request(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vocabloom.bootstrap import build_services
    from vocabloom.ui import main_window as mw

    stub = _StubAudioCoordinator(())
    app_state = AppStateRepository(tmp_path / "app.sqlite")
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        provider=None,
        app_state=app_state,
        audio=stub,  # type: ignore[arg-type]
    )
    window = MainWindow(services)
    qtbot.addWidget(window)

    monkeypatch.setattr(
        mw.QMessageBox,
        "question",
        staticmethod(lambda *a, **k: mw.QMessageBox.StandardButton.No),
    )
    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()
    button = _pronounce_button(window)
    assert button is not None
    button.click()
    qtbot.wait(200)
    assert stub.calls == []  # decline ⇒ zero network, zero persistence
    stored = asyncio.run(app_state.get_setting("audio_enabled", "0"))
    assert stored != "1"
    window.close()


def test_no_audio_buttons_without_coordinator(qtbot: QtBot, tmp_path: Path) -> None:
    # Demo/storage-less mode degrades honestly: no buttons, no crash.
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()
    qtbot.wait(200)
    assert _pronounce_button(window) is None
    window.close()


def test_audio_feedback_lines_reach_process_log(qtbot: QtBot, tmp_path: Path) -> None:
    # ADR-0007 follow-up (user report): downloads must be visible — the worker
    # emits human-readable progress lines that land in the Dictionary log.
    from vocabloom.bootstrap import build_services

    stub = _StubAudioCoordinator((), enabled=True)  # consent already given
    app_state = AppStateRepository(tmp_path / "app.sqlite")
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        provider=None,
        app_state=app_state,
        audio=stub,  # type: ignore[arg-type]
    )
    window = MainWindow(services)
    qtbot.addWidget(window)

    feedback: list[str] = []
    window._worker.audio_feedback.connect(feedback.append)

    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()
    button = _pronounce_button(window)
    assert button is not None
    button.click()
    qtbot.waitUntil(lambda: len(stub.calls) == 1, timeout=5000)
    qtbot.waitUntil(
        lambda: any(line.startswith("Started pronunciation fetch") for line in feedback),
        timeout=5000,
    )
    assert any(line.startswith("No-result recordings") for line in feedback)
    window.close()


def test_bookmark_export_import_buttons_present(qtbot: QtBot, tmp_path: Path) -> None:
    # User request 2026-12-28: interchange controls live on the Bookmark tab.
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)
    texts = {b.text() for b in window.findChildren(QPushButton)}
    # User request 2026-12-28: short button names; the format lives in tooltips.
    assert "Export" in texts
    assert "Import" in texts
    export_tip = window._export_bookmarks_button.toolTip()
    import_tip = window._import_bookmarks_button.toolTip()
    assert "Anki" in export_tip
    assert "::" in export_tip
    assert "Anki" in import_tip
    assert "top level" in import_tip
    # The fallback-label input is gone (user decision 2026-12-28).
    assert not hasattr(window, "_import_fallback_edit")
    window.close()


def test_import_without_deck_info_lands_at_root(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # User decision 2026-12-28: no fallback-label input — files whose deck info
    # is absent import unlabelled at the tree root instead.
    from vocabloom.ui import main_window as mw

    source = tmp_path / "English__Gaming.txt"
    source.write_text(
        "#separator:tab\n#html:true\nhello\tback<br>text\tagreeting\n", encoding="utf-8"
    )
    monkeypatch.setattr(
        mw.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(source), ""))
    )

    app_state = AppStateRepository(tmp_path / "app.sqlite")
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES), provider=None, app_state=app_state
    )
    window = MainWindow(services)
    qtbot.addWidget(window)
    window._on_import_bookmarks()
    qtbot.waitUntil(lambda: len(asyncio.run(app_state.list_favourites())) == 1, timeout=5000)
    items = asyncio.run(app_state.list_favourites())
    assert len(items) == 1
    assert items[0].headword == "hello"
    # No deck column in the file → root: no labels created at all.
    assert items[0].label_id is None
    assert asyncio.run(app_state.list_labels()) == ()
    # HTML back-field stored as safe plain text.
    note = items[0].note or ""
    assert "<br>" not in note
    assert "back" in note
    window.close()


def test_apkg_import_refreshes_bookmark_tab(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Regression for user report 2026-12-28: import applied rows but never
    # refreshed the UI ("imported 451 … nothing shown up").
    from vocabloom.infrastructure.anki.apkg import ApkgExportRow, write_apkg
    from vocabloom.ui import main_window as mw

    source = tmp_path / "deck.apkg"
    source.write_bytes(
        write_apkg(
            (
                ApkgExportRow(
                    headword="hello", back_html="<br>greeting", deck_segments=("English", "Gaming")
                ),
            )
        )
    )
    monkeypatch.setattr(
        mw.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(source), ""))
    )

    app_state = AppStateRepository(tmp_path / "app.sqlite")
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES), provider=None, app_state=app_state
    )
    window = MainWindow(services)
    qtbot.addWidget(window)

    window._on_import_bookmarks()
    # The label tree must gain the imported chain without any manual refresh.
    qtbot.waitUntil(
        lambda: any(text == "English" for text in _tree_node_texts(window._fav_tree)),
        timeout=5000,
    )
    window.close()


def _tree_node_texts(tree: QTreeWidget) -> list[str]:
    texts: list[str] = []

    def walk(item: object) -> None:
        if item is None:
            return
        texts.append(str(item.text(0)))  # type: ignore[union-attr]
        for index in range(item.childCount()):  # type: ignore[union-attr]
            walk(item.child(index))  # type: ignore[union-attr]

    for index in range(tree.topLevelItemCount()):
        walk(tree.topLevelItem(index))
    return texts


def test_delete_label_warns_before_removing_items(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # User decision 2026-12-28: destructive subtree delete confirms first;
    # No keeps everything, Yes removes the subtree's bookmarks.
    from vocabloom.ui import main_window as mw

    app_state = AppStateRepository(tmp_path / "app.sqlite")

    async def seed() -> None:
        parent = await app_state.create_label("English")
        child = await app_state.create_label("Gaming", parent)
        await app_state.add_favourite("hello", Language.EN, label_id=child)

    asyncio.run(seed())
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES), provider=None, app_state=app_state
    )
    window = MainWindow(services)
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: len(window._favourite_state.labels) == 2, timeout=5000)

    node = next(n for n in _tree_node_texts_iter(window._fav_tree) if n.text(0) == "Gaming")
    window._fav_tree.setCurrentItem(node)

    answers: list[str] = []
    monkeypatch.setattr(
        mw.QMessageBox,
        "question",
        staticmethod(
            lambda *a, **k: (answers.append("asked"), mw.QMessageBox.StandardButton.No)[1]
        ),
    )
    window._on_delete_label()
    qtbot.wait(200)
    assert answers == ["asked"]
    assert len(asyncio.run(app_state.list_favourites())) == 1

    monkeypatch.setattr(
        mw.QMessageBox,
        "question",
        staticmethod(lambda *a, **k: mw.QMessageBox.StandardButton.Yes),
    )
    window._on_delete_label()
    qtbot.waitUntil(lambda: len(asyncio.run(app_state.list_favourites())) == 0, timeout=5000)
    labels = {label.name for label in asyncio.run(app_state.list_labels())}
    assert "Gaming" not in labels
    assert "English" in labels
    window.close()


def _tree_node_texts_iter(tree: QTreeWidget) -> Iterator[QTreeWidgetItem]:
    def walk(item: QTreeWidgetItem) -> Iterator[QTreeWidgetItem]:
        yield item
        for index in range(item.childCount()):
            child = item.child(index)
            if child is not None:
                yield from walk(child)

    for index in range(tree.topLevelItemCount()):
        top = tree.topLevelItem(index)
        if top is not None:
            yield from walk(top)


def test_delete_label_repaints_tree_and_list(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # User report 2026-12-28: log said "deleted with 241 bookmark(s)" but the UI
    # kept showing the old tree/list. Assert widget state, not just the store.
    from vocabloom.ui import main_window as mw

    app_state = AppStateRepository(tmp_path / "app.sqlite")

    async def seed() -> None:
        parent = await app_state.create_label("English")
        child = await app_state.create_label("Gaming", parent)
        for word in ("hello", "ache"):
            await app_state.add_favourite(word, Language.EN, label_id=child)

    asyncio.run(seed())
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES), provider=None, app_state=app_state
    )
    window = MainWindow(services)
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: len(window._favourite_state.labels) == 2, timeout=5000)

    node = next(n for n in _tree_node_texts_iter(window._fav_tree) if n.text(0) == "Gaming")
    window._fav_tree.setCurrentItem(node)
    qtbot.waitUntil(lambda: len(window._fav_items_shown) == 2, timeout=5000)

    monkeypatch.setattr(
        mw.QMessageBox,
        "question",
        staticmethod(lambda *a, **k: mw.QMessageBox.StandardButton.Yes),
    )
    window._on_delete_label()

    # The deleted label node must disappear from the tree…
    qtbot.waitUntil(
        lambda: all(item.text(0) != "Gaming" for item in _tree_node_texts_iter(window._fav_tree)),
        timeout=5000,
    )
    # …and the item list must not keep showing its bookmarks.
    qtbot.waitUntil(lambda: len(window._fav_items_shown) == 0, timeout=5000)
    window.close()


def test_delete_label_log_names_what_was_deleted(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # User request 2026-12-28: the log must record WHAT was deleted — label
    # name plus how many bookmarks/sub-labels went with it.
    from vocabloom.ui import main_window as mw

    app_state = AppStateRepository(tmp_path / "app.sqlite")

    async def seed() -> None:
        parent = await app_state.create_label("English")
        child = await app_state.create_label("Gaming", parent)
        for word in ("hello", "ache"):
            await app_state.add_favourite(word, Language.EN, label_id=child)

    asyncio.run(seed())
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES), provider=None, app_state=app_state
    )
    window = MainWindow(services)
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: len(window._favourite_state.labels) == 2, timeout=5000)

    node = next(n for n in _tree_node_texts_iter(window._fav_tree) if n.text(0) == "Gaming")
    window._fav_tree.setCurrentItem(node)
    monkeypatch.setattr(
        mw.QMessageBox,
        "question",
        staticmethod(lambda *a, **k: mw.QMessageBox.StandardButton.Yes),
    )
    window._on_delete_label()
    qtbot.waitUntil(
        lambda: any(
            line.startswith("Deleted label 'Gaming'") for line in window._fav_log.snapshot()
        ),
        timeout=5000,
    )
    line = next(entry for entry in window._fav_log.snapshot() if entry.startswith("Deleted label"))
    assert "2 bookmarks" in line
    assert "0 sub-labels" in line
    window.close()
