"""Local HTTP API and static UI host. Loopback only; see docs/SECURITY.md for the threat model."""
from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from backend.workers import extraction as ex_worker
from backend.workers.transcribe import TranscriberUnavailable, make_transcriber

from . import __version__
from .backup import create_backup
from .config import Settings
from .db import Database, new_id, now
from .jobs import JobRunner
from .library import MEDIA_TYPES, Library, LibraryError
from .notes import NoteError, Notes
from .retrieval import Retrieval
from .sandbox import SandboxError, SandboxManager, make_provider

log = logging.getLogger("isre")
MODES = ("idle", "preparing", "paused", "reading", "sandbox_listening", "sandbox_speaking", "note_recording", "note_review", "error")
NOTE_MODES = ("note_recording", "note_review")
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
MAX_AUDIO_UPLOAD = 60 * 1024 * 1024


class Core:
    """Wires the three environments together WITHOUT sharing handles across the boundary."""

    def __init__(self, settings: Settings):
        self.settings = settings
        settings.ensure_dirs()
        self.source = Database(settings.source_db, "source")
        self.corpus = Database(settings.corpus_db, "corpus")
        self.jobs = JobRunner(self.source)
        self.library = Library(self.source, self.jobs)
        self.retrieval = Retrieval(Database(settings.source_db, "source", readonly=True))
        self.sandbox = SandboxManager(self.retrieval, make_provider(settings), settings, self._usage_today, self._add_usage)
        self.notes = Notes(self.corpus)
        self.dictation = make_transcriber(settings.transcriber, settings.whisper_model)     # note mode
        self.sandbox_stt = make_transcriber(settings.transcriber, settings.whisper_model)   # separate adapter instance
        self.token = secrets.token_urlsafe(32)
        self.mode = "idle"

    def _usage_today(self) -> int:
        r = self.source.one("SELECT tokens FROM usage_ledger WHERE day=?", (now()[:10],))
        return r[0] if r else 0

    def _add_usage(self, n: int):
        with self.source.tx() as c:
            c.execute("INSERT INTO usage_ledger VALUES(?,?) ON CONFLICT(day) DO UPDATE SET tokens=tokens+excluded.tokens", (now()[:10], n))

    def close(self):
        self.sandbox.end_all()
        self.jobs.shutdown()


# ------------------------------------------------------------------ request models
class RootIn(BaseModel):
    path: str


class MetaIn(BaseModel):
    title: str | None = None
    authors: str | None = None
    year: str | None = None
    edition: str | None = None
    publisher: str | None = None
    doi: str | None = None
    isbn: str | None = None
    language: str | None = None
    book_title: str | None = None
    confirmed: bool = False


class BookJoinIn(BaseModel):
    document_id: str
    book_title: str | None = None


class BookMoveIn(BaseModel):
    earlier: bool = True


class RegisterIn(BaseModel):
    path: str
    metadata: MetaIn | None = None
    password: str | None = None


class TrackIn(BaseModel):
    path: str
    chapter_label: str | None = None
    page_start: int | None = Field(None, ge=0)
    page_end: int | None = Field(None, ge=0)
    transcript_path: str | None = None
    language: str = "en"


class FolderIn(BaseModel):
    root_id: str
    rel: str = ""


class AlignIn(BaseModel):
    engine: Literal["auto", "timed_transcript", "faster_whisper"] = "auto"
    eligible_roles: list[Literal["body", "heading", "footnote", "caption", "reference"]] | None = None


class ManualAnchorIn(BaseModel):
    sentence_seq: int = Field(ge=0)
    time_ms: int = Field(ge=0)


class ProgressIn(BaseModel):
    time_ms: int = Field(ge=0)
    playback_rate: float = 1.0
    follow: bool = True
    client_seq: int = Field(ge=0)


class SelectionIn(BaseModel):
    tok_start: int = Field(ge=0)
    tok_end: int = Field(ge=0)


class AnchorIn(BaseModel):
    version_id: str
    track_id: str | None = None
    time_ms: int = Field(0, ge=0)
    selection: SelectionIn | None = None
    page_index: int | None = None


class SessionIn(AnchorIn):
    scope: Literal["passage", "publication"] = "publication"
    cloud_acknowledged: bool = False


