"""W4 structure discovery: tables, headers, columns, keys and formulas of a workbook, untold.

``discover_structure(source, structure) -> list[TableModel]`` is the package interface (PLAN revision 3,
section 6). ``discover(source, structure)`` returns the same tables with everything found on the way:
sheets, candidate keys, links by value inclusion between key columns, formula regions per column
(W3), cross-sheet and cross-workbook references (W1), unresolved formulas, title blocks, cells beside
tables, and one ``Finding`` per decision with its confidence and evidence.

Pipeline (pure: a ``CellSource`` and the X1 ``WorkbookStructure`` in, values out; no file, database or
network access; deterministic, every list sorted):

1. Layout (``discover_layout``): table objects as declared; other cells grouped into blocks; header,
   title, data and totals rows per block.
2. Columns (``discover_columns``): header text (multi-row joined with ' / '), type, role, locale,
   counts, with N1-N3 doing all number, date and identifier reading.
3. Formulas: W3 ``FormulaDependencyGraph.from_cells`` gives the formula regions and what they read;
   W1 parses each region's anchor for lookups, external references and comparisons with literals
   (a status signal).
4. Keys: value inclusion between columns finds references to other tables' keys (coverage on N3 match
   keys, so ي/ی spellings still meet); the primary key is the leftmost unique column that is not such
   a reference, preferring identifiers, then a unique pair; other unique columns are candidates.

Ids: a table is named after its sheet (``po_lines``), a column after its header (``unit_price``),
both as ASCII slugs. Persian and Arabic names have no ASCII slug, so such tables take the table
object's name or ``sheet<n>`` and such columns ``col_<letter>``. Ids are positional, not translated.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import itertools
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from desk.interfaces import (
    CellRecord,
    CellSource,
    FormulaContext,
    Ref,
    RefKind,
    TableObject,
    WorkbookStructure,
)
from desk.model import formula as fm
from desk.model.discover_columns import ColumnFacts, DateContext, profile_column, type_column
from desk.model.discover_layout import (
    DEFAULT_LIMITS,
    DiscoveryLimits,
    Layout,
    LimitExceeded,
    SheetGrid,
    blocks_of,
    clean_text,
    col_letter,
    find_layout,
    layout_from_table_object,
    merged_texts,
    parse_range,
    range_text,
)
from desk.model.graph import BookCells, FormulaDependencyGraph
from desk.normalize.keys import detect_script, match_key
from desk.types import (
    ColumnLocale,
    ColumnModel,
    ColumnType,
    ExternalWorkbook,
    FormulaRegion,
    KeyModel,
    RangeAddress,
    SheetModel,
    TableModel,
    UnresolvedItem,
)

__all__ = [
    "COMPONENT_VERSION",
    "DEFAULT_LIMITS",
    "DiscoveryLimits",
    "Finding",
    "ForeignKey",
    "LimitExceeded",
    "Reference",
    "StructureDiscovery",
    "discover",
    "discover_structure",
]

COMPONENT_VERSION = "w4-1"

_KEY_TYPES = (ColumnType.identifier, ColumnType.text, ColumnType.integer)
_FK_SOURCE_TYPES = (ColumnType.identifier, ColumnType.text)
_DEFAULT_FILE_ID = "fil_discovery"
_MAX_PAIR_COLUMNS = 12


# ===========================================================================
# Result types
# ===========================================================================


@dataclass(frozen=True, slots=True)
class Finding:
    """One decision of discovery, with how sure it is and why.

    ``kind``: table, header_rows, title_rows, totals_rows, column_type, column_role, calendar, key,
    candidate_key, foreign_key, formula_region, reference, unresolved, side_cells, block_skipped.
    ``subject``: ``table`` or ``table.column`` ids, or ``Sheet!range`` for things outside tables.
    """

    kind: str
    subject: str
    value: str
    confidence: float
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ForeignKey:
    """Values of a column found in another table's unique column (value inclusion)."""

    table_id: str
    column_id: str
    target_table_id: str
    target_column_id: str
    coverage: float  # share of the source's distinct values found in the target
    orphans: tuple[str, ...]  # source values not found (at most 20)
    lookalikes: int  # values found only after N3 folding (ي/ی, digit sets ...)
    confidence: float
    evidence: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Reference:
    """A formula region reading another sheet or another workbook."""

    kind: str  # cross_sheet | cross_workbook
    sheet: str
    range: str  # the reading region
    target_sheet: str | None
    target_range: str | None  # at the region's anchor
    external_index: int | None
    target_workbook: str | None  # external link target as stored (display only)
    formula: str  # R1C1 of the region
    table_id: str | None = None
    column_id: str | None = None


@dataclass(frozen=True, slots=True)
class StructureDiscovery:
    """Everything discovery found. ``tables`` is what ``discover_structure`` returns."""

    sheets: tuple[SheetModel, ...]
    tables: tuple[TableModel, ...]
    candidate_keys: tuple[tuple[str, KeyModel], ...]  # (table id, key)
    foreign_keys: tuple[ForeignKey, ...]
    formula_regions: tuple[FormulaRegion, ...]
    references: tuple[Reference, ...]
    unresolved: tuple[UnresolvedItem, ...]
    external_workbooks: tuple[ExternalWorkbook, ...]
    findings: tuple[Finding, ...]

    def table(self, table_id: str) -> TableModel:
        for t in self.tables:
            if t.id == table_id:
                return t
        raise KeyError(table_id)

    def findings_for(self, subject: str) -> list[Finding]:
        return [f for f in self.findings if f.subject == subject]


