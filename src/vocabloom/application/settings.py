"""Application paths and settings resolution policy (plan §13, M3).

Centralises where user-writable state lives so the entry point, tests and
future release packaging share one resolver instead of hardcoded dev paths.

Resolution order for pack/model locations: explicit CLI override > platform
user-data directory > development-checkout fallback (source tree only). The
release installer (M4) may add bundle-resource roots; this module is the
single place that policy changes.
"""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_data_dir

#: Storage identity keys (ADR-0004 amendment 2, 2026-12-27): renamed with the
#: product; pre-rename installs are migrated once by _migrate_legacy_user_data.
APP_NAME: str = "vocabloom"
APP_AUTHOR: str = "Vocabloom"
#: Pre-rename storage keys — migration source only, never written again.
_LEGACY_APP_NAME = "ai-dictionary"
_LEGACY_APP_AUTHOR = "AI Dictionary"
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
    def audio_dir(self) -> Path:
        """Persistent pronunciation-audio store (ADR-0007)."""
        return self.user_data / "audio"

    @property
    def lexicon_path(self) -> Path:
        return self.user_data / "lexicon.sqlite"


def _migrate_legacy_user_data() -> None:
    """One-time move of pre-rename user data (ADR-0004 amendment 2).

    Only runs when the new location is absent and a legacy one exists; any
    failure is swallowed — startup must never die over a migration.
    """
    try:
        old_root = Path(user_data_dir(_LEGACY_APP_NAME, _LEGACY_APP_AUTHOR))
        new_root = Path(user_data_dir(APP_NAME, APP_AUTHOR))
    except Exception:  # pragma: no cover - platformdirs is total in practice
        return
    if not old_root.exists() or new_root.exists():
        return
    try:
        new_root.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old_root), str(new_root))
    except OSError:
        pass


def default_app_paths() -> AppPaths:
    _migrate_legacy_user_data()
    return AppPaths(user_data=Path(user_data_dir(APP_NAME, APP_AUTHOR)))


def _dev_repo_root() -> Path:
    # src/vocabloom/application/settings.py → repo root
    return Path(__file__).resolve().parents[3]


def _frozen_bundle_root() -> Path | None:
    """Root of a PyInstaller bundle (onedir ``_internal``), or None in dev.

    Installers ship the lexical pack inside the frozen tree; without this the
    dev-checkout heuristic below is meaningless once packaged.
    """
    if not getattr(sys, "frozen", False):
        return None
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else None


def resolve_lexicon_path(
    cli_override: Path | None = None,
    *,
    app_paths: AppPaths | None = None,
    repo_root: Path | None = None,
) -> Path | None:
    """Locate the lexical pack; ``None`` when no pack exists anywhere.

    The CLI override is returned as-is (the caller validates existence and
    degrades honestly); user-data wins over both bundled and dev-checkout packs
    so an installed pack is never shadowed by a stale source-tree build. A
    frozen bundle's embedded pack sits between the two: it ships with the
    installer, while user-data remains the place for replacements.
    """
    if cli_override is not None:
        return cli_override
    paths = app_paths if app_paths is not None else default_app_paths()
    if paths.lexicon_path.is_file():
        return paths.lexicon_path
    frozen_root = _frozen_bundle_root()
    if frozen_root is not None:
        bundled = frozen_root / "data" / "lexicon.sqlite"
        if bundled.is_file():
            return bundled
    dev_candidate = (
        (repo_root if repo_root is not None else _dev_repo_root()) / "data" / "lexicon.sqlite"
    )
    return dev_candidate if dev_candidate.is_file() else None


def _runtime_exe_name() -> str:
    return "llama-server.exe" if sys.platform == "win32" else "llama-server"


def resolve_runtime_binary(*, repo_root: Path | None = None) -> Path | None:
    """Locate the pinned llama.cpp sidecar binary; ``None`` when absent.

    Frozen builds look inside the bundle first (the installer embeds the runtime
    under ``tools/llama-b13698/`` via the PyInstaller spec), then beside the
    executable for layouts that ship it next to the app. Dev checkouts use the
    repo ``tools/`` convention. Callers degrade honestly on ``None`` — never
    invent a path.
    """
    rel = ("tools", "llama-b13698", _runtime_exe_name())
    candidates: list[Path] = []
    frozen_root = _frozen_bundle_root()
    if frozen_root is not None:
        candidates.append(frozen_root.joinpath(*rel))
        exe_dir = Path(sys.executable).resolve().parent
        for base in (exe_dir, exe_dir.parent / "Resources", exe_dir.parent):
            candidates.append(base.joinpath(*rel))
    else:
        root = repo_root if repo_root is not None else _dev_repo_root()
        candidates.append(root.joinpath(*rel))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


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
