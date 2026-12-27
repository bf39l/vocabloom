"""Bookmark export/import (user request 2026-12-28): Anki notes round trip,
label-chain mapping and honest failures. No network, no Anki contact."""

from __future__ import annotations

from pathlib import Path

import pytest

from vocabloom.application.bookmarks import (
    AnkiNotesImportError,
    ensure_label_chain,
    export_csv,
    export_json,
    export_text,
    label_chain,
    parse_anki_notes,
)
from vocabloom.domain.enums import Language
from vocabloom.domain.models import FavouriteItem, FavouriteLabel

LABELS = (
    FavouriteLabel(id=1, name="English", parent_id=None),
    FavouriteLabel(id=2, name="Gaming", parent_id=1),
)


def _fav(headword: str, label_id: int | None = 2, note: str | None = "my note") -> FavouriteItem:
    return FavouriteItem(
        id=hash(headword) % 1000,
        headword=headword,
        language="en",
        note=note,
        label_id=label_id,
        result_json=None,
        created_at_utc="t",
    )


class TestLabelChain:
    def test_top_to_leaf_order(self) -> None:
        assert label_chain(LABELS, 2) == ("English", "Gaming")

    def test_unlabelled_is_empty(self) -> None:
        assert label_chain(LABELS, None) == ()


class TestTextExport:
    def test_matches_anki_notes_shape_with_deck_column(self) -> None:
        text = export_text((_fav("hello"),), LABELS)
        lines = text.splitlines()
        assert lines[0] == "#separator:tab"
        assert lines[1] == "#html:true"
        assert lines[2] == "#deck column:3"
        headword, back, deck = lines[3].split("\t")
        assert headword == "hello"
        assert deck == "English::Gaming"


class TestJsonCsvExport:
    def test_json_carries_label_path_and_note(self) -> None:
        import json

        payload = json.loads(export_json((_fav("hello"),), LABELS))
        entry = payload["bookmarks"][0]
        assert entry["label_path"] == "English/Gaming"
        assert entry["note"] == "my note"

    def test_csv_quotes_and_headers(self) -> None:
        text = export_csv((_fav("hello, world"),), LABELS)
        header, row = text.splitlines()[:2]
        assert header == "headword,language,label_path,note"
        assert '"hello, world"' in row


class TestImportParse:
    def test_deck_directive_maps_to_segments(self) -> None:
        rows = parse_anki_notes("#separator:tab\n#html:true\n#deck column:3\nhello\tback\td::e\n")
        assert rows == (("hello", "back", ("d", "e")),)

    def test_empty_file_is_honest_error(self) -> None:
        with pytest.raises(AnkiNotesImportError):
            parse_anki_notes("#separator:tab\n#html:true\n")

    async def test_ensure_label_chain_is_idempotent(self, tmp_path: Path) -> None:
        from vocabloom.infrastructure.storage.app_state import AppStateRepository

        store = AppStateRepository(tmp_path / "app.sqlite")
        first = await ensure_label_chain(store, ("English", "Gaming"))
        second = await ensure_label_chain(store, ("English", "Gaming"))
        assert first is not None and first == second
        labels = await store.list_labels()
        names = {label.name for label in labels}
        assert {"English", "Gaming"} <= names
