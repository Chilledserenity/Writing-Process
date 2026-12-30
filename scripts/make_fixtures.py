"""Generate the synthetic test fixtures (PDFs, narration audio, transcripts).

Everything produced here is SYNTHETIC: the essay text was written for this
project, and the speech is machine-generated with eSpeak NG. Nothing is taken
from a published work or from a real person's voice.

Requirements (developer machine only; end users do not need to run this, the
generated fixtures are committed): reportlab, Pillow, espeak-ng and ffmpeg on PATH.

    python scripts/make_fixtures.py            # PDFs + audio
    python scripts/make_fixtures.py --no-audio # PDFs only
"""
from __future__ import annotations

import argparse
import io
import json
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

from reportlab.lib.pagesizes import A5
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "fixtures"

TITLE = "On Reading Aloud: A Synthetic Sample Essay"
AUTHOR = "ISRE Fixture Author"
RUNNING_HEAD = "ON READING ALOUD"

# Markers: "|" inside a word forces a hyphenated line break; "\f" forces a page
# break in the middle of a paragraph (page-crossing sentence).
SAMPLE = [
    ("heading", "1. The Listening Reader"),
    ("para", "Reading a difficult text is rarely a single act. The eye moves forward, the mind "
             "hesitates, and the reader returns to the page. A voice that keeps moving can carry "
             "attention across the hard sentences."),
    ("para", "This essay is a synthetic fixture written for software testing. It makes no "
             "scholarly claim, and it quotes no published work. Its only purpose is to provide "
             "known words in a known order."),
    ("para", "Consider the word excavation. An archaeologist does not know in advance which layer "
             "will matter, and a reader does not know in advance which passage will matter. The "
             "significance of a find is recog-|nised only when it is encountered, and that "
             "recognition belongs \f to the person who is digging, not to the instrument in their "
             "hand."),
    ("para", "A narrated text has two clocks. The first clock belongs to the audio, and it "
             "advances whether or not anyone is listening.^1 The second clock belongs to "
             "attention, and it stops whenever a phrase resists understanding. When the two "
             "clocks drift apart, the reader returns to the page."),
    ("footnote", "1. The audio clock is the only playback clock used by the application under test."),
    ("heading", "2. Interruption"),
    ("para", "An interruption need not be a failure. To pause at an exact passage, to ask what a "
             "phrase means, and to resume at the same position is a form of care. The 3 "
             "conditions are simple: the place is kept, the question is free, and the note is "
             "the reader's own."),
    ("pagebreak", ""),
    ("para", "Ambiguity deserves particular patience. The term dwelling may name a building, an "
             "activity, or a way of remaining with a thought. A careful interlocutor says which "
             "sense the text supports and which sense is only a guess."),
    ("para", "Nothing in this sample is true of any real author. It ends here, with a final "
             "sentence that marks the end of the narrated section."),
]

# What the narrator says. Each entry is one spoken segment (a sentence).
def _sentences(text: str) -> list[str]:
    clean = text.replace("-|", "").replace("\f ", "").replace("^1", "")
    out, cur = [], []
    for word in clean.split():
        cur.append(word)
        if word[-1] in ".?!":
            out.append(" ".join(cur))
            cur = []
    if cur:
        out.append(" ".join(cur))
    return out


def narration_matched() -> list[str]:
    segs: list[str] = []
    for kind, text in SAMPLE:
        if kind == "heading":
            segs.append(text.split(". ", 1)[1] + ".")  # narrator reads the heading without its number
        elif kind == "para":
            segs.extend(_sentences(text))
    return segs


def narration_mismatched() -> list[str]:
    """Deliberate divergences from the PDF (see fixtures/README.md):
    starts mid-text (first heading and two paragraphs not narrated), opens with
    audio-only words, omits one sentence, inserts an aside, keeps the repeated phrase."""
    paras = [t for k, t in SAMPLE if k == "para"]
    segs = ["This is a synthetic test recording.", "It begins part of the way through the essay."]
    segs += _sentences(paras[2])                      # "Consider the word excavation..."
    p4 = _sentences(paras[3])
    segs += p4                                        # includes the repeated phrase
    segs += ["A brief aside from the narrator, which does not appear anywhere in the printed text."]
    segs += ["Interruption."]
    p5 = _sentences(paras[4])
    segs += [p5[0], p5[2]]                            # middle sentence omitted
    segs += _sentences(paras[5])
    segs += _sentences(paras[6])
    return segs


