"""ALN-01..04, T05 and the logic of T07 — synthetic fixtures. These tests establish the
matching logic only; they are NOT a measurement of timing accuracy on real narration (T04)."""
import json
import random

import pytest

from backend.workers.alignment import (HypWord, TranscriptError, align_sequences, build_alignment,
                                       words_from_timed_transcript)
from backend.workers.extraction import assemble, extract_pages
from conftest import FIX

SAMPLE = next((FIX / "sample").glob("*.pdf"))


@pytest.fixture(scope="module")
def doc():
    a = assemble(list(extract_pages(str(SAMPLE))))
    toks = [dict(seq=i, sentence_seq=a.token_sentence[i], role=t.role, norm=t.norm, page_index=t.page_index, text=t.text)
            for i, t in enumerate(a.tokens)]
    return toks, a.sentences


def run(doc, name):
    toks, sents = doc
    tr = json.loads(next((FIX / "sample").glob(name)).read_text(encoding="utf-8"))
    hyp, basis = words_from_timed_transcript(tr, None)
    return build_alignment(toks, sents, hyp, page_range=(1, 3), timing_basis=basis), tr, sents


def test_matched_narration_coverage_and_exact_segment_onsets(doc):
    res, tr, sents = run(doc, "narration-matched.transcript.json")
    st = res["stats"]
    assert st["coverage"] >= 0.95 and st["audio_only_gaps"] == 0 and st["skipped_text_gaps"] == 0
    assert st["excluded_tokens_by_role"] == {"header": 12, "footnote": 15}     # counted separately, not hidden
    starts = {s["start_ms"] for s in tr["segments"]}
    assert all(c["start_ms"] in starts for c in res["cues"])                   # no invented onset
    assert len(res["cues"]) == len(tr["segments"])
    # headings where the narrator skipped the number are flagged uncertain rather than silently accepted
    assert {sents[c["sentence_seq"]]["role"] for c in res["cues"] if c["status"] == "uncertain"} == {"heading"}
    crossing = next(c for c in res["cues"] if "recognised" in sents[c["sentence_seq"]]["text"])
    assert crossing["status"] == "matched"                                      # hyphenation + page break handled


def test_mismatched_narration_reports_every_introduced_divergence(doc):
    res, tr, sents = run(doc, "*mismatched.transcript.json")
    by_kind = lambda k: [g for g in res["gaps"] if g["kind"] == k]
    audio_only, skipped = by_kind("audio_only"), by_kind("skipped_text")
    # 1. spoken preamble that is not in the text
    assert any(g["start_ms"] < 500 and "synthetic test recording" in g["text"] for g in audio_only)
    # 2. inserted aside
    aside = next(g for g in audio_only if "brief aside" in g["text"])
    # 3. chapter begins mid-text: the first heading and two paragraphs were never narrated
    assert any("Listening Reader" in g["text"] and g["tok_end"] - g["tok_start"] > 60 for g in skipped)
    # 4. one omitted sentence later on
    assert any(g["text"].startswith("To pause at an exact passage") for g in skipped)
    assert len(audio_only) == 2 and len(skipped) == 2                           # nothing missed, nothing spurious
    text_of = lambda c: sents[c["sentence_seq"]]["text"]
    cued = [text_of(c) for c in res["cues"]]
    # repeated phrase: the un-narrated FIRST occurrence gets no cue; the narrated second one does
    assert not any(t.startswith("The eye moves forward") for t in cued)
    rep = next(c for c in res["cues"] if text_of(c).startswith("When the two clocks drift apart"))
    seg = next(s for s in tr["segments"] if s["text"].startswith("When the two clocks"))
    assert rep["start_ms"] == seg["start_ms"] and rep["status"] == "matched"
    # no cue is fabricated inside an audio-only interval, and alignment recovers right after it
    for g in audio_only:
        assert not any(c["start_ms"] < g["end_ms"] and c["end_ms"] > g["start_ms"] for c in res["cues"])
    after = min((c for c in res["cues"] if c["start_ms"] >= aside["end_ms"]), key=lambda c: c["start_ms"])
    assert text_of(after).endswith("Interruption") and after["start_ms"] - aside["end_ms"] < 500
    assert not any(t.startswith("To pause at an exact passage") for t in cued)
    assert 0.6 < res["stats"]["coverage"] < 0.75                                 # honest partial coverage


