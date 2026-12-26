# Smoke/UI tests deliberately reach into widget internals until the view layer
# stabilises; this exception is scoped to this file only.
# pyright: reportPrivateUsage=false
"""ProcessLogPanel unit + integration tests (plan §11 amendment 2026-12-27b).

No window show needed: line accumulation and toggle state are asserted through
the panel's own model, not Qt visibility.
"""

from __future__ import annotations

from pathlib import Path

from pytestqt.qtbot import QtBot

from ai_dictionary.bootstrap import build_services
from ai_dictionary.infrastructure.storage.app_state import AppStateRepository
from ai_dictionary.testing.fakes import DEMO_ENTRIES, InMemoryLexiconRepository
from ai_dictionary.ui.main_window import MainWindow
from ai_dictionary.ui.process_log import ProcessLogPanel


def test_append_records_timestamped_lines_and_caps() -> None:
    panel = ProcessLogPanel()
    for i in range(ProcessLogPanel.MAX_LINES + 50):
        panel.append(f"line {i}")

    lines = panel._lines
    assert len(lines) == ProcessLogPanel.MAX_LINES  # oldest trimmed first
    assert "line 249" in lines[-1]
    assert "·" in lines[0]  # timestamp separator present


def test_toggle_flips_arrow_and_renders() -> None:
    panel = ProcessLogPanel()
    panel.append("hello process")

    assert panel._toggle.text().endswith("▸")
    panel._toggle.click()
    assert panel._toggle.text().endswith("▾")
    assert "hello process" in panel._view.toPlainText()

    panel._toggle.click()
    assert panel._toggle.text().endswith("▸")


def test_every_tab_has_a_log_and_search_is_logged(qtbot: QtBot, tmp_path: Path) -> None:
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        app_state=AppStateRepository(tmp_path / "app.sqlite"),
    )
    window = MainWindow(services)
    qtbot.addWidget(window)

    # Amendment 2026-12-27b: each tab carries an expandable process log.
    for panel in (
        window._dictionary_log,
        window._translate_log,
        window._compose_log,
        window._history_log,
        window._settings_log,
    ):
        assert isinstance(panel, ProcessLogPanel)

    window._search_edit.setText("resilient")
    window._on_search()
    assert any("submitted" in line for line in window._dictionary_log._lines)
    window.close()
