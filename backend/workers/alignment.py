"""Audio-to-text alignment core (ALN-01..04). Pure functions, no I/O, no network, no AI API.

Input: the canonical source tokens of a page range, and narration words with times
(from a validated timed transcript or from local ASR). Output: sentence/phrase cues,
an explicit gap register and coverage statistics.

Principles (spec §6.2):
  * monotonic alignment built from DISTINCTIVE anchors (n-grams unique on both sides
    within the current window) — a repeated phrase is never matched to its first
    lexical occurrence, only positioned between neighbouring anchors;
  * bounded work: recursion between anchors, small DP only for short leftovers;
  * no timestamp is interpolated across a gap; unmatched text gets no cue.
"""
from __future__ import annotations

import bisect
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher

from backend.app.textnorm import match_forms, norm_token

MAPPING_VERSION = 1
DP_CELL_CAP = 250_000
ELIGIBLE_DEFAULT = ("body", "heading")


@dataclass
class HypWord:
    form: str
    start_ms: int
    end_ms: int
    seg: int
    seg_first: bool          # first spoken unit of its transcript segment
    exact: bool              # True: word-level time; False: estimated inside a timed segment
    text: str = ""


class TranscriptError(ValueError):
    pass


def words_from_timed_transcript(doc: dict, duration_ms: int | None) -> tuple[list[HypWord], str]:
    """Validate and flatten a timed transcript. Accepts the ISRE format (ms) and
    Whisper-style JSON (seconds, optional per-word times). Untrustworthy timing is rejected."""
    segs = doc.get("segments")
    if not isinstance(segs, list) or not segs:
        raise TranscriptError("transcript has no segments")
    out: list[HypWord] = []
    last_start, basis = -1, "word"
    for si, s in enumerate(segs):
        if "start_ms" in s:
            st, en = int(s["start_ms"]), int(s["end_ms"])
        elif "start" in s:
            st, en = round(float(s["start"]) * 1000), round(float(s["end"]) * 1000)
        else:
            raise TranscriptError(f"segment {si} has no timestamps")
        if st < last_start or en < st:
            raise TranscriptError(f"segment {si}: timestamps are not monotonic")
        if duration_ms and en > duration_ms + 500:
            raise TranscriptError(f"segment {si} ends after the audio ({en} ms > {duration_ms} ms)")
        last_start = st
        first = True
        if s.get("words"):
            for w in s["words"]:
                wt = w.get("text", w.get("word", ""))
                ws = int(w["start_ms"]) if "start_ms" in w else round(float(w["start"]) * 1000)
                we = int(w["end_ms"]) if "end_ms" in w else round(float(w["end"]) * 1000)
                if we < ws or ws < st - 500 or we > en + 500:
                    raise TranscriptError(f"segment {si}: word time outside its segment")
                for f in match_forms(norm_token(wt)):
                    out.append(HypWord(f, ws, we, si, first, True, wt))
                    first = False
        else:
            basis = "segment"
            units = [(f, w) for w in str(s.get("text", "")).split() for f in match_forms(norm_token(w))]
            total = sum(len(f) + 1 for f, _ in units) or 1
            pos = 0
            for f, w in units:   # estimate only INSIDE the segment; flagged exact=False
                a = st + (en - st) * pos // total
                pos += len(f) + 1
                b = st + (en - st) * pos // total
                out.append(HypWord(f, a, b, si, first, False, w))
                first = False
    return out, basis


# ------------------------------------------------------------- sequence alignment
def _similar(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) < 4:
        return False
    return SequenceMatcher(None, a, b).ratio() >= 0.75


