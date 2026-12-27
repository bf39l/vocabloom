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
from pathlib import Path
from typing import TypeVar, cast

from pydantic import BaseModel
from pytestqt.qtbot import QtBot

from ai_dictionary.application.retrieval import RetrievalPolicy
from ai_dictionary.bootstrap import ApplicationServices, build_services
from ai_dictionary.domain.enums import EvidenceKind, Language, LookupStatus
from ai_dictionary.domain.models import (
    GenerationRequest,
    LookupResult,
    Origin,
    TranslationDraft,
    TranslationResult,
)
from ai_dictionary.domain.protocols import LLMProvider
from ai_dictionary.infrastructure.storage.app_state import AppStateRepository
from ai_dictionary.testing.fakes import (
    DEMO_ENTRIES,
    FakeLLMProvider,
    FakeTranslationProvider,
    InMemoryLexiconRepository,
)
from ai_dictionary.ui.main_window import (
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

    window._tabs.setCurrentIndex(1)
    window._translate_input.setPlainText("Hello, world")
    with qtbot.waitSignal(window._worker.translation_ready, timeout=5000):
        window._on_translate()

    assert "你好，世界" in window._translate_output.toPlainText()
    assert "AI-generated — unverified" in window._translate_status.text()

    # The successful translation reached history (§12).
    window._worker.refresh_app_state()
    qtbot.waitUntil(lambda: len(window._history_items) == 1, timeout=5000)
    assert window._history_items[0].kind == "translation"
    window.close()


# -- history & favourites ------------------------------


def test_history_delete_and_clear(qtbot: QtBot, tmp_path: Path) -> None:
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    for term in ("resilient", "run"):
        window._search_edit.setText(term)
        with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
            window._on_search()

    window._worker.refresh_app_state()
    qtbot.waitUntil(lambda: len(window._history_items) == 2, timeout=5000)

    window._history_list.setCurrentRow(0)
    window._on_delete_history()
    qtbot.waitUntil(lambda: len(window._history_items) == 1, timeout=5000)

    window._on_clear_history()
    qtbot.waitUntil(lambda: len(window._history_items) == 0, timeout=5000)
    window.close()


def test_history_toggle_disables_recording(qtbot: QtBot, tmp_path: Path) -> None:
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    # Baseline: one recorded lookup while history is enabled.
    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()
    window._worker.refresh_app_state()
    qtbot.waitUntil(lambda: len(window._history_items) == 1, timeout=5000)

    # Disable storage (§12 user control); the setting write lands on the loop.
    window._history_checkbox.setChecked(False)  # fires toggled → set_history_enabled
    qtbot.wait(100)

    # A second lookup must NOT be recorded — count stays at the baseline.
    window._search_edit.setText("run")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()
    window._worker.refresh_app_state()
    qtbot.wait(200)  # give a wrongful record time to land if the toggle failed
    assert len(window._history_items) == 1
    window.close()


def test_favourite_add_and_remove(qtbot: QtBot, tmp_path: Path) -> None:
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()

    # waitUntil (not waitSignal): the initial refresh_app_state emission can
    # race the click; polling the populated state is deterministic.
    window._favourite_button.click()
    qtbot.waitUntil(lambda: len(window._favourite_items) == 1, timeout=5000)
    assert window._favourite_items[0].headword == "resilient"

    window._favourites_list.setCurrentRow(0)
    window._on_remove_favourite()
    qtbot.waitUntil(lambda: len(window._favourite_items) == 0, timeout=5000)
    window.close()


def test_reopen_history_switches_tab(qtbot: QtBot, tmp_path: Path) -> None:
    window = MainWindow(_services(tmp_path, provider=_DualProvider()))
    qtbot.addWidget(window)

    # Record one lookup and one translation.
    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()
    window._tabs.setCurrentIndex(1)
    window._translate_input.setPlainText("Hello")
    with qtbot.waitSignal(window._worker.translation_ready, timeout=5000):
        window._on_translate()

    window._worker.refresh_app_state()
    qtbot.waitUntil(lambda: len(window._history_items) == 2, timeout=5000)

    # Reopen the translation entry → Translate tab populated and focused.
    window._tabs.setCurrentIndex(0)
    window._history_list.setCurrentRow(0)  # newest first = the translation
    window._on_reopen_history()
    assert window._tabs.currentIndex() == 1
    assert "你好，世界" in window._translate_output.toPlainText()

    # Reopen the lookup entry → Dictionary tab populated and focused.
    window._history_list.setCurrentRow(1)
    window._on_reopen_history()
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
    assert window._tabs.count() == 5
    assert window._model_verify_button.isEnabled() is False
    assert window._model_download_button.isEnabled() is False
    assert "unavailable" in window._model_status_label.text().lower()
    window.close()


def test_settings_tab_reflects_missing_bundle_model(qtbot: QtBot, tmp_path: Path) -> None:
    """Startup status emission drives the Settings view (stat-only, no network)."""
    from ai_dictionary.infrastructure.runtime.downloader import ModelDownloader
    from ai_dictionary.infrastructure.runtime.manifest import bundle_profile
    from ai_dictionary.infrastructure.runtime.model_management import ModelManagement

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
    assert window._tabs.count() == 5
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

    from ai_dictionary.ui.main_window import _format_timestamp

    now = datetime(2026, 12, 27, 14, 32)
    assert _format_timestamp(datetime(2026, 12, 27, 9, 5), now=now) == "09:05"
    assert _format_timestamp(datetime(2026, 12, 1, 8, 0), now=now) == "Dec 1, 08:00"
    assert _format_timestamp(datetime(2025, 3, 4, 7, 30), now=now) == "Mar 4, 2025 07:30"
