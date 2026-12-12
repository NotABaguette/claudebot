"""Security properties of the contracts: library paths, file names, identity and folder attach."""

from __future__ import annotations

import json
import re
import typing
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator
from pydantic import BaseModel, TypeAdapter, ValidationError

from desk import interfaces as i
from desk import types as t
from desk.contractgen import CONTRACTS_DIR
from desk.contractgen import mcp as mcp_mod
from desk.contractgen import openapi as oa

OPENAPI = yaml.safe_load((CONTRACTS_DIR / "openapi.yaml").read_text(encoding="utf-8"))
MCP = json.loads((CONTRACTS_DIR / "mcp_tools.json").read_text(encoding="utf-8"))
COMPONENTS = OPENAPI["components"]["schemas"]

GOOD_PATHS = [
    "Books",
    "Books/2026",
    "Team folders/خرید/۱۴۰۴",
    ".hidden",
    "...",
    "..notes",
    "a.b/c.d",
    "نیم‌فاصله",  # zero-width non-joiner is ordinary Persian text
    "a" * 255,
    "/".join(["a" * 200] * 5),  # 1004 characters
]
BAD_PATHS = {
    "empty": "",
    "dot": ".",
    "dot_dot": "..",
    "traversal_lead": "../HR",
    "traversal_mid": "Books/../../HR",
    "traversal_tail": "Books/..",
    "dot_segment": "Books/./2026",
    "leading_slash": "/Books",
    "trailing_slash": "Books/",
    "empty_segment": "Books//2026",
    "backslash": "Books\\..\\HR",
    "nul": "Books\x00.xlsx",
    "newline": "Books\n",
    "tab": "Books\t2026",
    "del": "Books\x7f",
    "c1_control": "Books\x85",
    "bidi_override": "invoice‮fdp.exe",
    "bidi_isolate": "a⁦b",
    "not_nfc": "Café",
    "segment_too_long": "a" * 256,
    "path_too_long": "/".join(["a" * 250] * 5),
}
BAD_NAMES = {**BAD_PATHS, "has_slash": "a/b"}
GOOD_NAMES = [p for p in GOOD_PATHS if "/" not in p]

# Rules only pydantic can state everywhere: NFC (no JSON Schema keyword) and the final-newline quirk of
# Python's re '$' (jsonschema in Python accepts it; ECMAScript and pydantic's Rust regex do not).
SCHEMA_CANNOT_STATE = {"not_nfc", "newline"}


def _schema_validator(name: str) -> Draft202012Validator:
    schema = {**COMPONENTS[name]}
    return Draft202012Validator(schema)


@pytest.mark.parametrize("value", GOOD_PATHS)
def test_library_path_accepts(value: str) -> None:
    TypeAdapter(t.LibraryPath).validate_python(value)
    assert not list(_schema_validator("LibraryPath").iter_errors(value))


@pytest.mark.parametrize("case", sorted(BAD_PATHS))
def test_library_path_rejects(case: str) -> None:
    value = BAD_PATHS[case]
    with pytest.raises(ValidationError):
        TypeAdapter(t.LibraryPath).validate_python(value)
    if case not in SCHEMA_CANNOT_STATE:
        assert list(_schema_validator("LibraryPath").iter_errors(value)), "schema accepted it"


@pytest.mark.parametrize("value", GOOD_NAMES)
def test_file_name_accepts(value: str) -> None:
    TypeAdapter(t.FileName).validate_python(value)
    assert not list(_schema_validator("FileName").iter_errors(value))


@pytest.mark.parametrize("case", sorted(BAD_NAMES))
def test_file_name_rejects(case: str) -> None:
    value = BAD_NAMES[case]
    with pytest.raises(ValidationError):
        TypeAdapter(t.FileName).validate_python(value)
    if case not in SCHEMA_CANNOT_STATE:
        assert list(_schema_validator("FileName").iter_errors(value)), "schema accepted it"


def test_path_patterns_have_no_lookaround_or_engine_specific_syntax() -> None:
    """One pattern means the same in Rust regex, Python re and ECMAScript: no parser differential."""
    for pattern in (t.LIBRARY_PATH_PATTERN, t.FILE_NAME_PATTERN):
        assert "(?=" not in pattern and "(?!" not in pattern and "(?<" not in pattern
        assert "\\Z" not in pattern and "\\A" not in pattern
    for name in ("LibraryPath", "FileName"):
        assert COMPONENTS[name]["x-unicode-normalization"] == "NFC"


def _models_in(tp: Any, acc: set[type[BaseModel]]) -> set[type[BaseModel]]:
    if isinstance(tp, typing.TypeAliasType):
        return _models_in(tp.__value__, acc)
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        if tp not in acc:
            acc.add(tp)
            for f in tp.model_fields.values():
                _models_in(f.annotation, acc)
        return acc
    for a in typing.get_args(tp):
        _models_in(a, acc)
    return acc


