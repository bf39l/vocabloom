"""Anki .apkg container read/write (clean-room interop, user request 2026-12-28).

Format facts taken from Anki's own open-source package metadata proto and
schema (interop research only — no AGPL code or schema blobs copied here):

* modern package: ``meta`` = protobuf {version=3}, zstd-compressed
  ``collection.anki21b`` SQLite (schema V18), plus a legacy copy;
* legacy package (what Anki's own exporter emits with its "legacy" option and
  what their round-trip tests exercise): ``meta`` = protobuf {version=2},
  plain-SQLite member named ``collection.anki21`` at schema V11, plus ``media``.

We write the LEGACY shape: schema-11 column facts with our own CREATE statements,
col.models/col.decks as JSON (plain strings — no binary template blobs), and an
honestly empty dconf/tags so Anki applies its defaults. Final acceptance is a
user-side import into real Anki; structural tests cover everything local.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

#: Protobuf PackageMetadata{version=2} — Anki's legacy package marker.
_LEGACY_META = b"\x08\x02"
_MEDIA_EMPTY = b"{}"


class ApkgError(ValueError):
    """Honest failure for unreadable or unsupported apkg containers."""


@dataclass(frozen=True)
class ApkgNote:
    headword: str
    back_html: str
    deck_segments: tuple[str, ...]


def read_apkg(path: Path) -> tuple[ApkgNote, ...]:
    """Extract (headword, back HTML, deck path segments) from an apkg file."""
    temp_path: Path | None = None
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            if "collection.anki21b" in names:
                conn, temp_path = _connect_member(archive.read("collection.anki21b"), zstd=True)
                decks = {
                    int(row[0]): str(row[1]) for row in conn.execute("SELECT id, name FROM decks")
                }
            elif "collection.anki21" in names:
                conn, temp_path = _connect_member(archive.read("collection.anki21"), zstd=False)
                decks = _legacy_decks(conn)
            elif "collection.anki2" in names:
                conn, temp_path = _connect_member(archive.read("collection.anki2"), zstd=False)
                decks = _legacy_decks(conn)
            else:
                raise ApkgError(f"{path.name}: no collection member found")
            rows = list(
                conn.execute("SELECT n.flds, c.did FROM notes n JOIN cards c ON c.nid = n.id")
            )
    except zipfile.BadZipFile as exc:
        raise ApkgError(f"{path.name}: not a zip archive") from exc
    finally:
        if temp_path is not None:
            with contextlib.suppress(Exception):  # best-effort cleanup
                conn.close()  # type: ignore[possibly-undefined]
            temp_path.unlink(missing_ok=True)

    notes: list[ApkgNote] = []
    for flds, did in rows:
        fields = str(flds).split("\x1f")
        # Anki note fields are rich text; a raw <div>ambush</div> Front used to
        # leak tags into every downstream label (user report 2026-12-29).
        headword = field_to_text(fields[0])
        back = fields[1] if len(fields) > 1 else ""
        deck_name = decks.get(int(did), "")
        segments = tuple(seg for seg in deck_name.split("\x1f") if seg and seg != "Default")
        if headword:
            notes.append(ApkgNote(headword=headword, back_html=back, deck_segments=segments))
    return tuple(notes)


class _FieldText(HTMLParser):
    """Plain-text projection of an Anki rich-text field.

    Block-level tags become spaces (so '<div>a</div><div>b</div>' keeps a word
    break instead of fusing words); entities are resolved by convert_charrefs.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("br", "div", "p", "li"):
            self._parts.append(" ")

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def text(self) -> str:
        return " ".join("".join(self._parts).split())


def field_to_text(raw: str) -> str:
    """Strip Anki HTML to collapsed plain text; never raises on malformed markup."""
    parser = _FieldText()
    try:
        parser.feed(raw)
        parser.close()
    except Exception:  # pragma: no cover - HTMLParser is total in practice
        return raw.strip()
    return parser.text()


