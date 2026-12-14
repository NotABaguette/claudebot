"""REST routes for Forge (behind the Desk's bearer gate): the file index, live-editor sessions and raw
file access for the ONLYOFFICE bridge (docs/office/COEDIT.md, docs/MEMORY.md).

  POST /api/v1/index/refresh        {max_files}  incremental re-index (Nextcloud header required)
  GET  /api/v1/index/status
  GET  /api/v1/index/search?q=&path=&limit=      hits with citations
  GET  /api/v1/coedit/sessions                   files open in the live editor
  PUT  /api/v1/coedit/sessions      {path, open, by}
  GET  /api/v1/files/stat?path=
  GET  /api/v1/files/raw?path=                   the bytes, with the ETag
  PUT  /api/v1/files/raw?path=      If-Match: <etag>  (or ?new=1)  the editor's save as a new version
  POST /api/v1/files/op             {op: read | xlsx_edit | write_text, ...}  queued agent edits
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from desk.index import embed
from desk.index.store import FileIndex
from desk.interfaces import DeskError, LibraryNotFound
from desk.pipeline.office import MAX_WRITE_BYTES, Office
from desk.pipeline.sessions import EditSessions

EmbedderFor = Callable[[embed.EmbedSettings], embed.Embedder]
CONFLICT = {"file_changed_since_base", "name_conflict"}


def embedder_from(req: Request, factory: EmbedderFor) -> tuple[embed.Embedder | None, str | None]:
    """The call's embedding model (x-forge-embedding), or none: then keyword only."""
    s = embed.from_header(req.headers.get(embed.HEADER))
    return (factory(s), s.model) if s else (None, None)


def _err(e: Exception) -> JSONResponse:
    if isinstance(e, LibraryNotFound):
        return JSONResponse({"error": str(e), "code": "unknown_file"}, status_code=404)
    if isinstance(e, DeskError):
        code = str(getattr(getattr(e, "reason", None), "code", "error"))
        code = code.split(".")[-1]
        status = 412 if code in CONFLICT else 423 if code == "file_locked" else 400
        return JSONResponse({"error": str(e), "code": code}, status_code=status)
    return JSONResponse({"error": str(e), "code": "invalid_input"}, status_code=400)


async def _json(req: Request) -> dict[str, Any]:
    raw = await req.body()
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("request too large")
    d = json.loads(raw or b"{}")
    if not isinstance(d, dict):
        raise ValueError("the body must be a JSON object")
    return d


def routes(
    index: FileIndex,
    sessions: EditSessions,
    office_for: Callable[[Request | None], Office],
    embedder_for: EmbedderFor = embed.http_embedder,
) -> list[Route]:
    def wrap(fn: Callable[[Request], Any]) -> Callable[[Request], Any]:
        async def handler(req: Request) -> Response:
            try:
                return await fn(req)
            except (DeskError, ValueError) as e:
                return _err(e)

        return handler

    async def refresh(req: Request) -> Response:
        b = await _json(req)
        emb, model = embedder_from(req, embedder_for)
        office = office_for(req)
        return JSONResponse(index.refresh(office, int(b.get("max_files") or 200), emb, model))

    async def status(_: Request) -> Response:
        return JSONResponse(index.status())

    async def search(req: Request) -> Response:
        q = req.query_params
        emb, model = embedder_from(req, embedder_for)
        hits = index.search(q.get("q", ""), q.get("path", "/"), int(q.get("limit", "10")), emb, model)
        return JSONResponse({"query": q.get("q", ""), "hits": hits})

    async def sessions_list(_: Request) -> Response:
        return JSONResponse({"open": sessions.list()})

    async def sessions_set(req: Request) -> Response:
        b = await _json(req)
        path = str(b.get("path") or "")
        if not path.startswith("/") or ".." in path.split("/"):
            raise ValueError("path is a file path from the shared root")
        sessions.set(path, bool(b.get("open")), str(b.get("by") or "editor"))
        return JSONResponse({"open": sessions.list()})

    async def stat(req: Request) -> Response:
        return JSONResponse(office_for(req).stat_view(req.query_params.get("path", "")))

    async def raw(req: Request) -> Response:
        office = office_for(req)
        path = req.query_params.get("path", "")
        if req.method == "GET":
            rel, data = office.download(path)
            st = office.stat_view(rel)
            return Response(
                data,
                media_type="application/octet-stream",
                headers={"etag": f'"{st["etag"]}"', "x-path": rel},
            )
        body = await req.body()
        if len(body) > MAX_WRITE_BYTES:
            raise ValueError("the file is too large")
        new = req.query_params.get("new") == "1"
        out = office.put_bytes(path, body, None if new else req.headers.get("if-match"), create_only=new)
        return JSONResponse(out)

    async def op(req: Request) -> Response:
        b = await _json(req)
        office = office_for(req)
        kind = b.get("op")
        if kind == "read":
            return JSONResponse(
                office.read(
                    str(b["path"]), sheet=b.get("sheet"), cell_range=b.get("cell_range"), max_chars=200_000
                )
            )
        if kind == "xlsx_edit":
            return JSONResponse(
                office.xlsx_edit(str(b["path"]), b.get("edits") or [], b.get("expected_etag"))
            )
        if kind == "write_text":
            return JSONResponse(
                office.write_text(str(b["path"]), str(b.get("content") or ""), b.get("expected_etag"))
            )
        raise ValueError("op is read, xlsx_edit or write_text")

    return [
        Route("/api/v1/index/refresh", wrap(refresh), methods=["POST"]),
        Route("/api/v1/index/status", wrap(status), methods=["GET"]),
        Route("/api/v1/index/search", wrap(search), methods=["GET"]),
        Route("/api/v1/coedit/sessions", wrap(sessions_list), methods=["GET"]),
        Route("/api/v1/coedit/sessions", wrap(sessions_set), methods=["PUT"]),
        Route("/api/v1/files/stat", wrap(stat), methods=["GET"]),
        Route("/api/v1/files/raw", wrap(raw), methods=["GET", "PUT"]),
        Route("/api/v1/files/op", wrap(op), methods=["POST"]),
    ]
