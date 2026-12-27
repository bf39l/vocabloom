"""Source parsers producing typed records for lexical ingestion (plan §7).

Rules encoded here:

- Malformed records are REJECTED AND COUNTED, never silently imported; the
  first rejection samples are kept for the build report.
- Parsers are pure functions over file paths so tests can run on tiny fixtures
  and the build script can verify source hashes before calling them.
- No provenance fields here: ``source_id`` stamping happens in the build step.

Format evidence (verified against the pinned artifacts, 2026-12-25):

- CC-CEDICT lines are fully regular: ``TRAD SIMP [pinyin] /def1/def2/`` —
  all 125,640 lines of the pinned file match. Definitions may themselves
  contain bracketed pinyin (e.g. ``黑河市[Hei1 he2 Shi4]``), so only the FIRST
  bracket group after the headwords is the reading; senses are separated by
  ``/`` inside the outer slash-delimited blob.
- ECDICT ``exchange`` field format per upstream README: ``type:form/type:form``
  with codes p (past), d (past participle), i (present participle), 3 (third
  person singular), r (comparative), t (superlative), s (noun plural),
  0 (lemma of this word), 1 (inflection-type marker for the lemma — unused).
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

#: CC-CEDICT entry line: traditional simplified [pinyin] /definitions/
CC_CEDICT_LINE = re.compile(r"^(?P<trad>\S+) (?P<simp>\S+) \[(?P<pinyin>[^\]]+)\] /(?P<defs>.+)/$")

#: ECDICT exchange inflection codes that map a form to THIS headword as lemma.
EXCHANGE_INFLECTION_CODES = frozenset({"p", "d", "i", "3", "r", "t", "s"})
EXCHANGE_LEMMA_CODE = "0"


@dataclass(frozen=True, slots=True)
class CedictRecord:
    line_no: int
    headword_traditional: str
    headword_simplified: str
    pinyin: str
    definitions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EcdictRecord:
    row_no: int
    word: str
    phonetic: str | None
    definition_en: str | None
    meaning_zh_senses: tuple[str, ...]
    part_of_speech: str | None
    exchange_raw: str
    extras: dict[str, str]


@dataclass(slots=True)
class ParseReport:
    parsed: int = 0
    rejected: int = 0
    # Typed generic alias as factory (bare `list` trips pyright strict;
    # ruff rejects `lambda: []`) — same pattern as scripts/evaluate_models.py.
    rejection_samples: list[tuple[int, str]] = field(default_factory=list[tuple[int, str]])

    def reject(self, line_no: int, raw: str) -> None:
        self.rejected += 1
        if len(self.rejection_samples) < 20:
            self.rejection_samples.append((line_no, raw[:160]))


def split_definitions(defs_blob: str) -> tuple[str, ...]:
    """Split the CC-CEDICT definition blob on '/' into individual senses."""
    return tuple(part.strip() for part in defs_blob.split("/") if part.strip())


def unescape_senses(text: str) -> str:
    r"""Normalise ECDICT's sense-separator encoding.

    Verified against the pinned CSV (2026-12-25): ECDICT encodes line breaks
    inside quoted fields as LITERAL backslash-n sequences, not real newlines.
    Converting to real newlines here keeps one internal representation for
    storage ("\n".join) and repository splitting.
    """
    return text.replace("\\n", "\n")


def parse_cc_cedict(path: Path) -> tuple[tuple[CedictRecord, ...], ParseReport]:
    """Parse a CC-CEDICT text file; reject malformed lines with counts."""
    records: list[CedictRecord] = []
    report = ParseReport()
    with path.open(encoding="utf-8") as handle:  # universal newlines handles CRLF
        for line_no, raw_line in enumerate(handle, start=1):
            line = raw_line.rstrip("\n")
            if not line.strip() or line.startswith("#"):
                continue
            match = CC_CEDICT_LINE.match(line)
            if match is None:
                report.reject(line_no, line)
                continue
            definitions = split_definitions(match.group("defs"))
            if not definitions:
                report.reject(line_no, line)
                continue
            records.append(
                CedictRecord(
                    line_no=line_no,
                    headword_traditional=match.group("trad"),
                    headword_simplified=match.group("simp"),
                    pinyin=match.group("pinyin").strip(),
                    definitions=definitions,
                )
            )
            report.parsed += 1
    return tuple(records), report


def parse_exchange(raw: str) -> tuple[tuple[str, str], ...]:
    """Parse ECDICT exchange into (code, form) pairs; skip unparseable pairs.

    Codes are validated against the documented set; unknown codes are dropped
    rather than guessed at (documented transformation rule).
    """
    known = EXCHANGE_INFLECTION_CODES | {EXCHANGE_LEMMA_CODE, "1"}
    pairs: list[tuple[str, str]] = []
    for chunk in raw.split("/"):
        code, sep, form = chunk.partition(":")
        if not sep or code not in known or not form.strip():
            continue
        pairs.append((code, form.strip()))
    return tuple(pairs)


def extract_lemma(exchange_raw: str) -> str | None:
    """Return the lemma recorded via exchange code '0', if present."""
    for code, form in parse_exchange(exchange_raw):
        if code == EXCHANGE_LEMMA_CODE:
            return form
    return None


#: ECDICT columns kept as typed fields; everything else goes to extras.
_ECDICT_TYPED_COLUMNS = frozenset(
    {"word", "phonetic", "definition", "translation", "pos", "exchange"}
)


def import_ecdict(
    path: Path, report: ParseReport | None = None
) -> tuple[tuple[EcdictRecord, ...], ParseReport]:
    """Read the ECDICT CSV; reject rows without a word or with neither a
    translation nor an English definition."""
    report = report if report is not None else ParseReport()
    records: list[EcdictRecord] = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        expected_fields = {"word", "phonetic", "definition", "translation", "pos", "exchange"}
        if reader.fieldnames is None or not expected_fields.issubset(set(reader.fieldnames)):
            raise ValueError(f"{path}: unexpected CSV header {reader.fieldnames}")
        for row_no, row in enumerate(reader, start=2):  # line 1 is the header
            word = (row.get("word") or "").strip()
            translation = (row.get("translation") or "").strip()
            definition_en = (row.get("definition") or "").strip()
            if not word or (not translation and not definition_en):
                report.reject(row_no, word or "<empty word>")
                continue
            senses = tuple(
                part.strip() for part in unescape_senses(translation).split("\n") if part.strip()
            )
            extras = {
                key: value.strip()
                for key, value in row.items()
                if key not in _ECDICT_TYPED_COLUMNS and value and value.strip()
            }
            records.append(
                EcdictRecord(
                    row_no=row_no,
                    word=word,
                    phonetic=(row.get("phonetic") or "").strip() or None,
                    definition_en=unescape_senses(definition_en) if definition_en else None,
                    meaning_zh_senses=senses,
                    part_of_speech=(row.get("pos") or "").strip() or None,
                    exchange_raw=(row.get("exchange") or "").strip(),
                    extras=extras,
                )
            )
            report.parsed += 1
    return tuple(records), report