def _connect_member(data: bytes, *, zstd: bool) -> tuple[sqlite3.Connection, Path]:
    """Materialise one collection member as a temp SQLite file.

    Returns (connection, temp path); the caller unlinks after reading. Anki's
    21b schema references a custom collation, so register a plain case-fold
    comparator before any query parses it.
    """
    import compression.zstd
    import tempfile

    payload = compression.zstd.decompress(data) if zstd else data
    handle, name = tempfile.mkstemp(suffix=".anki-member.db")
    path = Path(name)
    with open(handle, "wb") as stream:
        stream.write(payload)
    conn = sqlite3.connect(path)
    conn.create_collation("unicase", lambda a, b: (a > b) - (a < b))
    return conn, path


def _legacy_decks(conn: sqlite3.Connection) -> dict[int, str]:
    row = conn.execute("SELECT decks FROM col").fetchone()
    if not row or not row[0]:
        return {}
    payload = json.loads(row[0])
    return {int(key): str(entry.get("name", "")) for key, entry in payload.items()}


# -- writer (legacy package shape) ---------------------------------------------------

_SCHEMA11_DDL = """
CREATE TABLE col (
    id INTEGER PRIMARY KEY, crt INTEGER NOT NULL, mod INTEGER NOT NULL,
    scm INTEGER NOT NULL, ver INTEGER NOT NULL, dty INTEGER NOT NULL,
    usn INTEGER NOT NULL, ls INTEGER NOT NULL, conf TEXT NOT NULL,
    models TEXT NOT NULL, decks TEXT NOT NULL, dconf TEXT NOT NULL, tags TEXT NOT NULL
);
CREATE TABLE notes (
    id INTEGER PRIMARY KEY, guid TEXT NOT NULL, mid INTEGER NOT NULL,
    mod INTEGER NOT NULL, usn INTEGER NOT NULL, tags TEXT NOT NULL,
    flds TEXT NOT NULL, sfld TEXT NOT NULL, csum INTEGER NOT NULL,
    flags INTEGER NOT NULL, data TEXT NOT NULL
);
CREATE TABLE cards (
    id INTEGER PRIMARY KEY, nid INTEGER NOT NULL, did INTEGER NOT NULL,
    ord INTEGER NOT NULL, mod INTEGER NOT NULL, usn INTEGER NOT NULL,
    type INTEGER NOT NULL, queue INTEGER NOT NULL, due INTEGER NOT NULL,
    ivl INTEGER NOT NULL, factor INTEGER NOT NULL, reps INTEGER NOT NULL,
    lapses INTEGER NOT NULL, left INTEGER NOT NULL, odue INTEGER NOT NULL,
    odid INTEGER NOT NULL, flags INTEGER NOT NULL, data TEXT NOT NULL
);
CREATE TABLE revlog (
    id INTEGER PRIMARY KEY, cid INTEGER NOT NULL, usn INTEGER NOT NULL,
    ease INTEGER NOT NULL, ivl INTEGER NOT NULL, lastIvl INTEGER NOT NULL,
    factor INTEGER NOT NULL, time INTEGER NOT NULL, type INTEGER NOT NULL
);
CREATE TABLE graves (usn INTEGER NOT NULL, oid INTEGER NOT NULL, type INTEGER NOT NULL);
"""


@dataclass(frozen=True)
class ApkgExportRow:
    headword: str
    back_html: str
    deck_segments: tuple[str, ...]


