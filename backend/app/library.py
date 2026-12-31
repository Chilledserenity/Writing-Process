"""Source library service: approved roots, registration by hash, tracks, extraction and
alignment jobs, cue geometry, reading anchors and progress. Originals are only ever READ."""
from __future__ import annotations

import hashlib
import re
import json
import os
from pathlib import Path

from backend.workers import alignment as al
from backend.workers import extraction as ex

from .db import Database, new_id, now
from .jobs import JobContext, JobRunner

PDF_EXT = {".pdf"}
AUDIO_EXT = {".mp3", ".m4a", ".m4b", ".wav", ".flac", ".ogg", ".opus"}
TRANSCRIPT_EXT = {".json", ".txt"}
MEDIA_TYPES = {".pdf": "application/pdf", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".m4b": "audio/mp4",
               ".wav": "audio/wav", ".flac": "audio/flac", ".ogg": "audio/ogg", ".opus": "audio/ogg"}


class LibraryError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, **extra):
        super().__init__(message)
        self.code, self.message, self.status, self.extra = code, message, status, extra


def _natural_key(name: str):
    """'2 - x' sorts before '10 - x'."""
    return [int(p) if p.isdigit() else p.casefold() for p in re.split(r"(\d+)", name)]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:               # streamed; never loads the file into memory
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def merge_line_rects(tokens: list) -> list[dict]:
    """Per-line rectangles for a token run (ALN-05: never one oversized box for a wrapped sentence)."""
    pages: dict[int, list[list[float]]] = {}
    prev = None
    for t in tokens:
        if t["x0"] is None:
            continue
        key = (t["page_index"], t["block_seq"], t["line_no"])
        rects = pages.setdefault(t["page_index"], [])
        if prev == key and rects:
            r = rects[-1]
            r[0], r[1], r[2], r[3] = min(r[0], t["x0"]), min(r[1], t["y0"]), max(r[2], t["x1"]), max(r[3], t["y1"])
        else:
            rects.append([t["x0"], t["y0"], t["x1"], t["y1"]])
        prev = key
    return [{"page_index": p, "rects": r} for p, r in sorted(pages.items())]


