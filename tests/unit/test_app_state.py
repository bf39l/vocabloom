"""Unit tests for app.sqlite persistence and §12 cache keys.

Covers migration separation (app-state tables never leak into the lexicon
pack), settings/history toggle, history CRUD ordering, favourite dedup,
cache round-trips, and cache-key sensitivity to every mandated component.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from vocabloom.application.cache import CacheContext, compute_cache_key
from vocabloom.domain.enums import CacheKind, Language, LookupStatus
from vocabloom.domain.models import HistoryRecord
from vocabloom.infrastructure.storage.app_state import AppStateRepository
from vocabloom.infrastructure.storage.database import (
    MIGRATIONS_APP_PACKAGE,
    load_migrations,
)


@pytest.fixture
def repo(tmp_path: Path) -> AppStateRepository:
    return AppStateRepository(tmp_path / "app.sqlite")


def _record(query: str = "resilient", kind: str = "lookup") -> HistoryRecord:
    return HistoryRecord(
        query=query,
        title=query,
        source_language=Language.EN,
        target_language=Language.ZH_HANS,
        kind=kind,  # type: ignore[arg-type]
        status=LookupStatus.FOUND,
        result_json='{"stub": true}',
    )


# -- migration separation ---------------------------------------------------------


def test_app_migrations_are_separate_from_lexicon_pack() -> None:
    lexicon = load_migrations()
    app = load_migrations(MIGRATIONS_APP_PACKAGE)
    # Lexicon pack: 001 init + 002 pack metadata (M3 provenance stamping).
    assert [m.version for m in lexicon] == [1, 2]
    assert [m.name for m in app] == [
        "001_app_state_init.sql",
        "002_web_cache.sql",
        # 003: rewrite-result cache (plan §11 amendment 2026-12-26).
        "003_rewrite_cache.sql",
        # 004: persistent rewrite history (§11 amendment 2026-12-27).
        "004_rewrite_history.sql",
        # 005: favourite label trees (ADR-0003).
        "005_favourite_labels.sql",
        "006_favourite_result_snapshot.sql",
        "007_lookup_cache_examples_kind.sql",
        "008_audio_cache.sql",
    ]
    # App-state migrations must never create lexicon-pack tables.
    assert not any("CREATE TABLE IF NOT EXISTS entries" in m.sql for m in app)


def test_fresh_db_gets_full_schema(tmp_path: Path) -> None:
    # Parent directories are created on demand; the file exists after init.
    AppStateRepository(tmp_path / "nested" / "app.sqlite")
    assert (tmp_path / "nested" / "app.sqlite").is_file()


# -- settings + history toggle ------------------------------------------------------


async def test_history_toggle_disables_storage(repo: AppStateRepository) -> None:
    await repo.set_setting("history_enabled", "0")
    assert await repo.history_enabled() is False

    await repo.record_history(_record())
    assert await repo.list_history() == ()  # nothing stored while disabled

    await repo.set_setting("history_enabled", "1")
    assert await repo.history_enabled() is True
    await repo.record_history(_record())
    assert len(await repo.list_history()) == 1


async def test_settings_round_trip_and_default(repo: AppStateRepository) -> None:
    assert await repo.get_setting("missing", "fallback") == "fallback"
    await repo.set_setting("k", "v1")
    await repo.set_setting("k", "v2")  # upsert, no duplicate rows
    assert await repo.get_setting("k") == "v2"


# -- history CRUD ---------------------------------------------------------------------


async def test_history_ordering_delete_and_clear(repo: AppStateRepository) -> None:
    for i in range(3):
        await repo.record_history(_record(query=f"word{i}"))

    items = await repo.list_history()
    assert [item.query for item in items] == ["word2", "word1", "word0"]  # newest first

    await repo.delete_history_item(items[0].id)
    remaining = await repo.list_history()
    assert len(remaining) == 2
    assert all(item.id != items[0].id for item in remaining)

    await repo.clear_history()
    assert await repo.list_history() == ()


async def test_clear_history_by_kind(repo: AppStateRepository) -> None:
    await repo.record_history(_record(query="resilient", kind="lookup"))
    await repo.record_history(_record(query="你好世界", kind="translation"))

    await repo.clear_history(kind="translation")
    items = await repo.list_history()
    assert len(items) == 1
    assert items[0].kind == "lookup"


async def test_result_json_round_trips(repo: AppStateRepository) -> None:
    await repo.record_history(_record())
    item = (await repo.list_history())[0]
    assert item.result_json == '{"stub": true}'
    assert item.source_language == "en"
    assert item.target_language == "zh-Hans"


# -- favourites ------------------------------------------------------------------------


async def test_favourites_dedup_and_remove(repo: AppStateRepository) -> None:
    await repo.add_favourite("run", Language.EN, source_entry_id="ecdict:123")
    await repo.add_favourite("run", Language.EN)  # UNIQUE → no-op, not an error
    items = await repo.list_favourites()
    assert len(items) == 1
    assert items[0].headword == "run"

    await repo.remove_favourite("run", Language.EN)
    assert await repo.list_favourites() == ()


# -- caches ------------------------------------------------------------------------------


async def test_lookup_cache_round_trip(repo: AppStateRepository) -> None:
    assert await repo.get_cached_lookup("k1") is None
    await repo.cache_lookup("k1", '{"status": "partial"}', CacheKind.AI_ONLY)
    assert await repo.get_cached_lookup("k1") == '{"status": "partial"}'
    # Replace semantics on re-put.
    await repo.cache_lookup("k1", '{"v": 2}', CacheKind.OFFLINE)
    assert await repo.get_cached_lookup("k1") == '{"v": 2}'


async def test_translation_cache_round_trip(repo: AppStateRepository) -> None:
    assert await repo.get_cached_translation("t1") is None
    await repo.cache_translation("t1", '{"translation": "你好"}')
    assert await repo.get_cached_translation("t1") == '{"translation": "你好"}'


# -- §12 cache-key sensitivity ---------------------------------------------------------------


def _context(
    model_fingerprint: str = "qwen3.5-4b-q4km",
    prompt_version: str = "v1",
    schema_version: int = 1,
    dataset_version: str = "dev-20261225",
) -> CacheContext:
    return CacheContext(
        model_fingerprint=model_fingerprint,
        prompt_version=prompt_version,
        schema_version=schema_version,
        dataset_version=dataset_version,
    )


def _key(
    *,
    task: str = "lookup",
    query_norm: str = "resilient",
    source_language: Language = Language.EN,
    target_language: Language = Language.ZH_HANS,
    context: CacheContext | None = None,
) -> str:
    return compute_cache_key(
        task=task,
        query_norm=query_norm,
        source_language=source_language,
        target_language=target_language,
        context=context if context is not None else _context(),
    )


def test_cache_key_is_deterministic() -> None:
    assert _key() == _key()


@pytest.mark.parametrize(
    "changed",
    [
        {"task": "translate"},
        {"query_norm": "Resilient"},
        {"source_language": Language.ZH_HANS},
        {"target_language": Language.EN},
        {"context": _context(model_fingerprint="qwen3-1.7b-q8_0")},
        {"context": _context(prompt_version="v2")},
        {"context": _context(schema_version=2)},
        {"context": _context(dataset_version="dev-20270101")},
    ],
)
def test_cache_key_changes_with_every_mandated_component(
    changed: dict[str, Any],
) -> None:
    # §12: any component change must invalidate — no stale cross-version hits.
    assert _key() != _key(**changed)


# -- coordinator integration (real repository, fake lexicon/provider) -------------------


class CountingProvider:
    """Wraps a provider to count generate() calls (cache-hit verification)."""

    def __init__(self, inner: object) -> None:
        self._inner = inner
        self.calls = 0

    async def generate(self, request: object, response_model: object) -> object:
        self.calls += 1
        return await self._inner.generate(request, response_model)  # type: ignore[attr-defined]

    async def close(self) -> None:
        pass


async def test_found_lookup_recorded_not_found_never(tmp_path: Path) -> None:
    from vocabloom.application.lookup import LookupCoordinator
    from vocabloom.testing.fakes import DEMO_ENTRIES, InMemoryLexiconRepository

    repo = AppStateRepository(tmp_path / "app.sqlite")
    coordinator = LookupCoordinator(
        lexicon=InMemoryLexiconRepository(entries=DEMO_ENTRIES), history=repo
    )

    result = await coordinator.lookup(
        "run", source_language=Language.EN, target_language=Language.ZH_HANS
    )
    assert result.status is LookupStatus.FOUND
    items = await repo.list_history()
    assert len(items) == 1
    assert items[0].kind == "lookup"
    assert items[0].title == "run"

    # NOT_FOUND never reaches history (§12).
    await coordinator.lookup(
        "zzzunknown", source_language=Language.EN, target_language=Language.ZH_HANS
    )
    assert len(await repo.list_history()) == 1


async def test_ai_lookup_cached_and_recorded_once(tmp_path: Path) -> None:
    from vocabloom.application.lookup import LookupCoordinator
    from vocabloom.domain.models import ModelLookupDraft, ModelSenseDraft
    from vocabloom.testing.fakes import FakeLLMProvider, InMemoryLexiconRepository

    repo = AppStateRepository(tmp_path / "app.sqlite")
    draft = ModelLookupDraft(headword="flurb", senses=(ModelSenseDraft(meaning_zh=("测试",)),))
    provider = CountingProvider(FakeLLMProvider(drafts=(draft,)))
    coordinator = LookupCoordinator(
        lexicon=InMemoryLexiconRepository(),
        provider=provider,  # type: ignore[arg-type]
        lookup_cache=repo,
        cache_context=_context(model_fingerprint="test-model"),
        history=repo,
    )

    first = await coordinator.lookup(
        "flurbleshooted", source_language=Language.EN, target_language=Language.ZH_HANS
    )
    assert first.status is LookupStatus.PARTIAL  # AI-only is never "verified found"
    assert not first.cached

    second = await coordinator.lookup(
        "flurbleshooted", source_language=Language.EN, target_language=Language.ZH_HANS
    )
    assert second.cached  # served from the offline cache
    assert provider.calls == 1  # model consulted exactly once
    # History holds the original success only — replays are not re-recorded.
    assert len(await repo.list_history()) == 1


# -- ADR-0003: favourite label trees + per-tab searchable history -------------------------


async def test_label_tree_nesting(repo: AppStateRepository) -> None:
    games = await repo.create_label("Games")
    fe = await repo.create_label("Fire Emblem", parent_id=games)
    deep = await repo.create_label("xxx", parent_id=fe)

    labels = {label.id: label for label in await repo.list_labels()}
    assert labels[fe].parent_id == games
    assert labels[deep].parent_id == fe
    assert labels[games].parent_id is None


async def test_duplicate_label_per_parent_rejected(repo: AppStateRepository) -> None:
    from vocabloom.domain.errors import InvalidQueryError

    await repo.create_label("Games")
    with pytest.raises(InvalidQueryError):
        await repo.create_label("Games")  # same name, same level → rejected
    other = await repo.create_label("RPG")
    await repo.create_label("Games", parent_id=other)  # different level → fine


async def test_invalid_label_names_rejected(repo: AppStateRepository) -> None:
    from vocabloom.domain.errors import InvalidQueryError

    with pytest.raises(InvalidQueryError):
        await repo.create_label("   ")
    with pytest.raises(InvalidQueryError):
        await repo.create_label("x" * 65)


async def test_favourite_label_assign_move_and_root(repo: AppStateRepository) -> None:
    games = await repo.create_label("Games")
    await repo.add_favourite("run", Language.EN, label_id=games)

    items = {item.headword: item for item in await repo.list_favourites()}
    assert items["run"].label_id == games

    await repo.set_favourite_label(items["run"].id, None)  # back to root bucket
    moved = (await repo.list_favourites())[0]
    assert moved.label_id is None


async def test_delete_label_removes_subtree_items(repo: AppStateRepository) -> None:
    # User decision 2026-12-28 supersedes ADR-0003 re-parenting: deleting a
    # label removes the bookmarks under it (and its sub-labels), siblings intact.
    parent = await repo.create_label("English")
    child = await repo.create_label("Gaming", parent)
    sibling = await repo.create_label("Music", None)
    await repo.add_favourite("hello", Language.EN, label_id=child)
    await repo.add_favourite("ache", Language.EN, label_id=parent)
    await repo.add_favourite("run", Language.EN, label_id=sibling)

    await repo.delete_label(child)

    labels = {label.name for label in await repo.list_labels()}
    assert "Gaming" not in labels
    assert {"English", "Music"} <= labels
    headwords = {item.headword for item in await repo.list_favourites()}
    assert headwords == {"ache", "run"}  # hello lived under the deleted subtree


async def test_history_kind_filter_and_literal_search(repo: AppStateRepository) -> None:
    await repo.record_history(_record("fire emblem", kind="lookup"))
    await repo.record_history(_record("hello world", kind="translation"))

    lookups = await repo.list_history(kind="lookup")
    assert [item.query for item in lookups] == ["fire emblem"]

    # User wildcards stay literal: "a%b" must not match "axxb".
    await repo.record_history(_record("a%b", kind="lookup"))
    await repo.record_history(_record("axxb", kind="lookup"))
    hits = await repo.list_history(query_contains="a%b")
    assert [item.query for item in hits] == ["a%b"]


async def test_history_cap_prunes_per_kind(
    repo: AppStateRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vocabloom.infrastructure.storage import app_state as module

    monkeypatch.setattr(module, "HISTORY_CAP_PER_KIND", 3)
    for i in range(5):
        await repo.record_history(_record(f"lookup-{i}", kind="lookup"))
        await repo.record_history(_record(f"trans-{i}", kind="translation"))

    lookups = await repo.list_history(kind="lookup")
    translations = await repo.list_history(kind="translation")
    assert len(lookups) == 3
    assert len(translations) == 3
    # Newest survive per kind independently.
    assert {item.query for item in lookups} == {"lookup-2", "lookup-3", "lookup-4"}


def test_favourite_snapshot_round_trip(tmp_path: Path) -> None:
    # Migration 006: the cloned lookup result survives a store/read cycle and
    # stays NULL for rows added without one (pre-snapshot fallback path).
    repo = AppStateRepository(tmp_path / "app.sqlite")

    async def run() -> tuple[str | None, str | None]:
        await repo.add_favourite("resilient", Language.EN, result_json='{"query": "x"}')
        await repo.add_favourite("plateau", Language.EN)
        items = {i.headword: i for i in await repo.list_favourites()}
        return items["resilient"].result_json, items["plateau"].result_json

    with_snapshot, without = asyncio.run(run())
    assert with_snapshot == '{"query": "x"}'
    assert without is None


async def test_duplicate_label_names_raise_domain_errors(repo: AppStateRepository) -> None:
    # The unique index is the last line of defence; duplicate create/rename must
    # surface as honest domain errors, never a raw IntegrityError crash.
    from vocabloom.domain.errors import InvalidQueryError

    english = await repo.create_label("English")
    with pytest.raises(InvalidQueryError):
        await repo.create_label("English")
    gaming = await repo.create_label("Gaming", english)
    music = await repo.create_label("Music", english)
    # Renaming onto an existing sibling's name must raise, not hit the index.
    with pytest.raises(InvalidQueryError):
        await repo.rename_label(music, "Gaming")
    assert gaming != music


async def test_delete_label_with_colliding_top_level_sibling(repo: AppStateRepository) -> None:
    # User DB shape that crashed deletion 2026-12-28: a top-level 'Gaming' AND
    # English>Gaming. With foreign_keys=ON the parent_id FK's ON DELETE SET NULL
    # re-parents children mid-statement; deleting deepest-first keeps the unique
    # index satisfied and leaves unrelated siblings intact.
    english = await repo.create_label("English")
    gaming_top = await repo.create_label("Gaming", None)
    gaming_child = await repo.create_label("Gaming", english)
    leaf = await repo.create_label("FireEmblem", gaming_child)
    await repo.add_favourite("hello", Language.EN, label_id=leaf)

    await repo.delete_label(english)

    labels = {label.name for label in await repo.list_labels()}
    assert "English" not in labels
    assert "FireEmblem" not in labels
    assert gaming_top in {label.id for label in await repo.list_labels()}
    assert [item.headword for item in await repo.list_favourites()] == []