# ---------------------------------------------------------------- PDF drawing
class Flow:
    def __init__(self, c: canvas.Canvas, size, margin=54, header=True, first_label=1):
        self.c, self.w, self.h, self.m = c, size[0], size[1], margin
        self.header, self.label = header, first_label
        self.y = self.h - margin - 24
        self._decorate()

    def _decorate(self):
        if not self.header:
            return
        self.c.setFont("Helvetica", 8)
        self.c.drawCentredString(self.w / 2, self.h - 36, RUNNING_HEAD)
        self.c.drawCentredString(self.w / 2, 30, str(self.label))

    def new_page(self):
        self.c.showPage()
        self.label += 1
        self.y = self.h - self.m - 24
        self._decorate()

    def text(self, text, font="Times-Roman", size=11, leading=15, x=None, width=None, gap=8):
        x = self.m if x is None else x
        width = (self.w - 2 * self.m) if width is None else width
        cx = x
        self.c.setFont(font, size)
        for raw in text.split(" "):
            if raw == "\f":
                self.new_page()
                self.c.setFont(font, size)
                cx = x
                continue
            parts = raw.split("|") if "|" in raw else [raw]
            for pi, word in enumerate(parts):
                sup = None
                if "^" in word:
                    word, sup = word.split("^")
                ww = stringWidth(word, font, size)
                if cx > x and cx + ww > x + width:
                    self.y -= leading
                    cx = x
                trailing = "" if (sup or pi < len(parts) - 1) else " "
                self.c.drawString(cx, self.y, word + trailing)
                cx += ww
                if sup:
                    self.c.setFont(font, size * 0.6)
                    self.c.drawString(cx + 0.5, self.y + size * 0.38, sup)
                    cx += stringWidth(sup, font, size * 0.6) + 0.5
                    self.c.setFont(font, size)
                cx += stringWidth(" ", font, size)
                if pi < len(parts) - 1:  # forced hyphenated break
                    self.y -= leading
                    cx = x
        self.y -= leading + gap


def make_sample_pdf(path: Path):
    c = canvas.Canvas(str(path), pagesize=A5, invariant=1)
    c.setTitle(TITLE)
    c.setAuthor(AUTHOR)
    c.setSubject("Synthetic fixture; contains no published material")
    w, h = A5
    # Title page (front matter, printed label "i"); the narration does NOT start here.
    c.setFont("Times-Bold", 18)
    c.drawCentredString(w / 2, h - 180, "On Reading Aloud")
    c.setFont("Times-Roman", 12)
    c.drawCentredString(w / 2, h - 205, "A Synthetic Sample Essay")
    c.drawCentredString(w / 2, h - 260, AUTHOR)
    c.setFont("Times-Italic", 9)
    c.drawCentredString(w / 2, 90, "Synthetic test fixture. Not a real publication.")
    c.setFont("Helvetica", 8)
    c.drawCentredString(w / 2, 30, "i")
    c.showPage()
    f = Flow(c, A5)
    pending_footnotes: list[str] = []
    for kind, text in SAMPLE:
        if kind == "heading":
            f.y -= 4
            f.text(text, font="Times-Bold", size=13, leading=17, gap=6)
        elif kind == "para":
            f.text(text)
        elif kind == "footnote":
            pending_footnotes.append(text)
        elif kind == "pagebreak":
            f.new_page()
        if pending_footnotes and kind == "para" and "^1" not in text:
            # draw the footnote at the foot of the current page
            saved = f.y
            f.y = 72
            c.line(f.m, 84, f.m + 60, 84)
            f.text(pending_footnotes.pop(), size=8, leading=10)
            f.y = saved
    c.showPage()
    c.save()


