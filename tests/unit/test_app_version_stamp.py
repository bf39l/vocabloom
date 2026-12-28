"""Window-title version stamp (user report 2026-12-28: releases read "dev").

The package constant is the source of truth; the git hash only decorates dev
checkouts. Packaged installs have no git and must still show a real version.
"""

from __future__ import annotations

import pytest

from vocabloom import __version__
from vocabloom.ui import main_window


def test_title_stamp_is_plain_version_without_git(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_window, "build_stamp", lambda: "dev")
    assert main_window.app_version_stamp() == __version__


def test_title_stamp_appends_dev_checkout_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_window, "build_stamp", lambda: "abc1234")
    assert main_window.app_version_stamp() == f"{__version__}+abc1234"


def test_package_version_is_release_shaped() -> None:
    # Guards the constant itself: a stray "dev"/placeholder would resurface in titles.
    parts = __version__.split(".")
    assert len(parts) >= 2
    assert all(part.isdigit() for part in parts[:2])
