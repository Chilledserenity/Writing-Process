# 0003 — Enforcing the source / sandbox / corpus boundary

- Status: accepted (30 Dec 2026) · Spec: §3 (BND-01–04), §7, SEC-04

## Decision

The three environments are separated physically and by capability, not by convention:

| Environment | Storage | Who can write |
|---|---|---|
| Source library | `data/library/source.sqlite` (paths, hashes, extraction, cues, progress). Original PDFs/audio stay where they are and are opened read-only. | Library service only (user actions and jobs). |
| AI sandbox | Process memory only. Dropped on end, on 30 minutes' idleness and on exit. | — |
| Personal corpus | `data/corpus/corpus.sqlite` (notes, revisions, tags, anchors with a citation snapshot). | Notes service only, and only while the server-side mode is `note_recording`/`note_review`. |

Mechanisms:

- `backend/app/sandbox.py` and `retrieval.py` import nothing from the notes, backup, library or server
  modules (checked by an AST test). The sandbox is constructed with a `Retrieval` object whose database
  handle is opened `mode=ro` with `PRAGMA query_only` and an authoriser that denies `ATTACH`; `Retrieval`
  refuses a writable handle.
- The model-facing surface is exactly four read-only tools (`get_anchor_context`, `search_evidence`,
  `get_evidence`, `get_neighbourhood`). Any other tool name is rejected, counted and reported to the user.
  There is no note-write, filesystem, shell or playback tool to call.
- The corpus schema has `CHECK(authorship='user')` on notes and `CHECK(editor='user')` on revisions.
- A sandbox reply can be kept only through an explicit "save AI dialogue" action with a confirmation;
  it is written to `data/sandbox-exports/` under a heading that says it is not a research note. Note
  export has no code path to sandbox content.
- Text the user pastes from an AI must be labelled `external_ai_excerpt`; such notes are left out of
  exports unless explicitly included.
- No automatic summaries, links, highlights or rewrites exist anywhere in the application.

## Consequences

- "Saving something the assistant said" is deliberately awkward: the user must retype or paste it and
  choose a provenance label.
- Cross-database queries (e.g. notes joined to live source metadata) are not possible; each note carries
  a snapshot of its citation instead, which also keeps notes meaningful if the source is moved or removed.
