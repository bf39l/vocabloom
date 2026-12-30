-- Lexical pack schema v1 (plan §7, §12).
-- The lexical database is a versioned, read-only distributed artifact; user
-- state lives in a separate writable application database.

CREATE TABLE IF NOT EXISTS schema_version (
    version         INTEGER PRIMARY KEY,
    applied_at_utc  TEXT NOT NULL
);

CREATE TABLE entries (
    entry_id        TEXT PRIMARY KEY,           -- deterministic: "<source>:<line/row number>"
    headword        TEXT NOT NULL,              -- canonical form as published by the source
    language        TEXT NOT NULL CHECK (language IN ('en', 'zh-Hans', 'zh-Hant')),
    source_id       TEXT NOT NULL CHECK (source_id IN ('cc-cedict', 'ecdict')),
    part_of_speech  TEXT,
    definition_en   TEXT,
    meaning_zh      TEXT,                       -- newline-joined senses; repository splits into tuple
    ipa             TEXT,                       -- single phonetic representation as published
    pinyin          TEXT,
    headword_fold   TEXT NOT NULL,              -- NFC + casefold lookup key (plan §7)
    meta_json       TEXT                        -- source-specific extras (tag/collins/frq/lemma…)
);

CREATE INDEX idx_entries_fold_lang     ON entries(headword_fold, language);
CREATE INDEX idx_entries_headword_lang ON entries(headword, language);
CREATE INDEX idx_entries_source        ON entries(source_id);

-- Normalised lookup variants (CC-CEDICT traditional/simplified pairs; casefolded
-- English forms). Only folded keys are stored; exact-case matching uses entries.headword.
CREATE TABLE headword_variants (
    variant   TEXT NOT NULL,
    language  TEXT NOT NULL,
    entry_id  TEXT NOT NULL REFERENCES entries(entry_id),
    PRIMARY KEY (variant, language, entry_id)
);

-- English lemma/inflection mapping from ECDICT's exchange field.
-- kind codes per ECDICT README: p=past, d=past participle, i=present participle,
-- 3=third person singular, r=comparative, t=superlative, s=noun plural.
CREATE TABLE inflections (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    lemma           TEXT NOT NULL,              -- headword this form inflects from
    language        TEXT NOT NULL,
    inflected_form  TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN ('p', 'd', 'i', '3', 'r', 't', 's')),
    entry_id        TEXT REFERENCES entries(entry_id)
);

CREATE INDEX idx_inflections_form ON inflections(inflected_form, language);
CREATE INDEX idx_inflections_lemma ON inflections(lemma, language);
