"""SQLite access and versioned migrations.

Two physically separate databases enforce the environment boundary (spec §3):
  * source.sqlite  — source library, derived text, alignment, progress, jobs
  * corpus.sqlite  — the personal research corpus (user-authored notes)
The sandbox/retrieval services only ever receive a READ-ONLY handle to the
source database and no handle at all to the corpus database.
"""
from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id() -> str:
    return uuid.uuid4().hex


def _connect(path: Path, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        con = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, check_same_thread=False, timeout=30)
        con.execute("PRAGMA query_only=ON")
        # A read-only handle must not be able to reach any other database file (BND-01).
        con.set_authorizer(lambda action, *a: sqlite3.SQLITE_DENY if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH)
                           else sqlite3.SQLITE_OK)
    else:
        con = sqlite3.connect(path, check_same_thread=False, timeout=30)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.row_factory = sqlite3.Row
    return con


class Database:
    """One writer connection guarded by a lock, plus per-thread reader connections."""

    def __init__(self, path: Path, kind: str, readonly: bool = False):
        self.path, self.kind, self.readonly = path, kind, readonly
        self._lock = threading.RLock()
        self._con = _connect(path, readonly)
        if not readonly:
            self.migrate()

    def migrate(self) -> list[str]:
        applied_now = []
        with self._lock:
            self._con.execute("CREATE TABLE IF NOT EXISTS schema_migration(name TEXT PRIMARY KEY, applied_at TEXT)")
            done = {r[0] for r in self._con.execute("SELECT name FROM schema_migration")}
            for f in sorted((MIGRATIONS / self.kind).glob("*.sql")):
                if f.name in done:
                    continue
                self._con.executescript("BEGIN;" + f.read_text(encoding="utf-8") + ";COMMIT;")
                self._con.execute("INSERT INTO schema_migration VALUES(?,?)", (f.name, now()))
                self._con.commit()
                applied_now.append(f.name)
        return applied_now

    def q(self, sql: str, params=()) -> list[sqlite3.Row]:
        with self._lock:
            return self._con.execute(sql, params).fetchall()

    def one(self, sql: str, params=()) -> sqlite3.Row | None:
        with self._lock:
            return self._con.execute(sql, params).fetchone()

    def tx(self):
        """Context manager: serialised write transaction."""
        return _Tx(self)

    def backup_to(self, dest: Path) -> None:
        """Consistent snapshot using SQLite's online backup API (§10.3)."""
        with self._lock:
            out = sqlite3.connect(dest)
            try:
                self._con.backup(out)
            finally:
                out.close()

    def checkpoint(self) -> None:
        """Fold the write-ahead log into the main file (used before byte-level inspection or copying)."""
        with self._lock:
            self._con.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def integrity_ok(self) -> bool:
        return self.one("PRAGMA integrity_check")[0] == "ok"

    def close(self):
        with self._lock:
            self._con.close()


class _Tx:
    def __init__(self, db: Database):
        self.db = db

    def __enter__(self) -> sqlite3.Connection:
        self.db._lock.acquire()
        self.db._con.execute("BEGIN IMMEDIATE")
        return self.db._con

    def __exit__(self, et, ev, tb):
        try:
            if et is None:
                self.db._con.commit()
            else:
                self.db._con.rollback()
        finally:
            self.db._lock.release()
        return False
