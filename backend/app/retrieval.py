"""Read-only evidence retrieval. This is the ONLY data capability handed to the sandbox.

It is constructed with a read-only SQLite handle on the source database and has no
reference to the corpus database, the filesystem, jobs or playback (BND-01, SEC-04).
"""
from __future__ import annotations

import re

from .db import Database
from .textnorm import fold, norm_text

EVIDENCE_RE = re.compile(r"^ev\.([0-9a-f]{32})\.(\d+)\.(\d+)$")
MAX_SPAN_TOKENS = 600
MAX_LIMIT = 10


class RetrievalError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def evidence_id(extraction_id: str, tok_start: int, tok_end: int) -> str:
    return f"ev.{extraction_id}.{tok_start}.{tok_end}"


class Retrieval:
    def __init__(self, ro_db: Database):
        assert ro_db.readonly, "retrieval must be given a read-only database handle"
        self.db = ro_db

    # ---- helpers
    def _labels(self, eid: str) -> dict[int, str]:
        return {r["page_index"]: (r["printed_label"] or r["pdf_label"] or str(r["page_index"] + 1))
                for r in self.db.q("SELECT page_index, printed_label, pdf_label FROM page WHERE extraction_id=?", (eid,))}

    def _cite(self, eid: str) -> dict:
        r = self.db.one("SELECT d.title, d.authors, d.year, d.edition, d.metadata_status, v.id version_id FROM extraction_run e "
                        "JOIN document_version v ON v.id=e.version_id JOIN document d ON d.id=v.document_id WHERE e.id=?", (eid,))
        return dict(r) if r else {}

    def _span(self, eid: str, a: int, b: int) -> dict:
        rows = self.db.q("SELECT seq, text, norm, page_index, role, sentence_seq FROM token WHERE extraction_id=? AND seq BETWEEN ? AND ? ORDER BY seq",
                         (eid, a, b))
        if not rows or rows[0]["seq"] != a or rows[-1]["seq"] != b:
            raise RetrievalError("unknown_evidence", "Evidence range does not exist.")
        s0, s1 = rows[0]["sentence_seq"], rows[-1]["sentence_seq"]
        sents = self.db.q("SELECT text, tok_start, tok_end FROM sentence WHERE extraction_id=? AND seq BETWEEN ? AND ? ORDER BY seq", (eid, s0, s1))
        whole = sents and sents[0]["tok_start"] == a and sents[-1]["tok_end"] == b
        labels = self._labels(eid)
        p0, p1 = rows[0]["page_index"], rows[-1]["page_index"]
        pstat = {r["page_index"]: r["status"] for r in self.db.q("SELECT page_index,status FROM page WHERE extraction_id=? AND page_index BETWEEN ? AND ?", (eid, p0, p1))}
        return {"evidence_id": evidence_id(eid, a, b), "extraction_id": eid, "tok_start": a, "tok_end": b,
                "text": " ".join(s["text"] for s in sents) if whole else " ".join(r["text"] for r in rows),
                "norm": [r["norm"] for r in rows if r["norm"]],
                "role": rows[0]["role"], "sentence_start": s0, "sentence_end": s1,
                "page_index": p0, "page_index_end": p1, "page_label": labels.get(p0), "page_label_end": labels.get(p1),
                "text_source": "ocr" if any(v == "ocr_ok" for v in pstat.values()) else "native",
                "cite": self._cite(eid)}

    # ---- the four model-facing read operations (spec §7.2)
    def get_evidence(self, evid: str, allowed_versions: set[str]) -> dict:
        m = EVIDENCE_RE.match(evid or "")
        if not m:
            raise RetrievalError("unknown_evidence", "Malformed evidence ID.")
        eid, a, b = m.group(1), int(m.group(2)), int(m.group(3))
        run = self.db.one("SELECT version_id FROM extraction_run WHERE id=?", (eid,))
        if not run:
            raise RetrievalError("unknown_evidence", "Evidence ID does not resolve to a source.")
        if run["version_id"] not in allowed_versions:
            raise RetrievalError("out_of_scope", "Evidence is outside the scope selected by the researcher.")
        if b < a or b - a > MAX_SPAN_TOKENS:
            raise RetrievalError("unknown_evidence", "Evidence range is invalid.")
        return self._span(eid, a, b)

    def get_neighbourhood(self, evid: str, before: int, after: int, allowed_versions: set[str]) -> dict:
        ev = self.get_evidence(evid, allowed_versions)
        before, after = max(0, min(int(before), 5)), max(0, min(int(after), 5))
        eid = ev["extraction_id"]
        rows = self.db.q("SELECT seq, tok_start, tok_end, role FROM sentence WHERE extraction_id=? AND seq BETWEEN ? AND ? ORDER BY seq",
                         (eid, ev["sentence_start"] - before - 6, ev["sentence_end"] + after + 6))
        same = [r for r in rows if r["role"] == ev["role"] or r["role"] in ("body", "heading")]
        prev = [r for r in same if r["seq"] < ev["sentence_start"]][-before:] if before else []
        nxt = [r for r in same if r["seq"] > ev["sentence_end"]][:after]
        return {"focus": ev, "before": [self._span(eid, r["tok_start"], r["tok_end"]) for r in prev],
                "after": [self._span(eid, r["tok_start"], r["tok_end"]) for r in nxt]}

    def get_anchor_context(self, anchor: dict, radius: int) -> dict:
        if not anchor.get("extraction_id") or anchor.get("sentence_seq") is None:
            return {"available": False, "note": "The reading position is not aligned to the text; no passage is known."}
        s = self.db.one("SELECT tok_start, tok_end FROM sentence WHERE extraction_id=? AND seq=?", (anchor["extraction_id"], anchor["sentence_seq"]))
        evid = evidence_id(anchor["extraction_id"], s["tok_start"], s["tok_end"])
        out = self.get_neighbourhood(evid, radius, radius, {anchor["version_id"]})
        out["available"] = True
        if anchor.get("selection"):
            sel = anchor["selection"]
            out["selected_by_researcher"] = self._span(anchor["extraction_id"], sel["tok_start"], sel["tok_end"])
        return out

    def search_evidence(self, extraction_id: str, query: str, mode: str = "lexical", limit: int = 5, cursor: int = 0,
                        sentence_window: tuple[int, int] | None = None, fold_diacritics: bool = True) -> dict:
        """Deterministic scan of every sentence in scope. Results are paginated and the response
        always says how many matches exist and that the page shown is selective (never 'complete')."""
        limit = max(1, min(int(limit), MAX_LIMIT))
        cursor = max(0, int(cursor))
        f = fold if fold_diacritics else (lambda x: x)
        terms = [f(t) for t in norm_text(query)]
        if not terms:
            return {"results": [], "total": 0, "next_cursor": None, "selective": True}
        phrase = " ".join(terms)
        stop = {"the", "a", "an", "of", "and", "or", "to", "in", "is", "it", "that", "what", "does", "do", "by", "this",
                "mean", "means", "author", "how", "why", "are", "be", "on", "for", "with", "as", "which", "here"}
        keys = [t for t in terms if t not in stop and len(t) > 2] or terms
        sql = "SELECT seq, norm_text, tok_start, tok_end FROM sentence WHERE extraction_id=?"
        params: list = [extraction_id]
        if sentence_window:
            sql += " AND seq BETWEEN ? AND ?"
            params += list(sentence_window)
        hits = []
        for r in self.db.q(sql + " ORDER BY seq", params):
            nt = f(r["norm_text"])
            words = nt.split()
            if len(terms) > 1 and f" {phrase} " in f" {nt} ":
                score = 100.0
            else:
                found = sum(1 for k in set(keys) if k in words)
                if not found:
                    continue
                score = found / len(set(keys))
            hits.append((score, r["seq"], r["tok_start"], r["tok_end"]))
        hits.sort(key=lambda h: (-h[0], h[1]))
        page = hits[cursor:cursor + limit]
        nxt = cursor + limit if cursor + limit < len(hits) else None
        return {"query_terms": keys, "mode": "lexical", "total": len(hits), "returned": len(page), "next_cursor": nxt,
                "selective": True,
                "coverage_note": "Lexical matches in successfully extracted text only; ranked and paginated. Not a "
                                 "conceptual search and not a complete account of the idea.",
                "results": [{**self._span(extraction_id, a, b), "score": round(s, 2)} for s, _, a, b in page]}

    def scope_text_contains(self, extraction_id: str, norm_words: list[str]) -> dict | None:
        """Locate an exact normalised word sequence anywhere in the extraction (quotation check)."""
        if not norm_words:
            return None
        needle = " ".join(fold(w) for w in norm_words)
        for r in self.db.q("SELECT seq, norm_text, tok_start, tok_end FROM sentence WHERE extraction_id=? ORDER BY seq", (extraction_id,)):
            if f" {needle} " in f" {fold(r['norm_text'])} ":
                return self._span(extraction_id, r["tok_start"], r["tok_end"])
        return None
