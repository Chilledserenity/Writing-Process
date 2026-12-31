"""T01, T02 (server side), T03 (streaming), T07, T14 — synthetic fixtures."""
import hashlib
import json
import shutil
import sqlite3
import tracemalloc
import wave

from backend.app.backup import create_backup, restore_backup
from backend.app.library import sha256_file
from conftest import Env


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_T01_import_unicode_names_hashes_labels_no_copy(env):
    before = {p: digest(p) for p in (env.pdf, env.mp3, env.wav)}
    assert any(ord(ch) > 127 for ch in env.pdf.name) and any(ord(ch) > 127 for ch in env.mp3.name)
    doc, tid = env.sample(mismatched=True)
    assert doc["metadata_status"] == "confirmed" and doc["extracted_metadata"]["title"].startswith("On Reading Aloud")
    assert doc["version"]["sha256"] == before[env.pdf]
    assert [(p["page_index"], p["printed_label"], p["printed_label_confirmed"]) for p in doc["pages"]] == \
        [(0, "i", 0), (1, "1", 0), (2, "2", 0), (3, "3", 0)]          # physical index AND printed label, unconfirmed
    assert doc["tracks"][0]["sha256"] == before[env.mp3] and doc["tracks"][0]["format"] == "mp3"
    assert {p: digest(p) for p in before} == before                     # originals untouched
    # no copy of any original inside application storage
    sizes = {p.stat().st_size for p in before}
    for f in env.settings.data_root.rglob("*"):
        if f.is_file():
            assert f.stat().st_size not in sizes and f.suffix not in (".pdf", ".mp3", ".wav")


def test_T01_unconfirmed_metadata_is_marked_and_can_be_confirmed(env):
    reg = env.register()
    d = env.c.get(f"/api/documents/{reg['document_id']}").json()
    assert d["metadata_status"] == "unconfirmed" and d["year"] is None       # nothing invented
    d = env.put(f"/api/documents/{reg['document_id']}/metadata", {"year": "2026", "edition": "1st", "confirmed": True}).json()
    assert d["metadata_status"] == "confirmed" and d["year"] == "2026"


def test_ING01_duplicates_become_aliases_and_editions_stay_distinct(env):
    reg = env.register()
    twin = env.lib / "copy of sample.pdf"
    shutil.copy2(env.pdf, twin)
    again = env.post("/api/documents/register", {"path": str(twin)}).json()
    assert again["duplicate"] and again["document_id"] == reg["document_id"]
    assert len(env.c.get(f"/api/documents/{reg['document_id']}").json()["version"]["paths"]) == 2
    other = env.register(env.lib / "layout" / "layout-cases.pdf")
    assert other["document_id"] != reg["document_id"] and len(env.c.get("/api/documents").json()["documents"]) == 2


def test_T02_progress_checkpoint_restore_and_stale_writes(env):
    doc, tid = env.sample()
    assert env.c.get(f"/api/progress/{tid}").json()["progress"] is None
    assert env.put(f"/api/progress/{tid}", {"time_ms": 50000, "playback_rate": 1.5, "follow": False, "client_seq": 10}).json()["applied"]
    stale = env.put(f"/api/progress/{tid}", {"time_ms": 1000, "playback_rate": 1.0, "follow": True, "client_seq": 9}).json()
    assert stale["applied"] is False
    p = env.c.get(f"/api/progress/{tid}").json()["progress"]
    assert (p["time_ms"], p["playback_rate"], p["follow"]) == (50000, 1.5, 0)
    assert p["page_label"] == "2" and p["page_index"] == 2                  # anchor = last spoken sentence
    env.close()
    e2 = Env(env.tmp)                                                       # restart on the same data root
    try:
        p2 = e2.c.get(f"/api/progress/{tid}").json()["progress"]
        assert p2["time_ms"] == 50000 and p2["playback_rate"] == 1.5
        assert e2.c.get("/api/session").json()["mode"] == "idle"            # nothing is playing after a restart
    finally:
        e2.close()