# ===========================================================================
# Ids
# ===========================================================================


def slug(text: str) -> str | None:
    """ASCII slug of a name (``Unit_Price`` -> ``unit_price``), or None when it has no Latin letters."""
    folded = unicodedata.normalize("NFKD", text)
    ascii_text = "".join(ch for ch in folded if ord(ch) < 128)
    if len(ascii_text.strip()) < 0.5 * len(text.strip()):
        return None
    s = re.sub(r"[^a-z0-9]+", "_", ascii_text.lower()).strip("_")
    if not s or not s[0].isalpha():
        return None
    return s[:64]


def _header_slug(header: str) -> str | None:
    """Slug of a header; for a joined two-row header ('Qty / تعداد') the first part that has one."""
    return slug(header) or next((s for part in header.split(" / ") if (s := slug(part))), None)


def _unique(base: str, used: set[str]) -> str:
    out, n = base, 2
    while out in used:
        suffix = f"_{n}"
        out = base[: 64 - len(suffix)] + suffix
        n += 1
    used.add(out)
    return out


# ===========================================================================
# Discovery
# ===========================================================================


@dataclass(slots=True)
class _Table:
    layout: Layout
    grid: SheetGrid
    sheet_index: int
    id: str = ""
    name: str = ""
    columns: list[tuple[int, str, str, list[str]]] = field(default_factory=list)  # col, letter, header, cells
    facts: dict[str, ColumnFacts] = field(default_factory=dict)  # by letter
    column_ids: dict[str, str] = field(default_factory=dict)  # letter -> id
    confidence: float = 0.9


def discover_structure(
    source: CellSource,
    structure: WorkbookStructure,
    *,
    today: dt.date | None = None,
    limits: DiscoveryLimits = DEFAULT_LIMITS,
) -> list[TableModel]:
    """W4 interface: the tables of a workbook version."""
    return list(discover(source, structure, today=today, limits=limits).tables)


_WHOLE_SHEET = "1:1048576"