def test_cues_are_monotonic_non_overlapping_and_reference_real_tokens(doc):
    for name in ("narration-matched.transcript.json", "*mismatched.transcript.json"):
        res, _, sents = run(doc, name)
        last = 0
        for c in res["cues"]:
            assert c["start_ms"] >= last and c["end_ms"] > c["start_ms"]
            last = c["end_ms"]
            s = sents[c["sentence_seq"]]
            assert s["tok_start"] <= c["tok_start"] <= c["tok_end"] <= s["tok_end"]


def test_word_timed_transcript_numerals_and_spelling_variants(doc):
    toks, sents = doc
    target = next(s for s in sents if s["text"].startswith("The 3 conditions"))
    spoken = ("the three conditions are simple the place is kept the question is free and the note is the readers own").split()
    hyp = [HypWord(w, 1000 + i * 300, 1250 + i * 300, 0, i == 0, True, w) for i, w in enumerate(spoken)]
    res = build_alignment(toks, sents, hyp, page_range=(2, 2), timing_basis="word")
    cue = next(c for c in res["cues"] if c["sentence_seq"] == target["seq"])
    assert cue["status"] == "matched" and cue["start_ms"] == 1000            # "3" matched the spoken "three"
    us = next(s for s in sents if "recognised" in s["text"])
    words = [w.replace("recognised", "recognized") for w in us["norm_text"].split()]
    hyp = [HypWord(w, i * 300, i * 300 + 250, 0, i == 0, True, w) for i, w in enumerate(words)]
    res = build_alignment(toks, sents, hyp, timing_basis="word")
    cue = next(c for c in res["cues"] if c["sentence_seq"] == us["seq"])
    assert cue["status"] == "matched" and cue["confidence"] < 1.0             # accepted, but not as an exact match


def test_untrustworthy_transcript_timing_is_rejected():
    with pytest.raises(TranscriptError):
        words_from_timed_transcript({"segments": [{"text": "a b", "start_ms": 500, "end_ms": 900},
                                                  {"text": "c", "start_ms": 100, "end_ms": 200}]}, None)
    with pytest.raises(TranscriptError):
        words_from_timed_transcript({"segments": [{"text": "a", "start_ms": 0, "end_ms": 99000}]}, 5000)
    with pytest.raises(TranscriptError):
        words_from_timed_transcript({"segments": []}, None)
    hyp, basis = words_from_timed_transcript({"segments": [{"text": "Hello there", "start": 0.5, "end": 1.5,
                                                            "words": [{"word": " Hello", "start": 0.5, "end": 0.9},
                                                                      {"word": " there", "start": 1.0, "end": 1.5}]}]}, 2000)
    assert basis == "word" and [(h.form, h.start_ms, h.exact) for h in hyp] == [("hello", 500, True), ("there", 1000, True)]


def test_sequence_alignment_never_pairs_different_words_and_survives_edits():
    rng = random.Random(7)
    vocab = [f"w{i}" for i in range(400)]
    refrain = ["the", "reader", "returns", "to", "the", "page"]
    src = []
    for k in range(60):
        src += rng.choices(vocab, k=rng.randint(8, 25)) + (refrain if k % 4 == 0 else [])
    hyp, truth = [], {}
    i = 0
    while i < len(src):
        r = rng.random()
        if r < 0.02:
            i += rng.randint(5, 40)            # narrator skips text
            continue
        if r < 0.04:
            hyp += [f"ins{rng.randint(0, 9999)}" for _ in range(rng.randint(3, 20))]   # narrator adds words
        truth[len(hyp)] = i
        hyp.append(src[i])
        i += 1
    matches = align_sequences(src, hyp)
    assert all(src[a] == hyp[b] for a, b, _ in matches)
    assert all(m2[0] > m1[0] and m2[1] > m1[1] for m1, m2 in zip(matches, matches[1:]))
    correct = sum(1 for a, b, _ in matches if truth.get(b) == a)
    assert correct / len(truth) > 0.97 and correct / len(matches) > 0.99


def test_large_unanchored_window_is_an_honest_non_match():
    a = [f"a{i}" for i in range(3000)]
    b = [f"b{i}" for i in range(3000)]
    assert align_sequences(a, b) == []
