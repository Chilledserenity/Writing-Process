"""Page-by-page PDF text extraction with geometry, reading order and roles (ING-02, ING-03).

Engine: pdfplumber (MIT) on pdfminer.six. Pages without a text layer are read with the local
Tesseract program when it is installed (docs/decisions/0007); otherwise they are reported as
`needs_review`, never as searched.

Geometry contract: every rectangle leaving this module is [x0, y0, x1, y1] in PDF user
space — points, origin at the bottom-left of the UNROTATED MediaBox coordinate system.
The renderer (PDF.js viewport) applies crop, rotation and zoom.
"""
from __future__ import annotations

import csv
import io
import os
import re
import shutil
import statistics
import subprocess
import tempfile
from pathlib import Path
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Iterator

from backend.app.textnorm import ends_sentence, norm_token

ENGINE = "pdfplumber"
ROLES = ("body", "heading", "footnote", "header", "caption", "reference", "table", "unknown")
_LABEL = re.compile(r"^[\-\u2013\u2014 ]*((?:[ivxlcdm]+)|(?:\d{1,4}))[\-\u2013\u2014 ]*$", re.IGNORECASE)
_CAPTION = re.compile(r"^(Figure|Fig\.|Table|Plate)\s+\d", re.IGNORECASE)
_REF_HEAD = re.compile(r"^(references|bibliography|works cited)$", re.IGNORECASE)


def engine_version(ocr: str | None = None) -> str:
    import pdfplumber
    tv = tesseract_version(ocr)
    return pdfplumber.__version__ + (f" + tesseract {tv}" if tv else "")


@dataclass
class Tok:
    text: str
    rect: tuple[float, float, float, float]      # PDF user space
    size: float
    norm: str = ""
    role: str = "body"
    page_index: int = 0
    line_no: int = 0
    block_no: int = 0                             # page-local until assembly
    sent_end: bool = False
    marker: bool = False                          # superscript note marker inside running text


@dataclass
class Line:
    toks: list[Tok]
    top: float
    bottom: float
    x0: float
    x1: float
    size: float
    bold: bool
    col: str = "F"
    role: str = "body"

    @property
    def text(self) -> str:
        return " ".join(t.text for t in self.toks)


@dataclass
class PageResult:
    page_index: int
    width: float = 0.0
    height: float = 0.0
    rotation: int = 0
    mediabox: tuple = ()
    cropbox: tuple = ()
    pdf_label: str | None = None
    printed_label: str | None = None
    status: str = "pending"
    status_reason: str | None = None
    error: str | None = None
    order_uncertain: bool = False
    ocr: bool = False
    ocr_confidence: float | None = None
    spread: bool = False                          # scan of an open book: two printed pages in one image
    blocks: list[list[Line]] = field(default_factory=list)   # reading order

    @property
    def raw_text(self) -> str:
        return "\n".join(l.text for b in self.blocks for l in b)


_SUPER = str.maketrans("0123456789*", "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079*")


class EncryptedError(Exception):
    pass


def to_user_space(x0, top, x1, bottom, rotation, mb) -> tuple[float, float, float, float]:
    """pdfplumber reports display-space boxes (origin top-left, page rotation applied).
    Invert that to unrotated user space. `mb` is the MediaBox (x0, y0, x1, y1)."""
    mx0, my0, mx1, my1 = mb
    w, h = mx1 - mx0, my1 - my0
    if rotation == 0:
        r = (mx0 + x0, my0 + h - bottom, mx0 + x1, my0 + h - top)
    elif rotation == 90:
        r = (mx0 + top, my0 + x0, mx0 + bottom, my0 + x1)
    elif rotation == 180:
        r = (mx0 + w - x1, my0 + top, mx0 + w - x0, my0 + bottom)
    else:  # 270
        r = (mx0 + w - bottom, my0 + h - x1, mx0 + w - top, my0 + h - x0)
    return tuple(round(v, 2) for v in r)