class Library:
    def __init__(self, db: Database, jobs: JobRunner):
        self.db, self.jobs = db, jobs
        jobs.register("extract", self._job_extract)
        jobs.register("align", self._job_align)

    # ------------------------------------------------------------ roots and paths
    def roots(self) -> list[dict]:
        out = []
        for r in self.db.q("SELECT * FROM library_root ORDER BY added_at"):
            d = dict(r)
            d["online"] = Path(r["path"]).is_dir()
            out.append(d)
        return out

    def add_root(self, path: str) -> dict:
        p = Path(path).expanduser()
        if not p.is_absolute() or not p.is_dir():
            raise LibraryError("invalid_root", "The folder does not exist or is not an absolute path.")
        real = p.resolve()
        if real.parent == real:      # "/" or a bare drive such as C:\ would approve everything on it
            raise LibraryError("root_too_broad", "Choose a specific folder, not a whole drive.")
        data = self.db.path.resolve().parent.parent      # <data root>/library/source.sqlite
        if real == data or data in real.parents:
            raise LibraryError("root_too_broad", "The application's own data folder cannot be a library folder.")
        rp = str(real)
        if not self.db.one("SELECT 1 FROM library_root WHERE path=?", (rp,)):
            with self.db.tx() as c:
                c.execute("INSERT INTO library_root VALUES(?,?,?)", (new_id(), rp, now()))
        return dict(self.db.one("SELECT * FROM library_root WHERE path=?", (rp,)))

    def resolve_approved(self, path: str, exts: set[str]) -> Path:
        """Resolve symlinks, then require the real path to sit inside an approved root (SEC-01)."""
        try:
            rp = Path(path).resolve(strict=True)
        except (OSError, RuntimeError, ValueError):
            raise LibraryError("not_found", "File not found.", 404) from None
        if not rp.is_file() or rp.suffix.lower() not in exts:
            raise LibraryError("unsupported_type", "Unsupported file type.")
        for r in self.db.q("SELECT path FROM library_root"):
            try:
                rp.relative_to(r["path"])
                return rp
            except ValueError:
                continue
        raise LibraryError("outside_roots", "The file is outside the approved library folders.", 403)

    def _approved_dir(self, root_id: str, rel: str = "") -> Path:
        root = self.db.one("SELECT path FROM library_root WHERE id=?", (root_id,))
        if not root:
            raise LibraryError("not_found", "Unknown library folder.", 404)
        base = Path(root["path"])
        try:
            target = (base / rel).resolve(strict=True)
            target.relative_to(base)
        except (OSError, ValueError):
            raise LibraryError("outside_roots", "Path is outside the approved folder.", 403) from None
        if not target.is_dir():
            raise LibraryError("not_found", "Folder not found.", 404)
        return target

    def browse(self, root_id: str, rel: str = "") -> dict:
        target = self._approved_dir(root_id, rel)
        base = Path(self.db.one("SELECT path FROM library_root WHERE id=?", (root_id,))["path"])
        dirs, files = [], []
        for e in sorted(target.iterdir(), key=lambda e: e.name.casefold()):
            if e.name.startswith("."):
                continue
            if e.is_dir():
                dirs.append(e.name)
            elif e.suffix.lower() in PDF_EXT | AUDIO_EXT | TRANSCRIPT_EXT:
                kind = "pdf" if e.suffix.lower() in PDF_EXT else "audio" if e.suffix.lower() in AUDIO_EXT else "transcript"
                files.append({"name": e.name, "path": str(e), "kind": kind, "size": e.stat().st_size})
        return {"root": str(base), "rel": str(target.relative_to(base)).replace("\\", "/").strip("."),
                "dirs": dirs, "files": files}

    # ------------------------------------------------------------ documents
    def register(self, path: str, meta: dict | None = None, password: str | None = None) -> dict:
        rp = self.resolve_approved(path, PDF_EXT)
        st = rp.stat()
        digest = sha256_file(rp)
        existing = self.db.one("SELECT * FROM document_version WHERE sha256=?", (digest,))
        if existing:  # byte-identical duplicate: keep one identity, remember the alias
            with self.db.tx() as c:
                c.execute("INSERT OR IGNORE INTO path_alias VALUES(?,?,?,0,?)", (new_id(), existing["id"], str(rp), now()))
                c.execute("UPDATE path_alias SET last_seen=? WHERE path=?", (now(), str(rp)))
                c.execute("UPDATE document_version SET file_status='ok' WHERE id=?", (existing["id"],))
            return {"document_id": existing["document_id"], "version_id": existing["id"], "duplicate": True,
                    "job_id": None, "sha256": digest}
        encrypted, n_pages, info = 0, None, {}
        try:
            n_pages, info = ex.page_count(str(rp), password)
        except ex.EncryptedError:
            encrypted = 1
        except Exception:
            info = {}
        doc_id, ver_id = new_id(), new_id()
        meta = meta or {}
        extracted = {"title": info.get("Title"), "authors": info.get("Author")}
        with self.db.tx() as c:
            c.execute("INSERT INTO document(id,title,authors,year,edition,publisher,doi,isbn,language,metadata_status,"
                      "extracted_metadata,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      (doc_id, meta.get("title") or extracted["title"] or rp.stem, meta.get("authors") or extracted["authors"],
                       meta.get("year"), meta.get("edition"), meta.get("publisher"), meta.get("doi"), meta.get("isbn"),
                       meta.get("language") or "en", "confirmed" if meta.get("confirmed") else "unconfirmed",
                       json.dumps(extracted), now()))
            c.execute("INSERT INTO document_version(id,document_id,sha256,size,mtime_ns,page_count,encrypted,created_at) "
                      "VALUES(?,?,?,?,?,?,?,?)", (ver_id, doc_id, digest, st.st_size, st.st_mtime_ns, n_pages, encrypted, now()))
            c.execute("INSERT INTO path_alias VALUES(?,?,?,1,?)", (new_id(), ver_id, str(rp), now()))
        job_id = self.start_extraction(ver_id, password=password) if not encrypted or password else None
        return {"document_id": doc_id, "version_id": ver_id, "duplicate": False, "job_id": job_id,
                "sha256": digest, "encrypted": bool(encrypted)}

    def update_metadata(self, doc_id: str, meta: dict) -> dict:
        fields = ("title", "authors", "year", "edition", "publisher", "doi", "isbn", "language", "book_title")
        sets = {k: meta[k] for k in fields if k in meta}
        if sets.get("book_title") is not None:
            sets["book_title"] = sets["book_title"].strip() or None
        if "book_title" in sets:
            old = self.db.one("SELECT book_title FROM document WHERE id=?", (doc_id,))
            if old and old["book_title"] != sets["book_title"]:        # joining another book: placed last
                sets["book_seq"] = self._next_book_seq(sets["book_title"]) if sets["book_title"] else None
        if meta.get("confirmed"):
            sets["metadata_status"] = "confirmed"
        if sets:
            with self.db.tx() as c:
                c.execute(f"UPDATE document SET {', '.join(k + '=?' for k in sets)} WHERE id=?", (*sets.values(), doc_id))
        return self.document(doc_id)

    # ------------------------------------------------------------ books made of several PDFs
    def _next_book_seq(self, book_title: str) -> int:
        r = self.db.one("SELECT MAX(book_seq) m FROM document WHERE book_title=?", (book_title,))
        return (r["m"] or 0) + 1

    def book_parts(self, book_title: str) -> list[dict]:
        return [dict(r) for r in self.db.q(
            "SELECT id, title, book_seq FROM document WHERE book_title=? ORDER BY book_seq, created_at", (book_title,))]

    def join_book(self, doc_id: str, other_id: str, book_title: str | None = None) -> dict:
        """Put `other_id` into the same book as `doc_id`, after its existing parts. Each PDF keeps its own
        pages, narration and notes; the book only records that they belong together and in what order."""
        base, other = self.document(doc_id, brief=True), self.document(other_id, brief=True)
        if doc_id == other_id:
            raise LibraryError("same_document", "That PDF is already this entry.", 409)
        title = (book_title or base.get("book_title") or base["title"] or "Untitled book").strip()
        with self.db.tx() as c:
            if base.get("book_title") != title:
                c.execute("UPDATE document SET book_title=? WHERE book_title=?", (title, base.get("book_title") or "\0"))
                c.execute("UPDATE document SET book_title=?, book_seq=COALESCE(book_seq, 1) WHERE id=?", (title, doc_id))
        if other.get("book_title") != title:
            with self.db.tx() as c:
                c.execute("UPDATE document SET book_title=?, book_seq=? WHERE id=?", (title, self._next_book_seq(title), other_id))
        return {"book_title": title, "parts": self.book_parts(title)}

    def leave_book(self, doc_id: str) -> dict:
        self.document(doc_id, brief=True)
        with self.db.tx() as c:
            c.execute("UPDATE document SET book_title=NULL, book_seq=NULL WHERE id=?", (doc_id,))
        return self.document(doc_id, brief=True)

    def move_in_book(self, doc_id: str, earlier: bool) -> dict:
        d = self.document(doc_id, brief=True)
        if not d.get("book_title"):
            raise LibraryError("not_in_book", "This entry is not part of a book.", 409)
        ids = [p["id"] for p in self.book_parts(d["book_title"])]
        i = ids.index(doc_id)
        j = i - 1 if earlier else i + 1
        if 0 <= j < len(ids):
            ids[i], ids[j] = ids[j], ids[i]
        with self.db.tx() as c:
            for n, pid in enumerate(ids, 1):
                c.execute("UPDATE document SET book_seq=? WHERE id=?", (n, pid))
        return {"book_title": d["book_title"], "parts": self.book_parts(d["book_title"])}

    def version(self, version_id: str):
        r = self.db.one("SELECT * FROM document_version WHERE id=?", (version_id,))
        if not r:
            raise LibraryError("not_found", "Unknown document version.", 404)
        return r

    def current_version(self, doc_id: str):
        r = self.db.one("SELECT * FROM document_version WHERE document_id=? ORDER BY created_at DESC LIMIT 1", (doc_id,))
        if not r:
            raise LibraryError("not_found", "Unknown document.", 404)
        return r

    def current_extraction(self, version_id: str):
        return self.db.one("SELECT * FROM extraction_run WHERE version_id=? AND status='done' ORDER BY revision DESC LIMIT 1",
                           (version_id,))

    def file_for_version(self, version_id: str) -> Path:
        """Locate the original. A moved/offline/changed file yields a relink action, never a silent substitute."""
        v = self.version(version_id)
        for a in self.db.q("SELECT path FROM path_alias WHERE version_id=? ORDER BY is_primary DESC, last_seen DESC", (version_id,)):
            p = Path(a["path"])
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_size == v["size"] and st.st_mtime_ns == v["mtime_ns"]:
                return p
            if sha256_file(p) == v["sha256"]:        # touched but identical: refresh the fast detector
                with self.db.tx() as c:
                    c.execute("UPDATE document_version SET mtime_ns=?, file_status='ok' WHERE id=?", (st.st_mtime_ns, version_id))
                return p
            with self.db.tx() as c:
                c.execute("UPDATE document_version SET file_status='changed' WHERE id=?", (version_id,))
            raise LibraryError("source_changed", "The file at this location has different content. Register it as a new "
                               "version or relink the original.", 409, action="relink")
        with self.db.tx() as c:
            c.execute("UPDATE document_version SET file_status='missing' WHERE id=?", (version_id,))
        raise LibraryError("source_missing", "The original file is not available (moved or drive offline). "
                           "Notes and progress are kept; relink the file to continue.", 409, action="relink")

    def relink(self, version_id: str, path: str) -> dict:
        v = self.version(version_id)
        rp = self.resolve_approved(path, PDF_EXT)
        if sha256_file(rp) != v["sha256"]:
            raise LibraryError("hash_mismatch", "That file has different content from the registered edition. "
                               "It was not linked; register it as a separate document instead.", 409)
        st = rp.stat()
        with self.db.tx() as c:
            c.execute("UPDATE path_alias SET is_primary=0 WHERE version_id=?", (version_id,))
            c.execute("INSERT INTO path_alias VALUES(?,?,?,1,?) ON CONFLICT(path) DO UPDATE SET is_primary=1, last_seen=excluded.last_seen",
                      (new_id(), version_id, str(rp), now()))
            c.execute("UPDATE document_version SET file_status='ok', mtime_ns=?, size=? WHERE id=?", (st.st_mtime_ns, st.st_size, version_id))
        return {"relinked": True, "path": str(rp)}

    def documents(self) -> list[dict]:
        return [self.document(r["id"], brief=True) for r in self.db.q("SELECT id FROM document ORDER BY created_at DESC")]

    def document(self, doc_id: str, brief: bool = False) -> dict:
        d = self.db.one("SELECT * FROM document WHERE id=?", (doc_id,))
        if not d:
            raise LibraryError("not_found", "Unknown document.", 404)
        out = dict(d)
        out["extracted_metadata"] = json.loads(out["extracted_metadata"] or "{}")
        out["book"] = None
        if out.get("book_title"):
            parts = self.book_parts(out["book_title"])
            i = [p["id"] for p in parts].index(doc_id)
            out["book"] = {"title": out["book_title"], "parts": parts, "position": i + 1,
                           "previous": parts[i - 1] if i else None, "next": parts[i + 1] if i + 1 < len(parts) else None}
        v = self.current_version(doc_id)
        out["version"] = {k: v[k] for k in ("id", "sha256", "size", "page_count", "file_status", "encrypted")}
        out["version"]["paths"] = [a["path"] for a in self.db.q("SELECT path FROM path_alias WHERE version_id=? ORDER BY is_primary DESC", (v["id"],))]
        er = self.db.one("SELECT * FROM extraction_run WHERE version_id=? ORDER BY revision DESC LIMIT 1", (v["id"],))
        out["extraction"] = None
        if er:
            counts = {r["status"]: r["n"] for r in self.db.q("SELECT status, COUNT(*) n FROM page WHERE extraction_id=? GROUP BY status", (er["id"],))}
            out["extraction"] = {"id": er["id"], "revision": er["revision"], "status": er["status"],
                                 "engine": f'{er["engine"]} {er["engine_version"]}', "page_status_counts": counts}
        out["tracks"] = []
        for t in self.db.q("SELECT * FROM audio_track WHERE version_id=? ORDER BY seq, created_at", (v["id"],)):
            td = {k: t[k] for k in ("id", "seq", "chapter_label", "page_start", "page_end", "duration_ms", "format",
                                    "file_status", "language", "sha256")}
            td["filename"] = Path(t["path"]).name
            td["has_transcript"] = bool(t["transcript_path"])
            a = self.db.one("SELECT id,status,stats,engine FROM alignment_run WHERE track_id=? AND is_current=1", (t["id"],))
            td["alignment"] = {"id": a["id"], "status": a["status"], "engine": a["engine"],
                               "stats": json.loads(a["stats"] or "null")} if a else None
            p = self.db.one("SELECT time_ms, playback_rate, follow, updated_at, last_open FROM reading_progress WHERE track_id=?", (t["id"],))
            td["progress"] = dict(p) if p else None
            out["tracks"].append(td)
        if not brief and er:
            out["pages"] = [dict(r) for r in self.db.q(
                "SELECT page_index,pdf_label,printed_label,printed_label_confirmed,width,height,rotation,status,status_reason,error "
                "FROM page WHERE extraction_id=? ORDER BY page_index", (er["id"],))]
        out["jobs"] = [dict(r) for r in self.db.q(
            "SELECT id,kind,status,progress,total,message,error FROM job WHERE target_id IN(?, ?) OR target_id IN "
            "(SELECT id FROM audio_track WHERE version_id=?) ORDER BY created_at DESC LIMIT 6", (doc_id, v["id"], v["id"]))]
        return out

    # ------------------------------------------------------------ extraction
    def start_extraction(self, version_id: str, password: str | None = None) -> str:
        self.file_for_version(version_id)
        return self.jobs.submit("extract", version_id, {"version_id": version_id},
                                secret={"password": password} if password else None)

    def _job_extract(self, ctx: JobContext, payload: dict) -> dict:
        ver = self.version(payload["version_id"])
        path = self.file_for_version(ver["id"])
        password = (self.jobs.secrets.get(ctx.id) or {}).get("password")
        n, _ = ex.page_count(str(path), password)
        ocr = ex.find_tesseract()
        rev = (self.db.one("SELECT COALESCE(MAX(revision),0) FROM extraction_run WHERE version_id=?", (ver["id"],))[0]) + 1
        eid = new_id()
        with self.db.tx() as c:
            c.execute("INSERT INTO extraction_run(id,version_id,revision,engine,engine_version,status,created_at) VALUES(?,?,?,?,?,?,?)",
                      (eid, ver["id"], rev, ex.ENGINE, ex.engine_version(ocr), "running", now()))
            c.execute("UPDATE document_version SET page_count=?, encrypted=? WHERE id=?", (n, int(bool(password)), ver["id"]))
        pages = []
        for res in ex.extract_pages(str(path), password, should_cancel=ctx.cancelled, ocr=ocr):
            pages.append(res)
            if res.ocr or len(pages) % 5 == 0 or len(pages) == n:
                ctx.progress(len(pages), n, "reading scanned pages" if res.ocr else "extracting pages")
        ctx.check()
        asm = ex.assemble(pages)
        norm_by_page: dict[int, list[str]] = {}
        for t in asm.tokens:
            if t.norm:
                norm_by_page.setdefault(t.page_index, []).append(t.norm)
        with self.db.tx() as c:
            for pg in pages:
                c.execute("INSERT INTO page(extraction_id,page_index,pdf_label,printed_label,width,height,rotation,mediabox,cropbox,"
                          "status,status_reason,raw_text,norm_text,error) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (eid, pg.page_index, pg.pdf_label, pg.printed_label, pg.width, pg.height, pg.rotation,
                           json.dumps(pg.mediabox), json.dumps(pg.cropbox), pg.status, pg.status_reason, pg.raw_text,
                           " ".join(norm_by_page.get(pg.page_index, [])), pg.error))
            c.executemany("INSERT INTO block VALUES(?,?,?,?,?,?,?,?,?)",
                          [(eid, b["seq"], b["page_index"], b["role"], b["text"], b["norm_text"], b["tok_start"], b["tok_end"],
                            b["order_uncertain"]) for b in asm.blocks])
            c.executemany("INSERT INTO block_fts(norm_text, extraction_id, seq) VALUES(?,?,?)",
                          [(b["norm_text"], eid, b["seq"]) for b in asm.blocks])
            c.executemany("INSERT INTO sentence VALUES(?,?,?,?,?,?,?,?,?)",
                          [(eid, s["seq"], s["role"], s["text"], s["norm_text"], s["page_start"], s["page_end"], s["tok_start"],
                            s["tok_end"]) for s in asm.sentences])
            c.executemany("INSERT INTO token VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          [(eid, i, asm.token_sentence[i], asm.token_block[i], t.page_index, t.line_no, t.role, t.text, t.norm,
                            *t.rect) for i, t in enumerate(asm.tokens)])
            c.execute("UPDATE extraction_run SET status='done', finished_at=? WHERE id=?", (now(), eid))
        counts: dict[str, int] = {}
        for pg in pages:
            counts[pg.status] = counts.get(pg.status, 0) + 1
        return {"extraction_id": eid, "revision": rev, "pages": n, "page_status_counts": counts, "tokens": len(asm.tokens)}

    def page_tokens(self, version_id: str, page_index: int) -> dict:
        er = self.current_extraction(version_id)
        if not er:
            raise LibraryError("not_extracted", "Text has not been extracted yet.", 409)
        rows = self.db.q("SELECT seq,sentence_seq,role,x0,y0,x1,y1 FROM token WHERE extraction_id=? AND page_index=? ORDER BY seq",
                         (er["id"], page_index))
        return {"extraction_id": er["id"], "page_index": page_index,
                "coordinate_space": "pdf-user-space; points; origin bottom-left of unrotated MediaBox; [x0,y0,x1,y1]",
                "tokens": [[r["seq"], r["sentence_seq"], r["role"], r["x0"], r["y0"], r["x1"], r["y1"]] for r in rows]}

    # ------------------------------------------------------------ tracks
    def add_track(self, doc_id: str, path: str, chapter_label=None, page_start=None, page_end=None,
                  transcript_path=None, language="en") -> dict:
        ver = self.current_version(doc_id)
        rp = self.resolve_approved(path, AUDIO_EXT)
        st = rp.stat()
        had = self.db.one("SELECT id, transcript_path FROM audio_track WHERE version_id=? AND path=?", (ver["id"], str(rp)))
        if had:      # the same file is already attached: do not create a second track
            return {"track_id": had["id"], "existing": True, "has_transcript": bool(had["transcript_path"])}
        tp = self.resolve_approved(transcript_path, TRANSCRIPT_EXT) if transcript_path else self.find_timing_file(rp)
        n = ver["page_count"] or 0
        if page_start is not None and page_end is not None and not (0 <= page_start <= page_end < max(n, 1)):
            raise LibraryError("invalid_range", "Page range is outside the document (use zero-based physical page indices).")
        tid = new_id()
        seq = self.db.one("SELECT COALESCE(MAX(seq),-1)+1 FROM audio_track WHERE version_id=?", (ver["id"],))[0]
        with self.db.tx() as c:
            c.execute("INSERT INTO audio_track(id,version_id,seq,chapter_label,page_start,page_end,path,sha256,size,mtime_ns,"
                      "duration_ms,format,transcript_path,transcript_sha256,language,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (tid, ver["id"], seq, chapter_label or rp.stem, page_start, page_end, str(rp), sha256_file(rp), st.st_size,
                       st.st_mtime_ns, audio_duration_ms(rp), rp.suffix.lower().lstrip("."), str(tp) if tp else None,
                       sha256_file(tp) if tp else None, language, now()))
        return {"track_id": tid, "existing": False, "has_transcript": bool(tp)}

    def find_timing_file(self, audio: Path) -> Path | None:
        """A timing file saved beside the narration is used without being asked for:
        '<name>.transcript.json' next to the audio, or 'timing/<name>.json' (written by VoiceReader).
        Only files inside an approved folder are considered."""
        for cand in (audio.with_name(audio.stem + ".transcript.json"), audio.parent / "timing" / (audio.stem + ".json")):
            if cand.is_file():
                try:
                    return self.resolve_approved(str(cand), TRANSCRIPT_EXT)
                except LibraryError:
                    continue
        return None

    def add_tracks_from_folder(self, doc_id: str, root_id: str, rel: str = "") -> dict:
        """Attach every narration file in one approved folder as a chapter track (in name order)
        and queue alignment for those that have a timing file. Files already attached are skipped."""
        folder = self._approved_dir(root_id, rel)
        files = sorted((f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_EXT and not f.name.startswith(".")),
                       key=lambda f: _natural_key(f.name))
        if not files:
            raise LibraryError("no_audio", "There are no narration files in this folder.")
        out = []
        for f in files:
            r = self.add_track(doc_id, str(f))
            job = None
            if not r["existing"] and r["has_transcript"]:
                job = self.start_alignment(r["track_id"])["job_id"]
            out.append({"track_id": r["track_id"], "name": f.name, "existing": r["existing"],
                        "has_transcript": r["has_transcript"], "job_id": job})
        return {"tracks": out, "added": sum(not t["existing"] for t in out),
                "without_timing": sum(not t["has_transcript"] for t in out)}

    def track(self, track_id: str):
        t = self.db.one("SELECT * FROM audio_track WHERE id=?", (track_id,))
        if not t:
            raise LibraryError("not_found", "Unknown track.", 404)
        return t

    def audio_file(self, track_id: str) -> Path:
        t = self.track(track_id)
        p = Path(t["path"])
        try:
            st = p.stat()
        except OSError:
            with self.db.tx() as c:
                c.execute("UPDATE audio_track SET file_status='missing' WHERE id=?", (track_id,))
            raise LibraryError("source_missing", "The narration file is not available; relink or replace it.", 409, action="relink") from None
        if (st.st_size, st.st_mtime_ns) != (t["size"], t["mtime_ns"]) and sha256_file(p) != t["sha256"]:
            with self.db.tx() as c:   # different audio: cached alignment must not be trusted
                c.execute("UPDATE audio_track SET file_status='changed' WHERE id=?", (track_id,))
                c.execute("UPDATE alignment_run SET is_current=0 WHERE track_id=?", (track_id,))
            raise LibraryError("source_changed", "The narration file has changed. Replace the track audio to re-align.", 409, action="replace")
        return p

    def replace_audio(self, track_id: str, path: str, transcript_path: str | None = None) -> dict:
        """Point the track at different audio. The old alignment is retired, not reused (T07)."""
        self.track(track_id)
        rp = self.resolve_approved(path, AUDIO_EXT)
        tp = self.resolve_approved(transcript_path, TRANSCRIPT_EXT) if transcript_path else None
        st = rp.stat()
        with self.db.tx() as c:
            c.execute("UPDATE audio_track SET path=?, sha256=?, size=?, mtime_ns=?, duration_ms=?, format=?, transcript_path=?, "
                      "transcript_sha256=?, file_status='ok' WHERE id=?",
                      (str(rp), sha256_file(rp), st.st_size, st.st_mtime_ns, audio_duration_ms(rp), rp.suffix.lower().lstrip("."),
                       str(tp) if tp else None, sha256_file(tp) if tp else None, track_id))
            c.execute("UPDATE alignment_run SET is_current=0 WHERE track_id=?", (track_id,))
            c.execute("DELETE FROM manual_anchor WHERE track_id=?", (track_id,))
            c.execute("DELETE FROM reading_progress WHERE track_id=?", (track_id,))
        return {"replaced": True}

    # ------------------------------------------------------------ removal (library records only)
    def _busy(self, *target_ids: str) -> None:
        marks = ",".join("?" * len(target_ids))
        if target_ids and self.db.one(f"SELECT 1 FROM job WHERE status IN('queued','running') AND target_id IN({marks})", target_ids):
            raise LibraryError("busy", "This is still being processed. Wait for it to finish, or cancel it, then try again.", 409)

    @staticmethod
    def _drop_track(c, track_id: str) -> None:
        c.execute("DELETE FROM cue WHERE alignment_id IN(SELECT id FROM alignment_run WHERE track_id=?)", (track_id,))
        c.execute("DELETE FROM alignment_gap WHERE alignment_id IN(SELECT id FROM alignment_run WHERE track_id=?)", (track_id,))
        c.execute("DELETE FROM alignment_run WHERE track_id=?", (track_id,))
        c.execute("DELETE FROM manual_anchor WHERE track_id=?", (track_id,))
        c.execute("DELETE FROM reading_progress WHERE track_id=?", (track_id,))
        c.execute("DELETE FROM reading_anchor WHERE track_id=?", (track_id,))
        c.execute("DELETE FROM audio_track WHERE id=?", (track_id,))

    def remove_track(self, track_id: str) -> dict:
        """Forget one narration track: its matching to the page and its reading position.
        The audio file itself is not touched."""
        t = self.track(track_id)
        self._busy(track_id)
        with self.db.tx() as c:
            self._drop_track(c, track_id)
        return {"removed": True, "audio_file_untouched": t["path"]}

    def remove_document(self, doc_id: str) -> dict:
        """Forget one library entry: everything this application derived from the PDF (page text, narration
        tracks, matching, reading positions). The PDF, the audio files and the user's notes are not touched;
        notes keep the citation details saved with them."""
        self.document(doc_id, brief=True)
        versions = [r["id"] for r in self.db.q("SELECT id FROM document_version WHERE document_id=?", (doc_id,))]
        tracks = [r["id"] for v in versions for r in self.db.q("SELECT id FROM audio_track WHERE version_id=?", (v,))]
        self._busy(doc_id, *versions, *tracks)
        paths = [r["path"] for v in versions for r in self.db.q("SELECT path FROM path_alias WHERE version_id=?", (v,))]
        with self.db.tx() as c:
            for t in tracks:
                self._drop_track(c, t)
            for v in versions:
                for table in ("token", "sentence", "block", "page"):
                    c.execute(f"DELETE FROM {table} WHERE extraction_id IN(SELECT id FROM extraction_run WHERE version_id=?)", (v,))
                c.execute("DELETE FROM extraction_run WHERE version_id=?", (v,))
                c.execute("DELETE FROM reading_anchor WHERE version_id=?", (v,))
                c.execute("DELETE FROM path_alias WHERE version_id=?", (v,))
                c.execute("DELETE FROM document_version WHERE id=?", (v,))
            c.execute("DELETE FROM document WHERE id=?", (doc_id,))
        return {"removed": True, "version_ids": versions, "tracks_removed": len(tracks), "files_untouched": paths}

    # ------------------------------------------------------------ alignment
    def _cache_key(self, t, er, engine: str, settings: dict) -> str:
        ver = self.version(t["version_id"])
        manual = [(m["sentence_seq"], m["time_ms"]) for m in
                  self.db.q("SELECT sentence_seq,time_ms FROM manual_anchor WHERE track_id=? AND extraction_id=? ORDER BY time_ms", (t["id"], er["id"]))]
        blob = json.dumps([ver["sha256"], er["id"], t["sha256"], t["transcript_sha256"], t["page_start"], t["page_end"],
                           engine, settings, al.MAPPING_VERSION, manual], sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()

    def start_alignment(self, track_id: str, engine: str = "auto", eligible_roles: list[str] | None = None) -> dict:
        t = self.track(track_id)
        er = self.current_extraction(t["version_id"])
        if not er:
            raise LibraryError("not_extracted", "Extract the document text before aligning.", 409)
        if engine == "auto":
            engine = "timed_transcript" if (t["transcript_path"] and t["transcript_path"].endswith(".json")) else "faster_whisper"
        settings = {"eligible_roles": sorted(eligible_roles or al.ELIGIBLE_DEFAULT)}
        key = self._cache_key(t, er, engine, settings)
        hit = self.db.one("SELECT id FROM alignment_run WHERE track_id=? AND cache_key=? AND status='done'", (track_id, key))
        if hit:   # identical inputs -> reuse; make it current again
            with self.db.tx() as c:
                c.execute("UPDATE alignment_run SET is_current=(id=?) WHERE track_id=?", (hit["id"], track_id))
            return {"job_id": None, "alignment_id": hit["id"], "reused": True}
        jid = self.jobs.submit("align", track_id, {"track_id": track_id, "engine": engine, "settings": settings, "cache_key": key})
        return {"job_id": jid, "alignment_id": None, "reused": False}

    def _load_tokens(self, eid: str):
        toks = [dict(r) for r in self.db.q("SELECT seq,sentence_seq,role,norm,page_index,text FROM token WHERE extraction_id=? ORDER BY seq", (eid,))]
        sents = [dict(r) for r in self.db.q("SELECT * FROM sentence WHERE extraction_id=? ORDER BY seq", (eid,))]
        return toks, sents

    def _job_align(self, ctx: JobContext, payload: dict) -> dict:
        t = self.track(payload["track_id"])
        er = self.current_extraction(t["version_id"])
        audio = self.audio_file(t["id"])
        engine, settings = payload["engine"], payload["settings"]
        ctx.progress(0, 3, "reading narration timing")
        if engine == "timed_transcript":
            tp = Path(t["transcript_path"])
            if sha256_file(tp) != t["transcript_sha256"]:
                raise LibraryError("source_changed", "The transcript file has changed since it was attached.")
            hyp, basis = al.words_from_timed_transcript(json.loads(tp.read_text(encoding="utf-8")), t["duration_ms"])
        elif engine == "faster_whisper":
            from backend.workers.transcribe import asr_words
            hyp, basis = asr_words(audio, t["language"], ctx.cancelled)
        else:
            raise LibraryError("unknown_engine", f"Unknown alignment engine '{engine}'.")
        ctx.check()
        ctx.progress(1, 3, "matching narration to text")
        toks, sents = self._load_tokens(er["id"])
        rng = (t["page_start"], t["page_end"]) if t["page_start"] is not None and t["page_end"] is not None else None
        res = al.build_alignment(toks, sents, hyp, eligible_roles=tuple(settings["eligible_roles"]), page_range=rng,
                                 duration_ms=t["duration_ms"], timing_basis=basis)
        manual = [dict(m) for m in self.db.q("SELECT sentence_seq,time_ms FROM manual_anchor WHERE track_id=? AND extraction_id=?", (t["id"], er["id"]))]
        cues = al.apply_manual_anchors(res["cues"], manual, {s["seq"]: s for s in sents}) if manual else res["cues"]
        res["stats"]["manual_cues"] = len(manual)
        ctx.check()
        aid = new_id()
        with self.db.tx() as c:
            c.execute("UPDATE alignment_run SET is_current=0 WHERE track_id=?", (t["id"],))   # old runs stay available
            c.execute("INSERT INTO alignment_run(id,track_id,extraction_id,cache_key,engine,settings,mapping_version,status,stats,is_current,created_at) "
                      "VALUES(?,?,?,?,?,?,?,?,?,1,?)", (aid, t["id"], er["id"], payload["cache_key"], engine, json.dumps(settings),
                                                        al.MAPPING_VERSION, "done", json.dumps(res["stats"]), now()))
            c.executemany("INSERT INTO cue VALUES(?,?,?,?,?,?,?,?,?,?)",
                          [(aid, i, q["sentence_seq"], q["tok_start"], q["tok_end"], q["start_ms"], q["end_ms"], q["confidence"],
                            q["status"], q["granularity"]) for i, q in enumerate(cues)])
            c.executemany("INSERT INTO alignment_gap VALUES(?,?,?,?,?,?,?,?)",
                          [(aid, i, g["kind"], g["tok_start"], g["tok_end"], g["start_ms"], g["end_ms"], g["text"])
                           for i, g in enumerate(res["gaps"])])
        ctx.progress(3, 3, "alignment stored")
        return {"alignment_id": aid, "stats": res["stats"]}

    def add_manual_anchor(self, track_id: str, sentence_seq: int, time_ms: int) -> dict:
        t = self.track(track_id)
        er = self.current_extraction(t["version_id"])
        if not er or not self.db.one("SELECT 1 FROM sentence WHERE extraction_id=? AND seq=?", (er["id"], sentence_seq)):
            raise LibraryError("not_found", "Unknown passage.", 404)
        if time_ms < 0 or (t["duration_ms"] and time_ms > t["duration_ms"]):
            raise LibraryError("invalid_time", "Time is outside the track.")
        with self.db.tx() as c:
            c.execute("DELETE FROM manual_anchor WHERE track_id=? AND extraction_id=? AND sentence_seq=?", (track_id, er["id"], sentence_seq))
            c.execute("INSERT INTO manual_anchor VALUES(?,?,?,?,?,?)", (new_id(), track_id, er["id"], sentence_seq, time_ms, now()))
        cur = self.db.one("SELECT engine, settings FROM alignment_run WHERE track_id=? ORDER BY created_at DESC LIMIT 1", (track_id,))
        return self.start_alignment(track_id, cur["engine"] if cur else "auto",
                                    json.loads(cur["settings"])["eligible_roles"] if cur else None)

    def cues(self, track_id: str) -> dict:
        t = self.track(track_id)
        a = self.db.one("SELECT * FROM alignment_run WHERE track_id=? AND is_current=1 AND status='done'", (track_id,))
        if not a:
            return {"alignment": None, "cues": [], "gaps": [],
                    "message": "No alignment for this track. Audio plays normally; highlights are unavailable."}
        toks = self.db.q("SELECT seq,sentence_seq,block_seq,page_index,line_no,x0,y0,x1,y1 FROM token WHERE extraction_id=? ORDER BY seq",
                         (a["extraction_id"],))
        sents = {s["seq"]: s for s in self.db.q("SELECT seq,text,page_start,page_end FROM sentence WHERE extraction_id=?", (a["extraction_id"],))}
        labels = self._page_labels(a["extraction_id"])
        cues = []
        for c in self.db.q("SELECT * FROM cue WHERE alignment_id=? ORDER BY seq", (a["id"],)):
            run = [x for x in toks[c["tok_start"]:c["tok_end"] + 1] if x["sentence_seq"] == c["sentence_seq"]]
            s = sents.get(c["sentence_seq"])
            cues.append({"seq": c["seq"], "sentence_seq": c["sentence_seq"], "tok_start": c["tok_start"], "tok_end": c["tok_end"],
                         "start_ms": c["start_ms"], "end_ms": c["end_ms"], "confidence": c["confidence"], "status": c["status"],
                         "granularity": c["granularity"], "page_index": run[0]["page_index"] if run else None,
                         "page_label": labels.get(run[0]["page_index"]) if run else None,
                         "text": s["text"] if s else "", "rects": merge_line_rects(run)})
        gaps = [dict(g) for g in self.db.q("SELECT seq,kind,tok_start,tok_end,start_ms,end_ms,text FROM alignment_gap WHERE alignment_id=? ORDER BY seq", (a["id"],))]
        for g in gaps:
            if g["tok_start"] is not None:
                g["page_index"] = toks[g["tok_start"]]["page_index"]
                g["sentence_seq"] = toks[g["tok_start"]]["sentence_seq"]
        return {"alignment": {"id": a["id"], "engine": a["engine"], "status": a["status"], "stats": json.loads(a["stats"]),
                              "extraction_id": a["extraction_id"], "created_at": a["created_at"], "mapping_version": a["mapping_version"]},
                "track": {"id": t["id"], "duration_ms": t["duration_ms"], "page_start": t["page_start"], "page_end": t["page_end"]},
                "time_unit": "integer milliseconds on the original track clock",
                "coordinate_space": "pdf-user-space; points; origin bottom-left of unrotated MediaBox; [x0,y0,x1,y1]",
                "cues": cues, "gaps": gaps}

    def alignment_preview(self, track_id: str) -> dict:
        """ALN-04: samples from the beginning, middle and end, plus every unmatched/uncertain region."""
        data = self.cues(track_id)
        cs = data["cues"]
        if not cs:
            return {**data, "samples": []}
        picks = sorted({0, len(cs) // 2, len(cs) - 1})
        return {"alignment": data["alignment"], "gaps": data["gaps"],
                "samples": [{"position": ("beginning", "middle", "end")[min(i, 2)] if len(picks) == 3 else "sample",
                             **{k: cs[p][k] for k in ("seq", "start_ms", "end_ms", "status", "confidence", "text", "page_label", "page_index")}}
                            for i, p in enumerate(picks)],
                "uncertain_cues": [{k: c[k] for k in ("seq", "start_ms", "status", "confidence", "text")} for c in cs if c["status"] != "matched"]}

    # ------------------------------------------------------------ anchors and progress
    def _page_labels(self, eid: str) -> dict[int, str]:
        return {r["page_index"]: (r["printed_label"] or r["pdf_label"] or str(r["page_index"] + 1))
                for r in self.db.q("SELECT page_index, printed_label, pdf_label FROM page WHERE extraction_id=?", (eid,))}

    def describe_anchor(self, version_id: str, track_id: str | None, time_ms: int, selection: dict | None = None,
                        page_index: int | None = None) -> dict:
        """Resolve a reading position to the last ACTUALLY SPOKEN aligned sentence (RD-04) —
        never to whatever happens to be visible on screen."""
        ver = self.version(version_id)
        doc = self.db.one("SELECT * FROM document WHERE id=?", (ver["document_id"],))
        er = self.current_extraction(version_id)
        out = {"id": new_id(), "version_id": version_id, "version_sha256": ver["sha256"], "extraction_id": er["id"] if er else None,
               "track_id": track_id, "time_ms": int(time_ms), "cue_seq": None, "sentence_seq": None, "tok_start": None,
               "tok_end": None, "page_index": page_index, "page_label": None, "passage_text": None, "aligned": False,
               "selection": None, "captured_at": now(), "cite_title": doc["title"], "cite_authors": doc["authors"],
               "cite_year": doc["year"], "cite_edition": doc["edition"]}
        if er and track_id:
            a = self.db.one("SELECT id FROM alignment_run WHERE track_id=? AND is_current=1 AND status='done' AND extraction_id=?", (track_id, er["id"]))
            if a:
                c = self.db.one("SELECT * FROM cue WHERE alignment_id=? AND start_ms<=? ORDER BY start_ms DESC LIMIT 1", (a["id"], time_ms))
                if c:
                    out.update(cue_seq=c["seq"], sentence_seq=c["sentence_seq"], tok_start=c["tok_start"], tok_end=c["tok_end"], aligned=True)
        if er and out["sentence_seq"] is not None:
            s = self.db.one("SELECT * FROM sentence WHERE extraction_id=? AND seq=?", (er["id"], out["sentence_seq"]))
            out.update(page_index=s["page_start"], passage_text=s["text"])
        if er and selection and selection.get("tok_start") is not None:
            a0, a1 = int(selection["tok_start"]), int(selection["tok_end"])
            n = self.db.one("SELECT COUNT(*) FROM token WHERE extraction_id=?", (er["id"],))[0]
            if 0 <= a0 <= a1 < n and a1 - a0 <= 600:
                text = " ".join(r["text"] for r in self.db.q("SELECT text FROM token WHERE extraction_id=? AND seq BETWEEN ? AND ? ORDER BY seq", (er["id"], a0, a1)))
                pg = self.db.one("SELECT page_index FROM token WHERE extraction_id=? AND seq=?", (er["id"], a0))[0]
                out["selection"] = {"tok_start": a0, "tok_end": a1, "text": text, "page_index": pg}
        if er and out["page_index"] is not None:
            out["page_label"] = self._page_labels(er["id"]).get(out["page_index"])
        return out

    def save_progress(self, track_id: str, time_ms: int, playback_rate: float, follow: bool, client_seq: int) -> dict:
        t = self.track(track_id)
        if time_ms < 0 or not (0.25 <= playback_rate <= 4):
            raise LibraryError("invalid_progress", "Invalid position or rate.")
        cur = self.db.one("SELECT client_seq FROM reading_progress WHERE track_id=?", (track_id,))
        if cur and client_seq <= cur["client_seq"]:
            return {"applied": False, "reason": "stale client sequence"}
        anchor = self.describe_anchor(t["version_id"], track_id, time_ms)
        with self.db.tx() as c:
            c.execute("INSERT INTO reading_anchor(id,version_id,extraction_id,track_id,time_ms,cue_seq,sentence_seq,token_seq,page_index,"
                      "page_label,selection,captured_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      (anchor["id"], t["version_id"], anchor["extraction_id"], track_id, time_ms, anchor["cue_seq"], anchor["sentence_seq"],
                       anchor["tok_start"], anchor["page_index"], anchor["page_label"], None, anchor["captured_at"]))
            old = c.execute("SELECT anchor_id FROM reading_progress WHERE track_id=?", (track_id,)).fetchone()
            c.execute("INSERT INTO reading_progress(track_id,version_id,anchor_id,time_ms,playback_rate,follow,client_seq,updated_at,last_open) "
                      "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(track_id) DO UPDATE SET anchor_id=excluded.anchor_id, time_ms=excluded.time_ms, "
                      "playback_rate=excluded.playback_rate, follow=excluded.follow, client_seq=excluded.client_seq, updated_at=excluded.updated_at",
                      (track_id, t["version_id"], anchor["id"], time_ms, playback_rate, int(follow), client_seq, now(), now()))
            if old and old[0]:
                c.execute("DELETE FROM reading_anchor WHERE id=?", (old[0],))    # keep only the latest checkpoint anchor
        return {"applied": True, "time_ms": time_ms}

    def progress(self, track_id: str) -> dict | None:
        self.track(track_id)
        with self.db.tx() as c:
            c.execute("UPDATE reading_progress SET last_open=? WHERE track_id=?", (now(), track_id))
        p = self.db.one("SELECT p.*, a.page_index, a.page_label, a.sentence_seq FROM reading_progress p LEFT JOIN reading_anchor a "
                        "ON a.id=p.anchor_id WHERE p.track_id=?", (track_id,))
        return dict(p) if p else None


def audio_duration_ms(path: Path) -> int | None:
    try:
        from tinytag import TinyTag
        d = TinyTag.get(str(path)).duration
        return round(d * 1000) if d else None
    except Exception:
        return None
