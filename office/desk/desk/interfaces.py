"""Frozen Python interfaces between Desk service packages (P00).

Wire shapes (anything stored, sent over HTTP/MCP or shown in the app) live in ``desk.types``.
This module holds the in-process seams: ``Protocol`` classes each package implements, and the
small internal value types they exchange (plain frozen dataclasses, cheap enough for streaming
200,000-row sheets). Implementations live in the owning package's module named in the docstring.

Changing a signature here is a contract change: propose it in office/contracts/CHANGES.md.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any, BinaryIO, Literal, Protocol, runtime_checkable

from desk.types import (
    Actor,
    Amount,
    AppliedFile,
    AuthSession,
    Box,
    CellDiff,
    CellValue,
    ChangeSet,
    Checkpoint,
    DateValue,
    DefinedName,
    DependencySummary,
    Event,
    ExcelError,
    ExternalWorkbook,
    FileVersionRef,
    Fingerprint,
    Group,
    GroupCreate,
    GroupPage,
    ImpactReport,
    InspectResult,
    ItemStatus,
    Lang,
    ModelAlias,
    ModelDiff,
    ModelInfo,
    Op,
    PatchReport,
    Principal,
    PrincipalKind,
    Proof,
    ReaderInfo,
    Reason,
    ResolvedOp,
    Rule,
    RuleResults,
    RuleViolation,
    SelfTestStep,
    Support,
    User,
    UserCreate,
    UserPage,
    UserUpdate,
    WorkbookModel,
)

# ===========================================================================
# Errors (typed, so callers never parse messages)
# ===========================================================================


class DeskError(Exception):
    """Base of every typed error raised across a package boundary."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason.message)
        self.reason = reason


class PatchRefused(DeskError):
    """X2 refused an operation (formula cell, non-anchor merged cell, missing sheet); nothing written."""


class LibraryNotFound(DeskError):
    """NC1: path or file id not found (or not visible to the account)."""


class LibraryConflict(DeskError):
    """NC1: If-Match ETag did not match (the file changed)."""


class LibraryLocked(DeskError):
    """NC1: locked by someone else, or open in an editor."""


class LibraryPermissionDenied(DeskError):
    """NC1: the account may not do this (e.g. the read account tried to write)."""


class PathOutsideFolder(DeskError):
    """NC1, C4: a library path is malformed, or after canonicalisation does not lie inside the desk's
    attached folder root (reason code invalid_library_path or path_outside_folder)."""


class FolderAccessDenied(DeskError):
    """DK1: the calling user cannot read the folder they asked to attach, checked as that user, or the
    folder could not be pinned by id (reason code folder_access_denied; also raised for a folder that
    does not exist)."""


class EvidenceIntegrityError(DeskError):
    """S2: content does not match its claimed hash, or an overwrite was attempted."""


class AuditChainBroken(DeskError):
    """S3: verification found an altered or missing entry."""


class ModelOutputInvalid(DeskError):
    """L1: output failed schema validation after the retry."""


class NeedsPerson(DeskError):
    """L1: the escalation ladder is exhausted; the item goes to a person. Never a silent downgrade."""


class UrlNotAllowed(DeskError):
    """L1, NC1: a base URL outside the internal allowlist."""


class AuthenticationFailed(DeskError):
    """ID1: wrong user name or password, or a disabled account (reason authentication_failed). The three cases
    are indistinguishable to the caller."""


class TooManyAttempts(DeskError):
    """ID1: too many failed sign-ins from one address; the caller must wait (reason rate_limited)."""


class PasswordRejected(DeskError):
    """ID1: a new password does not meet the policy, or the current password was wrong (reason
    password_policy or authentication_failed)."""


class NotInThisEdition(DeskError):
    """A capability this edition does not offer (reason not_in_this_edition), e.g. password calls on a
    backend without passwords, or extraction before P3."""


# ===========================================================================
# Normalisation (N1, N2, N3)  -  desk/normalize/{numbers,dates,ids,keys,aliases}.py
# ===========================================================================


class Script(StrEnum):
    """Dominant script of a text."""

    latin = "latin"
    persian = "persian"
    arabic = "arabic"
    mixed = "mixed"
    none = "none"


@runtime_checkable
class Normalizer(Protocol):
    """One normalisation library used by every step; the original string is always kept."""

    def parse_amount(self, raw: str, field: str | None = None, locale_hint: str | None = None) -> Amount:
        """Parse an amount; never raises: value=None with flags on failure."""
        ...

    def to_ascii_digits(self, raw: str) -> str:
        """Map Persian and Arabic-Indic digits to ASCII (numeric and date fields only)."""
        ...

    def parse_date(self, raw: str, calendar_hint: str | None = None) -> DateValue:
        """Parse a date in any of the three calendars; ambiguous 13xx-14xx years give calendar unknown."""
        ...

    def to_calendar(self, iso: dt.date, calendar: str) -> str:
        """Render an ISO date in jalali or hijri as 'YYYY/MM/DD' with ASCII digits."""
        ...

    def month_bounds(self, calendar: str, year: int, month: int) -> tuple[dt.date, dt.date]:
        """First and last Gregorian dates of a calendar month."""
        ...

    def match_key(self, text: str, lang: Lang | None = None) -> str:
        """Folded key for matching (letters, digits, half-space, bidi controls); never stored."""
        ...

    def detect_script(self, text: str) -> Script:
        """Dominant script."""
        ...

    def looks_identical(self, a: str, b: str) -> bool:
        """True when a != b but they render alike (ي/ی, ك/ک, digit sets, invisible characters)."""
        ...


