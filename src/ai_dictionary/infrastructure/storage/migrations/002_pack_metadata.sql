-- Pack provenance metadata (M3): dataset version + source checksums stamped
-- by scripts/build_lexicon.py so a rebuilt pack invalidates caches (§12) and
-- the release manifest can prove what a pack contains. Readers must tolerate
-- the table's absence in packs built before M3 (honest "unstamped" fallback).
CREATE TABLE IF NOT EXISTS pack_metadata (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
