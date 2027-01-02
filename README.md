# Interactive Scholarly Reading Environment (ISRE)

A local-first reading tool: open a PDF you own, listen to a narration you supply while the text is
highlighted in step, pause to question a passage with an AI in a throw-away sandbox, record your own
notes separately, and resume at the exact position.

**Status: offline prototype.** Work packages WP0–WP4 are implemented and pass their automated tests
on synthetic fixtures; WP5 is partly done. Not yet verified: alignment accuracy on real narration,
any real AI provider, real speech recognition, and running on Windows. The full record, test by
test, is in [`docs/PROGRESS.md`](docs/PROGRESS.md). Requirements: [`PROJECT_SPEC.md`](PROJECT_SPEC.md).

> Built and tested in a Linux container. On Windows, setup and the demo have been run once
> (Python 3.14, Node 24); the test script has not yet been run there. Without Git, download the
> branch as a ZIP from GitHub, unpack it, and run the commands from inside the unpacked folder.

## What it does today

- **Library** — approve folders, register PDFs *by path* (nothing is copied or modified; SHA-256
  identity; moved files can be relinked), confirm bibliographic details, attach narration tracks.
- **Reader** — PDF.js page view, audio transport (speed, seek, tracks, separate volume), sentence
  highlight that follows the audio clock, physical and printed page labels, position restored paused.
- **Alignment** — from a timed transcript (tested) or local speech recognition (optional install, not
  yet run). Unmatched text and unmatched audio are reported as gaps; nothing is highlighted on a guess.
- **AI sandbox** — in memory only. Frozen reading anchor, four read-only evidence tools, citations and
  quotations verified against the source, cancel, resume exactly where you paused.
- **Notes** — typed or dictated, only by your explicit action; original wording and every revision
  kept; provenance labels; search, filters, Markdown/JSON export. The AI cannot write notes.
- **Backup/restore** — databases plus a manifest of original files and hashes.

- **Scanned pages** — pages that are pictures of text are read on this computer with Tesseract, if it is
  installed, and marked as recognised text. Without Tesseract they are reported as unread, never as searched.

Not built yet: multi-book search, exhaustive/systematic search (V2), concept network and document
assembly (V3).

## Requirements

- Python 3.12–3.14 and Node.js 22 or 24 on PATH. No administrator rights needed.
- A Chromium-based browser or Firefox.
- Optional: `pip install -r requirements-asr.txt` for local speech recognition (downloads model weights).

## Windows (PowerShell)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1     # virtual env, pinned packages, UI build
scripts\run.ps1 -Demo                                           # http://127.0.0.1:8765 with the synthetic sample
scripts\run.ps1                                                 # normal start (settings from .env, if any)
scripts\test.ps1                                                # pytest + vitest + type check + git diff --check
scripts\setup.ps1 -WithE2E ; scripts\test.ps1 -E2E              # adds the browser tests
scripts\backup.ps1 -Dest E:\ISRE-backups
```

## Linux / macOS

```bash
scripts/dev.sh setup
scripts/dev.sh run --demo        # or: scripts/dev.sh run
scripts/dev.sh test --e2e
scripts/dev.sh backup /path/to/backups
```

## Try it (two actions from the home screen)

1. Start with `-Demo` / `--demo`, open `http://127.0.0.1:8765`.
2. Click **Load synthetic sample**, then **Play**.

Then try **Ask** (pauses, freezes the position, opens the sandbox — in demo mode the "interlocutor" is
a mechanical mock that only quotes retrieved passages), **Note**, and **Return to narration**. The
second track is deliberately mismatched to show how gaps are reported. Keys: Space play/pause; the ⌨
button lists and remaps the rest; Esc cancels.

## Your own material

1. In the library, add a folder that contains your PDFs/audio (a specific folder, not a whole drive).
2. Choose a PDF, check the proposed title/author/year and confirm.
3. Add a narration file (MP3, M4A/M4B, WAV, FLAC, OGG). For highlighting, either supply a timed
   transcript next to it, or install the optional speech recognition and set `ISRE_TRANSCRIBER=faster_whisper`.
4. Read the alignment report before relying on the highlight.

A timing file saved beside the audio is found without being chosen: `<name>.transcript.json` in the same
folder, or `timing/<name>.json` (the layout a narration generator can write, one per chapter). In the
audio picker, "Add all N audio files in this folder as chapters" attaches a whole audiobook folder in
name order; files already attached are skipped, and files without timing play without highlighting.

