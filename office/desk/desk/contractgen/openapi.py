"""The Desk API (generated into office/contracts/openapi.yaml).

People use this API through the Desk app (the Office area of Forge's web app, which reaches it
as /office/api/v1/...); AI employees use the MCP tools instead and have no route here. Every route
is under /api/v1 and needs a signed-in person: in the one-package edition the session cookie
__Host-office_session set by POST /auth/login, in the enterprise edition an OpenID Connect bearer
token (Keycloak). Every write also needs the x-forge-csrf header and a same-origin Origin. Routes
are scoped by desk membership: a desk the caller is not a member of answers 404, never 403; the
/admin routes answer 404 to anyone but an instance admin. Routes marked not_in_this_edition answer
501 with that reason in the one-package edition.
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
    body_media: str = "application/json"  # request body media type
    public: bool = False  # no session needed (sign-in)
    extra_errors: dict[str, str] = field(default_factory=dict)
    set_cookie: bool = False  # answer sets or clears the session cookie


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

NOT_IN_THIS_EDITION = {
    "501": "Not in this edition: the one-package edition answers with reason not_in_this_edition."
}
SESSION_COOKIE = "__Host-office_session"
ADMIN = "Instance admins only; anyone else gets 404."
SHEET_INDEX = Param(
    "index", "path", "0-based sheet index (ViewerSheet.index).", {"type": "integer", "minimum": 0}, True
)
VERSION_Q = Param("version", "query", "File version; default the current one.", _c("FileVersionId"))
CHANGE_SET_Q = Param(
    "change_set_id",
    "query",
    "Show this change set's proposed file over the base version (values after, before and change marks).",
    _c("ChangeSetId"),
)

ROUTES: list[Route] = [
    Route("get", "/health", "getHealth", "service", "Service health", "Health"),
    Route("get", "/me", "getMe", "service", "The signed-in user and their desks", "Me"),
    # sign-in (1.1.0)
    Route(
        "post",
        "/auth/login",
        "login",
        "auth",
        "Sign in with user name and password",
        "LoginResult",
        body="LoginRequest",
        public=True,
        set_cookie=True,
        extra_errors={"429": "Too many failed sign-ins from this address; wait (reason rate_limited)."},
        description="Sets the session cookie "
        + SESSION_COOKIE
        + " (HttpOnly, Secure, SameSite=Strict, Path=/). "
        "The session secret is only in that cookie, never in a body. An unknown user, a wrong password and a "
        "disabled account all answer 401 with reason authentication_failed.",
    ),
    Route(
        "post",
        "/auth/logout",
        "logout",
        "auth",
        "Sign out (ends this session and clears the cookie)",
        None,
        status=204,
        set_cookie=True,
    ),
    Route(
        "post",
        "/auth/password",
        "changePassword",
        "auth",
        "Change one's own password (ends every other session)",
        None,
        body="PasswordChange",
        status=204,
        description="Local accounts only; refused with password_policy for a password under 12 characters "
        "and authentication_failed for a wrong current password. With an external identity backend it "
        "answers 501 with reason not_in_this_edition.",
        extra_errors=NOT_IN_THIS_EDITION,
    ),
    Route(
        "get", "/auth/sessions", "listSessions", "auth", "The caller's sign-in sessions", "AuthSessionPage"
    ),
    Route(
        "delete",
        "/auth/sessions/{session_id}",
        "revokeSession",
        "auth",
        "End one of the caller's sessions",
        None,
        status=204,
        params=[Param("session_id", "path", "Session handle.", _c("SessionId"), True)],
    ),
    Route(
        "get",
        "/directory",
        "searchDirectory",
        "auth",
        "Find people and groups (for role and approver pickers)",
        "DirectoryPage",
        params=[
            Param("q", "query", "Words in a name, user name or e-mail.", _c("SearchText"), True),
            Param("kind", "query", "Only users or only groups.", _c("PrincipalKind")),
            Param(
                "limit", "query", "Results.", {"type": "integer", "minimum": 1, "maximum": 50, "default": 20}
            ),
        ],
    ),
    # admin (1.1.0)
    Route(
        "get",
        "/admin/users",
        "listUsers",
        "admin",
        "Accounts",
        "UserPage",
        params=[
            Param("q", "query", "Words in a name, user name or e-mail.", _c("SearchText")),
            Param(
                "disabled",
                "query",
                "Only disabled (true) or only enabled (false) accounts.",
                {"type": "boolean"},
            ),
            CURSOR,
            LIMIT,
        ],
        description=ADMIN,
    ),
    Route(
        "post",
        "/admin/users",
        "createUser",
        "admin",
        "Create an account",
        "User",
        body="UserCreate",
        status=201,
        description=ADMIN + " The server assigns the internal subject id (usr_...), which never changes.",
    ),
    Route(
        "patch",
        "/admin/users/{sub}",
        "updateUser",
        "admin",
        "Change, disable or reset the password of an account",
        "User",
        body="UserUpdate",
        params=[Param("sub", "path", "Internal subject id.", _c("UserId"), True)],
        description=ADMIN + " Disabling or a password reset ends every session of the user at once.",
    ),
    Route(
        "get",
        "/admin/groups",
        "listGroups",
        "admin",
        "Groups",
        "GroupPage",
        params=[Param("q", "query", "Words in the name.", _c("SearchText")), CURSOR, LIMIT],
        description=ADMIN,
    ),
    Route(
        "post",
        "/admin/groups",
        "createGroup",
        "admin",
        "Create a group",
        "Group",
        body="GroupCreate",
        status=201,
        description=ADMIN,
    ),
    Route(
        "put",
        "/admin/groups/{group_id}/members",
        "setGroupMembers",
        "admin",
        "Replace a group's members",
        "Group",
        body="GroupMembersUpdate",
        params=[Param("group_id", "path", "Group id.", _c("GroupId"), True)],
        description=ADMIN,
    ),
    Route(
        "get",
        "/admin/health",
        "getAdminHealth",
        "admin",
        "Version, queue, dead jobs, last backup, audit verification, disk",
        "AdminHealth",
        description=ADMIN,
    ),
    Route(
        "get",
        "/admin/busy",
        "getBusy",
        "admin",
        "Whether a job is running or a change set is applying (the updater waits for idle)",
        "BusyStatus",
        description=ADMIN,
    ),
    Route(
        "post",
        "/admin/maintenance",
        "setMaintenance",
        "admin",
        "Set or clear the maintenance flag (stops job claims)",
        "BusyStatus",
        body="MaintenanceRequest",
        description=ADMIN,
    ),
    Route(
        "get",
        "/admin/errors",
        "listClientErrors",
        "admin",
        "Errors seen by the web app",
        "ClientErrorPage",
        params=[CURSOR, LIMIT],
        description=ADMIN,
    ),
    Route(
        "get",
        "/admin/usage",
        "listUsage",
        "admin",
        "Usage table: route, person, desk, duration, status (never a payload)",
        "UsagePage",
        params=[
            Param("from", "query", "Period start (RFC 3339).", _s(format="date-time")),
            Param("to", "query", "Period end (RFC 3339).", _s(format="date-time")),
            Param("user_id", "query", "One person.", _c("UserId")),
            Param("desk_id", "query", "One desk.", _c("DeskId")),
            CURSOR,
            LIMIT,
        ],
        description=ADMIN,
    ),
    Route(
        "get",
        "/admin/feedback",
        "listFeedback",
        "admin",
        "Feedback items",
        "FeedbackPage",
        params=[
            Param("status", "query", "Status filter.", _c("FeedbackStatus")),
            Param("kind", "query", "Kind filter.", _c("FeedbackKind")),
            CURSOR,
            LIMIT,
        ],
        description=ADMIN,
    ),
    Route(
        "patch",
        "/admin/feedback/{feedback_id}",
        "updateFeedback",
        "admin",
        "Set a feedback item's status (planned, fixed in a named version, declined)",
        "Feedback",
        body="FeedbackUpdate",
        params=[Param("feedback_id", "path", "Feedback id.", _c("FeedbackId"), True)],
        description=ADMIN,
    ),
    Route(
        "get",
        "/admin/feedback/export",
        "exportFeedback",
        "admin",
        "Export feedback and client errors (to carry off an air-gapped server)",
        "FeedbackExport",
        description=ADMIN + " Screenshots by hash only; no password, cookie or workbook value.",
    ),
    # feedback (1.1.0)
    Route(
        "post",
        "/feedback",
        "createFeedback",
        "feedback",
        "Send feedback from any Office screen",
        "Feedback",
        body="FeedbackCreate",
        status=201,
        extra_errors={"413": "Screenshot too large."},
    ),
    Route(
        "post",
        "/client-errors",
        "reportClientError",
        "feedback",
        "Record an error seen by the web app (repeats are counted)",
        None,
        body="ClientErrorReport",
        status=204,
    ),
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
    Route(
        "post",
        "/desks/{desk_id}/team",
        "provisionTeam",
        "staff",
        "Add the desk's AI team in Forge (owner; idempotent, progress on the event stream)",
        "TeamStatus",
        body="TeamProvisionRequest",
        status=202,
        params=[DESK],
    ),
    Route(
        "post",
        "/desks/{desk_id}/requests",
        "createRequest",
        "staff",
        "Ask the desk: a person's request becomes a work item for the AI team",
        "WorkItem",
        body="DeskRequest",
        status=201,
        params=[DESK],
        description="The server records the asking person from the session (WorkItem.requested_by); that "
        "person is barred from approving change sets that cite the item.",
    ),
    Route(
        "get",
        "/desks/{desk_id}/work-items",
        "listWorkItems",
        "staff",
        "Work items of the desk",
        "WorkItemPage",
        params=[
            DESK,
            Param(
                "status",
                "query",
                "Status filter.",
                _s(enum=["queued", "claimed", "done", "skipped", "needs_person"]),
            ),
            Param("kind", "query", "Kind filter.", _c("WorkItemKind")),
            CURSOR,
            LIMIT,
        ],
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
    Route(
        "post",
        "/desks/{desk_id}/library/upload",
        "uploadFile",
        "library",
        "Upload a file or a new version of one (a person's upload; bots have no such route)",
        "LibraryUploadResult",
        body_media="application/octet-stream",
        status=201,
        params=[
            DESK,
            Param("folder_id", "query", "Attached folder.", _c("FolderId"), True),
            Param(
                "path",
                "query",
                "Path of the file inside the folder, ending in its name.",
                _c("LibraryPath"),
                True,
            ),
            Param(
                "If-Match",
                "header",
                "ETag the person last saw; a file changed since then is refused with 412 instead of "
                "overwritten. Omit for a new file.",
                _s(r'^"[0-9A-Za-z_.:-]{1,128}"$'),
            ),
        ],
        extra_errors={
            "412": "The file changed since the If-Match ETag (reason file_changed_since_base); "
            "nothing written.",
            "413": "Upload too large (reason file_too_large).",
            "423": "The file is locked or open in an editor (reason file_locked or file_open_in_editor).",
        },
        description="The body is the file's bytes. The server resolves the path inside the attached folder "
        "(path_outside_folder otherwise), writes a new version with the person as author, and never writes "
        "to a folder attached read-only. An upload over an onboarded workbook is recorded as a person's "
        "change.",
    ),
    Route(
        "post",
        "/desks/{desk_id}/library/folders",
        "createFolder",
        "library",
        "Create a folder",
        "LibraryEntry",
        body="FolderCreateRequest",
        status=201,
        params=[DESK],
    ),
    Route(
        "get",
        "/desks/{desk_id}/files/{file_id}/content",
        "getFileContent",
        "library",
        "Download a file (current or a given version)",
        None,
        media="application/octet-stream",
        params=[DESK, FILE, VERSION_Q],
    ),
    Route(
        "get",
        "/desks/{desk_id}/files/{file_id}/versions",
        "listFileVersions",
        "library",
        "Versions of a file, newest first",
        "FileVersionPage",
        params=[DESK, FILE, CURSOR, LIMIT],
    ),
    # viewer (1.1.0)
    Route(
        "get",
        "/desks/{desk_id}/files/{file_id}/sheets",
        "listSheets",
        "viewer",
        "Sheets of a workbook version, for the viewer",
        "SheetList",
        params=[DESK, FILE, VERSION_Q, CHANGE_SET_Q],
    ),
    Route(
        "get",
        "/desks/{desk_id}/files/{file_id}/sheets/{index}/cells",
        "getCells",
        "viewer",
        "A window of cells (at most 5,000) of one sheet, optionally with a change set drawn over it",
        "CellWindow",
        params=[
            DESK,
            FILE,
            SHEET_INDEX,
            Param("range", "query", "A1 range of the window.", _c("RangeRef"), True),
            VERSION_Q,
            CHANGE_SET_Q,
        ],
        description="A range of more than 5,000 cells is refused with 422 and reason range_too_large.",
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
        extra_errors=NOT_IN_THIS_EDITION,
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
        extra_errors=NOT_IN_THIS_EDITION,
    ),
    Route(
        "get",
        "/desks/{desk_id}/citations/{citation_id}",
        "getCitation",
        "documents",
        "A citation",
        "Citation",
        params=[DESK, _id("citation_id", "cit", "Citation id.")],
        extra_errors=NOT_IN_THIS_EDITION,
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
        extra_errors=NOT_IN_THIS_EDITION,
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
        extra_errors=NOT_IN_THIS_EDITION,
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
        "/desks/{desk_id}/audit/verify",
        "verifyAudit",
        "events",
        "Verify the audit chain over the stretch holding this desk's entries",
        "AuditVerification",
        params=[DESK],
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
        extra_errors=NOT_IN_THIS_EDITION,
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
        elif r.body_media != "application/json":
            op["requestBody"] = {
                "required": True,
                "content": {r.body_media: {"schema": {"type": "string", "contentMediaType": r.body_media}}},
            }
        responses: dict[str, Any] = {}
        if r.status == 204:
            responses["204"] = {"description": "Done."}
        elif r.media == "image/png":
            responses[str(r.status)] = {
                "description": "PNG image.",
                "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}},
            }
        elif r.media == "application/octet-stream":
            responses[str(r.status)] = {
                "description": "The file's bytes (Content-Disposition names the file; ETag is the "
                "version's).",
                "content": {r.media: {"schema": {"type": "string", "format": "binary"}}},
            }
        else:
            responses[str(r.status)] = {
                "description": "OK." if r.media == "application/json" else "Event stream.",
                "content": {r.media: {"schema": _ref(r.response)}},
            }
        if r.set_cookie:
            responses[str(r.status)]["headers"] = {
                "Set-Cookie": {
                    "description": "Sets (sign-in) or clears (sign-out) the session cookie "
                    + SESSION_COOKIE
                    + ".",
                    "schema": {"type": "string"},
                }
            }
        for code, desc in {**ERRORS, **r.extra_errors}.items():
            if code == "401" and r.path == "/health":
                continue
            responses[code] = {
                "description": desc,
                "content": {"application/json": {"schema": _ref("ApiError")}},
            }
        op["responses"] = responses
        if r.path == "/health" or r.public:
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
        "security": [{"office_session": []}, {"oidc": []}],
        "tags": [{"name": n} for n in dict.fromkeys(r.tag for r in ROUTES)],
        "paths": paths,
        "components": {
            "securitySchemes": {
                "office_session": {
                    "type": "apiKey",
                    "in": "cookie",
                    "name": SESSION_COOKIE,
                    "description": "One-package edition: the session cookie set by POST /auth/login "
                    "(HttpOnly, Secure, SameSite=Strict). Writes also need the x-forge-csrf header and a "
                    "same-origin Origin.",
                },
                "oidc": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "JWT",
                    "description": "OpenID Connect access token from Keycloak.",
                },
            },
            "schemas": components,
        },
    }
