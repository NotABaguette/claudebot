"""P00 acceptance: schemas, examples, pydantic round trip, OpenAPI and the MCP no-write rule."""

from __future__ import annotations

import json
import re
import typing
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import BaseModel, TypeAdapter, ValidationError

from desk import types as t
from desk.contractgen import CONTRACTS_DIR, SCHEMA_FILES, drift, named_type
from desk.contractgen.mcp import TOOLS

EXAMPLES = CONTRACTS_DIR / "examples"
FORMATS = FormatChecker()


def load_schema(file_name: str) -> dict[str, Any]:
    return json.loads((CONTRACTS_DIR / file_name).read_text(encoding="utf-8"))


def validator_for(file_name: str, type_name: str) -> Draft202012Validator:
    schema = dict(load_schema(file_name))
    assert type_name in schema["x-named-types"], f"{type_name} is not a named type of {file_name}"
    schema["$ref"] = f"#/$defs/{type_name}"
    return Draft202012Validator(schema, format_checker=FORMATS)


def example_cases(validity: str) -> list[tuple[str, str, Path]]:
    cases = []
    for file_name in SCHEMA_FILES:
        stem = file_name.removesuffix(".schema.json")
        for path in sorted((EXAMPLES / stem / validity).glob("*.json")):
            cases.append((file_name, path.name.split(".")[0], path))
    return cases


def _id(case: tuple[str, str, Path]) -> str:
    return f"{case[2].parent.parent.name}/{case[2].name}"


VALID = example_cases("valid")
INVALID = example_cases("invalid")


# ------------------------------------------------------------------ generated files


def test_generated_contracts_are_in_sync_with_types() -> None:
    assert drift() == [], "run: uv run python -m desk.contractgen"


@pytest.mark.parametrize("file_name", list(SCHEMA_FILES))
def test_schema_is_valid_against_meta_schema(file_name: str) -> None:
    schema = load_schema(file_name)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    Draft202012Validator.check_schema(schema)
    for name in schema["x-named-types"]:
        assert name in schema["$defs"]


@pytest.mark.parametrize("file_name", list(SCHEMA_FILES))
def test_schema_has_valid_and_invalid_examples(file_name: str) -> None:
    stem = file_name.removesuffix(".schema.json")
    assert list((EXAMPLES / stem / "valid").glob("*.json")), f"no valid example for {file_name}"
    assert list((EXAMPLES / stem / "invalid").glob("*.json")), f"no invalid example for {file_name}"


def test_every_named_root_has_a_valid_example() -> None:
    covered = {(f, n) for f, n, _ in VALID}
    missing = [f"{f}:{root}" for f, (root, _) in SCHEMA_FILES.items() if (f, root) not in covered]
    assert not missing


# ------------------------------------------------------------------ examples


@pytest.mark.parametrize("case", VALID, ids=_id)
def test_valid_example_validates(case: tuple[str, str, Path]) -> None:
    file_name, type_name, path = case
    data = json.loads(path.read_text(encoding="utf-8"))
    errors = sorted(validator_for(file_name, type_name).iter_errors(data), key=str)
    assert not errors, "\n".join(f"{list(e.absolute_path)}: {e.message}" for e in errors[:5])


# Rules JSON Schema cannot state the same way everywhere. pydantic (the server's validator) enforces them,
# and the contracts README says every other consumer must too.
#  * Unicode NFC: there is no JSON Schema keyword (the schema says x-unicode-normalization: NFC instead).
#  * A trailing newline: Python's re '$' also matches before a final newline, so Python jsonschema accepts
#    what ECMAScript and pydantic's Rust regex reject.
#  * Cross-field rules written as pydantic validators (1.1.0): fixed_in_version exactly when fixed; a failed
#    audit verification carries a reason.
PYDANTIC_ONLY = {
    "Op.add_file_name_not_nfc.json",
    "LibraryListRequest.newline_in_path.json",
    "Feedback.fixed_without_version.json",
    "AuditVerification.failed_without_reason.json",
}


@pytest.mark.parametrize("case", INVALID, ids=_id)
def test_invalid_example_is_rejected_by_schema_and_pydantic(case: tuple[str, str, Path]) -> None:
    file_name, type_name, path = case
    data = json.loads(path.read_text(encoding="utf-8"))
    if path.name in PYDANTIC_ONLY:
        with pytest.raises(ValidationError):
            TypeAdapter(named_type(type_name)).validate_python(data)
        return
    assert list(validator_for(file_name, type_name).iter_errors(data)), (
        "JSON Schema accepted an invalid example"
    )
    with pytest.raises(ValidationError):
        TypeAdapter(named_type(type_name)).validate_python(data)


