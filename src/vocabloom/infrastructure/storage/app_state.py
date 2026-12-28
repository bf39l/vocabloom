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
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from vocabloom.domain.enums import CacheKind, Language

# Read models live in the domain layer (UI/worker signals carry them without
# the presentation tier importing infrastructure types); re-exported here for
# callers that already import from this module.
from vocabloom.domain.errors import InvalidQueryError
from vocabloom.domain.models import (
    AudioClip,
    CachedEvidence,
    FavouriteItem,
    FavouriteLabel,
    HistoryItem,
    HistoryRecord,
    RewriteHistoryItem,
)
from vocabloom.infrastructure.storage.database import (
    MIGRATIONS_APP_PACKAGE,
    apply_migrations,
    connect,
)

#: ADR-0003: history is an expendable activity log — cap per kind.
HISTORY_CAP_PER_KIND = 200


def _like_pattern(needle: str) -> str:
    """Escape LIKE wildcards so user search text stays literal (ADR-0003)."""
    escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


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
            # ADR-0003: history is an expendable activity log — cap each kind
            # at the newest HISTORY_CAP_PER_KIND rows so panels stay bounded.
            conn.execute(
                "DELETE FROM history WHERE kind = ? AND id NOT IN"
                " (SELECT id FROM history WHERE kind = ? ORDER BY id DESC LIMIT ?)",
                (record.kind, record.kind, HISTORY_CAP_PER_KIND),
            )
            conn.commit()
        finally:
            conn.close()

    async def list_history(
        self,
        limit: int = 50,
        *,
        kind: Literal["lookup", "translation"] | None = None,
        query_contains: str = "",
    ) -> tuple[HistoryItem, ...]:
        return await asyncio.to_thread(self._list_history_sync, limit, kind, query_contains)

    def _list_history_sync(
        self,
        limit: int,
        kind: Literal["lookup", "translation"] | None,
        query_contains: str,
    ) -> tuple[HistoryItem, ...]:
        conn = connect(self._path)
        try:
            sql = (
                "SELECT id, query, title, source_language, target_language, kind,"
                " status, result_json, created_at_utc FROM history"
            )
            params: list[object] = []
            clauses: list[str] = []
            if kind is not None:
                clauses.append("kind = ?")
                params.append(kind)
            needle = query_contains.strip()
            if needle:
                # Substring filter with user wildcards escaped (ADR-0003 search).
                clauses.append(r"(query LIKE ? ESCAPE '\' OR title LIKE ? ESCAPE '\')")
                pattern = _like_pattern(needle)
                params.extend([pattern, pattern])
            if clauses:
                sql += " WHERE " + " AND ".join(clauses)
            sql += " ORDER BY created_at_utc DESC, id DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(sql, tuple(params)).fetchall()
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
        label_id: int | None = None,
        result_json: str | None = None,
    ) -> None:
        await asyncio.to_thread(
            self._add_favourite_sync,
            headword,
            language,
            source_entry_id,
            note,
            label_id,
            result_json,
        )

    def _add_favourite_sync(
        self,
        headword: str,
        language: Language,
        source_entry_id: str | None,
        note: str | None,
        label_id: int | None,
        result_json: str | None,
    ) -> None:
        conn = connect(self._path)
        try:
            # UNIQUE(headword, language): re-adding an existing favourite is a
            # no-op rather than an error or duplicate row; moving between labels
            # goes through set_favourite_label (ADR-0003).
            conn.execute(
                "INSERT OR IGNORE INTO favourites"
                " (headword, language, source_entry_id, note, label_id,"
                " created_at_utc, result_json)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    headword,
                    str(language),
                    source_entry_id,
                    note,
                    label_id,
                    _now(),
                    result_json,
                ),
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
                "SELECT id, headword, language, source_entry_id, note, label_id,"
                " created_at_utc, result_json FROM favourites"
                " ORDER BY created_at_utc DESC, id DESC"
            ).fetchall()
            return tuple(FavouriteItem(**dict(row)) for row in rows)
        finally:
            conn.close()

    # -- pronunciation audio cache (ADR-0007) ---------------------------------------

    async def get_audio_clip(
        self, headword: str, language: Language, variant: str
    ) -> AudioClip | None:
        return await asyncio.to_thread(self._get_audio_clip_sync, headword, language, variant)

    def _get_audio_clip_sync(
        self, headword: str, language: Language, variant: str
    ) -> AudioClip | None:
        conn = connect(self._path)
        try:
            row = conn.execute(
                "SELECT variant, filename, source_url, license_short, artist,"
                " ext FROM audio_cache"
                " WHERE headword = ? AND language = ? AND variant = ?",
                (headword, str(language), variant),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return AudioClip(
            variant=str(row["variant"]),
            filename=str(row["filename"]),
            url=str(row["source_url"]),
            license_short=str(row["license_short"]),
            artist=row["artist"],
            # local_path stays runtime-only: the coordinator derives it from the
            # audio dir + stored ext, so the DB never holds machine-specific paths.
            local_path=None,
        )

    async def list_audio_variants(self, headword: str, language: Language) -> tuple[str, ...]:
        return await asyncio.to_thread(self._list_audio_variants_sync, headword, language)

    def _list_audio_variants_sync(self, headword: str, language: Language) -> tuple[str, ...]:
        conn = connect(self._path)
        try:
            rows = conn.execute(
                "SELECT variant FROM audio_cache WHERE headword = ? AND language = ?",
                (headword, str(language)),
            ).fetchall()
        finally:
            conn.close()
        return tuple(str(row["variant"]) for row in rows)

    async def save_audio_clip(
        self,
        clip: AudioClip,
        *,
        headword: str,
        language: Language,
        sha256: str,
        ext: str,
    ) -> None:
        await asyncio.to_thread(self._save_audio_clip_sync, clip, headword, language, sha256, ext)

    def _save_audio_clip_sync(
        self,
        clip: AudioClip,
        headword: str,
        language: Language,
        sha256: str,
        ext: str,
    ) -> None:
        conn = connect(self._path)
        try:
            conn.execute(
                "INSERT OR REPLACE INTO audio_cache"
                " (headword, language, variant, filename, source_url,"
                " license_short, artist, sha256, ext, fetched_at_utc)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    headword,
                    str(language),
                    clip.variant,
                    clip.filename,
                    clip.url,
                    clip.license_short,
                    clip.artist,
                    sha256,
                    ext,
                    _now(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

    async def set_favourite_label(self, favourite_id: int, label_id: int | None) -> None:
        """Move one favourite to a label node (None = unlabelled root)."""
        await asyncio.to_thread(
            self._write,
            "UPDATE favourites SET label_id = ? WHERE id = ?",
            (label_id, favourite_id),
        )

    # -- favourite labels (ADR-0003) -------------------------------------------------

    async def create_label(self, name: str, parent_id: int | None = None) -> int:
        return await asyncio.to_thread(self._create_label_sync, name, parent_id)

    def _create_label_sync(self, name: str, parent_id: int | None) -> int:
        clean = self._validated_label_name(name)
        conn = connect(self._path)
        try:
            if parent_id is not None and not self._label_exists(conn, parent_id):
                raise InvalidQueryError(f"parent label {parent_id} does not exist")
            duplicate = conn.execute(
                "SELECT id FROM favourite_labels WHERE COALESCE(parent_id, -1) = ? AND name = ?",
                (-1 if parent_id is None else parent_id, clean),
            ).fetchone()
            if duplicate is not None:
                raise InvalidQueryError(f"label {clean!r} already exists at this level")
            try:
                cursor = conn.execute(
                    "INSERT INTO favourite_labels (name, parent_id, created_at_utc)"
                    " VALUES (?, ?, ?)",
                    (clean, parent_id, _now()),
                )
            except sqlite3.IntegrityError as exc:
                # Check-then-insert is not atomic across processes; surface the
                # index violation as an honest domain error instead of a crash.
                raise InvalidQueryError(f"label {clean!r} already exists at this level") from exc
            conn.commit()
            return int(cursor.lastrowid or 0)
        finally:
            conn.close()

    async def list_labels(self) -> tuple[FavouriteLabel, ...]:
        return await asyncio.to_thread(self._list_labels_sync)

    def _list_labels_sync(self) -> tuple[FavouriteLabel, ...]:
        conn = connect(self._path)
        try:
            rows = conn.execute(
                "SELECT id, name, parent_id FROM favourite_labels ORDER BY name"
            ).fetchall()
            return tuple(FavouriteLabel(**dict(row)) for row in rows)
        finally:
            conn.close()

    async def rename_label(self, label_id: int, name: str) -> None:
        await asyncio.to_thread(self._rename_label_sync, label_id, name)

    def _rename_label_sync(self, label_id: int, name: str) -> None:
        clean = self._validated_label_name(name)
        conn = connect(self._path)
        try:
            row = conn.execute(
                "SELECT parent_id FROM favourite_labels WHERE id = ?", (label_id,)
            ).fetchone()
            if row is None:
                raise InvalidQueryError(f"label {label_id} does not exist")
            duplicate = conn.execute(
                "SELECT id FROM favourite_labels"
                " WHERE COALESCE(parent_id, -1) = ? AND name = ? AND id != ?",
                (-1 if row["parent_id"] is None else row["parent_id"], clean, label_id),
            ).fetchone()
            if duplicate is not None:
                raise InvalidQueryError(f"label {clean!r} already exists at this level")
            try:
                conn.execute("UPDATE favourite_labels SET name = ? WHERE id = ?", (clean, label_id))
            except sqlite3.IntegrityError as exc:
                raise InvalidQueryError(f"label {clean!r} already exists at this level") from exc
            conn.commit()
        finally:
            conn.close()

    async def delete_label(self, label_id: int) -> None:
        """Delete a label and its whole subtree with their bookmarks.

        User decision 2026-12-28 supersedes the ADR-0003 re-parenting design:
        removal is destructive for the subtree, so the UI confirms first when
        anything lives under it. One transaction; no FK cascade pragmas relied on.
        """
        await asyncio.to_thread(self._delete_label_sync, label_id)

    def _delete_label_sync(self, label_id: int) -> None:
        conn = connect(self._path)
        try:
            row = conn.execute(
                "SELECT parent_id FROM favourite_labels WHERE id = ?", (label_id,)
            ).fetchone()
            if row is None:
                return  # idempotent no-op
            # User decision 2026-12-28 (supersedes ADR-0003 re-parenting):
            # removing a label removes the items under it; the UI warns first
            # when non-empty. Subtree deletion also makes name-collision UNIQUE
            # violations on re-parent impossible by construction. One txn.
            conn.execute(
                """
                WITH RECURSIVE subtree(id) AS (
                    SELECT ?
                    UNION ALL
                    SELECT fl.id FROM favourite_labels fl JOIN subtree s ON fl.parent_id = s.id
                )
                DELETE FROM favourites WHERE label_id IN (SELECT id FROM subtree)
                """,
                (label_id,),
            )
            # Delete labels deepest-first. With foreign_keys=ON the self-referencing
            # parent_id FK fires ON DELETE SET NULL mid-statement: deleting a parent
            # while children still exist re-parents them to NULL, and a child named
            # like an existing top-level label then violates the unique index (user
            # report 2026-12-28: their DB had top-level 'Gaming' AND English>Gaming).
            subtree_rows = conn.execute(
                """
                WITH RECURSIVE subtree(id, parent_id) AS (
                    SELECT id, parent_id FROM favourite_labels WHERE id = ?
                    UNION ALL
                    SELECT fl.id, fl.parent_id FROM favourite_labels fl
                    JOIN subtree s ON fl.parent_id = s.id
                )
                SELECT id, parent_id FROM subtree
                """,
                (label_id,),
            ).fetchall()
            members = {int(row["id"]) for row in subtree_rows}
            depth: dict[int, int] = {}

            def _depth(node: int) -> int:
                if node in depth:
                    return depth[node]
                raw_parent = next(
                    (r["parent_id"] for r in subtree_rows if int(r["id"]) == node), None
                )
                parent = None if raw_parent is None else int(raw_parent)
                value = 0 if parent is None or parent not in members else _depth(parent) + 1
                depth[node] = value
                return value

            for row in subtree_rows:
                _depth(int(row["id"]))
            by_level: dict[int, list[int]] = {}
            for node in members:
                by_level.setdefault(depth[node], []).append(node)
            for level in sorted(by_level, reverse=True):
                placeholders = ",".join("?" * len(by_level[level]))
                conn.execute(
                    f"DELETE FROM favourite_labels WHERE id IN ({placeholders})",
                    tuple(by_level[level]),
                )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _validated_label_name(name: str) -> str:
        clean = name.strip()
        if not 1 <= len(clean) <= 64:
            raise InvalidQueryError("label name must be 1-64 characters")
        return clean

    @staticmethod
    def _label_exists(conn: sqlite3.Connection, label_id: int) -> bool:
        return (
            conn.execute("SELECT 1 FROM favourite_labels WHERE id = ?", (label_id,)).fetchone()
            is not None
        )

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
