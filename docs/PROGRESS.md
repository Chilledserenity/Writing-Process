# Progress and verification record

Last updated: 30 Dec 2026 · Build label: **offline prototype** (per spec §13.1 — no real narration,
no real AI provider and no Windows run have been verified).

## Where everything was run

| | |
|---|---|
| Platform actually used | Linux x86-64 cloud container (4 CPU, 15 GB RAM, no GPU), Python 3.12.3, Node 22.24, headless Chromium via Playwright 1.63 |
| Target platform | Windows desktop — **partly verified** on 30 Dec 2026 (see "Windows run" below). `scripts\test.ps1` has not been run there. |
| Data | Synthetic fixtures only (`fixtures/`). No private or published material was used. |
| AI provider | Mock only (mechanical, no model) plus a loopback protocol stub. No real model was called. |
| Speech recognition | Mock only. faster-whisper is not installed; the model host was unreachable from the build environment. |

## Last verified commands (30 Dec 2026)

| Command | Result |
|---|---|
| `.venv/bin/python -m pytest -q` | **73 passed** (includes 4 text-recognition tests that are skipped where Tesseract is absent) |
| `cd frontend && npm test` (Vitest) | **13 passed** |
| `cd frontend && npm run typecheck` | clean |
| `cd frontend && npm run e2e` (build + Playwright, `--trace off`) | **14 passed** |
| `cd frontend && npm audit` | 0 vulnerabilities |
| `.venv/bin/python scripts/measure_perf.py --pages 300` | see "Measurements" |
| `git diff --check` | clean |
| Fresh `git clone` → venv + `pip install -r requirements.txt` + `npm ci` + `npm run build` → `pytest -q` | setup 12 s; **66 passed** (Linux; confirms the committed files are sufficient) |

## Windows run (30 Dec 2026)

Reported by the researcher; not observed directly by the build agent.

| Item | Result |
|---|---|
| Environment | Windows PowerShell 5.1, Python 3.14, Node 24, Chromium-based browser; project obtained as a branch ZIP (no Git). |
| `scripts\setup.ps1` | Completed: pinned packages installed, UI built, database integrity check passed. |
| `scripts\run.ps1 -Demo` | Application opened on loopback; synthetic sample loaded. |
| Playback and highlight | Sound plays; the highlight follows the spoken sentences (matched track). |
| Ask → sandbox | Paused with the frozen passage shown; mock reply with a verified citation; resume offered at the paused time. |
| Note | Typed note saved with a link to its passage; no sandbox text in the notes list. |
| `scripts\test.ps1` (backend part) | **65 passed, 1 failed.** The failure was a test defect: it used a Linux-only path (`/etc/passwd`), which does not exist on Windows, so the request was refused with 404 instead of the 400/403 the test expected. The application behaved correctly. Test rewritten to be platform-neutral; re-run on Windows pending. The script stopped at this failure, so the frontend unit tests and type check did not run. |
| Reopen at saved position, lock message | Confirmed working after the two interface fixes. |
| `scripts\test.ps1` after the fixes | **All suites passed**: backend 71 passed with none skipped (so the Tesseract tests ran, on the synthetic scan), frontend unit tests 13 passed, type check clean. |
| Not yet done on Windows | the browser test suite, the mismatched track, dictation, backup/restore, relink, real PDF/audio. |

The build agent separately confirmed that the pinned requirements install and all 66 backend tests pass
on Python 3.14 (Linux). Node 24 is verified only by the successful Windows build.

Usability issues seen (not yet fixed): in a narrow window the sandbox input row is partly cut off at the
bottom of the side pane; the sample PDF's forced hyphenation leaves "recog-" on a line of its own
(fixture layout, not a reader fault).

## Work packages

| WP | State | Notes |
|---|---|---|
| WP0 reader-base decision | Done (static inspection only) | `docs/decisions/0001-reader-base.md`. OpenReader was not run. |
| WP1 reader foundation | Implemented, tested on fixtures | Library, registration by path + hash, PDF view, audio transport, metadata, progress, relink. |
| WP2 alignment | Implemented; **accuracy unverified** | Timed-transcript path tested. ASR path written, not run. T04 blocked. |
| WP3 sandbox | Implemented with mock | Frozen anchor, scoped tools, citation checks, cancel, resume. Real provider not run. |
| WP4 notes | Implemented, tested | Typed + dictated (mock engine), drafts, revisions, provenance, search, export, recovery. |
| WP5 pilot | Partly done | Docs, security review, measurements done in container. Windows run and user walkthrough outstanding. |
| WP6–WP9 (V2/V3) | Not started | |