Timed transcript format (`.json`): `{"format": "isre-timed-transcript/1", "segments": [{"text": "…",
"start_ms": 0, "end_ms": 4200}, …]}` — segments may be sentences or single words.

### Books that come as several PDFs

If a book is supplied as one PDF per chapter, keep the chapters together: on the first chapter's card in the
Library, choose **Add another PDF to this book** and pick the next PDF. It is listed as "Part 2 of 2" under the
same heading, with its own pages and its own **Add narration**. Parts can be reordered ("Move earlier") or
taken out ("Remove from book"). While reading, the "Part n/N" control beside the title steps to the previous
or next part. The PDFs themselves are never joined or changed (decision 0008).

## Playing one recording straight from the library

Each recording on a library card has a **Play** button. It opens the PDF and plays that recording:
from where you last stopped it ("Play · 0:20"), or from its start. "Continue reading" still opens the
document paused at the recording you used most recently.

## Removing things from the library

- **Remove** beside a narration track forgets that track: its matching to the pages and your place in it.
- **Remove from library** on a card forgets the entry: page text, narration matching and reading positions.

Both ask first. Neither deletes or changes any file: the PDF and the audio stay where they are and can be added
again. Notes are kept, with the citation details saved when they were made (decision 0009).

## Scanned PDFs

Install Tesseract once (Windows: `winget install UB-Mannheim.TesseractOCR`; it is found automatically in
`C:\Program Files\Tesseract-OCR`). Pages that already carry a text layer are not re-read. A document added
before Tesseract was installed shows a "Read scanned pages" link on its library card. `ISRE_OCR=off`
switches recognition off; `ISRE_TESSERACT` sets the program path. Nothing leaves the computer.

## Configuration

Copy `.env.example` to `.env` (git-ignored). With no `.env` the application is fully offline.
AI dialogue needs `ISRE_PROVIDER=openai_compatible` plus a base URL and model; any non-loopback URL
counts as cloud and additionally needs `ISRE_CLOUD_OPT_IN=yes` and a per-session acknowledgement.
Put keys only in `.env` or the environment — never in chat, code or commits.
See [`docs/SECURITY.md`](docs/SECURITY.md) for exactly what is and is not transmitted.

## Where data lives

`%LOCALAPPDATA%\ISRE\data` on Windows (`~/.local/share/isre/data` elsewhere), or `ISRE_DATA_ROOT`:

| Folder | Contents |
|---|---|
| `library/source.sqlite` | paths, hashes, extracted text, cues, reading position |
| `corpus/corpus.sqlite` | your notes and their history — separate file, separate service |
| `note-audio/` | voice recordings you chose to keep |
| `sandbox-exports/` | AI dialogues you explicitly saved (labelled, never mixed with notes) |
| `backups/` | output of the backup command |

Your PDFs and audio are never copied here. Restore: `python -m backend.app.cli restore --from <backup> --data-root <new empty folder>`.

## Tests

All tests use the synthetic fixtures, the mock provider and no network (a socket guard enforces it).

| Command | What it covers |
|---|---|
| `python -m pytest -q` | backend unit + integration: extraction, alignment, library, sandbox, notes, security, backup (75 tests) |
| `npm test` (in `frontend/`) | playback/mode state machine (13 tests) |
| `npm run typecheck` (in `frontend/`) | TypeScript |
| `npm run e2e` (in `frontend/`) | builds the UI, starts a throw-away backend on port 8799, runs 13 browser tests in Chromium |
| `python scripts/measure_perf.py` | backend timings on a generated 300-page PDF |
| `git diff --check` | whitespace errors |

A passing mock test says the plumbing works. It says nothing about a real model, real speech or
real narration; those are tracked as BLOCKED/NOT RUN in `docs/PROGRESS.md`.

## Layout

```
backend/app/        API, library, retrieval (read-only), sandbox, notes, backup, CLI
backend/workers/    extraction, alignment, transcription
backend/migrations/ versioned SQL for the two databases
frontend/src/       React UI; controller.ts is the playback/mode state machine
frontend/e2e/       Playwright tests
tests/              pytest suites
fixtures/           synthetic PDFs and narration (see fixtures/README.md)
scripts/            setup/run/test/backup (PowerShell), dev.sh, fixture and performance scripts
docs/               PROGRESS.md, SECURITY.md, decisions/
```

`index.html` in the repository root predates this project and is unrelated to it; it was left untouched.
