"""Application entry point.

Default wiring uses the built lexical pack (``data/lexicon.sqlite`` from
``scripts/build_lexicon.py``) plus a managed llama-server sidecar on a UNIX
domain socket when a pinned model/runtime is installed (plan §10 — no TCP port
is bound). ``--no-ai`` forces dictionary-only mode; ``--demo`` seeds
clearly-labelled fixtures with a fake provider for UI exercises without any
model or dataset.
"""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from platformdirs import user_data_dir
from PySide6.QtWidgets import QApplication

from ai_dictionary.application.cache import (
    DOMAIN_SCHEMA_VERSION,
    CacheContext,
)
from ai_dictionary.application.prompts import PROMPT_VERSION
from ai_dictionary.application.retrieval import RetrievalPolicy
from ai_dictionary.bootstrap import build_services
from ai_dictionary.domain.models import ModelLookupDraft, ModelSenseDraft
from ai_dictionary.domain.protocols import LexiconRepository
from ai_dictionary.infrastructure.lexicon.repository import SqliteLexiconRepository
from ai_dictionary.infrastructure.retrieval import WiktionaryFetcher
from ai_dictionary.infrastructure.runtime import (
    ManagedProvider,
    ServerManager,
    default_profile,
)
from ai_dictionary.infrastructure.storage.app_state import AppStateRepository
from ai_dictionary.testing.fakes import DEMO_ENTRIES, FakeLLMProvider, InMemoryLexiconRepository
from ai_dictionary.ui.main_window import MainWindow


def _default_lexicon_path() -> Path | None:
    """Dev-build location: repo-root ``data/lexicon.sqlite`` when running from
    a source checkout. Release packaging (M3) will relocate this via settings.
    """
    candidate = Path(__file__).resolve().parents[2] / "data" / "lexicon.sqlite"
    return candidate if candidate.is_file() else None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ai-dictionary", description=__doc__)
    parser.add_argument(
        "--demo",
        action="store_true",
        help="use in-memory demo fixtures and a fake provider (no model, no real data)",
    )
    parser.add_argument(
        "--lexicon",
        type=Path,
        default=None,
        help="lexical pack SQLite path (default: repo data/lexicon.sqlite when present)",
    )
    parser.add_argument(
        "--no-ai",
        action="store_true",
        help="disable local AI enrichment even when a pinned model is installed",
    )
    args = parser.parse_args(argv)

    manager: ServerManager | None = None
    fetcher: WiktionaryFetcher | None = None
    if args.demo:
        draft = ModelLookupDraft(
            headword=None,
            senses=(ModelSenseDraft(meaning_zh=("（演示数据）",)),),
            examples=(),
        )
        services = build_services(
            lexicon=InMemoryLexiconRepository(DEMO_ENTRIES),
            provider=FakeLLMProvider(drafts=(draft,)),
        )
    else:
        provider = None
        model_fingerprint = "dictionary-only"
        if not args.no_ai:
            # Managed lifecycle (plan §10): the sidecar starts on demand over a
            # UNIX domain socket and unloads when idle. Non-thinking mode is
            # required for lookup tasks with the current primary profile
            # (measured in M0); release manifests (M3) will carry per-profile
            # chat-template settings formally.
            profile = default_profile()
            if profile.installed:
                manager = ServerManager(profile)
                provider = ManagedProvider(
                    manager, chat_template_kwargs=profile.chat_template_kwargs
                )
                model_fingerprint = profile.profile_id
            else:
                print(
                    "warning: no pinned model/runtime installed; AI enrichment "
                    "disabled (dictionary-only mode)",
                    file=sys.stderr,
                )

        lexicon_path = args.lexicon or _default_lexicon_path()
        if lexicon_path is not None and lexicon_path.is_file():
            lexicon: LexiconRepository = SqliteLexiconRepository(lexicon_path)
        else:
            # No pack installed yet: honest empty dictionary until the build
            # (scripts/build_lexicon.py) or release packaging provides one.
            print(
                "warning: no lexical pack found; lookups will report not-found "
                "(run `uv run python -m scripts.build_lexicon`)",
                file=sys.stderr,
            )
            lexicon = InMemoryLexiconRepository()

        # User-state storage (plan §12): history/favourites/caches live in a
        # separate app.sqlite under the platform user-data dir — never inside
        # the immutable lexical pack. Unavailable storage degrades honestly.
        app_state: AppStateRepository | None = None
        try:
            app_state = AppStateRepository(
                Path(user_data_dir("ai-dictionary", "AI Dictionary")) / "app.sqlite"
            )
        except (OSError, sqlite3.Error) as exc:
            print(
                f"warning: user-state storage unavailable ({exc}); history and cache disabled",
                file=sys.stderr,
            )

        cache_context = None
        retrieval_policy: RetrievalPolicy | None = None
        if app_state is not None:
            cache_context = CacheContext(
                model_fingerprint=model_fingerprint,
                prompt_version=PROMPT_VERSION,
                schema_version=DOMAIN_SCHEMA_VERSION,
                # TODO(M3): stamp the real dataset version from the lexical
                # pack / release manifest so rebuilt packs invalidate caches.
                dataset_version="dev-20261225",
            )
            # §8: retrieval is opt-in; seed the policy from persisted consent.
            # Without user-state storage there is no way to persist or cache
            # consent, so online retrieval stays unavailable entirely.
            stored = asyncio.run(app_state.get_setting("retrieval_enabled", "0"))
            retrieval_policy = RetrievalPolicy(enabled=stored == "1")
            fetcher = WiktionaryFetcher()

        services = build_services(
            lexicon=lexicon,
            provider=provider,
            app_state=app_state,
            cache_context=cache_context,
            fetcher=fetcher,
            retrieval_policy=retrieval_policy,
        )

    app = QApplication(list(sys.argv[:1]))

    async def _shutdown_all() -> None:
        """Graceful exit (plan §10): stop the sidecar, close the retrieval client."""
        if manager is not None:
            await manager.shutdown()
        if fetcher is not None:
            await fetcher.close()

    window = MainWindow(
        services,
        on_close=_shutdown_all if (manager is not None or fetcher is not None) else None,
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
