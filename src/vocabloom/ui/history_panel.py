"""Collapsible per-tab history panel with search (ADR-0003).

Dictionary and Translate tabs each embed one: collapsed by default so the tab
stays compact, a substring search box over query/title, and a clear button that
wipes exactly one kind. History is an expendable activity log (capped at the
repository level); collections live in favourites.
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vocabloom.domain.models import HistoryItem


class HistoryPanel(QWidget):
    """One kind of history with search + clear; items reopen via signal."""

    #: The stored row the user activated (double-click or Enter).
    item_activated = Signal(object)
    #: Delete exactly one selected row.
    item_delete_requested = Signal(object)
    #: Wipe this panel's kind only.
    clear_requested = Signal()

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(2)

        self._toggle = QPushButton(f"{title} ▸", self)
        self._toggle.setCheckable(True)
        self._toggle.toggled.connect(self._on_toggled)
        layout.addWidget(self._toggle)

        self._body = QWidget(self)
        body = self._body
        box = QVBoxLayout(body)
        box.setContentsMargins(0, 2, 0, 0)
        box.setSpacing(4)

        search_row = QHBoxLayout()
        self._search = QLineEdit(body)
        self._search.setPlaceholderText(f"Search {title.lower()}…")
        self._search.textChanged.connect(self._refilter)
        search_row.addWidget(self._search, stretch=1)
        delete_button = QPushButton("Delete", body)
        delete_button.clicked.connect(self._on_delete_clicked)
        search_row.addWidget(delete_button)
        clear_button = QPushButton("Clear", body)
        clear_button.clicked.connect(self.clear_requested.emit)
        search_row.addWidget(clear_button)
        box.addLayout(search_row)

        self._list = QListWidget(body)
        self._list.itemDoubleClicked.connect(self._on_list_double_clicked)
        box.addWidget(self._list, stretch=1)
        layout.addWidget(body)
        body.setVisible(False)  # collapsed by default (ADR-0003)

        self._items: tuple[HistoryItem, ...] = ()
        self._kind = ""
        self._shown: list[HistoryItem] = []

    def set_items(self, items: tuple[HistoryItem, ...], kind: str = "") -> None:
        """Store the full log and re-apply search filtering.

        An empty ``kind`` shows every kind (merged panel, user decision
        2026-12-27); rows then carry a [lookup]/[translation] tag so the two
        streams stay distinguishable in one list.
        """
        if items == self._items and kind == self._kind:
            # Identical payload (e.g. a refresh after an unchanged lookup):
            # skip the clear+refill churn that makes Qt's accessibility bridge
            # warn about stale row indices under assistive clients.
            return
        self._items = items
        self._kind = kind
        self._refilter()

    def _on_toggled(self, checked: bool) -> None:
        arrow = "▾" if checked else "▸"
        title = self._toggle.text().split(" ", 1)[0]
        self._toggle.setText(f"{title} {arrow}")
        self._body.setVisible(checked)

    def _refilter(self) -> None:
        needle = self._search.text().strip().casefold()
        self._shown = [
            item
            for item in self._items
            if (not self._kind or item.kind == self._kind)
            and (not needle or needle in item.query.casefold() or needle in item.title.casefold())
        ]
        self._list.clear()
        for item in self._shown:
            stamp = item.created_at_utc[11:16] if len(item.created_at_utc) >= 16 else ""
            suffix = f" · {stamp}" if stamp else ""
            tag = f"[{item.kind}] " if not self._kind else ""
            self._list.addItem(f"{tag}{item.title}{suffix}")

    def shown_items(self) -> tuple[HistoryItem, ...]:
        """Currently filtered rows (tests and callers read this)."""
        return tuple(self._shown)

    def _on_delete_clicked(self) -> None:
        row = self._list.currentRow()
        if 0 <= row < len(self._shown):
            self.item_delete_requested.emit(self._shown[row])

    def _on_list_double_clicked(self, _item: QListWidgetItem) -> None:
        self._emit_current()

    def _emit_current(self) -> None:
        row = self._list.currentRow()
        if 0 <= row < len(self._shown):
            self.item_activated.emit(self._shown[row])