def _lis(pairs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Longest subsequence increasing in both coordinates (pairs sorted by first)."""
    tails: list[int] = []
    tail_idx: list[int] = []
    prev = [-1] * len(pairs)
    for k, (_, j) in enumerate(pairs):
        pos = bisect.bisect_left(tails, j)
        if pos == len(tails):
            tails.append(j)
            tail_idx.append(k)
        else:
            tails[pos] = j
            tail_idx[pos] = k
        prev[k] = tail_idx[pos - 1] if pos else -1
    out, k = [], tail_idx[-1] if tail_idx else -1
    while k != -1:
        out.append(pairs[k])
        k = prev[k]
    return out[::-1]


def _unique_anchor_pairs(a: list[str], b: list[str], n: int) -> list[tuple[int, int]]:
    if len(a) < n or len(b) < n:
        return []
    ga = Counter(tuple(a[i:i + n]) for i in range(len(a) - n + 1))
    gb = Counter(tuple(b[j:j + n]) for j in range(len(b) - n + 1))
    pos_b = {g: j for j in range(len(b) - n + 1) if gb[(g := tuple(b[j:j + n]))] == 1}
    pairs = [(i, pos_b[g]) for i in range(len(a) - n + 1)
             if ga[(g := tuple(a[i:i + n]))] == 1 and g in pos_b]
    return _lis(pairs)


def _dp(a: list[str], b: list[str]) -> list[tuple[int | None, int | None, bool]]:
    """Needleman–Wunsch on a short window. Returns ops (i, j, exact)."""
    n, m = len(a), len(b)
    score = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        score[i][0] = -i
    for j in range(1, m + 1):
        score[0][j] = -j
    for i in range(1, n + 1):
        ai, row, up = a[i - 1], score[i], score[i - 1]
        for j in range(1, m + 1):
            bj = b[j - 1]
            s = 2 if ai == bj else (1 if _similar(ai, bj) else -2)
            row[j] = max(up[j - 1] + s, up[j] - 1, row[j - 1] - 1)
    ops, i, j = [], n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0:
            ai, bj = a[i - 1], b[j - 1]
            s = 2 if ai == bj else (1 if _similar(ai, bj) else -2)
            if score[i][j] == score[i - 1][j - 1] + s:
                ops.append((i - 1, j - 1, ai == bj) if s > 0 else (i - 1, None, False))
                if s <= 0:
                    ops.append((None, j - 1, False))
                i, j = i - 1, j - 1
                continue
        if i > 0 and score[i][j] == score[i - 1][j] - 1:
            ops.append((i - 1, None, False))
            i -= 1
        else:
            ops.append((None, j - 1, False))
            j -= 1
    return ops[::-1]


def align_sequences(a: list[str], b: list[str]) -> list[tuple[int, int, bool]]:
    """Monotonic matches between source units `a` and spoken units `b`: (i, j, exact)."""
    matches: list[tuple[int, int, bool]] = []
    stack = [(0, len(a), 0, len(b))]
    while stack:
        a0, a1, b0, b1 = stack.pop()
        if a0 >= a1 or b0 >= b1:
            continue
        sa, sb = a[a0:a1], b[b0:b1]
        pairs: list[tuple[int, int]] = []
        n_used = 0
        for n in (5, 3, 2):
            pairs = _unique_anchor_pairs(sa, sb, n)
            if pairs:
                n_used = n
                break
        if not pairs:
            if len(sa) * len(sb) <= DP_CELL_CAP:
                matches += [(a0 + i, b0 + j, ex) for i, j, ex in _dp(sa, sb) if i is not None and j is not None]
            # else: window too large and without any distinctive anchor -> honest non-match
            continue
        ci = cj = 0
        for i, j in pairs:
            if i < ci or j < cj:
                continue
            stack.append((a0 + ci, a0 + i, b0 + cj, b0 + j))
            for k in range(n_used):
                matches.append((a0 + i + k, b0 + j + k, True))
            ci, cj = i + n_used, j + n_used
        stack.append((a0 + ci, a1, b0 + cj, b1))
    matches.sort()
    # enforce strict monotonicity (defensive; anchors/DP already guarantee it)
    out, lj = [], -1
    for i, j, ex in matches:
        if j > lj:
            out.append((i, j, ex))
            lj = j
    if len(out) < 20:
        return out
    # Drop isolated lexical coincidences (e.g. "this is a ..." inside an audio-only preamble):
    # a match must have at least 4 neighbours within +/-6 units on BOTH sequences.
    keep, lo = [], 0
    for k, (i, j, ex) in enumerate(out):
        while out[lo][0] < i - 6:
            lo += 1
        n, m = 0, lo
        while m < len(out) and out[m][0] <= i + 6:
            n += abs(out[m][1] - j) <= 6
            m += 1
        if n >= 5:
            keep.append((i, j, ex))
    return keep


# ------------------------------------------------------------- cues and gaps
def build_alignment(tokens: list[dict], sentences: list[dict], hyp: list[HypWord], *,
                    eligible_roles=ELIGIBLE_DEFAULT, page_range: tuple[int, int] | None = None,
                    duration_ms: int | None = None, timing_basis: str = "word") -> dict:
    """tokens: dicts with seq, sentence_seq, role, norm, page_index, text (canonical order)."""
    in_range = [t for t in tokens if page_range is None or page_range[0] <= t["page_index"] <= page_range[1]]
    excluded = Counter(t["role"] for t in in_range if t["role"] not in eligible_roles)
    elig = [t for t in in_range if t["role"] in eligible_roles]
    units: list[tuple[int, str]] = []          # (index into elig, form)
    forms_per_tok: list[int] = []
    for ei, t in enumerate(elig):
        fs = match_forms(t["norm"]) if t["norm"] else []
        forms_per_tok.append(len(fs))
        units += [(ei, f) for f in fs]
    matches = align_sequences([f for _, f in units], [h.form for h in hyp])

    tok_hits: dict[int, list[tuple[int, bool]]] = {}
    hyp_used = [False] * len(hyp)
    for ui, hj, ex in matches:
        tok_hits.setdefault(units[ui][0], []).append((hj, ex))
        hyp_used[hj] = True

    def tok_state(ei: int) -> str:
        need = forms_per_tok[ei]
        if need == 0:
            return "empty"
        got = tok_hits.get(ei, [])
        return "none" if not got else ("matched" if len(got) == need else "partial")

    by_sentence: dict[int, list[int]] = {}
    for ei, t in enumerate(elig):
        by_sentence.setdefault(t["sentence_seq"], []).append(ei)

    cues: list[dict] = []
    for sseq in sorted(by_sentence):
        eis = [e for e in by_sentence[sseq] if forms_per_tok[e]]
        hit = [e for e in eis if tok_state(e) != "none"]
        if not eis or not hit:
            continue
        # split into phrases wherever the narrator inserted >1.5 s of audio-only material
        phrases, cur = [], [hit[0]]
        for prev, e in zip(hit, hit[1:]):
            pj, nj = tok_hits[prev][-1][0], tok_hits[e][0][0]
            ins = [hyp[k] for k in range(pj + 1, nj) if not hyp_used[k]]
            if ins and ins[-1].end_ms - ins[0].start_ms > 1500:
                phrases.append(cur)
                cur = []
            cur.append(e)
        phrases.append(cur)
        frac = len(hit) / len(eis)
        exact_frac = sum(1 for e in hit if tok_state(e) == "matched" and all(x for _, x in tok_hits[e])) / len(eis)
        for ph in phrases:
            if frac < 0.5 or len(ph) == 0:
                continue
            first_h, last_h = hyp[tok_hits[ph[0]][0][0]], hyp[tok_hits[ph[-1]][-1][0]]
            start, end = first_h.start_ms, last_h.end_ms
            onset_exact = first_h.exact or (first_h.seg_first and ph[0] == eis[0])
            whole = len(phrases) == 1
            # a sentence whose first words went unmatched has no trustworthy onset
            leading_ok = ph[0] == eis[0] or not whole
            status = "matched" if (frac >= 0.85 and onset_exact and leading_ok) else "uncertain"
            conf = round(exact_frac * (1.0 if onset_exact else 0.6), 3)
            cues.append({
                "sentence_seq": sseq,
                "tok_start": elig[ph[0] if not whole else by_sentence[sseq][0]]["seq"],
                "tok_end": elig[ph[-1] if not whole else by_sentence[sseq][-1]]["seq"],
                "start_ms": start, "end_ms": max(end, start + 1), "confidence": conf, "status": status,
                "granularity": "sentence" if whole else "phrase"})
    cues.sort(key=lambda c: (c["start_ms"], c["tok_start"]))
    for a, b in zip(cues, cues[1:]):
        if a["end_ms"] > b["start_ms"]:
            a["end_ms"] = max(a["start_ms"] + 1, b["start_ms"])

    cue_sentences = {c["sentence_seq"] for c in cues}
    gaps: list[dict] = []
    run: list[int] = []

    def flush_text_run():
        if not run:
            return
        whole_sentence = any(elig[e]["sentence_seq"] not in cue_sentences for e in run)
        if len(run) >= 3 or whole_sentence:
            before = [tok_hits[e][-1][0] for e in range(run[0]) if e in tok_hits][-1:]
            hint = hyp[before[0]].end_ms if before else 0
            gaps.append({"kind": "skipped_text", "tok_start": elig[run[0]]["seq"], "tok_end": elig[run[-1]]["seq"],
                         "start_ms": hint, "end_ms": hint,
                         "text": " ".join(elig[e]["text"] for e in run)[:400]})
        run.clear()

    for ei in range(len(elig)):
        st = tok_state(ei)
        if st == "none":
            run.append(ei)
        elif st != "empty":
            flush_text_run()
    flush_text_run()

    audio_only_ms = 0
    k = 0
    while k < len(hyp):
        if hyp_used[k]:
            k += 1
            continue
        j = k
        while j + 1 < len(hyp) and not hyp_used[j + 1]:
            j += 1
        dur = hyp[j].end_ms - hyp[k].start_ms
        if j - k + 1 >= 3 or dur >= 1000:
            audio_only_ms += dur
            gaps.append({"kind": "audio_only", "tok_start": None, "tok_end": None,
                         "start_ms": hyp[k].start_ms, "end_ms": hyp[j].end_ms,
                         "text": " ".join(dict.fromkeys(h.text for h in hyp[k:j + 1]))[:400]})
        k = j + 1
    gaps.sort(key=lambda g: (g["start_ms"], g["tok_start"] or 0))

    eligible_n = sum(1 for n in forms_per_tok if n)
    matched_n = sum(1 for ei in range(len(elig)) if tok_state(ei) in ("matched", "partial"))
    stats = {
        "eligible_tokens": eligible_n, "matched_tokens": matched_n,
        "coverage": round(matched_n / eligible_n, 4) if eligible_n else 0.0,
        "excluded_tokens_by_role": dict(excluded),
        "spoken_units": len(hyp), "spoken_units_matched": sum(hyp_used),
        "audio_only_ms": audio_only_ms, "duration_ms": duration_ms,
        "cues": len(cues), "cues_matched": sum(c["status"] == "matched" for c in cues),
        "cues_uncertain": sum(c["status"] == "uncertain" for c in cues),
        "skipped_text_gaps": sum(g["kind"] == "skipped_text" for g in gaps),
        "audio_only_gaps": sum(g["kind"] == "audio_only" for g in gaps),
        "timing_basis": timing_basis,
        "note": "Coverage measures word matching, not timing accuracy.",
    }
    validate(cues, {t["seq"] for t in tokens}, duration_ms)
    return {"cues": cues, "gaps": gaps, "stats": stats}


def validate(cues: list[dict], token_seqs: set[int], duration_ms: int | None) -> None:
    """ALN-03: bounds, monotonic non-overlapping times, existing target tokens."""
    last_end = 0
    for c in cues:
        if c["start_ms"] < 0 or c["end_ms"] <= c["start_ms"] - 0 and c["end_ms"] < c["start_ms"]:
            raise ValueError("cue with invalid bounds")
        if duration_ms and c["end_ms"] > duration_ms + 500:
            raise ValueError("cue ends after the audio")
        if c["start_ms"] < last_end:
            raise ValueError("cues overlap or are not monotonic")
        if c["tok_start"] not in token_seqs or c["tok_end"] not in token_seqs or c["tok_end"] < c["tok_start"]:
            raise ValueError("cue references a missing token")
        last_end = c["end_ms"]


def apply_manual_anchors(cues: list[dict], anchors: list[dict], sentences: dict[int, dict]) -> list[dict]:
    """A manual pair (time + sentence) replaces any automatic cue for that sentence. The user
    asserts the onset only; the cue ends at the next cue or after a short nominal span."""
    out = [c for c in cues if c["sentence_seq"] not in {a["sentence_seq"] for a in anchors}]
    for a in anchors:
        s = sentences[a["sentence_seq"]]
        out.append({"sentence_seq": s["seq"], "tok_start": s["tok_start"], "tok_end": s["tok_end"],
                    "start_ms": a["time_ms"], "end_ms": a["time_ms"] + 400 * max(1, len(s["norm_text"].split())),
                    "confidence": 1.0, "status": "manual", "granularity": "sentence"})
    out.sort(key=lambda c: c["start_ms"])
    for a, b in zip(out, out[1:]):
        if a["end_ms"] > b["start_ms"]:
            a["end_ms"] = max(a["start_ms"] + 1, b["start_ms"])
    return out
