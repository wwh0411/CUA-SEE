"""
Read-only SQLite transport.

Used by adapters whose target software publishes all persistent state to a
local sqlite database (Zotero, Firefox-derived apps, some Electron apps).

Zotero in particular keeps its library in `~/Zotero/zotero.sqlite` and uses
WAL journaling, so we can read concurrently with the live process — provided
we open the database read-only (`mode=ro`) and let SQLite pick up WAL
changes naturally. The transport never writes, never holds long locks, and
never alters the file.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from threading import Lock


class SqliteRoError(RuntimeError):
    pass


class SqliteRoClient:
    """Synchronous, lock-serialized, read-only sqlite client.

    Two open modes:
      - `direct` (default): open the DB at `db_path` with `mode=ro`. Works
        for almost everything; relies on the target app using WAL or no
        active write transaction.
      - `snapshot=True`: copy the file (and `-wal`/`-shm` sidecars) to a
        temp location once at connect time, then read from the copy. Use
        this when the live file uses non-WAL journaling and the target app
        is holding an exclusive lock.
    """

    def __init__(self, db_path: str, *, snapshot: bool = False,
                 recv_timeout: float = 5.0):
        self.db_path = os.path.abspath(os.path.expanduser(db_path))
        self.snapshot = snapshot
        self.recv_timeout = recv_timeout
        self._conn: sqlite3.Connection | None = None
        self._active_path: str | None = None
        self._tmpdir: str | None = None
        self._lock = Lock()

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> "SqliteRoClient":
        if not os.path.exists(self.db_path):
            raise SqliteRoError(f"sqlite db not found: {self.db_path}")
        active = self.db_path
        if self.snapshot:
            self._tmpdir = tempfile.mkdtemp(prefix="state_hooks_sqlite_")
            active = os.path.join(self._tmpdir, os.path.basename(self.db_path))
            try:
                shutil.copy2(self.db_path, active)
                for suffix in ("-wal", "-shm"):
                    src = self.db_path + suffix
                    if os.path.exists(src):
                        shutil.copy2(src, active + suffix)
            except OSError as e:
                raise SqliteRoError(f"snapshot copy failed: {e}") from e
        self._active_path = active

        uri = f"file:{active}?mode=ro&immutable={'1' if self.snapshot else '0'}"
        try:
            self._conn = sqlite3.connect(uri, uri=True, timeout=self.recv_timeout,
                                         check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        except sqlite3.Error as e:
            raise SqliteRoError(f"open failed: {e}") from e
        return self

    def is_alive(self) -> bool:
        if self._conn is None:
            return False
        try:
            self._conn.execute("SELECT 1")
            return True
        except sqlite3.Error:
            return False

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
            self._conn = None
        if self._tmpdir and os.path.isdir(self._tmpdir):
            shutil.rmtree(self._tmpdir, ignore_errors=True)
            self._tmpdir = None

    # ── query helpers ─────────────────────────────────────────────────────

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        if self._conn is None:
            raise SqliteRoError("not connected")
        with self._lock:
            try:
                cur = self._conn.execute(sql, params)
            except sqlite3.Error as e:
                raise SqliteRoError(f"query failed: {e}\nSQL: {sql}") from e
            rows = cur.fetchall()
        return [dict(r) for r in rows]

    def query_one(self, sql: str, params: tuple = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def query_scalar(self, sql: str, params: tuple = (), default=None):
        row = self.query_one(sql, params)
        if row is None:
            return default
        return next(iter(row.values()))

    def tables(self) -> list[str]:
        return [r["name"] for r in self.query(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]

    @property
    def active_path(self) -> str | None:
        return self._active_path
