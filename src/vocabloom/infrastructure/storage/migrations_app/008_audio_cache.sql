-- ADR-0007: persistent pronunciation-audio cache. Deliberately separate from
-- the history table so "Clear history" never removes audio artifacts.
CREATE TABLE IF NOT EXISTS audio_cache (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    headword        TEXT NOT NULL,
    language        TEXT NOT NULL,
    variant         TEXT NOT NULL,
    filename        TEXT NOT NULL,
    source_url      TEXT NOT NULL,
    license_short   TEXT NOT NULL,
    artist          TEXT,
    sha256          TEXT NOT NULL,
    ext             TEXT NOT NULL,
    fetched_at_utc  TEXT NOT NULL,
    UNIQUE (headword, language, variant)
);