def discover(
    source: CellSource,
    structure: WorkbookStructure,
    *,
    today: dt.date | None = None,
    limits: DiscoveryLimits = DEFAULT_LIMITS,
) -> StructureDiscovery:
    """Discover the structure of one workbook version.

    ``today`` bounds the dates N2 accepts as past (text dates in the future are not readings); it
    defaults to the current date. Pass it for reproducible results across days.

    All work is bounded by ``limits``. What passes a bound fails closed: the sheet, block or table is
    left out, an ``UnresolvedItem`` (kind ``other``) covers its range and a ``not_discovered`` finding
    names the limit. A sheet left out is not given to the dependency graph either.
    """
    today = today or dt.date.today()
    file_id = source.file.file_id if source.file is not None else _DEFAULT_FILE_ID
    findings: list[Finding] = []
    sheet_order = [s.name for s in structure.sheets] or list(source.sheet_names())
    sheet_index = {name: i for i, name in enumerate(sheet_order)}
    ctx0 = fm.context_from_structure(structure, sheet_order[0] if sheet_order else "Sheet1", "A1")

    limit_items: list[UnresolvedItem] = []

    def not_discovered(sheet: str, rng: str, what: str, err: LimitExceeded) -> None:
        detail = f"{what} not discovered: {err}"
        location = RangeAddress(sheet=sheet, range=rng)
        limit_items.append(
            UnresolvedItem(
                id=f"w4_limit_{len(limit_items) + 1}",
                kind="other",
                location=location,
                reach=[location],
                detail=detail,
            )
        )
        findings.append(Finding("not_discovered", f"{_quote(sheet)}!{rng}", err.limit, 1.0, (detail,)))

    # -- load cells ---------------------------------------------------------
    grids: dict[str, SheetGrid] = {}
    all_cells: list[CellRecord] = []
    total = 0
    for name in source.sheet_names():
        grid = SheetGrid(name, sheet_index.get(name, len(sheet_index)))
        sheet_cells: list[CellRecord] = []
        try:
            for cell in source.cells(name):
                if len(sheet_cells) >= limits.max_sheet_cells:
                    raise LimitExceeded("max_sheet_cells", len(sheet_cells) + 1, limits.max_sheet_cells)
                if total + len(sheet_cells) >= limits.max_workbook_cells:
                    raise LimitExceeded(
                        "max_workbook_cells", total + len(sheet_cells) + 1, limits.max_workbook_cells
                    )
                grid.add(cell)
                sheet_cells.append(cell)
            grid.finish(limits)
        except LimitExceeded as err:
            not_discovered(name, _WHOLE_SHEET, f"sheet {name}", err)
            continue  # stop reading it; nothing of it is kept
        total += len(sheet_cells)
        all_cells.extend(sheet_cells)
        grids[name] = grid
        for declared in grid.clamped:
            findings.append(
                Finding(
                    "merge_clamped",
                    f"{_quote(name)}!{declared}",
                    range_text(*grid.merges[parse_range(declared)[:2]]),
                    1.0,
                    ("merged area larger than max_merge_area: clamped to the sheet's filled extent",),
                )
            )

    # -- layout -------------------------------------------------------------
    tables: list[_Table] = []
    objects_by_sheet: dict[str, list[TableObject]] = defaultdict(list)
    for t in structure.table_objects:
        objects_by_sheet[t.sheet].append(t)
    for name, grid in grids.items():
        objs = sorted(objects_by_sheet.get(name, []), key=lambda t: parse_range(t.ref))
        for t in objs:
            try:
                layout = layout_from_table_object(grid, t, limits)
            except LimitExceeded as err:
                not_discovered(name, t.ref.replace("$", ""), f"table object {t.name}", err)
                continue
            tables.append(_Table(layout, grid, grid.index, confidence=1.0))
        rects = [parse_range(t.ref) for t in objs]
        try:
            blocks = blocks_of(grid, rects, limits)
        except LimitExceeded as err:
            not_discovered(name, _WHOLE_SHEET, f"the blocks of sheet {name}", err)
            continue
        for block in blocks:
            subject = f"{_quote(name)}!{block.range}"
            try:
                layout, reasons = find_layout(
                    grid, block, dataclasses.replace(ctx0, sheet=name, cell="A1"), limits
                )
            except LimitExceeded as err:
                not_discovered(name, block.range, f"block {block.range}", err)
                continue
            if layout is None or layout.row_count < 1:
                if block.cell_count >= 2:
                    findings.append(
                        Finding(
                            "block_skipped",
                            subject,
                            "no table",
                            0.8,
                            tuple(reasons[-3:] or ["no header row with data below it"]),
                        )
                    )
                continue
            tables.append(_Table(layout, grid, grid.index, confidence=layout.header_confidence))
    tables.sort(key=lambda t: (t.sheet_index, t.layout.header_rows[0], t.layout.c1))
    if len(tables) > limits.max_tables:
        err = LimitExceeded("max_tables", len(tables), limits.max_tables)
        dropped = tables[limits.max_tables :]
        tables = tables[: limits.max_tables]
        # Every dropped table is covered: each sheet that lost one is reported, with the dropped ranges.
        by_sheet: dict[str, list[str]] = {}
        for t in dropped:
            by_sheet.setdefault(t.grid.name, []).append(t.layout.range)
        for sheet_name, ranges in by_sheet.items():
            not_discovered(
                sheet_name, _WHOLE_SHEET, f"{len(ranges)} table(s) dropped: {', '.join(ranges[:20])}", err
            )

    # -- columns ------------------------------------------------------------
    date_ctx = _date_context(grids, tables, today)
    validations = _list_validations(structure, ctx0)
    literals = _compared_literals(grids, ctx0)
    for t in tables:
        _columns(t)
        _type_columns(t, date_ctx, validations, literals)

    # -- ids ----------------------------------------------------------------
    _assign_ids(tables, objects_by_sheet)

    # -- keys and references to other tables' keys --------------------------
    fks = _foreign_keys(tables, structure, validations)
    fk_sources = {(fk.table_id, fk.column_id) for fk in fks}
    for t in tables:
        for letter, f in t.facts.items():
            cid = t.column_ids[letter]
            if (
                f.type == ColumnType.text
                and f.code_like
                and (t.id, cid) in fk_sources
                and f.digit_set.value != "mixed"
            ):
                f.type, f.type_confidence = ColumnType.identifier, 0.85
                f.type_evidence.append("its values are another table's key: an identifier after all")
            if (
                f.type == ColumnType.identifier
                and f.identifier_scheme is None
                and f.unique_ratio >= 0.98
                and (t.id, cid) not in fk_sources
            ):
                f.identifier_scheme = "other"

    # -- formulas -----------------------------------------------------------
    regions, references, unresolved, externals = _formulas(file_id, structure, all_cells, grids, tables, ctx0)

    # -- models -------------------------------------------------------------
    models: list[TableModel] = []
    candidates: list[tuple[str, KeyModel]] = []
    for t in tables:
        model, cands, f_ = _table_model(t, fk_sources)
        models.append(model)
        candidates.extend((t.id, k) for k in cands)
        findings.extend(f_)
    for fk in fks:
        findings.append(
            Finding(
                "foreign_key",
                f"{fk.table_id}.{fk.column_id}",
                f"{fk.target_table_id}.{fk.target_column_id}",
                fk.confidence,
                fk.evidence,
            )
        )
    for rg in regions:
        subject = f"{rg.table_id}.{rg.column_id}" if rg.table_id else f"{_quote(rg.sheet)}!{rg.range}"
        findings.append(
            Finding(
                "formula_region",
                subject,
                rg.formula_r1c1,
                0.98,
                (
                    f"{rg.cell_count} cell(s) {rg.sheet}!{rg.range}",
                    *(f"reads {_addr(a)}" for a in rg.reads[:6]),
                ),
            )
        )
    for ref in references:
        subject = f"{ref.table_id}.{ref.column_id}" if ref.table_id else f"{_quote(ref.sheet)}!{ref.range}"
        target = (
            f"[{ref.external_index}] {ref.target_workbook} {ref.target_sheet}!{ref.target_range}"
            if ref.kind == "cross_workbook"
            else f"{ref.target_sheet}!{ref.target_range}"
        )
        findings.append(Finding("reference", subject, target, 0.98, (ref.formula,)))
    for u in unresolved:
        findings.append(
            Finding(
                "unresolved",
                f"{_quote(u.location.sheet)}!{u.location.range}",
                u.kind,
                0.95,
                (u.detail or "",),
            )
        )

    sheets = []
    for info in structure.sheets:
        sheets.append(
            SheetModel(
                name=info.name,
                index=info.index,
                state=info.state,
                rtl=info.rtl,
                used_range=info.used_range,
                protected=info.protected,
                table_ids=[t.id for t in tables if t.grid.name == info.name],
            )
        )
    findings.sort(key=lambda f: (f.kind, f.subject, f.value))
    return StructureDiscovery(
        sheets=tuple(sheets),
        tables=tuple(models),
        candidate_keys=tuple(candidates),
        foreign_keys=tuple(fks),
        formula_regions=tuple(regions),
        references=tuple(references),
        unresolved=tuple(unresolved) + tuple(limit_items),
        external_workbooks=tuple(externals),
        findings=tuple(findings),
    )


