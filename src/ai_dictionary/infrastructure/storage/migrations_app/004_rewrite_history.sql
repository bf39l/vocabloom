-- Persistent rewrite history (plan §11 amendment 2026-12-27; user decision
-- revising the V1 no-history note). Dedicated table: the shared `history`
-- table's kind CHECK constraint would require a user-data rebuild to extend.
CREATE TABLE IF NOT EXISTS rewrite_history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    original_text   TEXT NOT NULL,
    tone            TEXT NOT NULL,
    rewritten       TEXT NOT NULL,
    note            TEXT,
    cached          INTEGER NOT NULL DEFAULT 0,
    created_at_utc  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rewrite_history_created ON rewrite_history (created_at_utc DESC, id DESC);
