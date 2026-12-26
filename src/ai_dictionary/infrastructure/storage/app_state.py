"""app.sqlite persistence (plan §12): settings, history, favourites, caches.

Separate database from the immutable lexicon pack. Connections are opened per
operation so threads never share one; every write is a short transaction and
no long-running transaction ever touches the UI thread.

§12 storage rules encoded here: only COMPLETED successful results reach
history/caches (callers invoke record/cache methods after validation —
cancelled, invalid, failed or incomplete responses are never stored); history
storage honours the user toggle; no credentials are ever written here.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from ai_dictionary.domain.enums import CacheKind, Language

# Read models live in the domain layer (UI/worker signals carry them without
# the presentation tier importing infrastructure types); re-exported here for
# callers that already import from this module.
from ai_dictionary.domain.models import (
    CachedEvidence,
    FavouriteItem,
    HistoryItem,
    HistoryRecord,
    RewriteHistoryItem,
)
from ai_dictionary.infrastructure.storage.database import (
    MIGRATIONS_APP_PACKAGE,
    apply_migrations,
    connect,
)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class AppStateRepository:
    """Typed access to app.sqlite (settings/history/favourites/caches).

    Structurally satisfies the domain ``HistoryStore``, ``LookupCache`` and
    ``TranslationCache`` protocols. All public methods are async (work runs on
    a worker thread via ``asyncio.to_thread``) so callers never block their
    event loop on SQLite I/O.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        conn = connect(path)  # creates parent directories as needed
        try:
            apply_migrations(conn, package=MIGRATIONS_APP_PACKAGE)
        finally:
            conn.close()

    # -- settings ---------------------------------------------------------------

    async def get_setting(self, key: str, default: str | None = None) -> str | None:
        return await asyncio.to_thread(self._get_setting_sync, key, default)

    def _get_setting_sync(self, key: str, default: str | None) -> str | None:
        conn = connect(self._path)
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return row["value"] if row is not None else default
        finally:
            conn.close()

    async def set_setting(self, key: str, value: str) -> None:
        await asyncio.to_thread(self._set_setting_sync, key, value)

    def _set_setting_sync(self, key: str, value: str) -> None:
        conn = connect(self._path)
        try:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            conn.commit()
        finally:
            conn.close()

    async def history_enabled(self) -> bool:
        """§12: users can disable history storage; enabled by default."""
        return await self.get_setting("history_enabled", "1") == "1"

    # -- history ------------------------------------------------------------------

    async def record_history(self, record: HistoryRecord) -> None:
        """Store one COMPLETED result; no-op when history is disabled (§12)."""
        if not await self.history_enabled():
            return
        await asyncio.to_thread(self._record_history_sync, record)

    def _record_history_sync(self, record: HistoryRecord) -> None:
        conn = connect(self._path)
        try:
            conn.execute(
                """
                INSERT INTO history (query, title, source_language, target_language,
                                     kind, status, result_json, created_at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.query,
                    record.title,
                    str(record.source_language),
                    str(record.target_language),
                    record.kind,
                    str(record.status),
                    record.result_json,
                    _now(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

    async def list_history(self, limit: int = 50) -> tuple[HistoryItem, ...]:
        return await asyncio.to_thread(self._list_history_sync, limit)

    def _list_history_sync(self, limit: int) -> tuple[HistoryItem, ...]:
        conn = connect(self._path)
        try:
            rows = conn.execute(
                "SELECT id, query, title, source_language, target_language, kind,"
                " status, result_json, created_at_utc FROM history"
                " ORDER BY created_at_utc DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return tuple(HistoryItem(**dict(row)) for row in rows)
        finally:
            conn.close()

    async def delete_history_item(self, item_id: int) -> None:
        await asyncio.to_thread(self._delete_history_sync, item_id)

    def _delete_history_sync(self, item_id: int) -> None:
        self._write("DELETE FROM history WHERE id = ?", (item_id,))

    async def clear_history(self, kind: str | None = None) -> None:
        """Clear all history, or only one kind ('lookup'/'translation')."""
        if kind is None:
            await asyncio.to_thread(self._write, "DELETE FROM history", ())
        else:
            await asyncio.to_thread(self._write, "DELETE FROM history WHERE kind = ?", (kind,))

    # -- favourites -----------------------------------------------------------------

    async def add_favourite(
        self,
        headword: str,
        language: Language,
        *,
        source_entry_id: str | None = None,
        note: str | None = None,
    ) -> None:
        await asyncio.to_thread(self._add_favourite_sync, headword, language, source_entry_id, note)

    def _add_favourite_sync(
        self,
        headword: str,
        language: Language,
        source_entry_id: str | None,
        note: str | None,
    ) -> None:
        conn = connect(self._path)
        try:
            # UNIQUE(headword, language): re-adding an existing favourite is a
            # no-op rather than an error or duplicate row.
            conn.execute(
                "INSERT OR IGNORE INTO favourites"
                " (headword, language, source_entry_id, note, created_at_utc)"
                " VALUES (?, ?, ?, ?, ?)",
                (headword, str(language), source_entry_id, note, _now()),
            )
            conn.commit()
        finally:
            conn.close()

    async def remove_favourite(self, headword: str, language: Language) -> None:
        await asyncio.to_thread(
            self._write,
            "DELETE FROM favourites WHERE headword = ? AND language = ?",
            (headword, str(language)),
        )

    async def list_favourites(self) -> tuple[FavouriteItem, ...]:
        return await asyncio.to_thread(self._list_favourites_sync)

    def _list_favourites_sync(self) -> tuple[FavouriteItem, ...]:
        conn = connect(self._path)
        try:
            rows = conn.execute(
                "SELECT id, headword, language, source_entry_id, note, created_at_utc"
                " FROM favourites ORDER BY created_at_utc DESC, id DESC"
            ).fetchall()
            return tuple(FavouriteItem(**dict(row)) for row in rows)
        finally:
            conn.close()

    # -- caches (§12 keys computed by application.cache.compute_cache_key) ----------

    async def get_cached_lookup(self, cache_key: str) -> str | None:
        return await asyncio.to_thread(self._get_cached_sync, "lookup_cache", cache_key)

    async def cache_lookup(self, cache_key: str, result_json: str, kind: CacheKind) -> None:
        await asyncio.to_thread(
            self._put_cached_sync, "lookup_cache", cache_key, result_json, str(kind)
        )

    async def get_cached_translation(self, cache_key: str) -> str | None:
        return await asyncio.to_thread(self._get_cached_sync, "translation_cache", cache_key)

    async def cache_translation(self, cache_key: str, result_json: str) -> None:
        await asyncio.to_thread(
            self._put_cached_sync, "translation_cache", cache_key, result_json, None
        )

    async def get_cached_rewrite(self, cache_key: str) -> str | None:
        return await asyncio.to_thread(self._get_cached_sync, "rewrite_cache", cache_key)

    async def cache_rewrite(self, cache_key: str, result_json: str) -> None:
        await asyncio.to_thread(
            self._put_cached_sync, "rewrite_cache", cache_key, result_json, None
        )

    # -- Rewrite history (plan §11 amendment 2026-12-27) -------------------------

    async def record_rewrite(
        self,
        *,
        original_text: str,
        tone: str,
        rewritten: str,
        note: str | None,
        cached: bool,
    ) -> None:
        """Store one COMPLETED rewrite; no-op when history is disabled (§12)."""
        if not await self.history_enabled():
            return
        await asyncio.to_thread(
            self._record_rewrite_sync, original_text, tone, rewritten, note, cached
        )

    def _record_rewrite_sync(
        self,
        original_text: str,
        tone: str,
        rewritten: str,
        note: str | None,
        cached: bool,
    ) -> None:
        conn = connect(self._path)
        try:
            conn.execute(
                "INSERT INTO rewrite_history"
                " (original_text, tone, rewritten, note, cached, created_at_utc)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    original_text,
                    tone,
                    rewritten,
                    note,
                    int(cached),
                    datetime.now(UTC).isoformat(timespec="seconds"),
                ),
            )
            conn.commit()
        finally:
            conn.close()

    async def list_rewrites(self, limit: int = 50) -> tuple[RewriteHistoryItem, ...]:
        return await asyncio.to_thread(self._list_rewrites_sync, limit)

    def _list_rewrites_sync(self, limit: int) -> tuple[RewriteHistoryItem, ...]:
        conn = connect(self._path)
        try:
            rows = conn.execute(
                "SELECT id, original_text, tone, rewritten, note, cached, created_at_utc"
                " FROM rewrite_history ORDER BY created_at_utc DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return tuple(
                RewriteHistoryItem(
                    id=row["id"],
                    original_text=row["original_text"],
                    tone=row["tone"],
                    rewritten=row["rewritten"],
                    note=row["note"],
                    cached=bool(row["cached"]),
                    created_at_utc=row["created_at_utc"],
                )
                for row in rows
            )
        finally:
            conn.close()

    async def delete_rewrite_item(self, item_id: int) -> None:
        await asyncio.to_thread(self._delete_rewrite_sync, item_id)

    def _delete_rewrite_sync(self, item_id: int) -> None:
        conn = connect(self._path)
        try:
            conn.execute("DELETE FROM rewrite_history WHERE id = ?", (item_id,))
            conn.commit()
        finally:
            conn.close()

    async def clear_rewrites(self) -> None:
        await asyncio.to_thread(self._clear_rewrites_sync)

    def _clear_rewrites_sync(self) -> None:
        conn = connect(self._path)
        try:
            conn.execute("DELETE FROM rewrite_history")
            conn.commit()
        finally:
            conn.close()

    def _get_cached_sync(self, table: str, cache_key: str) -> str | None:
        # ``table`` is always an internal constant from this module, never user
        # input; the key itself is parameterised.
        conn = connect(self._path)
        try:
            row = conn.execute(
                f"SELECT result_json FROM {table} WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            return row["result_json"] if row is not None else None
        finally:
            conn.close()

    def _put_cached_sync(
        self, table: str, cache_key: str, result_json: str, kind: str | None = None
    ) -> None:
        # ``table`` is always an internal constant from this module; values are
        # parameterised.
        conn = connect(self._path)
        try:
            if kind is None:
                conn.execute(
                    f"INSERT OR REPLACE INTO {table}"
                    " (cache_key, result_json, created_at_utc) VALUES (?, ?, ?)",
                    (cache_key, result_json, _now()),
                )
            else:
                conn.execute(
                    f"INSERT OR REPLACE INTO {table}"
                    " (cache_key, result_json, kind, created_at_utc) VALUES (?, ?, ?, ?)",
                    (cache_key, result_json, kind, _now()),
                )
            conn.commit()
        finally:
            conn.close()

    # -- web evidence cache (§8/§12: TTL + source provenance) --------------------------

    async def get_cached_evidence(self, cache_key: str) -> CachedEvidence | None:
        """Return the row when present AND unexpired; expired reads as absent."""
        return await asyncio.to_thread(self._get_cached_evidence_sync, cache_key)

    def _get_cached_evidence_sync(self, cache_key: str) -> CachedEvidence | None:
        conn = connect(self._path)
        try:
            row = conn.execute(
                "SELECT status, evidence_json FROM web_cache"
                " WHERE cache_key = ? AND expires_at_utc > ?",
                (cache_key, _now()),
            ).fetchone()
            if row is None:
                return None
            return CachedEvidence(**dict(row))
        finally:
            conn.close()

    async def put_cached_evidence(
        self,
        cache_key: str,
        *,
        source_id: str,
        term: str,
        language: Language,
        status: Literal["found", "missing"],
        evidence_json: str | None,
        ttl_seconds: float,
    ) -> None:
        await asyncio.to_thread(
            self._put_cached_evidence_sync,
            cache_key,
            source_id,
            term,
            language,
            status,
            evidence_json,
            ttl_seconds,
        )

    def _put_cached_evidence_sync(
        self,
        cache_key: str,
        source_id: str,
        term: str,
        language: Language,
        status: Literal["found", "missing"],
        evidence_json: str | None,
        ttl_seconds: float,
    ) -> None:
        now = datetime.now(UTC)
        expires = (now + timedelta(seconds=ttl_seconds)).isoformat(timespec="seconds")
        conn = connect(self._path)
        try:
            conn.execute(
                "INSERT OR REPLACE INTO web_cache"
                " (cache_key, source_id, term, language, status, evidence_json,"
                "  fetched_at_utc, expires_at_utc)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    cache_key,
                    source_id,
                    term,
                    str(language),
                    status,
                    evidence_json,
                    now.isoformat(timespec="seconds"),
                    expires,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    # -- shared write helper -----------------------------------------------------------

    def _write(self, sql: str, params: tuple[object, ...]) -> None:
        conn = connect(self._path)
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()
