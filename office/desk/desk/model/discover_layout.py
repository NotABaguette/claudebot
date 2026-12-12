"""W4 layout: where the tables are on a sheet.

Cells of a sheet are grouped into *blocks* (8-connected groups of non-empty cells; a merged area
counts as filled over its whole extent, so a merged title joins what it touches and two tables with
an empty column between them are two blocks). In each block the header is the first row whose cells
are all constant text, at least two of them, covering most of the columns that hold data below it.
Rows above the header are a *title block*. Rows below are data until the first row with nothing in
the header's columns; at the bottom, rows whose formulas aggregate the column above them (``SUM`` and
the like over the data rows) or that are labelled as totals are *totals rows*.

A second (and third) header row is taken when the row above it has a merged group header or gaps it
fills, or when the two rows are the same headers in two scripts (bilingual: Latin above Persian or
Arabic, or the reverse). Excel table objects (ListObjects) are taken as declared and their cells are
removed before blocks are formed.

Nothing here reads files: it works on ``CellRecord`` values from any ``CellSource``.

All work is bounded by :class:`DiscoveryLimits`. A merged area larger than ``max_merge_area`` is clamped
to the sheet's filled extent before it is used (cells beyond the last value hold nothing to find);
past the remaining budgets :class:`LimitExceeded` is raised and the caller reports the sheet, block or
table as not discovered.
"""

from __future__ import annotations

import bisect
import dataclasses
import re
from collections import deque
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from desk.interfaces import CellRecord, FormulaContext, TableObject
from desk.model import formula as fm
from desk.normalize.chars import BIDI_CONTROLS
from desk.normalize.keys import detect_script, match_key

__all__ = [
    "DEFAULT_LIMITS",
    "Block",
    "DiscoveryLimits",
    "Layout",
    "LimitExceeded",
    "SheetGrid",
    "blocks_of",
    "col_letter",
    "find_layout",
    "layout_from_table_object",
    "parse_range",
    "range_text",
]

Rect = tuple[int, int, int, int]  # r1, c1, r2, c2 (1-based, inclusive)

_AGGREGATES = frozenset(
    {"SUM", "SUBTOTAL", "AGGREGATE", "AVERAGE", "COUNT", "COUNTA", "MIN", "MAX", "SUMPRODUCT", "PRODUCT"}
)
# Words that label a totals row, compared on N3 match keys (letters folded, '_' and spaces equal).
_TOTAL_WORDS = frozenset(
    match_key(w)
    for w in (
        "total",
        "totals",
        "grand total",
        "sum",
        "subtotal",
        "sub total",
        "جمع",
        "جمع کل",
        "مجموع",
        "جمع کل",
        "کل",
        "الإجمالي",
        "الاجمالي",
        "المجموع",
        "إجمالي",
        "اجمالي",
        "المجموع الكلي",
    )
)
_HEADER_SCAN_ROWS = 15
_BELOW_SCAN_ROWS = 30
_MAX_HEADER_ROWS = 3
_MAX_TOTALS_ROWS = 2


def col_letter(col: int) -> str:
    s = ""
    while col:
        col, rem = divmod(col - 1, 26)
        s = chr(65 + rem) + s
    return s


_CELL_RE = re.compile(r"^\$?([A-Z]{1,3})\$?([0-9]+)$")


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n


def parse_range(text: str) -> Rect:
    """'A1:C5' or 'B2' to (r1, c1, r2, c2)."""
    parts = text.replace("$", "").split(":")
    m1 = _CELL_RE.match(parts[0])
    m2 = _CELL_RE.match(parts[-1])
    if not m1 or not m2:
        raise ValueError(f"not a cell range: {text!r}")
    r1, c1 = int(m1.group(2)), _col_index(m1.group(1))
    r2, c2 = int(m2.group(2)), _col_index(m2.group(1))
    return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)


def range_text(r1: int, c1: int, r2: int, c2: int) -> str:
    a = f"{col_letter(c1)}{r1}"
    b = f"{col_letter(c2)}{r2}"
    return a if a == b else f"{a}:{b}"


