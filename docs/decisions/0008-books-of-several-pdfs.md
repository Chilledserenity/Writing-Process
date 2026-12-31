# 0008 — Books supplied as several PDF files

**Status:** accepted (user request). **Date:** 2026-12-31.

## Context
A library entry is one PDF, and narration tracks are aligned against that PDF's pages. Some books arrive as
one PDF per chapter. Each then became an unrelated library card, and there was no way to keep the chapters
of one book together or to move from one to the next while reading.

## Decision
Group, do not merge. Two columns on `document` (`book_title`, `book_seq`, migration `0002_book.sql`) record
that entries belong to one book and in what order.

- Each PDF stays its own document: own hash, pages, extraction, narration tracks, alignment, notes and anchors.
  Nothing already extracted or aligned is redone, and no source file is copied, joined or modified.
- Library: "Add another PDF to this book" on any card registers the chosen PDF and places it last in that
  card's book (the book takes the first entry's title unless one is given). Parts are listed in order under
  one heading, with "Move earlier" and "Remove from book". The book title can also be set under "Edit details".
- Reading screen: "Part n/N" with previous/next buttons; at the end of a part's last narration track a message
  names the next part. Moving to the next part is a user action; playback does not start by itself.

## Rejected
- **Merging the PDFs into one file**: violates the read-only, no-copies rule for sources and would invalidate
  hashes, anchors and alignments.
- **A virtual concatenated document** (continuous page numbering across files): touches every page-indexed
  table and API for little gain over ordered parts.

## Limits
- Search and the AI sandbox work within the open part, not across the whole book.
- Notes are attached to the part they were made in.
- Books are matched by exact title; two different books with the same title would be shown as one.