@pytest.mark.parametrize("case", VALID, ids=_id)
def test_pydantic_round_trips_valid_example(case: tuple[str, str, Path]) -> None:
    file_name, type_name, path = case
    data = json.loads(path.read_text(encoding="utf-8"))
    adapter = TypeAdapter(named_type(type_name))
    obj = adapter.validate_python(data)
    dumped = adapter.dump_python(obj, mode="json", exclude_unset=True)
    assert dumped == data
    # through JSON text as well, and the full dump (with defaults) must still satisfy the schema
    assert (
        adapter.dump_python(adapter.validate_json(json.dumps(data)), mode="json", exclude_unset=True) == data
    )
    full = adapter.dump_python(obj, mode="json")
    assert not list(validator_for(file_name, type_name).iter_errors(full))


# ------------------------------------------------------------------ documentation


def _contract_models() -> list[type[BaseModel]]:
    return [
        v
        for v in vars(t).values()
        if isinstance(v, type)
        and issubclass(v, t.Contract)
        and v is not t.Contract
        and not v.__name__.startswith("_")
    ]


def test_every_model_and_field_is_documented() -> None:
    undocumented = []
    for model in _contract_models():
        if not (model.__dict__.get("__doc__") or "").strip():
            undocumented.append(model.__name__)
        for name, field in model.model_fields.items():
            if not (field.description or "").strip():
                undocumented.append(f"{model.__name__}.{name}")
    assert not undocumented, undocumented


