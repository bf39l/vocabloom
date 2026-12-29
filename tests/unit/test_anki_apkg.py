"""Anki apkg interop (user request 2026-12-28): legacy-shape writer + reader.

Self-contained: the round trip builds and reads its own package. The user's real
sample is exercised only when present locally (data/ is gitignored).
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from vocabloom.infrastructure.anki.apkg import (
    ApkgError,
    ApkgExportRow,
    read_apkg,
    write_apkg,
)

SAMPLE = Path(__file__).resolve().parents[2] / "data" / "anki-sample.apkg"


class TestWriteShape:
    def test_legacy_package_members_and_meta(self, tmp_path: Path) -> None:
        rows = (
            ApkgExportRow(headword="hello", back_html="<br>greeting", deck_segments=("English",)),
        )
        out = tmp_path / "x.apkg"
        out.write_bytes(write_apkg(rows))
        with zipfile.ZipFile(out) as archive:
            assert set(archive.namelist()) == {"meta", "collection.anki21", "media"}
            # protobuf PackageMetadata{version=2} — Anki's legacy marker.
            assert archive.read("meta") == b"\x08\x02"


class TestRoundTrip:
    def test_write_then_read_preserves_rows(self, tmp_path: Path) -> None:
        rows = (
            ApkgExportRow(
                headword="hello", back_html="/həˈloʊ/<br>n. 喂", deck_segments=("English", "Gaming")
            ),
            ApkgExportRow(headword="ache", back_html="v. 疼痛", deck_segments=("English",)),
        )
        out = tmp_path / "rt.apkg"
        out.write_bytes(write_apkg(rows))
        notes = read_apkg(out)
        assert [(n.headword, n.deck_segments) for n in notes] == [
            ("hello", ("English", "Gaming")),
            ("ache", ("English",)),
        ]
        assert notes[0].back_html == "/həˈloʊ/<br>n. 喂"

    def test_unlabelled_rows_land_in_default_deck(self, tmp_path: Path) -> None:
        rows = (ApkgExportRow(headword="hello", back_html="", deck_segments=()),)
        out = tmp_path / "d.apkg"
        out.write_bytes(write_apkg(rows))
        notes = read_apkg(out)
        assert notes[0].deck_segments == ()  # Default filtered on read


class TestReaderErrors:
    def test_non_zip_is_honest_error(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.apkg"
        bad.write_bytes(b"not a zip")
        with pytest.raises(ApkgError):
            read_apkg(bad)


@pytest.mark.skipif(not SAMPLE.exists(), reason="local sample not in repo (gitignored)")
def test_user_sample_reads_with_deck_counts() -> None:
    notes = read_apkg(SAMPLE)
    assert len(notes) == 451
    counts: dict[tuple[str, ...], int] = {}
    for note in notes:
        counts[note.deck_segments] = int(counts.get(note.deck_segments, 0)) + 1
    assert counts[("English", "Gaming", "FireEmblem")] == 416
    assert counts[("English", "Gaming", "OctopathTraveller2")] == 35


def test_field_to_text_strips_rich_text_markup() -> None:
    # User report 2026-12-29: a <div>ambush</div> Front leaked tags into labels.
    from vocabloom.infrastructure.anki.apkg import field_to_text

    assert field_to_text("<div>ambush</div>") == "ambush"
    assert field_to_text("a<br>b") == "a b"
    assert field_to_text("<span>hello &amp; welcome</span>") == "hello & welcome"
    assert field_to_text("  plain  text ") == "plain text"


def test_field_to_text_survives_malformed_markup() -> None:
    from vocabloom.infrastructure.anki.apkg import field_to_text

    # HTMLParser tolerates unclosed tags; the projection must not raise or leak.
    assert "<" not in field_to_text("<div>unclosed <b>bold")
