# 0007 — Text recognition for scanned pages: local Tesseract program

Date: 30 Dec 2026. Status: accepted. Supersedes the "no OCR in this pilot" part of 0002.

## Context

The user's priority is follow-along highlighting on scanned books. The specification's recommended
stack names Docling with local models for complex pages and OCR (§5), and allows OCR to be deferred
for the pilot (T06). Docling needs model weights from a host the build environment cannot reach, so
it could not be run or tested here. The user's computer already has the Tesseract program installed,
and the program that generates the narration reads scanned pages with the same engine and settings,
so the recognised words on both sides agree closely.

## Decision

- Image-only pages are rendered at 300 dpi and read by the Tesseract command-line program
  (`--psm 1`, English, TSV output). It is called as a separate process; no Python OCR package and no
  new pinned dependency is added. Rendering uses pypdfium2, already installed with pdfplumber.
- Only pages with no text layer are recognised. Pages with a text layer, including scans that
  already carry one, are left as they are.
- Word boxes are converted to the same PDF user-space geometry as native text, then pass through the
  same layout, role and sentence code.
- Page status is `ocr_ok`, or `needs_review` when mean word confidence is under 75 % or reading order
  is uncertain; the reason text says the words were recognised from the image. Words under 30 %
  confidence and sideways text are dropped.
- Tesseract absent or `ISRE_OCR=off`: pages stay `needs_review` and are counted as unsearchable.
- The extraction run records the Tesseract version.

This is a choice of implementation within a recommended (not mandatory) stack; no mandatory
requirement is changed. Docling remains the candidate for complex layouts in a later package.

## Open-book scans (added the same day)

A wide page image with an ink-free vertical strip within 44-56 % of its width is treated as two
facing pages. Each half is recognised and laid out separately, left then right, with coordinates
kept in the full image. A wide image whose text crosses the middle is left whole. The page keeps one
physical index; no single printed page label is assigned to it.

## Licence

Tesseract is Apache-2.0. It is installed separately by the user and is not redistributed here.

## Evidence and limits

See `tests/test_ocr.py` and the T06 row in `docs/PROGRESS.md`. Evidence is from one clean synthetic
scan on Linux. Real scans, Windows, facing-page spreads, watermarks and other languages are not run.
