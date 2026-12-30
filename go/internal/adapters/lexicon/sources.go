// Pinned lexical source artifacts (plan §7, docs/data-licenses.md).
//
// Paths are repo-root-relative (the build/download CLIs resolve the repo root
// and join). Hashes are the single source of truth — the build FAILS on
// mismatch; never edit these to accommodate a changed download without
// re-verifying redistribution rights.
package lexicon

// Pinned source file paths (repo-root relative).
const (
	CCEDICTFile = "data/cc-cedict/cedict_1_0_ts_utf-8_mdbg.txt"
	ECDICTFile  = "data/ecdict/ecdict.csv"
)

// Pinned SHA-256 hashes of the source files (CC-CEDICT retrieved 2026-12-29;
// ECDICT immutable revision).
const (
	CCEDICTSHA = "5c3a87bda29f9bfe7e8a271739df578e4f130b029b2ba1da9560ec74087466b8"
	ECDICTSHA  = "d1ecbdf9ee2b920afb6f430ca6b6bb9f559588cf0dff86e04bd255f9390843cc"
)

// Pinned download URLs (immutable ECDICT revision; rolling CC-CEDICT export).
const (
	CCEDICTURL = "https://www.mdbg.net/chinese/export/cedict/cedict_1_0_ts_utf-8_mdbg.txt.gz"
	ECDICTURL  = "https://raw.githubusercontent.com/skywind3000/ECDICT/39cfb9672c0906b63569e0453c2e6abfb9ab182a/ecdict.csv"
)
