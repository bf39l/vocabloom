"""Application entry point.

Default wiring is dictionary-only with an empty lexical repository until M1
ingestion lands; ``--demo`` seeds clearly-labelled demo fixtures and a fake
provider so the UI can be exercised without any model or dataset.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from PySide6.QtWidgets import QApplication

from ai_dictionary.bootstrap import build_services
from ai_dictionary.domain.models import ModelLookupDraft, ModelSenseDraft
from ai_dictionary.testing.fakes import DEMO_ENTRIES, FakeLLMProvider, InMemoryLexiconRepository
from ai_dictionary.ui.main_window import MainWindow


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ai-dictionary", description=__doc__)
    parser.add_argument(
        "--demo",
        action="store_true",
        help="use in-memory demo fixtures and a fake provider (no model, no real data)",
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
        # M0 default: no lexical data and no model yet — lookups honestly report
        # not-found until M1 ingestion and the managed inference runtime land.
        services = build_services(lexicon=InMemoryLexiconRepository())

    app = QApplication(list(sys.argv[:1]))
    window = MainWindow(services.coordinator)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