# ===========================================================================
# Workbook reading (X1)  -  desk/xlsx/reader.py, fingerprint.py
# ===========================================================================

CellType = Literal["n", "s", "b", "d", "e", "empty"]
"""number, string, boolean, date (number with a date format), error, empty."""

RawValue = Decimal | str | bool | dt.datetime | ExcelError | None


@dataclass(frozen=True, slots=True)
class CellRecord:
    """One cell as read (values from python-calamine, formulas with shared formulas expanded)."""

    sheet: str
    ref: str  # A1, no '$'
    row: int  # 1-based
    col: int  # 1-based
    type: CellType
    value: RawValue
    formula: str | None = None  # A1 formula as Excel shows it, with the leading '='
    formula_r1c1: str | None = None
    number_format: str | None = None
    style_hash: str | None = None
    merged_in: str | None = None  # A1 range of the merge this cell belongs to
    has_comment: bool = False
    has_link: bool = False
    array_ref: str | None = None  # A1 range of the array formula holding this cell (anchor has the formula)
    formula_kind: Literal["normal", "shared", "array", "data_table", "shared_unparsed"] | None = None


@dataclass(frozen=True, slots=True)
class SheetInfo:
    """Worksheet facts from the package."""

    name: str
    index: int
    state: Literal["visible", "hidden", "very_hidden"]
    rtl: bool
    used_range: str | None
    protected: bool
    part: str  # package part name, e.g. xl/worksheets/sheet3.xml


@dataclass(frozen=True, slots=True)
class TableObject:
    """An Excel table (ListObject)."""

    name: str
    display_name: str
    sheet: str
    ref: str
    columns: tuple[str, ...]
    header_row_count: int
    totals_row_count: int
    calculated_columns: Mapping[str, str]  # column name -> calculatedColumnFormula
    part: str


@dataclass(frozen=True, slots=True)
class DataValidation:
    """A data-validation rule."""

    sheet: str
    sqref: str
    type: str  # list, whole, decimal, date, textLength, custom ...
    formula1: str | None
    formula2: str | None = None


@dataclass(frozen=True, slots=True)
class ConditionalFormat:
    """A conditional-format block (including the x14 extended kind)."""

    sheet: str
    sqref: str
    type: str
    extended: bool


@dataclass(frozen=True, slots=True)
class Protection:
    """Workbook and sheet protection state."""

    workbook_structure: bool
    sheets: Mapping[str, bool]


@dataclass(frozen=True, slots=True)
class WorkbookStructure:
    """Package structure (X1 read_structure)."""

    sheets: tuple[SheetInfo, ...]
    table_objects: tuple[TableObject, ...]
    defined_names: tuple[DefinedName, ...]
    data_validations: tuple[DataValidation, ...]
    conditional_formats: tuple[ConditionalFormat, ...]
    external_links: tuple[ExternalWorkbook, ...]  # file_id unresolved here; NC/W3 resolve targets
    protection: Protection
    has_macros: bool


@runtime_checkable
class CellSource(Protocol):
    """Read access to the cells of one workbook version, for rules, discovery and diff."""

    @property
    def file(self) -> FileVersionRef | None:
        """Which version this is, when known."""
        ...

    def sheet_names(self) -> list[str]:
        """Sheets in order."""
        ...

    def cells(self, sheet: str, range: str | None = None) -> Iterator[CellRecord]:
        """Non-empty cells row by row, in bounded memory."""
        ...

    def cell(self, sheet: str, ref: str) -> CellRecord | None:
        """One cell, or None when empty."""
        ...


@runtime_checkable
class WorkbookReader(Protocol):
    """X1. Nothing in an implementation can save a workbook."""

    def read_cells(self, path: Path, sheets: Sequence[str] | None = None) -> Iterator[CellRecord]: ...

    def read_structure(self, path: Path) -> WorkbookStructure: ...

    def fingerprint(self, path: Path) -> Fingerprint: ...

    def inspect(self, path: Path, sheet: str, range: str, file: FileVersionRef) -> InspectResult: ...

    def as_cell_source(self, path: Path, file: FileVersionRef | None = None) -> CellSource: ...


# ===========================================================================
# Patching and proof (X2, X5)  -  desk/xlsx/patcher.py, proof.py
# ===========================================================================

CellKey = tuple[str, str, str]
"""(workbook key, sheet, A1 ref). Workbook key is the file id when known, else the file name."""