def _quote(sheet: str) -> str:
    return sheet if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", sheet) else "'" + sheet.replace("'", "''") + "'"


def _addr(a: RangeAddress) -> str:
    return f"{_quote(a.sheet)}!{a.range}"


# -- context for text dates ----------------------------------------------------


def _date_context(grids: Mapping[str, SheetGrid], tables: Sequence[_Table], today: dt.date) -> DateContext:
    lo: dt.date | None = None
    hi: dt.date | None = None
    for grid in grids.values():
        for cell in grid.cells.values():
            if cell.type == "d" and isinstance(cell.value, dt.datetime):
                d = cell.value.date()
                lo = d if lo is None or d < lo else lo
                hi = d if hi is None or d > hi else hi
    headers = []
    for t in tables:
        for r in t.layout.header_rows:
            headers.extend(clean_text(c.value) for c in t.grid.row_cells(r, t.layout.c1, t.layout.c2))
    script = str(detect_script(" ".join(headers))) if headers else None
    return DateContext(span=(lo, hi) if lo and hi else None, script=script, today=today)


# -- validation lists and literal comparisons -----------------------------------


@dataclass(frozen=True, slots=True)
class _Validation:
    sheet: str
    rects: tuple[tuple[int, int, int, int], ...]
    values: frozenset[str] | None  # literal list
    target: Ref | None  # list from a range


def _list_validations(structure: WorkbookStructure, ctx0: FormulaContext) -> list[_Validation]:
    out = []
    for dv in structure.data_validations:
        if dv.type != "list" or not dv.formula1:
            continue
        rects = []
        for part in dv.sqref.split():
            try:
                rects.append(parse_range(part))
            except ValueError:
                continue
        f1 = dv.formula1.strip()
        if f1.startswith('"') and f1.endswith('"'):
            vals = frozenset(v.strip() for v in f1[1:-1].split(",") if v.strip())
            out.append(_Validation(dv.sheet, tuple(rects), vals, None))
            continue
        parsed = fm.parse("=" + f1.lstrip("="), dataclasses.replace(ctx0, sheet=dv.sheet, cell="A1"))
        refs = [r for r in parsed.refs if r.sheet and r.range]
        if len(refs) == 1:
            out.append(_Validation(dv.sheet, tuple(rects), None, refs[0]))
    return out


def _validation_for(
    validations: Sequence[_Validation], sheet: str, col: int, r1: int, r2: int
) -> list[_Validation]:
    out = []
    for v in validations:
        if v.sheet != sheet:
            continue
        for rect in v.rects:
            if rect[1] <= col <= rect[3] and rect[0] <= r2 and rect[2] >= r1:
                out.append(v)
                break
    return out


def _compared_literals(
    grids: Mapping[str, SheetGrid], ctx0: FormulaContext
) -> dict[tuple[str, int], set[str]]:
    """(sheet, column) -> text literals that formulas compare cells of that column with."""
    out: dict[tuple[str, int], set[str]] = defaultdict(set)
    seen: set[tuple[str, str]] = set()
    for name, grid in grids.items():
        for cell in grid.cells.values():
            if cell.formula is None or '"' not in cell.formula:
                continue
            key = (name, cell.formula_r1c1 or cell.formula)
            if key in seen:
                continue
            seen.add(key)
            try:
                ast = fm.parse_ast(cell.formula)
            except Exception:
                continue
            for node in _walk(ast):
                if isinstance(node, fm.Binary) and node.op in ("=", "<>"):
                    pairs = [(node.left, node.right), (node.right, node.left)]
                    for a, b in pairs:
                        a, b = _strip(a), _strip(b)
                        if isinstance(a, fm.RefNode) and isinstance(b, fm.Str) and _one_column(a):
                            out[(a.sheet or name, a.area.c1)].add(b.value)  # type: ignore[union-attr]
                if isinstance(node, fm.Func) and fm.normalize_function_name(node.name) in (
                    "COUNTIF",
                    "SUMIF",
                    "AVERAGEIF",
                    "COUNTIFS",
                    "SUMIFS",
                    "AVERAGEIFS",
                ):
                    args = [_strip(x) for x in node.args]
                    fname = fm.normalize_function_name(node.name)
                    start = 1 if fname.endswith("IFS") and fname != "COUNTIFS" else 0
                    for i in range(start, len(args) - 1, 2):
                        rng, crit = args[i], args[i + 1]
                        if isinstance(rng, fm.RefNode) and isinstance(crit, fm.Str) and _one_column(rng):
                            out[(rng.sheet or name, rng.area.c1)].add(crit.value)  # type: ignore[union-attr]
    return out


