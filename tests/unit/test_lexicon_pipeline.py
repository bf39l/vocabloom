"""Lexical ingestion pipeline tests: parsers, migrations, repository (plan §7).

All fixtures are tiny synthetic files — no network, no real dataset content.
End-to-end coverage runs the actual build function against them and queries
the resulting database through SqliteLexiconRepository.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from scripts.build_lexicon import build_database

from ai_dictionary.domain.enums import Language
from ai_dictionary.infrastructure.lexicon.importers import (
    extract_lemma,
    import_ecdict,
    parse_cc_cedict,
    parse_exchange,
    split_definitions,
)
from ai_dictionary.infrastructure.lexicon.normalization import (
    contains_cjk,
    fold_key,
    normalize_headword,
)
from ai_dictionary.infrastructure.lexicon.repository import SqliteLexiconRepository
from ai_dictionary.infrastructure.storage.database import apply_migrations, connect, current_version

# ---------------------------------------------------------------------------
# normalization
# ---------------------------------------------------------------------------


class TestNormalization:
    def test_fold_casefolds_and_nfc(self) -> None:
        assert fold_key("Resilient") == "resilient"
        # decomposed é composes under NFC before folding
        assert fold_key("cafe\u0301") == "caf\u00e9"

    def test_normalize_trims(self) -> None:
        assert normalize_headword("  apple \n") == "apple"

    def test_contains_cjk(self) -> None:
        assert contains_cjk("你好") is True
        assert contains_cjk("hello") is False


# ---------------------------------------------------------------------------
# CC-CEDICT parser
# ---------------------------------------------------------------------------

# Real CC-CEDICT format (verified against all 125,640 pinned lines):
# TRAD SIMP [pinyin] /def1/def2/ — pinyin ALWAYS bracketed; definitions may
# themselves contain brackets.
CC_FIXTURE = """\
# comment line, ignored
頭 头 [tou2] /head; top; chief/
五大連池市 五大连池市 [Wu3 da4 lian2 chi2 Shi4] /Wudalianchi 黑河市[Hei1 he2 Shi4], Heilongjiang/
中 中 [zhong1] /center; middle/ China/
this line is malformed and must be rejected
"""


class TestCedictParser:
    def test_parses_standard_lines(self, tmp_path: Path) -> None:
        path = tmp_path / "cedict.txt"
        path.write_text(CC_FIXTURE, encoding="utf-8")
        records, report = parse_cc_cedict(path)

        assert report.parsed == 3
        assert report.rejected == 1
        assert len(report.rejection_samples) == 1

        tou = records[0]
        assert (tou.headword_traditional, tou.headword_simplified) == ("頭", "头")
        assert tou.pinyin == "tou2"
        # Semicolons are punctuation WITHIN one definition; only '/' separates
        # senses (44,702 real lines of the pinned file use multi-sense blobs).
        assert tou.definitions == ("head; top; chief",)

    def test_brackets_inside_definitions_stay_in_definitions(self, tmp_path: Path) -> None:
        path = tmp_path / "cedict.txt"
        path.write_text(CC_FIXTURE, encoding="utf-8")
        records, _ = parse_cc_cedict(path)
        wudalianchi = next(r for r in records if r.headword_simplified == "五大连池市")
        # The reading is parsed from the FIRST bracket group only; the pinyin
        # inside the definition text remains part of the definition.
        assert wudalianchi.pinyin == "Wu3 da4 lian2 chi2 Shi4"
        assert any("Hei1 he2 Shi4" in d for d in wudalianchi.definitions)

    def test_multi_sense_split(self, tmp_path: Path) -> None:
        path = tmp_path / "cedict.txt"
        path.write_text(CC_FIXTURE, encoding="utf-8")
        records, _ = parse_cc_cedict(path)
        zhong = next(r for r in records if r.headword_simplified == "中")
        assert zhong.definitions == ("center; middle", "China")

    def test_split_definitions_helper(self) -> None:
        assert split_definitions("a/b/c/") == ("a", "b", "c")


# ---------------------------------------------------------------------------
# ECDICT importer + exchange parsing
# ---------------------------------------------------------------------------

# Slim fixture header (import requires word/phonetic/definition/translation/
# pos/exchange; `tag` exercises the extras→meta_json path).
ECDICT_FIXTURE = """\
word,phonetic,definition,translation,pos,exchange,tag
perceive,pə'si:v,"to notice","v. 察觉",v,d:perceived/p:perceived,web-scrape
apple,'æpl,"round fruit","n. 苹果\\n[网络] apples",n,s:apples,
walk,wɔ:k,"move quickly","v. 走；步行",v,s:Walks,
badrow,,,,,,
"""


class TestEcdictImporter:
    def test_parses_and_rejects(self, tmp_path: Path) -> None:
        path = tmp_path / "ecdict.csv"
        path.write_text(ECDICT_FIXTURE, encoding="utf-8")
        records, report = import_ecdict(path)

        assert report.parsed == 3
        assert report.rejected == 1  # 'badrow' has no word/translation/definition

        perceive = next(r for r in records if r.word == "perceive")
        assert perceive.meaning_zh_senses == ("v. 察觉",)
        assert perceive.part_of_speech == "v"
        apple = next(r for r in records if r.word == "apple")
        assert apple.phonetic == "'æpl"
        # ECDICT encodes sense breaks as literal backslash-n (verified against
        # the pinned CSV); the importer must normalise them into real senses.
        assert apple.meaning_zh_senses == ("n. 苹果", "[网络] apples")

    def test_parse_exchange_codes(self) -> None:
        pairs = parse_exchange("d:perceived/p:perceived/3:perceives/i:perceiving")
        assert ("d", "perceived") in pairs
        assert ("i", "perceiving") in pairs
        # unknown codes are dropped, not guessed
        assert all(code in {"p", "d", "i", "3", "r", "t", "s", "0", "1"} for code, _ in pairs)

    def test_extract_lemma(self) -> None:
        assert extract_lemma("0:a-bomb/1:s") == "a-bomb"
        assert extract_lemma("d:perceived/p:perceived") is None


# ---------------------------------------------------------------------------
# migrations + repository end-to-end on fixture data
# ---------------------------------------------------------------------------


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestBuildAndRepository:
    @pytest.fixture
    def built_db(self, tmp_path: Path) -> tuple[Path, SqliteLexiconRepository]:
        cc = tmp_path / "cedict.txt"
        cc.write_text(CC_FIXTURE, encoding="utf-8")
        ec = tmp_path / "ecdict.csv"
        ec.write_text(ECDICT_FIXTURE, encoding="utf-8")
        out = tmp_path / "lexicon.sqlite"

        stats = build_database(
            cc_cedict_path=cc,
            ecdict_csv_path=ec,
            out_path=out,
            expected_cc_sha256=_sha256(cc),
            expected_ec_sha256=_sha256(ec),
        )
        assert stats.cc_cedict_parsed == 3
        assert stats.ecdict_parsed == 3
        return out, SqliteLexiconRepository(out)

    def test_migrations_applied_once(self, built_db: tuple[Path, SqliteLexiconRepository]) -> None:
        db_path, _ = built_db
        conn = connect(db_path)
        try:
            # 001 lexicon init + 002 pack metadata (M3 provenance stamping).
            assert current_version(conn) == 2
            # re-applying is a no-op
            # Re-applying is idempotent: reports the existing version, applies nothing.
            assert apply_migrations(conn) == 2
        finally:
            conn.close()

    async def test_exact_and_folded_lookup(
        self, built_db: tuple[Path, SqliteLexiconRepository]
    ) -> None:
        _, repo = built_db
        entries = await repo.lookup_exact("apple", Language.EN)
        assert len(entries) == 1
        entry = entries[0]
        assert entry.source_id == "ecdict"
        # Literal \n encoding in the source CSV became two clean senses
        # through import → store → repository split.
        assert entry.meaning_zh == ("n. 苹果", "[网络] apples")
        assert entry.ipa == "'æpl"

        # casefolded lookup finds the same record
        folded = await repo.lookup_exact("APPLE", Language.EN)
        assert [e.entry_id for e in folded] == [e.entry_id for e in entries]

    async def test_traditional_variant_lookup(
        self, built_db: tuple[Path, SqliteLexiconRepository]
    ) -> None:
        _, repo = built_db
        simplified = await repo.lookup_exact("五大连池市", Language.ZH_HANS)
        traditional = await repo.lookup_exact("五大連池市", Language.ZH_HANS)
        assert len(simplified) == 1
        assert len(traditional) == 1
        assert simplified[0].entry_id == traditional[0].entry_id
        assert simplified[0].pinyin == "Wu3 da4 lian2 chi2 Shi4"

    async def test_traditional_input_resolves_under_zh_hant(
        self, built_db: tuple[Path, SqliteLexiconRepository]
    ) -> None:
        """Correct zh-Hant language tag must resolve traditional input too.

        The pack stores every Chinese entry under zh-Hans with traditional
        forms as variants (measured on the pinned pack); a ZH_HANT query used
        to miss everything because of the entry-language gate (§14 hybrid
        benchmark, 2026-12-26 — seed case seed-zh-traditional-001).
        """
        _, repo = built_db
        simplified = await repo.lookup_exact("五大连池市", Language.ZH_HANS)
        traditional_hant = await repo.lookup_exact("五大連池市", Language.ZH_HANT)
        assert len(simplified) == 1
        assert [e.entry_id for e in traditional_hant] == [e.entry_id for e in simplified]
        assert traditional_hant[0].pinyin == "Wu3 da4 lian2 chi2 Shi4"

    async def test_split_lookup_dedups_and_orders(
        self, built_db: tuple[Path, SqliteLexiconRepository]
    ) -> None:
        """Merge contract of the split indexed queries.

        Direct inserts (the importer would not produce these): two entries
        sharing a fold key must both surface, deduplicated when the exact and
        variant branches hit the same row, ordered by (source_id, entry_id)
        exactly like the former single-statement ORDER BY.
        """
        db_path, repo = built_db
        conn = connect(db_path)
        try:
            conn.execute(
                "INSERT INTO entries (entry_id, headword, language, source_id, headword_fold)"
                " VALUES ('ecdict:900001', 'Zed', 'en', 'ecdict', 'zed')"
            )
            conn.execute(
                "INSERT INTO entries (entry_id, headword, language, source_id, headword_fold)"
                " VALUES ('ecdict:900000', 'zed', 'en', 'ecdict', 'zed')"
            )
            conn.execute(
                "INSERT INTO headword_variants (variant, language, entry_id)"
                " VALUES ('zed', 'en', 'ecdict:900001')"
            )
            conn.commit()
        finally:
            conn.close()

        entries = await repo.lookup_exact("ZED", Language.EN)
        # Fold branch hits both rows; variant branch re-hits 900001 → deduped.
        assert [e.entry_id for e in entries] == ["ecdict:900000", "ecdict:900001"]

    async def test_inflection_lemma_lookup(
        self, built_db: tuple[Path, SqliteLexiconRepository]
    ) -> None:
        _, repo = built_db
        assert await repo.lookup_lemma_for("perceived", Language.EN) == "perceive"
        assert await repo.lookup_lemma_for("apples", Language.EN) == "apple"
        # Source casing must not matter: forms are stored folded.
        assert await repo.lookup_lemma_for("Walks", Language.EN) == "walk"
        assert await repo.lookup_lemma_for("WALKS", Language.EN) == "walk"
        assert await repo.lookup_lemma_for("zzzunknown", Language.EN) is None

    async def test_language_isolation(self, built_db: tuple[Path, SqliteLexiconRepository]) -> None:
        _, repo = built_db
        # English headword must not surface for a Chinese-direction query.
        assert await repo.lookup_exact("apple", Language.ZH_HANS) == ()

    async def test_long_and_many_sense_records_survive_roundtrip(
        self, built_db: tuple[Path, SqliteLexiconRepository]
    ) -> None:
        # Real-data evidence (2026-12-25): ECDICT definitions reach 12,343
        # chars and entries carry up to 16 senses; lookups must not crash on
        # records beyond the old strict limits.
        db_path, repo = built_db
        long_definition = "x" * 600
        many_senses = "\n".join(f"sense {i}" for i in range(10))
        conn = connect(db_path)
        try:
            conn.execute(
                """
                INSERT INTO entries (entry_id, headword, language, source_id,
                                     part_of_speech, definition_en, meaning_zh,
                                     ipa, pinyin, headword_fold, meta_json)
                VALUES ('test:long', 'longword', 'en', 'ecdict',
                        NULL, ?, ?, NULL, NULL, 'longword', NULL)
                """,
                (long_definition, many_senses),
            )
            conn.commit()
        finally:
            conn.close()

        entries = await repo.lookup_exact("longword", Language.EN)
        assert len(entries) == 1
        assert entries[0].definition_en == long_definition
        assert len(entries[0].meaning_zh) == 10

    def test_extras_land_in_meta_json(self, built_db: tuple[Path, SqliteLexiconRepository]) -> None:
        db_path, _ = built_db
        conn = connect(db_path)
        try:
            row = conn.execute(
                "SELECT meta_json FROM entries WHERE entry_id = 'ecdict:2'"
            ).fetchone()
        finally:
            conn.close()
        assert row is not None
        assert row["meta_json"]
        assert json.loads(row["meta_json"])["tag"] == "web-scrape"

    def test_hash_mismatch_aborts_build(self, tmp_path: Path) -> None:
        cc = tmp_path / "cedict.txt"
        cc.write_text(CC_FIXTURE, encoding="utf-8")
        ec = tmp_path / "ecdict.csv"
        ec.write_text(ECDICT_FIXTURE, encoding="utf-8")
        with pytest.raises(ValueError, match="SHA-256 mismatch"):
            build_database(
                cc_cedict_path=cc,
                ecdict_csv_path=ec,
                out_path=tmp_path / "out.sqlite",
                expected_cc_sha256="0" * 64,
                expected_ec_sha256=_sha256(ec),
            )