def test_T02_missing_source_gives_relink_not_data_loss(env):
    doc, tid = env.sample()
    env.put("/api/mode", {"mode": "note_review"})
    n = env.post("/api/notes/drafts", {"text": "kept", "input_kind": "typed",
                                       "anchor": {"version_id": doc["version"]["id"], "track_id": tid, "time_ms": 50000}}).json()
    env.post(f"/api/notes/{n['id']}/confirm", {"text": "kept"})
    moved = env.lib / "moved" / "renamed.pdf"
    moved.parent.mkdir()
    shutil.move(env.pdf, moved)
    r = env.c.get(f"/api/documents/{doc['id']}/pdf")
    assert r.status_code == 409 and r.json()["error"]["code"] == "source_missing" and r.json()["error"]["action"] == "relink"
    note = env.c.get("/api/notes").json()["notes"][0]
    assert note["text"] == "kept" and note["anchor"]["cite_title"] == "On Reading Aloud" and note["anchor"]["page_label"] == "2"
    wrong = env.post(f"/api/documents/{doc['id']}/relink", {"path": str(env.lib / "layout" / "layout-cases.pdf")})
    assert wrong.status_code == 409 and wrong.json()["error"]["code"] == "hash_mismatch"
    assert env.post(f"/api/documents/{doc['id']}/relink", {"path": str(moved)}).json()["relinked"]
    assert env.c.get(f"/api/documents/{doc['id']}/pdf").status_code == 200
    assert env.c.get(f"/api/documents/{doc['id']}").json()["id"] == doc["id"]      # identity unchanged by the move


def test_T03_range_streaming_returns_exact_bytes(env):
    doc, tid = env.sample()
    raw = env.pdf.read_bytes()
    r = env.c.get(f"/api/documents/{doc['id']}/pdf", headers={"Range": "bytes=100-299"})
    assert r.status_code == 206 and r.content == raw[100:300]
    assert r.headers["content-range"] == f"bytes 100-299/{len(raw)}" and r.headers["accept-ranges"] == "bytes"
    tail = env.c.get(f"/api/documents/{doc['id']}/pdf", headers={"Range": "bytes=-64"})
    assert tail.status_code == 206 and tail.content == raw[-64:]
    assert env.c.get(f"/api/documents/{doc['id']}/pdf", headers={"Range": f"bytes={len(raw) + 10}-"}).status_code == 416
    full = env.c.get(f"/api/documents/{doc['id']}/pdf")
    assert full.content == raw and full.headers["content-type"] == "application/pdf"
    a = env.c.get(f"/api/tracks/{tid}/audio", headers={"Range": "bytes=0-43"})
    assert a.status_code == 206 and a.content[:4] == b"RIFF" and a.headers["content-type"].startswith("audio/wav")