LAYOUT_COLS = (
    "Two columns test the reading order of the extractor. The left column must be read in full "
    "before the right column begins, even though their lines share the same height on the page. "
    "A naive extractor reads straight across the gutter and produces nonsense. This paragraph is "
    "long enough to fill the left column and to continue at the top of the right column, where "
    "the same paragraph simply carries on. The final sentence of this column deliberately runs "
    "over the page boundary and \f finishes on the following page, which is cropped."
)


def make_layout_pdf(path: Path):
    from PIL import Image, ImageDraw
    from reportlab.lib.utils import ImageReader

    w, h = A5
    c = canvas.Canvas(str(path), pagesize=A5, invariant=1)
    c.setTitle("Layout cases (synthetic fixture)")
    # p0: full-width heading + two columns
    c.setFont("Times-Bold", 13)
    c.drawString(54, h - 80, "Column Layout")
    col_w, gut = (w - 108 - 24) / 2, 24
    font, size, leading = "Times-Roman", 10, 13
    words = LAYOUT_COLS.split(" ")
    idx = words.index("\f")
    first, rest = words[:idx], words[idx + 1:]
    lines, cur = [], ""
    for wd in first:
        trial = (cur + " " + wd).strip()
        if stringWidth(trial, font, size) > col_w:
            lines.append(cur)
            cur = wd
        else:
            cur = trial
    lines.append(cur)
    half = (len(lines) + 1) // 2
    c.setFont(font, size)
    for i, line in enumerate(lines):
        col = 0 if i < half else 1
        row = i if col == 0 else i - half
        c.drawString(54 + col * (col_w + gut), h - 110 - row * leading, line + " ")
    c.showPage()
    # p1: cropped page (CropBox inset) continuing the sentence
    c.setCropBox((36, 36, w - 36, h - 36))
    c.setFont(font, size)
    c.drawString(72, h - 110, " ".join(rest))
    c.drawString(72, h - 140, "A cropped page keeps its own coordinate origin.")
    c.showPage()
    # p2: rotated page
    c.setCropBox((0, 0, w, h))
    # Landscape content: drawn rotated in user space, displayed upright via /Rotate 90.
    c.setPageRotation(90)
    c.saveState()
    c.rotate(90)
    c.setFont(font, 11)
    c.drawString(72, -80, "This rotated page tests the overlay transformation.")
    c.drawString(72, -100, "Highlights must stay on the words at every rotation.")
    c.restoreState()
    c.showPage()
    c.setPageRotation(0)
    # p3: genuinely blank page
    c.showPage()
    # p4: image-only page (simulated scan: text exists only as pixels)
    img = Image.new("L", (600, 200), 255)
    ImageDraw.Draw(img).text((20, 80), "SCANNED TEXT WITHOUT A TEXT LAYER", fill=0)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    c.drawImage(ImageReader(buf), 54, h - 250, width=300, height=100)
    c.showPage()
    c.save()


def make_scanned_pdf(src: Path, path: Path, dpi: int = 150):
    """A simulated scan of `src`: every page is one grey JPEG image, with no text layer at all."""
    import pdfplumber
    from reportlab.lib.utils import ImageReader
    c = canvas.Canvas(str(path), invariant=1)
    with pdfplumber.open(str(src)) as pdf:
        for p in pdf.pages:
            img = p.to_image(resolution=dpi, antialias=True).original.convert("L")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=55)
            buf.seek(0)
            c.setPageSize((float(p.width), float(p.height)))
            c.drawImage(ImageReader(buf), 0, 0, width=float(p.width), height=float(p.height))
            c.showPage()
    c.save()


def make_spread_pdf(src: Path, path: Path, dpi: int = 150):
    """A simulated scan of an open book: pages 2 and 3 of `src` side by side in ONE image, stored
    sideways with /Rotate 90, as a flatbed scanner writes it. No text layer."""
    import pdfplumber
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    with pdfplumber.open(str(src)) as pdf:
        left, right = (pdf.pages[i].to_image(resolution=dpi, antialias=True).original.convert("L") for i in (1, 2))
    margin = 40
    sheet = Image.new("L", (left.width + right.width + 2 * margin, left.height + 2 * margin), 250)
    sheet.paste(left, (margin, margin))
    sheet.paste(right, (margin + left.width, margin))
    stored = sheet.rotate(90, expand=True)                    # the viewer turns it back by /Rotate 90
    buf = io.BytesIO()
    stored.save(buf, format="JPEG", quality=55)
    buf.seek(0)
    w, h = stored.width * 72 / dpi, stored.height * 72 / dpi
    c = canvas.Canvas(str(path), pagesize=(h, w), invariant=1)   # reportlab swaps the two sizes for a turned page
    c.setPageRotation(90)
    c.drawImage(ImageReader(buf), 0, 0, width=w, height=h)
    c.showPage()
    c.save()


