"""Minimal M0 main window: search field, direction selector and result view (plan §11).

The full dictionary/translate/history/settings views land in M1; this window
proves the worker bridge, cancellation and stale-result handling end to end.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import cast

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ai_dictionary.application.lookup import LookupCoordinator
from ai_dictionary.domain.enums import Language
from ai_dictionary.domain.models import LookupResult
from ai_dictionary.ui.workers import LookupRequest, LookupWorker


def format_lookup_result(result: LookupResult) -> str:
    """Render a typed result as plain text; retrieved content stays escaped/plain."""
    lines: list[str] = [f"{result.headword}  [{result.status}]"]

    if result.ipa:
        lines.append(f"IPA: {result.ipa}")
    if result.pinyin:
        lines.append(f"Pinyin: {result.pinyin}")

    for index, sense in enumerate(result.senses, start=1):
        parts: list[str] = []
        if sense.part_of_speech:
            parts.append(sense.part_of_speech)
        if sense.definition_en:
            parts.append(sense.definition_en)
        if sense.meaning_zh:
            parts.append("；".join(sense.meaning_zh))
        lines.append(f"{index}. " + " — ".join(parts))

    for example in result.examples:
        marker = " (AI)" if example.generated else ""
        lines.append(f"例{marker}: {example.english} → {example.chinese}")

    if result.caveat:
        lines.append(f"Note: {result.caveat}")
    return "\n".join(lines)


class MainWindow(QMainWindow):
    """Application window wired to the lookup coordinator through a worker."""

    def __init__(
        self,
        coordinator: LookupCoordinator,
        *,
        on_close: Callable[[], Awaitable[None]] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("AI Dictionary")
        self.resize(560, 460)

        # ``on_close`` runs on the worker loop at shutdown (managed runtime
        # graceful exit — plan §10); it never blocks application teardown.
        self._worker = LookupWorker(coordinator, on_close=on_close)
        self._next_request_id = 0
        self._current_request_id = -1

        self._search_edit = QLineEdit(self)
        self._search_edit.setPlaceholderText("Look up a word…")
        self._direction_box = QComboBox(self)
        self._direction_box.addItem("EN → 中文", (Language.EN, Language.ZH_HANS))
        self._direction_box.addItem("中文 → EN", (Language.ZH_HANS, Language.EN))
        self._search_button = QPushButton("Search", self)

        top_row = QHBoxLayout()
        top_row.addWidget(self._search_edit)
        top_row.addWidget(self._direction_box)
        top_row.addWidget(self._search_button)

        self._result_view = QTextEdit(self)
        self._result_view.setReadOnly(True)
        self._status_label = QLabel("", self)

        layout = QVBoxLayout()
        layout.addLayout(top_row)
        layout.addWidget(self._result_view)
        layout.addWidget(self._status_label)
        central = QWidget(self)
        central.setLayout(layout)
        self.setCentralWidget(central)

        self._search_edit.returnPressed.connect(self._on_search)
        self._search_button.clicked.connect(self._on_search)
        self._worker.result_ready.connect(self._on_result)
        self._worker.failed.connect(self._on_failed)

    # -- slots -----------------------------------------------------------------

    def _on_search(self) -> None:
        query = self._search_edit.text().strip()
        if not query:
            return
        self._next_request_id += 1
        self._current_request_id = self._next_request_id
        source_language, target_language = cast(
            "tuple[Language, Language]", self._direction_box.currentData()
        )
        self._status_label.setText("Looking up…")
        self._worker.submit(
            LookupRequest(
                request_id=self._current_request_id,
                query=query,
                source_language=source_language,
                target_language=target_language,
            )
        )

    def _on_result(self, request_id: int, payload: object) -> None:
        if request_id != self._current_request_id:
            return  # stale result from a superseded request (plan §11)
        result = cast(LookupResult, payload)
        self._result_view.setPlainText(format_lookup_result(result))
        self._status_label.setText(f"Status: {result.status}")

    def _on_failed(self, request_id: int, message: str) -> None:
        if request_id != self._current_request_id:
            return
        self._status_label.setText(f"Lookup failed: {message}")

    # -- lifecycle ---------------------------------------------------------------

    def closeEvent(self, event: QCloseEvent) -> None:
        self._worker.close()
        super().closeEvent(event)
