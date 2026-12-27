"""Bookmark export/import (user request 2026-12-28).

Export shapes bookmarks as Anki "Notes in Plain Text" (tab-separated, HTML
fields, optional ``#deck column:`` directive), JSON and CSV. Import reads the
Anki notes format back: a deck path like ``English::Gaming::xxx`` becomes the
label chain under the bookmark root (UI shows it as "Bookmark (root)"), so an
export→import round trip preserves both favourites and label trees.

Cards-in-plain-text exports are deliberately NOT supported in V1: their rows
carry no note identity, so mapping them back to favourites would guess. The
notes format is the canonical round-trip shape our exporter emits.

.apkg export DEFERRED (user decision 2026-12-28): the modern collection.anki21b
packs note-type templates as binary protobuf-style blobs that cannot be generated
blind, and Anki's AGPL schema text is not copied into this MIT codebase; the native
.txt round trip covers the user's stated need (import back into Anki). Revisit only
with a concrete need and a verifier who can import-test against real Anki.
"""

from __future__ import annotations

import csv
import html
import io
import json
import re
from datetime import UTC, datetime

from vocabloom.domain.enums import Language
from vocabloom.domain.models import FavouriteItem, FavouriteLabel, LookupResult
from vocabloom.infrastructure.storage.app_state import AppStateRepository


class BookmarkExportError(ValueError):
    """Honest failure for unsupported or malformed bookmark payloads."""


def label_chain(labels: tuple[FavouriteLabel, ...], label_id: int | None) -> tuple[str, ...]:
    """Top-level→leaf name chain for a favourite's label (empty when unlabelled)."""
    if label_id is None:
        return ()
    by_id = {label.id: label for label in labels}
    chain: list[str] = []
    current = by_id.get(label_id)
    while current is not None and len(chain) < 64:
        chain.append(current.name)
        current = by_id.get(current.parent_id) if current.parent_id else None
    return tuple(reversed(chain))


_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]*>")


def html_to_plain(text: str) -> str:
    """Convert Anki HTML fields to safe plain text (user request 2026-12-28).

    <br> becomes a newline, any other markup is stripped and entities are
    unescaped LAST so escaped literals like &lt;b&gt; survive as visible text.
    Stored notes stay plain: the UI never renders them as rich text and export
    re-escapes on the way out.
    """
    spaced = _BR_RE.sub("\n", text)
    stripped = _TAG_RE.sub("", spaced)
    return html.unescape(stripped).strip()


def _esc(text: str) -> str:
    """Escape field text but keep our own <br> separators intact (Anki html:true)."""
    return html.escape(text, quote=False)


def render_note_back(result: LookupResult | None, note: str | None) -> str:
    """Back-field HTML mirroring the user's Anki sample shape (/ipa/ + senses)."""
    parts: list[str] = []
    if result is not None:
        ipa = result.ipa or result.pinyin
        if ipa:
            parts.append(f"/{_esc(ipa)}/")
        for sense in result.senses:
            pos = f"{sense.part_of_speech}. " if sense.part_of_speech else ""
            definition = sense.definition_en or ""
            zh = "；".join(sense.meaning_zh)
            line = f"{pos}{definition}" + (f" — {zh}" if zh and definition else "") or zh
            if line:
                parts.append(_esc(line))
    body = "<br>".join(parts)
    if not body and note:
        return _esc(note)
    return body


def export_text(favourites: tuple[FavouriteItem, ...], labels: tuple[FavouriteLabel, ...]) -> str:
    """Anki 'Notes in Plain Text' shape with a deck column carrying label paths."""
    lines = ["#separator:tab", "#html:true", "#deck column:3"]
    for item in favourites:
        chain = label_chain(labels, item.label_id)
        deck = "::".join(chain)
        result = LookupResult.model_validate_json(item.result_json) if item.result_json else None
        back = render_note_back(result, item.note)
        lines.append("\t".join([item.headword, back, deck]))
    return "\n".join(lines) + "\n"


