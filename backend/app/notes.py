"""Personal research corpus: user-authored notes only (BND-01, BND-02, NOTE-01, NOTE-02).

This service is reachable only from user-facing HTTP routes that require the local UI
token. It is never passed to the sandbox, a provider or a model tool. Text is stored
exactly as the user supplied it: no clean-up, paraphrase or 'correction' happens here.
"""
from __future__ import annotations

import json

from .db import Database, new_id, now

PROVENANCE = ("own_observation", "source_quotation", "external_ai_excerpt")
PROVENANCE_LABEL = {"own_observation": "My observation", "source_quotation": "Quotation from a source",
                    "external_ai_excerpt": "AI-generated excerpt (pasted by me; not my own words)"}


class NoteError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


class Notes:
    def __init__(self, db: Database):
        self.db = db

    def _note(self, nid: str):
        n = self.db.one("SELECT * FROM note WHERE id=?", (nid,))
        if not n:
            raise NoteError("not_found", "Unknown note.", 404)
        return n

    @staticmethod
    def _check(provenance: str, input_kind: str | None = None):
        if provenance not in PROVENANCE:
            raise NoteError("invalid_provenance", "Provenance must be own_observation, source_quotation or external_ai_excerpt.")
        if input_kind is not None and input_kind not in ("typed", "dictation"):
            raise NoteError("invalid_input", "Input kind must be typed or dictation.")

    def create_draft(self, text: str, input_kind: str, provenance: str = "own_observation", anchor: dict | None = None,
                     quotation: str | None = None, tags: list[str] | None = None) -> dict:
        self._check(provenance, input_kind)
        nid, rid, aid, t = new_id(), new_id(), None, now()
        with self.db.tx() as c:
            if anchor:
                aid = new_id()
                c.execute("INSERT INTO note_anchor VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (aid, anchor.get("version_id"), anchor.get("version_sha256"), anchor.get("extraction_id"),
                           anchor.get("track_id"), anchor.get("time_ms"), anchor.get("sentence_seq"), anchor.get("tok_start"),
                           anchor.get("tok_end"), anchor.get("page_index"), anchor.get("page_label"), anchor.get("passage_text"),
                           anchor.get("cite_title"), anchor.get("cite_authors"), anchor.get("cite_year"), anchor.get("cite_edition"), t))
            c.execute("INSERT INTO note(id,created_at,updated_at,provenance,input_kind,status,original_text,quotation,anchor_id,current_revision_id) "
                      "VALUES(?,?,?,?,?,'draft',?,?,?,?)", (nid, t, t, provenance, input_kind, text, quotation, aid, rid))
            c.execute("INSERT INTO note_revision(id,note_id,parent_id,text,change_type,created_at) VALUES(?,?,NULL,?,'original',?)",
                      (rid, nid, text, t))
            for tag in self._clean_tags(tags):
                c.execute("INSERT OR IGNORE INTO note_tag VALUES(?,?)", (nid, tag))
        return self.get(nid)

    @staticmethod
    def _clean_tags(tags) -> list[str]:
        return sorted({str(t).strip().casefold()[:60] for t in (tags or []) if str(t).strip()})

    def autosave_draft(self, nid: str, text: str) -> dict:
        """Crash-safe working copy. Typed drafts have no 'original' until first saved content exists;
        a dictation's raw transcript (original_text) is never overwritten."""
        n = self._note(nid)
        if n["status"] != "draft":
            raise NoteError("not_draft", "Only drafts can be autosaved; edit the note instead.", 409)
        t = now()
        with self.db.tx() as c:
            auto = c.execute("SELECT id FROM note_revision WHERE note_id=? AND change_type='draft_autosave'", (nid,)).fetchone()
            if auto:
                c.execute("UPDATE note_revision SET text=?, created_at=? WHERE id=?", (text, t, auto[0]))
                rid = auto[0]
            else:
                rid = new_id()
                c.execute("INSERT INTO note_revision(id,note_id,parent_id,text,change_type,created_at) VALUES(?,?,?,?,'draft_autosave',?)",
                          (rid, nid, n["current_revision_id"], text, t))
            if n["input_kind"] == "typed":
                first = c.execute("SELECT id FROM note_revision WHERE note_id=? AND change_type='original'", (nid,)).fetchone()[0]
                c.execute("UPDATE note_revision SET text=? WHERE id=?", (text, first))
                c.execute("UPDATE note SET original_text=? WHERE id=?", (text, nid))
            c.execute("UPDATE note SET updated_at=?, current_revision_id=? WHERE id=?", (t, rid, nid))
        return self.get(nid)

    def confirm(self, nid: str, text: str, provenance: str | None = None, quotation: str | None = None,
                tags: list[str] | None = None, citations: list[dict] | None = None) -> dict:
        n = self._note(nid)
        if n["status"] == "deleted":
            raise NoteError("deleted", "Restore the note before confirming it.", 409)
        if not text.strip():
            raise NoteError("empty", "A note cannot be empty.")
        provenance = provenance or n["provenance"]
        self._check(provenance)
        rid, t = new_id(), now()
        change = "confirm" if n["status"] == "draft" else "edit"
        with self.db.tx() as c:
            parent = c.execute("SELECT id FROM note_revision WHERE note_id=? AND change_type!='draft_autosave' ORDER BY created_at DESC, rowid DESC LIMIT 1", (nid,)).fetchone()[0]
            c.execute("DELETE FROM note_revision WHERE note_id=? AND change_type='draft_autosave'", (nid,))
            c.execute("INSERT INTO note_revision(id,note_id,parent_id,text,change_type,created_at) VALUES(?,?,?,?,?,?)",
                      (rid, nid, parent, text, change, t))
            c.execute("UPDATE note SET status=?, provenance=?, quotation=?, updated_at=?, current_revision_id=? WHERE id=?",
                      ("confirmed" if change == "confirm" else "revised", provenance,
                       quotation if quotation is not None else n["quotation"], t, rid, nid))
            if tags is not None:
                c.execute("DELETE FROM note_tag WHERE note_id=?", (nid,))
                for tag in self._clean_tags(tags):
                    c.execute("INSERT OR IGNORE INTO note_tag VALUES(?,?)", (nid, tag))
            if citations is not None:
                c.execute("DELETE FROM note_citation WHERE note_id=?", (nid,))
                for ct in citations:
                    c.execute("INSERT OR IGNORE INTO note_citation VALUES(?,?,?,?,?)",
                              (nid, ct["evidence_id"], ct.get("excerpt"), ct.get("page_label"), ct.get("page_index")))
        return self.get(nid)

    def delete(self, nid: str) -> dict:
        n = self._note(nid)
        t = now()
        with self.db.tx() as c:
            c.execute("INSERT INTO note_revision(id,note_id,parent_id,text,change_type,created_at) VALUES(?,?,?,?,'delete',?)",
                      (new_id(), nid, n["current_revision_id"], "", t))
            c.execute("UPDATE note SET status='deleted', updated_at=? WHERE id=?", (t, nid))
        return {"deleted": True, "recoverable": True}

    def restore(self, nid: str) -> dict:
        self._note(nid)
        with self.db.tx() as c:
            last = c.execute("SELECT id, change_type FROM note_revision WHERE note_id=? AND change_type IN('original','confirm','edit') "
                             "ORDER BY created_at DESC, rowid DESC LIMIT 1", (nid,)).fetchone()
            status = {"original": "draft", "confirm": "confirmed", "edit": "revised"}[last[1]]
            c.execute("INSERT INTO note_revision(id,note_id,parent_id,text,change_type,created_at) VALUES(?,?,?,?,'restore',?)",
                      (new_id(), nid, last[0], "", now()))
            c.execute("UPDATE note SET status=?, current_revision_id=?, updated_at=? WHERE id=?", (status, last[0], now(), nid))
        return self.get(nid)

    def purge(self, nid: str) -> dict:
        """Permanent removal, only on an explicit, separately confirmed user request."""
        n = self._note(nid)
        with self.db.tx() as c:
            c.execute("UPDATE note SET current_revision_id=NULL WHERE id=?", (nid,))
            for tbl in ("note_tag", "note_citation"):
                c.execute(f"DELETE FROM {tbl} WHERE note_id=?", (nid,))
            c.execute("UPDATE note_revision SET parent_id=NULL WHERE note_id=?", (nid,))
            c.execute("DELETE FROM note_revision WHERE note_id=?", (nid,))
            c.execute("DELETE FROM note WHERE id=?", (nid,))
            if n["anchor_id"]:
                c.execute("DELETE FROM note_anchor WHERE id=?", (n["anchor_id"],))
        return {"purged": True}

    def get(self, nid: str, with_revisions: bool = True) -> dict:
        n = dict(self._note(nid))
        cur = self.db.one("SELECT text FROM note_revision WHERE id=?", (n["current_revision_id"],))
        n["text"] = cur["text"] if cur else n["original_text"]
        n["provenance_label"] = PROVENANCE_LABEL[n["provenance"]]
        n["tags"] = [r["tag"] for r in self.db.q("SELECT tag FROM note_tag WHERE note_id=? ORDER BY tag", (nid,))]
        n["citations"] = [dict(r) for r in self.db.q("SELECT evidence_id, excerpt, page_label, page_index FROM note_citation WHERE note_id=?", (nid,))]
        a = self.db.one("SELECT * FROM note_anchor WHERE id=?", (n["anchor_id"],)) if n["anchor_id"] else None
        n["anchor"] = dict(a) if a else None
        if with_revisions:
            n["revisions"] = [dict(r) for r in self.db.q(
                "SELECT id, parent_id, text, change_type, editor, created_at FROM note_revision WHERE note_id=? ORDER BY created_at, rowid", (nid,))]
        return n

    def list(self, q: str | None = None, version_id: str | None = None, tag: str | None = None, status: str | None = None,
             date_from: str | None = None, date_to: str | None = None, sentence_seq: int | None = None) -> list[dict]:
        sql = "SELECT n.id FROM note n LEFT JOIN note_anchor a ON a.id=n.anchor_id WHERE 1=1"
        p: list = []
        if status:
            sql += " AND n.status=?"
            p.append(status)
        else:
            sql += " AND n.status!='deleted'"
        if version_id:
            sql += " AND a.version_id=?"
            p.append(version_id)
        if sentence_seq is not None:
            sql += " AND a.sentence_seq=?"
            p.append(sentence_seq)
        if tag:
            sql += " AND n.id IN (SELECT note_id FROM note_tag WHERE tag=?)"
            p.append(tag)
        if date_from:
            sql += " AND n.created_at>=?"
            p.append(date_from)
        if date_to:
            sql += " AND n.created_at<=?"
            p.append(date_to)
        out = [self.get(r["id"], with_revisions=False) for r in self.db.q(sql + " ORDER BY n.created_at DESC", p)]
        if q:
            needle = q.casefold()
            out = [n for n in out if needle in n["text"].casefold() or needle in (n["quotation"] or "").casefold()
                   or needle in n["original_text"].casefold() or any(needle in t.casefold() for t in n["tags"])]
        return out

    def tags(self) -> list[str]:
        return [r["tag"] for r in self.db.q("SELECT DISTINCT tag FROM note_tag ORDER BY tag")]

    # ---------------------------------------------------------------- export
    def export(self, note_ids: list[str] | None, fmt: str, include_ai_excerpts: bool = False) -> tuple[str, str, int]:
        """Returns (content, media_type, count). Sandbox dialogue is not reachable from here at all.
        Notes the user labelled as AI excerpts are excluded unless explicitly included."""
        ids = note_ids if note_ids else [n["id"] for n in self.list()]
        notes = [self.get(i) for i in ids]
        notes = [n for n in notes if n["status"] != "deleted" and (include_ai_excerpts or n["provenance"] != "external_ai_excerpt")]
        notes.sort(key=lambda n: n["created_at"])
        if fmt == "json":
            return json.dumps({"format": "isre-notes-export/1", "exported_at": now(), "authorship": "user",
                               "includes_ai_excerpts": include_ai_excerpts, "includes_sandbox_dialogue": False,
                               "notes": notes}, indent=1, ensure_ascii=False), "application/json", len(notes)
        if fmt != "markdown":
            raise NoteError("invalid_format", "Format must be markdown or json.")
        out = ["# Research notes", "", f"Exported {now()} \u00b7 {len(notes)} note(s) \u00b7 authored by the researcher"
               + (" \u00b7 includes excerpts the researcher labelled as AI-generated" if include_ai_excerpts else ""), ""]
        for n in notes:
            a = n["anchor"] or {}
            src = ", ".join(x for x in (a.get("cite_authors"), a.get("cite_title")) if x)
            if a.get("cite_year"):
                src += f" ({a['cite_year']})"
            out += [f"## {n['created_at'][:16].replace('T', ' ')} UTC \u2014 {n['provenance_label']}", ""]
            if src:
                out += [f"*Source:* {src}, p. {a.get('page_label')} (PDF page {(a.get('page_index') or 0) + 1})", ""]
            out += [n["text"], ""]
            if n["quotation"]:
                out += ["> " + n["quotation"].replace("\n", "\n> "), ""]
            for ct in n["citations"]:
                out += [f"- Cited evidence `{ct['evidence_id']}` (p. {ct['page_label']}): {ct['excerpt'] or ''}"]
            if n["tags"]:
                out += ["", "*Tags:* " + ", ".join(n["tags"])]
            meta = f"note `{n['id']}` \u00b7 status {n['status']} \u00b7 input {n['input_kind']} \u00b7 {len(n['revisions'])} revision(s)"
            if n["original_text"] != n["text"]:
                out += ["", "<details><summary>Original " + ("transcript" if n["input_kind"] == "dictation" else "text")
                        + "</summary>", "", n["original_text"], "", "</details>"]
            out += ["", f"<sub>{meta}</sub>", "", "---", ""]
        return "\n".join(out), "text/markdown", len(notes)