@runtime_checkable
class Patcher(Protocol):
    """X2 surgical patcher: only target cell elements change; every other part byte for byte."""

    def apply_cell_ops(
        self, src: Path, ops: Sequence[ResolvedOp], dst: Path, *, file_id: str | None = None
    ) -> PatchReport:
        """Write dst; raise PatchRefused (and write nothing) for a refused op."""
        ...

    def inject_cached_values(self, path: Path, values: Mapping[tuple[str, str], CellValue | None]) -> None:
        """Set cached values of formula cells ((sheet, ref) -> value); None removes the cached value."""
        ...


@dataclass(frozen=True, slots=True)
class PatchSelfTest:
    """X5 self_test result: a no-op patch and a reversible patch must both pass the proof."""

    noop: SelfTestStep
    reversible: SelfTestStep


@runtime_checkable
class Prover(Protocol):
    """X5 post-apply proof."""

    def prove(
        self,
        before: Path,
        after: Path,
        resolved_ops: Sequence[ResolvedOp],
        *,
        file_id: str | None = None,
        cached_values: Mapping[tuple[str, str], CellValue | None] | None = None,
        report: PatchReport | None = None,
    ) -> Proof:
        """``file_id`` names the workbook when ``resolved_ops`` is empty (the no-op self test);
        ``cached_values`` declares the cached values injected after patching (formula and style must be
        unchanged, the value as declared); ``report`` lets the proof cross-check the patcher's output hash,
        ``parts_changed`` and ``cells_styled``."""
        ...

    def self_test(self, path: Path) -> PatchSelfTest: ...


# ===========================================================================
# Calculation (X3)  -  desk/xlsx/recalc.py
# ===========================================================================


@dataclass(frozen=True, slots=True)
class RecalcResult:
    """Values after recalculation of the main workbook (and its linked workbooks)."""

    engine: Literal["libreoffice", "aspose"]
    version: str
    values: Mapping[CellKey, CellValue]
    errors: Mapping[CellKey, str] = field(default_factory=dict)
    uncomputed: frozenset[CellKey] = frozenset()


@dataclass(frozen=True, slots=True)
class Disagreement:
    """A cell where two engines differ."""

    key: CellKey
    a: CellValue | None
    b: CellValue | None


@runtime_checkable
class Recalculator(Protocol):
    """X3. Works on throwaway copies in a container with no network; never returns a saved workbook."""

    engine: Literal["libreoffice", "aspose"]

    def recalculate(
        self, files: Sequence[Path], main: Path, timeout_s: float = 120.0, *, key: str | None = None
    ) -> RecalcResult:
        """files include linked workbooks, placed so external links resolve."""
        ...


@runtime_checkable
class PrecedentTracer(Protocol):
    """X3. An engine's own precedent tracing, used to verify W3's graph."""

    def trace(self, path: Path, cells: Sequence[tuple[str, str]]) -> dict[tuple[str, str], list[str]]:
        """(sheet, ref) -> precedent references as the engine names them, sheet-qualified Excel-style text:
        'Sheet'!A1:B2, whole columns 'Sheet'!J:J, external '[Book.xlsx]Sheet'!A1 (file name only). Defined
        names and structured references resolved; direct, static precedents only (INDIRECT and OFFSET
        targets are not evaluated)."""
        ...


# ===========================================================================
# Formulas and the dependency graph (W1, W3)  -  desk/model/formula.py, graph.py
# ===========================================================================


class RefKind(StrEnum):
    """Kinds of reference a formula can make."""

    cell = "cell"
    range = "range"
    whole_column = "whole_column"
    whole_row = "whole_row"
    sheet_3d = "sheet_3d"
    defined_name = "defined_name"
    structured = "structured"
    external = "external"


@dataclass(frozen=True, slots=True)
class Ref:
    """A resolved reference. Defined names and structured references are resolved to ranges too."""

    kind: RefKind
    sheet: str | None  # None for unresolved names
    range: str | None  # A1, '$' removed
    external_index: int | None = None  # externalLink part number for external refs
    sheets_3d: tuple[str, ...] = ()
    name: str | None = None  # defined name or 'Table[Column]' as written
    text: str = ""  # the reference as written
    spill: bool = False  # an A1# / ANCHORARRAY spill anchor, size unknown
    approximate: bool = False  # a bounding-box over-approximation, e.g. A1:INDEX(A:A,n)
    unresolved: str | None = None  # why it could not be resolved (unknown_name, unknown_sheet, ...)


@dataclass(frozen=True, slots=True)
class FormulaContext:
    """What the parser needs to resolve names and tables."""

    sheet: str
    cell: str
    defined_names: Mapping[str, str]  # name (upper case; 'Sheet!name' for sheet scope) -> refers_to
    tables: Mapping[str, TableObject]  # table name (upper case) -> table
    external_links: Mapping[int, str]  # externalLink index -> target path
    sheet_order: tuple[str, ...] = ()  # for 3D references


