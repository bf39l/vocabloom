-- ADR-0005: background usage-example enrichment caches under kind 'examples'.
-- SQLite cannot ALTER a CHECK constraint in place, so the table is rebuilt with
-- the extended allow-list while preserving every existing row.
CREATE TABLE lookup_cache_rebuild (
    cache_key     TEXT PRIMARY KEY,
    result_json   TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('offline', 'grounded', 'ai_only', 'examples')),
    created_at_utc TEXT NOT NULL
);

INSERT INTO lookup_cache_rebuild (cache_key, result_json, kind, created_at_utc)
SELECT cache_key, result_json, kind, created_at_utc FROM lookup_cache;

DROP TABLE lookup_cache;
ALTER TABLE lookup_cache_rebuild RENAME TO lookup_cache;