def test_T03_large_file_is_hashed_and_streamed_in_bounded_memory(env):
    big = env.lib / "big-silence.wav"
    with wave.open(str(big), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        chunk = b"\x00" * (1 << 20)
        for _ in range(48):
            w.writeframes(chunk)                                   # 48 MB
    tracemalloc.start()
    h = sha256_file(big)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 8 * (1 << 20), f"hashing peaked at {peak} bytes"
    reg = env.register()
    t = env.post(f"/api/documents/{reg['document_id']}/tracks", {"path": str(big)}).json()
    d = env.c.get(f"/api/documents/{reg['document_id']}").json()
    assert d["tracks"][0]["sha256"] == h and abs(d["tracks"][0]["duration_ms"] - 1572864) < 50
    size = big.stat().st_size
    tracemalloc.start()
    r = env.c.get(f"/api/tracks/{t['track_id']}/audio", headers={"Range": f"bytes={size - 1000}-{size - 1}"})
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert r.status_code == 206 and len(r.content) == 1000 and peak < 8 * (1 << 20)


def test_T07_cache_reuse_manual_anchor_and_old_runs_kept(env):
    doc, tid = env.sample(mismatched=True)
    assert env.post(f"/api/tracks/{tid}/align").json()["reused"] is True        # identical inputs -> cache hit
    cues = env.c.get(f"/api/tracks/{tid}/cues").json()
    skipped = next(g for g in cues["gaps"] if g["kind"] == "skipped_text" and g["text"].startswith("To pause"))
    assert not any(c["sentence_seq"] == skipped["sentence_seq"] for c in cues["cues"])   # unaligned -> no timestamp to seek to
    r = env.post(f"/api/tracks/{tid}/manual-anchors", {"sentence_seq": skipped["sentence_seq"], "time_ms": 51900}).json()
    assert r["reused"] is False
    env.wait(r["job_id"])
    cues2 = env.c.get(f"/api/tracks/{tid}/cues").json()
    man = next(c for c in cues2["cues"] if c["sentence_seq"] == skipped["sentence_seq"])
    assert man["status"] == "manual" and man["start_ms"] == 51900
    starts = [c["start_ms"] for c in cues2["cues"]]
    assert starts == sorted(starts) and all(a["end_ms"] <= b["start_ms"] for a, b in zip(cues2["cues"], cues2["cues"][1:]))
    assert cues2["alignment"]["id"] != cues["alignment"]["id"]
    assert env.core.source.one("SELECT COUNT(*) FROM alignment_run WHERE track_id=?", (tid,))[0] == 2   # old version available
    assert env.post(f"/api/tracks/{tid}/manual-anchors", {"sentence_seq": 99999, "time_ms": 0}).status_code == 404


def test_T07_replacing_or_changing_audio_invalidates_alignment_and_progress(env):
    doc, tid = env.sample()
    env.put(f"/api/progress/{tid}", {"time_ms": 90000, "playback_rate": 1.0, "follow": True, "client_seq": 1})
    old = env.c.get(f"/api/tracks/{tid}/cues").json()["alignment"]["id"]
    env.put(f"/api/tracks/{tid}/audio", {"path": str(env.mp3), "transcript_path": str(env.tr_mm)})
    after = env.c.get(f"/api/tracks/{tid}/cues").json()
    assert after["alignment"] is None and after["cues"] == []                    # no stale highlights
    assert env.c.get(f"/api/progress/{tid}").json()["progress"] is None          # no stale anchor into different audio
    a = env.post(f"/api/tracks/{tid}/align").json()
    assert a["reused"] is False
    env.wait(a["job_id"])
    new = env.c.get(f"/api/tracks/{tid}/cues").json()
    assert new["alignment"]["id"] != old and new["alignment"]["stats"]["audio_only_gaps"] == 2
    # the file changes on disk behind our back -> detected by hash, alignment retired, user told
    with open(env.mp3, "ab") as f:
        f.write(b"\x00" * 64)
    r = env.c.get(f"/api/tracks/{tid}/audio")
    assert r.status_code == 409 and r.json()["error"]["code"] == "source_changed"
    assert env.c.get(f"/api/tracks/{tid}/cues").json()["alignment"] is None


def test_alignment_preview_lists_samples_and_gaps(env):
    doc, tid = env.sample(mismatched=True)
    p = env.c.get(f"/api/tracks/{tid}/alignment-preview").json()
    assert [s["position"] for s in p["samples"]] == ["beginning", "middle", "end"]
    assert len(p["gaps"]) == 4 and all(u["status"] != "matched" for u in p["uncertain_cues"])
    assert "not timing accuracy" in p["alignment"]["stats"]["note"]


def test_cue_geometry_is_per_line_and_split_across_pages(env):
    doc, tid = env.sample()
    cues = env.c.get(f"/api/tracks/{tid}/cues").json()["cues"]
    cross = next(c for c in cues if "recognised" in c["text"])
    assert [g["page_index"] for g in cross["rects"]] == [1, 2]
    assert len(cross["rects"][0]["rects"]) == 3 and len(cross["rects"][1]["rects"]) == 1    # one box per line
    for g in cross["rects"]:
        for x0, y0, x1, y1 in g["rects"]:
            assert x1 > x0 and 9 < y1 - y0 < 14 and x1 - x0 <= 420 - 108 + 2


def test_jobs_cancel_and_restart_recovery(env):
    reg = env.register()
    jid = env.core.jobs.submit("extract", reg["version_id"], {"version_id": reg["version_id"]})
    env.post(f"/api/jobs/{jid}/cancel")
    assert env.wait(jid)["status"] in ("cancelled", "done")
    with env.core.source.tx() as c:
        c.execute("INSERT INTO job(id,kind,target_id,status,created_at,updated_at) VALUES('stuck','extract',?, 'running','t','t')", (reg["version_id"],))
    env.close()
    e2 = Env(env.tmp)
    try:
        j = e2.c.get("/api/jobs/stuck").json()
        assert j["status"] == "interrupted" and "retry" in j["message"]
    finally:
        e2.close()


def test_T14_backup_restore_into_fresh_root(env, tmp_path):
    doc, tid = env.sample()
    env.put(f"/api/progress/{tid}", {"time_ms": 42000, "playback_rate": 1.25, "follow": True, "client_seq": 5})
    env.put("/api/mode", {"mode": "note_review"})
    n = env.post("/api/notes/drafts", {"text": "first wording", "input_kind": "typed",
                                       "anchor": {"version_id": doc["version"]["id"], "track_id": tid, "time_ms": 42000}}).json()
    env.post(f"/api/notes/{n['id']}/confirm", {"text": "first wording", "tags": ["dwelling"]})
    env.post(f"/api/notes/{n['id']}/confirm", {"text": "second wording"})
    r = env.post("/api/backup").json()
    assert r["counts"] == {"notes": 1, "note_revisions": 3, "documents": 1, "note_audio_files": 0}
    from pathlib import Path
    backup = Path(r["path"])
    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    assert {o["kind"] for o in manifest["originals"]} == {"pdf", "audio"} and not list(backup.glob("*.pdf"))
    assert next(o for o in manifest["originals"] if o["kind"] == "pdf")["sha256"] == doc["version"]["sha256"]
    fresh = tmp_path / "restored" / "data"
    restore_backup(backup, fresh)
    try:
        restore_backup(backup, fresh)
        raise AssertionError("restore must refuse a non-empty target")
    except SystemExit:
        pass
    orig_notes = env.c.get(f"/api/notes/{n['id']}").json()
    env.close()
    e2 = Env(env.tmp, data_root=fresh)
    try:
        assert e2.core.source.integrity_ok() and e2.core.corpus.integrity_ok()
        got = e2.c.get(f"/api/notes/{n['id']}").json()
        assert got["revisions"] == orig_notes["revisions"] and got["anchor"] == orig_notes["anchor"] and got["tags"] == ["dwelling"]
        assert [r["change_type"] for r in got["revisions"]] == ["original", "confirm", "edit"]
        assert e2.c.get(f"/api/progress/{tid}").json()["progress"]["time_ms"] == 42000
        d2 = e2.c.get(f"/api/documents/{doc['id']}").json()
        assert d2["version"]["sha256"] == doc["version"]["sha256"]
        assert e2.c.get(f"/api/documents/{doc['id']}/pdf").status_code == 200       # same path still valid -> no relink needed
    finally:
        e2.close()


def test_audiobook_folder_import_uses_timing_files_and_skips_duplicates(env):
    """Shape of a VoiceReader audiobook folder: numbered chapter files with timing/<name>.json."""
    reg = env.register()
    book = env.lib / "Audiobooks" / "On Reading Aloud"
    (book / "timing").mkdir(parents=True)
    shutil.copy2(env.wav, book / "2 - Second.wav")
    shutil.copy2(env.tr_ok, book / "timing" / "2 - Second.json")            # VoiceReader layout
    shutil.copy2(env.mp3, book / "10 - Tenth.mp3")
    shutil.copy2(env.tr_mm, book / "10 - Tenth.transcript.json")            # sidecar layout
    shutil.copy2(env.mp3, book / "1 - No timing.mp3")
    (book / "chapters.txt").write_text("not audio")
    root = env.c.get("/api/roots").json()["roots"][0]
    r = env.post(f"/api/documents/{reg['document_id']}/tracks/folder", {"root_id": root["id"], "rel": "Audiobooks/On Reading Aloud"}).json()
    assert [t["name"] for t in r["tracks"]] == ["1 - No timing.mp3", "2 - Second.wav", "10 - Tenth.mp3"]     # natural order
    assert [t["has_transcript"] for t in r["tracks"]] == [False, True, True] and r["added"] == 3 and r["without_timing"] == 1
    assert r["tracks"][0]["job_id"] is None                                  # nothing is guessed without timing
    for t in r["tracks"][1:]:
        assert env.wait(t["job_id"])["status"] == "done"
    d = env.c.get(f"/api/documents/{reg['document_id']}").json()
    assert [t["chapter_label"] for t in d["tracks"]] == ["1 - No timing", "2 - Second", "10 - Tenth"]
    assert d["tracks"][0]["alignment"] is None and d["tracks"][1]["alignment"]["stats"]["coverage"] > 0.9
    assert d["tracks"][2]["alignment"]["stats"]["audio_only_gaps"] == 2
    again = env.post(f"/api/documents/{reg['document_id']}/tracks/folder", {"root_id": root["id"], "rel": "Audiobooks/On Reading Aloud"}).json()
    assert again["added"] == 0 and all(t["existing"] for t in again["tracks"])
    assert len(env.c.get(f"/api/documents/{reg['document_id']}").json()["tracks"]) == 3
    bad = env.post(f"/api/documents/{reg['document_id']}/tracks/folder", {"root_id": root["id"], "rel": "../.."})
    assert bad.status_code == 403
    empty = env.post(f"/api/documents/{reg['document_id']}/tracks/folder", {"root_id": root["id"], "rel": "layout"})
    assert empty.status_code == 400 and empty.json()["error"]["code"] == "no_audio"


def test_book_groups_separate_chapter_pdfs_in_order(env):
    """A book supplied as one PDF per chapter: the entries stay separate documents but form one ordered book."""
    a = env.register()["document_id"]
    b = env.register(env.lib / "layout" / "layout-cases.pdf")["document_id"]
    c = env.register(env.lib / "layout" / "encrypted.pdf")["document_id"]
    assert env.c.get(f"/api/documents/{a}").json()["book"] is None
    r = env.post(f"/api/documents/{a}/book", {"document_id": b, "book_title": "Collected Essays"}).json()
    assert r["book_title"] == "Collected Essays" and [p["id"] for p in r["parts"]] == [a, b]
    r = env.post(f"/api/documents/{b}/book", {"document_id": c}).json()          # joined from any part; placed last
    assert [p["id"] for p in r["parts"]] == [a, b, c]
    mid = env.c.get(f"/api/documents/{b}").json()["book"]
    assert (mid["position"], mid["previous"]["id"], mid["next"]["id"]) == (2, a, c)
    assert env.c.get(f"/api/documents/{c}").json()["book"]["next"] is None
    r = env.post(f"/api/documents/{c}/book/move", {"earlier": True}).json()
    assert [p["id"] for p in r["parts"]] == [a, c, b] and [p["book_seq"] for p in r["parts"]] == [1, 2, 3]
    env.delete(f"/api/documents/{c}/book")
    assert env.c.get(f"/api/documents/{c}").json()["book"] is None
    assert [p["id"] for p in env.c.get(f"/api/documents/{a}").json()["book"]["parts"]] == [a, b]
    assert env.post(f"/api/documents/{a}/book", {"document_id": a}).status_code == 409
    # renaming the book through one part's details would split it, so the title is changed for the whole book
    env.put(f"/api/documents/{c}/metadata", {"book_title": "Collected Essays"})
    assert [p["id"] for p in env.c.get(f"/api/documents/{a}").json()["book"]["parts"]] == [a, b, c]
    # each PDF keeps its own pages: nothing is merged
    assert env.c.get(f"/api/documents/{b}").json()["version"]["sha256"] != env.c.get(f"/api/documents/{a}").json()["version"]["sha256"]