@dataclass(frozen=True, slots=True)
class ParsedFormula:
    """W1 parse result. dynamic formulas are never guessed. ``range is None`` on a Ref implies it is
    unresolved (not the reverse: an unknown sheet keeps its range); ``dynamic`` is True whenever ``error``
    is set."""

    refs: tuple[Ref, ...]
    functions: tuple[str, ...]  # upper case, '_xlfn.' removed
    dynamic: bool  # INDIRECT, OFFSET or unknown function present
    volatile: bool
    r1c1: str
    error: str | None = None  # set (and refs empty) when the text could not be parsed
    # Diagnostics only: no part in equality or hashing, so a 1.0.0 value still compares as it did.
    # dynamic_kinds: UnresolvedItem.kind values plus unbounded_reference.
    dynamic_kinds: tuple[str, ...] = field(default=(), compare=False)
    error_code: str | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class LookupUse:
    """How a formula looks values up: from which key range into which range."""

    function: str  # VLOOKUP, XLOOKUP, INDEX/MATCH, SUMIFS, COUNTIFS, SUMPRODUCT
    key: Ref | None  # lookup value reference
    lookup_range: Ref | None  # where the key is searched
    result_range: Ref | None  # what is returned or aggregated
    criteria: tuple[tuple[Ref, Ref | None], ...] = ()  # (criteria range, criterion ref) for *IFS


@runtime_checkable
class FormulaParser(Protocol):
    """W1. Never raises on malformed input."""

    def parse(self, formula: str, ctx: FormulaContext) -> ParsedFormula: ...

    def lookup_signature(self, parsed: ParsedFormula) -> LookupUse | None: ...


@dataclass(frozen=True, slots=True)
class WorkbookRef:
    """A workbook given to the graph builder."""

    file_id: str
    path: Path
    version_id: str | None = None


@dataclass(frozen=True, slots=True)
class Region:
    """A node or query result of the graph: a range in a workbook, with its formula if any."""

    file_id: str
    sheet: str
    range: str
    formula_r1c1: str | None = None
    depth: int = 0
    unresolved: bool = False


@dataclass(frozen=True, slots=True)
class Mismatch:
    """A cell whose precedents differ between the graph and an engine."""

    sheet: str
    cell: str
    ours: tuple[str, ...]
    engine: tuple[str, ...]


@runtime_checkable
class DependencyGraph(Protocol):
    """W3. Built once per set of workbook versions; queries are fast (100 ms transitive)."""

    @classmethod
    def build(cls, workbooks: Sequence[WorkbookRef]) -> DependencyGraph: ...

    def precedents(self, file_id: str, sheet: str, ref: str, transitive: bool = False) -> list[Region]: ...

    def dependents(self, file_id: str, sheet: str, ref: str, transitive: bool = True) -> list[Region]: ...

    def unresolved(self) -> list[Region]: ...

    def to_summary(self, file_id: str | None = None) -> DependencySummary:
        """Summary of one workbook of the graph (default: the first)."""
        ...

    def verify(self, tracer: PrecedentTracer, sample: Sequence[tuple[str, str]]) -> list[Mismatch]:
        """Verify sampled cells of the first workbook."""
        ...

    def verify_book(
        self, file_id: str, tracer: PrecedentTracer, sample: Sequence[tuple[str, str]]
    ) -> list[Mismatch]: ...


# ===========================================================================
# Rules (W2)  -  desk/model/rules.py
# ===========================================================================


@dataclass(frozen=True, slots=True)
class RuleResult:
    """One rule checked against one set of sources."""

    rule_id: str
    ok: bool
    support: Support
    violations: tuple[RuleViolation, ...]


@runtime_checkable
class RuleEvaluator(Protocol):
    """W2. Safe expression evaluator over named columns; no Python eval."""

    def check(
        self,
        rule: Rule,
        sources: Mapping[str, CellSource],  # file_id -> source; cross-workbook rules take several
        model: WorkbookModel,
        values: RecalcResult | None = None,
        *,
        models: Mapping[str, WorkbookModel] | None = None,  # linked workbooks, for cross-workbook kinds
        previous: Mapping[str, CellSource] | None = None,  # prior version, for status_transition
        previous_model: WorkbookModel | None = None,
    ) -> RuleResult: ...

    def check_all(
        self,
        rules: Sequence[Rule],
        sources: Mapping[str, CellSource],
        model: WorkbookModel,
        values: RecalcResult | None = None,
        *,
        models: Mapping[str, WorkbookModel] | None = None,
        previous: Mapping[str, CellSource] | None = None,
        previous_model: WorkbookModel | None = None,
    ) -> list[RuleResult]: ...

    def compare(
        self, rules: Sequence[Rule], before: Sequence[RuleResult], after: Sequence[RuleResult]
    ) -> RuleResults:
        """Split into held, newly_violated, newly_satisfied, pre_existing (with effects set)."""
        ...

    def validate_expression(self, expression: str, columns: Iterable[str]) -> None:
        """Raise ValueError for a malformed expression or unknown column (rejected at load)."""
        ...


# ===========================================================================
# Model store (W7), impact (W8), diff (X4)
# ===========================================================================


@dataclass(frozen=True, slots=True)
class ItemRef:
    """A reviewable model item."""

    entity: Literal["table", "column", "key", "link", "rule", "unresolved"]
    id: str
    table_id: str | None = None


