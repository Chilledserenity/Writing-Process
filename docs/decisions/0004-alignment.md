# 0004 — Alignment approach

- Status: accepted for the offline prototype (30 Dec 2026) · Spec: §6.2–6.4, ALN-01–05

## Decision

Alignment is **text-to-text**: a sequence of timed words from the narration is matched to the canonical
token sequence of the document. Timed words come from one of two sources:

1. **A timed transcript supplied with the audio** (`isre-timed-transcript/1`: segments or words with
   start/end times). Segment-level times are spread across words only for matching; cues are emitted at
   sentence/phrase level and labelled with the timing basis.
2. **Local speech recognition of the actual recording** (faster-whisper with word timestamps), optional
   install. *Implemented but not yet executed* — see PROGRESS.

Matching: unique n-gram anchors (5, 3, 2 words) with a longest-increasing-subsequence filter, recursion
between anchors, a capped Needleman–Wunsch pass for small gaps, and a density filter that discards
isolated coincidental matches. Numerals are matched in digit and word form; hyphenated line breaks are
joined in the normalised view only.

Honesty rules built into the output:

- A sentence becomes a cue only if enough of its words were matched; weaker matches are stored as
  `uncertain` and drawn differently. Unmatched text and unmatched audio are stored as gaps
  (`skipped_text`, `audio_only`) and listed in the alignment report before use.
- **No interpolation across gaps.** During an audio-only span nothing is highlighted and the interface
  says alignment is unavailable; audio continues.
- The only clock is the media element's `currentTime`; there is no independent timer to drift.
- Runs are cached by a key over document hash, extraction revision, audio hash, range, engine, settings
  and mapping version. Replacing or changing the audio retires the alignment and the saved position.
- The user can pair the current audio time with a selected sentence (manual cue); earlier runs are kept.

## Not done

- True forced alignment (acoustic model against known text) was not implemented; if recognition-based
  word times prove too coarse on real narration, this is the next option to evaluate.
- Accuracy against the §6.4 targets is **unmeasured**: it needs a real narration and ≥30 independently
  labelled boundaries (T04).
