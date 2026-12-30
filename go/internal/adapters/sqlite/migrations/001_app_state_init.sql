-- app.sqlite initial schema (plan §12): settings, history, favourites, caches.
-- Separate database from the immutable lexicon pack; per-operation connections;
-- parameterised SQL only. Idempotent so it is safe against user databases.

CREATE TABLE IF NOT EXISTS schema_version (
    version       INTEGER PRIMARY KEY,
    applied_at_utc TEXT   NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Completed lookups/translations only (§12: never store cancelled, invalid,
-- failed or incomplete responses). result_json round-trips the typed result.
CREATE TABLE IF NOT EXISTS history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    query           TEXT NOT NULL,
    title           TEXT NOT NULL,  -- headword for lookups; source text for translations
    source_language TEXT NOT NULL,
    target_language TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN ('lookup', 'translation')),
    status          TEXT NOT NULL,
    result_json     TEXT NOT NULL,
    created_at_utc  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_created ON history (created_at_utc DESC, id DESC);

-- Favourites reference a headword; source_entry_id is advisory (re-lookup by
-- headword survives lexical pack updates).
CREATE TABLE IF NOT EXISTS favourites (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    headword        TEXT NOT NULL,
    language        TEXT NOT NULL,
    source_entry_id TEXT,
    note            TEXT,
    created_at_utc  TEXT NOT NULL,
    UNIQUE (headword, language)
);

-- Offline lookup cache. kind distinguishes §12 result classes:
-- 'offline' (lexical pack), 'grounded' (M2 web retrieval), 'ai_only'.
-- Key = sha256 over the full §12 component set (see application/cache.py);
-- a model/prompt/dataset version bump changes every key → natural invalidation.
CREATE TABLE IF NOT EXISTS lookup_cache (
    cache_key     TEXT PRIMARY KEY,
    result_json   TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('offline', 'grounded', 'ai_only')),
    created_at_utc TEXT NOT NULL
);

-- Offline translation cache. Translations are always AI-generated in M1;
-- the same §12 key scheme applies (task='translate').
CREATE TABLE IF NOT EXISTS translation_cache (
    cache_key      TEXT PRIMARY KEY,
    result_json    TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);