class QueryIn(BaseModel):
    text: str = Field(max_length=4000)
    selection: SelectionIn | None = None    # question focus only; never moves the return point


class ExportAck(BaseModel):
    acknowledge_ai_content: bool


class DraftIn(BaseModel):
    text: str = Field(max_length=200_000)
    input_kind: Literal["typed", "dictation"]
    provenance: Literal["own_observation", "source_quotation", "external_ai_excerpt"] = "own_observation"
    anchor: AnchorIn | None = None
    quotation: str | None = None
    tags: list[str] | None = None
    audio_ref: str | None = None


class TextIn(BaseModel):
    text: str = Field(max_length=200_000)


class CitationIn(BaseModel):
    evidence_id: str


class ConfirmIn(BaseModel):
    text: str = Field(max_length=200_000)
    provenance: Literal["own_observation", "source_quotation", "external_ai_excerpt"] | None = None
    quotation: str | None = None
    tags: list[str] | None = None
    citations: list[CitationIn] | None = None


class NotesExportIn(BaseModel):
    note_ids: list[str] | None = None
    format: Literal["markdown", "json"] = "markdown"
    include_ai_excerpts: bool = False


class ModeIn(BaseModel):
    mode: str


class RelinkIn(BaseModel):
    path: str


class ReplaceAudioIn(BaseModel):
    path: str
    transcript_path: str | None = None


class ExtractIn(BaseModel):
    password: str | None = None


LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1", "testserver"}
CSP = ("default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "media-src 'self' blob:; worker-src 'self' blob:; connect-src 'self'; font-src 'self' data:; object-src 'none'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    core = Core(settings)

    @asynccontextmanager
    async def lifespan(_app):
        yield
        core.close()

    app = FastAPI(title="ISRE local API", version=__version__, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.core = core

    def err(status: int, code: str, message: str, **extra) -> JSONResponse:
        return JSONResponse({"error": {"code": code, "message": message, **extra}}, status_code=status)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # SEC-01: DNS-rebinding and cross-site protection. No CORS headers are ever emitted.
        host = (request.headers.get("host") or "").rsplit(":", 1)[0] if not (request.headers.get("host") or "").startswith("[") \
            else (request.headers.get("host") or "").split("]")[0] + "]"
        if host not in LOOPBACK_HOSTS:
            return err(403, "forbidden_host", "Requests are accepted on the loopback address only.")
        origin = request.headers.get("origin")
        if origin and origin not in (f"http://{request.headers.get('host')}",):
            return err(403, "forbidden_origin", "Cross-origin requests are not allowed.")
        if request.headers.get("sec-fetch-site") in ("cross-site", "same-site") and request.url.path.startswith("/api"):
            return err(403, "forbidden_origin", "Cross-site requests are not allowed.")
        if request.url.path.startswith("/api") and request.method not in ("GET", "HEAD", "OPTIONS"):
            if not secrets.compare_digest(request.headers.get("x-isre-token", ""), core.token):
                return err(403, "missing_token", "Missing or invalid local session token.")
        resp = await call_next(request)
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.exception_handler(LibraryError)
    async def _lib(_, e: LibraryError):
        return err(e.status, e.code, e.message, **e.extra)

    @app.exception_handler(SandboxError)
    async def _sb(_, e: SandboxError):
        return err(e.status, e.code, e.message)

    @app.exception_handler(NoteError)
    async def _nt(_, e: NoteError):
        return err(e.status, e.code, e.message)

    @app.exception_handler(TranscriberUnavailable)
    async def _tr(_, e: TranscriberUnavailable):
        return err(503, "transcriber_unavailable", str(e))

    lib = core.library

    # ---------------------------------------------------------------- session / status
    @app.get("/api/session")
    def session():
        return {"token": core.token, "version": __version__, "mode": core.mode,
                "provider": core.sandbox.provider_info(),
                "dictation": {"engine": core.dictation.name, "available": core.dictation.available,
                              "note": "Test-only mock transcription engine" if core.dictation.name == "mock" else None},
                "ocr": {"available": ex_worker.find_tesseract() is not None},
                "data_root": str(settings.data_root), "demo_available": (REPO_ROOT / "fixtures" / "sample").is_dir()}

    @app.put("/api/mode")
    def set_mode(body: ModeIn):
        if body.mode not in MODES:
            return err(400, "invalid_mode", "Unknown mode.")
        if body.mode in NOTE_MODES or body.mode in ("reading", "paused"):
            core.sandbox.cancel_all()      # assistant output is cancelled before notes or playback
        core.mode = body.mode
        return {"mode": core.mode}

    # ---------------------------------------------------------------- library
    @app.get("/api/roots")
    def roots():
        return {"roots": lib.roots()}

    @app.post("/api/roots")
    def add_root(body: RootIn):
        return lib.add_root(body.path)

    @app.get("/api/browse")
    def browse(root_id: str, rel: str = ""):
        return lib.browse(root_id, rel)

    @app.get("/api/documents")
    def documents():
        return {"documents": lib.documents()}

    @app.post("/api/documents/register")
    def register(body: RegisterIn):
        return lib.register(body.path, body.metadata.model_dump() if body.metadata else None, body.password)

    @app.get("/api/documents/{doc_id}")
    def document(doc_id: str):
        return lib.document(doc_id)

    @app.put("/api/documents/{doc_id}/metadata")
    def metadata(doc_id: str, body: MetaIn):
        return lib.update_metadata(doc_id, body.model_dump(exclude_unset=True))

    @app.post("/api/documents/{doc_id}/book")
    def book_join(doc_id: str, body: BookJoinIn):
        return lib.join_book(doc_id, body.document_id, body.book_title)

    @app.delete("/api/documents/{doc_id}/book")
    def book_leave(doc_id: str):
        return lib.leave_book(doc_id)

    @app.post("/api/documents/{doc_id}/book/move")
    def book_move(doc_id: str, body: BookMoveIn):
        return lib.move_in_book(doc_id, body.earlier)

    @app.post("/api/documents/{doc_id}/extract")
    def extract(doc_id: str, body: ExtractIn):
        return {"job_id": lib.start_extraction(lib.current_version(doc_id)["id"], body.password)}

    @app.post("/api/documents/{doc_id}/relink")
    def relink(doc_id: str, body: RelinkIn):
        return lib.relink(lib.current_version(doc_id)["id"], body.path)

    @app.get("/api/documents/{doc_id}/pdf")
    def pdf(doc_id: str):
        path = lib.file_for_version(lib.current_version(doc_id)["id"])
        return FileResponse(path, media_type="application/pdf", headers={"Accept-Ranges": "bytes"})

    @app.get("/api/documents/{doc_id}/pages/{page_index}/tokens")
    def page_tokens(doc_id: str, page_index: int):
        return lib.page_tokens(lib.current_version(doc_id)["id"], page_index)

    @app.post("/api/documents/{doc_id}/tracks")
    def add_track(doc_id: str, body: TrackIn):
        return lib.add_track(doc_id, **body.model_dump())

    @app.post("/api/documents/{doc_id}/tracks/folder")
    def add_tracks_folder(doc_id: str, body: FolderIn):
        return lib.add_tracks_from_folder(doc_id, body.root_id, body.rel)

    @app.get("/api/tracks/{track_id}/audio")
    def audio(track_id: str):
        path = lib.audio_file(track_id)
        return FileResponse(path, media_type=MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"),
                            headers={"Accept-Ranges": "bytes"})

    @app.delete("/api/tracks/{track_id}")
    def track_remove(track_id: str):
        return lib.remove_track(track_id)

    @app.delete("/api/documents/{doc_id}")
    def document_remove(doc_id: str):
        r = lib.remove_document(doc_id)
        marks = ",".join("?" * len(r["version_ids"])) or "''"
        r["notes_kept"] = core.corpus.one(
            f"SELECT COUNT(*) FROM note WHERE anchor_id IN(SELECT id FROM note_anchor WHERE version_id IN({marks}))", r.pop("version_ids"))[0]
        return r

    @app.put("/api/tracks/{track_id}/audio")
    def replace_audio(track_id: str, body: ReplaceAudioIn):
        return lib.replace_audio(track_id, body.path, body.transcript_path)

    @app.post("/api/tracks/{track_id}/align")
    def align(track_id: str, body: AlignIn):
        return lib.start_alignment(track_id, body.engine, body.eligible_roles)

    @app.post("/api/tracks/{track_id}/manual-anchors")
    def manual_anchor(track_id: str, body: ManualAnchorIn):
        return lib.add_manual_anchor(track_id, body.sentence_seq, body.time_ms)

    @app.get("/api/tracks/{track_id}/cues")
    def cues(track_id: str):
        return lib.cues(track_id)

    @app.get("/api/tracks/{track_id}/alignment-preview")
    def preview(track_id: str):
        return lib.alignment_preview(track_id)

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str):
        j = core.jobs.get(job_id)
        return j if j else err(404, "not_found", "Unknown job.")

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        core.jobs.cancel(job_id)
        return {"cancel_requested": True}

    @app.put("/api/progress/{track_id}")
    def put_progress(track_id: str, body: ProgressIn):
        return lib.save_progress(track_id, body.time_ms, body.playback_rate, body.follow, body.client_seq)

    @app.get("/api/progress/{track_id}")
    def get_progress(track_id: str):
        return {"progress": lib.progress(track_id)}

    @app.post("/api/anchors/describe")
    def describe_anchor(body: AnchorIn):
        return lib.describe_anchor(body.version_id, body.track_id, body.time_ms,
                                   body.selection.model_dump() if body.selection else None, body.page_index)

    @app.post("/api/demo/load")
    def demo():
        """Register the bundled SYNTHETIC sample (clearly labelled). Idempotent."""
        fx = REPO_ROOT / "fixtures" / "sample"
        if not fx.is_dir():
            return err(404, "no_demo", "The synthetic sample fixtures are not present.")
        lib.add_root(str(fx))
        pdfs = sorted(fx.glob("*.pdf"))
        reg = lib.register(str(pdfs[0]), {"title": "On Reading Aloud (SYNTHETIC SAMPLE)", "authors": "ISRE Fixture Author",
                                          "year": "2026", "edition": "synthetic fixture", "confirmed": True})
        if reg["job_id"]:
            core.jobs.wait(reg["job_id"])
        doc = lib.document(reg["document_id"], brief=True)
        if not doc["tracks"]:
            t1 = lib.add_track(reg["document_id"], str(fx / "narration-matched.wav"), "Synthetic narration (matched)", 1, 3,
                               str(fx / "narration-matched.transcript.json"))
            mm = next(fx.glob("*mismatched.mp3"))
            t2 = lib.add_track(reg["document_id"], str(mm), "Synthetic narration (deliberately mismatched)", 1, 3,
                               str(next(fx.glob("*mismatched.transcript.json"))))
            for t in (t1, t2):
                r = lib.start_alignment(t["track_id"])
                if r["job_id"]:
                    core.jobs.wait(r["job_id"])
        return {"document_id": reg["document_id"], "synthetic": True}

    # ---------------------------------------------------------------- sandbox (ephemeral)
    @app.post("/api/sandbox/sessions")
    def sb_create(body: SessionIn):
        anchor = lib.describe_anchor(body.version_id, body.track_id, body.time_ms,
                                     body.selection.model_dump() if body.selection else None, body.page_index)
        return core.sandbox.create(anchor, body.scope, body.cloud_acknowledged)

    @app.post("/api/sandbox/{sid}/query")
    def sb_query(sid: str, body: QueryIn):
        focus = None
        if body.selection:
            vid = core.sandbox.get(sid).anchor["version_id"]
            focus = lib.describe_anchor(vid, None, 0, body.selection.model_dump())["selection"]
        return core.sandbox.query(sid, body.text, focus)

    @app.post("/api/sandbox/{sid}/cancel")
    def sb_cancel(sid: str):
        return core.sandbox.cancel(sid)

    @app.post("/api/sandbox/{sid}/transcribe")
    async def sb_transcribe(sid: str, request: Request):
        """Push-to-talk question audio -> text, locally. Not available in note modes (one microphone consumer)."""
        core.sandbox.get(sid)
        if core.mode in NOTE_MODES:
            return err(409, "wrong_mode", "The microphone belongs to note dictation right now.")
        data = await request.body()
        if not data or len(data) > MAX_AUDIO_UPLOAD:
            return err(400, "invalid_audio", "Empty or oversized recording.")
        return {"text": core.sandbox_stt.transcribe(data, _suffix(request)), "engine": core.sandbox_stt.name}

    @app.post("/api/sandbox/{sid}/export")
    def sb_export(sid: str, body: ExportAck):
        if not body.acknowledge_ai_content:
            return err(400, "acknowledgement_required", "Saving AI dialogue requires explicit acknowledgement.")
        content = core.sandbox.export_markdown(sid)
        path = settings.data_root / "sandbox-exports" / f"sandbox-dialogue-{now()[:19].replace(':', '')}-{sid[:6]}.md"
        path.write_text(content, encoding="utf-8")
        with core.source.tx() as c:
            c.execute("INSERT INTO sandbox_export VALUES(?,?,?,1)", (new_id(), str(path), now()))
        return {"path": str(path), "label": "AI dialogue export (separate from notes)"}

    @app.delete("/api/sandbox/{sid}")
    def sb_end(sid: str):
        return core.sandbox.end(sid)

    @app.get("/api/evidence/{evidence_id}")
    def evidence(evidence_id: str, version_id: str):
        """User-facing lookup used by 'open source passage'."""
        from .retrieval import RetrievalError
        try:
            ev = core.retrieval.get_evidence(evidence_id, {version_id})
        except RetrievalError as e:
            return err(404, e.code, e.message)
        ev.pop("norm", None)
        return ev

    @app.get("/api/documents/{doc_id}/search")
    def search(doc_id: str, q: str, cursor: int = 0, limit: int = 10):
        """Single-document evidence search for the user (V1). Selective and labelled as such."""
        er = lib.current_extraction(lib.current_version(doc_id)["id"])
        if not er:
            return err(409, "not_extracted", "Text has not been extracted yet.")
        out = core.retrieval.search_evidence(er["id"], q, "lexical", limit, cursor)
        for r in out["results"]:
            r.pop("norm", None)
        counts = {r["status"]: r["n"] for r in core.source.q("SELECT status, COUNT(*) n FROM page WHERE extraction_id=? GROUP BY status", (er["id"],))}
        out["page_status_counts"] = counts
        out["unsearchable_pages"] = sum(v for k, v in counts.items() if k in ("needs_review", "failed", "pending"))
        return out

    # ---------------------------------------------------------------- notes (user only)
    def _require_note_mode():
        if core.mode not in NOTE_MODES:
            raise NoteError("wrong_mode", "Notes can only be created in note mode, by an explicit user action.", 409)

    def _suffix(request: Request) -> str:
        ct = request.headers.get("content-type", "")
        return ".wav" if "wav" in ct else ".mp4" if "mp4" in ct else ".ogg" if "ogg" in ct else ".webm"

    @app.post("/api/dictation/transcribe")
    async def dictate(request: Request, retain_audio: bool = False):
        """Local transcription only. Returns the raw transcript; nothing is saved as a note here."""
        _require_note_mode()
        data = await request.body()
        if not data or len(data) > MAX_AUDIO_UPLOAD:
            return err(400, "invalid_audio", "Empty or oversized recording.")
        text = core.dictation.transcribe(data, _suffix(request))
        ref = None
        if retain_audio:   # opt-in only (BND-02)
            ref = f"{new_id()}{_suffix(request)}"
            (settings.data_root / "note-audio" / ref).write_bytes(data)
        return {"text": text, "engine": core.dictation.name, "audio_ref": ref}

    @app.post("/api/notes/drafts")
    def note_draft(body: DraftIn):
        _require_note_mode()
        anchor = None
        if body.anchor:
            anchor = lib.describe_anchor(body.anchor.version_id, body.anchor.track_id, body.anchor.time_ms,
                                         body.anchor.selection.model_dump() if body.anchor.selection else None, body.anchor.page_index)
            if anchor.get("selection"):
                anchor.update(tok_start=anchor["selection"]["tok_start"], tok_end=anchor["selection"]["tok_end"],
                              passage_text=anchor["selection"]["text"], page_index=anchor["selection"]["page_index"])
        n = core.notes.create_draft(body.text, body.input_kind, body.provenance, anchor, body.quotation, body.tags)
        if body.audio_ref and (settings.data_root / "note-audio" / Path(body.audio_ref).name).is_file():
            with core.corpus.tx() as c:
                c.execute("UPDATE note SET audio_path=? WHERE id=?", (Path(body.audio_ref).name, n["id"]))
            n = core.notes.get(n["id"])
        return n

    @app.put("/api/notes/{nid}/draft")
    def note_autosave(nid: str, body: TextIn):
        return core.notes.autosave_draft(nid, body.text)

    @app.post("/api/notes/{nid}/confirm")
    def note_confirm(nid: str, body: ConfirmIn):
        cites = None
        if body.citations is not None:
            from .retrieval import RetrievalError
            cites = []
            note = core.notes.get(nid, with_revisions=False)
            vid = (note["anchor"] or {}).get("version_id")
            for ct in body.citations:        # citations are resolved against the source, never taken on trust
                try:
                    ev = core.retrieval.get_evidence(ct.evidence_id, {vid})
                except RetrievalError as e:
                    raise NoteError("invalid_citation", f"Citation could not be resolved: {e.message}") from None
                cites.append({"evidence_id": ev["evidence_id"], "excerpt": ev["text"], "page_label": ev["page_label"],
                              "page_index": ev["page_index"]})
        return core.notes.confirm(nid, body.text, body.provenance, body.quotation, body.tags, cites)

    @app.get("/api/notes")
    def notes(q: str | None = None, version_id: str | None = None, tag: str | None = None, status: str | None = None,
              date_from: str | None = None, date_to: str | None = None, sentence_seq: int | None = None):
        return {"notes": core.notes.list(q, version_id, tag, status, date_from, date_to, sentence_seq), "tags": core.notes.tags()}

    @app.get("/api/notes/{nid}")
    def note(nid: str):
        return core.notes.get(nid)

    @app.delete("/api/notes/{nid}")
    def note_delete(nid: str, purge: bool = False, confirm: str = ""):
        if purge:
            if confirm != "PURGE":
                return err(400, "confirmation_required", "Permanent deletion needs confirm=PURGE.")
            return core.notes.purge(nid)
        return core.notes.delete(nid)

    @app.post("/api/notes/{nid}/restore")
    def note_restore(nid: str):
        return core.notes.restore(nid)

    @app.post("/api/exports/notes")
    def export_notes(body: NotesExportIn):
        content, media, count = core.notes.export(body.note_ids, body.format, body.include_ai_excerpts)
        ext = "md" if body.format == "markdown" else "json"
        return Response(content, media_type=media + "; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="isre-notes-{now()[:10]}.{ext}"', "X-ISRE-Note-Count": str(count)})

    @app.post("/api/backup")
    def backup():
        r = create_backup(core)
        return {"path": r["path"], "counts": r["manifest"]["counts"]}

    @app.get("/api/diagnostics")
    def diagnostics():
        """Redacted, content-free diagnostics (SEC-04)."""
        return {"version": __version__, "integrity": {"source": core.source.integrity_ok(), "corpus": core.corpus.integrity_ok()},
                "counts": {"documents": core.source.one("SELECT COUNT(*) FROM document")[0],
                           "notes": core.corpus.one("SELECT COUNT(*) FROM note")[0],
                           "jobs_by_status": {r[0]: r[1] for r in core.source.q("SELECT status, COUNT(*) FROM job GROUP BY status")}},
                "provider": core.sandbox.provider.name, "api_key_present": bool(settings.api_key()),
                "cloud_opt_in": settings.cloud_opt_in, "dictation_engine": core.dictation.name}

    # ---------------------------------------------------------------- static UI
    static = settings.static_dir or (REPO_ROOT / "frontend" / "dist")
    if static.is_dir():
        @app.get("/{path:path}")
        def ui(path: str):
            if path.startswith("api/"):
                return err(404, "not_found", "Unknown API route.")
            f = (static / path).resolve()
            if path and f.is_file() and static.resolve() in f.parents:
                return FileResponse(f)
            return FileResponse(static / "index.html", headers={"Cache-Control": "no-cache"})

    return app
