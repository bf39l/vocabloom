# Smoke/UI tests deliberately reach into widget internals until the view layer
# stabilises; this exception is scoped to this file only.
# pyright: reportPrivateUsage=false
"""UI tests for the ADR-0001 AI backend settings (Settings tab).

Real AppStateRepository + FileKeyStore on tmp_path, shipped fakes as provider —
no model binary and no network involved. Synchronization follows the established
bridge-race lesson: poll populated state with waitUntil rather than relying on
signal ordering against the initial refresh emission.
"""

from __future__ import annotations

import asyncio
import stat
import sys
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from vocabloom.bootstrap import ApplicationServices, build_services
from vocabloom.infrastructure.secrets import FileKeyStore
from vocabloom.infrastructure.storage.app_state import AppStateRepository
from vocabloom.testing.fakes import (
    DEMO_ENTRIES,
    FakeLLMProvider,
    InMemoryLexiconRepository,
)
from vocabloom.ui.main_window import MainWindow


def _services(
    tmp_path: Path, *, with_storage: bool = True
) -> tuple[ApplicationServices, AppStateRepository | None, FileKeyStore | None]:
    if not with_storage:
        services = build_services(
            lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
            provider=FakeLLMProvider(),
        )
        return services, None, None
    app_state = AppStateRepository(tmp_path / "app.sqlite")
    keystore = FileKeyStore(tmp_path / "secrets.json")
    services = build_services(
        lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
        provider=FakeLLMProvider(),
        app_state=app_state,
        keystore=keystore,
    )
    return services, app_state, keystore


def _select_backend(window: MainWindow, value: str) -> None:
    index = window._backend_combo.findData(value)
    assert index >= 0
    window._backend_combo.setCurrentIndex(index)


def test_backend_selection_persists(qtbot: QtBot, tmp_path: Path) -> None:
    services, app_state, _keystore = _services(tmp_path)
    window = MainWindow(services)
    qtbot.addWidget(window)

    # Initial refresh enables the controls once persisted state arrives.
    qtbot.waitUntil(lambda: window._backend_combo.isEnabled(), timeout=5000)
    assert window._backend_combo.currentData() == "local"  # unset defaults to local

    _select_backend(window, "remote")
    qtbot.wait(150)  # the setting write lands on the worker loop

    stored = asyncio.run(app_state.get_setting("ai_backend")) if app_state else None
    assert stored == "remote"
    window.close()


def test_remote_widgets_only_enabled_for_remote(qtbot: QtBot, tmp_path: Path) -> None:
    services, _app_state, _keystore = _services(tmp_path)
    window = MainWindow(services)
    qtbot.addWidget(window)

    qtbot.waitUntil(lambda: window._backend_combo.isEnabled(), timeout=5000)
    # Default backend is "local": remote config widgets stay disabled.
    assert not window._provider_type_combo.isEnabled()
    assert not window._model_edit.isEnabled()
    assert not window._save_key_button.isEnabled()

    _select_backend(window, "remote")
    qtbot.wait(50)
    assert window._provider_type_combo.isEnabled()
    assert window._base_url_edit.isEnabled()
    assert window._model_edit.isEnabled()
    assert window._save_key_button.isEnabled()
    window.close()


@pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX permission bits are not enforced on Windows"
)
def test_remote_config_and_api_key_roundtrip(qtbot: QtBot, tmp_path: Path) -> None:
    services, app_state, keystore = _services(tmp_path)
    window = MainWindow(services)
    qtbot.addWidget(window)

    qtbot.waitUntil(lambda: window._backend_combo.isEnabled(), timeout=5000)
    _select_backend(window, "remote")
    qtbot.wait(50)

    # Provider config persists through the worker loop.
    window._base_url_edit.setText("https://llama.internal/v1")
    window._model_edit.setText("qwen3-4b")
    window._on_save_remote_config()
    qtbot.wait(150)
    assert asyncio.run(app_state.get_setting("remote_model")) == "qwen3-4b"  # type: ignore[union-attr]
    assert (
        asyncio.run(app_state.get_setting("remote_base_url")) == "https://llama.internal/v1"  # type: ignore[union-attr]
    )

    # API key lands in the owner-only credential file, never in settings.
    window._api_key_edit.setText("sk-user-supplied")
    window._on_save_api_key()
    # Poll the credential store itself — label substrings are ambiguous here
    # ("No API key stored…" contains "stored"; bridge-race lesson applies).
    qtbot.waitUntil(
        lambda: (
            keystore is not None and keystore.get("openai_compat.api_key") == "sk-user-supplied"
        ),
        timeout=5000,
    )
    assert keystore is not None
    key_path = tmp_path / "secrets.json"
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    # The status label follows (exact text — substring matching is ambiguous).
    qtbot.waitUntil(
        lambda: window._key_status_label.text() == "API key stored for this provider.",
        timeout=5000,
    )
    # The password field clears after saving (no lingering secret in the widget).
    assert window._api_key_edit.text() == ""

    # Forget removes it and the status label follows.
    window._on_forget_api_key()
    qtbot.waitUntil(lambda: "No API key" in window._key_status_label.text(), timeout=5000)
    assert keystore.get("openai_compat.api_key") is None
    window.close()


def test_demo_mode_disables_backend_controls(qtbot: QtBot, tmp_path: Path) -> None:
    services, _app_state, _keystore = _services(tmp_path, with_storage=False)
    window = MainWindow(services)
    qtbot.addWidget(window)

    # The unavailable-state emission arrives from the initial refresh.
    qtbot.waitUntil(lambda: "unavailable" in window._key_status_label.text(), timeout=5000)
    assert not window._backend_combo.isEnabled()
    assert not window._save_remote_button.isEnabled()
    window.close()