def _strip(n: object) -> object:
    while isinstance(n, fm.Paren):
        n = n.expr
    return n


def _walk(node: object) -> Iterable[object]:
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        if isinstance(n, fm.Binary):
            stack.extend((n.left, n.right))
        elif isinstance(n, fm.Func | fm.Call):
            stack.extend(n.args)
            if isinstance(n, fm.Call):
                stack.append(n.callee)
        elif isinstance(n, fm.Unary | fm.Postfix):
            stack.append(n.operand)
        elif isinstance(n, fm.Paren):
            stack.append(n.expr)
        elif isinstance(n, fm.Array):
            for row in n.rows:
                stack.extend(row)


# -- columns ------------------------------------------------------------------------


def _columns(t: _Table) -> None:
    lay = t.layout
    names = list(lay.table_object.columns) if lay.table_object is not None else None
    for i, col in enumerate(range(lay.c1, lay.c2 + 1)):
        header, refs = merged_texts(t.grid, lay.header_rows, col)
        if names is not None and i < len(names) and not header:
            header = names[i]
        t.columns.append((col, col_letter(col), header, refs))


def _type_columns(
    t: _Table,
    date_ctx: DateContext,
    validations: Sequence[_Validation],
    literals: Mapping[tuple[str, int], set[str]],
) -> None:
    lay = t.layout
    for col, letter, header, refs in t.columns:
        cells = [t.grid.get(r, col) for r in range(lay.first_data_row, lay.last_data_row + 1)]
        prof = profile_column(col, letter, header, refs, cells)
        vals = _validation_for(validations, t.grid.name, col, lay.first_data_row, lay.last_data_row)
        literal_values = frozenset().union(*(v.values for v in vals if v.values)) if vals else frozenset()
        facts = type_column(
            prof,
            date_ctx,
            validation_values=literal_values or None,
            compared_literals=frozenset(literals.get((t.grid.name, col), set())),
        )
        if lay.table_object is not None and header in lay.table_object.calculated_columns:
            facts.role_evidence.append(
                f"table object {lay.table_object.name} declares {lay.table_object.calculated_columns[header]}"
            )
        t.facts[letter] = facts
    cur = next((letter for letter, f in t.facts.items() if f.currency_codes), None)
    for f in t.facts.values():
        if f.type == ColumnType.amount and f.currency is None and cur is not None:
            f.currency_column_letter = cur
            f.type_evidence.append(f"no currency in the header: currency per row from column {cur}")


def _assign_ids(tables: Sequence[_Table], objects_by_sheet: Mapping[str, Sequence[TableObject]]) -> None:
    used: set[str] = set()
    per_sheet = Counter(t.grid.name for t in tables)
    seen_on_sheet: Counter[str] = Counter()
    for t in tables:
        seen_on_sheet[t.grid.name] += 1
        obj = t.layout.table_object
        base = slug(t.grid.name)
        if base is None and obj is not None:
            base = slug(re.sub(r"^tbl_?", "", obj.name, flags=re.IGNORECASE)) or slug(obj.name)
        if base is None:
            base = f"sheet{t.sheet_index + 1}"
        if per_sheet[t.grid.name] > 1:
            base = f"{base}_{seen_on_sheet[t.grid.name]}"
        t.id = _unique(base, used)
        if obj is not None:
            t.name = obj.name
        else:
            t.name = t.grid.name if per_sheet[t.grid.name] == 1 else f"{t.grid.name} {t.layout.range}"
        cols_used: set[str] = set()
        for _col, letter, header, _refs in t.columns:
            cid = _header_slug(header) if header else None
            t.column_ids[letter] = _unique(cid or f"col_{letter.lower()}", cols_used)


# -- keys ---------------------------------------------------------------------------