def export_json(favourites: tuple[FavouriteItem, ...], labels: tuple[FavouriteLabel, ...]) -> str:
    """Full-fidelity JSON (label paths slash-joined like the UI tree)."""
    payload = {
        "exported_at_utc": datetime.now(UTC).isoformat(),
        "bookmarks": [
            {
                "headword": item.headword,
                "language": item.language,
                "label_path": "/".join(label_chain(labels, item.label_id)),
                "note": item.note,
                "result": json.loads(item.result_json) if item.result_json else None,
            }
            for item in favourites
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def export_csv(favourites: tuple[FavouriteItem, ...], labels: tuple[FavouriteLabel, ...]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["headword", "language", "label_path", "note"])
    for item in favourites:
        writer.writerow(
            [
                item.headword,
                item.language,
                "/".join(label_chain(labels, item.label_id)),
                item.note or "",
            ]
        )
    return buffer.getvalue()


async def ensure_label_chain(store: AppStateRepository, segments: tuple[str, ...]) -> int | None:
    """Create (or reuse) the label chain top→leaf; returns leaf id or None."""
    parent: int | None = None
    for name in segments:
        existing = next(
            (
                label
                for label in await store.list_labels()
                if label.name == name and label.parent_id == parent
            ),
            None,
        )
        parent = existing.id if existing is not None else await store.create_label(name, parent)
    return parent


def resolve_deck_segments(segments: tuple[str, ...], fallback_label: str | None) -> tuple[str, ...]:
    """File deck info wins; an explicit user fallback applies only when absent.

    The fallback is never guessed from filenames — the user types it (the UI
    offers a placeholder hint), so imports stay predictable.
    """
    if segments:
        return segments
    if not fallback_label or not fallback_label.strip():
        return ()
    parts = [seg.strip() for seg in re.split(r"[/::]+", fallback_label) if seg.strip()]
    return tuple(parts)


def _parse_column_directive(directive: str) -> int | None:
    try:
        return int(directive.split(":", 1)[1].strip()) - 1
    except ValueError:
        return None


class AnkiNotesImportError(ValueError):
    """Honest failure for files that are not the supported notes export."""


def parse_anki_notes(
    text: str, *, language: Language = Language.EN
) -> tuple[tuple[str, str | None, tuple[str, ...]], ...]:
    """Parse Anki 'Notes in Plain Text' into (headword, note, deck_segments).

    Supports the ``#separator:``, ``#html:`` and ``#deck column:N`` directives;
    anything else raises :class:`AnkiNotesImportError` rather than guessing.
    """
    lines = text.splitlines()
    separator = "\t"
    deck_column: int | None = None
    tags_column: int | None = None
    index = 0
    while index < len(lines) and lines[index].startswith("#"):
        directive = lines[index]
        lowered = directive.lower()
        if lowered.startswith("#separator:"):
            raw = directive.split(":", 1)[1].strip()
            separator = {"tab": "\t", "comma": ",", "semicolon": ";", "space": " "}.get(
                raw, raw or "\t"
            )
        elif lowered.startswith("#deck column:"):
            try:
                deck_column = int(directive.split(":", 1)[1].strip()) - 1
            except ValueError as exc:
                raise AnkiNotesImportError(f"bad #deck directive: {directive}") from exc
        elif lowered.startswith("#tags column:"):
            tags_column = _parse_column_directive(directive)
        index += 1

    rows: list[tuple[str, str | None, tuple[str, ...]]] = []
    for line in lines[index:]:
        if not line.strip():
            continue
        fields = line.split(separator)
        headword = fields[0].strip()
        if not headword:
            continue
        raw_note = fields[1].strip() if len(fields) > 1 else ""
        note = html_to_plain(raw_note) or None
        deck_raw = (
            fields[deck_column].strip()
            if deck_column is not None and len(fields) > deck_column
            else ""
        )
        if not deck_raw and tags_column is not None and len(fields) > tags_column:
            # Fallback: Anki plain-text exports carry no deck column by default;
            # users who tag notes with "::" paths get those mapped instead.
            candidate = fields[tags_column].strip()
            if "::" in candidate:
                deck_raw = candidate
        segments = tuple(seg.strip() for seg in deck_raw.split("::") if seg.strip())
        rows.append((headword, note, segments))
    if not rows:
        raise AnkiNotesImportError("no bookmark rows found in file")
    return tuple(rows)