def clean_text(value: object) -> str:
    """Header or label text as written, without bidi controls and outer spaces (ZWNJ is kept: it is
    part of Persian spelling)."""
    return "".join(ch for ch in str(value) if ch not in BIDI_CONTROLS).strip()


@dataclass(frozen=True, slots=True)
class DiscoveryLimits:
    """Bounds on all work of W4. Defaults admit any sheet a person keeps by hand, and far more."""

    max_sheet_cells: int = 2_000_000  # non-empty cells read from one sheet
    max_workbook_cells: int = 10_000_000  # all sheets together
    max_merge_area: int = 100_000  # a larger merged area is clamped to the sheet's filled extent
    max_merged_cells: int = 2_000_000  # cells covered by merged areas of one sheet, after clamping
    max_blocks: int = 100_000  # groups of touching cells on one sheet
    max_table_cells: int = 5_000_000  # rows x columns of one table (a table object after clamping)
    max_tables: int = 10_000  # tables in one workbook


DEFAULT_LIMITS = DiscoveryLimits()


class LimitExceeded(Exception):
    """A :class:`DiscoveryLimits` bound was passed; what it covers is not discovered."""

    def __init__(self, limit: str, value: int, maximum: int) -> None:
        super().__init__(f"discovery limit {limit} exceeded ({value} > {maximum})")
        self.limit, self.value, self.maximum = limit, value, maximum


@dataclass(slots=True)
class SheetGrid:
    """The non-empty cells of one sheet, by position, with merged areas.

    Fill it with :meth:`add`, then call :meth:`finish` once before use: it clamps oversized merged
    areas, checks the merge budget and builds the per-row index.
    """

    name: str
    index: int
    cells: dict[tuple[int, int], CellRecord] = field(default_factory=dict)
    merges: dict[tuple[int, int], Rect] = field(default_factory=dict)  # anchor -> merged rect
    merged_of: dict[tuple[int, int], tuple[int, int]] = field(default_factory=dict)  # cell -> anchor
    row_cols: dict[int, list[int]] = field(default_factory=dict)  # row -> sorted columns with a cell
    extent: Rect | None = None  # bounding box of the cells
    clamped: list[str] = field(default_factory=list)  # merged areas clamped to the extent, as declared

    def add(self, cell: CellRecord) -> None:
        self.cells[(cell.row, cell.col)] = cell
        if cell.merged_in:
            rect = parse_range(cell.merged_in)
            anchor = (rect[0], rect[1])
            if anchor not in self.merges:
                self.merges[anchor] = rect

    def finish(self, limits: DiscoveryLimits = DEFAULT_LIMITS) -> None:
        if self.cells:
            rows = [r for r, _ in self.cells]
            cols = [c for _, c in self.cells]
            self.extent = (min(rows), min(cols), max(rows), max(cols))
        covered = 0
        for anchor, rect in sorted(self.merges.items()):
            area = (rect[2] - rect[0] + 1) * (rect[3] - rect[1] + 1)
            if area > limits.max_merge_area and self.extent is not None:
                e = self.extent
                clamped = (
                    rect[0],
                    rect[1],
                    min(rect[2], max(e[2], rect[0])),
                    min(rect[3], max(e[3], rect[1])),
                )
                self.clamped.append(range_text(*rect))
                self.merges[anchor] = rect = clamped
                area = (rect[2] - rect[0] + 1) * (rect[3] - rect[1] + 1)
            covered += area
            if covered > limits.max_merged_cells:
                raise LimitExceeded("max_merged_cells", covered, limits.max_merged_cells)
        for anchor, rect in self.merges.items():
            for r in range(rect[0], rect[2] + 1):
                for c in range(rect[1], rect[3] + 1):
                    self.merged_of[(r, c)] = anchor
        by_row: dict[int, list[int]] = {}
        for r, c in self.cells:
            by_row.setdefault(r, []).append(c)
        self.row_cols = {r: sorted(cs) for r, cs in by_row.items()}

    def get(self, row: int, col: int) -> CellRecord | None:
        return self.cells.get((row, col))

    def shown(self, row: int, col: int) -> CellRecord | None:
        """The cell, or the anchor of the merged area that covers it."""
        cell = self.cells.get((row, col))
        if cell is not None:
            return cell
        anchor = self.merged_of.get((row, col))
        return self.cells.get(anchor) if anchor else None

    def row_cells(self, row: int, c1: int, c2: int) -> list[CellRecord]:
        """Cells of ``row`` in columns c1..c2, left to right (work in proportion to the row's cells)."""
        cols = self.row_cols.get(row)
        if not cols:
            return []
        lo, hi = bisect.bisect_left(cols, c1), bisect.bisect_right(cols, c2)
        return [self.cells[(row, c)] for c in cols[lo:hi]]