@runtime_checkable
class ModelStore(Protocol):
    """W7. Every state change is appended to the audit log."""

    def save(self, file_id: str, file_version: str, model: WorkbookModel) -> str:
        """Store a model version; returns its id. Row-only changes create no new version."""
        ...

    def get(self, file_id: str, at_version: str | None = None) -> WorkbookModel | None: ...

    def review(
        self, model_version_id: str, item: ItemRef, status: ItemStatus, by: Actor, note: str | None = None
    ) -> WorkbookModel:
        """confirm / reject / waive (status) an item; returns the updated model."""
        ...

    def diff(self, a: WorkbookModel, b: WorkbookModel) -> ModelDiff: ...

    def classify(self, diff: ModelDiff) -> Literal["rows_only", "additive", "structural"]: ...


@runtime_checkable
class ImpactAnalyzer(Protocol):
    """W8. Everything a change set affects, everywhere."""

    def analyze(
        self,
        ops: Sequence[Op],
        base_files: Mapping[str, Path],  # file_id -> local copy of the base version (and linked workbooks)
        models: Mapping[str, WorkbookModel],  # file_id -> model of that base version
        desk_id: str,
        change_set_id: str | None = None,
    ) -> ImpactReport:
        """Raises instead of returning a report when there is nothing to report: ImpactRefused (the
        resolver's issues, a patch refusal, base_version_mismatch, unknown_file, workbook_not_onboarded,
        op_not_allowed for file operations only), ImpactLimitExceeded (impact_limit_exceeded) or ImpactError
        (recalc_failed). ``models`` holds a model for every file in ``base_files``. An engine that cannot run
        is a warning in ``reasons`` (engine_unavailable); ``ImpactReport.engines`` lists only engines that
        ran."""
        ...


@dataclass(frozen=True, slots=True)
class Diff:
    """X4 diff of two workbook versions."""

    direct: tuple[CellDiff, ...]
    ripple: tuple[CellDiff, ...]
    format_only: tuple[CellDiff, ...]
    added: tuple[CellDiff, ...]
    removed: tuple[CellDiff, ...]
    parts_changed: tuple[str, ...]
    lookalikes: tuple[CellDiff, ...]


@runtime_checkable
class Differ(Protocol):
    """X4. Keyed tables align by key."""

    def diff(
        self,
        before: Path,
        after: Path,
        recalc_before: RecalcResult | None = None,
        recalc_after: RecalcResult | None = None,
        model: WorkbookModel | None = None,
    ) -> Diff: ...


# ===========================================================================
# Storage (S1, S2, S3)  -  desk/store/{queue,evidence,audit}.py
# ===========================================================================


@dataclass(frozen=True, slots=True)
class EvidenceStat:
    """Facts about a stored object."""

    sha256: str
    size: int
    kind: str
    stored_at: dt.datetime


@runtime_checkable
class EvidenceStore(Protocol):
    """S2. Content-addressed; never overwrites or deletes."""

    def put(self, data: bytes | Path, kind: str) -> str:
        """Store and return the sha256; identical content is stored once."""
        ...

    def get(self, sha256: str) -> bytes: ...

    def open(self, sha256: str) -> BinaryIO: ...

    def exists(self, sha256: str) -> bool: ...

    def stat(self, sha256: str) -> EvidenceStat: ...


@dataclass(frozen=True, slots=True)
class ChainVerification:
    """S3 verify result."""

    ok: bool
    checked: int
    first_bad_seq: int | None = None


@runtime_checkable
class AuditLog(Protocol):
    """S3. Append-only, hash-linked."""

    def append(self, event: Event) -> int: ...

    def verify(self, from_seq: int = 1, to_seq: int | None = None) -> ChainVerification: ...

    def checkpoint(self) -> Checkpoint: ...


@dataclass(frozen=True, slots=True)
class Job:
    """A claimed queue job."""

    id: int
    kind: str
    desk_id: str | None
    payload: Mapping[str, Any]
    priority: int
    attempts: int
    lease_until: dt.datetime


@runtime_checkable
class Queue(Protocol):
    """S1 work queue on PostgreSQL (FOR UPDATE SKIP LOCKED)."""

    def enqueue(
        self,
        kind: str,
        payload: Mapping[str, Any],
        desk: str | None,
        priority: int = 5,
        dedupe_key: str | None = None,
    ) -> int | None:
        """Returns the job id, or None when dedupe_key already queued. ``priority`` 0-9, lower runs first
        (like WorkItem.priority); the database refuses other values."""
        ...

    def claim(self, kinds: Sequence[str], worker: str, lease_s: float = 300.0) -> Job | None: ...

    def heartbeat(self, job_id: int, worker: str, lease_s: float = 300.0) -> bool:
        """Extend the lease of a job this worker holds; False when the lease was lost."""
        ...

    def complete(self, job_id: int, *, worker: str | None = None) -> None:
        """With ``worker``, refuses (LeaseLost) when another worker took the job after its lease expired."""
        ...

    def fail(
        self,
        job_id: int,
        error: str,
        retry_in_s: float | None = None,
        *,
        worker: str | None = None,
        permanent: bool = False,
    ) -> None: ...

    def park(
        self,
        job_id: int,
        until: dt.datetime | None = None,
        event: str | None = None,
        *,
        worker: str | None = None,
    ) -> None: ...

    def signal(self, event: str, desk: str | None) -> int:
        """Resume jobs parked on ``event`` for ``desk``; returns how many."""
        ...


