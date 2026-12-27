"""Application paths and settings resolution policy (plan §13, M3).

Centralises where user-writable state lives so the entry point, tests and
future release packaging share one resolver instead of hardcoded dev paths.

Resolution order for pack/model locations: explicit CLI override > platform
user-data directory > development-checkout fallback (source tree only). The
release installer (M4) may add bundle-resource roots; this module is the
single place that policy changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_data_dir

#: Storage identity keys — FROZEN (ADR-0004): they key the platformdirs
#: user-data location; renaming them would orphan existing installs.
APP_NAME: str = "ai-dictionary"
APP_AUTHOR: str = "AI Dictionary"
#: Product name shown to users (ADR-0004).
APP_DISPLAY_NAME: str = "Vocabloom"


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Platform-convention locations for user-writable state."""

    user_data: Path

    @property
    def app_sqlite(self) -> Path:
        return self.user_data / "app.sqlite"

    @property
    def models_dir(self) -> Path:
        return self.user_data / "models"

    @property
    def lexicon_path(self) -> Path:
        return self.user_data / "lexicon.sqlite"


def default_app_paths() -> AppPaths:
    return AppPaths(user_data=Path(user_data_dir(APP_NAME, APP_AUTHOR)))


def _dev_repo_root() -> Path:
    # src/ai_dictionary/application/settings.py → repo root
    return Path(__file__).resolve().parents[3]


def resolve_lexicon_path(
    cli_override: Path | None = None,
    *,
    app_paths: AppPaths | None = None,
    repo_root: Path | None = None,
) -> Path | None:
    """Locate the lexical pack; ``None`` when no pack exists anywhere.

    The CLI override is returned as-is (the caller validates existence and
    degrades honestly); user-data wins over the dev checkout so an installed
    pack is never shadowed by a stale source-tree build.
    """
    if cli_override is not None:
        return cli_override
    paths = app_paths if app_paths is not None else default_app_paths()
    if paths.lexicon_path.is_file():
        return paths.lexicon_path
    dev_candidate = (
        (repo_root if repo_root is not None else _dev_repo_root()) / "data" / "lexicon.sqlite"
    )
    return dev_candidate if dev_candidate.is_file() else None


def resolve_model_file(
    *,
    filename: str,
    profile_id: str,
    app_paths: AppPaths | None = None,
    repo_root: Path | None = None,
) -> Path:
    """Locate a model artifact; fall back to the canonical download target.

    User-data models win (installed/downloaded layout), then the dev-checkout
    ``models/<profile_id>/<filename>`` convention used by the download CLI.
    When neither exists the user-data path is returned so callers have a
    stable repair/download destination.
    """
    paths = app_paths if app_paths is not None else default_app_paths()
    user_candidate = paths.models_dir / filename
    if user_candidate.is_file():
        return user_candidate
    dev_candidate = (
        (repo_root if repo_root is not None else _dev_repo_root())
        / "models"
        / profile_id
        / filename
    )
    if dev_candidate.is_file():
        return dev_candidate
    return user_candidate