def _walk_properties(node: Any, path: str, out: list[str]) -> None:
    if isinstance(node, dict):
        for key, prop in (node.get("properties") or {}).items():
            if isinstance(prop, dict) and not prop.get("description"):
                out.append(f"{path}.{key}")
        for k, v in node.items():
            _walk_properties(v, f"{path}/{k}", out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _walk_properties(v, f"{path}[{i}]", out)


@pytest.mark.parametrize("file_name", list(SCHEMA_FILES))
def test_every_schema_property_and_def_has_a_description(file_name: str) -> None:
    schema = load_schema(file_name)
    missing: list[str] = []
    _walk_properties(schema, file_name, missing)
    missing += [f"{file_name}#/$defs/{n}" for n, d in schema["$defs"].items() if not d.get("description")]
    assert not missing, missing


def test_top_level_documents_carry_schema_version() -> None:
    for name in [
        "WorkbookModel",
        "ImpactReport",
        "ModelDiff",
        "ChangeSet",
        "Citation",
        "Extraction",
        "Desk",
        "Finding",
        "Decision",
        "Event",
        "EvalExample",
        "ShadowComparison",
        "CheckResult",
        "HumanChange",
        "WorkItem",
        "DeskMetrics",
    ]:
        assert "schema_version" in named_type(name).model_fields, name


# ------------------------------------------------------------------ OpenAPI


def test_openapi_document_is_valid() -> None:
    from openapi_spec_validator import validate

    spec = yaml.safe_load((CONTRACTS_DIR / "openapi.yaml").read_text(encoding="utf-8"))
    validate(spec)
    assert spec["openapi"].startswith("3.1")
    assert spec["info"]["version"] == t.CONTRACT_VERSION
    op_ids = [op["operationId"] for item in spec["paths"].values() for op in item.values()]
    assert len(op_ids) == len(set(op_ids))
    assert all(p.startswith("/api/v1/") for p in spec["paths"])


# 1.1.0: the one write a person makes to the library outside an approved change set (R4.5). It needs a
# signed-in person (cookie session or OIDC), bots have no route to it (MCP tools carry no write), and stale
# ETags are refused with 412 instead of overwriting.
PERSON_WRITE_PATHS = {"/api/v1/desks/{desk_id}/library/upload"}


def test_openapi_has_no_bot_write_path_and_no_canary_leak() -> None:
    text = (CONTRACTS_DIR / "openapi.yaml").read_text(encoding="utf-8")
    spec = yaml.safe_load(text)
    for path in spec["paths"]:
        if path in PERSON_WRITE_PATHS:
            continue
        assert not re.search(r"/(upload|write|apply|preview|propose)\b", path), path
    for path in PERSON_WRITE_PATHS:
        op = spec["paths"][path]["post"]
        assert "security" not in op, "a person's upload is never public"
        assert "412" in op["responses"] and "If-Match" in {p["name"] for p in op["parameters"]}
        assert path.removeprefix("/api/v1") not in json.dumps(load_tools())
    assert "canary" not in json.dumps(spec["components"]["schemas"]["Decision"])
    assert "canary" not in json.dumps(spec["components"]["schemas"]["ChangeSet"])


# ------------------------------------------------------------------ MCP tools

PLAN_TOOLS = [
    "library_search",
    "library_list",
    "file_info",
    "checkout",
    "workbook_model",
    "get_extraction",
    "xlsx_inspect",
    "preview_change_set",
    "propose_change_set",
    "change_set_status",
    "next_items",
    "complete_item",
    "open_finding",
    "ask_human",
    "desk_metrics",
]
FORBIDDEN = re.compile(
    r"(write|delete|remove|upload|share|save|put|patch|move|rename|apply|approve|overwrite|lock|restore|tag|create_file)"
)


def load_tools() -> list[dict[str, Any]]:
    return json.loads((CONTRACTS_DIR / "mcp_tools.json").read_text(encoding="utf-8"))["tools"]


def test_mcp_tool_list_is_exactly_the_plan() -> None:
    assert [tool["name"] for tool in load_tools()] == PLAN_TOOLS


def test_mcp_tools_have_no_write() -> None:
    for tool in load_tools():
        assert not FORBIDDEN.search(tool["name"]), tool["name"]
        assert tool["annotations"]["destructiveHint"] is False, tool["name"]
        assert tool["annotations"]["openWorldHint"] is False, tool["name"]
        assert tool["x-desk"]["library_access"] in {"none", "read"}, tool["name"]
        assert tool["x-desk"]["effect"] in {"read", "record"}, tool["name"]
        if tool["x-desk"]["effect"] == "read":
            assert tool["annotations"]["readOnlyHint"] is True, tool["name"]


def test_mcp_inputs_cannot_carry_service_only_or_approval_shapes() -> None:
    for tool in load_tools():
        text = json.dumps(tool["inputSchema"])
        for shape in [
            "RestoreFileOp",
            "restore_file",
            "DecisionAction",
            "Approval",
            "AppliedFile",
            "WriteCellOp",
        ]:
            assert shape not in text, f"{tool['name']} input mentions {shape}"


@pytest.mark.parametrize("tool", TOOLS, ids=lambda tool: tool.name)
def test_mcp_tool_schemas_are_valid_objects(tool: Any) -> None:
    by_name = {x["name"]: x for x in load_tools()}
    entry = by_name[tool.name]
    for key in ["inputSchema", "outputSchema"]:
        Draft202012Validator.check_schema(entry[key])
        assert entry[key]["type"] == "object"
        assert entry[key].get("additionalProperties") is False


def test_mcp_propose_accepts_the_example_draft_and_refuses_a_restore() -> None:
    entry = {x["name"]: x for x in load_tools()}["propose_change_set"]
    v = Draft202012Validator(entry["inputSchema"], format_checker=FORMATS)
    draft = json.loads(
        (EXAMPLES / "change_set/valid/ChangeSetDraft.append_invoice_line.json").read_text("utf-8")
    )
    assert not list(v.iter_errors(draft))
    restore = json.loads((EXAMPLES / "ops/valid/ChangeOp.restore_file.json").read_text("utf-8"))
    assert list(v.iter_errors({**draft, "ops": [restore]}))


# ------------------------------------------------------------------ fixture manifests (T0, T1)

FIXTURE_KEYS = {
    "expected_model": "WorkbookModel",
    "expected_models": "WorkbookModel",
    "expected_rules": "Rule",
    "expected_model_diff": "ModelDiff",
    "expected_impact_report": "ImpactReport",
}


def _find_keys(node: Any, found: list[tuple[str, Any]]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k in FIXTURE_KEYS:
                found.append((k, v))
            _find_keys(v, found)
    elif isinstance(node, list):
        for v in node:
            _find_keys(v, found)


@pytest.mark.parametrize("fixture", ["purchases", "structure"])
def test_fixture_manifest_shapes_follow_contracts(fixture: str) -> None:
    manifest = CONTRACTS_DIR.parent / "fixtures" / fixture / "manifest.json"
    if not manifest.exists():
        pytest.skip(f"{manifest} not present yet (package T0/T1)")
    found: list[tuple[str, Any]] = []
    _find_keys(json.loads(manifest.read_text(encoding="utf-8")), found)
    for key, value in found:
        adapter = TypeAdapter(named_type(FIXTURE_KEYS[key]))
        items = (
            value
            if isinstance(value, list)
            else list(value.values())
            if key == "expected_models"
            else [value]
        )
        for item in items:
            adapter.validate_python(item)


# ------------------------------------------------------------------ contract 1.1.0 (P01)

SPEC = yaml.safe_load((CONTRACTS_DIR / "openapi.yaml").read_text(encoding="utf-8"))
COMPONENTS = SPEC["components"]["schemas"]

R45_ROUTES = {
    ("post", "/auth/login"),
    ("post", "/auth/logout"),
    ("post", "/auth/password"),
    ("get", "/auth/sessions"),
    ("delete", "/auth/sessions/{session_id}"),
    ("get", "/me"),
    ("get", "/directory"),
    ("get", "/admin/users"),
    ("post", "/admin/users"),
    ("patch", "/admin/users/{sub}"),
    ("get", "/admin/groups"),
    ("post", "/admin/groups"),
    ("put", "/admin/groups/{group_id}/members"),
    ("get", "/admin/health"),
    ("get", "/admin/busy"),
    ("post", "/admin/maintenance"),
    ("get", "/admin/errors"),
    ("get", "/admin/usage"),
    ("get", "/admin/feedback"),
    ("patch", "/admin/feedback/{feedback_id}"),
    ("get", "/admin/feedback/export"),
    ("post", "/feedback"),
    ("post", "/client-errors"),
    ("post", "/desks/{desk_id}/library/upload"),
    ("post", "/desks/{desk_id}/library/folders"),
    ("get", "/desks/{desk_id}/files/{file_id}/content"),
    ("get", "/desks/{desk_id}/files/{file_id}/versions"),
    ("get", "/desks/{desk_id}/files/{file_id}/sheets"),
    ("get", "/desks/{desk_id}/files/{file_id}/sheets/{index}/cells"),
    ("post", "/desks/{desk_id}/team"),
    ("post", "/desks/{desk_id}/requests"),
    ("get", "/desks/{desk_id}/work-items"),
    ("get", "/desks/{desk_id}/audit/verify"),
}
NOT_IN_THIS_EDITION_OPS = {
    "listShadowComparisons",
    "getExtraction",
    "getCitation",
    "getCitationCrop",
    "getPageImage",
    "getDeskMetrics",
}


def _ops() -> dict[str, tuple[str, str, dict[str, Any]]]:
    return {
        op["operationId"]: (method, path.removeprefix("/api/v1"), op)
        for path, item in SPEC["paths"].items()
        for method, op in item.items()
    }


def test_contract_version_is_1_1_0_everywhere() -> None:
    assert t.CONTRACT_VERSION == "1.1.0"
    assert SPEC["info"]["version"] == "1.1.0"
    for file_name in SCHEMA_FILES:
        assert load_schema(file_name)["x-contract-version"] == "1.1.0", file_name
    assert json.loads((CONTRACTS_DIR / "mcp_tools.json").read_text("utf-8"))["x-contract-version"] == "1.1.0"
    accepted = (CONTRACTS_DIR / "CHANGES.md").read_text("utf-8").split("## Accepted", 1)[1]
    assert "### 1.1.0" in accepted


def test_every_r45_route_is_in_the_api() -> None:
    have = {(m, p) for m, p, _ in _ops().values()}
    assert not R45_ROUTES - have, sorted(R45_ROUTES - have)


def test_not_in_this_edition_routes_and_tools_say_so() -> None:
    assert t.ReasonCode.not_in_this_edition.value == "not_in_this_edition"
    ops = _ops()
    for op_id in NOT_IN_THIS_EDITION_OPS:
        assert "501" in ops[op_id][2]["responses"], op_id
    tools = {x["name"]: x for x in load_tools()}
    for name in ("get_extraction", "desk_metrics"):
        assert "not_in_this_edition" in tools[name]["description"], name


def test_new_id_prefixes() -> None:
    for alias, prefix in [("UserId", "usr"), ("GroupId", "grp"), ("FeedbackId", "fbk"), ("SessionId", "ses")]:
        adapter = TypeAdapter(named_type(alias))
        adapter.validate_python(f"{prefix}_01JF3K8Q2N")
        with pytest.raises(ValidationError):
            adapter.validate_python("01JF3K8Q2N")
        assert COMPONENTS[alias]["pattern"].startswith(f"^{prefix}_")


def test_new_event_types_and_subjects() -> None:
    values = {e.value for e in t.EventType}
    assert {"feedback.created", "system.updated", "system.migrated"} <= values
    kinds = set(typing.get_args(t.SubjectRef.model_fields["kind"].annotation))
    assert {"feedback", "system"} <= kinds


def _reachable(schema: Any, seen: set[str]) -> set[str]:
    """Component names reachable from a schema."""
    if isinstance(schema, dict):
        ref = schema.get("$ref")
        if isinstance(ref, str):
            name = ref.rsplit("/", 1)[1]
            if name not in seen:
                seen.add(name)
                _reachable(COMPONENTS[name], seen)
        for v in schema.values():
            _reachable(v, seen)
    elif isinstance(schema, list):
        for v in schema:
            _reachable(v, seen)
    return seen


SECRET_PROPERTY = re.compile(r"(^|_)(password|passwd|pwd|password_hash|secret|cookie|token|credential)s?$")


def _properties(names: set[str]) -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (name, key, prop)
        for name in names
        for key, prop in (COMPONENTS[name].get("properties") or {}).items()
    ]


def test_no_response_carries_a_password_or_session_secret() -> None:
    names: set[str] = set()
    for _, _, op in _ops().values():
        for resp in op["responses"].values():
            _reachable(resp.get("content", {}), names)
    bad = [f"{n}.{k}" for n, k, _ in _properties(names) if SECRET_PROPERTY.search(k)]
    assert not bad, bad
    write_only = [f"{n}.{k}" for n, k, p in _properties(names) if "writeOnly" in json.dumps(p)]
    assert not write_only, write_only
    for model, field in [
        ("LoginRequest", "password"),
        ("PasswordChange", "current_password"),
        ("PasswordChange", "new_password"),
        ("UserCreate", "initial_password"),
        ("UserUpdate", "new_password"),
    ]:
        assert named_type(model).model_fields[field].repr is False, (model, field)
        assert model not in names, f"{model} is reachable from a response"
    assert "hunter2hunter2" not in repr(t.LoginRequest(username="a", password="hunter2hunter2"))


def test_session_secret_travels_only_in_the_cookie() -> None:
    scheme = SPEC["components"]["securitySchemes"]["office_session"]
    assert (scheme["type"], scheme["in"], scheme["name"]) == ("apiKey", "cookie", "__Host-office_session")
    assert {"office_session": []} in SPEC["security"]
    for op_id, (_, _, op) in _ops().items():
        for p in op.get("parameters", []):
            assert not re.search(r"token|cookie|secret|session(?!_id)", p["name"], re.I), (op_id, p["name"])
    login = _ops()["login"][2]
    assert login["security"] == []
    assert "Set-Cookie" in login["responses"]["200"]["headers"]
    assert set(COMPONENTS["LoginResult"]["properties"]) == {"me", "session"}


def test_viewer_addresses_a_sheet_by_index_and_a_range_by_pattern() -> None:
    params = {p["name"]: p for p in _ops()["getCells"][2]["parameters"]}
    assert params["index"]["schema"] == {"type": "integer", "minimum": 0}
    assert params["range"]["schema"] == {"$ref": "#/components/schemas/RangeRef"}
    assert "pattern" in COMPONENTS["RangeRef"]
    assert COMPONENTS["CellWindow"]["properties"]["cells"]["maxItems"] == 5000


def test_people_are_internal_subject_ids() -> None:
    for model in ("Principal", "Actor"):
        doc = named_type(model).model_fields["id"].description or ""
        assert "usr_" in doc and "Keycloak subject id" not in doc, model
    assert "usr_" in t.TYPE_ALIAS_DOCS["PrincipalRef"]
    assert "any backend" in (t.DeskFolder.model_fields["nc_file_id"].description or "")
    assert "requested_by" in t.WorkItem.model_fields
    assert "person_request" in typing.get_args(t.WorkItemKind.__value__)