# ===========================================================================
# Models and readers (L1, P1, P2)  -  desk/llm/, desk/pdf/
# ===========================================================================


@dataclass(frozen=True, slots=True)
class StepSpec:
    """A one-shot, schema-constrained model step (L1 level of work)."""

    name: str  # e.g. classify_document, map_fields, phrase_rule, check_values
    ladder: tuple[ModelAlias, ...]  # escalation order, e.g. (fast, build); then a person
    schema: Mapping[str, Any]  # JSON Schema of the output
    system: str
    prompt_version: str


@dataclass(frozen=True, slots=True)
class StepResult:
    """Result of run_step."""

    output: Mapping[str, Any]
    model: ModelInfo
    tokens_in: int
    tokens_out: int
    attempts: int


@runtime_checkable
class ModelClient(Protocol):
    """L1. OpenAI-compatible, JSON-schema response format, temperature 0, no tools."""

    def json(
        self,
        alias: ModelAlias,
        system: str,
        user: str,
        schema: Mapping[str, Any],
        images: Sequence[bytes] | None = None,
        *,
        desk_id: str | None = None,
        step: str | None = None,
        item: str | None = None,
    ) -> tuple[Mapping[str, Any], ModelInfo, int, int]:
        """(output, model, tokens_in, tokens_out). Raises ModelOutputInvalid on schema failure."""
        ...

    def run_step(
        self,
        step: StepSpec,
        inputs: Mapping[str, Any],
        *,
        desk_id: str | None = None,
        item: str | None = None,
    ) -> StepResult:
        """Validate, retry once, then escalate along the ladder; raise NeedsPerson at the end."""
        ...


@dataclass(frozen=True, slots=True)
class Word:
    """A word on a page with its box (normalised page coordinates)."""

    text: str
    box: Box


@dataclass(frozen=True, slots=True)
class PageRead:
    """One reader's reading of a page."""

    reader: ReaderInfo
    words: tuple[Word, ...]
    text: str  # logical-order text


@dataclass(frozen=True, slots=True)
class GateResult:
    """P1 text-layer gate.

    ``trust`` is defence in depth, never sufficient on its own: ``basis`` says the text layer passed
    the gate, not that a person sees those words. Model input from a text layer must first be
    cross-checked against an independent reading of the rendered page (P3)."""

    trust: bool
    reasons: tuple[str, ...]
    basis: Literal["text_layer_gated"] = "text_layer_gated"


@runtime_checkable
class Reader(Protocol):
    """P2 reader adapter (PaddleOCR-VL, Qwen-VL, ABBYY, Tesseract). A model's confidence is ignored."""

    info: ReaderInfo

    def read_page(self, image: bytes, lang_hint: Sequence[Lang] = ()) -> PageRead: ...

    def read_fields(self, image: bytes, schema: Mapping[str, Any]) -> Mapping[str, Any]:
        """Vision-language readers only; others raise NotImplementedError."""
        ...

    def read_crop(self, image: bytes, lang_hint: Sequence[Lang] = ()) -> str: ...


# ===========================================================================
# Library (NC1)  -  desk/nc/client.py, provision.py
# ===========================================================================


@dataclass(frozen=True, slots=True)
class LibraryStat:
    """A library node as seen by one account."""

    path: str
    nc_file_id: int  # the library's node id for any backend (Nextcloud file id, or library_nodes id)
    is_folder: bool
    etag: str
    size: int
    modified_at: dt.datetime
    media_type: str | None
    locked_by: str | None = None


@dataclass(frozen=True, slots=True)
class LibraryVersion:
    """A stored Nextcloud version."""

    version: str
    size: int
    modified_at: dt.datetime
    label: str | None = None


