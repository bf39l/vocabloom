"""Expandable per-tab activity log (plan §11 amendment 2026-12-27b).

UI-level lifecycle visibility only — submit/result/cancel lines appended by the
window's handlers, not deep engine instrumentation. Collapsed by default so tabs
stay compact; timestamped lines are capped at MAX_LINES (oldest trimmed first).
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QPlainTextEdit, QPushButton, QVBoxLayout, QWidget


#: Process-log grammar (user request 2026-12-28): every line is
#: ``"<Action> <object> (<detail>)"`` with past-tense actions from a fixed
#: vocabulary so lines grep and audit consistently across tabs:
#: Submitted / Started / Found / No-result / Completed / Ready / Added / Moved /
#: Removed / Deleted / Imported / Exported / Cancelled / Failed / Unavailable /
#: Cleared / Adjusted.
#: Quote subjects (headwords, labels, files) so they stay greppable.
def log_line(action: str, subject: str = "", detail: str = "") -> str:
    line = action
    if subject:
        line += f" {subject}"
    if detail:
        line += f" ({detail})"
    return line


class ProcessLogPanel(QWidget):
    """Collapsible log strip: a toggle button plus a read-only text view."""

    MAX_LINES = 200

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(2)

        self._toggle = QPushButton("Process log ▸", self)
        self._toggle.setCheckable(True)
        self._toggle.toggled.connect(self._on_toggled)

        self._view = QPlainTextEdit(self)
        self._view.setReadOnly(True)
        self._view.setMaximumHeight(120)
        self._view.setVisible(False)

        layout.addWidget(self._toggle)
        layout.addWidget(self._view)

        self._lines: list[str] = []

    def _on_toggled(self, checked: bool) -> None:
        self._view.setVisible(checked)
        self._toggle.setText("Process log ▾" if checked else "Process log ▸")
        if checked:
            self._render()

    def snapshot(self) -> tuple[str, ...]:
        """Current lines (without timestamps) — for tests and inspection."""
        return tuple(line.split(" · ", 1)[-1] for line in self._lines)

    def append(self, message: str) -> None:
        """One timestamped lifecycle line (see log_line for the grammar);
        oldest lines trim at the cap."""
        self._lines.append(f"{datetime.now():%H:%M:%S} · {message}")
        if len(self._lines) > self.MAX_LINES:
            self._lines = self._lines[-self.MAX_LINES :]
        if self._view.isVisible():
            self._render()

    def _render(self) -> None:
        self._view.setPlainText("\n".join(self._lines))
        # Logs read top-to-bottom; always land on the newest line.
        self._view.moveCursor(QTextCursor.MoveOperation.End)
        self._view.ensureCursorVisible()