## Acceptance tests T01–T16

Status vocabulary from the spec: PASS / FAIL / BLOCKED / NOT RUN. Every PASS below is on **synthetic
fixtures in the Linux container** unless stated; parts not covered are listed, not implied.

| Test | Status | Evidence | Not covered |
|---|---|---|---|
| T01 import, metadata, labels, hashes, no copy | PASS | `tests/test_library_api.py::test_T01_*`, `test_ING01_*` | MP3 metadata tags are not read. |
| T02 play/pause/seek/speed/restart, relink | PASS | `test_T02_*`; e2e "T02 position, speed and paused state survive a reload", "T02 closing the tab" (restore within 250 ms asserted; tab-close worst case 5 s periodic checkpoint) | Process kill / power loss not simulated. |
| T03 streaming and layout geometry | PASS (synthetic) | `test_T03_*` (Range bytes exact; 48 MB file hashed and served with < 8 MB extra memory); e2e "T03 highlight geometry" (two-column, cropped, rotated at 3 zoom levels; checked against PDF.js text layer and against rendered ink) | 300 MB file and real scanned book: NOT RUN. **Human inspection of complex geometry required by §6.4: NOT RUN.** |
| T04 real 5–10 min narration, ≥30 labelled boundaries | **BLOCKED** | — | Needs a real PDF + narration from the researcher and a speech-recognition run. Nothing measured. |
| T05 repeated phrase, omissions, insertions, mid-book start | PASS (synthetic) | `tests/test_alignment.py` (all 4 deliberate gaps reported, no cue inside them, repeated phrase resolved); e2e "T05 mismatched narration" | Only via timed transcript, not via recognition of the audio. |
| T06 native/scanned/blank/page-spanning | PASS (synthetic) | `tests/test_text_extraction.py`; `tests/test_ocr.py` (4 tests, Tesseract 5.3.4 on Linux: a simulated 4-page scan is read, words within 6 pt of their true position, narration aligns with > 95 % of spoken words matched; without Tesseract the same pages are reported unread); e2e search shows "1 page(s) could not be searched" with recognition off | Real library scan: NOT RUN. Windows Tesseract: NOT RUN. Correction of recognised text is not built. A corrupt ("failed") page is not in the fixtures. |
| T07 seek to text, manual cue, replace audio, cache | PASS | `test_T07_*`, `test_alignment_preview_*` | "Play from selection" button in the UI is not covered by an automated test. |
| T08 ask, freeze, browse, cancel, resume exact | PASS (mock) | `tests/test_sandbox.py::test_T08_*`; e2e "T08 ask -> discuss -> browse -> resume" (resume within 250 ms asserted); e2e mic test | Spoken replies (browser speech synthesis) not exercised: headless Chromium has no voices. |
| T09 evidence IDs, fake quote/page/ID, scope | PASS (mock) | `test_T09_*`; e2e "T09 fabricated citations are visibly rejected" | Behaviour of a real model unknown. |
| T10 voice opt-in, push-to-talk, provider failure | PASS for failure/none/cloud-gate/budget paths (mock) · **BLOCKED** for real voice | `test_T10_*`, `test_entering_note_mode_*`; e2e "T10 provider failure leaves reading usable" | Push-to-talk through the UI and any real speech/voice provider: NOT RUN. |
| T11 sentinel, raw transcript, revisions, write rejected | PASS (mock engine) | `tests/test_notes.py::test_T11_*`, `test_model_tool_surface_*`; e2e "T11/T12 typed note…", mic test | Real dictation accuracy unknown. |
| T12 ephemeral sandbox, draft recovery | PASS | `test_T12_*`; e2e checks localStorage, sessionStorage, IndexedDB, Cache Storage, export | — |
| T13 injection, paths, origin, token, no leakage | PASS | `tests/test_security.py` (9 tests), `test_architectural_boundary_*` | No packet capture; socket guard + CSP + static scan instead. Injection tested with a scripted mock, not a real model being persuaded. |
| T14 backup, restore, relink, export | PASS | `test_T14_*`, `test_T02_missing_source_*`, `test_provenance_labels_*` | — |
| T15 performance, keyboard, failure handling | PASS for what was measured · NOT RUN for the rest | "Measurements" below; e2e keyboard test | Reference Windows machine, disk-full, 300 MB PDF, screen reader: NOT RUN. |
| T16 unassisted user walkthrough | NOT RUN | — | Needs the researcher. |

