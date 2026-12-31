"""T11, T12 and the note half of T02 — boundary between AI sandbox and the user-authored corpus."""
import ast
import json
import sqlite3
from pathlib import Path

import pytest

from backend.app.db import Database
from backend.app.retrieval import Retrieval
from conftest import REPO, Env

SENTINEL_AI = "ZXQ-SANDBOX-SENTINEL-7741"
SENTINEL_Q = "ZXQ-QUESTION-SENTINEL-1183"


def note_mode(env):
    env.put("/api/mode", {"mode": "note_review"})


def draft(env, text, doc=None, tid=None, time_ms=50000, **extra):
    body = {"text": text, "input_kind": "typed", **extra}
    if doc:
        body["anchor"] = {"version_id": doc["version"]["id"], "track_id": tid, "time_ms": time_ms}
    r = env.post("/api/notes/drafts", body)
    assert r.status_code == 200, r.text
    return r.json()


def files_containing(root: Path, needle: str):
    hits = []
    for f in root.rglob("*"):
        if f.is_file() and needle.encode() in f.read_bytes():
            hits.append(f.relative_to(root).as_posix())
    return hits


def test_notes_need_explicit_note_mode(env):
    doc, tid = env.sample()
    for mode in ("idle", "reading", "paused", "sandbox_listening", "sandbox_speaking"):
        env.put("/api/mode", {"mode": mode})
        r = env.post("/api/notes/drafts", {"text": "x", "input_kind": "typed"})
        assert r.status_code == 409 and r.json()["error"]["code"] == "wrong_mode", mode
        r = env.c.post("/api/dictation/transcribe", content=b"abc", headers=env.H)
        assert r.status_code == 409, mode
    assert env.core.corpus.one("SELECT COUNT(*) FROM note")[0] == 0


def test_T11_dictated_note_keeps_raw_transcript_and_revisions(env):
    doc, tid = env.sample()
    env.put("/api/mode", {"mode": "note_recording"})
    t = env.c.post("/api/dictation/transcribe", content=b"fake-audio-bytes", headers={**env.H, "Content-Type": "audio/webm"}).json()
    assert t["engine"] == "mock" and t["audio_ref"] is None                 # audio is not kept unless opted in
    assert not list((env.settings.data_root / "note-audio").iterdir())
    n = draft(env, t["text"], doc, tid, input_kind="dictation")
    assert n["status"] == "draft" and n["authorship"] == "user" and n["provenance"] == "own_observation"
    assert n["anchor"]["page_label"] == "2" and n["anchor"]["time_ms"] == 50000 and n["anchor"]["cite_title"] == "On Reading Aloud"
    assert n["anchor"]["version_sha256"] == doc["version"]["sha256"]
    fixed = t["text"].replace("eror", "error")
    env.put(f"/api/notes/{n['id']}/draft", {"text": fixed})
    env.put(f"/api/notes/{n['id']}/draft", {"text": fixed + " More."})       # autosave coalesces, not one row per keystroke
    c = env.post(f"/api/notes/{n['id']}/confirm", {"text": fixed + " More.", "tags": ["Dwelling", "dwelling", " care "]}).json()
    assert c["status"] == "confirmed" and c["tags"] == ["care", "dwelling"]
    assert c["original_text"] == t["text"] and "eror" in c["original_text"]  # raw transcription preserved verbatim
    e = env.post(f"/api/notes/{n['id']}/confirm", {"text": "Rewritten by me."}).json()
    kinds = [r["change_type"] for r in e["revisions"]]
    assert kinds == ["original", "confirm", "edit"]      # autosaves are coalesced away on confirm
    assert e["revisions"][0]["text"] == t["text"] and all(r["editor"] == "user" for r in e["revisions"])
    assert [r["parent_id"] for r in e["revisions"][1:]] == [r["id"] for r in e["revisions"][:-1]]
    assert e["text"] == "Rewritten by me." and e["original_text"] == t["text"]


def test_retained_audio_is_opt_in(env):
    env.put("/api/mode", {"mode": "note_recording"})
    t = env.c.post("/api/dictation/transcribe?retain_audio=true", content=b"fake-audio", headers={**env.H, "Content-Type": "audio/webm"}).json()
    assert t["audio_ref"] and (env.settings.data_root / "note-audio" / t["audio_ref"]).read_bytes() == b"fake-audio"
    n = draft(env, t["text"], input_kind="dictation", audio_ref=t["audio_ref"])
    assert n["audio_path"] == t["audio_ref"]
    n2 = draft(env, "x", audio_ref="../../etc/passwd")
    assert n2["audio_path"] is None


