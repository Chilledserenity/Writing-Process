"""Performance measurements for T15 on SYNTHETIC data. Prints JSON; results belong in docs/PROGRESS.md.

    python scripts/measure_perf.py [--pages 300]

Measures the backend only (import/extraction/alignment/search/note-save latency and peak memory).
Browser-side timings (pause latency, highlight lag) are measured by the Playwright suite.
"""
from __future__ import annotations

import argparse
import json
import platform
try:
    import resource
except ImportError:      # Windows
    resource = None
import statistics
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def big_pdf(path: Path, pages: int):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    words = ("reading aloud returns the listener to the page where dwelling care and attention gather "
             "slowly across each sentence of the argument").split()
    c = canvas.Canvas(str(path), pagesize=A4)
    k = 0
    for p in range(pages):
        c.setFont("Times-Roman", 11)
        y = 780
        for _ in range(45):                       # ~45 lines x 12 words = ~540 words per page
            line = []
            for _ in range(12):
                line.append(words[k % len(words)] + ("." if k % 17 == 16 else ""))
                k += 1
            c.drawString(72, y, " ".join(line) + " ")
            y -= 15
        c.drawString(290, 40, str(p + 1))
        c.showPage()
    c.save()


def timed(fn, n=1):
    out = []
    for _ in range(n):
        t = time.perf_counter()
        r = fn()
        out.append((time.perf_counter() - t) * 1000)
    return r, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=300)
    args = ap.parse_args()
    from fastapi.testclient import TestClient
    from backend.app.config import Settings
    from backend.app.server import create_app

    with tempfile.TemporaryDirectory(prefix="isre-perf-") as tmp:
        tmp = Path(tmp)
        lib = tmp / "lib"
        lib.mkdir()
        pdf = lib / "large-synthetic.pdf"
        big_pdf(pdf, args.pages)
        app = create_app(Settings(data_root=tmp / "data", provider="mock", transcriber="mock", static_dir=tmp / "none"))
        core, c = app.state.core, TestClient(app)
        H = {"X-ISRE-Token": c.get("/api/session").json()["token"]}
        c.post("/api/roots", json={"path": str(lib)}, headers=H)
        reg, t_reg = timed(lambda: c.post("/api/documents/register", json={"path": str(pdf)}, headers=H).json())
        _, t_first = timed(lambda: c.get(f"/api/documents/{reg['document_id']}/pdf", headers={"Range": "bytes=0-65535"}))
        _, t_ext = timed(lambda: core.jobs.wait(reg["job_id"]))
        doc = c.get(f"/api/documents/{reg['document_id']}").json()
        ntok = core.source.one("SELECT COUNT(*) FROM token")[0]
        _, t_tok = timed(lambda: c.get(f"/api/documents/{reg['document_id']}/pages/{args.pages // 2}/tokens"), 20)
        _, t_search = timed(lambda: c.get(f"/api/documents/{reg['document_id']}/search", params={"q": "dwelling care attention"}), 10)
        c.put("/api/mode", json={"mode": "note_review"}, headers=H)
        anchor = {"version_id": doc["version"]["id"], "time_ms": 0, "selection": {"tok_start": 1000, "tok_end": 1012}}

        def save():
            n = c.post("/api/notes/drafts", json={"text": "perf note", "input_kind": "typed", "anchor": anchor}, headers=H).json()
            return c.post(f"/api/notes/{n['id']}/confirm", json={"text": "perf note"}, headers=H)
        _, t_note = timed(save, 30)
        _, t_backup = timed(lambda: c.post("/api/backup", headers=H))
        core.close()
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss if resource else 0
        med = lambda xs: round(statistics.median(xs), 1)
        print(json.dumps({
            "platform": platform.platform(), "python": platform.python_version(), "data": "SYNTHETIC",
            "pdf_pages": args.pages, "pdf_bytes": pdf.stat().st_size, "tokens": ntok,
            "register_incl_sha256_ms": med(t_reg), "first_64k_of_pdf_ms": med(t_first),
            "extraction_total_s": round(t_ext[0] / 1000, 1), "extraction_ms_per_page": round(t_ext[0] / args.pages, 1),
            "page_tokens_median_ms": med(t_tok), "document_search_median_ms": med(t_search),
            "note_draft_plus_confirm_median_ms": med(t_note), "note_save_max_ms": round(max(t_note), 1),
            "backup_ms": med(t_backup), "source_db_bytes": (tmp / "data" / "library" / "source.sqlite").stat().st_size,
            "peak_rss_mb": round(peak / (1024 if sys.platform != "darwin" else 1024 * 1024), 1),
        }, indent=1))


if __name__ == "__main__":
    main()
