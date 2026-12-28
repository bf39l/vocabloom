"""Build the lexical pack database from pinned sources (plan §7, §12).

Pipeline: verify source SHA-256 hashes → apply versioned migrations → parse
and import CC-CEDICT + ECDICT with provenance stamps → write a stats report.
Malformed records are rejected and counted, never silently imported.

The output is a development build under gitignored ``data/``; release packing
(M3) adds attribution notices and re-verifies everything from the pinned
manifest in ``docs/data-licenses.md``.

Usage (from repo root):
    uv run python -m scripts.build_lexicon
    uv run python -m scripts.build_lexicon --out data/lexicon.sqlite
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from vocabloom.domain.enums import Language
from vocabloom.infrastructure.lexicon.importers import (
    EXCHANGE_INFLECTION_CODES,
    extract_lemma,
    import_ecdict,
    parse_cc_cedict,
    parse_exchange,
)
from vocabloom.infrastructure.lexicon.normalization import fold_key, normalize_headword
from vocabloom.infrastructure.storage.database import apply_migrations, connect

REPO_ROOT = Path(__file__).resolve().parent.parent

#: Pinned source hashes — mirror of the table in docs/data-licenses.md
#: (retrieved 2026-12-25). The build FAILS if a file does not match; never
#: edit these to accommodate a changed download without re-verifying rights.
PINNED_SOURCES: dict[str, tuple[Path, str]] = {
    "cc-cedict": (
        REPO_ROOT / "data" / "cc-cedict" / "cedict_1_0_ts_utf-8_mdbg.txt",
        # 2026-12-28 retrieval: MDBG republished the rolling export (+40 entries,
        # header date=2026-12-28T09:15:13Z); same canonical CC BY-SA source.
        "0c4bfe13d02e4f0583c56eb8abd196246ffc61a0cbde54a18ad47b813e4c17e8",
    ),
    "ecdict": (
        REPO_ROOT / "data" / "ecdict" / "ecdict.csv",
        "d1ecbdf9ee2b920afb6f430ca6b6bb9f559588cf0dff86e04bd255f9390843cc",
    ),
}

_INSERT_BATCH = 10_000


@dataclass(slots=True)
class BuildStats:
    cc_cedict_parsed: int = 0
    cc_cedict_rejected: int = 0
    ecdict_parsed: int = 0
    ecdict_rejected: int = 0
    inflections_imported: int = 0
    variants_imported: int = 0
    elapsed_seconds: float = 0.0


def verify_source(path: Path, expected_sha256: str) -> None:
    """Stream-verify a pinned source file; raise on mismatch or absence."""
    if not path.is_file():
        raise FileNotFoundError(
            f"pinned source missing: {path} — run the download step first "
            "(see docs/data-licenses.md for URLs)"
        )
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    actual = digest.hexdigest()
    if actual != expected_sha256:
        raise ValueError(
            f"{path.name}: SHA-256 mismatch (got {actual}, expected {expected_sha256})"
        )


def _stamp_pack_metadata(
    conn: sqlite3.Connection, *, cc_sha256: str | None, ec_sha256: str | None
) -> None:
    """Record provenance in pack_metadata (lexicon migration 002).

    dataset_version combines the build date with source-checksum prefixes so a
    rebuilt pack from different sources invalidates §12 caches; identical
    rebuilds keep the same version.
    """
    now = time.gmtime()
    cc_part = (cc_sha256 or "unpinned")[:8]
    ec_part = (ec_sha256 or "unpinned")[:8]
    rows = [
        ("dataset_version", f"{time.strftime('%Y%m%d', now)}-cc{cc_part}-ec{ec_part}"),
        ("built_at_utc", time.strftime("%Y-%m-%dT%H:%M:%SZ", now)),
        ("cc_cedict_sha256", cc_sha256 or "unpinned"),
        ("ecdict_sha256", ec_sha256 or "unpinned"),
    ]
    conn.execute("BEGIN")
    conn.executemany("INSERT OR REPLACE INTO pack_metadata (key, value) VALUES (?, ?)", rows)
    conn.commit()


def _insert_entries(
    conn: sqlite3.Connection, rows: list[tuple[object, ...]], *, label: str
) -> None:
    conn.executemany(
        """
        INSERT INTO entries (entry_id, headword, language, source_id, part_of_speech,
                             definition_en, meaning_zh, ipa, pinyin, headword_fold, meta_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    print(f"[build] {label}: inserted {len(rows)} entries", flush=True)


def build_database(
    *,
    cc_cedict_path: Path,
    ecdict_csv_path: Path,
    out_path: Path,
    expected_cc_sha256: str | None = None,
    expected_ec_sha256: str | None = None,
) -> BuildStats:
    """Run the full build; returns stats. Raises on hash mismatch or bad input."""
    started = time.monotonic()
    stats = BuildStats()

    if expected_cc_sha256 is not None:
        verify_source(cc_cedict_path, expected_cc_sha256)
    if expected_ec_sha256 is not None:
        verify_source(ecdict_csv_path, expected_ec_sha256)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.unlink(missing_ok=True)  # dev builds are replaced wholesale
    conn = connect(out_path)
    try:
        version = apply_migrations(conn)
        print(f"[build] schema version {version}", flush=True)

        # -- CC-CEDICT (Chinese headwords; canonical form = simplified) -------
        cedict_records, cc_report = parse_cc_cedict(cc_cedict_path)
        stats.cc_cedict_parsed = cc_report.parsed
        stats.cc_cedict_rejected = cc_report.rejected
        entry_rows: list[tuple[object, ...]] = []
        variant_rows: list[tuple[str, str, str]] = []
        for record in cedict_records:
            headword = normalize_headword(record.headword_simplified)
            traditional = normalize_headword(record.headword_traditional)
            entry_id = f"cc-cedict:{record.line_no}"
            meta = json.dumps({"definitions": list(record.definitions)}, ensure_ascii=False)
            entry_rows.append(
                (
                    entry_id,
                    headword,
                    Language.ZH_HANS.value,  # canonical simplified; Hant output deferred (§1)
                    "cc-cedict",
                    None,
                    # Uncapped: measured max join length is 675 chars (训读),
                    # well under the domain limit; truncation would lose data.
                    "; ".join(record.definitions) or None,
                    None,  # CC-CEDICT provides English definitions, not Chinese translations
                    None,  # no IPA in this source — never fabricate one (§7)
                    record.pinyin,
                    fold_key(headword),
                    meta,
                )
            )
            if traditional != headword:
                variant_rows.append((fold_key(traditional), Language.ZH_HANS.value, entry_id))
        # Entries first (batched), then variants: headword_variants has a
        # foreign key to entry_id, so dependent rows must never be inserted
        # before the entries they reference exist.
        for batch_start in range(0, len(entry_rows), _INSERT_BATCH):
            conn.execute("BEGIN")
            _insert_entries(
                conn, entry_rows[batch_start : batch_start + _INSERT_BATCH], label="cc-cedict"
            )
            conn.commit()
        if variant_rows:
            conn.execute("BEGIN")
            for batch_start in range(0, len(variant_rows), _INSERT_BATCH):
                conn.executemany(
                    "INSERT OR IGNORE INTO headword_variants "
                    "(variant, language, entry_id) VALUES (?, ?, ?)",
                    variant_rows[batch_start : batch_start + _INSERT_BATCH],
                )
            conn.commit()
            stats.variants_imported += len(variant_rows)

        # -- ECDICT (English headwords → Chinese translations) ----------------
        ecdict_records, ec_report = import_ecdict(ecdict_csv_path)
        stats.ecdict_parsed = ec_report.parsed
        stats.ecdict_rejected = ec_report.rejected
        entry_rows = []
        inflection_rows: list[tuple[str, str, str, str]] = []
        for record in ecdict_records:
            headword = normalize_headword(record.word)
            entry_id = f"ecdict:{record.row_no}"
            lemma = extract_lemma(record.exchange_raw)
            extras = dict(record.extras)
            if lemma is not None:
                extras["lemma"] = lemma
            meta = json.dumps(extras, ensure_ascii=False) if extras else None
            entry_rows.append(
                (
                    entry_id,
                    headword,
                    Language.EN.value,
                    "ecdict",
                    record.part_of_speech,
                    record.definition_en,
                    # Uncapped: worst observed case is 16 senses × ~365 chars;
                    # the earlier [:2000] cap silently truncated real data.
                    "\n".join(record.meaning_zh_senses) or None,
                    record.phonetic,
                    None,  # no pinyin for English headwords
                    fold_key(headword),
                    meta,
                )
            )
            for code, form in parse_exchange(record.exchange_raw):
                if code in EXCHANGE_INFLECTION_CODES:
                    # Store folded forms so repository queries (which fold the
                    # input) match regardless of source casing; SQLite has no
                    # Unicode casefold collation.
                    inflection_rows.append((headword, Language.EN.value, fold_key(form), code))
        # Same ordering rule as above: entries before dependent rows.
        for batch_start in range(0, len(entry_rows), _INSERT_BATCH):
            conn.execute("BEGIN")
            _insert_entries(
                conn, entry_rows[batch_start : batch_start + _INSERT_BATCH], label="ecdict"
            )
            conn.commit()
        if inflection_rows:
            conn.execute("BEGIN")
            for batch_start in range(0, len(inflection_rows), _INSERT_BATCH):
                conn.executemany(
                    """
                    INSERT INTO inflections (lemma, language, inflected_form, kind)
                    VALUES (?, ?, ?, ?)
                    """,
                    inflection_rows[batch_start : batch_start + _INSERT_BATCH],
                )
            conn.commit()
            stats.inflections_imported += len(inflection_rows)

        _stamp_pack_metadata(conn, cc_sha256=expected_cc_sha256, ec_sha256=expected_ec_sha256)

        total = conn.execute("SELECT COUNT(*) AS n FROM entries").fetchone()["n"]
        print(f"[build] total entries: {total}", flush=True)
    finally:
        conn.close()

    stats.elapsed_seconds = round(time.monotonic() - started, 2)
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the lexical pack database")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "data" / "lexicon.sqlite")
    parser.add_argument(
        "--stats-out",
        type=Path,
        default=None,
        help="write build stats JSON here (default: <out>.stats.json)",
    )
    args = parser.parse_args(argv)

    cc_path, cc_sha = PINNED_SOURCES["cc-cedict"]
    ec_path, ec_sha = PINNED_SOURCES["ecdict"]
    try:
        stats = build_database(
            cc_cedict_path=cc_path,
            ecdict_csv_path=ec_path,
            out_path=args.out,
            expected_cc_sha256=cc_sha,
            expected_ec_sha256=ec_sha,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"[fail] {exc}", file=sys.stderr)
        return 1

    stats_out = args.stats_out or args.out.with_suffix(".stats.json")
    from dataclasses import asdict

    stats_out.write_text(json.dumps(asdict(stats), indent=2), encoding="utf-8")
    print(
        f"[done] cc-cedict {stats.cc_cedict_parsed} parsed / {stats.cc_cedict_rejected} rejected; "
        f"ecdict {stats.ecdict_parsed} parsed / {stats.ecdict_rejected} rejected; "
        f"{stats.inflections_imported} inflections, {stats.variants_imported} variants; "
        f"{stats.elapsed_seconds}s → {args.out.relative_to(REPO_ROOT)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
