"""Persistence tests for the rewrite history table (plan §11 amendment 2026-12-27).

Real AppStateRepository on tmp_path — no model, no network. Covers CRUD,
newest-first ordering and the §12 history-toggle gate.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ai_dictionary.infrastructure.storage.app_state import AppStateRepository


@pytest.fixture
def repo(tmp_path: Path) -> AppStateRepository:
    return AppStateRepository(tmp_path / "app.sqlite")


async def test_record_list_delete_clear(repo: AppStateRepository) -> None:
    await repo.record_rewrite(
        original_text="hey team", tone="neutral", rewritten="Hello team.", note=None, cached=False
    )
    items = await repo.list_rewrites()
    assert len(items) == 1
    first = items[0]
    assert first.original_text == "hey team"
    assert first.tone == "neutral"
    assert first.rewritten == "Hello team."
    assert first.note is None
    assert first.cached is False
    assert first.created_at_utc

    await repo.record_rewrite(
        original_text="second", tone="concise", rewritten="Second.", note="tightened", cached=False
    )
    items = await repo.list_rewrites()
    assert len(items) == 2
    assert [item.original_text for item in items] == ["second", "hey team"]  # newest first

    await repo.delete_rewrite_item(first.id)
    items = await repo.list_rewrites()
    assert [item.original_text for item in items] == ["second"]

    await repo.clear_rewrites()
    assert await repo.list_rewrites() == ()


async def test_toggle_gates_recording(repo: AppStateRepository) -> None:
    # §12: the history toggle lives inside the store; disabled → nothing stored.
    await repo.set_setting("history_enabled", "0")
    await repo.record_rewrite(
        original_text="hey team", tone="neutral", rewritten="Hello team.", note=None, cached=False
    )
    assert await repo.list_rewrites() == ()
