# Smoke/UI tests deliberately reach into widget internals until the view layer
# stabilises; this exception is scoped to this file only.
# pyright: reportPrivateUsage=false
"""UI tests for the §11 appearance theme (System / Light / Dark).

Palette application is synchronous, so color assertions need no worker waits;
persistence roundtrips go through the real AppStateRepository on tmp_path with
the established wait-then-read pattern. No model binary or network involved.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from ai_dictionary.bootstrap import ApplicationServices, build_services
from ai_dictionary.infrastructure.storage.app_state import AppStateRepository
from ai_dictionary.testing.fakes import (
    DEMO_ENTRIES,
    FakeLLMProvider,
    InMemoryLexiconRepository,
)
from ai_dictionary.ui.main_window import MainWindow, _build_palette


def _services(tmp_path: Path) -> tuple[ApplicationServices, AppStateRepository]:
    app_state = AppStateRepository(tmp_path / "app.sqlite")
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        provider=FakeLLMProvider(),
        app_state=app_state,
    )
    return services, app_state


def test_palette_builder_is_deterministic_and_opposed() -> None:
    light = _build_palette(dark=False)
    dark = _build_palette(dark=True)
    role = QPalette.ColorRole.Window

    assert light.color(role).lightness() > dark.color(role).lightness()
    # Text inverts against the window for contrast.
    text_role = QPalette.ColorRole.WindowText
    assert dark.color(text_role).lightness() > light.color(text_role).lightness()


def test_theme_applies_synchronously(qtbot: QtBot, tmp_path: Path) -> None:
    services, _app_state = _services(tmp_path)
    window = MainWindow(services)
    qtbot.addWidget(window)

    app = QApplication.instance()
    assert isinstance(app, QApplication)

    window._apply_theme_setting("dark")
    dark_window = app.palette().color(QPalette.ColorRole.Window).lightness()
    assert dark_window < 100  # the explicit dark palette landed

    window._apply_theme_setting("light")
    light_window = app.palette().color(QPalette.ColorRole.Window).lightness()
    assert light_window > 200  # and back again — both selections force colors

    # System mode on a headless platform resolves to the light fallback.
    window._apply_theme_setting("system")
    assert app.palette().color(QPalette.ColorRole.Window).lightness() == light_window
    window.close()


def test_theme_selection_persists(qtbot: QtBot, tmp_path: Path) -> None:
    services, app_state = _services(tmp_path)
    window = MainWindow(services)
    qtbot.addWidget(window)

    index = window._theme_combo.findData("dark")
    assert index >= 0
    window._theme_combo.setCurrentIndex(index)  # fires currentIndexChanged → set_theme
    qtbot.wait(150)  # the setting write lands on the worker loop

    stored = asyncio.run(app_state.get_setting("theme"))
    assert stored == "dark"
    window.close()


def test_invalid_persisted_theme_degrades_to_system(qtbot: QtBot, tmp_path: Path) -> None:
    services, app_state = _services(tmp_path)
    asyncio.run(app_state.set_setting("theme", "neon"))  # corrupt/unexpected value

    window = MainWindow(services)
    qtbot.addWidget(window)

    # The refresh emission sanitises; the combo settles on System.
    qtbot.waitUntil(lambda: window._theme_combo.currentData() == "system", timeout=5000)
    assert window._theme_mode == "system"
    window.close()
