"""The MCP tool list for AI employees (generated into office/contracts/mcp_tools.json).

Rule 1 of the safety model: bots have no write path. No tool here writes, deletes, moves,
renames, uploads or shares a library file, or approves anything. Tools either read, or record
something in the Desk service's own database (a proposal, a question, a finding, a work-item
outcome). The test ``test_mcp_tools_have_no_write`` enforces this.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from desk import types as t
from desk.contractgen import _strip_titles


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    input: type
    output: type
    effect: Literal["read", "record"]
    """read: changes nothing; record: writes only a Desk-service record (never a library file)."""
    library_access: Literal["none", "read"]
    idempotent: bool


TOOLS: list[Tool] = [
    Tool(
        "library_search",
        "Search the library",
        "Find files in the desk's attached folders by name or path words (Persian, Arabic or English). "
        "Returns entries with file ids; nothing outside the desk is visible.",
        t.LibrarySearchRequest,
        t.LibraryPage,
        "read",
        "read",
        True,
    ),
    Tool(
        "library_list",
        "List a folder",
        "List the desk's attached folders, or the files and folders inside one.",
        t.LibraryListRequest,
        t.LibraryPage,
        "read",
        "read",
        True,
    ),
    Tool(
        "file_info",
        "File details",
        "Versions, lock and editor state, workbook onboarding state and model version, holds, and "
        "extractions of one file.",
        t.FileRequest,
        t.FileInfo,
        "read",
        "read",
        True,
    ),
    Tool(
        "checkout",
        "Check out a read-only copy",
        "Prepare a read-only copy of a file version and return a one-time download id. Fetch it with "
        "`desk fetch <id>` into /workspace/in. Record the version: change sets are proposed against it.",
        t.CheckoutRequest,
        t.Checkout,
        "read",
        "read",
        False,
    ),
    Tool(
        "workbook_model",
        "Read a workbook's model",
        "The workbook model: tables with ids, columns (input or calculated, type, locale), keys, links, "
        "rules and unresolved items. Read this before proposing: address rows by table id and key, and "
        "write only input columns.",
        t.WorkbookModelRequest,
        t.WorkbookModel,
        "read",
        "read",
        True,
    ),
    Tool(
        "get_extraction",
        "Read a document's extraction",
        "Fields and rows read from a document, each accepted value with a citation id to use as evidence. "
        "Disputed fields have no value: do not guess them. In the one-package edition this answers "
        "not_in_this_edition (documents are not read yet).",
        t.GetExtractionRequest,
        t.Extraction,
        "read",
        "read",
        True,
    ),
    Tool(
        "xlsx_inspect",
        "Inspect cells",
        "Values, formulas and formats of a range (at most 5,000 cells), with the model's table and column "
        "for each cell.",
        t.XlsxInspectRequest,
        t.InspectResult,
        "read",
        "read",
        True,
    ),
    Tool(
        "preview_change_set",
        "Preview a change set",
        "Resolve the operations and run the full impact analysis without storing anything. Returns issues, "
        "or the impact report: every dependent formula in every sheet and linked workbook, and every rule "
        "re-checked. Read it before proposing.",
        t.ChangeSetDraft,
        t.PreviewResult,
        "read",
        "read",
        True,
    ),
    Tool(
        "propose_change_set",
        "Propose a change set",
        "Submit operations with evidence for validation and human approval. Nothing is written to the "
        "library by this call; the Desk service applies approved change sets itself.",
        t.ChangeSetDraft,
        t.ProposeResult,
        "record",
        "read",
        False,
    ),
    Tool(
        "change_set_status",
        "Change set status",
        "State, tier, reasons and decisions of a change set you proposed.",
        t.ChangeSetRef,
        t.ChangeSetStatus,
        "read",
        "none",
        True,
    ),
    Tool(
        "next_items",
        "Claim work",
        "Claim up to `limit` queued work items for yourself, highest priority first. Claims expire.",
        t.NextItemsRequest,
        t.WorkItemList,
        "record",
        "none",
        False,
    ),
    Tool(
        "complete_item",
        "Complete work",
        "Report the outcome of a claimed work item and what you produced for it.",
        t.CompleteItemRequest,
        t.WorkItem,
        "record",
        "none",
        True,
    ),
    Tool(
        "open_finding",
        "Report a finding",
        "Record a discrepancy for people to rule on. Does not change any file.",
        t.OpenFindingRequest,
        t.Finding,
        "record",
        "none",
        False,
    ),
    Tool(
        "ask_human",
        "Ask a person",
        "Ask the desk's people a question; the answer returns later as a work item.",
        t.AskHumanRequest,
        t.AskHumanResult,
        "record",
        "none",
        False,
    ),
    Tool(
        "desk_metrics",
        "Desk metrics",
        "Programme metrics of the desk, each labelled with its data kind. In the one-package edition this "
        "answers not_in_this_edition.",
        t.DeskMetricsRequest,
        t.DeskMetrics,
        "read",
        "none",
        True,
    ),
]

TOOL_NAMES = [tool.name for tool in TOOLS]


def _schema(model: type) -> dict[str, Any]:
    schema = _strip_titles(model.model_json_schema(ref_template="#/$defs/{model}"))
    return schema


def referenced_models() -> set[str]:
    return {tool.input.__name__ for tool in TOOLS} | {tool.output.__name__ for tool in TOOLS}


def build() -> dict[str, Any]:
    return {
        "x-contract-version": t.CONTRACT_VERSION,
        "server": {
            "name": "forge-office-desk",
            "transport": "streamable-http",
            "auth": "bearer token per AI employee, scoped to that employee's desk",
        },
        "tools": [
            {
                "name": tool.name,
                "title": tool.title,
                "description": tool.description,
                "inputSchema": _schema(tool.input),
                "outputSchema": _schema(tool.output),
                "annotations": {
                    "title": tool.title,
                    "readOnlyHint": tool.effect == "read",
                    "destructiveHint": False,
                    "idempotentHint": tool.idempotent,
                    "openWorldHint": False,
                },
                "x-desk": {"effect": tool.effect, "library_access": tool.library_access},
            }
            for tool in TOOLS
        ],
    }
