"""Background jobs: persisted status, cancellation, restart recovery (NFR-02).
Job rows hold status and counts only — never document content or secrets."""
from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from .db import Database, new_id, now

log = logging.getLogger("isre.jobs")


class Cancelled(Exception):
    pass


class JobContext:
    def __init__(self, runner: "JobRunner", job_id: str):
        self.runner, self.id = runner, job_id

    def cancelled(self) -> bool:
        r = self.runner.db.one("SELECT cancel_requested FROM job WHERE id=?", (self.id,))
        return bool(r and r[0])

    def check(self):
        if self.cancelled():
            raise Cancelled()

    def progress(self, done: int, total: int, message: str = ""):
        with self.runner.db.tx() as c:
            c.execute("UPDATE job SET progress=?, total=?, message=?, updated_at=? WHERE id=?",
                      (done, total, message, now(), self.id))


class JobRunner:
    def __init__(self, db: Database, workers: int = 1):
        self.db = db
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="isre-job")
        self.handlers: dict[str, Callable[[JobContext, dict], dict | None]] = {}
        self.secrets: dict[str, dict] = {}     # in-memory only (e.g. a PDF password); never persisted
        self._futures: dict[str, object] = {}
        self._lock = threading.Lock()
        # anything still "running"/"queued" from a previous process was interrupted
        with db.tx() as c:
            c.execute("UPDATE job SET status='interrupted', message='interrupted by restart; retry to resume', "
                      "updated_at=? WHERE status IN('running','queued')", (now(),))

    def register(self, kind: str, fn):
        self.handlers[kind] = fn

    def submit(self, kind: str, target_id: str, payload: dict | None = None, secret: dict | None = None) -> str:
        jid = new_id()
        with self.db.tx() as c:
            c.execute("INSERT INTO job(id,kind,target_id,payload,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                      (jid, kind, target_id, json.dumps(payload or {}), now(), now()))
        if secret:
            self.secrets[jid] = secret
        with self._lock:
            self._futures[jid] = self.pool.submit(self._run, jid, kind, payload or {})
        return jid

    def _set(self, jid, **kw):
        cols = ", ".join(f"{k}=?" for k in kw)
        with self.db.tx() as c:
            c.execute(f"UPDATE job SET {cols}, updated_at=? WHERE id=?", (*kw.values(), now(), jid))

    def _run(self, jid: str, kind: str, payload: dict):
        ctx = JobContext(self, jid)
        if ctx.cancelled():
            self._set(jid, status="cancelled")
            return
        self._set(jid, status="running")
        try:
            result = self.handlers[kind](ctx, payload)
            self._set(jid, status="done", result=json.dumps(result or {}))
        except Cancelled:
            self._set(jid, status="cancelled", message="cancelled by user")
        except Exception as e:  # message is an error class/code, not document content
            log.warning("job %s (%s) failed: %s", jid, kind, type(e).__name__)
            self._set(jid, status="failed", error=f"{type(e).__name__}: {e}"[:500])
        finally:
            self.secrets.pop(jid, None)

    def cancel(self, jid: str):
        with self.db.tx() as c:
            c.execute("UPDATE job SET cancel_requested=1, updated_at=? WHERE id=?", (now(), jid))

    def get(self, jid: str) -> dict | None:
        r = self.db.one("SELECT * FROM job WHERE id=?", (jid,))
        if not r:
            return None
        d = dict(r)
        for k in ("payload", "result"):
            d[k] = json.loads(d[k]) if d[k] else None
        return d

    def wait(self, jid: str, timeout: float = 120):
        f = self._futures.get(jid)
        if f:
            f.result(timeout=timeout)
        return self.get(jid)

    def shutdown(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
