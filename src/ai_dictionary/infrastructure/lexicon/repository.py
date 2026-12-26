"""SQLite-backed :class:`LexiconRepository` over the built lexical pack.

Read-only access patterns (plan §12): a fresh read-only connection per query
keeps threads isolated without locks; lookups run off the event loop via
``asyncio.to_thread`` so the UI never blocks on SQLite.

Lookup order follows plan §7: exact case-preserving headword match first,
then the folded key and registered variants (traditional/simplified pairs,
casefolded English forms).
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

from ai_dictionary.domain.enums import Language
from ai_dictionary.domain.models import LexicalEntry
from ai_dictionary.infrastructure.lexicon.normalization import fold_key
from ai_dictionary.infrastructure.storage.database import connect


def read_pack_metadata(pack_path: Path) -> dict[str, str]:
    """Read all pack_metadata rows (M3 provenance stamping); {} when absent.

    Tolerates pre-M3 packs (no table), unreadable files and missing paths —
    callers decide how to degrade; release packaging treats a missing
    dataset_version as a hard gate failure (§14).
    """
    if not pack_path.is_file():
        return {}
    try:
        conn = connect(pack_path, read_only=True)
    except sqlite3.Error:
        return {}
    try:
        rows = conn.execute("SELECT key, value FROM pack_metadata").fetchall()
    except sqlite3.OperationalError:  # pre-M3 pack without the metadata table
        return {}
    finally:
        conn.close()
    return {str(row["key"]): str(row["value"]) for row in rows}


def read_dataset_version(pack_path: Path) -> str | None:
    """Read the stamped dataset version from a built lexical pack (M3).

    Returns ``None`` for packs built before M3 stamping (no pack_metadata
    table), an unreadable file, or no file at all — callers fall back to an
    honest placeholder rather than guessing provenance.
    """
    if not pack_path.is_file():
        return None
    try:
        conn = connect(pack_path, read_only=True)
    except sqlite3.Error:
        return None
    try:
        row = conn.execute(
            "SELECT value FROM pack_metadata WHERE key = 'dataset_version'"
        ).fetchone()
        return str(row["value"]) if row is not None else None
    except sqlite3.OperationalError:  # pre-M3 pack without the metadata table
        return None
    finally:
        conn.close()


_ENTRY_COLUMNS = """e.entry_id, e.headword, e.language, e.source_id, e.part_of_speech,
       e.definition_en, e.meaning_zh, e.ipa, e.pinyin"""

# Split indexed queries replacing the former single OR/EXISTS statement: that
# shape made SQLite full-scan every entry (measured 215 ms/query on the
# 896k-entry pack; EXPLAIN QUERY PLAN showed "SCAN e"). Each branch below uses
# an index and stays sub-millisecond. Variants are stored FOLDED (schema v1),
# so the variant branch matches the folded query key.
_EXACT_SQL = f"SELECT {_ENTRY_COLUMNS} FROM entries AS e WHERE e.language = ? AND e.headword = ?"
_FOLD_SQL = (
    f"SELECT {_ENTRY_COLUMNS} FROM entries AS e WHERE e.language = ? AND e.headword_fold = ?"
)
_VARIANT_SQL = (
    f"SELECT {_ENTRY_COLUMNS} FROM entries AS e"
    " JOIN headword_variants AS v ON v.entry_id = e.entry_id"
    " WHERE v.language = ? AND v.variant = ? AND e.language = v.language"
)

#: Traditional-character input resolves through simplified storage: the pack
#: stores every Chinese entry under zh-Hans (measured 2026-12-26 on the pinned
#: pack: zero zh-Hant headwords; all 78,169 variants are T/S pairs), and
#: CC-CEDICT treats traditional/simplified as equivalent headword forms. The
#: coordinator's query-preserves-input convention keeps the user's form visible.
_FALLBACK_LANGUAGES: dict[Language, tuple[Language, ...]] = {
    Language.ZH_HANT: (Language.ZH_HANT, Language.ZH_HANS),
}

_LEMMA_SQL = """
SELECT i.lemma FROM inflections AS i
 WHERE i.language = ? AND i.inflected_form = ?
 ORDER BY i.lemma LIMIT 1
"""


def _row_to_entry(row: sqlite3.Row) -> LexicalEntry:
    meaning_raw = row["meaning_zh"] or ""
    senses = tuple(part for part in meaning_raw.split("\n") if part.strip())
    return LexicalEntry(
        entry_id=row["entry_id"],
        headword=row["headword"],
        language=Language(row["language"]),
        source_id=row["source_id"],
        part_of_speech=row["part_of_speech"],
        definition_en=row["definition_en"],
        meaning_zh=senses,
        ipa=row["ipa"],
        pinyin=row["pinyin"],
    )


class SqliteLexiconRepository:
    """Production repository over a versioned lexical pack database."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    async def lookup_exact(self, term: str, language: Language) -> tuple[LexicalEntry, ...]:
        return await asyncio.to_thread(self._query_lookup, term, language)

    async def lookup_lemma_for(self, form: str, language: Language) -> str | None:
        """Return the lemma for an inflected English form when known (plan §7)."""
        return await asyncio.to_thread(self._query_lemma, form, language)

    # -- synchronous query internals (run in worker threads) ------------------

    def _query_lookup(self, term: str, language: Language) -> tuple[LexicalEntry, ...]:
        folded = fold_key(term)
        conn = connect(self._db_path, read_only=True)
        try:
            merged: dict[str, sqlite3.Row] = {}
            for lang in _FALLBACK_LANGUAGES.get(language, (language,)):
                for sql, params in (
                    (_EXACT_SQL, (lang.value, term)),
                    (_FOLD_SQL, (lang.value, folded)),
                    (_VARIANT_SQL, (lang.value, folded)),
                ):
                    for row in conn.execute(sql, params):
                        # entry_id is TEXT ("<source>:<line>"); dedup keeps the
                        # first occurrence, ordering matches the old ORDER BY.
                        merged.setdefault(str(row["entry_id"]), row)
            rows = sorted(merged.values(), key=lambda r: (str(r["source_id"]), str(r["entry_id"])))
        finally:
            conn.close()
        return tuple(_row_to_entry(row) for row in rows)

    def _query_lemma(self, form: str, language: Language) -> str | None:
        conn = connect(self._db_path, read_only=True)
        try:
            row = conn.execute(_LEMMA_SQL, (language.value, fold_key(form))).fetchone()
        finally:
            conn.close()
        return str(row["lemma"]) if row is not None else None
