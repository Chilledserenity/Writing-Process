# 0002 — Runtime stack, PDF text extraction and OCR position

- Status: accepted (30 Dec 2026) · Spec: §5.3, §6.1, ING-02/03, ALN-05

## Decisions

1. **Backend: Python 3.12, FastAPI + uvicorn, standard-library `sqlite3`.** One process, bound to
   127.0.0.1. Long work (extraction, alignment) runs in a single background worker thread with
   persisted job status, cancellation and "interrupted" recovery after a restart.
2. **Frontend: React 19 + TypeScript + Vite, PDF.js 6 for rendering.** The built UI is served by the
   backend from the same origin; no development server or Node.js is needed at run time.
3. **Text and geometry: pdfplumber 0.11 (pdfminer.six), MIT.** PyMuPDF was not used because its AGPL
   licence would constrain any later distribution. pdfplumber reports positions in display space
   (top-left origin, rotation applied); `backend/workers/extraction.py::to_user_space` converts them
   to the stored contract: **PDF user space, points, bottom-left origin of the unrotated MediaBox,
   `[x0, y0, x1, y1]`**. The browser maps them with the PDF.js viewport, so zoom, rotation and crop
   are handled in one place.
4. **Reading order is heuristic**: gutter detection for two columns; running heads, footnotes,
   captions and references are classified by position/size and kept searchable but excluded from
   narration matching; a page's footnotes are deferred to the next sentence boundary so a sentence
   that crosses a page stays whole.
5. **OCR is deferred.** Pages with no usable text layer are stored as `needs_review` (image present)
   or `no_text_confirmed` (blank) and are shown as unsearchable/unalignable in the UI and in search
   results. Nothing is guessed. This is the "visibly unsupported" option the spec allows for the pilot (T06).
6. **Python 3.12 rather than the newest release**, for the widest availability of pre-built wheels
   (notably the optional speech-recognition stack on Windows).

## Known limits

- Layout heuristics are tuned on synthetic fixtures. Complex real layouts (marginalia, multi-level
  footnotes, three columns, tables) are untested and may be ordered or classified wrongly.
- Superscript note markers are detected by size/position; unusual typography may defeat this.
- Bundle size (725 kB JS + 1.27 MB PDF.js worker) is acceptable for loopback use; not optimised.
