"""Anki interchange readers/writers (clean-room interop, user request 2026-12-28).

Reads .apkg containers (zip with collection.anki21b = zstd-compressed SQLite or
legacy collection.anki2) and writes legacy-format apkg files. Only structural
facts about the container are used; no Anki code or schema blobs are copied into
this MIT codebase.
"""
