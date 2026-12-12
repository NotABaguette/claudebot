"""W8 impact analysis: everything a change set affects, everywhere, before anyone is asked to approve.

``ChangeImpactAnalyzer.analyze(ops, base_files, models, desk_id, change_set_id)`` implements
:class:`desk.interfaces.ImpactAnalyzer` and returns an :class:`~desk.types.ImpactReport`.
``analyze_detailed`` returns the same report inside an :class:`ImpactAnalysis` with what the contract
has no place for (resolved operations, hygiene results, engines that could not run, timings).

What it does, in order
----------------------
1. **Resolve** (X6 ``resolve_path``) the cell operations of every changed workbook against its model.
   Anything the resolver refuses raises :class:`ImpactRefused` with the resolver's issues; nothing is
   analysed. A base file whose bytes are not the version its model describes is refused
   (``base_version_mismatch``).
2. **Patch copies** (X2 ``apply_cell_ops``) in a private temporary directory, under the workbook's
   own file name so external links between the copies resolve. The directory is always removed,
   whatever happens. **Hygiene** (X6 ``check_hygiene``, with its part allowlist) runs on every patched
   copy; a failing rule makes the report blocking.
3. **Recalculate** the base set and the patched set (every changed workbook with every linked workbook
   given in ``base_files``) with every configured engine (X3: LibreOffice and Aspose.Cells by default),
   before and after in parallel. An engine that is not available is recorded in ``reasons`` (a
   ``recalc_failed`` warning with ``params.cause = "unavailable"``) and in ``ImpactAnalysis``; the
   report's ``engines`` lists only engines that really ran, and ``engines_agree`` then means "no
   disagreement among the engines that ran" (CHANGES.md, X3 change 1). With no engine at all the
   analysis raises :class:`ImpactError`: values are never taken from a file's cache and presented as
   recalculated.
4. **Dependents** (W3 ``FormulaDependencyGraph`` of the patched set, across workbooks): every formula
   cell that reads a written cell, transitively, plus the formula cells filled down into appended rows.
   Each gets its before and after value per engine, grouped by workbook and sheet. Values that moved
   although the graph does not reach them (X4 ripples outside the dependents: volatile functions, a
   stale link) are listed too, so the reviewer sees every value that moves.
5. **Rules** (W2 ``RuleEngine``): every rule of every workbook in the set is checked before and after
   (``models=`` for cross-workbook rules, ``previous=`` for status transitions) and split by
   ``compare`` into held, newly violated, newly satisfied and pre-existing.
6. **Formula integrity**: no formula replaced (X4 direct changes and the resolved writes); calculated
   columns still uniform (an appended row carries every formula of its style row, a write keeps its
   column's formula); aggregation ranges cover appended rows (any formula in any workbook of the set
   whose range starts at or above the table's first data row and ends at or after it but before the
   first appended row: the short ``SUM`` case and lookups over a fixed range); no reference to an
   empty or removed area (a dependent of a cell the change empties, a new ``#REF!``); no new error
   value anywhere (every formula cell of every workbook, every engine).
7. **Unresolved**: every unresolved item of the models and of the graph that the change can reach (the
   item's reach meets a written or dependent cell, the item's cell is a dependent, or the graph reaches
   a region only through a dynamic edge, e.g. ``INDIRECT``). Any of them marks the change
   ``unresolved_reached``.
8. **Engine disagreements** (X3 ``compare``) per cell when two engines ran, and cells no engine could
   compute.

The report is deterministic: its id is a hash of the inputs, every list is sorted, and the clock is
injectable. Work is bounded by :class:`ImpactLimits` (operations, files, cells written, dependent cells,
listed cells, issues, graph queries) and a time budget; going past one raises
:class:`ImpactLimitExceeded` (``file_too_large`` with ``params.limit`` naming the bound until the
``impact_limit_exceeded`` code proposed in ``office/contracts/CHANGES.md`` is accepted). Listing limits
do not raise: groups say ``truncated`` and keep their full ``count``.

Blocking: a newly violated confirmed rule, a new error value, a replaced formula, a failed hygiene rule.
Everything else (unconfirmed-rule warnings, aggregation coverage, uniformity, references to empty areas,
unresolved items, engine disagreements, uncomputed cells, an engine that could not run) is a warning
in ``reasons`` for the tiering step.

Not built: Aspose values on this machine (no library or licence; the two-engine path is tested with
X3's fake Aspose), a status-transition support for the base version (W8 has no version before the
base, so ``support_before`` of a transition rule is W2's 0/0), and an exact "which changed cell reaches
this unresolved item" for items found through the graph (all written cells are listed).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import shutil
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from desk.interfaces import CellKey, DeskError, PatchRefused, RecalcResult, Recalculator, Region
from desk.model.graph import BookCells, FormulaDependencyGraph, GraphError, GraphLimits
from desk.model.graph import parse_range as graph_range
from desk.model.rules import RuleEngine, RuleError
from desk.types import (
    AppendRowOp,
    AppendRowsOp,
    CellAddress,
    CellValue,
    DependentCell,
    DependentGroup,
    DirectChange,
    EmptyValue,
    EngineDisagreement,
    EngineValue,
    ErrorValue,
    ExcelError,
    HygieneResult,
    ImpactReport,
    ImpactSummary,
    IntegrityIssue,
    IntegrityResult,
    MessageTemplate,
    NumberValue,
    Op,
    RangeAddress,
    Reason,
    ReasonCode,
    ResolvedOp,
    RuleOutcome,
    RuleResults,
    SetCellOp,
    TableModel,
    TextValue,
    UnresolvedItem,
    UnresolvedReach,
    UpdateRowOp,
    WorkbookModel,
    WriteCellOp,
)
from desk.xlsx.diff import CellChange, CellDiffResult, DiffError
from desk.xlsx.diff import diff as cell_diff
from desk.xlsx.hygiene import check_hygiene
from desk.xlsx.patcher import apply_cell_ops
from desk.xlsx.reader import (
    ReadCell,
    as_cell_source,
    cell_ref,
    col_index,
    col_letter,
    parse_cell,
    read_cells,
    read_structure,
    to_cell_value,
)
from desk.xlsx.recalc import EngineUnavailable, RecalcError, same_value
from desk.xlsx.recalc import compare as engine_compare
from desk.xlsx.resolve import ResolveOptions, resolve_path

__all__ = [
    "ChangeImpactAnalyzer",
    "ImpactAnalysis",
    "ImpactError",
    "ImpactLimitExceeded",
    "ImpactLimits",
    "ImpactRefused",
    "analyze",
    "default_engines",
]

# Until CHANGES.md "W8 change 1" is accepted a limit error carries file_too_large with params.limit.
_LIMIT_CODE = ReasonCode.file_too_large
_COMPONENT = "w8_impact"
_OPS = TypeAdapter(list[Op])
_EMPTY = EmptyValue(type="empty")

INTEGRITY_CHECKS = (
    "no_formula_replaced",
    "uniformity_kept",
    "aggregation_covers_rows",
    "no_reference_to_empty",
    "no_new_error_value",
)
_INTEGRITY_CODE = {
    "no_formula_replaced": ReasonCode.formula_replaced,
    "uniformity_kept": ReasonCode.uniformity_broken,
    "aggregation_covers_rows": ReasonCode.aggregation_not_covering,
    "no_reference_to_empty": ReasonCode.reference_to_empty,
    "no_new_error_value": ReasonCode.new_error_value,
}
_BLOCKING_INTEGRITY = frozenset({"no_formula_replaced", "no_new_error_value"})
_HYGIENE_CODE = {
    "protection_unchanged": ReasonCode.protection_changed,
    "no_new_external_links": ReasonCode.new_external_link,
    "no_new_macros": ReasonCode.new_macro,
    "no_new_volatile_functions": ReasonCode.new_volatile_function,
    "no_data_leaking_functions": ReasonCode.data_leaking_function,
    "defined_names_intact": ReasonCode.defined_names_changed,
}
_ENGINE_ORDER = {"libreoffice": 0, "aspose": 1}

# ===========================================================================
# Errors, limits, result
# ===========================================================================


class ImpactError(DeskError):
    """The analysis could not be completed (no engine ran, a rule could not be evaluated ...)."""


class ImpactRefused(ImpactError):
    """The operations were refused before any analysis (resolver issues, patcher refusal, wrong base).
    ``issues`` holds every issue; ``reason`` is the first."""

    def __init__(self, issues: Sequence[Reason]) -> None:
        super().__init__(issues[0])
        self.issues: tuple[Reason, ...] = tuple(issues)


class ImpactLimitExceeded(ImpactError):
    """A bound of :class:`ImpactLimits` (or the time budget) was exceeded; nothing is reported."""


def _limit(name: str, value: float, maximum: float) -> ImpactLimitExceeded:
    return ImpactLimitExceeded(
        Reason(
            code=_LIMIT_CODE,
            message=f"impact analysis limit {name} exceeded ({value} > {maximum})",
            params={"limit": name, "value": _scalar(value), "max": _scalar(maximum), "component": _COMPONENT},
        )
    )


def _scalar(x: float) -> int | str:
    return x if isinstance(x, int) else str(x)


def _error(message: str, code: ReasonCode = ReasonCode.recalc_failed, **params: Any) -> ImpactError:
    return ImpactError(Reason(code=code, message=message[:2000], params={"component": _COMPONENT, **params}))


@dataclass(frozen=True, slots=True)
class ImpactLimits:
    """Bounds on one analysis. Hard bounds raise :class:`ImpactLimitExceeded`; listing bounds truncate."""

    max_ops: int = 2_000
    max_files: int = 16  # changed and linked workbooks together
    max_direct_cells: int = 500_000  # input cells written
    max_cells_read: int = 10_000_000  # cells held while reading the workbooks (both versions)
    max_dependent_cells: int = 5_000_000  # dependent formula cells counted
    max_listed_cells: int = 50_000  # dependent cells listed in the report, all groups together
    max_listed_per_group: int = 20_000
    max_integrity_issues: int = 1_000  # issues listed per check (the reason carries the full count)
    max_unresolved: int = 500
    max_disagreements: int = 10_000
    max_uncomputed: int = 10_000
    max_coverage_cells: int = 500_000  # formula cells checked one by one for aggregation coverage
    time_budget_s: float = 600.0  # whole analysis, recalculation included
    recalc_timeout_s: float = 300.0  # one engine run (bounded by what is left of the budget)
    graph: GraphLimits | None = None


DEFAULT_LIMITS = ImpactLimits()


@dataclass(frozen=True, slots=True)
class ImpactAnalysis:
    """The report plus what the contract has no place for."""

    report: ImpactReport
    resolved: Mapping[str, tuple[ResolvedOp, ...]]  # file_id -> resolved ops
    hygiene: Mapping[str, tuple[HygieneResult, ...]]  # file_id -> results on the patched copy
    engines_run: tuple[str, ...]
    engines_unavailable: Mapping[str, str]  # engine -> why it could not run
    engine_failures: Mapping[str, str]  # engine -> error of a run that failed
    moved_outside_graph: tuple[CellAddress, ...]  # moved formula cells the graph does not reach
    file_ops_skipped: tuple[int, ...]  # op indexes of file operations (no cell impact)
    integrity_counts: Mapping[str, int]  # check -> issues found (listed or not)
    timings: Mapping[str, float] = field(default_factory=dict)


# ===========================================================================
# Small helpers
# ===========================================================================


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _norm(name: str) -> str:
    return name.casefold()


def _rc(ref: str) -> tuple[int, int]:
    return parse_cell(ref)


def _is_blank(v: CellValue | None) -> bool:
    return v is None or isinstance(v, EmptyValue) or (isinstance(v, TextValue) and v.value == "")


def _is_error(v: CellValue | None) -> bool:
    return isinstance(v, ErrorValue)


def _key_value(v: CellValue | None) -> str | int | None:
    if isinstance(v, NumberValue):
        d = v.value
        if d == d.to_integral_value():
            return int(d)
        return format(d.normalize(), "f")
    if v is None or isinstance(v, EmptyValue):
        return None
    return str(getattr(v, "value", ""))[:500]


def _cells_of(rect: tuple[int, int, int, int]) -> Iterable[tuple[int, int]]:
    r1, c1, r2, c2 = rect
    for c in range(c1, c2 + 1):
        for r in range(r1, r2 + 1):
            yield r, c


def _first_in_text(hits: list[tuple[Region, int]], formula: str | None) -> tuple[Region, int]:
    """The hit whose range is written first in the formula (the graph returns reads in its own order)."""
    if not formula or len(hits) == 1:
        return hits[0]
    text = formula.replace("$", "").upper()

    def pos(h: tuple[Region, int]) -> int:
        i = text.find(h[0].range.upper())
        return i if i >= 0 else len(text)

    return min(hits, key=pos)


def _rects_meet(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def default_engines() -> list[Recalculator]:
    """LibreOffice and Aspose.Cells, in that order (the first that runs is the primary engine)."""
    from desk.xlsx.recalc import AsposeRecalculator, LibreOfficeRecalculator

    return [LibreOfficeRecalculator(), AsposeRecalculator()]


def _engine_name(engine: Any) -> str:
    return str(getattr(engine, "engine", type(engine).__name__))


def _unavailable_reason(engine: Any) -> str | None:
    """Why an engine cannot run, or None when it may (only a run proves it)."""
    avail = getattr(engine, "available", None)
    if avail is None:
        return None
    try:
        if avail():
            return None
    except Exception as exc:  # pragma: no cover - defensive: a probe that crashes counts as unavailable
        return f"availability probe failed: {exc}"
    why = getattr(engine, "unavailable_reason", None)
    text = why() if callable(why) else None
    return text or "not installed"


# ===========================================================================
# Workbook cells held during one analysis
# ===========================================================================


class _Book:
    """One version of one workbook as read once with X1: every cell (bounded), formulas, structure."""

    def __init__(self, file_id: str, name: str, path: Path, budget: list[int]) -> None:
        self.file_id = file_id
        self.name = name
        self.path = path
        self.structure = read_structure(path)
        self.cells: list[ReadCell] = []
        self.by_pos: dict[tuple[str, int, int], ReadCell] = {}
        for c in read_cells(path, r1c1=True, ranges=False):
            budget[0] += 1
            if budget[0] > budget[1]:
                raise _limit("max_cells_read", budget[0], budget[1])
            self.cells.append(c)
            self.by_pos[(c.sheet, c.row, c.col)] = c

    def cell(self, sheet: str, ref: str) -> ReadCell | None:
        r, c = _rc(ref)
        return self.by_pos.get((sheet, r, c))

    def value(self, sheet: str, row: int, col: int) -> CellValue:
        rec = self.by_pos.get((sheet, row, col))
        return to_cell_value(rec) if rec is not None else _EMPTY

    def formula(self, sheet: str, row: int, col: int) -> tuple[str | None, str | None]:
        rec = self.by_pos.get((sheet, row, col))
        if rec is None:
            return None, None
        return rec.formula, rec.formula_r1c1


class _Tables:
    """Locate the model table and column of a cell (data rows extended by appended rows)."""

    def __init__(self, model: WorkbookModel, extra_rows: Mapping[str, int]) -> None:
        self._by_sheet: dict[str, list[tuple[TableModel, int, dict[int, str]]]] = {}
        for t in model.tables:
            last = t.last_data_row + extra_rows.get(t.id, 0)
            cols = {col_index(c.letter): c.id for c in t.columns}
            self._by_sheet.setdefault(t.sheet, []).append((t, last, cols))

    def locate(self, sheet: str, row: int, col: int) -> tuple[TableModel, str] | None:
        for t, last, cols in self._by_sheet.get(sheet, ()):
            if t.first_data_row <= row <= last and col in cols:
                return t, cols[col]
        return None

    def table(self, table_id: str) -> TableModel | None:
        for entries in self._by_sheet.values():
            for t, _last, _cols in entries:
                if t.id == table_id:
                    return t
        return None


def _row_key(t: TableModel, book: _Book, row: int) -> dict[str, str | int] | None:
    key = next((k for k in t.keys if k.kind == "primary"), None)
    if key is None:
        return None
    letters = {c.id: c.letter for c in t.columns}
    out: dict[str, str | int] = {}
    for cid in key.columns:
        letter = letters.get(cid)
        if letter is None:
            return None
        v = _key_value(book.value(t.sheet, row, col_index(letter)))
        if v is None:
            return None
        out[cid] = v
    return out or None


# ===========================================================================
# Recalculation
# ===========================================================================


@dataclass(frozen=True, slots=True)
class _EngineValues:
    engine: str
    version: str
    values: dict[CellKey, CellValue]
    errors: dict[CellKey, str]
    uncomputed: frozenset[CellKey]
    unresolved_links: tuple[str, ...]

    def get(self, key: CellKey) -> CellValue | None:
        return None if key in self.uncomputed else self.values.get(key)

    def as_result(self) -> RecalcResult:
        return RecalcResult(
            engine=self.engine,  # type: ignore[arg-type]
            version=self.version,
            values=self.values,
            errors=self.errors,
            uncomputed=self.uncomputed,
        )


def _run_engine(
    engine: Any, files: Sequence[Path], keys: Mapping[str, str], timeout_s: float
) -> _EngineValues:
    many = getattr(engine, "recalculate_many", None)
    if many is not None:
        results = dict(many(list(files), list(files), timeout_s, keys=dict(keys)))
    else:  # a plain Recalculator: one run per workbook
        results = {f.name: engine.recalculate(list(files), f, timeout_s) for f in files}
    values: dict[CellKey, CellValue] = {}
    errors: dict[CellKey, str] = {}
    unc: set[CellKey] = set()
    links: set[str] = set()
    version = ""
    for res in results.values():
        version = res.version or version
        # keys are file ids already when the engine honoured ``keys``; file names otherwise
        for (wk, sheet, ref), v in res.values.items():
            values[(keys.get(wk, wk), sheet, ref)] = v
        for (wk, sheet, ref), e in res.errors.items():
            errors[(keys.get(wk, wk), sheet, ref)] = e
        for wk, sheet, ref in res.uncomputed:
            unc.add((keys.get(wk, wk), sheet, ref))
        links.update(getattr(res, "unresolved_links", ()) or ())
    return _EngineValues(
        engine=_engine_name(engine),
        version=version,
        values=values,
        errors=errors,
        uncomputed=frozenset(unc),
        unresolved_links=tuple(sorted(links)),
    )


# ===========================================================================
# The analyzer
# ===========================================================================


class ChangeImpactAnalyzer:
    """:class:`desk.interfaces.ImpactAnalyzer` over X6, X2, X3, X4, W3 and W2.

    ``engines``: recalculators in preference order (default LibreOffice then Aspose.Cells); the first
    that runs is the primary engine (its values feed the rules and the diff). ``clock`` gives
    ``created_at`` (default: now, UTC). ``work_root`` is where the private temporary directory goes.
    ``before_cache`` keeps the base-version recalculation of the last few base sets (keyed by engine
    and file hashes), so a re-run on the same base (preview, then propose; re-base) recalculates only
    the patched set.
    """

    def __init__(
        self,
        engines: Sequence[Recalculator] | None = None,
        *,
        limits: ImpactLimits | None = None,
        rule_engine: RuleEngine | None = None,
        resolve_options: ResolveOptions | None = None,
        clock: Callable[[], dt.datetime] | None = None,
        work_root: Path | str | None = None,
        before_cache: int = 4,
    ) -> None:
        self.engines: list[Any] = list(engines) if engines is not None else default_engines()
        self.limits = limits or DEFAULT_LIMITS
        self.rule_engine = rule_engine or RuleEngine()
        self.resolve_options = resolve_options
        self.clock = clock or (lambda: dt.datetime.now(dt.UTC))
        self.work_root = Path(work_root) if work_root is not None else None
        self._cache_size = max(0, before_cache)
        self._cache: dict[tuple[Any, ...], _EngineValues] = {}

    # -- public ---------------------------------------------------------------

    def analyze(
        self,
        ops: Sequence[Op],
        base_files: Mapping[str, Path],
        models: Mapping[str, WorkbookModel],
        desk_id: str,
        change_set_id: str | None = None,
    ) -> ImpactReport:
        return self.analyze_detailed(ops, base_files, models, desk_id, change_set_id).report

    def analyze_detailed(
        self,
        ops: Sequence[Op] | Sequence[Mapping[str, Any]],
        base_files: Mapping[str, Path | str],
        models: Mapping[str, WorkbookModel],
        desk_id: str,
        change_set_id: str | None = None,
    ) -> ImpactAnalysis:
        run = _Run(self, ops, base_files, models, desk_id, change_set_id)
        return run.execute()

    # -- before-version cache -------------------------------------------------

    def _cached(self, key: tuple[Any, ...]) -> _EngineValues | None:
        return self._cache.get(key)

    def _remember(self, key: tuple[Any, ...], value: _EngineValues) -> None:
        if self._cache_size == 0:
            return
        self._cache.pop(key, None)
        self._cache[key] = value
        while len(self._cache) > self._cache_size:
            self._cache.pop(next(iter(self._cache)))


def analyze(
    ops: Sequence[Op] | Sequence[Mapping[str, Any]],
    base_files: Mapping[str, Path | str],
    models: Mapping[str, WorkbookModel],
    desk_id: str,
    change_set_id: str | None = None,
    *,
    engines: Sequence[Recalculator] | None = None,
    limits: ImpactLimits | None = None,
    clock: Callable[[], dt.datetime] | None = None,
) -> ImpactReport:
    """One-shot :meth:`ChangeImpactAnalyzer.analyze`."""
    return ChangeImpactAnalyzer(engines, limits=limits, clock=clock).analyze(
        ops,  # type: ignore[arg-type]
        base_files,  # type: ignore[arg-type]
        models,
        desk_id,
        change_set_id,
    )


# ===========================================================================
# One analysis
# ===========================================================================


class _Run:
    def __init__(
        self,
        owner: ChangeImpactAnalyzer,
        ops: Sequence[Any],
        base_files: Mapping[str, Path | str],
        models: Mapping[str, WorkbookModel],
        desk_id: str,
        change_set_id: str | None,
    ) -> None:
        self.o = owner
        self.lim = owner.limits
        self.started = time.monotonic()
        self.deadline = self.started + float(self.lim.time_budget_s)
        self.timings: dict[str, float] = {}
        self._t = self.started
        if len(ops) > self.lim.max_ops:
            raise _limit("max_ops", len(ops), self.lim.max_ops)
        self.ops: list[Any] = (
            list(ops) if all(not isinstance(x, Mapping) for x in ops) else _OPS.validate_python(list(ops))
        )
        if len(base_files) > self.lim.max_files:
            raise _limit("max_files", len(base_files), self.lim.max_files)
        self.base_files = {fid: Path(p) for fid, p in base_files.items()}
        self.models = dict(models)
        self.desk_id = desk_id
        self.change_set_id = change_set_id
        self.reasons: list[Reason] = []

    # -- time ---------------------------------------------------------------

    def _lap(self, name: str) -> None:
        now = time.monotonic()
        self.timings[name] = round(now - self._t, 4)
        self._t = now
        if now > self.deadline:
            raise _limit("time_budget_s", round(now - self.started, 3), self.lim.time_budget_s)

    def _remaining(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    # -- main ---------------------------------------------------------------

    def execute(self) -> ImpactAnalysis:
        changed, file_ops = self._plan()
        resolved = self._resolve(changed)
        self._lap("resolve")
        root = self.o.work_root
        if root is not None:
            root.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix="desk-impact-", dir=root))
        try:
            return self._analyze(tmp, changed, resolved, file_ops)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _plan(self) -> tuple[list[str], tuple[int, ...]]:
        cell_files: list[str] = []
        file_ops: list[int] = []
        issues: list[Reason] = []
        for i, op in enumerate(self.ops):
            if isinstance(op, UpdateRowOp | AppendRowsOp | SetCellOp):
                if op.file_id not in self.base_files or op.file_id not in self.models:
                    issues.append(
                        Reason(
                            code=ReasonCode.unknown_file,
                            message=f"operation {i} names workbook {op.file_id}, which is not among the "
                            "base files with a model",
                            params={"file_id": op.file_id},
                            op_index=i,
                        )
                    )
                elif op.file_id not in cell_files:
                    cell_files.append(op.file_id)
            else:
                file_ops.append(i)
        for fid, path in self.base_files.items():
            if fid not in self.models:
                issues.append(
                    Reason(
                        code=ReasonCode.workbook_not_onboarded,
                        message=f"workbook {fid} has no model",
                        params={"file_id": fid},
                    )
                )
            elif not path.is_file():
                issues.append(
                    Reason(
                        code=ReasonCode.unknown_file,
                        message=f"base file of {fid} not found",
                        params={"file_id": fid},
                    )
                )
        if issues:
            raise ImpactRefused(issues)
        if not cell_files:
            raise ImpactRefused(
                [
                    Reason(
                        code=ReasonCode.op_not_allowed,
                        message="the change set has no cell operation to analyse",
                        params={"component": _COMPONENT},
                    )
                ]
            )
        for fid, path in self.base_files.items():
            want = self.models[fid].file.sha256
            got = _sha256(path)
            if got != want:
                issues.append(
                    Reason(
                        code=ReasonCode.base_version_mismatch,
                        message=f"the base file of {fid} is not the version its model describes",
                        params={"file_id": fid, "expected_sha256": want, "actual_sha256": got},
                    )
                )
        if issues:
            raise ImpactRefused(issues)
        order = list(self.base_files)
        return sorted(cell_files, key=order.index), tuple(file_ops)

    def _resolve(self, changed: list[str]) -> dict[str, tuple[ResolvedOp, ...]]:
        out: dict[str, tuple[ResolvedOp, ...]] = {}
        issues: list[Reason] = []
        cells = 0
        for fid in changed:
            res = resolve_path(
                self.ops, self.models[fid], self.base_files[fid], options=self.o.resolve_options
            )
            if res.issues:
                issues.extend(res.issues)
                continue
            out[fid] = tuple(res.resolved)
            for op in res.resolved:
                cells += 1 if isinstance(op, WriteCellOp) else len(op.cells)
        if issues:
            raise ImpactRefused(issues)
        if cells > self.lim.max_direct_cells:
            raise _limit("max_direct_cells", cells, self.lim.max_direct_cells)
        return out

    # -- the analysis on copies ---------------------------------------------------

    def _analyze(
        self,
        tmp: Path,
        changed: list[str],
        resolved: dict[str, tuple[ResolvedOp, ...]],
        file_ops: tuple[int, ...],
    ) -> ImpactAnalysis:
        files = list(self.base_files)
        names: dict[str, str] = {}
        seen: dict[str, str] = {}
        for fid in files:
            name = self.models[fid].file.name or self.base_files[fid].name
            name = Path(name).name or self.base_files[fid].name
            if _norm(name) in seen:
                raise _error(
                    f"workbooks {seen[_norm(name)]} and {fid} share the file name {name}",
                    ReasonCode.name_conflict,
                    name=name,
                )
            seen[_norm(name)] = fid
            names[fid] = name
        before: dict[str, Path] = {}
        for fid in files:
            src = self.base_files[fid]
            if src.name == names[fid]:
                before[fid] = src
            else:
                (tmp / "base").mkdir(exist_ok=True)
                before[fid] = tmp / "base" / names[fid]
                shutil.copyfile(src, before[fid])
        after: dict[str, Path] = dict(before)
        (tmp / "after").mkdir()
        for fid in changed:
            dst = tmp / "after" / names[fid]
            try:
                apply_cell_ops(before[fid], list(resolved[fid]), dst, file_id=fid)
            except PatchRefused as exc:
                raise ImpactRefused([exc.reason]) from exc
            after[fid] = dst
        self._lap("patch")

        hygiene: dict[str, tuple[HygieneResult, ...]] = {}
        for fid in changed:
            hygiene[fid] = tuple(check_hygiene(before[fid], after[fid]))
        self._lap("hygiene")

        keys = {names[f]: f for f in files}
        unavailable: dict[str, str] = {}
        engines: list[Any] = []
        for eng in self.o.engines:
            why = _unavailable_reason(eng)
            if why is not None:
                unavailable[_engine_name(eng)] = why
            else:
                engines.append(eng)
        # the cached values are keyed by file id, so the id belongs in the key: the same bytes under the same
        # name but another id (a copy in another desk) must not reuse values filed under the first ids
        before_hash = tuple(sorted((f, names[f], self.models[f].file.sha256) for f in files))
        failures: dict[str, str] = {}
        runs_b: dict[str, _EngineValues] = {}
        runs_a: dict[str, _EngineValues] = {}
        workers = max(1, min(4, 2 * len(engines)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="desk-impact") as pool:
            futs: dict[tuple[str, str], Future[_EngineValues]] = {}
            timeout = min(self.lim.recalc_timeout_s, self._remaining())
            for eng in engines:
                name = _engine_name(eng)
                ck = (name, before_hash)
                hit = self.o._cached(ck)
                if hit is not None:
                    runs_b[name] = hit
                else:
                    futs[(name, "b")] = pool.submit(
                        _run_engine, eng, [before[f] for f in files], keys, timeout
                    )
                futs[(name, "a")] = pool.submit(_run_engine, eng, [after[f] for f in files], keys, timeout)

            # meanwhile: read the workbooks and query the graph
            budget = [0, self.lim.max_cells_read]
            books_b: dict[str, _Book] = {}
            books_a: dict[str, _Book] = {}
            for fid in files:
                books_b[fid] = _Book(fid, names[fid], before[fid], budget)
                books_a[fid] = _Book(fid, names[fid], after[fid], budget) if fid in resolved else books_b[fid]
            self._lap("read")
            graph = self._graph(files, books_a)
            self._lap("graph")
            ctx = _Context(self, files, names, changed, resolved, books_b, books_a, graph)
            ctx.collect_direct()
            ctx.collect_dependents()
            ctx.collect_unresolved()
            ctx.check_uniformity()
            ctx.check_coverage()
            self._lap("graph_queries")

            for (name, side), fut in futs.items():
                try:
                    res = fut.result(timeout=self._remaining() + 5.0)
                except EngineUnavailable as exc:
                    unavailable[name] = exc.reason.message
                    continue
                except (RecalcError, OSError) as exc:
                    failures[f"{name}:{'before' if side == 'b' else 'after'}"] = str(exc)[:500]
                    continue
                except TimeoutError as exc:
                    raise _limit(
                        "time_budget_s", round(time.monotonic() - self.started, 3), self.lim.time_budget_s
                    ) from exc
                (runs_b if side == "b" else runs_a)[name] = res
                if side == "b":
                    self.o._remember((name, before_hash), res)
        self._lap("recalc")

        ran = sorted((n for n in runs_a if n in runs_b), key=lambda n: (_ENGINE_ORDER.get(n, 9), n))
        for n in list(runs_a):
            if n not in ran:
                failures.setdefault(f"{n}:before", "before-version run missing")
        if not ran:
            detail = "; ".join(f"{k}: {v}" for k, v in sorted({**unavailable, **failures}.items()))
            raise _error(
                f"no calculation engine could recalculate the workbooks ({detail})", cause="no_engine"
            )
        ctx.set_engines(ran, runs_b, runs_a)
        ctx.collect_diffs()
        self._lap("diff")
        ctx.collect_values()
        ctx.check_errors_and_empty()
        self._lap("values")
        rules, checked = ctx.check_rules()
        self._lap("rules")
        report = ctx.build_report(rules, checked, hygiene, unavailable, failures)
        self._lap("report")
        return ImpactAnalysis(
            report=report,
            resolved=resolved,
            hygiene=hygiene,
            engines_run=tuple(ran),
            engines_unavailable=dict(sorted(unavailable.items())),
            engine_failures=dict(sorted(failures.items())),
            moved_outside_graph=tuple(ctx.stray_addresses()),
            file_ops_skipped=file_ops,
            integrity_counts={k: ctx.integrity_count[k] for k in INTEGRITY_CHECKS},
            timings=dict(self.timings),
        )

    def _graph(self, files: list[str], books: Mapping[str, _Book]) -> FormulaDependencyGraph:
        try:
            return FormulaDependencyGraph.from_cells(
                [
                    BookCells(
                        file_id=f,
                        structure=books[f].structure,
                        cells=books[f].cells,
                        name=books[f].name,
                        path=books[f].path,
                        version_id=self.models[f].file.version_id,
                    )
                    for f in files
                ],
                limits=self.lim.graph,
            )
        except GraphError as exc:
            raise ImpactError(exc.reason) from exc


# ===========================================================================
# Collected facts of one analysis
# ===========================================================================


@dataclass(slots=True)
class _Direct:
    fid: str
    sheet: str
    ref: str
    op_index: int
    table_id: str | None
    column_id: str | None
    row_key: dict[str, str | int] | None
    value: CellValue


class _Context:
    def __init__(
        self,
        run: _Run,
        files: list[str],
        names: dict[str, str],
        changed: list[str],
        resolved: dict[str, tuple[ResolvedOp, ...]],
        books_b: dict[str, _Book],
        books_a: dict[str, _Book],
        graph: FormulaDependencyGraph,
    ) -> None:
        self.run = run
        self.lim = run.lim
        self.files = files
        self.names = names
        self.changed = changed
        self.resolved = resolved
        self.books_b = books_b
        self.books_a = books_a
        self.graph = graph
        self.models = run.models
        extra: dict[str, dict[str, int]] = {f: {} for f in files}
        self.appended: dict[tuple[str, str], tuple[int, int, str]] = {}  # (fid, sheet) -> first new row, ...
        self.appended_rows: dict[tuple[str, str], set[int]] = {}
        for fid, ops in resolved.items():
            for op in ops:
                if isinstance(op, AppendRowOp):
                    extra[fid][op.table_id] = extra[fid].get(op.table_id, 0) + 1
                    self.appended_rows.setdefault((fid, op.sheet), set()).add(op.row)
        self.tables = {f: _Tables(self.models[f], extra[f]) for f in files}
        for (fid, sheet), rows in self.appended_rows.items():
            tid = next(
                op.table_id
                for op in resolved[fid]
                if isinstance(op, AppendRowOp) and op.sheet == sheet and op.row == min(rows)
            )
            t = self.tables[fid].table(tid)
            first = t.first_data_row if t is not None else min(rows)
            self.appended[(fid, sheet)] = (min(rows), first, tid)
        self.direct: list[_Direct] = []
        self.direct_keys: set[CellKey] = set()
        self.dependents: set[CellKey] = set()
        self.dep_regions: list[Region] = []
        self.unresolved: dict[tuple[str | None, str], UnresolvedReach] = {}
        self.integrity: dict[str, list[IntegrityIssue]] = {k: [] for k in INTEGRITY_CHECKS}
        self.integrity_count: dict[str, int] = dict.fromkeys(INTEGRITY_CHECKS, 0)
        self._integrity_seen: dict[str, set[tuple[str, str, str]]] = {k: set() for k in INTEGRITY_CHECKS}
        self.engines: list[str] = []
        self.runs_b: dict[str, _EngineValues] = {}
        self.runs_a: dict[str, _EngineValues] = {}
        self.diffs: dict[str, CellDiffResult] = {}
        self.changes_at: dict[CellKey, CellChange] = {}
        self.stray: set[CellKey] = set()
        self.values: dict[CellKey, list[EngineValue]] = {}
        self.moved: set[CellKey] = set()
        self._disagreement_count = 0
        self._uncomputed_count = 0

    # -- direct cells -----------------------------------------------------------

    def collect_direct(self) -> None:
        for fid in self.changed:
            for op in self.resolved[fid]:
                if isinstance(op, WriteCellOp):
                    self._add_direct(
                        _Direct(
                            fid,
                            op.sheet,
                            op.cell,
                            op.op_index,
                            op.table_id,
                            op.column_id,
                            op.row_key,
                            op.value,
                        )
                    )
                else:
                    t = self.tables[fid].table(op.table_id)
                    rk: dict[str, str | int] | None = None
                    if t is not None:
                        rk = _row_key(t, self.books_a[fid], op.row)
                    for c in op.cells:
                        self._add_direct(
                            _Direct(fid, op.sheet, c.cell, op.op_index, op.table_id, c.column_id, rk, c.value)
                        )

    def _add_direct(self, d: _Direct) -> None:
        k = (d.fid, d.sheet, d.ref)
        if k in self.direct_keys:
            return
        self.direct_keys.add(k)
        self.direct.append(d)

    # -- dependents --------------------------------------------------------------

    def _new_formula_cells(self) -> list[CellKey]:
        out: list[CellKey] = []
        for fid in self.changed:
            for op in self.resolved[fid]:
                if isinstance(op, AppendRowOp):
                    for ref in op.formula_cells:
                        out.append((fid, op.sheet, ref))
        return out

    def collect_dependents(self) -> None:
        seeds = sorted({(f, s, r) for f, s, r in self.direct_keys} | set(self._new_formula_cells()))
        try:
            regions = self.graph.dependents_of(seeds, transitive=True) if seeds else []
        except GraphError as exc:
            raise ImpactError(exc.reason) from exc
        self.dep_regions = regions
        deps: set[CellKey] = set(self._new_formula_cells())
        for reg in regions:
            r1, c1, r2, c2 = graph_range(reg.range)
            if len(deps) + (r2 - r1 + 1) * (c2 - c1 + 1) > self.lim.max_dependent_cells:
                raise _limit(
                    "max_dependent_cells",
                    len(deps) + (r2 - r1 + 1) * (c2 - c1 + 1),
                    self.lim.max_dependent_cells,
                )
            for r, c in _cells_of((r1, c1, r2, c2)):
                deps.add((reg.file_id, reg.sheet, cell_ref(r, c)))
        self.dependents = deps - self.direct_keys

    # -- unresolved ---------------------------------------------------------------

    def _changed_rects(self) -> dict[tuple[str, str], list[tuple[int, int, int, int]]]:
        out: dict[tuple[str, str], list[tuple[int, int, int, int]]] = {}
        for f, s, ref in self.direct_keys:
            r, c = _rc(ref)
            out.setdefault((f, s), []).append((r, c, r, c))
        for reg in self.dep_regions:
            out.setdefault((reg.file_id, reg.sheet), []).append(graph_range(reg.range))
        return out

    def _direct_addresses(self, only: Iterable[CellKey] | None = None) -> list[CellAddress]:
        keys = sorted(only if only is not None else self.direct_keys, key=self._addr_sort)
        return [CellAddress(file_id=f, sheet=s, cell=r) for f, s, r in keys][:200]

    def _addr_sort(self, k: CellKey) -> tuple[int, str, int, int]:
        f, s, ref = k
        r, c = _rc(ref)
        return (self.files.index(f) if f in self.files else 99, s, r, c)

    def _add_unresolved(self, item: UnresolvedItem, reached: list[CellAddress]) -> None:
        key = (item.location.file_id, item.id)
        if key in self.unresolved:
            return
        if len(self.unresolved) >= self.lim.max_unresolved:
            raise _limit("max_unresolved", len(self.unresolved) + 1, self.lim.max_unresolved)
        self.unresolved[key] = UnresolvedReach(item=item, reached_from=reached)

    def collect_unresolved(self) -> None:
        rects = self._changed_rects()
        dep_by_sheet: dict[tuple[str, str], list[tuple[int, int, int, int]]] = {}
        for reg in self.dep_regions:
            dep_by_sheet.setdefault((reg.file_id, reg.sheet), []).append(graph_range(reg.range))
        model_items: list[tuple[str, UnresolvedItem]] = [
            (f, it) for f in self.files for it in self.models[f].unresolved
        ]
        covered: list[tuple[str, str, tuple[int, int, int, int]]] = []
        for f, it in model_items:
            loc_f = it.location.file_id or f
            loc = graph_range(it.location.range)
            covered.append((loc_f, it.location.sheet, loc))
            if it.reaches_everything:
                self._add_unresolved(it, self._direct_addresses())
                continue
            hit_direct: list[CellKey] = []
            reached = False
            for rg in it.reach:
                rf = rg.file_id or loc_f
                rr = graph_range(rg.range)
                for k in self.direct_keys:
                    if k[0] == rf and k[1] == rg.sheet:
                        r, c = _rc(k[2])
                        if rr[0] <= r <= rr[2] and rr[1] <= c <= rr[3]:
                            hit_direct.append(k)
                if any(_rects_meet(rr, x) for x in rects.get((rf, rg.sheet), ())):
                    reached = True
            if any(_rects_meet(loc, x) for x in dep_by_sheet.get((loc_f, it.location.sheet), ())):
                reached = True
            if hit_direct:
                self._add_unresolved(it, self._direct_addresses(hit_direct))
            elif reached:
                self._add_unresolved(it, self._direct_addresses())
        # regions the graph reaches only through dynamic or approximate edges
        graph_items: dict[str, list[UnresolvedItem]] = {}
        for reg in self.dep_regions:
            if not reg.unresolved:
                continue
            rect = graph_range(reg.range)
            if any(cf == reg.file_id and cs == reg.sheet and _rects_meet(rect, cr) for cf, cs, cr in covered):
                continue  # a model item at that place is already listed
            items = graph_items.get(reg.file_id)
            if items is None:
                items = graph_items[reg.file_id] = self.graph.unresolved_items(reg.file_id)
            match = [
                it
                for it in items
                if it.location.sheet == reg.sheet and _rects_meet(rect, graph_range(it.location.range))
            ]
            if match:
                for it in match:
                    self._add_unresolved(it, self._direct_addresses())
            else:
                self._add_unresolved(
                    UnresolvedItem(
                        id=f"w8_{reg.sheet}_{reg.range}".lower().replace(":", "_")[:60].replace(" ", "_"),
                        kind="other",
                        location=RangeAddress(file_id=reg.file_id, sheet=reg.sheet, range=reg.range),
                        formula=reg.formula_r1c1,
                        detail="reached only through a dynamic or approximate reference: may be affected",
                    ),
                    self._direct_addresses(),
                )

    # -- integrity issues ------------------------------------------------------------

    def _issue(self, check: str, fid: str, sheet: str, ref: str, key: str, **params: Any) -> None:
        seen = self._integrity_seen[check]
        if (fid, sheet, ref) in seen:
            return
        seen.add((fid, sheet, ref))
        self.integrity_count[check] += 1
        if len(self.integrity[check]) < self.lim.max_integrity_issues:
            self.integrity[check].append(
                IntegrityIssue(
                    address=CellAddress(file_id=fid, sheet=sheet, cell=ref),
                    detail=MessageTemplate(
                        key=key, params={k: v for k, v in params.items() if v is not None}
                    ),
                )
            )

    def check_uniformity(self) -> None:
        for fid in self.changed:
            bb, ba = self.books_b[fid], self.books_a[fid]
            for op in self.resolved[fid]:
                if isinstance(op, AppendRowOp):
                    t = self.tables[fid].table(op.table_id)
                    cols = sorted({col_index(c.letter) for c in t.columns}) if t is not None else []
                    if not cols:
                        cols = sorted(
                            c for (s, r, c) in bb.by_pos if s == op.sheet and r == op.style_from_row
                        )
                    for col in cols:
                        f_b, r1c1_b = bb.formula(op.sheet, op.style_from_row, col)
                        if f_b is None:
                            continue
                        f_a, r1c1_a = ba.formula(op.sheet, op.row, col)
                        if f_a is None or (r1c1_a or f_a) != (r1c1_b or f_b):
                            self._issue(
                                "uniformity_kept",
                                fid,
                                op.sheet,
                                cell_ref(op.row, col),
                                "integrity.not_filled_down",
                                column=col_letter(col),
                                expected=f_b,
                                actual=f_a,
                            )
                else:
                    r, c = _rc(op.cell)
                    above = bb.formula(op.sheet, r - 1, c)[1]
                    below = bb.formula(op.sheet, r + 1, c)[1]
                    f_a, r1c1_a = ba.formula(op.sheet, r, c)
                    if above is not None and above == below and r1c1_a != above:
                        self._issue(
                            "uniformity_kept",
                            fid,
                            op.sheet,
                            op.cell,
                            "integrity.column_formula_broken",
                            expected=above,
                            actual=f_a,
                        )
                    if bb.formula(op.sheet, r, c)[0] is not None and f_a is None:
                        self._issue(
                            "no_formula_replaced", fid, op.sheet, op.cell, "integrity.formula_replaced"
                        )

    def check_coverage(self) -> None:
        """Aggregation ranges that stop before the appended rows (they miss the new data)."""
        if not self.appended:
            return
        checked = 0
        for fid in self.files:
            book = self.books_a[fid]
            for reg in self.graph.regions(fid):
                rect = graph_range(reg.range)
                try:
                    union = self.graph.precedents(fid, reg.sheet, reg.range)
                except GraphError as exc:
                    raise ImpactError(exc.reason) from exc
                if not any(self._short(p) for p in union):
                    continue
                own = self.appended_rows.get((fid, reg.sheet), set())
                for r, c in _cells_of(rect):
                    if r in own:
                        continue  # a formula filled down into an appended row
                    checked += 1
                    if checked > self.lim.max_coverage_cells:
                        raise _limit("max_coverage_cells", checked, self.lim.max_coverage_cells)
                    ref = cell_ref(r, c)
                    hits: list[tuple[Region, int]] = []
                    for p in self.graph.precedents(fid, reg.sheet, ref):
                        short = self._short(p)
                        if short is None:
                            continue
                        pr = graph_range(p.range)
                        if (
                            (fid, reg.sheet) == (p.file_id, p.sheet)
                            and short[1] <= r < short[0]
                            and pr[2] >= r - 1
                        ):
                            continue  # a running total inside the table, not an aggregation over it
                        hits.append((p, short[0]))
                    if not hits:
                        continue
                    formula = book.formula(reg.sheet, r, c)[0]
                    p, first_new = _first_in_text(hits, formula)
                    self._issue(
                        "aggregation_covers_rows",
                        fid,
                        reg.sheet,
                        ref,
                        "integrity.aggregation_misses_row",
                        range=f"{p.sheet}!{p.range}",
                        appended_row=first_new,
                        formula=formula,
                    )

    def _short(self, p: Region) -> tuple[int, int, str] | None:
        info = self.appended.get((p.file_id, p.sheet))
        if info is None:
            return None
        first_new, first_data, _tid = info
        r1, _c1, r2, _c2 = graph_range(p.range)
        if r1 <= first_data <= r2 < first_new and r1 != r2:
            return info
        return None

    # -- engines, diff, values ---------------------------------------------------------

    def set_engines(
        self, ran: list[str], runs_b: dict[str, _EngineValues], runs_a: dict[str, _EngineValues]
    ) -> None:
        self.engines = ran
        self.runs_b = runs_b
        self.runs_a = runs_a

    def _merged(self, fid: str, side: str) -> RecalcResult:
        r = (self.runs_b if side == "b" else self.runs_a)[self.engines[0]]
        return RecalcResult(
            engine=r.engine,  # type: ignore[arg-type]
            version=r.version,
            values={k: v for k, v in r.values.items() if k[0] == fid},
            errors={k: v for k, v in r.errors.items() if k[0] == fid},
            uncomputed=frozenset(k for k in r.uncomputed if k[0] == fid),
        )

    def collect_diffs(self) -> None:
        for fid in self.files:
            try:
                d = cell_diff(
                    self.books_b[fid].path,
                    self.books_a[fid].path,
                    self._merged(fid, "b"),
                    self._merged(fid, "a"),
                    self.models[fid],
                    file_id=fid,
                    recalc_key_before=fid,
                    recalc_key_after=fid,
                )
            except DiffError as exc:
                raise ImpactError(exc.reason) from exc
            self.diffs[fid] = d
            for ch in d.changes:
                self.changes_at[(fid, ch.sheet, ch.ref)] = ch
                if (
                    ch.formula_before is not None
                    and ch.formula_after is None
                    and ch.kind in ("direct", "removed")
                ):
                    self._issue(
                        "no_formula_replaced",
                        fid,
                        ch.sheet,
                        ch.ref,
                        "integrity.formula_replaced",
                        formula=ch.formula_before,
                    )
                if ch.kind == "ripple":
                    k = (fid, ch.sheet, ch.ref)
                    if k not in self.dependents and k not in self.direct_keys:
                        self.stray.add(k)
        if len(self.dependents) + len(self.stray) > self.lim.max_dependent_cells:
            raise _limit(
                "max_dependent_cells", len(self.dependents) + len(self.stray), self.lim.max_dependent_cells
            )

    def _before_value(self, eng: str, key: CellKey) -> CellValue | None:
        run = self.runs_b[eng]
        if key in run.uncomputed:
            return None
        v = run.values.get(key)
        if v is not None:
            return v
        f, s, ref = key
        r, c = _rc(ref)
        return self.books_b[f].value(s, r, c)  # not a formula before: its stored value (empty when new)

    def collect_values(self) -> None:
        for key in self.dependents | self.stray:
            vals: list[EngineValue] = []
            moved = False
            for eng in self.engines:
                b = self._before_value(eng, key)
                a = self.runs_a[eng].get(key)
                if a is None and key not in self.runs_a[eng].uncomputed:
                    f, s, ref = key
                    r, c = _rc(ref)
                    a = self.books_a[f].value(s, r, c)
                vals.append(EngineValue(source=eng, before=b, after=a))  # type: ignore[arg-type]
                if b is not None and a is not None and not same_value(b, a):
                    moved = True
                if (b is None) != (a is None):
                    moved = True
            self.values[key] = vals
            if moved:
                self.moved.add(key)

    def _agree(self, vals: list[EngineValue]) -> bool:
        if len(vals) < 2:
            return True
        first = vals[0].after
        for v in vals[1:]:
            if (first is None) != (v.after is None):
                return False
            if first is not None and not same_value(first, v.after):
                return False
        return True

    def check_errors_and_empty(self) -> None:
        for eng in self.engines:
            ra, rb = self.runs_a[eng], self.runs_b[eng]
            for key in sorted(ra.values, key=self._addr_sort):
                v = ra.values[key]
                if key in ra.uncomputed or not _is_error(v):
                    continue
                before = rb.values.get(key)
                if before is None and key not in rb.uncomputed:
                    f, s, ref = key
                    r, c = _rc(ref)
                    before = self.books_b[f].value(s, r, c)
                if _is_error(before):
                    continue
                f, s, ref = key
                err = v.value.value if isinstance(v, ErrorValue) else None
                self._issue("no_new_error_value", f, s, ref, "integrity.new_error", error=err, engine=eng)
                if isinstance(v, ErrorValue) and v.value == ExcelError.ref:
                    self._issue("no_reference_to_empty", f, s, ref, "integrity.reference_removed", engine=eng)
        # a dependent of a cell the change empties now points at an empty cell
        for d in self.direct:
            r, c = _rc(d.ref)
            if _is_blank(self.books_b[d.fid].value(d.sheet, r, c)) or not _is_blank(d.value):
                continue
            try:
                regs = self.graph.dependents(d.fid, d.sheet, d.ref, transitive=False)
            except GraphError as exc:
                raise ImpactError(exc.reason) from exc
            for reg in regs:
                for rr, cc in _cells_of(graph_range(reg.range)):
                    self._issue(
                        "no_reference_to_empty",
                        reg.file_id,
                        reg.sheet,
                        cell_ref(rr, cc),
                        "integrity.reference_to_empty",
                        cell=f"{d.sheet}!{d.ref}",
                    )

    # -- rules ---------------------------------------------------------------------

    def check_rules(self) -> tuple[RuleResults, int]:
        eng = self.run.o.rule_engine
        primary = self.engines[0]
        vb = self.runs_b[primary].as_result()
        va = self.runs_a[primary].as_result()
        src_b = {f: as_cell_source(self.books_b[f].path) for f in self.files}
        src_a = {f: as_cell_source(self.books_a[f].path) for f in self.files}
        out = RuleResults()
        checked = 0
        for f in self.files:
            m = self.models[f]
            if not m.rules:
                continue
            checked += len(m.rules)
            try:
                before = eng.check_all(m.rules, src_b, m, vb, models=self.models)
                after = eng.check_all(
                    m.rules, src_a, m, va, models=self.models, previous=src_b, previous_model=m
                )
                rr = eng.compare(m.rules, before, after)
            except RuleError as exc:
                raise _error(
                    f"rule {exc.rule_id or '?'} of {f} could not be evaluated: {exc}",
                    cause="rule_error",
                    rule_id=exc.rule_id,
                    code=exc.code,
                    file_id=f,
                ) from exc
            out.held.extend(rr.held)
            out.newly_violated.extend(rr.newly_violated)
            out.newly_satisfied.extend(rr.newly_satisfied)
            out.pre_existing.extend(rr.pre_existing)

        def srt(xs: list[RuleOutcome]) -> list[RuleOutcome]:
            return sorted(xs, key=lambda o: (o.file_ids[0] if o.file_ids else "", o.rule_id))

        return (
            RuleResults(
                held=srt(out.held),
                newly_violated=srt(out.newly_violated),
                newly_satisfied=srt(out.newly_satisfied),
                pre_existing=srt(out.pre_existing),
            ),
            checked,
        )

    # -- report --------------------------------------------------------------------------

    def stray_addresses(self) -> list[CellAddress]:
        return [
            CellAddress(file_id=f, sheet=s, cell=r) for f, s, r in sorted(self.stray, key=self._addr_sort)
        ]

    def _direct_changes(self) -> list[DirectChange]:
        out = []
        for d in sorted(self.direct, key=lambda x: self._addr_sort((x.fid, x.sheet, x.ref))):
            r, c = _rc(d.ref)
            before = self.books_b[d.fid].value(d.sheet, r, c)
            rec = self.books_a[d.fid].by_pos.get((d.sheet, r, c))
            after = to_cell_value(rec) if rec is not None else d.value
            ch = self.changes_at.get((d.fid, d.sheet, d.ref))
            out.append(
                DirectChange(
                    address=CellAddress(file_id=d.fid, sheet=d.sheet, cell=d.ref),
                    before=before,
                    after=after,
                    op_index=d.op_index,
                    table_id=d.table_id,
                    column_id=d.column_id,
                    row_key=d.row_key,
                    lookalike=ch.lookalike if ch is not None else None,
                )
            )
        return out

    def _groups(self) -> list[DependentGroup]:
        by: dict[tuple[str, str], list[CellKey]] = {}
        for k in self.dependents | self.stray:
            by.setdefault((k[0], k[1]), []).append(k)

        def gkey(item: tuple[tuple[str, str], list[CellKey]]) -> tuple[str, int, str]:
            (f, s), _ = item
            order = self.books_a[f].structure.sheets
            idx = next((i for i, sh in enumerate(order) if sh.name == s), 999)
            return (_norm(self.names.get(f, f)), idx, s)

        groups: list[DependentGroup] = []
        listed_total = 0
        for (f, s), keys in sorted(by.items(), key=gkey):

            def ckey(k: CellKey) -> tuple[int, int, int]:
                r, c = _rc(k[2])
                return (0 if k in self.moved else 1, c, r)

            keys.sort(key=ckey)
            cells: list[DependentCell] = []
            book = self.books_a[f]
            for k in keys:
                vals = self.values[k]
                if len(cells) >= self.lim.max_listed_per_group or listed_total >= self.lim.max_listed_cells:
                    continue
                r, c = _rc(k[2])
                formula = book.formula(s, r, c)[0] or ""
                loc = self.tables[f].locate(s, r, c)
                cells.append(
                    DependentCell(
                        cell=k[2],
                        formula=formula,
                        table_id=loc[0].id if loc else None,
                        column_id=loc[1] if loc else None,
                        row_key=_row_key(loc[0], book, r) if loc else None,
                        values=vals,
                        moved=k in self.moved,
                        engines_agree=self._agree(vals),
                    )
                )
                listed_total += 1
            groups.append(
                DependentGroup(
                    file_id=f,
                    workbook_name=self.names.get(f, f),
                    sheet=s,
                    count=len(keys),
                    cells=cells,
                    truncated=len(cells) < len(keys),
                )
            )
        return groups

    def _disagreements(self) -> list[EngineDisagreement]:
        if len(self.engines) < 2:
            return []
        primary = self.engines[0]
        found: dict[CellKey, None] = {}
        for other in self.engines[1:]:
            for d in engine_compare(self.runs_a[primary].as_result(), self.runs_a[other].as_result()):
                found[d.key] = None
        out = []
        for key in sorted(found, key=self._addr_sort):
            if len(out) >= self.lim.max_disagreements:
                break
            vals = self.values.get(key) or [
                EngineValue(source=e, before=self._before_value(e, key), after=self.runs_a[e].get(key))  # type: ignore[arg-type]
                for e in self.engines
            ]
            f, s, ref = key
            out.append(EngineDisagreement(address=CellAddress(file_id=f, sheet=s, cell=ref), values=vals))
        self._disagreement_count = len(found)
        return out

    def _uncomputed(self) -> list[CellAddress]:
        sets = [self.runs_a[e].uncomputed for e in self.engines]
        common = set(sets[0]).intersection(*sets[1:]) if sets else set()
        keys = sorted(common, key=self._addr_sort)
        self._uncomputed_count = len(keys)
        return [CellAddress(file_id=f, sheet=s, cell=r) for f, s, r in keys[: self.lim.max_uncomputed]]

    def _report_id(self) -> str:
        h = hashlib.sha256()
        payload = {
            "desk": self.run.desk_id,
            "change_set": self.run.change_set_id,
            "ops": [op.model_dump(mode="json") for op in self.run.ops],
            "files": [(f, self.models[f].file.sha256, self.models[f].id) for f in self.files],
            "engines": [(e, self.runs_a[e].version) for e in self.engines],
        }
        h.update(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode())
        return "imp_" + h.hexdigest()[:40]

    def build_report(
        self,
        rules: RuleResults,
        rules_checked: int,
        hygiene: Mapping[str, tuple[HygieneResult, ...]],
        unavailable: Mapping[str, str],
        failures: Mapping[str, str],
    ) -> ImpactReport:
        reasons: list[Reason] = []
        blocking = False
        for o in rules.newly_violated:
            if o.effect == "blocks":
                blocking = True
                reasons.append(
                    Reason(
                        code=ReasonCode.confirmed_rule_violated,
                        message=f"confirmed rule {o.rule_id} newly violated",
                        params={"rule_id": o.rule_id},
                    )
                )
            elif o.effect == "warns":
                reasons.append(
                    Reason(
                        code=ReasonCode.unconfirmed_rule_warning,
                        message=f"inferred rule {o.rule_id} newly violated",
                        params={"rule_id": o.rule_id},
                    )
                )
        integrity = []
        for check in INTEGRITY_CHECKS:
            n = self.integrity_count[check]
            issues = sorted(
                self.integrity[check],
                key=lambda i: self._addr_sort((i.address.file_id or "", i.address.sheet, i.address.cell)),
            )
            integrity.append(IntegrityResult(check=check, ok=n == 0, issues=issues))  # type: ignore[arg-type]
            if n:
                blocking = blocking or check in _BLOCKING_INTEGRITY
                reasons.append(
                    Reason(
                        code=_INTEGRITY_CODE[check],
                        message=f"formula integrity check {check} failed",
                        params={"check": check, "issues": n, "listed": len(issues)},
                    )
                )
        unresolved = sorted(
            self.unresolved.values(),
            key=lambda u: (
                self.files.index(u.item.location.file_id) if u.item.location.file_id in self.files else 99,
                u.item.id,
            ),
        )
        if unresolved:
            reasons.append(
                Reason(
                    code=ReasonCode.unresolved_reached,
                    message="change reaches a formula whose references could not be resolved: "
                    + ", ".join(sorted({u.item.kind for u in unresolved})),
                    params={
                        "items": len(unresolved),
                        "kinds": ",".join(sorted({u.item.kind for u in unresolved})),
                    },
                )
            )
        groups = self._groups()
        disagreements = self._disagreements()
        n_dis = self._disagreement_count
        if n_dis:
            reasons.append(
                Reason(
                    code=ReasonCode.engine_disagreement,
                    message=f"the calculation engines disagree on {n_dis} cells",
                    params={"cells": n_dis, "engines": ",".join(self.engines)},
                )
            )
        uncomputed = self._uncomputed()
        if self._uncomputed_count:
            reasons.append(
                Reason(
                    code=ReasonCode.uncomputed_cell,
                    message=f"{self._uncomputed_count} formula cells could not be computed by any engine",
                    params={"cells": self._uncomputed_count},
                )
            )
        missing_links = sorted({n for e in self.engines for n in self.runs_a[e].unresolved_links})
        for f in self.files:
            for link in self.models[f].links:
                for end in (link.source, link.target):
                    if end.file_id not in self.models and end.file_id not in missing_links:
                        missing_links.append(end.file_id)
        for name in sorted(set(missing_links)):
            reasons.append(
                Reason(
                    code=ReasonCode.linked_file_missing,
                    message=f"linked workbook {name} was not recalculated with the change",
                    params={"workbook": name},
                )
            )
        for eng, why in sorted(unavailable.items()):
            reasons.append(
                Reason(
                    code=ReasonCode.recalc_failed,
                    message=f"engine {eng} unavailable: {why}"[:2000],
                    params={"engine": eng, "cause": "unavailable", "component": _COMPONENT},
                )
            )
        for what, why in sorted(failures.items()):
            reasons.append(
                Reason(
                    code=ReasonCode.recalc_failed,
                    message=f"engine run {what} failed: {why}"[:2000],
                    params={"engine": what.split(":")[0], "cause": "failed", "component": _COMPONENT},
                )
            )
        for fid in sorted(hygiene, key=self.files.index):
            for h in hygiene[fid]:
                if h.ok:
                    continue
                blocking = True
                reasons.append(
                    Reason(
                        code=_HYGIENE_CODE[h.rule],
                        message=f"hygiene rule {h.rule} failed on {self.names[fid]}: {h.detail or ''}"[:2000],
                        params={"rule": h.rule, "file_id": fid},
                        address=h.addresses[0] if h.addresses else None,
                    )
                )
        direct = self._direct_changes()
        moved_count = len(self.moved)
        affected = {d.address.file_id for d in direct} | {g.file_id for g in groups}
        base_refs = [self.models[f].file for f in self.changed]
        linked_refs = [self.models[f].file for f in self.files if f not in self.changed]
        model_versions = [self.models[f].id for f in self.changed] + [
            self.models[f].id for f in self.files if f not in self.changed and self.models[f].rules
        ]
        engines = {e: self.runs_a[e].version for e in self.engines}
        summary = ImpactSummary(
            direct_cells=len(direct),
            dependent_cells=len(self.dependents) + len(self.stray),
            moved_cells=moved_count,
            files_affected=len(affected),
            rules_checked=rules_checked,
            newly_violated=len(rules.newly_violated),
            unresolved=len(unresolved),
            engine_disagreements=n_dis,
        )
        created = self.run.o.clock()
        if created.tzinfo is None:
            created = created.replace(tzinfo=dt.UTC)
        return ImpactReport(
            id=self._report_id(),
            desk_id=self.run.desk_id,
            change_set_id=self.run.change_set_id,
            created_at=created,
            base_files=base_refs,
            linked_files=linked_refs,
            model_versions=model_versions,
            engines=engines,
            direct=direct,
            dependents=groups,
            rules=rules,
            formula_integrity=integrity,
            unresolved=unresolved,
            engine_disagreements=disagreements,
            uncomputed=uncomputed,
            summary=summary,
            blocking=blocking,
            reasons=reasons,
        )