def is_filled(cell: CellRecord | None) -> bool:
    if cell is None:
        return False
    if cell.formula is not None:
        return True
    if cell.type == "empty" or cell.value is None:
        return False
    return not (isinstance(cell.value, str) and not cell.value.strip())


def is_constant_text(cell: CellRecord | None) -> bool:
    return (
        cell is not None
        and cell.formula is None
        and cell.type == "s"
        and isinstance(cell.value, str)
        and bool(clean_text(cell.value))
    )


@dataclass(frozen=True, slots=True)
class Block:
    """A group of touching non-empty cells."""

    sheet: str
    r1: int
    c1: int
    r2: int
    c2: int
    cell_count: int
    members: tuple[tuple[int, int], ...] = field(default=(), compare=False, repr=False)

    @property
    def range(self) -> str:
        return range_text(self.r1, self.c1, self.r2, self.c2)


def blocks_of(
    grid: SheetGrid, exclude: Sequence[Rect] = (), limits: DiscoveryLimits = DEFAULT_LIMITS
) -> list[Block]:
    """8-connected groups of filled cells (merged areas filled over their extent), outside ``exclude``.

    Each block keeps its member positions, so later steps look only at their own cells.
    """

    def excluded(r: int, c: int) -> bool:
        return any(e[0] <= r <= e[2] and e[1] <= c <= e[3] for e in exclude)

    occupied: set[tuple[int, int]] = set()
    for (r, c), cell in grid.cells.items():
        if is_filled(cell) and not excluded(r, c):
            occupied.add((r, c))
            rect = grid.merges.get((r, c))
            if rect:
                for rr in range(rect[0], rect[2] + 1):
                    for cc in range(rect[1], rect[3] + 1):
                        occupied.add((rr, cc))
    seen: set[tuple[int, int]] = set()
    out: list[Block] = []
    for start in sorted(occupied):
        if start in seen:
            continue
        seen.add(start)
        queue = deque([start])
        r1 = r2 = start[0]
        c1 = c2 = start[1]
        count = 0
        members: list[tuple[int, int]] = []
        while queue:
            r, c = queue.popleft()
            count += 1
            members.append((r, c))
            r1, r2, c1, c2 = min(r1, r), max(r2, r), min(c1, c), max(c2, c)
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    nb = (r + dr, c + dc)
                    if nb in occupied and nb not in seen:
                        seen.add(nb)
                        queue.append(nb)
        out.append(Block(grid.name, r1, c1, r2, c2, count, tuple(sorted(members))))
        if len(out) > limits.max_blocks:
            raise LimitExceeded("max_blocks", len(out), limits.max_blocks)
    out.sort(key=lambda b: (b.r1, b.c1))
    return out


@dataclass(slots=True)
class Layout:
    """Where one table lies: header, data and totals rows, its columns, and why."""

    sheet: str
    c1: int
    c2: int
    header_rows: list[int]
    first_data_row: int
    last_data_row: int
    totals_rows: list[int] = field(default_factory=list)
    title_rows: list[int] = field(default_factory=list)
    table_object: TableObject | None = None
    header_confidence: float = 0.9
    totals_confidence: float = 0.0
    evidence: list[str] = field(default_factory=list)
    totals_evidence: list[str] = field(default_factory=list)
    side_cells: list[str] = field(default_factory=list)

    @property
    def range(self) -> str:
        """Header to last data row (totals rows are listed apart, as the T1 expected models do)."""
        bottom = max(self.last_data_row, self.header_rows[-1])
        return range_text(self.header_rows[0], self.c1, bottom, self.c2)

    @property
    def row_count(self) -> int:
        return max(0, self.last_data_row - self.first_data_row + 1)


