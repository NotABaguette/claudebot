"""The Desk API (generated into office/contracts/openapi.yaml).

People use this API through the Desk app; AI employees use the MCP tools instead. Every route
is under /api/v1, needs an OpenID Connect bearer token (Keycloak) and is scoped by desk
membership: a desk the caller is not a member of answers 404, never 403.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from desk import types as t


@dataclass(frozen=True)
class Param:
    name: str
    where: str  # path | query | header
    description: str
    schema: dict[str, Any]
    required: bool = False


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    op_id: str
    tag: str
    summary: str
    response: str | None  # model name, or None for 204
    body: str | None = None
    status: int = 200
    params: list[Param] = field(default_factory=list)
    media: str = "application/json"  # response media type
    description: str | None = None


def _c(name: str) -> dict[str, Any]:
    """Parameter schema that reuses a contract type, so a query or path parameter obeys exactly the rules
    of the body field it mirrors (one definition, no parser differential)."""
    return {"$ref": f"#/components/schemas/{name}"}


def _s(pattern: str | None = None, **kw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "string", **kw}
    if pattern:
        out["pattern"] = pattern
    return out


DESK = Param("desk_id", "path", "Desk id.", _s(r"^dsk_[0-9A-Za-z][0-9A-Za-z_-]{0,63}$"), True)
FILE = Param("file_id", "path", "Library file id.", _s(r"^fil_[0-9A-Za-z][0-9A-Za-z_-]{0,63}$"), True)
CURSOR = Param("cursor", "query", "Cursor from the previous page.", _c("Cursor"))
LIMIT = Param(
    "limit", "query", "Page size.", {"type": "integer", "minimum": 1, "maximum": 500, "default": 50}
)


def _id(name: str, prefix: str, desc: str) -> Param:
    return Param(name, "path", desc, _s(rf"^{prefix}_[0-9A-Za-z][0-9A-Za-z_-]{{0,63}}$"), True)


ATTACH_AUTH = (
    "Folder attach authorisation: the path is a LibraryPath relative to the calling user's Nextcloud root. "
    "Before attaching, the server canonicalises it and verifies, AS THE CALLING USER (with the user's own "
    "delegated token, never a service or read account), that the user has at least read access to that "
    "folder in Nextcloud. Otherwise it answers 422 with reason folder_access_denied (the same answer for a "
    "folder that does not exist, so existence is not disclosed). Only then are the desk's service accounts "
    "granted access."
)

ROUTES: list[Route] = [
    Route("get", "/health", "getHealth", "service", "Service health", "Health"),
    Route("get", "/me", "getMe", "service", "The signed-in user and their desks", "Me"),
    # desks
    Route(
        "get",
        "/desks",
        "listDesks",
        "desks",
        "Desks the user belongs to (all desks for IT)",
        "DeskPage",
        params=[CURSOR, LIMIT],
    ),
    Route(
        "post",
        "/desks",
        "createDesk",
        "desks",
        "Create a desk (self-service)",
        "Desk",
        body="DeskCreate",
        status=201,
        description=ATTACH_AUTH,
    ),
    Route("get", "/desks/{desk_id}", "getDesk", "desks", "A desk", "Desk", params=[DESK]),
    Route(
        "patch",
        "/desks/{desk_id}",
        "updateDesk",
        "desks",
        "Change name, settings or quotas",
        "Desk",
        body="DeskUpdate",
        params=[DESK],
    ),
    Route(
        "put",
        "/desks/{desk_id}/roles",
        "setDeskRoles",
        "desks",
        "Replace roles (owners only)",
        "Desk",
        body="RolesUpdate",
        params=[DESK],
    ),
    Route(
        "post",
        "/desks/{desk_id}/folders",
        "attachFolder",
        "desks",
        "Attach a folder",
        "DeskFolder",
        body="AttachFolderRequest",
        status=201,
        params=[DESK],
        description=ATTACH_AUTH,
    ),
    Route(
        "delete",
        "/desks/{desk_id}/folders/{folder_id}",
        "detachFolder",
        "desks",
        "Detach a folder (files are untouched)",
        None,
        status=204,
        params=[DESK, _id("folder_id", "fld", "Folder id.")],
    ),
    Route(
        "put",
        "/desks/{desk_id}/thresholds",
        "setThresholds",
        "desks",
        "Replace owner-set thresholds",
        "Desk",
        body="ThresholdsUpdate",
        params=[DESK],
    ),
    # AI staff
    Route(
        "get",
        "/desks/{desk_id}/staff",
        "listStaff",
        "staff",
        "AI employees and their state",
        "AiEmployeePage",
        params=[DESK],
    ),
    Route(
        "post",
        "/desks/{desk_id}/staff/{employee_id}/stop",
        "stopEmployee",
        "staff",
        "Stop an AI employee (blocks its proposals)",
        "AiEmployee",
        body="StopRequest",
        params=[DESK, _id("employee_id", "emp", "Employee id.")],
    ),
    Route(
        "post",
        "/desks/{desk_id}/staff/{employee_id}/resume",
        "resumeEmployee",
        "staff",
        "Resume an AI employee",
        "AiEmployee",
        body="StopRequest",
        params=[DESK, _id("employee_id", "emp", "Employee id.")],
    ),
    # library
    Route(
        "get",
        "/desks/{desk_id}/library",
        "listLibrary",
        "library",
        "List attached folders or a folder",
        "LibraryPage",
        params=[
            DESK,
            Param("folder_id", "query", "Attached folder.", _c("FolderId")),
            Param("path", "query", "Path inside it (LibraryPath); omit for its root.", _c("LibraryPath")),
            CURSOR,
            LIMIT,
        ],
    ),
    Route(
        "get",
        "/desks/{desk_id}/files/{file_id}",
        "getFile",
        "library",
        "File details",
        "FileInfo",
        params=[DESK, FILE],
    ),
    Route(
        "get",
        "/desks/{desk_id}/files/{file_id}/timeline",
        "getFileTimeline",
        "library",
        "Versions, human changes, applied change sets and reverts of a file",
        "TimelinePage",
        params=[DESK, FILE, CURSOR, LIMIT],
    ),
    Route(
        "get",
        "/desks/{desk_id}/human-changes/{human_change_id}",
        "getHumanChange",
        "library",
        "A person's write to a workbook",
        "HumanChange",
        params=[DESK, _id("human_change_id", "hch", "Human change id.")],
    ),
    # workbooks and models
    Route(
        "get",
        "/desks/{desk_id}/workbooks",
        "listWorkbooks",
        "workbooks",
        "Workbooks and their onboarding state",
        "WorkbookStatusPage",
        params=[DESK, CURSOR, LIMIT],
    ),
    Route(
        "post",
        "/desks/{desk_id}/workbooks/{file_id}/onboard",
        "onboardWorkbook",
        "workbooks",
        "Start onboarding (progress arrives on the event stream)",
        "WorkbookStatus",
        status=202,
        params=[DESK, FILE],
    ),
    Route(
        "get",
        "/desks/{desk_id}/workbooks/{file_id}/model",
        "getWorkbookModel",
        "workbooks",
        "The model in force, or a given model version",
        "WorkbookModel",
        params=[
            DESK,
            FILE,
            Param(
                "model_version_id",
                "query",
                "Model version; default the one in force.",
                _s(r"^mv_[0-9A-Za-z][0-9A-Za-z_-]{0,63}$"),
            ),
        ],
    ),
    Route(
        "post",
        "/desks/{desk_id}/workbooks/{file_id}/model/{model_version_id}/review",
        "reviewModel",
        "workbooks",
        "Confirm, reject, waive or edit model items; accept a model version",
        "WorkbookModel",
        body="ModelReviewRequest",
        params=[DESK, FILE, _id("model_version_id", "mv", "Model version id.")],
    ),
    Route(
        "get",
        "/desks/{desk_id}/workbooks/{file_id}/model-diff",
        "getModelDiff",
        "workbooks",
        "Difference between two model versions",
        "ModelDiff",
        params=[
            DESK,
            FILE,
            Param("from", "query", "Older model version.", _c("ModelVersionId"), True),
            Param("to", "query", "Newer model version.", _c("ModelVersionId"), True),
        ],
    ),
    Route(
        "get",
        "/desks/{desk_id}/workbooks/{file_id}/dependents",
        "getDependents",
        "workbooks",
        "Precedents and transitive dependents of a cell, across sheets and workbooks",
        "DependentsResult",
        params=[
            DESK,
            FILE,
            Param("sheet", "query", "Sheet.", _c("SheetName"), True),
            Param("cell", "query", "A1 cell.", _c("CellRef"), True),
        ],
    ),
    Route(
        "put",
        "/desks/{desk_id}/workbooks/{file_id}/autonomy",
        "setAutonomy",
        "workbooks",
        "Set the autonomy level for a task type (owner; promotion needs evidence)",
        "AutonomyEntry",
        body="AutonomyChange",
        params=[DESK, FILE],
    ),
    Route(
        "get",
        "/desks/{desk_id}/shadow-comparisons",
        "listShadowComparisons",
        "workbooks",
        "Shadow comparisons",
        "ShadowComparisonPage",
        params=[DESK, Param("file_id", "query", "Workbook.", _c("FileId")), CURSOR, LIMIT],
    ),
    # change sets
    Route(
        "get",
        "/desks/{desk_id}/change-sets",
        "listChangeSets",
        "changes",
        "Change sets",
        "ChangeSetPage",
        params=[
            DESK,
            Param("state", "query", "Filter by state.", _c("ChangeSetState")),
            Param("file_id", "query", "Filter by file.", _c("FileId")),
            CURSOR,
            LIMIT,
        ],
    ),
    Route(
        "get",
        "/desks/{desk_id}/change-sets/{change_set_id}",
        "getChangeSet",
        "changes",
        "A change set",
        "ChangeSet",
        params=[DESK, _id("change_set_id", "cs", "Change set id.")],
    ),
    Route(
        "get",
        "/desks/{desk_id}/change-sets/{change_set_id}/impact",
        "getImpactReport",
        "changes",
        "Latest impact report of a change set",
        "ImpactReport",
        params=[DESK, _id("change_set_id", "cs", "Change set id.")],
    ),
    Route(
        "get",
        "/desks/{desk_id}/change-sets/{change_set_id}/checks",
        "listCheckResults",
        "changes",
        "Validation step results",
        "CheckResultPage",
        params=[DESK, _id("change_set_id", "cs", "Change set id.")],
    ),
    Route(
        "post",
        "/desks/{desk_id}/change-sets/{change_set_id}/revert",
        "revertChangeSet",
        "changes",
        "Create a revert change set (it is approved like any other)",
        "ChangeSet",
        body="RevertRequest",
        status=201,
        params=[DESK, _id("change_set_id", "cs", "Change set id.")],
    ),
    # decisions
    Route(
        "get",
        "/desks/{desk_id}/decisions",
        "listDecisions",
        "decisions",
        "Decisions; 'waiting for you' with mine=true",
        "DecisionPage",
        params=[
            DESK,
            Param("status", "query", "Decision status.", _s(enum=["open", "decided", "cancelled"])),
            Param("kind", "query", "Decision kind.", _c("DecisionKind")),
            Param("mine", "query", "Only decisions waiting for the caller.", {"type": "boolean"}),
            CURSOR,
            LIMIT,
        ],
    ),
    Route(
        "get",
        "/desks/{desk_id}/decisions/{decision_id}",
        "getDecision",
        "decisions",
        "A decision",
        "Decision",
        params=[DESK, _id("decision_id", "dec", "Decision id.")],
    ),
    Route(
        "post",
        "/desks/{desk_id}/decisions/{decision_id}/actions",
        "actOnDecision",
        "decisions",
        "Approve, reject, partially approve, resolve, delegate or cancel",
        "Decision",
        body="DecisionAction",
        params=[DESK, _id("decision_id", "dec", "Decision id.")],
        description="The server enforces: the approver is neither the maker nor the on-behalf-of person; T3 "
        "needs two approvers and the typed key figure; a partial approval narrows the change set and "
        "re-validates it.",
    ),
    # findings
    Route(
        "get",
        "/desks/{desk_id}/findings",
        "listFindings",
        "findings",
        "Findings",
        "FindingPage",
        params=[
            DESK,
            Param(
                "status",
                "query",
                "Status filter.",
                _s(enum=["open", "resolved", "not_a_problem", "closed_not_reproduced", "waived"]),
            ),
            CURSOR,
            LIMIT,
        ],
    ),
    Route(
        "get",
        "/desks/{desk_id}/findings/{finding_id}",
        "getFinding",
        "findings",
        "A finding",
        "Finding",
        params=[DESK, _id("finding_id", "fnd", "Finding id.")],
    ),
    Route(
        "post",
        "/desks/{desk_id}/findings/{finding_id}/ruling",
        "ruleOnFinding",
        "findings",
        "Rule on a finding",
        "Finding",
        body="FindingRulingRequest",
        params=[DESK, _id("finding_id", "fnd", "Finding id.")],
    ),
    # documents
    Route(
        "get",
        "/desks/{desk_id}/extractions/{extraction_id}",
        "getExtraction",
        "documents",
        "An extraction",
        "Extraction",
        params=[DESK, _id("extraction_id", "ext", "Extraction id.")],
    ),
    Route(
        "get",
        "/desks/{desk_id}/citations/{citation_id}",
        "getCitation",
        "documents",
        "A citation",
        "Citation",
        params=[DESK, _id("citation_id", "cit", "Citation id.")],
    ),
    Route(
        "get",
        "/desks/{desk_id}/citations/{citation_id}/crop",
        "getCitationCrop",
        "documents",
        "Cropped page region of a citation",
        None,
        media="image/png",
        params=[DESK, _id("citation_id", "cit", "Citation id.")],
    ),
    Route(
        "get",
        "/desks/{desk_id}/documents/{sha256}/pages/{page}",
        "getPageImage",
        "documents",
        "A rendered page image",
        None,
        media="image/png",
        params=[
            DESK,
            Param("sha256", "path", "Document hash.", _s(r"^[0-9a-f]{64}$"), True),
            Param("page", "path", "1-based page.", {"type": "integer", "minimum": 1}, True),
            Param("dpi", "query", "Resolution.", {"type": "integer", "enum": [72, 150, 300], "default": 150}),
        ],
    ),
    # events and metrics
    Route(
        "get",
        "/desks/{desk_id}/events",
        "listEvents",
        "events",
        "Events after a sequence number",
        "EventPage",
        params=[
            DESK,
            Param(
                "after_seq",
                "query",
                "Return events with seq greater than this.",
                {"type": "integer", "minimum": 0},
            ),
            LIMIT,
        ],
    ),
    Route(
        "get",
        "/desks/{desk_id}/events/stream",
        "streamEvents",
        "events",
        "Live server-sent events; each SSE 'id' is the event seq and 'data' one Event as JSON",
        "Event",
        media="text/event-stream",
        params=[DESK, Param("Last-Event-ID", "header", "Resume after this seq.", _s(r"^[0-9]{1,19}$"))],
    ),
    Route(
        "get",
        "/desks/{desk_id}/metrics",
        "getDeskMetrics",
        "metrics",
        "Programme metrics",
        "DeskMetrics",
        params=[
            DESK,
            Param("from", "query", "Period start (RFC 3339).", _s(format="date-time")),
            Param("to", "query", "Period end (RFC 3339).", _s(format="date-time")),
        ],
    ),
]


def referenced_models() -> set[str]:
    names = {"ApiError"}
    for r in ROUTES:
        if r.response:
            names.add(r.response)
        if r.body:
            names.add(r.body)
        for p in r.params:
            ref = p.schema.get("$ref")
            if ref:
                names.add(ref.rsplit("/", 1)[1])
    return names


ERRORS = {
    "400": "Malformed request.",
    "401": "Not signed in.",
    "404": "Not found, or not a member of the desk.",
    "409": "Conflict with the current state (e.g. decision already decided, stale version).",
    "422": "Request valid JSON but refused; reasons say why.",
}


def _ref(name: str) -> dict[str, str]:
    return {"$ref": f"#/components/schemas/{name}"}


def build(components: dict[str, Any]) -> dict[str, Any]:
    paths: dict[str, Any] = {}
    for r in ROUTES:
        op: dict[str, Any] = {
            "operationId": r.op_id,
            "tags": [r.tag],
            "summary": r.summary,
        }
        if r.description:
            op["description"] = r.description
        if r.params:
            op["parameters"] = [
                {
                    "name": p.name,
                    "in": p.where,
                    "required": p.required,
                    "description": p.description,
                    "schema": p.schema,
                }
                for p in r.params
            ]
        if r.body:
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": _ref(r.body)}}}
        responses: dict[str, Any] = {}
        if r.status == 204:
            responses["204"] = {"description": "Done."}
        elif r.media == "image/png":
            responses[str(r.status)] = {
                "description": "PNG image.",
                "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}},
            }
        else:
            responses[str(r.status)] = {
                "description": "OK." if r.media == "application/json" else "Event stream.",
                "content": {r.media: {"schema": _ref(r.response)}},
            }
        for code, desc in ERRORS.items():
            if code == "401" and r.path == "/health":
                continue
            responses[code] = {
                "description": desc,
                "content": {"application/json": {"schema": _ref("ApiError")}},
            }
        op["responses"] = responses
        if r.path == "/health":
            op["security"] = []
        paths.setdefault("/api/v1" + r.path, {})[r.method] = op
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Forge Office Desk API",
            "version": t.CONTRACT_VERSION,
            "description": (__doc__ or "").strip(),
        },
        "jsonSchemaDialect": "https://json-schema.org/draft/2020-12/schema",
        "servers": [{"url": "/"}],
        "security": [{"oidc": []}],
        "tags": [{"name": n} for n in dict.fromkeys(r.tag for r in ROUTES)],
        "paths": paths,
        "components": {
            "securitySchemes": {
                "oidc": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "JWT",
                    "description": "OpenID Connect access token from Keycloak.",
                }
            },
            "schemas": components,
        },
    }
