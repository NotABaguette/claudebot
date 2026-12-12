"""Generate the committed contract files in ``office/contracts/`` from ``desk.types``.

Run ``uv run python -m desk.contractgen`` to write, ``--check`` to verify nothing drifted.
The generated files are the published contract; ``desk.types`` is their single source.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import TypeAdapter

from desk import types as t

CONTRACTS_DIR = Path(__file__).resolve().parents[3] / "contracts"
SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
ID_BASE = "https://forge-office.internal/contracts/v1/"

# file name -> (root type name, extra named types that examples may target)
SCHEMA_FILES: dict[str, tuple[str, list[str]]] = {
    "values.schema.json": (
        "CellValue",
        [
            "Amount",
            "DateValue",
            "Money",
            "LocalizedText",
            "MessageTemplate",
            "CellAddress",
            "RangeAddress",
            "Reason",
            "Actor",
            "Principal",
            "ModelInfo",
            "ReaderInfo",
            "FileVersionRef",
            "DocumentRef",
            "Box",
        ],
    ),
    "ops.schema.json": ("Op", ["ChangeOp", "RestoreFileOp", "ResolvedOp", "OpResolution", "ProposedValue"]),
    "workbook_model.schema.json": ("WorkbookModel", ["TableModel", "Link", "Fingerprint", "EngineSelfTest"]),
    "rule.schema.json": ("Rule", ["RuleViolation", "Support"]),
    "impact_report.schema.json": ("ImpactReport", []),
    "model_diff.schema.json": ("ModelDiff", []),
    "change_set.schema.json": (
        "ChangeSet",
        ["ChangeSetDraft", "PreviewResult", "ProposeResult", "ChangeSetStatus"],
    ),
    "citation.schema.json": ("Citation", []),
    "extraction.schema.json": ("Extraction", ["ExtractedField"]),
    "desk.schema.json": (
        "Desk",
        [
            "AiEmployee",
            "DeskCreate",
            "AttachFolderRequest",
            "Threshold",
            "AutonomyEntry",
            "TeamProvisionRequest",
            "TeamStatus",
        ],
    ),
    "finding.schema.json": ("Finding", ["OpenFindingRequest"]),
    "decision.schema.json": ("Decision", ["DecisionAction"]),
    "event.schema.json": ("Event", ["AuditEntry", "Checkpoint", "ForgeTriggerPayload", "AuditVerification"]),
    "eval_example.schema.json": ("EvalExample", []),
    "shadow_comparison.schema.json": ("ShadowComparison", []),
    "check_result.schema.json": ("CheckResult", ["Proof", "PatchReport", "HygieneResult", "CheckerVerdict"]),
    "library.schema.json": (
        "FileInfo",
        [
            "LibraryEntry",
            "LibraryPage",
            "FileVersion",
            "Checkout",
            "InspectResult",
            "HumanChange",
            "WorkbookStatus",
            "LibraryListRequest",
            "LibrarySearchRequest",
            "LibraryUploadResult",
            "FolderCreateRequest",
        ],
    ),
    "work_item.schema.json": (
        "WorkItem",
        [
            "NextItemsRequest",
            "WorkItemList",
            "CompleteItemRequest",
            "AskHumanRequest",
            "AskHumanResult",
            "DeskRequest",
        ],
    ),
    "metrics.schema.json": ("DeskMetrics", ["MetricValue"]),
    # contract 1.1.0 (P01)
    "identity.schema.json": (
        "User",
        [
            "UserCreate",
            "UserUpdate",
            "Group",
            "GroupCreate",
            "GroupMembersUpdate",
            "ExternalIdentity",
            "LoginRequest",
            "LoginResult",
            "AuthSession",
            "PasswordChange",
            "Me",
        ],
    ),
    "feedback.schema.json": (
        "Feedback",
        [
            "FeedbackCreate",
            "FeedbackUpdate",
            "FeedbackExport",
            "ClientErrorReport",
            "ClientErrorRecord",
            "UsageRecord",
            "AdminHealth",
            "BusyStatus",
            "MaintenanceRequest",
        ],
    ),
    "viewer.schema.json": ("CellWindow", ["SheetList", "ViewerSheet", "ViewerCell"]),
}


def named_type(name: str) -> Any:
    """The Python type (model or type alias) behind a contract name."""
    return getattr(t, name)


def _strip_titles(node: Any, in_properties: bool = False) -> Any:
    """Remove pydantic's per-property titles (noise; names come from $defs)."""
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k == "title" and in_properties:
                continue
            out[k] = _strip_titles(v, in_properties=False)
            if k == "properties" and isinstance(v, dict):
                out[k] = {pk: _strip_titles(pv, in_properties=True) for pk, pv in v.items()}
        return out
    if isinstance(node, list):
        return [_strip_titles(x, in_properties) for x in node]
    return node