def layout_from_table_object(
    grid: SheetGrid, t: TableObject, limits: DiscoveryLimits = DEFAULT_LIMITS
) -> Layout:
    """The layout a table object declares, clamped to the cells the sheet holds.

    A declared range that runs past the sheet's last filled row (beyond its own totals rows) or last
    filled column is cut back to them, with evidence; its declared totals rows then lie in empty rows
    and are dropped. Past ``max_table_cells`` (after clamping) :class:`LimitExceeded` is raised.
    """
    r1, c1, r2, c2 = parse_range(t.ref)
    span = r2 - r1 + 1
    # Declared counts are untrusted: clamp them to the declared row span before any use.
    hcount = min(max(1, t.header_row_count), span)  # a table without a header row still names its columns
    ev = [
        f"Excel table object {t.name} at {t.ref} "
        f"({t.header_row_count} header, {t.totals_row_count} totals row)"
    ]
    totals_count = max(0, min(t.totals_row_count, span - hcount))
    e = grid.extent or (r1, c1, r1, c1)
    if r2 > e[2] + totals_count:
        r2 = max(e[2], r1 + hcount - 1)
        totals_count = 0
        ev.append(f"the declared range runs past the sheet's last filled row: rows cut back to {r2}")
    if c2 > e[3]:
        c2 = max(e[3], c1)
        ev.append(f"the declared range runs past the sheet's last filled column: columns cut back to {c2}")
    area = (r2 - r1 + 1) * (c2 - c1 + 1)
    if area > limits.max_table_cells:
        raise LimitExceeded("max_table_cells", area, limits.max_table_cells)
    header_rows = list(range(r1, r1 + hcount))
    totals = list(range(r2 - totals_count + 1, r2 + 1)) if totals_count else []
    first = r1 + hcount
    last = (totals[0] - 1) if totals else r2
    if t.header_row_count == 0:
        ev.append("the table object declares no header row: its first row is taken as the header")
    return Layout(
        sheet=grid.name,
        c1=c1,
        c2=c2,
        header_rows=header_rows,
        first_data_row=first,
        last_data_row=last,
        totals_rows=totals,
        table_object=t,
        header_confidence=1.0,
        totals_confidence=1.0 if totals else 0.0,
        evidence=ev,
        totals_evidence=[f"declared by table object {t.name}"] if totals else [],
    )


def _script(texts: Iterable[str]) -> str:
    joined = " ".join(texts)
    return str(detect_script(joined))


def _row_span(grid: SheetGrid, row: int, c1: int, c2: int) -> list[int]:
    """Columns of ``row`` in [c1, c2] that show a value (merged areas count over their width)."""
    cols = []
    for col in range(c1, c2 + 1):
        if is_filled(grid.shown(row, col)):
            cols.append(col)
    return cols


def _has_horizontal_merge(grid: SheetGrid, row: int, c1: int, c2: int) -> bool:
    for col in range(c1, c2 + 1):
        anchor = grid.merged_of.get((row, col))
        if anchor:
            rect = grid.merges[anchor]
            if rect[3] > rect[1] and rect[0] <= row <= rect[2]:
                return True
    return False


def _header_candidate(grid: SheetGrid, block: Block, row: int) -> tuple[bool, str]:
    cells = grid.row_cells(row, block.c1, block.c2)
    if len(cells) < 2:
        return False, "fewer than two cells"
    if not all(is_constant_text(c) for c in cells):
        return False, "not all constant text"
    texts = [match_key(clean_text(c.value)) for c in cells]
    if len(set(texts)) != len(texts):
        return False, "repeated texts"
    below = set()
    for r in range(row + 1, min(block.r2, row + _BELOW_SCAN_ROWS) + 1):
        below.update(c.col for c in grid.row_cells(r, block.c1, block.c2) if is_filled(c))
    if not below:
        return False, "nothing below"
    span = set(_row_span(grid, row, block.c1, block.c2))
    covered = len(span & below) / len(below)
    if covered < 0.6:
        return False, f"covers {covered:.0%} of the columns below"
    return True, f"{len(cells)} text cells covering {covered:.0%} of the columns with data below"


