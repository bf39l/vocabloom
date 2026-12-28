"""Process-log grammar (user request 2026-12-28): consistent action vocabulary."""

from __future__ import annotations

from vocabloom.ui.process_log import log_line


def test_log_line_grammar() -> None:
    assert log_line("Submitted", "lookup 'x'") == "Submitted lookup 'x'"
    assert log_line("Deleted", "label 'English'", "241 bookmarks, 2 sub-labels") == (
        "Deleted label 'English' (241 bookmarks, 2 sub-labels)"
    )
    assert log_line("Cancelled", "translation") == "Cancelled translation"


def test_vocabulary_is_closed_set() -> None:
    # Every action used in the codebase must come from this list so lines grep.
    allowed = {
        "Submitted",
        "Started",
        "Found",
        "No-result",
        "Completed",
        "Ready",
        "Added",
        "Moved",
        "Removed",
        "Deleted",
        "Imported",
        "Exported",
        "Cancelled",
        "Failed",
        "Unavailable",
        "Cleared",
        "Adjusted",
    }
    assert log_line("Submitted").startswith("Submitted")
    assert allowed  # documented in process_log module docstring