def _find_gutter(words, width, height) -> tuple[float, float] | None:
    """Return the x-interval of a two-column gutter, if the page convincingly has one."""
    core = [w for w in words if 0.1 * height < w["top"] < 0.9 * height]
    if len(core) < 40:
        return None
    best = None
    edges = sorted((w["x0"], w["x1"]) for w in core)
    step = 2.0
    x = 0.35 * width
    while x < 0.65 * width:
        if not any(a < x < b for a, b in edges):
            lo = max((b for a, b in edges if b <= x), default=0)
            hi = min((a for a, b in edges if a >= x), default=width)
            left = sum(1 for a, b in edges if b <= x)
            right = len(edges) - left
            if hi - lo >= 9 and min(left, right) >= 0.25 * len(edges) and (best is None or hi - lo > best[1] - best[0]):
                best = (lo, hi)
        x += step
    return best


def _lines_from_words(words: list[dict], rotation, mb) -> list[Line]:
    # Cluster by vertical overlap (a raised note marker belongs to the line it overlaps).
    words = sorted(words, key=lambda w: (-(w["bottom"] - w["top"]), w["top"]))
    bands: list[list] = []          # [top, bottom, [words]]
    for w in words:
        best, best_ov = None, 0.0
        for b in bands:
            ov = min(b[1], w["bottom"]) - max(b[0], w["top"])
            ratio = ov / max(0.1, min(b[1] - b[0], w["bottom"] - w["top"]))
            if ratio > best_ov:
                best, best_ov = b, ratio
        if best is not None and best_ov >= 0.5:
            best[2].append(w)
        else:
            bands.append([w["top"], w["bottom"], [w]])
    rows = [b[2] for b in sorted(bands, key=lambda b: b[0])]
    out = []
    for row in rows:
        row.sort(key=lambda w: w["x0"])
        # body size of the line = most common size (ignores a superscript note marker)
        size = Counter(round(w["size"], 1) for w in row).most_common(1)[0][0]
        toks = [Tok(text=w["text"], size=w["size"],
                    marker=w["size"] < 0.75 * size and len(w["text"]) <= 3,
                    rect=to_user_space(w["x0"], w["top"], w["x1"], w["bottom"], rotation, mb)) for w in row]
        out.append(Line(toks=toks, top=min(w["top"] for w in row), bottom=max(w["bottom"] for w in row),
                        x0=row[0]["x0"], x1=row[-1]["x1"], size=size,
                        bold=all("bold" in (w.get("fontname") or "").lower() for w in row)))
    return out


def layout_page(words: list[dict], width, height, rotation, mb) -> tuple[list[list[Line]], str | None, bool]:
    """Returns (blocks in reading order, printed page label or None, order_uncertain)."""
    if not words:
        return [], None, False
    sizes = Counter()
    for w in words:
        sizes[round(w["size"], 1)] += len(w["text"])
    body_size = sizes.most_common(1)[0][0]
    gutter = _find_gutter(words, width, height)
    uncertain = False
    ordered: list[Line] = []
    if gutter:
        g0, g1 = gutter
        band_l: list[Line] = []
        band_r: list[Line] = []
        for ln in _lines_from_words(words, rotation, mb):
            lw = [w for w in words if min(w["bottom"], ln.bottom) - max(w["top"], ln.top) >= 0.5 * (w["bottom"] - w["top"])]
            crosses = any(w["x0"] < g1 and w["x1"] > g0 for w in lw)
            if crosses:
                ordered += band_l + band_r
                band_l, band_r = [], []
                ordered.append(ln)
                continue
            lws = [w for w in lw if w["x1"] <= g0 + 0.5]
            rws = [w for w in lw if w["x0"] >= g1 - 0.5]
            if lws:
                piece = _lines_from_words(lws, rotation, mb)
                for p in piece:
                    p.col = "L"
                band_l += piece
            if rws:
                piece = _lines_from_words(rws, rotation, mb)
                for p in piece:
                    p.col = "R"
                band_r += piece
        ordered += band_l + band_r
    else:
        ordered = _lines_from_words(words, rotation, mb)
        # Heuristic warning: many lines sharing a baseline band with wide internal gaps
        wide = sum(1 for ln in ordered if len(ln.toks) > 3 and
                   max((b.rect[0] - a.rect[2]) for a, b in zip(ln.toks, ln.toks[1:])) > 0.12 * width)
        uncertain = rotation == 0 and wide > 0.3 * max(1, len(ordered))

    printed = None
    in_refs = False
    for ln in ordered:
        txt = ln.text.strip()
        short = len(ln.toks) <= 12
        if (ln.bottom < 0.09 * height or ln.top > 0.92 * height) and short and ln.size <= body_size + 0.1:
            ln.role = "header"
            m = _LABEL.match(txt)
            if m and printed is None:
                printed = m.group(1)
        elif ln.size <= 0.86 * body_size and ln.top > 0.5 * height:
            ln.role = "footnote"
        elif _CAPTION.match(txt) and ln.size <= body_size + 0.1:
            ln.role = "caption"
        elif short and (ln.size >= 1.12 * body_size or ln.bold):
            ln.role = "heading"
            in_refs = bool(_REF_HEAD.match(txt.strip(" .:0123456789")))
        else:
            ln.role = "reference" if in_refs else "body"

    # Group lines into paragraph blocks: same role and column, regular line pitch.
    pitches = [b.top - a.top for a, b in zip(ordered, ordered[1:]) if a.role == b.role == "body" and a.col == b.col and b.top > a.top]
    pitch = statistics.median(pitches) if pitches else None
    blocks: list[list[Line]] = []
    for ln in ordered:
        prev = blocks[-1][-1] if blocks else None
        same = prev is not None and prev.role == ln.role and prev.col == ln.col and ln.role != "heading"
        if same and ln.role != "header":
            gap = ln.top - prev.top
            limit = 1.4 * (pitch or (prev.bottom - prev.top) * 1.3)
            same = 0 < gap <= limit
        elif same and ln.role == "header":
            same = abs(ln.top - prev.top) < 3 * ln.size
        if same:
            blocks[-1].append(ln)
        else:
            blocks.append([ln])
    return blocks, printed, uncertain