def find_layout(
    grid: SheetGrid,
    block: Block,
    ctx: FormulaContext | None = None,
    limits: DiscoveryLimits = DEFAULT_LIMITS,
) -> tuple[Layout | None, list[str]]:
    """Header, data and totals rows of a block, or None with the reasons when it holds no table.

    Raises :class:`LimitExceeded` when the table found would pass ``max_table_cells``.
    """
    reasons: list[str] = []
    header = None
    for row in range(block.r1, min(block.r2 - 1, block.r1 + _HEADER_SCAN_ROWS) + 1):
        ok, why = _header_candidate(grid, block, row)
        if ok:
            header = row
            reasons.append(f"row {row}: header ({why})")
            break
        if grid.row_cells(row, block.c1, block.c2):
            reasons.append(f"row {row}: not a header ({why})")
    if header is None:
        return None, reasons

    header_rows = [header]
    conf = 0.95
    while len(header_rows) < _MAX_HEADER_ROWS:
        nxt = header_rows[-1] + 1
        if nxt >= block.r2:
            break
        cells = grid.row_cells(nxt, block.c1, block.c2)
        if not cells or not all(is_constant_text(c) for c in cells):
            break
        top = header_rows[-1]
        top_span = set(_row_span(grid, top, block.c1, block.c2))
        nxt_span = {c.col for c in cells}
        top_texts = [clean_text(c.value) for c in grid.row_cells(top, block.c1, block.c2)]
        nxt_texts = [clean_text(c.value) for c in cells]
        merged = _has_horizontal_merge(grid, top, block.c1, block.c2)
        # A sparse group header: the row below names columns the row above leaves blank.
        fills_gaps = bool(nxt_span - top_span) and len(top_span) < len(nxt_span)
        s_top, s_nxt = _script(top_texts), _script(nxt_texts)
        # Bilingual: every cell of one row Latin, every cell of the other Persian or Arabic, same
        # columns, and no digits anywhere (a data row of codes and names is not a header).
        family = {"persian": "arabic_script", "arabic": "arabic_script"}
        top_scripts = {family.get(_script([t]), _script([t])) for t in top_texts}
        nxt_scripts = {family.get(_script([t]), _script([t])) for t in nxt_texts}
        bilingual = (
            len(top_scripts) == 1
            and len(nxt_scripts) == 1
            and top_scripts != nxt_scripts
            and "latin" in (s_top, s_nxt)
            and {s_top, s_nxt} <= {"latin", "persian", "arabic"}
            and nxt_span == {c.col for c in grid.row_cells(top, block.c1, block.c2)}
            and not any(ch.isdigit() for t in top_texts + nxt_texts for ch in t)
        )
        if merged or (fills_gaps and len(nxt_span) >= 2):
            kind = "merged" if merged else "sparse"
            reasons.append(f"row {nxt}: second header row (group header above it {kind})")
        elif bilingual:
            reasons.append(f"row {nxt}: second header row (same headers in {s_nxt} under {s_top})")
        else:
            break
        header_rows.append(nxt)
        conf = 0.9

    cols: list[int] = []
    for r in header_rows:
        cols.extend(_row_span(grid, r, block.c1, block.c2))
    c1, c2 = min(cols), max(cols)
    first = header_rows[-1] + 1
    last = header_rows[-1]
    for r in range(first, block.r2 + 1):
        if any(is_filled(c) for c in grid.row_cells(r, c1, c2)):
            last = r
        else:
            break
    area = (last - header_rows[0] + 1) * (c2 - c1 + 1)
    if area > limits.max_table_cells:
        raise LimitExceeded("max_table_cells", area, limits.max_table_cells)
    title_rows = [r for r in range(block.r1, header_rows[0]) if grid.row_cells(r, block.c1, block.c2)]
    if title_rows:
        reasons.append(f"rows {title_rows[0]}-{title_rows[-1]}: title block above the header")
    layout = Layout(
        sheet=grid.name,
        c1=c1,
        c2=c2,
        header_rows=header_rows,
        first_data_row=first,
        last_data_row=last,
        title_rows=title_rows,
        header_confidence=conf,
        evidence=reasons,
    )
    _find_totals(grid, layout, ctx)
    side = []
    bottom = max(last, *(layout.totals_rows or [last]))
    titles = set(title_rows)
    for r, c in block.members:  # the block's own cells only: linear in the sheet over all blocks
        cell = grid.cells.get((r, c))
        if cell is not None and is_filled(cell):
            inside = header_rows[0] <= r <= bottom and c1 <= c <= c2
            if not inside and r not in titles:
                side.append(cell.ref)
    layout.side_cells = side
    return layout, reasons