@runtime_checkable
class LibraryClient(Protocol):
    """NC1. Used only inside the Desk service, never exposed to bots. Writes go through the applier
    account and only for approved change sets.

    SECURITY (mandatory for every implementation): schema validation of a LibraryPath or FileName is
    not the security boundary. Every method that takes a path must first call ``resolve_in_folder`` (or
    do exactly what it documents) on the joined path, at the moment of use, and work only on the result.
    Never pass a caller-supplied string to WebDAV/OCS unresolved, and never build a path by string
    concatenation without re-resolving it."""

    def resolve_in_folder(self, folder_root: str, relative: str | None) -> str:
        """Canonicalise ``folder_root`` + ``relative`` and return the absolute Nextcloud path.

        Must: reject (PathOutsideFolder) anything that is not a valid LibraryPath (re-validate: NFC,
        no '.', '..' or empty segment, no backslash, control or bidi-control character, length limits);
        percent-decode nothing twice; resolve the result against the server's own view of the folder
        (following no symlinks or mounts out of it); and check the canonical result equals the
        canonical root or starts with root + '/'. Raises PathOutsideFolder otherwise."""
        ...

    def stat(self, path: str) -> LibraryStat: ...

    def list(self, path: str, depth: int = 1) -> list[LibraryStat]: ...

    def download(self, path: str) -> bytes: ...

    def versions(self, path: str) -> list[LibraryVersion]: ...

    def download_version(self, path: str, version: str) -> bytes: ...

    def upload(self, path: str, data: bytes, if_match_etag: str | None) -> LibraryStat:
        """Raises LibraryConflict on a stale ETag, LibraryLocked when locked by someone else."""
        ...

    def lock(self, path: str) -> None: ...

    def unlock(self, path: str) -> None: ...

    def set_version_label(self, path: str, version: str, label: str) -> None: ...

    def notify(self, user: str, subject: str, message: str, link: str | None = None) -> None: ...

    def move(self, path: str, to_path: str) -> LibraryStat: ...

    def tag(self, path: str, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None: ...

    def editing_sessions(self, path: str) -> int: ...


@runtime_checkable
class ChangeSetApplier(Protocol):
    """C4: applies an approved change set to the library through the applier account. Lives in
    desk/apply/applier.py.

    SECURITY (mandatory): for every file op (add_file, move, rename, tag) and every touched file, the
    applier resolves the destination with ``LibraryClient.resolve_in_folder`` against the attached
    folder's root at apply time (not at proposal time), and refuses the whole change set with
    PathOutsideFolder if any destination escapes it. The on-behalf-of person and instruction quotes
    come only from stored records (ChangeSet.on_behalf_of, ChangeSet.instructions), never from the
    bot's draft. A folder attached read-only (DeskFolder.access == "read") is never written: any change
    set touching it is refused.

    SEPARATION OF DUTIES (mandatory, enforced at proposal and again at approval):
    - InstructionEvidence.work_item_id is accepted only for a work item currently claimed by the
      proposing AI employee in this desk; InstructionEvidence.decision_id only for an answered decision
      of this desk that belongs to that work item (or was raised by that employee's ask_human).
      Otherwise the draft is refused with instruction_not_found.
    - Barred from approving a change set: its maker, ChangeSet.on_behalf_of, and every person in
      ChangeSet.instructions[].by. A person who supplied a value cannot also be the one who approves it.
      If that leaves no eligible approver, the decision goes to the desk's escalation approvers."""

    def apply(self, change_set: ChangeSet) -> list[AppliedFile]:
        """Lock, re-check base versions, patch, prove and upload; returns per-file results.
        Raises PathOutsideFolder, LibraryConflict, LibraryLocked or PatchRefused."""
        ...


@dataclass(frozen=True, slots=True)
class FolderAccess:
    """DK1/NC1: the result of checking a folder AS THE CALLING USER. ``nc_file_id`` and ``storage_id``
    pin the exact folder that was checked; every later grant and access uses them, never the path."""

    nc_file_id: int
    storage_id: str
    owner: str
    can_read: bool
    can_write: bool
    can_share: bool


@runtime_checkable
class LibraryProvisioner(Protocol):
    """NC1 provisioning calls (admin credential), used by DK2.

    SECURITY (mandatory) for attaching an existing folder (AttachFolderRequest.path, DeskCreate.attach_path):

    1. Call ``user_folder_access`` with the requesting user's own delegated token, never with the admin,
       read or applier account. Refuse with FolderAccessDenied if it returns None or ``can_read`` is False.
    2. Pin the folder: store ``FolderAccess.nc_file_id`` and ``storage_id`` in DeskFolder and pass the
       file id (never the user-relative path) to ``set_acl``. Resolve all later library access for that
       folder by file id. Refuse the attach if the id cannot be pinned.
    3. Never grant more than the user has: the desk's applier account may get write only if
       ``can_write`` is True; otherwise the folder is attached read-only (DeskFolder.access = "read") and
       every change set touching it is refused. Share/reshare is granted only if ``can_share`` is True,
       and service accounts never need it. The read account gets read only."""

    def user_folder_access(self, user_token: str, path: str) -> FolderAccess | None:
        """The permissions the user owning ``user_token`` (their own OIDC/Nextcloud credential, acting as
        that user) holds on the folder at ``path`` (relative to that user's root, a LibraryPath), with the
        folder's pinned id. None for a folder that does not exist or that the user cannot see, so
        existence is not disclosed."""
        ...

    def create_team_folder(self, name: str, quota_bytes: int | None = None) -> int: ...

    def set_acl(self, nc_file_id: int, principal: str, read: bool, write: bool, share: bool = False) -> None:
        """Grant ``principal`` access to the folder pinned by ``nc_file_id``. Callers must never pass
        write/share beyond what ``user_folder_access`` returned for the attaching user."""
        ...

    def create_service_account(self, name: str, display_name: str) -> str: ...

    def create_app_password(self, account: str) -> str: ...

    def list_shares_with(self, account: str) -> list[str]: ...


# ===========================================================================
# Identity (contract 1.1.0: ID1 local backend now, OidcIdentity later)  -  desk/identity/{base,local}.py
# ===========================================================================


@dataclass(frozen=True, slots=True)
class Session:
    """What a request handler learns about the signed-in caller: nothing else. ``sub`` and ``groups`` are what
    the handler passes to ``desk.store.models.acting_as`` for the transaction (S1 change 4): row-level
    security keys on them, and they come only from the resolved session, never from request input."""

    sub: str  # internal subject id usr_...; never changes, external identities are linked to it
    groups: tuple[str, ...]  # group ids grp_... (local groups; directory groups mapped to them later)
    display_name: str
    locale: Lang
    is_admin: bool  # instance admin: accounts, feedback, health; desk content only as a member
    session_id: str = ""  # public handle ses_...; never the cookie
    expires_at: dt.datetime | None = None  # the earlier of the idle and the absolute expiry


@dataclass(frozen=True, slots=True)
class NewSession:
    """A session just created. ``cookie`` is the secret: it goes only into the Set-Cookie header of the
    sign-in answer (__Host-office_session) and is never logged, stored (only its SHA-256 is) or returned in
    a body."""

    session: Session
    cookie: str = field(repr=False)


@runtime_checkable
class Identity(Protocol):
    """Who people are. ``LocalIdentity`` (ID1: accounts, argon2id hashes, sessions, local groups) in the
    one-package edition; ``OidcIdentity`` (Keycloak federating Active Directory) in phase 3. Both must pass
    ``tests/identity_conformance.py``. Code outside ``desk/runtime.py`` imports only this protocol.

    Every person has an internal subject id (``usr_...``) assigned at creation that never changes; external
    identities are linked to it (``identity_links``, ``User.external_identities``). Approvals, decisions and
    the audit chain store the internal id, so a hash-linked chain never needs rewriting.

    SECURITY (mandatory for every implementation):
    - Sessions are 32 random bytes; only their SHA-256 is stored. They end after 12 hours without use and 7
      days at most. A disabled user's sessions stop at once (``session_resolve`` returns None).
    - A wrong password, an unknown user and a disabled account raise the same AuthenticationFailed; ten
      failures per address in 15 minutes raise TooManyAttempts until the window passes.
    - Passwords, hashes and cookies never appear in a log, an event, an error message or an API body."""

    def authenticate(self, username: str, password: str, *, address: str | None = None) -> str:
        """The subject id for a correct user name and password. Raises AuthenticationFailed or
        TooManyAttempts; a backend without passwords (OIDC) raises NotInThisEdition."""
        ...

    def session_create(
        self, sub: str, *, client: str | None = None, address: str | None = None
    ) -> NewSession:
        """Start a session for ``sub`` (after ``authenticate``, or after an OIDC callback)."""
        ...

    def session_resolve(self, cookie: str) -> Session | None:
        """The session behind a cookie value; None when unknown, expired, revoked or the user is disabled.
        Extends the idle expiry."""
        ...

    def session_revoke(self, session_id: str, *, sub: str | None = None) -> bool:
        """End a session by its public handle; with ``sub``, only one of that user's sessions. True if one
        ended."""
        ...

    def sessions(self, sub: str) -> list[AuthSession]:
        """The user's live sessions (public handles only)."""
        ...

    def get(self, sub: str) -> User | None:
        """An account by subject id (never with a password or hash)."""
        ...

    def search(self, q: str, limit: int = 20, kinds: Sequence[PrincipalKind] = ()) -> list[Principal]:
        """People and groups whose name, user name or e-mail contains ``q`` (directory picker)."""
        ...


@runtime_checkable
class IdentityAdmin(Protocol):
    """Account administration that only the local backend offers (instance admins, ``desk admin`` CLI). With
    OIDC accounts and groups are managed in the directory and these calls raise NotInThisEdition."""

    def list_users(
        self,
        q: str | None = None,
        *,
        include_disabled: bool = True,
        cursor: str | None = None,
        limit: int = 50,
    ) -> UserPage: ...

    def create_user(self, req: UserCreate) -> User:
        """Assigns the internal subject id. Raises PasswordRejected (password_policy) or DeskError
        (name_conflict)."""
        ...

    def update_user(self, sub: str, req: UserUpdate) -> User:
        """Disabling or a password reset ends every session of the user at once."""
        ...

    def change_password(self, sub: str, current: str, new: str) -> None:
        """The user's own change: checks ``current``; ends the user's other sessions."""
        ...

    def list_groups(
        self, q: str | None = None, *, cursor: str | None = None, limit: int = 50
    ) -> GroupPage: ...

    def create_group(self, req: GroupCreate) -> Group: ...

    def set_group_members(self, group_id: str, members: Sequence[str]) -> Group: ...

    def link_external(self, sub: str, provider: str, subject: str) -> User:
        """Link an external identity to an internal subject id (MG1 fills identity_links this way)."""
        ...
