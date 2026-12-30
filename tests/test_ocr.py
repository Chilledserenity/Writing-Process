"""Scanned pages (ING-02, T06): local text recognition with Tesseract.

These tests run only where Tesseract is installed; elsewhere they are reported as skipped (NOT RUN).
The scan is a synthetic fixture: clean page images made from the sample essay, not a real library scan.
"""
import shutil
from collections import defaultdict

from backend.workers import extraction as ex
from conftest import FIX

SCAN = FIX / "scan" / "scanned-essay.pdf"
NATIVE = next((FIX / "sample").glob("*.pdf"))


def toks(page):
    return [t for b in page.blocks for line in b for t in line.toks]


def test_without_tesseract_scanned_pages_are_never_reported_as_read():
    pages = list(ex.extract_pages(str(SCAN), ocr=ex.find_tesseract()))     # ISRE_OCR=off in this test
    assert ex.find_tesseract() is None
    assert [p.status for p in pages] == ["needs_review"] * 4 and all(not toks(p) for p in pages)
    assert all("OCR not available" in p.status_reason for p in pages)


def test_scanned_pages_are_read_with_words_in_the_right_place(ocr):
    scan = list(ex.extract_pages(str(SCAN), ocr=ocr))
    native = list(ex.extract_pages(str(NATIVE)))
    assert [p.status for p in scan] == ["ocr_ok"] * 4 and all(p.ocr and p.ocr_confidence > 85 for p in scan)
    assert all("recognised from the page image" in p.status_reason for p in scan)   # OCR text is identified as such
    for s, n in zip(scan, native):
        where = defaultdict(list)
        for t in toks(n):
            where[t.text].append(t.rect)
        errs = [max(abs(a - b) for a, b in zip(t.rect, where[t.text][0])) for t in toks(s) if len(where.get(t.text, [])) == 1]
        assert len(errs) >= 0.5 * len(toks(n))                  # most words read exactly
        assert max(errs) < 6.0                                   # each within 6 pt of the true position (line height is 14 pt)
    body = " ".join(t.text for p in scan for t in toks(p))
    assert "Reading a difficult text is rarely a single act." in body
    assert "tesseract" in ex.engine_version(ocr)


def test_blank_and_picture_pages_are_not_invented(ocr):
    pages = list(ex.extract_pages(str(FIX / "layout" / "layout-cases.pdf"), ocr=ocr))
    assert pages[3].status == "no_text_confirmed" and not toks(pages[3])
    assert pages[4].status in ("ocr_ok", "needs_review")         # small low-resolution image: read or flagged, never silently skipped
    assert [p.status for p in pages[:3]] == ["native_ok"] * 3 and not any(p.ocr for p in pages[:3])   # text pages are not re-read


def test_scanned_book_aligns_with_narration_end_to_end(env, ocr):
    shutil.copytree(FIX / "scan", env.lib / "scan")
    reg = env.register(env.lib / "scan" / "scanned-essay.pdf")
    doc = env.c.get(f"/api/documents/{reg['document_id']}").json()
    assert doc["extraction"]["page_status_counts"] == {"ocr_ok": 4} and "tesseract" in doc["extraction"]["engine"]
    t = env.post(f"/api/documents/{reg['document_id']}/tracks", {"path": str(env.wav), "transcript_path": str(env.tr_ok)}).json()
    assert env.wait(env.post(f"/api/tracks/{t['track_id']}/align").json()["job_id"])["status"] == "done"
    cues = env.c.get(f"/api/tracks/{t['track_id']}/cues").json()
    st = cues["alignment"]["stats"]
    assert st["spoken_units_matched"] / st["spoken_units"] > 0.95 and st["audio_only_gaps"] == 0
    assert all(c["rects"] for c in cues["cues"] if c["status"] == "matched")
    hits = env.c.get(f"/api/documents/{reg['document_id']}/search", params={"q": "excavation"}).json()
    assert hits["total"] >= 1 and hits["unsearchable_pages"] == 0


SPREAD = FIX / "scan" / "scanned-spread.pdf"


def test_open_book_scan_is_read_as_two_pages_left_then_right(ocr):
    """Two facing pages in one sideways image (/Rotate 90): lines of the two pages must not be mixed."""
    (pg,) = list(ex.extract_pages(str(SPREAD), ocr=ocr))
    assert pg.status == "ocr_ok" and pg.spread and "two facing pages" in pg.status_reason and pg.rotation == 90
    words = [t.text for t in toks(pg)]
    text = " ".join(words)
    left_end, right_start = text.index("hard sentences."), text.index("2. Interruption")
    assert text.index("1. The Listening Reader") < left_end < right_start
    native = list(ex.extract_pages(str(NATIVE)))
    want = " ".join(t.text for p in native[1:3] for b in p.blocks for line in b if line.role == "body" for t in line.toks)
    got = " ".join(t.text for b in pg.blocks for line in b if line.role == "body" for t in line.toks)
    import difflib
    assert difflib.SequenceMatcher(None, want.split(), got.split()).ratio() > 0.95       # same words, same order
    # geometry in unrotated user space: the two printed pages sit in different halves of the long side
    mb_long = max(pg.mediabox[2], pg.mediabox[3])
    first = next(t for t in toks(pg) if t.text == "Listening")
    second = next(t for t in toks(pg) if t.text == "Interruption")
    axis = 1 if pg.mediabox[3] > pg.mediabox[2] else 0
    assert (first.rect[axis] < mb_long / 2) != (second.rect[axis] < mb_long / 2)
    assert all(0 <= t.rect[0] < t.rect[2] <= pg.mediabox[2] + 1 and 0 <= t.rect[1] < t.rect[3] <= pg.mediabox[3] + 1 for t in toks(pg))


def test_single_wide_page_is_not_split():
    from PIL import Image, ImageDraw
    img = Image.new("L", (2000, 1200), 255)
    d = ImageDraw.Draw(img)
    for y in range(150, 1050, 40):
        d.line((150, y, 1850, y), fill=0, width=6)            # "text" running straight across the middle
    assert ex.find_spread_fold(img) is None
    for y in range(150, 1050, 40):
        d.rectangle((960, y - 5, 1040, y + 5), fill=255)       # clear strip in the middle: an open book
    assert 960 <= ex.find_spread_fold(img) <= 1040
    assert ex.find_spread_fold(img.resize((1200, 1600))) is None   # portrait page: never split
