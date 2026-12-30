"""ING-02/03, T06 and the extraction parts of T03 — on synthetic layout fixtures."""
import sqlite3

from backend.app.textnorm import ends_sentence, int_to_words, match_forms, norm_token
from backend.workers.extraction import EncryptedError, assemble, extract_pages, to_user_space
from conftest import FIX

import pytest

LAYOUT = str(FIX / "layout" / "layout-cases.pdf")
SAMPLE = str(next((FIX / "sample").glob("*.pdf")))


def test_normalisation_keeps_a_one_to_one_view():
    assert norm_token("\ufb01nd") == "find"                    # ligature
    assert norm_token("\u201cDwelling,\u201d") == "dwelling"   # typographic punctuation
    assert norm_token("reader\u2019s") == "reader's"
    assert norm_token("listening.\u00b9") == "listening"       # note marker
    assert norm_token("D\u00e9j\u00e0") == "d\u00e9j\u00e0"    # diacritics survive in the stored view
    assert match_forms("d\u00e9j\u00e0") == ["deja"]           # ...and fold only for matching speech
    assert match_forms("well-known") == ["well", "known"]
    assert match_forms("3") == ["three"] and int_to_words(1984) == ["one", "thousand", "nine", "hundred", "eighty", "four"]


def test_sentence_boundaries_respect_abbreviations_and_numbering():
    assert ends_sentence("act.", "The")
    assert not ends_sentence("e.g.", "The")
    assert not ends_sentence("J.", "Smith")
    assert not ends_sentence("1.", "The")
    assert not ends_sentence("word.", "and")


def test_page_statuses_distinguish_blank_scanned_and_text():
    pages = list(extract_pages(LAYOUT))
    assert [p.status for p in pages] == ["native_ok", "native_ok", "native_ok", "no_text_confirmed", "needs_review"]
    assert "blank" in pages[3].status_reason
    assert "OCR not available" in pages[4].status_reason     # image-only page is never reported as searched


def test_two_column_reading_order_and_page_spanning_sentence():
    a = assemble(list(extract_pages(LAYOUT)))
    texts = [s["text"] for s in a.sentences]
    assert "The left column must be read in full before the right column begins, even though their lines share the same height on the page." in texts
    span = next(s for s in a.sentences if s["text"].startswith("The final sentence of this column"))
    assert (span["page_start"], span["page_end"]) == (0, 1)
    assert span["text"].endswith("finishes on the following page, which is cropped.")
    # contiguous token range: no header/footer token interleaved in a page-crossing sentence
    assert all(a.token_sentence[i] == span["seq"] for i in range(span["tok_start"], span["tok_end"] + 1))


def test_roles_labels_hyphenation_and_footnotes_in_sample():
    pages = list(extract_pages(SAMPLE))
    assert [p.printed_label for p in pages] == ["i", "1", "2", "3"]       # roman front matter + arabic
    a = assemble(pages)
    roles = {s["role"] for s in a.sentences}
    assert {"body", "heading", "header", "footnote"} <= roles
    hy = [t for t in a.tokens if t.text == "recog-"][0]
    assert hy.norm == "recognised"                                        # joined in the normalised view
    assert hy.text == "recog-" and a.tokens[a.tokens.index(hy) + 1].text == "nised"   # surface untouched
    cross = next(s for s in a.sentences if "recognised" in s["text"])
    assert (cross["page_start"], cross["page_end"]) == (1, 2)
    fn = next(s for s in a.sentences if s["role"] == "footnote" and "audio clock" in s["text"])
    assert fn["page_start"] == 2                                          # footnote kept and searchable
    marked = next(s for s in a.sentences if s["text"].endswith("listening.\u00b9"))
    assert marked["role"] == "body"                                       # note marker attached, not a stray word


def test_geometry_is_unrotated_user_space():
    mb = (0, 0, 400, 600)
    assert to_user_space(10, 20, 50, 32, 0, mb) == (10, 568, 50, 580)
    assert to_user_space(10, 20, 50, 32, 90, mb) == (20, 10, 32, 50)
    assert to_user_space(10, 20, 50, 32, 180, mb) == (350, 20, 390, 32)
    assert to_user_space(10, 20, 50, 32, 270, mb) == (368, 550, 380, 590)
    pages = list(extract_pages(LAYOUT))
    rot = pages[2]
    assert rot.rotation == 90
    t = rot.blocks[0][0].toks[0]            # "This", drawn rotated at user x~80 (baseline), y from 72 upwards
    assert t.text == "This" and 68 < t.rect[0] < 84 and 71 < t.rect[1] < 73 and t.rect[3] > t.rect[1]


def test_encrypted_pdf_needs_password_and_never_stores_it(env):
    with pytest.raises(EncryptedError):
        list(extract_pages(str(FIX / "layout" / "encrypted.pdf")))
    reg = env.register(env.lib / "layout" / "encrypted.pdf")
    assert reg["encrypted"] and reg["job_id"] is None
    bad = env.post(f"/api/documents/{reg['document_id']}/extract", {"password": "wrong"}).json()
    assert env.wait(bad["job_id"])["status"] == "failed"
    ok = env.post(f"/api/documents/{reg['document_id']}/extract", {"password": "fixture-password"}).json()
    job = env.wait(ok["job_id"])
    assert job["status"] == "done" and job["result"]["page_status_counts"] == {"native_ok": 1}
    env.core.source.one("PRAGMA wal_checkpoint(FULL)")
    for f in (env.settings.data_root / "library").iterdir():
        assert b"fixture-password" not in f.read_bytes()


def test_search_reports_unsearchable_pages(env):
    reg = env.register(env.lib / "layout" / "layout-cases.pdf")
    r = env.c.get(f"/api/documents/{reg['document_id']}/search", params={"q": "scanned text"}).json()
    assert r["total"] == 0 and r["unsearchable_pages"] == 1 and r["page_status_counts"]["needs_review"] == 1
    r = env.c.get(f"/api/documents/{reg['document_id']}/search", params={"q": "rotated page"}).json()
    assert r["total"] >= 1 and r["results"][0]["page_index"] == 2 and r["selective"] is True