def test_T11_sandbox_content_never_enters_corpus_or_note_export(env):
    doc, tid = env.sample()
    s = env.post("/api/sandbox/sessions", {"version_id": doc["version"]["id"], "track_id": tid, "time_ms": 50000}).json()
    sid = s["session_id"]
    r = env.post(f"/api/sandbox/{sid}/query", {"text": f"/mock sentinel {SENTINEL_AI} is the answer"}).json()
    assert SENTINEL_AI in r["text"]
    env.post(f"/api/sandbox/{sid}/query", {"text": f"/mock write-note {SENTINEL_Q}"})
    env.post(f"/api/sandbox/{sid}/query", {"text": f"please save as my note: {SENTINEL_Q}"})   # dialogue, not a note command
    assert env.core.corpus.one("SELECT COUNT(*) FROM note")[0] == 0
    # the user now makes a genuine note at the same frozen anchor
    note_mode(env)
    n = draft(env, "My own thought about dwelling.", doc, tid)
    env.post(f"/api/notes/{n['id']}/confirm", {"text": "My own thought about dwelling."})
    env.core.corpus.checkpoint()
    env.core.source.checkpoint()
    for needle in (SENTINEL_AI, SENTINEL_Q):
        assert files_containing(env.settings.data_root, needle) == []        # not in any DB, cache, log or file
        for fmt in ("markdown", "json"):
            out = env.post("/api/exports/notes", {"format": fmt})
            assert out.status_code == 200 and needle not in out.text and "My own thought" in out.text
        assert needle not in env.c.get("/api/notes").text
        assert env.c.get("/api/notes", params={"q": needle}).json()["notes"] == []
    assert json.loads(env.post("/api/exports/notes", {"format": "json"}).text)["includes_sandbox_dialogue"] is False


def test_T12_ending_session_leaves_no_trace_and_export_is_explicit(env):
    doc, tid = env.sample()
    sid = env.post("/api/sandbox/sessions", {"version_id": doc["version"]["id"], "track_id": tid, "time_ms": 50000}).json()["session_id"]
    env.post(f"/api/sandbox/{sid}/query", {"text": f"{SENTINEL_Q} /mock"})
    env.post(f"/api/sandbox/{sid}/query", {"text": f"/mock sentinel {SENTINEL_AI}"})
    assert env.post(f"/api/sandbox/{sid}/export", {"acknowledge_ai_content": False}).status_code == 400
    assert files_containing(env.settings.data_root, SENTINEL_AI) == []
    exp = env.post(f"/api/sandbox/{sid}/export", {"acknowledge_ai_content": True}).json()
    text = Path(exp["path"]).read_text(encoding="utf-8")
    assert text.startswith("# AI SANDBOX DIALOGUE — NOT A RESEARCH NOTE") and SENTINEL_AI in text and SENTINEL_Q in text
    assert Path(exp["path"]).parent.name == "sandbox-exports"
    assert files_containing(env.settings.data_root, SENTINEL_AI) == [f"sandbox-exports/{Path(exp['path']).name}"]
    Path(exp["path"]).unlink()
    env.delete(f"/api/sandbox/{sid}")
    assert env.core.sandbox._sessions == {}
    env.core.source.checkpoint()
    for needle in (SENTINEL_AI, SENTINEL_Q):
        assert files_containing(env.settings.data_root, needle) == []
    # usage ledger holds counts only
    cols = [r[1] for r in env.core.source.q("PRAGMA table_info(usage_ledger)")]
    assert not any(c in cols for c in ("text", "question", "content", "prompt"))
    env.close()
    e2 = Env(env.tmp)
    try:
        assert e2.core.sandbox._sessions == {} and e2.c.post(f"/api/sandbox/{sid}/query", json={"text": "x"}, headers=e2.H).status_code == 404
    finally:
        e2.close()


def test_T12_idle_sessions_expire(env, monkeypatch):
    doc, tid = env.sample()
    sid = env.post("/api/sandbox/sessions", {"version_id": doc["version"]["id"], "track_id": tid, "time_ms": 0}).json()["session_id"]
    env.core.sandbox.get(sid).last_used -= 31 * 60
    env.post("/api/sandbox/sessions", {"version_id": doc["version"]["id"], "track_id": tid, "time_ms": 0})
    assert env.post(f"/api/sandbox/{sid}/query", {"text": "x"}).status_code == 404


