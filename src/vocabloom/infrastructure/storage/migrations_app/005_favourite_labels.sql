-- ADR-0003: user-created nested labels for favourites. parent_id NULL = top
-- level; tree paths (Games/Fire Emblem/…) are computed from the chain at read
-- time, never stored, so renames/re-parents cannot drift. Names unique per
-- parent via an expression index (SQLite treats NULLs as distinct in UNIQUE).
CREATE TABLE IF NOT EXISTS favourite_labels (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 64),
    parent_id  INTEGER REFERENCES favourite_labels(id) ON DELETE SET NULL,
    created_at_utc TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_favourite_label_name_per_parent
    ON favourite_labels (COALESCE(parent_id, -1), name);

-- Nullable: NULL = the unlabelled root bucket ("Favourites").
ALTER TABLE favourites ADD COLUMN label_id INTEGER REFERENCES favourite_labels(id) ON DELETE SET NULL;