def _foreign_keys(
    tables: Sequence[_Table], structure: WorkbookStructure, validations: Sequence[_Validation]
) -> list[ForeignKey]:
    targets = []
    for t in tables:
        for letter, f in t.facts.items():
            if f.type in _KEY_TYPES and f.required and f.unique_ratio >= 0.98 and len(f.values) >= 2:
                targets.append((t, letter, f))
    out: list[ForeignKey] = []
    for t in tables:
        for letter, f in t.facts.items():
            if f.type not in _FK_SOURCE_TYPES or len(f.values) < 2:
                continue
            best = None
            for tt, tl, tf in targets:
                if tt is t:
                    continue
                common = f.values & tf.values
                cov = len(common) / len(f.values)
                if cov < 0.9:
                    continue
                back = len(common) / len(tf.values)
                # Both columns unique and each mostly inside the other (PO numbers of PO and of
                # Shipments): the side with the higher coverage refers to the other; on a tie, the
                # table on the earlier sheet (or higher on the same sheet) holds the key.
                source_unique = f.required and f.unique_ratio >= 0.98 and back >= 0.9
                if source_unique and back > cov:
                    continue
                if (
                    source_unique
                    and back == cov
                    and (tt.sheet_index, tt.layout.header_rows[0]) > (t.sheet_index, t.layout.header_rows[0])
                ):
                    continue
                rank = (-cov, tt.sheet_index, tt.layout.header_rows[0], tl)
                if best is None or rank < best[0]:
                    best = (rank, tt, tl, tf, cov)
            if best is None:
                continue
            _, tt, tl, tf, cov = best
            raw_vals = {
                str(c.value).strip()
                for r in range(t.layout.first_data_row, t.layout.last_data_row + 1)
                if (c := t.grid.get(r, _col_of(t, letter))) is not None and c.value is not None
            }
            target_raw = {
                str(c.value).strip()
                for r in range(tt.layout.first_data_row, tt.layout.last_data_row + 1)
                if (c := tt.grid.get(r, _col_of(tt, tl))) is not None and c.value is not None
            }
            orphans = sorted(v for v in raw_vals if match_key(v) not in tf.values)[:20]
            lookalikes = sum(1 for v in raw_vals if v not in target_raw and match_key(v) in tf.values)
            ev = [
                f"{len(f.values & tf.values)} of {len(f.values)} distinct values found in "
                f"{tt.id}.{tt.column_ids[tl]} ({cov:.1%})"
            ]
            if orphans:
                ev.append(f"not found: {', '.join(orphans[:5])}")
            if lookalikes:
                ev.append(f"{lookalikes} value(s) match only after folding letters or digits (N3 match keys)")
            conf = 0.85 if cov == 1.0 else 0.75
            for v in _validation_for(
                validations, t.grid.name, _col_of(t, letter), t.layout.first_data_row, t.layout.last_data_row
            ):
                if v.target is not None and v.target.sheet == tt.grid.name:
                    rr = parse_range(v.target.range or "A1")
                    if rr[1] <= _col_of(tt, tl) <= rr[3]:
                        ev.append(
                            f"list validation of the column draws from {v.target.sheet}!{v.target.range}"
                        )
                        conf = 0.95
            out.append(
                ForeignKey(
                    t.id,
                    t.column_ids[letter],
                    tt.id,
                    tt.column_ids[tl],
                    round(cov, 6),
                    tuple(orphans),
                    lookalikes,
                    conf,
                    tuple(ev),
                )
            )
    out.sort(key=lambda k: (k.table_id, k.column_id))
    return out


def _col_of(t: _Table, letter: str) -> int:
    for col, lt, _h, _r in t.columns:
        if lt == letter:
            return col
    raise KeyError(letter)


def _keys(t: _Table, fk_sources: set[tuple[str, str]]) -> tuple[KeyModel | None, list[KeyModel], list[str]]:
    rows = t.layout.row_count
    eligible = [
        (letter, f)
        for letter, f in t.facts.items()
        if f.role == "input" and f.required and f.type in _KEY_TYPES and rows > 0
    ]
    type_rank = {ColumnType.identifier: 0, ColumnType.text: 1, ColumnType.integer: 2}
    singles = []
    free_form = []  # code-like text that is not an identifier ('@' format, mixed digits): candidates only
    for i, (letter, f) in enumerate(eligible):
        if f.type == ColumnType.integer and not _id_like_integer(t, letter):
            continue  # a unique quantity is a coincidence, not a key
        if f.unique_ratio >= 0.98:
            fk = (t.id, t.column_ids[letter]) in fk_sources
            entry = ((fk, type_rank[f.type], i), letter, f)
            (free_form if f.type == ColumnType.text and f.code_like else singles).append(entry)
    singles.sort(key=lambda s: s[0])
    keys: list[KeyModel] = []
    ev: list[str] = []
    primary = None
    if singles:
        _, letter, f = singles[0]
        fk = (t.id, t.column_ids[letter]) in fk_sources
        conf = 0.95 if f.unique_ratio == 1.0 else 0.8
        if fk:
            conf = min(conf, 0.75)
        if f.type != ColumnType.identifier:
            conf = min(conf, 0.85)
        primary = KeyModel(
            id="pk",
            columns=[t.column_ids[letter]],
            kind="primary",
            unique_ratio=f.unique_ratio,
            stable_across_versions=None,
            confidence=conf,
        )
        ev.append(
            f"{t.column_ids[letter]} ({letter}): {f.distinct} distinct of {rows} rows "
            f"(unique ratio {f.unique_ratio}), {f.type.value}{', refers to another table' if fk else ''}"
        )
        for n, (_, cl, cf) in enumerate(singles[1:] + free_form, start=1):
            keys.append(
                KeyModel(
                    id=f"ck{n}",
                    columns=[t.column_ids[cl]],
                    kind="candidate",
                    unique_ratio=cf.unique_ratio,
                    stable_across_versions=None,
                    confidence=0.7,
                )
            )
    else:
        # identifier and id-like integer columns, leftmost first (bounded: pairs are tested row by row)
        pair_cands = [(lt, f) for lt, f in eligible if f.type != ColumnType.text][:_MAX_PAIR_COLUMNS]
        best = None
        for i in range(len(pair_cands)):
            for j in range(i + 1, len(pair_cands)):
                (la, fa), (lb, fb) = pair_cands[i], pair_cands[j]
                ratio = _pair_ratio(t, la, lb)
                if ratio >= 0.98:
                    rank = (
                        ColumnType.identifier not in (fa.type, fb.type),
                        -ratio,
                        i,
                        j,
                    )
                    if best is None or rank < best[0]:
                        best = (rank, la, lb, ratio)
        if best is not None:
            _, la, lb, ratio = best
            primary = KeyModel(
                id="pk",
                columns=[t.column_ids[la], t.column_ids[lb]],
                kind="primary",
                unique_ratio=ratio,
                stable_across_versions=None,
                confidence=0.85 if ratio == 1.0 else 0.7,
            )
            ev.append(
                f"no single unique column; {t.column_ids[la]} + {t.column_ids[lb]} unique over {rows} rows "
                f"(ratio {ratio})"
            )
        else:
            ev.append("no unique column or pair of columns")
        for n, (_, cl, cf) in enumerate(free_form, start=1):
            keys.append(
                KeyModel(
                    id=f"ck{n}",
                    columns=[t.column_ids[cl]],
                    kind="candidate",
                    unique_ratio=cf.unique_ratio,
                    stable_across_versions=None,
                    confidence=0.5,
                )
            )
    return primary, keys, ev