def write_apkg(rows: tuple[ApkgExportRow, ...], *, now_ms: int = 0) -> bytes:
    """Build a legacy-shape apkg (meta v2 + collection.anki21 + media)."""
    import time

    stamp = now_ms or int(time.time() * 1000)
    conn = sqlite3.connect(":memory:")
    conn.executescript(_SCHEMA11_DDL)

    deck_ids: dict[tuple[str, ...], int] = {}
    decks_json: dict[str, object] = {"1": _deck_entry(1, "Default", stamp)}
    next_deck_id = 2
    for row in rows:
        if not row.deck_segments or row.deck_segments in deck_ids:
            continue
        deck_ids[row.deck_segments] = next_deck_id
        decks_json[str(next_deck_id)] = _deck_entry(
            next_deck_id, "\x1f".join(row.deck_segments), stamp
        )
        next_deck_id += 1

    model_id = stamp + 1
    conn.execute(
        "INSERT INTO col (id, crt, mod, scm, ver, dty, usn, ls, conf, models,"
        " decks, dconf, tags) VALUES (1, ?, ?, ?, 11, 0, -1, 0, '{}', ?, ?, '{}', '{}')",
        (stamp // 1000, stamp, stamp, json.dumps(_basic_model(model_id)), json.dumps(decks_json)),
    )

    note_ids: list[int] = []
    for index, row in enumerate(rows):
        note_id = stamp + 10 + index * 2
        guid = _guid(row.headword, index)
        conn.execute(
            "INSERT INTO notes (id, guid, mid, mod, usn, tags, flds, sfld,"
            " csum, flags, data) VALUES (?, ?, ?, ?, -1, '', ?, ?, 0, 0, '')",
            (note_id, guid, model_id, stamp, f"{row.headword}\x1f{row.back_html}", row.headword),
        )
        note_ids.append(note_id)

    for index, row in enumerate(rows):
        did = deck_ids.get(row.deck_segments, 1)
        conn.execute(
            "INSERT INTO cards (id, nid, did, ord, mod, usn, type, queue, due,"
            " ivl, factor, reps, lapses, left, odue, odid, flags, data)"
            " VALUES (?, ?, ?, 0, ?, -1, 0, 0, ?, 0, 0, 0, 0, 0, 0, 0, 0, '{}')",
            (stamp + 20 + index * 2, note_ids[index], did, stamp, stamp),
        )

    buffer = io.BytesIO()
    conn.commit()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(zipfile.ZipInfo("meta"), _LEGACY_META)
        collection_bytes = _serialize(conn)
        archive.writestr(zipfile.ZipInfo("collection.anki21"), collection_bytes)
        archive.writestr(zipfile.ZipInfo("media"), _MEDIA_EMPTY)
    conn.close()
    return buffer.getvalue()


def _serialize(conn: sqlite3.Connection) -> bytes:
    """Binary SQLite image via the backup API (iterdump yields SQL text, not a DB)."""
    import tempfile

    handle, name = tempfile.mkstemp(suffix=".anki-out.db")
    os.close(handle)  # fd unused; an open handle blocks unlink on Windows
    tmp = Path(name)
    try:
        dest = sqlite3.connect(tmp)
        conn.backup(dest)
        dest.close()
        return tmp.read_bytes()
    finally:
        tmp.unlink(missing_ok=True)


def _deck_entry(deck_id: int, name: str, stamp: int) -> dict[str, object]:
    return {
        "id": deck_id,
        "mod": stamp // 1000,
        "name": name,
        "usn": -1,
        "lrnToday": [0, 0],
        "revToday": [0, 0],
        "newToday": [0, 0],
        "timeToday": [0, 0],
        "collapsed": False,
        "browserCollapsed": False,
        "desc": "",
        "dyn": 0,
        "conf": 1,
    }


def _basic_model(model_id: int) -> dict[str, object]:
    return {
        str(model_id): {
            "id": model_id,
            "name": "Basic",
            "type": 0,
            "mod": 0,
            "usn": -1,
            "sortf": 0,
            "did": None,
            "flds": [
                {
                    "name": "Front",
                    "ord": 0,
                    "sticky": False,
                    "rtl": False,
                    "font": "Arial",
                    "size": 20,
                },
                {
                    "name": "Back",
                    "ord": 1,
                    "sticky": False,
                    "rtl": False,
                    "font": "Arial",
                    "size": 20,
                },
            ],
            "tmpls": [
                {
                    "name": "Card 1",
                    "ord": 0,
                    "qfmt": "{{Front}}",
                    "afmt": "{{FrontSide}}\n\n<hr id=answer>\n\n{{Back}}",
                    "bqfmt": "",
                    "bafmt": "",
                    "did": None,
                    "bfont": "",
                    "bsize": 0,
                }
            ],
            "css": ".card {\n  font-family: arial;\n  text-align: center;\n}\n",
        }
    }


def _guid(headword: str, index: int) -> str:
    import hashlib

    digest = hashlib.sha256(f"{headword}#{index}".encode()).hexdigest()
    return digest[:10]
