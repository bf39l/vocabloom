"""Application entry point.

Default wiring uses the built lexical pack (``data/lexicon.sqlite`` from
``scripts/build_lexicon.py``) in dictionary-only mode; ``--server-url`` adds
local AI enrichment against a running llama-server, and ``--demo`` seeds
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
from ai_dictionary.infrastructure.inference.provider import LlamaServerProvider
from ai_dictionary.infrastructure.lexicon.repository import SqliteLexiconRepository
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
        "--server-url",
        default=None,
        metavar="URL",
        help="running llama-server base URL for AI enrichment, e.g. http://127.0.0.1:8080",
    )
    args = parser.parse_args(argv)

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
        if args.server_url is not None:
            # Manual wiring for M1 verification; the managed lifecycle and
            # per-profile chat-template settings arrive with the M3 model
            # manifest (plan §10). The current primary profile (qwen3.5-4b)
            # requires non-thinking mode for lookup tasks (measured in M0).
            provider = LlamaServerProvider(
                base_url=args.server_url, chat_template_kwargs={"enable_thinking": False}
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
    window = MainWindow(services.coordinator)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