_ID_WORDS = frozenset(
    match_key(w)
    for w in (
        "id",
        "no",
        "nr",
        "number",
        "num",
        "code",
        "key",
        "ref",
        "شماره",
        "کد",
        "ردیف",
        "رقم",
        "الرقم",
        "رمز",
    )
)


def _one_column(ref: fm.RefNode) -> bool:
    """A same-workbook reference to cells of one column."""
    area = ref.area
    return ref.workbook is None and area is not None and area.c1 is not None and area.c1 == area.c2


def _id_like_integer(t: _Table, letter: str) -> bool:
    """An integer column that numbers rows: increasing down the table, or named like a number/code."""
    header = next(h for _c, lt, h, _r in t.columns if lt == letter)
    words = set(re.split(r"[\s_/.\-]+", match_key(header))) if header else set()
    if words & _ID_WORDS:
        return True
    col = _col_of(t, letter)
    vals = []
    for r in range(t.layout.first_data_row, t.layout.last_data_row + 1):
        c = t.grid.get(r, col)
        if c is not None and c.type == "n":
            vals.append(c.value)
    return len(vals) >= 2 and all(a < b for a, b in itertools.pairwise(vals))


def _pair_ratio(t: _Table, la: str, lb: str) -> float:
    ca, cb = _col_of(t, la), _col_of(t, lb)
    pairs = []
    for r in range(t.layout.first_data_row, t.layout.last_data_row + 1):
        a, b = t.grid.get(r, ca), t.grid.get(r, cb)
        pairs.append((str(a.value) if a else "", str(b.value) if b else ""))
    return round(len(set(pairs)) / len(pairs), 6) if pairs else 0.0


# -- formulas ---------------------------------------------------------------------


def _formulas(
    file_id: str,
    structure: WorkbookStructure,
    cells: Sequence[CellRecord],
    grids: Mapping[str, SheetGrid],
    tables: Sequence[_Table],
    ctx0: FormulaContext,
) -> tuple[list[FormulaRegion], list[Reference], list[UnresolvedItem], list[ExternalWorkbook]]:
    if not any(c.formula is not None for c in cells):
        return [], [], [], list(structure.external_links)
    graph = FormulaDependencyGraph.from_cells([BookCells(file_id, structure, cells)])
    summary = graph.to_summary(file_id)
    externals = {x.index: x.target for x in structure.external_links}
    regions: list[FormulaRegion] = []
    references: list[Reference] = []
    by_sheet: dict[str, list[_Table]] = defaultdict(list)
    for t in tables:
        by_sheet[t.grid.name].append(t)
    for rg in summary.regions:
        r1, c1, _r2, c2 = parse_range(rg.range)
        tid = cid = None
        for t in by_sheet.get(rg.sheet, ()):
            lay = t.layout
            if lay.c1 <= c1 <= lay.c2 and lay.first_data_row <= r1 <= lay.last_data_row:
                tid = t.id
                if c1 == c2:
                    cid = t.column_ids.get(col_letter(c1))
                break
        reads = [a if a.file_id != file_id else a.model_copy(update={"file_id": None}) for a in rg.reads]
        regions.append(rg.model_copy(update={"table_id": tid, "column_id": cid, "reads": reads}))
        anchor = range_text(r1, c1, r1, c1)
        grid = grids.get(rg.sheet)
        anchor_cell = grid.get(r1, c1) if grid is not None else None
        if anchor_cell is None or anchor_cell.formula is None:
            continue
        parsed = fm.parse(anchor_cell.formula, dataclasses.replace(ctx0, sheet=rg.sheet, cell=anchor))
        seen: set[tuple[str, str | None, int | None]] = set()
        for ref in parsed.refs:
            ext = ref.external_index
            if ext is None and ref.kind != RefKind.external and (ref.sheet in (None, rg.sheet)):
                continue
            key = (ref.sheet, ref.range, ext)
            if key in seen:
                continue
            seen.add(key)
            references.append(
                Reference(
                    kind="cross_workbook"
                    if ext is not None or ref.kind == RefKind.external
                    else "cross_sheet",
                    sheet=rg.sheet,
                    range=rg.range,
                    target_sheet=ref.sheet,
                    target_range=ref.range,
                    external_index=ext,
                    target_workbook=externals.get(ext) if ext is not None else None,
                    formula=rg.formula_r1c1,
                    table_id=tid,
                    column_id=cid,
                )
            )
    unresolved = [
        u.model_copy(
            update={
                "location": u.location.model_copy(update={"file_id": None}),
                "reach": [
                    a.model_copy(update={"file_id": None}) if a.file_id == file_id else a for a in u.reach
                ],
            }
        )
        for u in graph.unresolved_items(file_id)
    ]
    return regions, references, unresolved, list(summary.external_workbooks)


