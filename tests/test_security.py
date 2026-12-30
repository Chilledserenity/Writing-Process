"""T13 — local security. All offline; conftest's socket guard fails any outbound connection."""
import logging
import os
import shutil
import sys

import pytest

from backend.app.config import Settings


def test_bind_address_is_loopback_only(monkeypatch):
    assert Settings().host == "127.0.0.1"
    monkeypatch.setenv("ISRE_HOST", "0.0.0.0")
    assert Settings().host == "127.0.0.1"                                   # not configurable through the environment
    from backend.app import cli
    import inspect
    assert "0.0.0.0" not in inspect.getsource(cli) and "--host" not in inspect.getsource(cli)


def test_host_origin_and_token_checks(env):
    c, H = env.c, env.H
    assert c.get("/api/session", headers={"Host": "evil.example"}).status_code == 403           # DNS rebinding
    assert c.get("/api/session", headers={"Host": "127.0.0.1.evil.example:8765"}).status_code == 403
    assert c.get("/api/session", headers={"Host": "127.0.0.1:8765"}).status_code == 200
    assert c.post("/api/roots", json={"path": str(env.lib)}).status_code == 403                 # no token
    assert c.post("/api/roots", json={"path": str(env.lib)}, headers={"X-ISRE-Token": "x" * 43}).status_code == 403
    r = c.post("/api/roots", json={"path": str(env.lib)}, headers={**H, "Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden_origin"
    assert c.get("/api/documents", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403  # cross-site read
    assert c.get("/api/session", headers={"Origin": "http://localhost:5173"}).status_code == 403
    ok = c.post("/api/roots", json={"path": str(env.lib)}, headers={**H, "Origin": "http://testserver"})
    assert ok.status_code == 200
    assert c.put("/api/mode", json={"mode": "reading"}).status_code == 403
    assert c.delete("/api/notes/x").status_code == 403


def test_security_headers_and_no_cors(env):
    r = env.c.get("/api/session", headers={"Origin": "http://testserver"})
    assert "access-control-allow-origin" not in r.headers
    csp = r.headers["content-security-policy"]
    assert "connect-src 'self'" in csp and "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-eval'" not in csp.replace("'wasm-unsafe-eval'", "") and "http:" not in csp and "https:" not in csp
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"
    o = env.c.options("/api/roots", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert o.status_code in (403, 405) and "access-control-allow-origin" not in o.headers
    assert env.c.get("/docs").status_code == 404 and env.c.get("/openapi.json").status_code == 404


def test_paths_outside_approved_roots_are_refused(env, tmp_path):
    env.add_root()
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.pdf"
    secret.write_bytes((env.pdf).read_bytes())
    P = lambda p: env.post("/api/documents/register", {"path": str(p)})
    assert P(secret).json()["error"]["code"] == "outside_roots"
    assert P(env.lib / ".." / "outside" / "secret.pdf").json()["error"]["code"] == "outside_roots"   # traversal
    assert P(sys.executable).status_code in (400, 403)                       # a real file elsewhere on the machine
    assert P(env.lib / "sample" / "narration-matched.txt").json()["error"]["code"] == "unsupported_type"
    assert P(env.lib / "nope.pdf").status_code == 404
    link = env.lib / "innocent.pdf"
    try:
        os.symlink(secret, link)                                             # symlink escaping the root
    except OSError:                                                          # Windows without the symlink privilege
        link = None
    if link:
        assert P(link).json()["error"]["code"] == "outside_roots"
    reg = P(env.pdf).json()
    env.wait(reg.get("job_id"))
    shutil.copy2(env.wav, outside / "elsewhere.wav")
    shutil.copy2(env.tr_ok, outside / "elsewhere.json")
    r = env.post(f"/api/documents/{reg['document_id']}/tracks", {"path": str(outside / "elsewhere.wav")})
    assert r.status_code == 403 and r.json()["error"]["code"] == "outside_roots"
    r = env.post(f"/api/documents/{reg['document_id']}/tracks", {"path": str(env.wav), "transcript_path": str(outside / "elsewhere.json")})
    assert r.status_code == 403 and r.json()["error"]["code"] == "outside_roots"
    assert env.c.get(f"/api/documents/{reg['document_id']}").json()["tracks"] == []
    (env.lib / "sample" / "private.docx").write_text("x")
    (env.lib / "sample" / ".hidden.pdf").write_text("x")
    root = env.c.get("/api/roots").json()["roots"][0]
    for rel in ("..", "../outside", "/etc", "sample/../../outside"):
        b = env.c.get("/api/browse", params={"root_id": root["id"], "rel": rel})
        assert b.status_code in (403, 404), rel
    ok = env.c.get("/api/browse", params={"root_id": root["id"], "rel": "sample"}).json()
    names = {e["name"] for e in ok["files"]}
    assert env.pdf.name in names and "private.docx" not in names and ".hidden.pdf" not in names   # supported types only
    for whole_drive in ("/", env.lib.anchor):                                # "/" or "C:\\": refused
        assert env.post("/api/roots", {"path": whole_drive}).status_code in (400, 403)
    assert env.c.get("/api/documents/../../etc/passwd").status_code in (403, 404)


def test_no_arbitrary_file_route_and_ids_are_opaque(env):
    doc, tid = env.sample()
    for url in (f"/api/documents/{doc['id']}/pdf?path=/etc/passwd", "/api/tracks/..%2F..%2Fetc%2Fpasswd/audio",
                "/api/documents/%2Fetc%2Fpasswd/pdf", "/api/tracks/nope/audio"):
        r = env.c.get(url)
        assert r.status_code in (200, 404) and b"root:" not in r.content
    assert env.c.get(f"/api/documents/{doc['id']}/pdf?path=/etc/passwd").content[:5] == b"%PDF-"


def test_logs_and_diagnostics_are_content_free(env, caplog, monkeypatch):
    monkeypatch.setenv("ISRE_PROVIDER_API_KEY", "sk-LEAK-CHECK-99")
    caplog.set_level(logging.DEBUG)
    doc, tid = env.sample()
    sid = env.post("/api/sandbox/sessions", {"version_id": doc["version"]["id"], "track_id": tid, "time_ms": 50000}).json()["session_id"]
    env.post(f"/api/sandbox/{sid}/query", {"text": "/mock sentinel LOGLEAK-AI-TEXT"})
    env.post(f"/api/sandbox/{sid}/query", {"text": "/mock fail LOGLEAK-QUESTION"})
    env.put("/api/mode", {"mode": "note_review"})
    env.post("/api/notes/drafts", {"text": "LOGLEAK-NOTE-TEXT", "input_kind": "typed"})
    logged = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith(("isre", "backend", "uvicorn")))
    for needle in ("LOGLEAK", "sk-LEAK", "violet", "recognised", str(env.pdf)):
        assert needle not in logged
    d = env.c.get("/api/diagnostics")
    assert d.json()["integrity"] == {"source": True, "corpus": True} and d.json()["api_key_present"] is True
    for needle in ("LOGLEAK", "sk-LEAK", str(env.lib), "On Reading Aloud"):
        assert needle not in d.text
    assert "sk-LEAK" not in env.c.get("/api/session").text
    from backend.app.cli import build_uvicorn_config
    cfg = build_uvicorn_config(env.app, env.settings)
    assert cfg["access_log"] is False and cfg["host"] == "127.0.0.1"


def test_api_key_is_never_persisted(env, monkeypatch):
    monkeypatch.setenv("ISRE_PROVIDER_API_KEY", "sk-PERSIST-CHECK-42")
    env.sample()
    env.post("/api/backup")
    env.core.source.checkpoint()
    for f in env.settings.data_root.rglob("*"):
        if f.is_file():
            assert b"sk-PERSIST" not in f.read_bytes(), f


def test_encrypted_pdf_password_is_not_stored(env):
    env.add_root()
    reg = env.post("/api/documents/register", {"path": str(env.lib / "layout" / "encrypted.pdf")}).json()
    assert reg["job_id"] is None and reg["encrypted"] is True
    d = env.c.get(f"/api/documents/{reg['document_id']}").json()
    assert d["version"]["encrypted"] == 1 and d["extraction"] is None
    bad = env.post(f"/api/documents/{reg['document_id']}/extract", {"password": "wrong"}).json()
    assert env.wait(bad["job_id"])["status"] == "failed"
    assert env.c.get(f"/api/documents/{reg['document_id']}").json()["extraction"] is None
    ok = env.post(f"/api/documents/{reg['document_id']}/extract", {"password": "fixture-password"}).json()
    env.wait(ok["job_id"])
    assert env.c.get(f"/api/documents/{reg['document_id']}").json()["extraction"]["status"] == "done"
    env.core.source.checkpoint()
    for f in env.settings.data_root.rglob("*"):
        if f.is_file():
            assert b"fixture-password" not in f.read_bytes(), f


def test_frontend_makes_no_third_party_requests():
    """Static check of shipped sources: no remote URLs for scripts, fonts, analytics or APIs."""
    import re
    from conftest import REPO
    bad = []
    for f in list((REPO / "frontend" / "src").rglob("*.ts*")) + [REPO / "frontend" / "index.html"]:
        for m in re.finditer(r"https?://[^\s\"'`)]+", f.read_text(encoding="utf-8")):
            if not re.match(r"https?://(127\.0\.0\.1|localhost|www\.w3\.org)", m.group(0)):
                bad.append((f.name, m.group(0)))
    assert bad == []
