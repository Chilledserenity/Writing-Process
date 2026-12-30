# 0006 — Timing files from generated narration

Date: 30 Dec 2026. Status: accepted (implementation choice within WP2; no mandatory requirement changed).

## Context

The narration to be followed is produced by a separate local text-to-speech program that voices a
chapter in short pieces and joins them. That program knows the text and the sample position of every
piece at the moment it writes the audio. Recovering the same information afterwards by speech
recognition is slower and less accurate.

## Decision

1. The generator writes one timing file per chapter in the existing `isre-timed-transcript/1` format
   (one segment per voiced piece: text, start, end), saved as `timing/<audio name>.json` beside the audio.
   No new format was introduced.
2. When narration is attached without an explicit transcript, the reader looks for
   `<name>.transcript.json` beside the audio, then `timing/<name>.json`. The file must be inside an
   approved folder; otherwise it is ignored.
3. `POST /api/documents/{id}/tracks/folder` attaches every audio file in one approved folder as a
   chapter track in natural name order and queues alignment for those with timing. Re-running it adds
   nothing twice. Tracks without timing are attached but not aligned; nothing is guessed.

## Evidence

- The generator, run in its tone-only test mode on the synthetic sample PDF, wrote 13 segments for a
  113 s chapter. Attached here, alignment matched 291 of 291 spoken words (coverage 94 % of eligible
  text; the unspoken title page is reported as one skipped-text gap). Not run with a real voice model.
- A piece usually holds one to three sentences. The first sentence of a piece gets an exact start; later
  sentences in the same piece are placed proportionally and marked **uncertain** (10 of 23 cues).
- One chapter of 6,000 words aligned against a synthetic 120,000-word book in 1.5 s with no match
  outside the chapter, so page ranges need not be entered by hand. Synthetic text, not a real book.

## Limits

- The generator extracts text itself (with OCR for scans); the reader uses the PDF text layer. A scanned
  PDF with no text layer has nothing to highlight until OCR is added to the reader (later work package).
- Audio generated before this change has no timing file. It needs either regeneration or the speech
  recognition path, which is still not run.
- T04 (timing accuracy on real narration) remains BLOCKED until measured on real audio.