# -- models -----------------------------------------------------------------------


def _table_model(
    t: _Table, fk_sources: set[tuple[str, str]]
) -> tuple[TableModel, list[KeyModel], list[Finding]]:
    lay = t.layout
    findings: list[Finding] = []
    cols: list[ColumnModel] = []
    for _col, letter, header, refs in t.columns:
        f = t.facts[letter]
        cid = t.column_ids[letter]
        cur_col = t.column_ids.get(f.currency_column_letter) if f.currency_column_letter else None
        locale = ColumnLocale(
            digit_set=f.digit_set,
            calendar=f.calendar,
            date_storage=f.date_storage,  # type: ignore[arg-type]
            date_order=f.date_order,  # type: ignore[arg-type]
            currency=f.currency,
            currency_column=cur_col,
            unit=f.unit if f.currency is None else None,
            multiplier=f.multiplier,
            number_format=f.number_format,
        )
        conf = round(min(f.type_confidence, f.role_confidence), 4)
        cols.append(
            ColumnModel(
                id=cid,
                header=header,
                header_cells=refs,
                letter=letter,
                type=f.type,
                role=f.role,  # type: ignore[arg-type]
                formula_r1c1=f.formula_r1c1,
                required=f.required,
                identifier_scheme=f.identifier_scheme,  # type: ignore[arg-type]
                locale=locale,
                non_empty=f.non_empty,
                distinct=f.distinct,
                confidence=conf,
            )
        )
        subject = f"{t.id}.{cid}"
        findings.append(
            Finding("column_type", subject, f.type.value, round(f.type_confidence, 4), tuple(f.type_evidence))
        )
        findings.append(
            Finding(
                "column_role",
                subject,
                f.role + (f" {f.formula_r1c1}" if f.formula_r1c1 else ""),
                round(f.role_confidence, 4),
                tuple(f.role_evidence),
            )
        )
    primary, cands, key_ev = _keys(t, fk_sources)
    keys = [primary] if primary else []
    if primary:
        findings.append(Finding("key", t.id, "+".join(primary.columns), primary.confidence, tuple(key_ev)))
    for k in cands:
        findings.append(
            Finding(
                "candidate_key", t.id, "+".join(k.columns), k.confidence, (f"unique ratio {k.unique_ratio}",)
            )
        )
    findings.append(Finding("table", t.id, f"{t.grid.name}!{lay.range}", t.confidence, tuple(lay.evidence)))
    findings.append(
        Finding(
            "header_rows",
            t.id,
            ",".join(map(str, lay.header_rows)),
            lay.header_confidence,
            tuple(lay.evidence),
        )
    )
    if lay.title_rows:
        findings.append(
            Finding(
                "title_rows",
                t.id,
                ",".join(map(str, lay.title_rows)),
                0.9,
                (f"rows above header {lay.header_rows[0]}",),
            )
        )
    if lay.totals_rows:
        findings.append(
            Finding(
                "totals_rows",
                t.id,
                ",".join(map(str, lay.totals_rows)),
                lay.totals_confidence,
                tuple(lay.totals_evidence),
            )
        )
    if lay.side_cells:
        findings.append(
            Finding(
                "side_cells",
                t.id,
                ",".join(lay.side_cells[:20]),
                0.8,
                ("cells touching the table outside its header columns and rows",),
            )
        )
    col_conf = min((c.confidence for c in cols), default=1.0)
    model = TableModel(
        id=t.id,
        name=t.name,
        sheet=t.grid.name,
        range=lay.range,
        header_rows=lay.header_rows,
        first_data_row=lay.first_data_row,
        last_data_row=lay.last_data_row,
        totals_rows=lay.totals_rows,
        table_object=lay.table_object.name if lay.table_object is not None else None,
        source="table_object" if lay.table_object is not None else "inferred",
        columns=cols,
        keys=keys,
        row_count=lay.row_count,
        confidence=round(
            min(t.confidence, max(col_conf, 0.5)) if lay.table_object is None else t.confidence, 4
        ),
    )
    return model, cands, findings