# ----------------------------------------------------------------- OCR (scanned pages)

OCR_DPI = 300
_BOX = 4                      # PIL.Image.Resampling.BOX
OCR_MIN_WORD_CONF = 30        # below this a "word" is usually a speck or a picture fragment
OCR_REVIEW_CONF = 75          # page mean below this is flagged for review


def find_tesseract() -> str | None:
    """Locate the local Tesseract program. ISRE_OCR=off disables OCR; ISRE_TESSERACT overrides the path."""
    if os.environ.get("ISRE_OCR", "auto").lower() in ("off", "0", "no", "none"):
        return None
    cands = [os.environ.get("ISRE_TESSERACT"), shutil.which("tesseract")]
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
        if base:
            cands.append(str(Path(base) / "Tesseract-OCR" / "tesseract.exe"))
            cands.append(str(Path(base) / "Programs" / "Tesseract-OCR" / "tesseract.exe"))
    for c in cands:
        if c and Path(c).is_file():
            return c
    return None


def tesseract_version(exe: str | None) -> str | None:
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20)
        first = (out.stdout or out.stderr).splitlines()[0].strip()
        return first.replace("tesseract", "").strip().lstrip("v") or "unknown"
    except Exception:
        return None


def ocr_words(image, exe: str, lang: str = "eng", timeout: int = 180) -> tuple[list[dict], float]:
    """Run Tesseract on a PIL image. Returns (words with pixel boxes, mean word confidence).
    Each word carries the height of its text line, so short words are not mistaken for note markers."""
    with tempfile.TemporaryDirectory(prefix="isre-ocr-") as tmp:
        png = Path(tmp) / "page.png"
        image.convert("L").save(png)
        proc = subprocess.run([exe, str(png), "stdout", "--psm", "1", "--dpi", str(OCR_DPI), "-l", lang, "tsv"],
                              capture_output=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError("text recognition failed: " + proc.stderr.decode("utf-8", "replace").strip()[-200:])
    rows = list(csv.DictReader(io.StringIO(proc.stdout.decode("utf-8", "replace")), delimiter="\t", quoting=csv.QUOTE_NONE))
    line_h: dict[tuple, float] = {}
    for r in rows:
        if r.get("level") == "4":
            line_h[(r["block_num"], r["par_num"], r["line_num"])] = float(r["height"])
    words, confs = [], []
    for r in rows:
        if r.get("level") != "5":
            continue
        text = (r.get("text") or "").strip()
        try:
            conf = float(r["conf"])
            x, y, w, h = (float(r[k]) for k in ("left", "top", "width", "height"))
        except (KeyError, ValueError):
            continue
        if not text or conf < OCR_MIN_WORD_CONF or not any(ch.isalnum() for ch in text):
            continue
        if len(text) > 2 and h > 3 * w:            # sideways text (spine stamps, rotated notes)
            continue
        words.append({"text": text, "x0": x, "top": y, "x1": x + w, "bottom": y + h, "conf": conf,
                      "line_h": line_h.get((r["block_num"], r["par_num"], r["line_num"]), h)})
        confs.append(conf)
    return words, (sum(confs) / len(confs) if confs else 0.0)


def find_spread_fold(img) -> int | None:
    """A scan of an open book shows two printed pages side by side. Return the pixel column of the
    fold, or None for a single page. A fold is assumed only for a wide image with an ink-free
    vertical strip near its middle, so a wide table or a landscape figure is left whole."""
    if img.width < 1.15 * img.height:
        return None
    w = 800
    small = img.convert("L").resize((w, max(1, round(img.height * w / img.width))))
    band = small.crop((0, int(small.height * 0.08), w, int(small.height * 0.92)))
    dark = band.point(lambda v: 255 if v < 140 else 0)
    cols = list(dark.resize((w, 1), resample=_BOX).getdata())            # share of dark dots per column, 0-255
    free = [x for x in range(int(w * 0.44), int(w * 0.56)) if max(cols[max(0, x - 2):x + 3]) < 1.5]
    if not free:
        return None
    return round(min(free, key=lambda x: abs(x - w / 2)) * img.width / w)


def _ocr_page(p, res: PageResult, exe: str, dw: float, dh: float) -> None:
    """Recognise an image-only page. Pixel boxes are scaled to pdfplumber display space, so the
    same layout and geometry code is used as for pages with a text layer. An open-book scan is
    read as two pages, left then right, so their lines are never mixed."""
    img = p.to_image(resolution=OCR_DPI, antialias=True).original
    sx, sy = dw / img.width, dh / img.height
    fold = find_spread_fold(img)
    parts = [(0, img)] if fold is None else [(0, img.crop((0, 0, fold, img.height))), (fold, img.crop((fold, 0, img.width, img.height)))]
    confs, labels = [], []
    for off, part in parts:
        raw, _ = ocr_words(part, exe)
        words = [{"text": w["text"], "x0": (w["x0"] + off) * sx, "x1": (w["x1"] + off) * sx, "top": w["top"] * sy,
                  "bottom": w["bottom"] * sy, "size": round(w["line_h"] * sy * 0.72, 1), "fontname": ""} for w in raw]
        if not words:
            continue
        blocks, label, uncertain = layout_page(words, dw, dh, res.rotation, res.mediabox)
        res.blocks += blocks
        res.order_uncertain = res.order_uncertain or uncertain
        labels.append(label)
        confs += [w["conf"] for w in raw]
    if not confs:
        res.status, res.status_reason = "needs_review", "image-only page: text recognition found no words (illustration or unreadable scan)"
        return
    mean = sum(confs) / len(confs)
    res.printed_label = next((x for x in labels if x), None) if len(parts) == 1 else None   # two printed pages: no single label
    res.ocr, res.ocr_confidence, res.spread = True, round(mean, 1), len(parts) > 1
    what = "text recognised from the page image" + (" (two facing pages)" if res.spread else "")
    if mean < OCR_REVIEW_CONF or res.order_uncertain:
        res.status = "needs_review"
        res.status_reason = (f"{what} with low confidence ({mean:.0f}%)" if mean < OCR_REVIEW_CONF else f"{what}; reading order uncertain")
    else:
        res.status, res.status_reason = "ocr_ok", f"{what} (confidence {mean:.0f}%)"


def extract_pages(path: str, password: str | None = None, pages: range | None = None,
                  should_cancel: Callable[[], bool] = lambda: False, ocr: str | None = None) -> Iterator[PageResult]:
    """Yield one PageResult per requested page. A failure on one page never aborts the rest.
    `ocr` is the path of the Tesseract program, or None to leave image-only pages unread."""
    import pdfplumber
    from pdfminer.pdfdocument import PDFPasswordIncorrect
    from pdfplumber.utils.exceptions import PdfminerException

    try:
        pdf = pdfplumber.open(path, password=password or "")
    except (PDFPasswordIncorrect, PdfminerException) as e:
        if "Password" in type(e).__name__ or "Password" in repr(e):
            raise EncryptedError("password required") from None   # never log the password
        raise
    with pdf:
        n = len(pdf.pages)
        for i in (pages or range(n)):
            if should_cancel():
                return
            res = PageResult(page_index=i)
            try:
                p = pdf.pages[i]
                res.rotation = int(p.rotation or 0) % 360
                res.mediabox = tuple(float(v) for v in p.page_obj.mediabox)
                res.cropbox = tuple(float(v) for v in (getattr(p.page_obj, "cropbox", None) or res.mediabox))
                res.width, res.height = float(p.width), float(p.height)
                res.pdf_label = getattr(p.page_obj, "label", None)
                words = p.extract_words(extra_attrs=["size", "fontname"], x_tolerance_ratio=0.15,
                                        keep_blank_chars=False, use_text_flow=False)
                words = [w for w in words if w["text"].strip()]
                dw, dh = res.width, res.height          # pdfplumber reports the page as displayed (rotation applied)
                if words:
                    res.blocks, res.printed_label, res.order_uncertain = layout_page(
                        words, dw, dh, res.rotation, res.mediabox)
                    res.status = "needs_review" if res.order_uncertain else "native_ok"
                    res.status_reason = "reading order uncertain" if res.order_uncertain else None
                elif p.images and ocr:
                    _ocr_page(p, res, ocr, dw, dh)
                elif p.images:
                    res.status, res.status_reason = "needs_review", "image-only page: no text layer; OCR not available (Tesseract is not installed or is switched off)"
                elif p.chars or p.curves or p.rects or p.lines:
                    res.status, res.status_reason = "needs_review", "graphics without extractable text"
                else:
                    res.status, res.status_reason = "no_text_confirmed", "blank page: no text, images or graphics"
                p.flush_cache()
            except Exception as e:  # recorded per page, surfaced in the UI
                res.status, res.error = "failed", f"{type(e).__name__}: {e}"[:300]
            yield res


def page_count(path: str, password: str | None = None) -> tuple[int, dict]:
    import pdfplumber
    from pdfplumber.utils.exceptions import PdfminerException
    try:
        with pdfplumber.open(path, password=password or "") as pdf:
            return len(pdf.pages), dict(pdf.metadata or {})
    except PdfminerException as e:
        if "Password" in repr(e):
            raise EncryptedError("password required") from None
        raise


# ----------------------------------------------------------------- assembly
@dataclass
class Assembled:
    tokens: list[Tok]
    blocks: list[dict]       # seq, page_index, role, text, norm_text, tok_start, tok_end, order_uncertain
    sentences: list[dict]    # seq, role, text, norm_text, page_start, page_end, tok_start, tok_end
    token_sentence: list[int]
    token_block: list[int]


def _join(toks: list[Tok]) -> tuple[str, str]:
    """Surface and normalised text of a token run; line-break hyphenation is rejoined."""
    surf, norms = [], []
    skip_space = False
    for t in toks:
        if t.marker and surf:
            surf[-1] += t.text.translate(_SUPER)
        elif skip_space and surf:
            surf[-1] = surf[-1][:-1] + t.text
        else:
            surf.append(t.text)
        skip_space = bool(t.norm) and t.text.endswith("-") and getattr(t, "_hyph", False)
        if t.norm:
            norms.append(t.norm)
    return " ".join(surf), " ".join(norms)


def assemble(pages: list[PageResult]) -> Assembled:
    """Build the canonical document order: body/headings flow continuously (a sentence that
    crosses a page stays contiguous); a page's footnotes and running heads are placed at the
    first sentence boundary after them. Every textual role is kept and stays searchable."""
    flow_roles = ("body", "heading", "reference", "caption", "table", "unknown")
    per_page = []
    block_counter = 0
    for pg in pages:
        pre, body, post = [], [], []
        seen_body = False
        for blk in pg.blocks:
            role = blk[0].role
            toks = []
            for li, ln in enumerate(blk):
                for t in ln.toks:
                    t.role, t.page_index, t.block_no = role, pg.page_index, block_counter
                    t.line_no = li
                    t.norm = "" if t.marker else norm_token(t.text)
                    toks.append(t)
                # line-break hyphenation: "recog-" + "nised" -> one normalised word, two geometries
                if li + 1 < len(blk) and ln.toks and blk[li + 1].toks:
                    a, b = ln.toks[-1], blk[li + 1].toks[0]
                    if len(a.text) > 2 and a.text.endswith("-") and a.text[-2].isalpha() and b.text[:1].islower():
                        a._hyph = True
                        a._join_next = b
            for t in toks:
                nxt = getattr(t, "_join_next", None)
                if nxt is not None:
                    t.norm = norm_token(t.text[:-1] + nxt.text)
                    nxt.norm = ""
            block_counter += 1
            if role in flow_roles:
                seen_body = True
                body.append((role, toks, pg.order_uncertain))
            elif not seen_body:
                pre.append((role, toks, pg.order_uncertain))
            else:
                post.append((role, toks, pg.order_uncertain))
        per_page.append((pg, pre, body, post))

    def mark_sentences(toks: list[Tok], whole: bool = False):
        """Set sentence-end flags over one token run. Note markers are transparent and stay
        attached to the word they follow. `whole`: the run is a single unit (heading, running head)."""
        real = [t for t in toks if not t.marker]
        for i, t in enumerate(real):
            t.sent_end = (not whole) and i + 1 < len(real) and ends_sentence(t.text, real[i + 1].text)
        for i, t in enumerate(toks):
            if t.marker:
                t.sent_end = False
                if i > 0 and toks[i - 1].sent_end:
                    toks[i - 1].sent_end, t.sent_end = False, True
        if toks:
            toks[-1].sent_end = True

    # Headings and running heads are single units; footnotes split normally; body text flows
    # across paragraph, column and page breaks until the next heading.
    run: list[Tok] = []
    for _, pre, body, post in per_page:
        for role, toks, _ in pre + post:
            mark_sentences(toks, whole=(role == "header"))
        for role, toks, _ in body:
            if role == "body":
                run += toks
            else:
                mark_sentences(run)
                run = []
                mark_sentences(toks, whole=(role == "heading"))
    mark_sentences(run)

    out: list[Tok] = []
    deferred: list[Tok] = []
    carry = False
    for pg, pre, body, post in per_page:
        pre_t = [t for _, toks, _ in pre for t in toks]
        post_t = [t for _, toks, _ in post for t in toks]
        if carry:
            deferred += pre_t
        else:
            out += pre_t
        last_body = None
        for role, toks, _ in body:
            for t in toks:
                out.append(t)
                last_body = t
                if t.sent_end and deferred:
                    out += deferred
                    deferred = []
        if last_body is not None:
            carry = not last_body.sent_end
        if carry:
            deferred += post_t
        else:
            out += deferred + post_t
            deferred = []
    out += deferred

    uncertain_blocks = {t.block_no for pg, pre, body, post in per_page for _, toks, u in pre + body + post if u for t in toks}
    sentences, token_sentence = [], []
    cur: list[int] = []
    for i, t in enumerate(out):
        cur.append(i)
        token_sentence.append(len(sentences))
        if t.sent_end or i + 1 == len(out):
            ts = [out[j] for j in cur]
            text, ntext = _join(ts)
            sentences.append({"seq": len(sentences), "role": ts[0].role, "text": text, "norm_text": ntext,
                              "page_start": ts[0].page_index, "page_end": ts[-1].page_index,
                              "tok_start": cur[0], "tok_end": cur[-1]})
            cur = []
    # blocks in canonical order of first appearance
    order, members = [], {}
    for i, t in enumerate(out):
        if t.block_no not in members:
            members[t.block_no] = []
            order.append(t.block_no)
        members[t.block_no].append(i)
    remap = {b: n for n, b in enumerate(order)}
    blocks = []
    for b in order:
        idx = members[b]
        text, ntext = _join([out[j] for j in idx])
        blocks.append({"seq": remap[b], "page_index": out[idx[0]].page_index, "role": out[idx[0]].role,
                       "text": text, "norm_text": ntext, "tok_start": idx[0], "tok_end": idx[-1],
                       "order_uncertain": int(b in uncertain_blocks)})
    return Assembled(out, blocks, sentences, token_sentence, [remap[t.block_no] for t in out])
