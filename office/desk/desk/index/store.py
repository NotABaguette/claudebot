"""The file index: one SQLite file next to the ledger (DESK_INDEX_PATH).

refresh() walks the shared folder through the caller's Office (so it sees exactly what the Desk's account
sees under its root), re-reads only files whose ETag or mtime changed, drops files that are gone, and stops
after max_files re-reads so one call stays short; the next call carries on. search() ranks chunks with
FTS5's BM25 and, when an embedder for the same model that built the vectors is given, fuses that ranking
with cosine similarity (reciprocal rank fusion). Results cite the file and the page, sheet and cell,
paragraph or line.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import threading
from collections import deque
from typing import Any

from desk.index import extract
from desk.index.embed import Embedder, cosine
from desk.interfaces import DeskError

MAX_FILE_BYTES = 25 * 1024 * 1024
WALK_NODES = 20_000
EMBED_BUDGET = 500
VECTOR_SCAN = 50_000
RRF_K = 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
  path TEXT PRIMARY KEY, title TEXT NOT NULL, etag TEXT NOT NULL, mtime TEXT NOT NULL, size INTEGER NOT NULL,
  kind TEXT NOT NULL, chunks INTEGER NOT NULL DEFAULT 0, indexed_at TEXT NOT NULL, error TEXT
);
CREATE TABLE IF NOT EXISTS chunks (
  id INTEGER PRIMARY KEY, path TEXT NOT NULL, ord INTEGER NOT NULL, locator TEXT NOT NULL, text TEXT NOT NULL,
  vec TEXT, vec_model TEXT
);
CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, tokenize = 'unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

WORD = re.compile(r"\w+", re.UNICODE)


def words_of(query: str) -> list[str]:
    return [w for w in (m.group(0).lower() for m in WORD.finditer(query)) if len(w) > 1 or not w.isascii()][
        :20
    ]


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


class FileIndex:
    def __init__(self, path: str = ":memory:") -> None:
        self.path = path
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._db.executescript(SCHEMA)
        self._busy = threading.Lock()

    # ------------------------------------------------------------------ meta

    def _meta(self, key: str) -> str | None:
        r = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return r["value"] if r else None

    def _set_meta(self, key: str, value: str) -> None:
        self._db.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def _drop(self, path: str) -> None:
        ids = [r["id"] for r in self._db.execute("SELECT id FROM chunks WHERE path = ?", (path,))]
        self._db.executemany("DELETE FROM chunks_fts WHERE rowid = ?", [(i,) for i in ids])
        self._db.execute("DELETE FROM chunks WHERE path = ?", (path,))
        self._db.execute("DELETE FROM files WHERE path = ?", (path,))

    # ------------------------------------------------------------------ refresh

    def refresh(
        self,
        office: Any,
        max_files: int = 200,
        embedder: Embedder | None = None,
        embed_model: str | None = None,
    ) -> dict[str, Any]:
        if not self._busy.acquire(blocking=False):
            return {"busy": True}
        try:
            return self._refresh(office, max(1, min(max_files, 2000)), embedder, embed_model)
        finally:
            self._busy.release()

    def _refresh(
        self, office: Any, max_files: int, embedder: Embedder | None, model: str | None
    ) -> dict[str, Any]:
        root = office.abs("/")
        with self._lock:
            if self._meta("root") not in (None, root):
                self._db.executescript("DELETE FROM chunks_fts; DELETE FROM chunks; DELETE FROM files;")
            self._set_meta("root", root)
            known = {
                r["path"]: (r["etag"], r["mtime"])
                for r in self._db.execute("SELECT path, etag, mtime FROM files")
            }
        res = {"indexed": 0, "unchanged": 0, "removed": 0, "pending": 0, "errors": 0, "embedded": 0}
        seen: set[str] = set()
        queue, nodes = deque([root]), 0
        fresh: list[str] = []
        while queue and nodes < WALK_NODES:
            folder = queue.popleft()
            try:
                items = office.client.list(folder, 1)
            except DeskError:
                continue
            for s in items:
                nodes += 1
                if s.is_folder:
                    queue.append(s.path)
                    continue
                rel = office.rel(s.path)
                if not extract.indexable(rel):
                    continue
                seen.add(rel)
                mtime = s.modified_at.isoformat(timespec="seconds")
                if known.get(rel) == (s.etag, mtime):
                    res["unchanged"] += 1
                    continue
                if res["indexed"] + res["errors"] >= max_files:
                    res["pending"] += 1
                    continue
                if self._index_file(office, s, rel, mtime):
                    res["indexed"] += 1
                    fresh.append(rel)
                else:
                    res["errors"] += 1
        complete = not queue and nodes < WALK_NODES
        if complete:
            with self._lock:
                for gone in set(known) - seen:
                    self._drop(gone)
                    res["removed"] += 1
                self._db.commit()
        if embedder and model:
            res["embedded"], note = self._embed(embedder, model)
            if note:
                res["embed_error"] = note
        res["complete"] = complete and res["pending"] == 0
        with self._lock:
            self._set_meta("last_refresh", json.dumps({"at": _now(), **res}))
            self._db.commit()
        return res

    def _index_file(self, office: Any, s: Any, rel: str, mtime: str) -> bool:
        error: str | None = None
        chunks: list[extract.Chunk] = []
        try:
            if s.size > MAX_FILE_BYTES:
                error = "too large to index"
            else:
                data, _etag = office.client.download_with_etag(s.path)
                chunks = extract.chunks_of(rel, data)
        except DeskError as e:
            error = str(e)[:300]
        except Exception as e:  # a malformed file must not stop the walk
            error = f"could not read: {type(e).__name__}"
        title = rel.rsplit("/", 1)[-1]
        with self._lock:
            self._drop(rel)
            self._db.execute(
                "INSERT INTO files (path, title, etag, mtime, size, kind, chunks, indexed_at, error)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (rel, title, s.etag, mtime, s.size, extract.formats.kind_of(rel), len(chunks), _now(), error),
            )
            for i, c in enumerate(chunks):
                cur = self._db.execute(
                    "INSERT INTO chunks (path, ord, locator, text) VALUES (?, ?, ?, ?)",
                    (rel, i, json.dumps(c.locator), c.text),
                )
                self._db.execute(
                    "INSERT INTO chunks_fts (rowid, text) VALUES (?, ?)",
                    (cur.lastrowid, f"{title}\n{c.text}"),
                )
            self._db.commit()
        return error is None

    def _embed(self, embedder: Embedder, model: str) -> tuple[int, str | None]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, path, text FROM chunks"
                " WHERE vec_model IS NULL OR vec_model != ? ORDER BY id LIMIT ?",
                (model, EMBED_BUDGET),
            ).fetchall()
        if not rows:
            return 0, None
        try:
            vecs = embedder([f"{r['path']}\n{r['text']}" for r in rows])
        except Exception as e:
            return 0, f"embedding failed: {type(e).__name__}"
        with self._lock:
            self._db.executemany(
                "UPDATE chunks SET vec = ?, vec_model = ? WHERE id = ?",
                [(json.dumps(v), model, r["id"]) for r, v in zip(rows, vecs, strict=False)],
            )
            self._db.commit()
        return min(len(rows), len(vecs)), None

    # ------------------------------------------------------------------ search

    def search(
        self,
        query: str,
        path: str = "/",
        limit: int = 10,
        embedder: Embedder | None = None,
        embed_model: str | None = None,
    ) -> list[dict[str, Any]]:
        words = words_of(query)
        if not words:
            return []
        limit = max(1, min(limit, 50))
        prefix = "/" + path.strip("/") if path.strip("/") else ""
        like = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"
        fts = " OR ".join('"' + w.replace('"', "") + '"' for w in words)
        with self._lock:
            kw = self._db.execute(
                "SELECT c.id, c.path, c.locator, c.text, bm25(chunks_fts) AS score,"
                " snippet(chunks_fts, 0, '[', ']', ' ... ', 18) AS snip"
                " FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid"
                " WHERE chunks_fts MATCH ? AND c.path LIKE ? ESCAPE '\\' ORDER BY score LIMIT 200",
                (fts, like),
            ).fetchall()
        rank: dict[int, float] = {}
        rows: dict[int, dict[str, Any]] = {}
        for i, r in enumerate(kw):
            rank[r["id"]] = rank.get(r["id"], 0.0) + 1.0 / (RRF_K + i)
            rows[r["id"]] = {"row": r, "snip": r["snip"], "how": {"keyword"}}
        if embedder and embed_model:
            try:
                qv = embedder([query])[0]
            except Exception:
                qv = None
            if qv:
                with self._lock:
                    vs = self._db.execute(
                        "SELECT id, path, locator, text, vec FROM chunks"
                        " WHERE vec_model = ? AND path LIKE ? ESCAPE '\\'"
                        " LIMIT ?",
                        (embed_model, like, VECTOR_SCAN),
                    ).fetchall()
                scored = sorted(((cosine(qv, json.loads(v["vec"])), v) for v in vs), key=lambda t: -t[0])[
                    :200
                ]
                for i, (_sim, v) in enumerate(scored):
                    rank[v["id"]] = rank.get(v["id"], 0.0) + 1.0 / (RRF_K + i)
                    hit = rows.setdefault(v["id"], {"row": v, "snip": v["text"][:240], "how": set()})
                    hit["how"].add("meaning")
        out: list[dict[str, Any]] = []
        for cid in sorted(rank, key=lambda k: -rank[k])[:limit]:
            hit = rows[cid]
            r = hit["row"]
            loc, cell = extract.refine(r["text"], json.loads(r["locator"]), words)
            out.append(
                {
                    "path": r["path"],
                    "title": r["path"].rsplit("/", 1)[-1],
                    "locator": loc,
                    "cite": extract.cite(r["path"], loc, cell),
                    "snippet": hit["snip"],
                    "score": round(rank[cid], 5),
                    "match": "both" if len(hit["how"]) == 2 else next(iter(hit["how"])),
                }
            )
        return out

    # ------------------------------------------------------------------ status

    def status(self) -> dict[str, Any]:
        with self._lock:
            f = self._db.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(chunks), 0) AS chunks,"
                " COALESCE(SUM(error IS NOT NULL), 0) AS errors FROM files"
            ).fetchone()
            v = self._db.execute(
                "SELECT vec_model, COUNT(*) AS n FROM chunks WHERE vec_model IS NOT NULL GROUP BY vec_model"
            ).fetchall()
            errs = self._db.execute(
                "SELECT path, error FROM files WHERE error IS NOT NULL ORDER BY indexed_at DESC LIMIT 10"
            ).fetchall()
            last = self._meta("last_refresh")
        return {
            "files": f["n"],
            "chunks": f["chunks"],
            "errors": f["errors"],
            "embeddings": {r["vec_model"]: r["n"] for r in v},
            "recent_errors": [dict(r) for r in errs],
            "last_refresh": json.loads(last) if last else None,
            "refreshing": self._busy.locked(),
        }