## Measurements (synthetic; container, not the reference machine)

| Quantity | Result | Target |
|---|---|---|
| Highlight change vs cue table, 0.75× / 1× / 1.5× | max lag 16–47 ms over two runs (2 changes each) | — (this is UI lag, **not** alignment accuracy) |
| Resume after sandbox / after note | within 250 ms (asserted) | 250 ms |
| Restore after reload | within 250 ms (asserted) | 250 ms |
| Audio paused after pressing Ask | ≤ 125 ms including test-harness overhead | 200 ms |
| 300-page text PDF (162,300 words): extraction | 35.0 s total, 117 ms/page, background job | — |
| First 64 kB of PDF served | 19 ms | first page < 3 s |
| Page word boxes request | 30 ms median | — |
| Search within the 300-page document | 399 ms median | — |
| Note draft + confirm | 18 ms median, 20 ms max | < 1 s |
| Backup | 61 ms (42 MB source database) | — |
| Backend peak memory during the above | 203 MB | — |
| Matched fixture alignment coverage | 99.3 % of eligible words (289/291); 21 matched + 2 uncertain cues | ≥ 95 % (target applies to real narration) |

## Requirements traceability (V1)

| Requirement | Where | Verified by |
|---|---|---|
| RD-01 file choice, metadata confirm | `Library.tsx`, `library.py::register/update_metadata` | T01 tests |
| RD-02 follow highlight | `PdfView.tsx`, `Workspace.tsx::syncClock` | e2e §6.4, T03, T05 |
| RD-03 speed, seek, tracks, replay option, saved position | `Workspace.tsx`, `library.py::save_progress` | T02 tests; the replay-sentence option has no automated test |
| RD-04 ask → pause + frozen anchor | `controller.ts`, `library.py::describe_anchor` | T08 tests |
| RD-05 independent note mode, one microphone | `controller.ts`, `mic.ts`, server mode check | T11, mic e2e, state-machine storm test |
| RD-06 resume by button/key/spoken phrase in dialogue | `controller.ts::isResumeCommand` | unit tests; spoken phrase via real ASR NOT RUN |
| ING-01 path + SHA-256, aliases, relink | `library.py` | T01, T02 |
| ING-02/03 per-page extraction, statuses, canonical order | `workers/extraction.py` | `test_text_extraction.py` |
| ALN-01–04 alignment, cache, preview, gaps | `workers/alignment.py`, `library.py` | `test_alignment.py`, T07; ASR path NOT RUN |
| ALN-05 geometry contract | `extraction.py::to_user_space`, `PdfView.tsx::vrect` | e2e T03 |
| AI-01–03 scoped session, behaviour contract, verified citations | `sandbox.py`, `retrieval.py` | T08, T09 (mock) |
| AI-04 voice turns | `SandboxPane.tsx`, `mic.ts`, `/api/sandbox/{id}/transcribe` | API-level only; real voice BLOCKED |
| NOTE-01/02 note service, search, drafts | `notes.py`, `NotesPane.tsx` | T11, T12, filters test |
| BND-01–04 | `docs/decisions/0003-three-stores-boundary.md` | T11, T12, boundary tests |
| SEC-01–04 | `docs/SECURITY.md` | T13 |
| NFR-01 responsiveness | — | Measurements (container only) |
| NFR-02 recovery | jobs `interrupted`, relink, provider failure, draft recovery | T02, T10, T12; disk-full NOT RUN |
| NFR-03 accessibility | labelled controls, keyboard map, text status chips, theme/size, separate volumes | keyboard e2e only; screen reader and contrast audit NOT RUN |
| NFR-04 maintainability | pinned deps, migrations, ADRs, scripts | this file |
| NFR-05 cost | token caps, no automatic retries | T10 budget test |

## Defects found by the tests and fixed

