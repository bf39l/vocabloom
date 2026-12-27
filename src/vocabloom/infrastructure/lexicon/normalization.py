"""Headword/query normalization rules (plan §7).

- Unicode NFC everywhere; NFKC is deliberately NOT applied globally (selective
  normalization must stay semantically safe per index — plan §7).
- English lookup keys are casefolded; Chinese has no case, so folding is a
  no-op there but harmless and keeps one fold function for all scripts.
"""

from __future__ import annotations

import unicodedata

#: CJK Unified Ideographs + Extension A + Compatibility Ideographs ranges used
#: to recognise Chinese headwords (conservative; enough for both sources).
_CJK_RANGES: tuple[tuple[int, int], ...] = (
    (0x4E00, 0x9FFF),
    (0x3400, 0x4DBF),
    (0xF900, 0xFAFF),
)


def normalize_headword(raw: str) -> str:
    """Trim whitespace and apply NFC — the canonical stored/display form."""
    return unicodedata.normalize("NFC", raw).strip()


def fold_key(word: str) -> str:
    """Normalized lookup key: NFC + trim + casefold (plan §7 exact-then-fold)."""
    return normalize_headword(word).casefold()


def contains_cjk(text: str) -> bool:
    """True when the text contains at least one CJK ideograph."""
    return any(any(low <= ord(char) <= high for low, high in _CJK_RANGES) for char in text)
