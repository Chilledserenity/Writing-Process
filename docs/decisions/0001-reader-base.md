# 0001 — Reader base: do not extend OpenReader; build on the documented fallback stack

- Status: accepted (30 Dec 2026) · Work package: WP0 · Spec: §5.2–5.4

## Evidence gathered

OpenReader was inspected **statically** from a fresh clone of `richardr1126/openreader`
(commit `262c31ae34bb97d2c033c613bf7009f56a277256`, version 5.8.1, MIT licence, 1,744 files).
It was **not installed or run**: the WP0 hands-on feasibility test (open the fixture PDF, attach an
external narration, highlight from a cue file) was not executed. The project documentation site
could not be reached from the build environment (network policy), so only the repository was read.

| WP0 question | Finding in the repository |
|---|---|
| Local PDF by path, no copy | No. Documents are uploaded/registered into a blob store (S3-compatible or local blobstore) with a database record. The spec requires originals to stay where they are, read-only, referenced by path and hash (ING-01). |
| Externally supplied narration | Not found. Audio is the application's own generated TTS; there is no import path for an existing MP3/M4B with independent timing. |
| Alignment to supplied audio | Whisper-based alignment exists (`packages/compute-worker/src/inference/whisper/align.ts`) but only to time the application's own TTS segments. |
| Architecture fit | pnpm monorepo: Next.js 16 application, authentication (better-auth), object storage, drizzle database layer, separate compute worker. Substantially more infrastructure than a single-user loopback tool needs, and the three-store boundary (source / sandbox / corpus) would have to be retrofitted across it. |
| Licence | MIT — no obstacle. |

## Decision

Use the fallback stack from §5.3: React + TypeScript + Vite + PDF.js in the browser; Python
(FastAPI) local backend; SQLite. Reasons: the two capabilities the project depends on most
(external narration, no-copy source referencing) are absent upstream; adapting the upload/blob/auth
architecture is judged more work and more risk to the data boundaries than building a small
purpose-made reader.

## Consequences and limits of this decision

- The judgement rests on reading code, not on running OpenReader. If a later hands-on trial shows
  the gaps are smaller than they appear, individual ideas (not the architecture) can be borrowed
  under MIT with attribution.
- No OpenReader code is included in this repository.