def _total_label(grid: SheetGrid, row: int, c1: int, c2: int) -> str | None:
    for cell in grid.row_cells(row, c1, c2):
        if is_constant_text(cell) and match_key(clean_text(cell.value)) in _TOTAL_WORDS:
            return f"{cell.ref} reads {clean_text(cell.value)!r}"
    return None


def _aggregates_above(
    grid: SheetGrid, row: int, layout: Layout, ctx: FormulaContext | None, upto: int
) -> list[str]:
    """Formula cells of ``row`` that aggregate their own column over the data rows above."""
    out = []
    for cell in grid.row_cells(row, layout.c1, layout.c2):
        if cell.formula is None or ctx is None:
            continue
        parsed = fm.parse(cell.formula, dataclasses.replace(ctx, sheet=grid.name, cell=cell.ref))
        if not _AGGREGATES.intersection(parsed.functions):
            continue
        for ref in parsed.refs:
            if ref.sheet != grid.name or not ref.range or ref.external_index is not None:
                continue
            try:
                r1, c1, r2, c2 = parse_range(ref.range)
            except ValueError:
                continue
            rows = upto - layout.first_data_row + 1
            if c1 <= cell.col <= c2 and rows > 0:
                lo, hi = max(r1, layout.first_data_row), min(r2, upto)
                if hi >= lo and (hi - lo + 1) >= 0.8 * rows:
                    out.append(f"{cell.ref} {cell.formula}")
                    break
    return out


def _find_totals(grid: SheetGrid, layout: Layout, ctx: FormulaContext | None) -> None:
    totals: list[int] = []
    evidence: list[str] = []
    conf = 0.0
    row = layout.last_data_row
    while len(totals) < _MAX_TOTALS_ROWS and row > layout.first_data_row + 1:
        aggs = _aggregates_above(grid, row, layout, ctx, row - 1)
        label = _total_label(grid, row, layout.c1, layout.c2)
        numeric = any(
            c.type == "n" or (c.formula is not None) for c in grid.row_cells(row, layout.c1, layout.c2)
        )
        if aggs:
            totals.insert(0, row)
            evidence.append(f"row {row}: aggregates the column above ({'; '.join(aggs[:3])})")
            if label:
                evidence.append(f"row {row}: labelled ({label})")
            conf = max(conf, 0.95 if label else 0.9)
        elif label and numeric:
            totals.insert(0, row)
            evidence.append(f"row {row}: labelled ({label}) with numbers, no aggregate formula")
            conf = max(conf, 0.7)
        else:
            break
        row -= 1
    if totals:
        layout.totals_rows = totals
        layout.last_data_row = totals[0] - 1
        layout.totals_confidence = conf
        layout.totals_evidence = evidence


def merged_texts(grid: SheetGrid, header_rows: Sequence[int], col: int) -> tuple[str, list[str]]:
    """Header text of a column (rows joined with ' / ', merged areas spread) and its header cells."""
    texts: list[str] = []
    refs: list[str] = []
    for r in header_rows:
        cell = grid.shown(r, col)
        if cell is None or not is_filled(cell):
            continue
        text = clean_text(cell.value)
        if not text:
            continue
        if not texts or texts[-1] != text:
            texts.append(text)
        if cell.ref not in refs:
            refs.append(cell.ref)
    return " / ".join(texts), refs


def iter_rows(grid: SheetGrid, layout: Layout) -> Iterator[int]:
    yield from range(layout.first_data_row, layout.last_data_row + 1)


def table_rects(objects: Mapping[str, TableObject] | Iterable[TableObject]) -> list[Rect]:
    items = objects.values() if isinstance(objects, Mapping) else objects
    return [parse_range(t.ref) for t in items]
