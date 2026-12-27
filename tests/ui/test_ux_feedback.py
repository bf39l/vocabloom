# Smoke/UI tests deliberately reach into widget internals until the view layer
# stabilises; this exception is scoped to this file only.
# pyright: reportPrivateUsage=false
"""UI tests for the 2026-12-26 field-feedback fixes (plan §11 amendment).

Covers: transient copy confirmation, explicit terminal feedback for model
operations (verify pass/fail family), and Settings reachability at the default
window size (scrollable content + minimum window size). No network; the verify
test uses a real ModelManagement against a wrong-content temp file — hashing a
few bytes is instant and deterministic.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QApplication, QScrollArea
from pytestqt.qtbot import QtBot

from ai_dictionary.bootstrap import build_services
from ai_dictionary.infrastructure.runtime.downloader import ModelDownloader
from ai_dictionary.infrastructure.runtime.manifest import bundle_profile
from ai_dictionary.infrastructure.runtime.model_management import ModelManagement
from ai_dictionary.infrastructure.storage.app_state import AppStateRepository
from ai_dictionary.testing.fakes import (
    DEMO_ENTRIES,
    FakeLLMProvider,
    InMemoryLexiconRepository,
)
from ai_dictionary.ui.main_window import MainWindow


def _services(tmp_path: Path):  # type: ignore[no-untyped-def]
    return build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        provider=FakeLLMProvider(),
        app_state=AppStateRepository(tmp_path / "app.sqlite"),
    )


def test_copy_button_flashes_confirmation(qtbot: QtBot, tmp_path: Path) -> None:
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    window._search_edit.setText("resilient")
    with qtbot.waitSignal(window._worker.result_ready, timeout=5000):
        window._on_search()

    app = QApplication.instance()
    assert isinstance(app, QApplication)
    expected = window._result_view.toPlainText()
    assert expected  # sanity: something was rendered to copy

    window._copy_button.click()
    # Transient on-button confirmation (§11 amendment) + clipboard content.
    assert window._copy_button.text() == "Copied ✓"
    assert app.clipboard().text() == expected
    window.close()


def test_verify_failure_gives_explicit_feedback(qtbot: QtBot, tmp_path: Path) -> None:
    """Wrong-content artifact → CORRUPT status → verify click ends on FAILED text.

    The terminal message must survive the status refresh that precedes it
    (ordering rule in the worker bridge).
    """
    fake_model = tmp_path / "wrong.gguf"
    fake_model.write_bytes(b"not the pinned artifact")  # size+hash mismatch
    management = ModelManagement(
        profile=bundle_profile(),
        model_file=fake_model,
        downloader=ModelDownloader(),
    )
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        provider=FakeLLMProvider(),
        app_state=AppStateRepository(tmp_path / "app.sqlite"),
        model_management=management,
    )
    window = MainWindow(services)
    qtbot.addWidget(window)

    # Startup status emission: wrong size → corrupt text. Wait for the label
    # CONTENT, not button state — buttons are enabled at construction before
    # any emission arrives (the established pattern from the MISSING test).
    qtbot.waitUntil(lambda: "corrupt" in window._model_status_label.text().lower(), timeout=5000)
    assert window._model_verify_button.isEnabled()

    window._on_verify_model()
    # Immediate acknowledgement, then the explicit terminal result.
    qtbot.waitUntil(lambda: "FAILED" in window._model_status_label.text(), timeout=10000)
    assert "Error:" in window._model_status_label.text()
    window.close()


def test_settings_window_scrollable_and_main_has_minimum(qtbot: QtBot, tmp_path: Path) -> None:
    """Field feedback: Settings content was unreachable at the old 640×520.

    ADR-0006 moved Settings into its own window; the scrollability guarantee
    travels with it.
    """
    window = MainWindow(_services(tmp_path))
    qtbot.addWidget(window)

    scrolls = [w for w in window._settings_window.findChildren(QScrollArea)]
    assert any(s.widgetResizable() for s in scrolls)
    minimum = window.minimumSize()
    assert minimum.width() >= 720
    assert minimum.height() >= 540
    window.close()
