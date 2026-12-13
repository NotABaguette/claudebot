"""The office ledger: an append-only, hash-chained record of every change an agent made to the library.

One row per write (create, edit, mkdir): who (Forge's run and team, from the trusted proxy header), which
tool, which path, the file's sha256 and ETag before and after, what changed (cells, sizes) and the
quality checks' result. Rows cannot be updated or deleted (triggers), and each row's hash covers the
previous row's hash, so ``verify()`` finds any edit made to the database file behind its back.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  actor TEXT NOT NULL,
  tool TEXT NOT NULL,
  action TEXT NOT NULL,
  path TEXT NOT NULL,
  before_sha256 TEXT,
  after_sha256 TEXT,
  before_etag TEXT,
  after_etag TEXT,
  ok INTEGER NOT NULL,
  detail TEXT NOT NULL,
  prev_hash TEXT NOT NULL,
  hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ledger_path ON ledger(path);
CREATE TRIGGER IF NOT EXISTS ledger_no_update BEFORE UPDATE ON ledger
  BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ledger_no_delete BEFORE DELETE ON ledger
  BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;
"""

GENESIS = "0" * 64
_FIELDS = (
    "at", "actor", "tool", "action", "path", "before_sha256", "after_sha256",
    "before_etag", "after_etag", "ok", "detail",
)  # fmt: skip


def _digest(prev: str, row: dict[str, Any]) -> str:
    body = json.dumps([prev, *[row[k] for k in _FIELDS]], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


class Ledger:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(_SCHEMA)

    def record(
        self,
        *,
        actor: str,
        tool: str,
        action: str,
        path: str,
        before_sha256: str | None = None,
        after_sha256: str | None = None,
        before_etag: str | None = None,
        after_etag: str | None = None,
        ok: bool = True,
        detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        row: dict[str, Any] = {
            "at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "actor": actor[:300] or "unknown",
            "tool": tool,
            "action": action,
            "path": path,
            "before_sha256": before_sha256,
            "after_sha256": after_sha256,
            "before_etag": before_etag,
            "after_etag": after_etag,
            "ok": 1 if ok else 0,
            "detail": json.dumps(detail or {}, ensure_ascii=False, sort_keys=True, default=str),
        }
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                last = self._db.execute("SELECT hash FROM ledger ORDER BY seq DESC LIMIT 1").fetchone()
                prev = last["hash"] if last else GENESIS
                h = _digest(prev, row)
                cur = self._db.execute(
                    f"INSERT INTO ledger ({', '.join(_FIELDS)}, prev_hash, hash) "
                    f"VALUES ({', '.join('?' * len(_FIELDS))}, ?, ?)",
                    [*[row[k] for k in _FIELDS], prev, h],
                )
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return {"seq": cur.lastrowid, **row, "detail": json.loads(row["detail"]), "hash": h}

    def entries(
        self, path: str | None = None, limit: int = 50, prefix: str | None = None
    ) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 500))
        if path:
            q, args = "SELECT * FROM ledger WHERE path = ? ORDER BY seq DESC LIMIT ?", [path, limit]
        elif prefix and prefix != "/":
            q = "SELECT * FROM ledger WHERE path = ? OR path LIKE ? ESCAPE '\\' ORDER BY seq DESC LIMIT ?"
            esc = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            args = [prefix, esc + "/%", limit]
        else:
            q, args = "SELECT * FROM ledger ORDER BY seq DESC LIMIT ?", [limit]
        with self._lock:
            rows = self._db.execute(q, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d["detail"])
            d["ok"] = bool(d["ok"])
            out.append(d)
        return out

    def verify(self) -> tuple[bool, int | None]:
        """(True, None) when the chain is intact, else (False, first bad seq)."""
        prev = GENESIS
        with self._lock:
            rows = self._db.execute("SELECT * FROM ledger ORDER BY seq").fetchall()
        for r in rows:
            d = dict(r)
            if d["prev_hash"] != prev or _digest(prev, d) != d["hash"]:
                return False, d["seq"]
            prev = d["hash"]
        return True, None

    def close(self) -> None:
        self._db.close()
