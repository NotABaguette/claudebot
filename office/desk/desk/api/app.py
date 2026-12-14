"""The Desk API process (PLAN: desk-api on :8790): ``/api/v1/health``, ``/api/v1/ledger`` and the Office MCP
server at ``/mcp`` (streamable HTTP).

Who may call: Forge only. Forge connects to ``/mcp`` as a bearer-token connection; the token lives sealed
in Forge's vault and the Desk holds only its SHA-256 (DESK_TOKEN_SHA256_FILE, written by Forge's
"connect Office" step, or DESK_TOKEN_SHA256). Without a configured hash every call is refused.

Per call Forge also sends ``x-forge-nextcloud`` (the Nextcloud account, see desk.nc.credentials) and
``x-forge-actor`` (the run and team, recorded in the ledger). Both are trusted only on an authenticated
request.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from collections.abc import Callable, Mapping
from pathlib import Path

from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from desk.api import v1
from desk.index import embed
from desk.index.store import FileIndex
from desk.integrity.api import routes as integrity_routes
from desk.integrity.service import IntegrityService
from desk.interfaces import DeskError, LibraryClient
from desk.ledger.ledger import Ledger
from desk.mcp.tools import build_server
from desk.nc import credentials
from desk.nc.client import NextcloudClient
from desk.pipeline.office import Office
from desk.pipeline.sessions import EditSessions
from desk.types import Reason, ReasonCode

ACTOR_HEADER = "x-forge-actor"


def _token_hashes(env: Mapping[str, str]) -> list[str]:
    out: list[str] = []
    f = env.get("DESK_TOKEN_SHA256_FILE")
    if f and Path(f).is_file():
        out += [ln.strip().lower() for ln in Path(f).read_text().splitlines() if ln.strip()]
    if env.get("DESK_TOKEN_SHA256"):
        out.append(env["DESK_TOKEN_SHA256"].strip().lower())
    return [h for h in out if len(h) == 64]


class BearerGate:
    """Refuses everything but /api/v1/health without a bearer token whose SHA-256 is configured.
    The hash file is re-read on each request, so Forge can rotate the token without a restart."""

    def __init__(self, app: ASGIApp, env: Mapping[str, str]) -> None:
        self.app, self.env = app, env

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") == "/api/v1/health":
            return await self.app(scope, receive, send)
        hashes = _token_hashes(self.env)
        auth = dict(scope.get("headers") or []).get(b"authorization", b"").decode("latin-1")
        token = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
        got = hashlib.sha256(token.encode()).hexdigest() if token else ""
        if not hashes:
            resp = JSONResponse({"error": "the Desk has no access token configured"}, status_code=503)
        elif not got or not any(hmac.compare_digest(got, h) for h in hashes):
            resp = JSONResponse(
                {"error": "unauthorized"}, status_code=401, headers={"www-authenticate": "Bearer"}
            )
        else:
            return await self.app(scope, receive, send)
        await resp(scope, receive, send)


def create_app(
    env: Mapping[str, str] | None = None,
    *,
    client_factory: Callable[[credentials.NextcloudSettings], LibraryClient] | None = None,
    embedder_factory: v1.EmbedderFor | None = None,
) -> ASGIApp:
    """The ASGI app. ``client_factory`` replaces the Nextcloud client (tests)."""
    e = dict(os.environ if env is None else env)
    ledger = Ledger(e.get("DESK_LEDGER_PATH", "/var/lib/desk/ledger.sqlite"))
    dev_settings = credentials.from_env(e)
    sessions = EditSessions()
    index = FileIndex(
        e.get("DESK_INDEX_PATH", str(Path(ledger.path).parent / "index.sqlite"))
        if ledger.path != ":memory:"
        else ":memory:"
    )
    embedder_for = embedder_factory or embed.http_embedder

    def settings_for(request: Request | None) -> credentials.NextcloudSettings:
        s = None
        if request is not None:
            try:
                s = credentials.from_header(request.headers.get(credentials.HEADER))
            except ValueError as ex:
                raise DeskError(Reason(code=ReasonCode.authentication_failed, message=str(ex))) from None
        s = s or dev_settings
        if s is None:
            raise DeskError(
                Reason(
                    code=ReasonCode.engine_unavailable,
                    message="Nextcloud is not set up: add its URL, user and app password in Forge"
                    " Settings -> Office",
                )
            )
        return s

    def office_for(request: Request | None) -> Office:
        s = settings_for(request)
        actor = (request.headers.get(ACTOR_HEADER) if request is not None else None) or "forge"
        client = client_factory(s) if client_factory else NextcloudClient(s.url, s.user, s.app_password)
        return Office(client, s.root, ledger, actor=actor[:300], sessions=sessions)

    integrity = IntegrityService(
        e.get("DESK_INTEGRITY_DIR", str(Path(ledger.path).parent / "integrity"))
        if ledger.path != ":memory:"
        else ":memory:",
        ledger,
    )

    def search_for(request: Request | None) -> Callable[[str, str, int], dict[str, object]]:
        emb, model = v1.embedder_from(request, embedder_for) if request is not None else (None, None)

        def run(query: str, path: str, limit: int) -> dict[str, object]:
            st = index.status()
            return {
                "hits": index.search(query, path, limit, emb, model),
                "index": {"files": st["files"], "last_refresh": (st["last_refresh"] or {}).get("at")},
            }

        return run

    server = build_server(office_for, integrity=lambda: integrity, search_for=search_for)
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        # Forge reaches the Desk by its compose name; the bearer gate is the access control.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    async def health(_: Request) -> JSONResponse:
        ok, bad = ledger.verify()
        return JSONResponse({"ok": True, "service": "desk-api", "ledger_intact": ok, "ledger_first_bad": bad})

    async def ledger_view(request: Request) -> JSONResponse:
        try:
            limit = int(request.query_params.get("limit", "50"))
        except ValueError:
            limit = 50
        path = request.query_params.get("path") or None
        ok, bad = ledger.verify()
        return JSONResponse(
            {"intact": ok, "first_bad": bad, "entries": ledger.entries(path=path, limit=limit)}
        )

    app.router.routes.append(Route("/api/v1/health", health))
    app.router.routes.append(Route("/api/v1/ledger", ledger_view))
    app.router.routes.extend(integrity_routes(integrity))
    app.router.routes.extend(v1.routes(index, sessions, office_for, embedder_for))
    app.state.index = index
    app.state.sessions = sessions
    app.state.integrity = integrity
    app.state.ledger = ledger
    return BearerGate(app, e)


def main() -> None:
    import uvicorn

    uvicorn.run(
        create_app(),
        host=os.environ.get("DESK_HOST", "0.0.0.0"),
        port=int(os.environ.get("DESK_PORT", "8790")),
        proxy_headers=False,
        server_header=False,
    )
