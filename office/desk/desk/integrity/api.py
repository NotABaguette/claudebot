"""REST routes for the integrity desk under /api/v1/integrity (behind the Desk's bearer gate).

``x-forge-actor`` names the bot or app making the call (recorded in the ledger); ``x-forge-user`` names a
signed-in human and is what the human-only steps require. Forge sets ``x-forge-user`` only for requests a
person made in the app, never for a bot's tool call.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from desk.integrity.case import CaseError
from desk.integrity.expr import ExprError
from desk.integrity.service import IntegrityService, b64

USER_HEADER = "x-forge-user"
ACTOR_HEADER = "x-forge-actor"
MAX_BODY = 40 * 1024 * 1024
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _who(req: Request) -> tuple[str, str | None]:
    human = (req.headers.get(USER_HEADER) or "").strip()[:200] or None
    actor = (req.headers.get(ACTOR_HEADER) or "").strip()[:300] or "forge"
    return (human or actor), human


async def _body(req: Request) -> dict[str, Any]:
    raw = await req.body()
    if len(raw) > MAX_BODY:
        raise CaseError("request too large")
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        raise CaseError("the body must be JSON") from None
    if not isinstance(data, dict):
        raise CaseError("the body must be a JSON object")
    return data


def routes(svc: IntegrityService) -> list[Route]:
    def wrap(fn: Any) -> Any:
        async def handler(req: Request) -> Response:
            try:
                return await fn(req)
            except (CaseError, ExprError) as e:
                return JSONResponse(
                    {"error": str(e)},
                    status_code=409 if "named human" in str(e) or "cannot be approved" in str(e) else 400,
                )
            except ValidationError as e:
                return JSONResponse(
                    {
                        "error": "invalid pack",
                        "details": [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()][:20],
                    },
                    status_code=400,
                )
            except ValueError as e:
                return JSONResponse({"error": str(e)}, status_code=400)

        return handler

    async def packs(req: Request) -> Response:
        if req.method == "POST":
            b = await _body(req)
            actor, human = _who(req)
            p = svc.save_pack(str(b.get("yaml") or json.dumps(b.get("pack") or {})), actor, human)
            return JSONResponse({"id": p.id, "status": p.status, "version": p.version}, status_code=201)
        return JSONResponse(svc.packs())

    async def pack(req: Request) -> Response:
        pid = req.path_params["pid"]
        return JSONResponse(
            {"id": pid, "yaml": svc.pack_yaml(pid), "pack": svc.pack(pid).model_dump(exclude_none=True)}
        )

    async def pack_draft(req: Request) -> Response:
        b = await _body(req)
        actor, _human = _who(req)
        samples = [(str(s["name"]), b64(s["data"])) for s in b.get("samples", [])][:20]
        if not samples:
            raise CaseError("send one or more sample PDFs (samples: [{name, data base64}])")
        p = svc.draft_pack(str(b.get("id") or "draft"), str(b.get("name") or "Drafted pack"), samples, actor)
        return JSONResponse({"id": p.id, "status": p.status, "yaml": svc.pack_yaml(p.id)}, status_code=201)

    async def pack_approve(req: Request) -> Response:
        _actor, human = _who(req)
        p = svc.approve_pack(req.path_params["pid"], human)
        return JSONResponse(
            {"id": p.id, "status": p.status, "approved_by": p.approved_by, "version": p.version}
        )

    async def cases(req: Request) -> Response:
        if req.method == "POST":
            b = await _body(req)
            actor, _h = _who(req)
            return JSONResponse(
                svc.create_case(str(b.get("pack") or ""), str(b.get("title") or "Case"), actor),
                status_code=201,
            )
        return JSONResponse(svc.cases.list())

    async def case(req: Request) -> Response:
        return JSONResponse(svc.case(req.path_params["cid"]))

    async def documents(req: Request) -> Response:
        b = await _body(req)
        actor, _h = _who(req)
        out = svc.add_document(
            req.path_params["cid"],
            str(b.get("name") or ""),
            b64(str(b.get("data") or "")),
            actor,
            b.get("doc_type"),
        )
        return JSONResponse(out, status_code=201)

    async def check(req: Request) -> Response:
        actor, _h = _who(req)
        return JSONResponse(svc.check(req.path_params["cid"], actor))

    async def fields(req: Request) -> Response:
        return JSONResponse(svc.extraction(req.path_params["cid"]))

    async def exception(req: Request) -> Response:
        b = await _body(req)
        _a, human = _who(req)
        return JSONResponse(
            svc.accept(req.path_params["cid"], str(b.get("check") or ""), str(b.get("reason") or ""), human)
        )

    async def resolve(req: Request) -> Response:
        b = await _body(req)
        _a, human = _who(req)
        return JSONResponse(
            svc.resolve(
                req.path_params["cid"],
                str(b.get("document") or ""),
                str(b.get("field") or ""),
                b.get("value"),
                human,
            )
        )

    async def approve(req: Request) -> Response:
        _a, human = _who(req)
        return JSONResponse(svc.approve(req.path_params["cid"], human))

    async def review(req: Request) -> Response:
        return JSONResponse(svc.review_items(req.path_params["cid"]))

    async def report(req: Request) -> Response:
        cid, fmt = req.path_params["cid"], req.path_params["fmt"]
        if fmt == "pdf":
            return Response(svc.report_pdf(cid), media_type="application/pdf")
        if fmt == "xlsx":
            return Response(svc.report_xlsx(cid), media_type=XLSX)
        raise CaseError("report format is pdf or xlsx")

    async def annotated(req: Request) -> Response:
        return Response(
            svc.annotated(req.path_params["cid"], req.query_params.get("name", "")), media_type=XLSX
        )

    p = "/api/v1/integrity"
    return [
        Route(f"{p}/packs", wrap(packs), methods=["GET", "POST"]),
        Route(f"{p}/packs/draft", wrap(pack_draft), methods=["POST"]),
        Route(f"{p}/packs/{{pid}}", wrap(pack), methods=["GET"]),
        Route(f"{p}/packs/{{pid}}/approve", wrap(pack_approve), methods=["POST"]),
        Route(f"{p}/cases", wrap(cases), methods=["GET", "POST"]),
        Route(f"{p}/cases/{{cid}}", wrap(case), methods=["GET"]),
        Route(f"{p}/cases/{{cid}}/documents", wrap(documents), methods=["POST"]),
        Route(f"{p}/cases/{{cid}}/check", wrap(check), methods=["POST"]),
        Route(f"{p}/cases/{{cid}}/fields", wrap(fields), methods=["GET"]),
        Route(f"{p}/cases/{{cid}}/exceptions", wrap(exception), methods=["POST"]),
        Route(f"{p}/cases/{{cid}}/resolve", wrap(resolve), methods=["POST"]),
        Route(f"{p}/cases/{{cid}}/approve", wrap(approve), methods=["POST"]),
        Route(f"{p}/cases/{{cid}}/review", wrap(review), methods=["GET"]),
        Route(f"{p}/cases/{{cid}}/report.{{fmt}}", wrap(report), methods=["GET"]),
        Route(f"{p}/cases/{{cid}}/annotated", wrap(annotated), methods=["GET"]),
    ]