def make_encrypted_pdf(path: Path):
    from reportlab.lib.pdfencrypt import StandardEncryption

    c = canvas.Canvas(str(path), pagesize=A5, invariant=1,
                      encrypt=StandardEncryption("fixture-password", canPrint=1))
    c.setFont("Times-Roman", 11)
    c.drawString(72, 500, "This encrypted fixture opens only with its password.")
    c.showPage()
    c.save()


# ---------------------------------------------------------------- audio
RATE = 12000


def synth(segments: list[str], out_wav: Path, pause_ms=300, speed=165) -> list[dict]:
    """Synthesise each segment separately so segment boundaries are known exactly."""
    timeline, frames, pos = [], [], 0
    silence = b"\x00\x00" * (RATE * pause_ms // 1000)
    with tempfile.TemporaryDirectory() as td:
        for i, seg in enumerate(segments):
            raw, wav = Path(td) / f"{i}.raw.wav", Path(td) / f"{i}.wav"
            subprocess.run(["espeak-ng", "-v", "en-gb", "-s", str(speed), "-w", str(raw), seg], check=True)
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(raw), "-ar", str(RATE),
                            "-ac", "1", "-sample_fmt", "s16", str(wav)], check=True)
            with wave.open(str(wav)) as wf:
                data = wf.readframes(wf.getnframes())
            n = len(data) // 2
            timeline.append({"text": seg, "start_ms": round(pos * 1000 / RATE),
                             "end_ms": round((pos + n) * 1000 / RATE)})
            frames += [data, silence]
            pos += n + len(silence) // 2
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes(b"".join(frames))
    return timeline


def write_transcript(path: Path, timeline: list[dict], note: str):
    path.write_text(json.dumps({
        "format": "isre-timed-transcript/1",
        "note": note,
        "granularity": "segment",
        "segments": timeline,
    }, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-audio", action="store_true")
    args = ap.parse_args()
    sample, layout = FIX / "sample", FIX / "layout"
    sample.mkdir(parents=True, exist_ok=True)
    layout.mkdir(parents=True, exist_ok=True)
    # Unicode filename on purpose (T01).
    make_sample_pdf(sample / "Sämple Essay – On Reading Aloud.pdf")
    make_layout_pdf(layout / "layout-cases.pdf")
    make_encrypted_pdf(layout / "encrypted.pdf")
    (FIX / "scan").mkdir(parents=True, exist_ok=True)
    make_scanned_pdf(sample / "Sämple Essay – On Reading Aloud.pdf", FIX / "scan" / "scanned-essay.pdf")
    make_spread_pdf(sample / "Sämple Essay – On Reading Aloud.pdf", FIX / "scan" / "scanned-spread.pdf")
    if args.no_audio:
        return
    if not (shutil.which("espeak-ng") and shutil.which("ffmpeg")):
        raise SystemExit("espeak-ng and ffmpeg are required to regenerate the audio fixtures")
    tl = synth(narration_matched(), sample / "narration-matched.wav")
    write_transcript(sample / "narration-matched.transcript.json", tl,
                     "Synthetic eSpeak NG speech. Segment times are exact synthesis boundaries.")
    (sample / "narration-matched.txt").write_text("\n".join(s["text"] for s in tl) + "\n", encoding="utf-8")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "mm.wav"
        tl2 = synth(narration_mismatched(), tmp)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(tmp), "-codec:a", "libmp3lame",
                        "-b:a", "48k", str(sample / "narración-mismatched.mp3")], check=True)
    write_transcript(sample / "narración-mismatched.transcript.json", tl2,
                     "Synthetic speech that deliberately diverges from the PDF.")


if __name__ == "__main__":
    main()