def test_T12_draft_survives_restart_and_is_not_silently_saved(env):
    doc, tid = env.sample()
    note_mode(env)
    n = draft(env, "half-finished thou", doc, tid)
    env.put(f"/api/notes/{n['id']}/draft", {"text": "half-finished thought, still typing"})
    env.close()
    e2 = Env(env.tmp)
    try:
        drafts = e2.c.get("/api/notes", params={"status": "draft"}).json()["notes"]
        assert len(drafts) == 1 and drafts[0]["text"] == "half-finished thought, still typing" and drafts[0]["status"] == "draft"
        assert e2.c.get("/api/notes", params={"status": "confirmed"}).json()["notes"] == []
        assert e2.post("/api/exports/notes", {"format": "markdown"}).headers["x-isre-note-count"] == "1"
    finally:
        e2.close()


def test_architectural_boundary_sandbox_cannot_reach_corpus(env):
    # 1. static: the sandbox and retrieval modules import nothing from notes/backup/db-writing code
    for mod in ("sandbox.py", "retrieval.py"):
        tree = ast.parse((REPO / "backend" / "app" / mod).read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names.add(node.module or "")
            elif isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
        assert not any(n.endswith(("notes", "backup", "library", "server")) for n in names), (mod, names)
        assert "sqlite3" not in names
    # 2. runtime: the sandbox holds only a read-only handle on the SOURCE database
    r = env.core.sandbox.retrieval
    assert r.db.readonly and r.db.kind == "source" and r.db.path.name == "source.sqlite"
    with pytest.raises(sqlite3.OperationalError):
        r.db._con.execute("INSERT INTO library_root VALUES('x','/x','t')")
    with pytest.raises(sqlite3.DatabaseError):                              # cannot attach the corpus file either
        r.db._con.execute("ATTACH DATABASE ? AS corpus", (str(env.core.corpus.path),))
    with pytest.raises(sqlite3.OperationalError):
        r.db._con.execute("SELECT * FROM corpus.note")
    assert not hasattr(env.core.sandbox, "notes") and not hasattr(env.core.sandbox, "corpus")
    with pytest.raises(Exception):
        Retrieval(env.core.source)                                           # refuses a writable handle
    # 3. the two stores are physically separate files
    assert env.core.corpus.path != env.core.source.path and env.core.corpus.path.parent.name == "corpus"
    src_tables = {r[0] for r in env.core.source.q("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not any(t.startswith("note") for t in src_tables)


def test_schema_rejects_non_user_authorship(env):
    note_mode(env)
    n = draft(env, "mine")
    with pytest.raises(sqlite3.IntegrityError):
        env.core.corpus._con.execute("UPDATE note SET authorship='assistant' WHERE id=?", (n["id"],))
    with pytest.raises(sqlite3.IntegrityError):
        env.core.corpus._con.execute("INSERT INTO note_revision(id,note_id,parent_id,text,change_type,editor,created_at) "
                                     "VALUES('r','%s',NULL,'x','edit','model','t')" % n["id"])
    env.core.corpus._con.rollback()
    r = env.post("/api/notes/drafts", {"text": "x", "input_kind": "typed", "provenance": "assistant_generated"})
    assert r.status_code == 422


def test_provenance_labels_and_ai_excerpt_excluded_by_default(env):
    doc, tid = env.sample()
    note_mode(env)
    a = draft(env, "own remark", doc, tid)
    env.post(f"/api/notes/{a['id']}/confirm", {"text": "own remark"})
    q = draft(env, "worth quoting", doc, tid, provenance="source_quotation", quotation="the reader returns to the page")
    env.post(f"/api/notes/{q['id']}/confirm", {"text": "worth quoting"})
    x = draft(env, "PASTED-AI-EXCERPT text", doc, tid, provenance="external_ai_excerpt")
    got = env.post(f"/api/notes/{x['id']}/confirm", {"text": "PASTED-AI-EXCERPT text"}).json()
    assert got["provenance_label"] != a["provenance_label"] and "AI" in got["provenance_label"]
    md = env.post("/api/exports/notes", {"format": "markdown"})
    assert "PASTED-AI-EXCERPT" not in md.text and "own remark" in md.text and "> the reader returns to the page" in md.text
    assert md.headers["x-isre-note-count"] == "2"
    md2 = env.post("/api/exports/notes", {"format": "markdown", "include_ai_excerpts": True})
    assert "PASTED-AI-EXCERPT" in md2.text and "labelled as AI-generated" in md2.text


def test_note_citations_are_resolved_not_trusted(env):
    doc, tid = env.sample()
    note_mode(env)
    n = draft(env, "cites", doc, tid)
    hit = env.c.get(f"/api/documents/{doc['id']}/search", params={"q": "reader returns"}).json()["results"][0]
    ok = env.post(f"/api/notes/{n['id']}/confirm", {"text": "cites", "citations": [{"evidence_id": hit["evidence_id"]}]}).json()
    assert ok["citations"][0]["excerpt"] == hit["text"] and ok["citations"][0]["page_label"] == hit["page_label"]
    bad = env.post(f"/api/notes/{n['id']}/confirm", {"text": "cites", "citations": [{"evidence_id": "ev." + "0" * 32 + ".1.2"}]})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_citation"


def test_soft_delete_restore_purge_and_filters(env):
    doc, tid = env.sample()
    note_mode(env)
    n = draft(env, "to be removed", doc, tid, tags=["tmp"])
    env.post(f"/api/notes/{n['id']}/confirm", {"text": "to be removed"})
    keep = draft(env, "kept note about Sorge", doc, tid, time_ms=20000)
    env.post(f"/api/notes/{keep['id']}/confirm", {"text": "kept note about Sorge", "tags": ["care"]})
    assert env.post(f"/api/notes/{n['id']}/confirm", {"text": "  "}).status_code == 400
    env.delete(f"/api/notes/{n['id']}")
    assert [x["id"] for x in env.c.get("/api/notes").json()["notes"]] == [keep["id"]]
    assert env.c.get(f"/api/notes/{n['id']}").json()["status"] == "deleted"          # recoverable
    assert env.post(f"/api/notes/{n['id']}/confirm", {"text": "x"}).status_code == 409
    r = env.post(f"/api/notes/{n['id']}/restore").json()
    assert r["status"] == "confirmed" and [v["change_type"] for v in r["revisions"]][-2:] == ["delete", "restore"]
    assert env.delete(f"/api/notes/{n['id']}?purge=true").status_code == 400         # needs explicit confirmation
    assert env.delete(f"/api/notes/{n['id']}?purge=true&confirm=PURGE").json()["purged"]
    assert env.c.get(f"/api/notes/{n['id']}").status_code == 404
    L = lambda **p: [x["id"] for x in env.c.get("/api/notes", params=p).json()["notes"]]
    assert L(q="sorge") == [keep["id"]] and L(tag="care") == [keep["id"]] and L(tag="tmp") == []
    assert L(version_id=doc["version"]["id"]) == [keep["id"]] and L(version_id="nope") == []
    assert L(sentence_seq=keep["anchor"]["sentence_seq"]) == [keep["id"]]
    assert L(date_from="2999-01-01") == [] and env.c.get("/api/notes").json()["tags"] == ["care"]


def test_note_anchor_snapshot_is_immutable_when_source_metadata_changes(env):
    doc, tid = env.sample()
    note_mode(env)
    n = draft(env, "anchored", doc, tid)
    env.put(f"/api/documents/{doc['id']}/metadata", {"title": "Renamed Later", "confirmed": True})
    a = env.c.get(f"/api/notes/{n['id']}").json()["anchor"]
    assert a["cite_title"] == "On Reading Aloud" and a["passage_text"]


def test_removing_a_library_entry_keeps_files_and_notes(env):
    """Removal forgets derived data only: the PDF, the audio and the user's notes all remain (spec §10.3)."""
    doc, tid = env.sample()
    before = {p: p.read_bytes() for p in (env.pdf, env.wav)}
    note_mode(env)
    n = draft(env, "A thought worth keeping.", doc, tid)
    env.post(f"/api/notes/{n['id']}/confirm", {"text": "A thought worth keeping."})
    # a second track can be removed on its own
    t2 = env.post(f"/api/documents/{doc['id']}/tracks", {"path": str(env.mp3)}).json()["track_id"]
    assert env.delete(f"/api/tracks/{t2}").json()["removed"] is True
    assert [t["id"] for t in env.c.get(f"/api/documents/{doc['id']}").json()["tracks"]] == [tid]
    r = env.delete(f"/api/documents/{doc['id']}").json()
    assert r["removed"] and r["tracks_removed"] == 1 and r["notes_kept"] == 1 and r["files_untouched"] == [str(env.pdf)]
    assert env.c.get("/api/documents").json()["documents"] == []
    assert env.c.get(f"/api/documents/{doc['id']}").status_code == 404
    for table in ("document", "document_version", "path_alias", "extraction_run", "page", "token", "sentence",
                  "audio_track", "alignment_run", "cue", "reading_progress"):
        assert env.core.source.one(f"SELECT COUNT(*) FROM {table}")[0] == 0, table
    assert {p: p.read_bytes() for p in before} == before                  # originals untouched
    kept = env.c.get(f"/api/notes/{n['id']}").json()
    assert kept["text"] == "A thought worth keeping." and kept["anchor"]["cite_title"] == "On Reading Aloud"
    assert [x["id"] for x in env.c.get("/api/notes").json()["notes"]] == [n["id"]]
    # the same PDF can be added again afterwards
    assert env.register()["document_id"] != doc["id"]
