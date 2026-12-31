# 0009 — Removing entries and narration from the library

**Status:** accepted (user request). **Date:** 2026-12-31.

## Context
There was no way to take a PDF or a narration track out of the library, so mistakes and trial imports stayed.
The specification forbids silently deleting originals, notes or historical anchors (§10.3) and requires
deliberate, confirmed destructive actions.

## Decision
- `DELETE /api/tracks/{id}` removes one narration track's records: alignment runs, cues, gaps, manual anchors,
  reading position.
- `DELETE /api/documents/{id}` removes one entry's records: versions, path aliases, extraction (pages, blocks,
  sentences, tokens), all its tracks as above, reading anchors.
- **No source file is deleted, moved or modified.** The reply lists the files left untouched.
- **Notes are never removed.** They live in the separate corpus database with a citation snapshot and remain
  readable; the reply reports how many notes were made on the removed entry.
- Refused with `409 busy` while a job for the entry is queued or running.
- The interface asks for confirmation and states what is and is not affected.

## Consequences
- Adding the same PDF again creates a new entry; text is extracted and narration matched afresh.
- Notes made on a removed entry keep their citation but are no longer linked to a live page position, the same
  state as a note whose source file has gone missing.
