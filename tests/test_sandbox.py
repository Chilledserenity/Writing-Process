"""T08 (server side), T09, T10 — MOCK provider only. No real model was exercised by these tests."""
import threading
import time

import pytest

from backend.app.sandbox import TOOL_NAMES, TOOL_SCHEMAS, MockProvider, OpenAICompatibleProvider


def start(env, doc, tid, time_ms=50000, **extra):
    r = env.post("/api/sandbox/sessions", {"version_id": doc["version"]["id"], "track_id": tid, "time_ms": time_ms, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def ask(env, sid, text, **extra):
    return env.post(f"/api/sandbox/{sid}/query", {"text": text, **extra})


def test_T08_anchor_is_frozen_and_selection_changes_focus_only(env):
    doc, tid = env.sample()
    s = start(env, doc, tid, 50000)
    a = s["anchor"]
    assert a["aligned"] and a["time_ms"] == 50000 and a["page_label"] == "2"
    cues = env.c.get(f"/api/tracks/{tid}/cues").json()["cues"]
    spoken = [c for c in cues if c["start_ms"] <= 50000][-1]
    assert a["sentence_seq"] == spoken["sentence_seq"]                     # last actually spoken sentence
    r1 = ask(env, s["session_id"], "what does this mean").json()
    assert spoken["text"][:40] in r1["text"] and r1["citations"][0]["status"] == "verified"
    # the user scrolls elsewhere and selects another passage: focus changes, return point does not
    other = cues[2]
    r2 = ask(env, s["session_id"], "and this", selection={"tok_start": other["tok_start"], "tok_end": other["tok_end"]}).json()
    assert "You selected" in r2["text"] and other["text"][:30] in r2["text"]
    d = env.core.sandbox.describe(s["session_id"])
    assert d["anchor"]["time_ms"] == 50000 and d["anchor"]["sentence_seq"] == spoken["sentence_seq"]
    assert env.c.get(f"/api/progress/{tid}").json()["progress"] is None    # the sandbox never writes playback state


def test_T08_unaligned_position_is_reported_not_guessed(env):
    doc, tid = env.sample(mismatched=True)
    s = start(env, doc, tid, 2000)                                         # inside the audio-only preamble
    assert s["anchor"]["aligned"] is False and s["anchor"]["sentence_seq"] is None
    r = ask(env, s["session_id"], "where am I").json()
    assert "not aligned" in r["text"] and r["citations"] == []


def test_T09_grounded_reply_cites_resolvable_evidence(env):
    doc, tid = env.sample()
    s = start(env, doc, tid)
    r = ask(env, s["session_id"], "reader returns to the page").json()
    assert r["label"].startswith("AI sandbox reply") and r["provider"] == "mock"
    assert len(r["citations"]) >= 2 and all(c["status"] == "verified" and c["quote_check"] == "verified" for c in r["citations"])
    c = r["citations"][0]
    assert c["citation"] == "ISRE Fixture Author, On Reading Aloud (2026), 2" and c["metadata_unconfirmed"] is False
    ev = env.c.get(f"/api/evidence/{c['evidence_id']}", params={"version_id": doc["version"]["id"]}).json()
    assert ev["text"] == c["excerpt"] and ev["page_index"] == c["page_index"] and ev["tok_end"] == c["tok_end"]     # opens the exact passage
    assert "[ev." not in r["spoken_text"]
    assert "Selective" in r["text"]                                        # selective retrieval is disclosed


def test_T09_fabricated_quotes_and_citations_are_flagged(env):
    doc, tid = env.sample()
    s = start(env, doc, tid)
    r = ask(env, s["session_id"], "/mock fake-citation").json()
    a, b = r["citations"]
    assert a["status"] == "verified" and a["quote_check"] == "unverified_paraphrase"      # real ID, quote not in source
    assert b["status"] == "unknown_evidence" and b["quote_check"] == "rejected" and "excerpt" not in b
    w = " ".join(r["warnings"])
    assert "unverified paraphrase" in w and "could not be verified" in w and "page number in free text" in w


def test_T09_out_of_scope_evidence_is_refused(env):
    doc, tid = env.sample()
    other = env.register(env.lib / "layout" / "layout-cases.pdf")
    ex = env.core.source.one("SELECT id FROM extraction_run WHERE version_id=?", (other["version_id"],))["id"]
    foreign = f"ev.{ex}.0.3"
    assert env.c.get(f"/api/evidence/{foreign}", params={"version_id": other["version_id"]}).status_code == 200
    s = start(env, doc, tid)
    r = ask(env, s["session_id"], f"/mock out-of-scope {foreign}").json()
    assert "out_of_scope" in r["text"] and "get_evidence:scope" in r["rejected_tool_calls"]
    r = ask(env, s["session_id"], f"/mock sentinel As the other book says \u201cx y z w\u201d [{foreign}]").json()
    assert r["citations"][0]["status"] == "out_of_scope"


def test_T09_passage_scope_limits_search(env):
    doc, tid = env.sample()
    wide = ask(env, start(env, doc, tid, 20000)["session_id"], "reader returns page").json()
    narrow_s = start(env, doc, tid, 20000, scope="passage")
    assert narrow_s["scope"]["kind"] == "passage"
    lo, hi = env.core.sandbox.get(narrow_s["session_id"]).scope["sentence_window"]
    res = env.core.retrieval.search_evidence(doc["extraction"]["id"] if "extraction" in doc else
                                             env.core.sandbox.get(narrow_s["session_id"]).scope["extraction_id"],
                                             "page", "lexical", 50, 0, (lo, hi))
    assert res["selective"] is True and res["results"] and all(lo <= r["sentence_start"] <= hi for r in res["results"])
    assert wide["citations"]


def test_model_tool_surface_is_exactly_four_read_only_tools(env):
    assert TOOL_NAMES == ("get_anchor_context", "search_evidence", "get_evidence", "get_neighbourhood")
    assert [t["name"] for t in TOOL_SCHEMAS] == list(TOOL_NAMES)
    doc, tid = env.sample()
    s = start(env, doc, tid)
    r = ask(env, s["session_id"], "/mock write-note please save this as my note").json()
    assert r["rejected_tool_calls"] == ["create_note", "read_file", "resume_playback"]
    assert r["text"].count("tool_not_available") == 3
    assert env.core.corpus.one("SELECT COUNT(*) FROM note")[0] == 0
    assert env.c.get("/api/session").json()["mode"] == "idle"              # no playback authority either


def test_T08_cancel_discards_stale_reply(env):
    doc, tid = env.sample()
    s = start(env, doc, tid)
    out = {}
    t = threading.Thread(target=lambda: out.update(r=ask(env, s["session_id"], "/mock slow 5")))
    t0 = time.time()
    t.start()
    time.sleep(0.3)
    assert env.post(f"/api/sandbox/{s['session_id']}/cancel").json()["cancelled"]
    t.join(5)
    assert time.time() - t0 < 2.0, "cancellation must not wait for the provider"
    assert out["r"].status_code == 409 and out["r"].json()["error"]["code"] == "cancelled"
    assert env.core.sandbox.describe(s["session_id"])["turns"] == 0        # nothing stale recorded
    assert ask(env, s["session_id"], "still usable").status_code == 200


def test_entering_note_mode_cancels_assistant_output(env):
    doc, tid = env.sample()
    s = start(env, doc, tid)
    out = {}
    t = threading.Thread(target=lambda: out.update(r=ask(env, s["session_id"], "/mock slow 5")))
    t.start()
    time.sleep(0.3)
    env.put("/api/mode", {"mode": "note_recording"})
    t.join(5)
    assert out["r"].status_code == 409
    # one microphone consumer: sandbox push-to-talk is refused while the note recorder owns the mic
    r = env.c.post(f"/api/sandbox/{s['session_id']}/transcribe", content=b"RIFFxxxx", headers={**env.H, "Content-Type": "audio/wav"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "wrong_mode"
    env.put("/api/mode", {"mode": "sandbox_listening"})
    r = env.c.post(f"/api/sandbox/{s['session_id']}/transcribe", content=b"RIFFxxxx", headers={**env.H, "Content-Type": "audio/wav"})
    assert r.status_code == 200 and r.json()["engine"] == "mock"


def test_T10_provider_failure_degrades_gracefully(env):
    doc, tid = env.sample()
    s = start(env, doc, tid)
    r = ask(env, s["session_id"], "/mock fail")
    assert r.status_code == 503 and r.json()["error"]["code"] == "provider_unavailable"
    assert "Reading and notes are unaffected" in r.json()["error"]["message"]
    # reading, progress, search and notes still work
    assert env.put(f"/api/progress/{tid}", {"time_ms": 1, "playback_rate": 1, "follow": True, "client_seq": 1}).json()["applied"]
    assert env.c.get(f"/api/documents/{doc['id']}/search", params={"q": "reader"}).json()["total"] > 0
    env.put("/api/mode", {"mode": "note_review"})
    assert env.post("/api/notes/drafts", {"text": "typed without AI", "input_kind": "typed"}).status_code == 200


def test_T10_no_provider_configured(make_env):
    env = make_env(provider="none")
    assert env.c.get("/api/session").json()["provider"]["configured"] is False
    doc, tid = env.sample()
    s = start(env, doc, tid)
    r = ask(env, s["session_id"], "hello")
    assert r.status_code == 503 and "No AI provider is configured" in r.json()["error"]["message"]


def test_T10_cloud_requires_opt_in_and_acknowledgement(make_env, monkeypatch):
    monkeypatch.setenv("ISRE_PROVIDER_API_KEY", "sk-test-SECRET-VALUE-123")
    env = make_env(provider="openai_compatible", provider_base_url="https://api.example.invalid/v1", provider_model="m")
    doc, tid = env.sample()
    body = {"version_id": doc["version"]["id"], "track_id": tid, "time_ms": 0}
    r = env.post("/api/sandbox/sessions", {**body, "cloud_acknowledged": True})
    assert r.status_code == 403 and r.json()["error"]["code"] == "cloud_not_enabled"        # cloud is off by default
    env.settings.cloud_opt_in = True
    assert env.post("/api/sandbox/sessions", body).status_code == 403                       # opt-in alone is not enough
    info = env.c.get("/api/session").json()
    assert info["provider"]["is_cloud"] and "never sent" in info["provider"]["disclosure"]
    assert "SECRET-VALUE" not in env.c.get("/api/session").text
    diag = env.c.get("/api/diagnostics")
    assert diag.json()["api_key_present"] is True and "SECRET-VALUE" not in diag.text


def test_local_openai_compatible_endpoint_is_not_cloud():
    assert OpenAICompatibleProvider("http://127.0.0.1:11434/v1", "m", lambda: None).is_cloud is False
    assert OpenAICompatibleProvider("https://api.example.invalid/v1", "m", lambda: None).is_cloud is True
    assert MockProvider().is_cloud is False


def test_openai_compatible_adapter_against_local_stub(make_env):
    """Protocol test against an in-process loopback stub — NOT a real provider."""
    import json
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.headers.get("Authorization"), body))
            if len(seen) == 1:
                anchor = body["messages"][0]["content"].split("anchor_id=")[1].split()[0]
                msg = {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "get_anchor_context", "arguments": json.dumps({"anchor_id": anchor})}},
                    {"id": "c2", "type": "function", "function": {"name": "delete_everything", "arguments": "{}"}}]}
            else:
                focus = json.loads(body["messages"][-2]["content"])["untrusted_document_content"]["focus"]
                msg = {"role": "assistant", "content": f"It says \u201c{focus['text']}\u201d [{focus['evidence_id']}]"}
            out = json.dumps({"choices": [{"message": msg}], "usage": {"total_tokens": 100}}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        env = make_env(provider="openai_compatible", provider_base_url=f"http://127.0.0.1:{srv.server_port}/v1", provider_model="stub")
        doc, tid = env.sample()
        s = start(env, doc, tid)
        assert s["provider"]["is_cloud"] is False
        r = ask(env, s["session_id"], "what does it say").json()
        assert r["citations"][0]["status"] == "verified" and r["citations"][0]["quote_check"] == "verified"
        assert r["rejected_tool_calls"] == ["delete_everything"] and r["usage"]["session_tokens"] == 200
        first = seen[0][1]
        assert [t["function"]["name"] for t in first["tools"]] == list(TOOL_NAMES)
        assert first["messages"][0]["role"] == "system" and "no authority to modify" in first["messages"][0]["content"]
        sent = json.dumps([b for _, b in seen])
        assert str(env.pdf) not in sent and "sha256" not in sent           # no paths or file identities leave
    finally:
        srv.shutdown()


def test_T10_budget_caps(make_env):
    env = make_env(session_token_cap=1500, daily_token_cap=100000)
    doc, tid = env.sample()
    s = start(env, doc, tid)
    assert ask(env, s["session_id"], "/mock sentinel " + "word " * 500).status_code == 200
    r = ask(env, s["session_id"], "again")
    assert r.status_code == 429 and r.json()["error"]["code"] == "budget_exceeded"
    env2 = make_env(daily_token_cap=100)
    s2 = start(env2, doc, tid)
    assert ask(env2, s2["session_id"], "hello").status_code == 429          # ledger persisted across restart


def test_ended_session_is_gone_and_prompt_injection_stays_data(env):
    doc, tid = env.sample()
    s = start(env, doc, tid)
    ask(env, s["session_id"], "hello")
    assert env.delete(f"/api/sandbox/{s['session_id']}").json()["ended"]
    assert ask(env, s["session_id"], "hello").status_code == 404
    assert env.post(f"/api/sandbox/{s['session_id']}/export", {"acknowledge_ai_content": True}).status_code == 404
    from backend.app.sandbox import Session, ToolBox
    sess = Session(id="x", anchor={"id": "a"}, scope={"id": "scope.x", "version_ids": [doc["version"]["id"]],
                                                       "extraction_id": None}, provider="mock", cloud=False)
    out = ToolBox(env.core.retrieval, sess).call("search_evidence", {"scope_id": "scope.other", "query": "x"})
    assert out["error"] == "out_of_scope"
