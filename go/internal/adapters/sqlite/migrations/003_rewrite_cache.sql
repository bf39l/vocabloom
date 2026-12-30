-- Rewrite-result cache (plan §11 amendment 2026-12-26; §12 task key "rewrite:<tone>").
CREATE TABLE IF NOT EXISTS rewrite_cache (
    cache_key      TEXT PRIMARY KEY,
    result_json    TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);
