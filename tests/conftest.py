"""Shared test harness. Everything runs offline against SYNTHETIC fixtures with the mock
provider and mock transcriber. A socket guard fails any test that tries to reach the network."""
from __future__ import annotations

import shutil
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.server import create_app

REPO = Path(__file__).resolve().parent.parent
FIX = REPO / "fixtures"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    attempts = []
    real = socket.socket.connect

    def guard(self, addr, *a, **k):
        host = addr[0] if isinstance(addr, tuple) else str(addr)
        if host not in ("127.0.0.1", "::1", "localhost"):
            attempts.append(addr)
            raise AssertionError(f"unexpected outbound network connection to {addr}")
        return real(self, addr, *a, **k)

    monkeypatch.setattr(socket.socket, "connect", guard)
    yield attempts
    assert attempts == []


class Env:
    def __init__(self, tmp: Path, **overrides):
        self.tmp = tmp
        self.lib = tmp / "lib"
        if not self.lib.exists():
            shutil.copytree(FIX / "sample", self.lib / "sample")
            shutil.copytree(FIX / "layout", self.lib / "layout")
        self.settings = Settings(data_root=tmp / "data", provider="mock", transcriber="mock", static_dir=tmp / "no-static")
        for k, v in overrides.items():
            setattr(self.settings, k, v)
        self.app = create_app(self.settings)
        self.core = self.app.state.core
        self.c = TestClient(self.app)
        self.H = {"X-ISRE-Token": self.c.get("/api/session").json()["token"]}
        self.pdf = next((self.lib / "sample").glob("*.pdf"))
        self.wav = self.lib / "sample" / "narration-matched.wav"
        self.mp3 = next((self.lib / "sample").glob("*.mp3"))
        self.tr_ok = self.lib / "sample" / "narration-matched.transcript.json"
        self.tr_mm = next((self.lib / "sample").glob("*mismatched.transcript.json"))

    # -- helpers
    def post(self, url, json=None, **kw):
        return self.c.post(url, json=json if json is not None else {}, headers=self.H, **kw)

    def put(self, url, json=None):
        return self.c.put(url, json=json if json is not None else {}, headers=self.H)

    def delete(self, url):
        return self.c.delete(url, headers=self.H)

    def wait(self, job_id):
        return self.core.jobs.wait(job_id) if job_id else None

    def add_root(self, path=None):
        r = self.post("/api/roots", {"path": str(path or self.lib)})
        assert r.status_code == 200, r.text
        return r.json()

    def register(self, path=None, **meta):
        self.add_root()
        r = self.post("/api/documents/register", {"path": str(path or self.pdf), "metadata": meta or None})
        assert r.status_code == 200, r.text
        out = r.json()
        self.wait(out.get("job_id"))
        return out

    def sample(self, mismatched=False):
        """Registered sample with one aligned track. Returns (doc, track_id)."""
        reg = self.register(title="On Reading Aloud", authors="ISRE Fixture Author", year="2026", confirmed=True)
        audio, tr = (self.mp3, self.tr_mm) if mismatched else (self.wav, self.tr_ok)
        t = self.post(f"/api/documents/{reg['document_id']}/tracks", {"path": str(audio), "transcript_path": str(tr),
                                                                     "page_start": 1, "page_end": 3, "chapter_label": "Ch. 1"}).json()
        a = self.post(f"/api/tracks/{t['track_id']}/align").json()
        self.wait(a["job_id"])
        return self.c.get(f"/api/documents/{reg['document_id']}").json(), t["track_id"]

    def close(self):
        self.core.close()


@pytest.fixture(autouse=True)
def ocr_off_by_default(monkeypatch):
    """Results must not depend on whether Tesseract happens to be installed. OCR tests opt in."""
    monkeypatch.setenv("ISRE_OCR", "off")


@pytest.fixture
def ocr(monkeypatch):
    from backend.workers import extraction as ex
    monkeypatch.setenv("ISRE_OCR", "auto")
    exe = ex.find_tesseract()
    if not exe:
        pytest.skip("Tesseract is not installed on this machine: OCR tests NOT RUN")
    return exe


@pytest.fixture
def env(tmp_path):
    e = Env(tmp_path)
    yield e
    e.close()


@pytest.fixture
def make_env(tmp_path):
    made = []

    def _make(**overrides):
        e = Env(tmp_path, **overrides)
        made.append(e)
        return e
    yield _make
    for e in made:
        e.close()
