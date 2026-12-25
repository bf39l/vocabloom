"""SQLite connection helpers and explicit versioned migrations (plan §3, §12).

Rules encoded here:

- Migrations are plain SQL files named ``NNN_name.sql`` shipped inside the
  package; they apply in version order exactly once, tracked in
  ``schema_version``. No implicit schema changes anywhere else.
- Parameterised SQL only; connections are opened per operation for read-only
  access so threads never share a connection (plan §12).
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path

#: Lexicon pack migrations (immutable vocabulary records — plan §12).
MIGRATIONS_PACKAGE = "ai_dictionary.infrastructure.storage.migrations"
#: app.sqlite migrations (settings/history/favourites/caches — plan §12).
#: Kept in a separate package so app-state tables never leak into the
#: immutable lexicon pack, and each database has its own version lineage.
MIGRATIONS_APP_PACKAGE = "ai_dictionary.infrastructure.storage.migrations_app"
_MIGRATION_FILENAME = re.compile(r"^(\d{3})_.+\.sql$")


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    sql: str


def load_migrations(package: str = MIGRATIONS_PACKAGE) -> tuple[Migration, ...]:
    """Load packaged migrations sorted by version; fail loudly on bad names."""
    pkg = files(package)
    migrations: list[Migration] = []
    for item in pkg.iterdir():
        match = _MIGRATION_FILENAME.match(item.name)
        if match is None:
            raise ValueError(f"unexpected migration file name: {item.name}")
        sql = item.read_text(encoding="utf-8")
        migrations.append(Migration(version=int(match.group(1)), name=item.name, sql=sql))
    migrations.sort(key=lambda m: m.version)
    versions = [m.version for m in migrations]
    if len(set(versions)) != len(versions):
        raise ValueError(f"duplicate migration versions: {versions}")
    return tuple(migrations)


def connect(path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    """Open a connection with sane defaults; read-only mode for pack access."""
    if read_only:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def current_version(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM schema_version").fetchone()
    except sqlite3.OperationalError:
        return 0  # schema_version does not exist yet
    version: int = row["v"] if row is not None else 0
    return version


def apply_migrations(conn: sqlite3.Connection, *, package: str = MIGRATIONS_PACKAGE) -> int:
    """Apply pending migrations in order; returns the new schema version.

    Each migration runs as its own script followed by a version-row insert.
    A failure mid-migration leaves the database inconsistent — acceptable for
    builds (the pack is rebuilt from scratch) but never run this against user
    data without a backup strategy. The app-state package is idempotent and
    safe for user databases (CREATE TABLE IF NOT EXISTS throughout).
    """
    applied = current_version(conn)
    for migration in load_migrations(package):
        if migration.version <= applied:
            continue
        conn.executescript(migration.sql)
        conn.execute(
            "INSERT INTO schema_version (version, applied_at_utc) VALUES (?, ?)",
            (migration.version, datetime.now(UTC).isoformat(timespec="seconds")),
        )
        conn.commit()
        applied = migration.version
    return applied