- A read-only SQLite handle could still `ATTACH` another database file → authoriser now denies it.
- A whole drive (`/`, `C:\`) could be approved as a library folder → refused.
- Text layer was not rotated on `/Rotate` pages, so text selection there was misplaced → fixed.
- Microphone could stay claimed when an AI request began → state machine now releases it.
- Coincidental word matches produced false cues in unrelated audio → density filter.
- Rotated pages: width and height were swapped when passed to the layout code, which put recognised
  text in the wrong place on sideways scans → fixed; covered by `test_open_book_scan_*`.
- File picker: the current folder path was blank and opening a subfolder failed, because the server's
  reply overwrote the selected library folder in the page state → fixed; covered by a browser test.

## Known limitations

- Alignment accuracy on human narration is unknown (T04).
- Without a timed transcript or the optional speech-recognition install, a track can be played and
  positioned but not highlighted.
- "Explore" search is lexical and single-document. V2 exhaustive/systematic search does not exist yet.
- Spoken AI replies use the browser's local voices only; none were available to test.
- The mock interlocutor is a test device. It does not answer questions.
- Layout heuristics are tuned to the fixtures; real scholarly layouts may be misordered.
- Tags are lower-cased.
- Text recognition: facing pages in one image are split at the fold and read left then right. One real
  7-image open-book scan supplied by the user was read in this session (all images `ocr_ok`, 94-96 %
  confidence; narration generated from the same scan in the generator's tone-only mode matched 2,930 of
  3,002 spoken words; highlight position checked by eye on two screens). That file is private and is not
  in the repository, so this result is not reproducible from the fixtures. Not handled: sideways pages
  without a rotation flag, library watermarks, languages other than English, correcting misread words.
  Small page numbers at the foot of a scanned page may be missed, so printed page labels can be absent.

## Books of several PDFs (decision 0008) — 2026-12-31

Entries can be grouped into one ordered book ("Add another PDF to this book"); parts keep their own pages,
narration and notes. Run in the Linux container on synthetic fixtures: `pytest -q` 74 passed (one new test,
`test_book_groups_separate_chapter_pdfs_in_order`); Vitest 13 passed; type check clean; `npm run e2e`
15 passed (one new browser test: add a second PDF to a book, step between parts). Not yet run on Windows.

Also from the user's Windows desktop (real voice, real scan, reported by screenshot, not reproducible from
fixtures): narration generated in the user's cloned voice for a 7-image open-book scan played with the
highlight following across the page fold; chapter 1 aligned 88 % with 9 gaps. Chapter 2 of the same scan
showed 9 %. Explained 2027-01-01: that figure was the share of the whole PDF's words the track covers
(304 of 3,316), not match quality; reproduced in the container, where 349 of 366 spoken words matched. The
Library and reading screen now show the share of spoken words matched, with the coverage in the report.

## Removing entries (decision 0009) — 2026-12-31

"Remove" on a narration track and "Remove from library" on a card delete library records only; files and
notes are kept. Linux container, synthetic fixtures: `pytest -q` 75 passed (new:
`test_removing_a_library_entry_keeps_files_and_notes`); Vitest 13 passed; type check clean; `npm run e2e`
16 passed (new browser test covering the confirmation, decline and accept paths). Not yet run on Windows.

### Play button beside each recording (decision 0010)

Requested by the user. Each recording on a library card has a Play button that opens the PDF, selects
that recording and starts it, from the saved place in that recording or from its start. Reloading and
"Continue reading" still restore paused (RD-03). Container results (fixture data): `tsc --noEmit` clean;
Vitest 13 passed; `npm run e2e` 17 passed (new test: second recording starts from the library button,
first recording resumes at its saved place and plays, a reload afterwards is paused); `pytest -q`
75 passed (backend unchanged). Not yet run on Windows. Not tested with real narration.

## Blockers and what would clear them

1. **T04** — one representative PDF chapter and its matching narration (5–10 minutes is enough;
   a transcript is optional), plus permission to install faster-whisper and download its weights.
2. **Real dialogue (T09/T10 on a model)** — a provider choice and key configured locally in `.env`
   (never pasted into chat), with explicit cloud opt-in, or a local model server on loopback.
3. **Windows** — setup and the demo now run; still to do: `scripts\test.ps1` on the desktop.

## Next concrete action

Run `scripts\test.ps1` on the Windows desktop and report any failure; then supply the
chapter and narration for T04. Next work package after V1 verification: WP6 (library scan and
exhaustive lexical search).
