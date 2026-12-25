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
import sys
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtWidgets import QApplication

from ai_dictionary.bootstrap import build_services
from ai_dictionary.domain.models import ModelLookupDraft, ModelSenseDraft
from ai_dictionary.domain.protocols import LexiconRepository
from ai_dictionary.infrastructure.lexicon.repository import SqliteLexiconRepository
from ai_dictionary.infrastructure.runtime import (
    ManagedProvider,
    ServerManager,
    default_profile,
)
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
        services = build_services(lexicon=lexicon, provider=provider)

    app = QApplication(list(sys.argv[:1]))
    window = MainWindow(
        services.coordinator, on_close=manager.shutdown if manager is not None else None
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