ALL_MODELS = sorted(
    (
        m
        for m in vars(t).values()
        if isinstance(m, type) and issubclass(m, t.Contract) and m is not t.Contract
    ),
    key=lambda m: m.__name__,
)


def _alias_names(tp: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(tp, typing.TypeAliasType):
        out.add(tp.__name__)
    for a in typing.get_args(tp):
        out |= _alias_names(a)
    return out


# Fields that hold something path-like but are deliberately not library paths.
NOT_LIBRARY_PATHS = {
    ("Checkout", "download_path"),  # server-generated URL path, own strict pattern
}


def test_every_library_path_field_uses_the_shared_type() -> None:
    offenders = []
    for m in ALL_MODELS:
        for name, f in m.model_fields.items():
            is_path = name == "path" or name.endswith("_path")
            exempt = (m.__name__, name) in NOT_LIBRARY_PATHS
            if is_path and not exempt and "LibraryPath" not in _alias_names(f.annotation):
                offenders.append(f"{m.__name__}.{name}")
    assert not offenders, offenders


FILE_NAME_FIELDS = [
    ("AddFileOp", "name"),
    ("RenameOp", "new_name"),
    ("LibraryEntry", "name"),
    ("FileVersionRef", "name"),
    ("DocumentRef", "name"),
    ("WorkbookStatus", "name"),
    ("DependentGroup", "workbook_name"),
]


@pytest.mark.parametrize(("model", "field"), FILE_NAME_FIELDS)
def test_file_name_fields_use_the_shared_type(model: str, field: str) -> None:
    assert "FileName" in _alias_names(getattr(t, model).model_fields[field].annotation)


def test_openapi_path_parameters_reuse_library_path() -> None:
    found = 0
    for item in OPENAPI["paths"].values():
        for op in item.values():
            for p in op.get("parameters", []):
                if p["name"] == "path":
                    found += 1
                    assert p["schema"] == {"$ref": "#/components/schemas/LibraryPath"}
    assert found >= 1


def test_openapi_has_no_unconstrained_string_parameter() -> None:
    loose = []
    for path, item in OPENAPI["paths"].items():
        for method, op in item.items():
            for p in op.get("parameters", []):
                s = p["schema"]
                if s.get("type") == "string" and not ({"pattern", "enum", "format"} & s.keys()):
                    loose.append(f"{method} {path} {p['name']}")
    assert not loose, loose


# --- identity ------------------------------------------------------------------------------------

IDENTITY_TYPES = {"Actor", "Principal", "PrincipalRef", "ResolvedInstruction", "Approval"}
IDENTITY_PROPERTIES = re.compile(
    r"^(by|on_behalf_of|approved_by|maker|actor|author|user|user_id|users|principal|principals|"
    r"opened_by|created_by|set_by|attached_by|claimed_by|delegate_to|delegated_from|assigned_to|"
    r"quote|requested_by|decided_by|signed_by|.*_by|.*_user(_id)?|.*_principal)$"
)


def _walk(node: Any, path: str = "") -> typing.Iterator[tuple[str, str, Any]]:
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "properties" and isinstance(v, dict):
                for prop in v:
                    yield ("property", f"{path}.{prop}", prop)
            if k == "$ref" and isinstance(v, str):
                yield ("ref", path, v.rsplit("/", 1)[-1])
            yield from _walk(v, f"{path}/{k}")
    elif isinstance(node, list):
        for n, v in enumerate(node):
            yield from _walk(v, f"{path}[{n}]")


@pytest.mark.parametrize("tool", [tool["name"] for tool in MCP["tools"]])
def test_no_mcp_input_lets_a_bot_assert_identity(tool: str) -> None:
    """Bots never say who a human is: no actor, principal, on-behalf-of, approver or quote field."""
    schema = next(x for x in MCP["tools"] if x["name"] == tool)["inputSchema"]
    bad = []
    for kind, where, value in _walk(schema):
        if kind == "ref" and value in IDENTITY_TYPES:
            bad.append(f"{where} -> {value}")
        if kind == "property" and IDENTITY_PROPERTIES.match(value):
            bad.append(where)
    assert not bad, bad


def test_mcp_input_models_carry_no_identity_types() -> None:
    for tool in mcp_mod.TOOLS:
        names = {m.__name__ for m in _models_in(tool.input, set())}
        assert not names & IDENTITY_TYPES, (tool.name, names & IDENTITY_TYPES)


def test_draft_refuses_on_behalf_of_and_change_set_stores_it() -> None:
    assert "on_behalf_of" not in t.ChangeSetDraft.model_fields
    assert "on_behalf_of" in t.ChangeSet.model_fields
    assert "instructions" in t.ChangeSet.model_fields


def test_instruction_evidence_is_a_reference_only() -> None:
    assert set(t.InstructionEvidence.model_fields) == {"kind", "decision_id", "work_item_id"}
    ok = TypeAdapter(t.EvidenceRef)
    ok.validate_python({"kind": "instruction", "decision_id": "dec_1"})
    ok.validate_python({"kind": "instruction", "work_item_id": "itm_1"})
    for bad in (
        {"kind": "instruction"},
        {"kind": "instruction", "decision_id": "dec_1", "work_item_id": "itm_1"},
        {"kind": "instruction", "decision_id": "dec_1", "by": {"kind": "person", "id": "u1"}},
        {"kind": "instruction", "decision_id": "dec_1", "quote": "do it"},
    ):
        with pytest.raises(ValidationError):
            ok.validate_python(bad)


def test_workbook_evidence_carries_no_display_path() -> None:
    assert set(t.WorkbookEvidence.model_fields) == {"kind", "file_id", "version_id", "sheet", "cell"}


# --- folder attach ---------------------------------------------------------------------------------


def test_folder_access_denied_is_a_typed_error() -> None:
    assert t.ReasonCode.folder_access_denied.value == "folder_access_denied"
    assert t.ReasonCode.path_outside_folder.value == "path_outside_folder"
    assert issubclass(i.FolderAccessDenied, i.DeskError)
    assert issubclass(i.PathOutsideFolder, i.DeskError)


@pytest.mark.parametrize("op_id", ["attachFolder", "createDesk"])
def test_attach_operations_document_the_user_access_check(op_id: str) -> None:
    op = next(o for item in OPENAPI["paths"].values() for o in item.values() if o["operationId"] == op_id)
    text = op["description"]
    assert "AS THE CALLING USER" in text and "folder_access_denied" in text and "never a service" in text


def test_interfaces_state_the_server_side_checks() -> None:
    assert "resolve_in_folder" in (i.LibraryClient.__doc__ or "")
    assert "not the security boundary" in (i.LibraryClient.__doc__ or "")
    assert "user_folder_access" in (i.LibraryProvisioner.__doc__ or "")
    assert "Never grant more than the user has" in (i.LibraryProvisioner.__doc__ or "")
    assert "SEPARATION OF DUTIES" in (i.ChangeSetApplier.__doc__ or "")
    assert "resolve_in_folder" in (i.ChangeSetApplier.__doc__ or "")


def test_desk_create_attach_path_only_with_attach_existing() -> None:
    base = {"name": "AP"}
    t.DeskCreate.model_validate({**base, "folder": "new_team_folder"})
    t.DeskCreate.model_validate({**base, "folder": "attach_existing", "attach_path": "Shared/AP"})
    with pytest.raises(ValidationError):
        t.DeskCreate.model_validate({**base, "folder": "attach_existing"})
    with pytest.raises(ValidationError):
        t.DeskCreate.model_validate({**base, "folder": "new_team_folder", "attach_path": "Shared/AP"})


def test_openapi_route_parameters_reference_existing_components() -> None:
    for r in oa.ROUTES:
        for p in r.params:
            ref = p.schema.get("$ref")
            if ref:
                assert ref.rsplit("/", 1)[1] in COMPONENTS


def test_folder_access_is_pinned_and_capped() -> None:
    import dataclasses

    names = {f.name for f in dataclasses.fields(i.FolderAccess)}
    assert {"nc_file_id", "storage_id", "can_read", "can_write", "can_share"} <= names
    assert not hasattr(i.LibraryProvisioner, "user_can_read")
    fields = t.DeskFolder.model_fields
    assert fields["nc_file_id"].is_required() and fields["access"].is_required()
    base = {
        "id": "fld_x",
        "path": "Shared/AP",
        "kind": "attached",
        "attached_at": "2026-03-01T08:00:00+04:00",
        "attached_by": {"kind": "person", "id": "u1", "display_name": "A"},
    }
    with pytest.raises(ValidationError):
        t.DeskFolder.model_validate(base)
    with pytest.raises(ValidationError):
        t.DeskFolder.model_validate({**base, "nc_file_id": 0, "access": "write"})
    with pytest.raises(ValidationError):
        t.DeskFolder.model_validate({**base, "nc_file_id": 7, "access": "admin"})


def test_cited_people_cannot_approve_is_documented() -> None:
    doc = t.ChangeSet.model_fields["on_behalf_of"].description or ""
    assert "instructions[].by" in doc
    assert "claimed" in (t.InstructionEvidence.__doc__ or "")
