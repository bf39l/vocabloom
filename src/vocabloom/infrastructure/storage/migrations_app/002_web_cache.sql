-- Web evidence cache (plan §8/§12): TTL + source provenance. Negative entries
-- ('missing') use a short TTL rather than permanently suppressing new words.
-- Only data that may be cached/redistributed is stored; attribution fields
-- travel with each EvidenceRecord inside evidence_json.

CREATE TABLE IF NOT EXISTS web_cache (
    cache_key      TEXT PRIMARY KEY,  -- sha256(source_id + language + normalised term)
    source_id      TEXT NOT NULL,
    term           TEXT NOT NULL,
    language       TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('found', 'missing')),
    evidence_json  TEXT,              -- JSON array of EvidenceRecord when found; NULL when missing
    fetched_at_utc TEXT NOT NULL,
    expires_at_utc TEXT NOT NULL      -- ISO-8601 UTC; lexicographic compare is chronological
);

CREATE INDEX IF NOT EXISTS idx_web_cache_expiry ON web_cache (expires_at_utc);