def _document_aliases(defs: dict[str, Any]) -> None:
    for name, schema in defs.items():
        if "description" not in schema and name in t.TYPE_ALIAS_DOCS:
            schema["description"] = t.TYPE_ALIAS_DOCS[name]
        if "title" not in schema:
            schema["title"] = name


def build_defs(names: list[str], ref_template: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Schemas for the named types plus every type they reference."""
    inputs = [(n, "validation", TypeAdapter(named_type(n))) for n in names]
    keys, top = TypeAdapter.json_schemas(inputs, ref_template=ref_template)
    defs = _strip_titles(top.get("$defs", {}))
    _document_aliases(defs)
    refs = {n: keys[(n, "validation")] for n in names}
    for n, ref in refs.items():
        if "$ref" not in ref:  # a top-level type that did not become a def
            defs[n] = _strip_titles(ref)
            _document_aliases({n: defs[n]})
    return dict(sorted(defs.items())), refs


def schema_file(file_name: str) -> dict[str, Any]:
    root, extras = SCHEMA_FILES[file_name]
    defs, _ = build_defs([root, *extras], "#/$defs/{model}")
    return {
        "$schema": SCHEMA_DIALECT,
        "$id": ID_BASE + file_name,
        "title": root,
        "description": defs[root].get("description", root),
        "x-contract-version": t.CONTRACT_VERSION,
        "x-named-types": [root, *extras],
        "$ref": f"#/$defs/{root}",
        "$defs": defs,
    }


def all_public_names() -> list[str]:
    from desk.contractgen import mcp as mcp_mod
    from desk.contractgen import openapi as oa

    names: set[str] = set()
    for root, extras in SCHEMA_FILES.values():
        names.add(root)
        names.update(extras)
    names.update(oa.referenced_models())
    names.update(mcp_mod.referenced_models())
    return sorted(names)


def dump_json(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=False) + "\n"


def dump_yaml(obj: Any) -> str:
    return yaml.safe_dump(obj, sort_keys=False, allow_unicode=True, width=110)


def generate() -> dict[str, str]:
    """All generated contract files, by path relative to office/contracts."""
    from desk.contractgen import mcp as mcp_mod
    from desk.contractgen import openapi as oa

    out: dict[str, str] = {}
    for file_name in SCHEMA_FILES:
        out[file_name] = dump_json(schema_file(file_name))
    components, _ = build_defs(all_public_names(), "#/components/schemas/{model}")
    out["openapi.yaml"] = dump_yaml(oa.build(copy.deepcopy(components)))
    out["mcp_tools.json"] = dump_json(mcp_mod.build())
    return out


def write(target: Path = CONTRACTS_DIR) -> list[str]:
    written = []
    for rel, text in generate().items():
        path = target / rel
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
            written.append(rel)
    return written


def drift(target: Path = CONTRACTS_DIR) -> list[str]:
    """Generated files whose committed copy differs (empty when in sync)."""
    return [
        rel
        for rel, text in generate().items()
        if not (target / rel).exists() or (target / rel).read_text(encoding="utf-8") != text
    ]
