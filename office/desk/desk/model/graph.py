"""W3 formula dependency graph.

One graph per set of workbook versions (a workbook and the workbooks it links to). It answers, for
any cell or range: which formulas read it (dependents) and what a formula reads (precedents),
directly or transitively, across sheets and across workbooks. Implements
``desk.interfaces.DependencyGraph``.

How it is built
---------------
- Cells are streamed from the X1 reader (``read_cells``); nothing per cell is kept. Formula cells
  are grouped into *regions*: a vertical run of cells carrying the same R1C1 formula is one region,
  and equal runs in adjacent columns merge into one rectangular block. An array formula (including
  a dynamic array) is one region covering its whole range. A column of a million copies of one
  formula is one node.
- Each region is parsed once by W1 at its anchor (top-left cell). Whether each end of each
  reference is relative or absolute is learned by parsing up to four probe cells of the region
  (bottom, right, middle, far corner: the formula text there is the anchor's text shifted, which is
  exactly what equal R1C1 text means) and comparing the resolved ranges. This covers structured
  references (``[@Col]`` moves with the row, ``Table[Col]`` does not) and relative defined names,
  which R1C1 text alone cannot show. A region whose probes do not agree with one linear rule is
  split into single cells, each parsed on its own (bounded by ``GraphLimits.max_split_cells``).
- Edges keep ranges: a read is stored once per region as a rule ``row(f) = v + (f - anchor)`` or
  ``row = v`` for each end. A static interval tree per sheet indexes the area each read can touch
  (its footprint) and the area each region covers. A query maps a changed rectangle back through
  the rule to the exact sub-rectangle of the region that reads it, so answers are cell-exact while
  the graph stays region-sized.
- Cross-workbook edges: ``[n]`` references resolve through the workbook's external links to another
  workbook of the same build, matched by the link target's file name (or explicitly by ``links``).
  A link whose target is not in the build is kept as an unresolved ``missing_linked_file`` item.

Dynamic and approximate references are carried, never dropped
------------------------------------------------------------
- ``INDIRECT``: a literal text argument is resolved; ``"Sheet!B" & <number>`` is bounded to column
  B (rows ``1..n`` when the number is ``MATCH`` over an n-cell vector); anything else may read the
  whole workbook. ``OFFSET`` with literal arguments uses W1's exact area; otherwise the whole
  workbook. Unknown, add-in and pivot functions, unbounded range operators, names too large to
  expand and unparseable formulas may read the whole workbook. External-data functions keep their
  static references and are flagged.
- Bounded reach and W1's over-approximations (range operators over ``INDEX``/``CHOOSE``...) are
  *uncertain* edges; "whole workbook" is a wildcard edge. Every region reached only through such
  an edge is returned with ``Region.unresolved = True`` ("unknown, may be affected"), never left
  out. A region reached through a certain path is certain.
- Every unresolved region is listed by ``unresolved()`` and described by ``unresolved_items()``.

Cycles
------
``cycles()`` finds strongly connected groups of regions over certain edges (Tarjan), drops groups
whose edges all move strictly in one direction (running balances), and checks the rest cell by
cell within ``max_cycle_cells`` / ``max_cycle_edges``; a group too large to check is reported with
``verified=False``. Cycles are also listed as unresolved items (kind ``other``).

Limits
------
All work is bounded by ``GraphLimits`` (workbooks, sheets, formula cells, regions, reads, split
cells, query steps and results, cycle check size, verify sample); exceeding one raises
``GraphLimitExceeded`` with the limit's name.

Not built
---------
- ``verify`` against a real engine: X3 (``PrecedentTracer``) is not merged yet; ``verify`` is tested
  with a tracer built from W1 cell by cell. Engine reference spellings accepted: Excel style
  (``Sheet!A1``, ``'S x'!A1:B2``, ``[1]Sheet!A1``, ``[Book.xlsx]Sheet!A1``) and LibreOffice style
  (``$Sheet.$A$1``, ``'file:///.../Book.xlsx'#$Sheet.A1``).
- Intersection (space) references are as W1 gives them (both operands, certain).
- Data-table formulas (``TABLE``) are wildcard reads; cells of a data table other than its formula
  cell are not formula cells to the reader.
- ``DependencySummary`` has no field for cycles and ``ReasonCode`` has no graph limit code; both are
  proposed in ``office/contracts/CHANGES.md``.
"""

from __future__ import annotations

import bisect
import dataclasses
import datetime as dt
import posixpath
import re
import unicodedata
from collections import deque
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from desk.interfaces import (
    CellRecord,
    DeskError,
    FormulaContext,
    Mismatch,
    PrecedentTracer,
    Ref,
    RefKind,
    Region,
    WorkbookRef,
    WorkbookStructure,
)
from desk.model import formula as fm
from desk.types import (
    DependencySummary,
    Engine,
    ExternalWorkbook,
    FormulaRegion,
    GraphVerification,
    RangeAddress,
    Reason,
    ReasonCode,
    UnresolvedItem,
)

__all__ = [
    "MAX_COLS",
    "MAX_ROWS",
    "BookCells",
    "Cycle",
    "FormulaDependencyGraph",
    "GraphError",
    "GraphLimitExceeded",
    "GraphLimits",
    "UnknownSheet",
    "UnknownWorkbook",
    "format_range",
    "parse_range",
]

MAX_ROWS = fm.MAX_ROWS
MAX_COLS = fm.MAX_COLS
WHOLE_SHEET = "1:1048576"

Rect = tuple[int, int, int, int]  # (r1, c1, r2, c2), 1-based, inclusive

# ===========================================================================
# Errors and limits
# ===========================================================================

# A dedicated ``graph_limit_exceeded`` reason code is proposed in office/contracts/CHANGES.md.
_LIMIT_CODE = ReasonCode.file_too_large


class GraphError(DeskError):
    """Base of the graph's typed errors."""


class GraphLimitExceeded(GraphError):
    """A build or query went past one of ``GraphLimits``; ``reason.params['limit']`` names it."""


class UnknownWorkbook(GraphError):
    """A query named a file id that is not in the graph."""


class UnknownSheet(GraphError):
    """A query named a sheet the workbook does not have."""


def _limit(name: str, value: int, maximum: int) -> GraphLimitExceeded:
    return GraphLimitExceeded(
        Reason(
            code=_LIMIT_CODE,
            message=f"dependency graph limit {name} exceeded ({value} > {maximum})",
            params={"limit": name, "value": value, "max": maximum},
        )
    )


@dataclass(frozen=True, slots=True)
class GraphLimits:
    """Bounds on all work. Defaults admit any workbook Excel itself can hold in practice."""

    max_workbooks: int = 64
    max_sheets: int = 4_096  # all workbooks together
    max_formula_cells: int = 20_000_000
    max_regions: int = 2_000_000
    max_reads_per_formula: int = 10_000  # references of one formula after 3-D expansion
    max_reads: int = 10_000_000  # read rules stored, all regions together
    max_split_cells: int = 500_000  # cells parsed one by one because their region was not linear
    max_query_steps: int = 5_000_000  # frontier items and index hits examined by one query
    max_query_results: int = 2_000_000  # result rectangles of one query
    max_cycle_cells: int = 200_000  # cells expanded by the cell-level cycle check of one group
    max_cycle_edges: int = 2_000_000  # cell edges of that check; also region edges of cycles()
    max_verify_sample: int = 100_000


DEFAULT_LIMITS = GraphLimits()

# ===========================================================================
# A1 helpers
# ===========================================================================

_CELL_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?([0-9]{1,7})$")
_COLS_RE = re.compile(r"^\$?([A-Za-z]{1,3}):\$?([A-Za-z]{1,3})$")
_ROWS_RE = re.compile(r"^\$?([0-9]{1,7}):\$?([0-9]{1,7})$")


def _cell(text: str) -> tuple[int, int]:
    m = _CELL_RE.match(text.strip())
    if not m:
        raise ValueError(f"not an A1 cell: {text!r}")
    r, c = int(m.group(2)), fm.col_to_index(m.group(1))
    if not (1 <= r <= MAX_ROWS and 1 <= c <= MAX_COLS):
        raise ValueError(f"cell outside the sheet: {text!r}")
    return r, c


def parse_range(text: str) -> Rect:
    """``A1``, ``A1:B2``, ``A:B`` or ``1:3`` (``$`` allowed) to (r1, c1, r2, c2), normalised."""
    t = text.strip()
    m = _COLS_RE.match(t)
    if m:
        a, b = fm.col_to_index(m.group(1)), fm.col_to_index(m.group(2))
        if not (1 <= a <= MAX_COLS and 1 <= b <= MAX_COLS):
            raise ValueError(f"column outside the sheet: {text!r}")
        return (1, min(a, b), MAX_ROWS, max(a, b))
    m = _ROWS_RE.match(t)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if not (1 <= a <= MAX_ROWS and 1 <= b <= MAX_ROWS):
            raise ValueError(f"row outside the sheet: {text!r}")
        return (min(a, b), 1, max(a, b), MAX_COLS)
    if ":" in t:
        p, q = t.split(":", 1)
        r1, c1 = _cell(p)
        r2, c2 = _cell(q)
        return (min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2))
    r, c = _cell(t)
    return (r, c, r, c)


def _a1(r: int, c: int) -> str:
    return f"{fm.index_to_col(c)}{r}"


def format_range(rect: Rect) -> str:
    """The A1 text of a rectangle: whole columns as ``A:B``, whole rows as ``1:3``."""
    r1, c1, r2, c2 = rect
    if r1 == 1 and r2 == MAX_ROWS and not (c1 == 1 and c2 == MAX_COLS):
        return f"{fm.index_to_col(c1)}:{fm.index_to_col(c2)}"
    if c1 == 1 and c2 == MAX_COLS:
        return f"{r1}:{r2}"
    if r1 == r2 and c1 == c2:
        return _a1(r1, c1)
    return f"{_a1(r1, c1)}:{_a1(r2, c2)}"


def _area(rect: Rect) -> int:
    return (rect[2] - rect[0] + 1) * (rect[3] - rect[1] + 1)


def _intersect(a: Rect, b: Rect) -> Rect | None:
    r1, c1 = max(a[0], b[0]), max(a[1], b[1])
    r2, c2 = min(a[2], b[2]), min(a[3], b[3])
    if r1 > r2 or c1 > c2:
        return None
    return (r1, c1, r2, c2)


def _subtract(a: Rect, b: Rect) -> list[Rect]:
    """a minus b as at most four disjoint rectangles."""
    i = _intersect(a, b)
    if i is None:
        return [a]
    out: list[Rect] = []
    if a[0] < i[0]:
        out.append((a[0], a[1], i[0] - 1, a[3]))
    if i[2] < a[2]:
        out.append((i[2] + 1, a[1], a[2], a[3]))
    if a[1] < i[1]:
        out.append((i[0], a[1], i[2], i[1] - 1))
    if i[3] < a[3]:
        out.append((i[0], i[3] + 1, i[2], a[3]))
    return out


def _minus_all(pieces: list[Rect], cover: Iterable[Rect]) -> list[Rect]:
    for c in cover:
        if not pieces:
            break
        nxt: list[Rect] = []
        for p in pieces:
            nxt.extend(_subtract(p, c))
        pieces = nxt
    return pieces


def _key(name: str) -> str:
    return unicodedata.normalize("NFC", name.strip()).casefold()


def _basename(target: str) -> str:
    t = unquote(target).replace("\\", "/").split("?", 1)[0].split("#", 1)[0]
    return _key(posixpath.basename(t.rstrip("/")))


# ===========================================================================
# Static interval tree (rows) with a column filter
# ===========================================================================


class _Index:
    """Rectangles indexed by rows: an implicit balanced tree over entries sorted by r1, each node
    holding the largest r2 below it. Built once; queries are O(log n + hits)."""

    __slots__ = ("c1", "c2", "mx", "n", "pay", "r1", "r2")

    def __init__(self, entries: list[tuple[int, int, int, int, Any]]) -> None:
        entries.sort(key=lambda e: e[0])
        self.n = len(entries)
        self.r1 = [e[0] for e in entries]
        self.c1 = [e[1] for e in entries]
        self.r2 = [e[2] for e in entries]
        self.c2 = [e[3] for e in entries]
        self.pay = [e[4] for e in entries]
        self.mx = [0] * self.n
        # post-order fill of subtree maxima without recursion
        stack: list[tuple[int, int, bool]] = [(0, self.n, False)]
        while stack:
            lo, hi, done = stack.pop()
            if lo >= hi:
                continue
            mid = (lo + hi) // 2
            if not done:
                stack.append((lo, hi, True))
                stack.append((lo, mid, False))
                stack.append((mid + 1, hi, False))
                continue
            m = self.r2[mid]
            if lo < mid:
                m = max(m, self.mx[(lo + mid) // 2])
            if mid + 1 < hi:
                m = max(m, self.mx[(mid + 1 + hi) // 2])
            self.mx[mid] = m

    def query(self, r1: int, c1: int, r2: int, c2: int) -> list[Any]:
        out: list[Any] = []
        if not self.n:
            return out
        stack = [(0, self.n)]
        R1, R2, C1, C2, MX, PAY = self.r1, self.r2, self.c1, self.c2, self.mx, self.pay
        while stack:
            lo, hi = stack.pop()
            if lo >= hi:
                continue
            mid = (lo + hi) // 2
            if MX[mid] < r1:
                continue
            stack.append((lo, mid))
            if R1[mid] <= r2:
                if R2[mid] >= r1 and C1[mid] <= c2 and C2[mid] >= c1:
                    out.append(PAY[mid])
                stack.append((mid + 1, hi))
        return out


# ===========================================================================
# Covers: which cells of a region a query has already reached
# ===========================================================================


class _IntervalCover:
    """Disjoint, merged intervals on one axis (regions one cell wide or high)."""

    __slots__ = ("axis_rows", "ends", "fixed", "starts")

    def __init__(self, rect: Rect) -> None:
        self.axis_rows = rect[1] == rect[3]
        self.fixed = rect[1] if self.axis_rows else rect[0]
        self.starts: list[int] = []
        self.ends: list[int] = []

    def _rect(self, lo: int, hi: int) -> Rect:
        f = self.fixed
        return (lo, f, hi, f) if self.axis_rows else (f, lo, f, hi)

    def _span(self, rect: Rect) -> tuple[int, int]:
        return (rect[0], rect[2]) if self.axis_rows else (rect[1], rect[3])

    def uncovered(self, rect: Rect) -> list[Rect]:
        lo, hi = self._span(rect)
        return [self._rect(a, b) for a, b in self._gaps(lo, hi)]

    def _gaps(self, lo: int, hi: int) -> list[tuple[int, int]]:
        j0 = bisect.bisect_left(self.ends, lo)
        j1 = bisect.bisect_right(self.starts, hi)
        out: list[tuple[int, int]] = []
        cur = lo
        for k in range(j0, j1):
            s, e = self.starts[k], self.ends[k]
            if s > cur:
                out.append((cur, min(s - 1, hi)))
            cur = max(cur, e + 1)
            if cur > hi:
                break
        if cur <= hi:
            out.append((cur, hi))
        return out

    def take(self, rect: Rect) -> list[Rect]:
        lo, hi = self._span(rect)
        gaps = self._gaps(lo, hi)
        if not gaps:
            return []
        j0 = bisect.bisect_left(self.ends, lo - 1)
        j1 = bisect.bisect_right(self.starts, hi + 1)
        nlo, nhi = lo, hi
        if j0 < j1:
            nlo = min(lo, self.starts[j0])
            nhi = max(hi, self.ends[j1 - 1])
        self.starts[j0:j1] = [nlo]
        self.ends[j0:j1] = [nhi]
        return [self._rect(a, b) for a, b in gaps]


class _RectCover:
    """Disjoint rectangles (two-dimensional regions)."""

    __slots__ = ("rects",)

    def __init__(self, rect: Rect) -> None:
        self.rects: list[Rect] = []

    def uncovered(self, rect: Rect) -> list[Rect]:
        return _minus_all([rect], self.rects)

    def take(self, rect: Rect) -> list[Rect]:
        pieces = _minus_all([rect], self.rects)
        self.rects.extend(pieces)
        return pieces


def _new_cover(rect: Rect) -> _IntervalCover | _RectCover:
    if rect[1] == rect[3] or rect[0] == rect[2]:
        return _IntervalCover(rect)
    return _RectCover(rect)


# ===========================================================================
# Internal model
# ===========================================================================


@dataclass(frozen=True, slots=True)
class _Read:
    """One reference of a region as a rule. ``v`` values are the ends at the anchor; a relative end
    moves with the formula cell: end(f) = v + (f - anchor)."""

    sheet: int
    rv1: int
    rv2: int
    rrel1: bool
    rrel2: bool
    cv1: int
    cv2: int
    crel1: bool
    crel2: bool
    certain: bool
    kind: str  # ref | approx | reach | spill
    text: str


@dataclass(slots=True)
class _Issue:
    kind: str  # UnresolvedItem.kind
    detail: str
    reach: list[tuple[int, Rect]] = field(default_factory=list)
    everything: bool = False


@dataclass(slots=True)
class _Region:
    id: int
    sheet: int
    r1: int
    c1: int
    r2: int
    c2: int
    r1c1: str
    formula: str | None
    kind: str  # formula | array | single
    reads: tuple[_Read, ...] = ()
    functions: tuple[str, ...] = ()
    dynamic: bool = False
    volatile: bool = False
    wild: tuple[int, ...] = ()  # books the region may read anything from
    issues: tuple[_Issue, ...] = ()
    formula_cells: int = 0

    @property
    def rect(self) -> Rect:
        return (self.r1, self.c1, self.r2, self.c2)

    @property
    def unresolved(self) -> bool:
        return bool(self.issues) or bool(self.wild) or any(not r.certain for r in self.reads)


@dataclass(slots=True)
class _Sheet:
    id: int
    book: int  # -1 for a sheet of a workbook that is not in the build
    name: str
    file_id: str


@dataclass(slots=True)
class _Book:
    idx: int
    file_id: str
    name: str
    path: Path | None
    version_id: str | None
    sheet_ids: dict[str, int]
    sheet_order: list[str]
    structure: WorkbookStructure | None
    externals: list[ExternalWorkbook] = field(default_factory=list)
    ext_map: dict[int, int | None] = field(default_factory=dict)
    formula_cells: int = 0
    regions: list[int] = field(default_factory=list)
    wild_regions: list[int] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class BookCells:
    """An in-memory workbook for ``FormulaDependencyGraph.from_cells``. ``cells`` must come in reader
    order: sheet by sheet, row by row, left to right (X1's ``read_cells`` order)."""

    file_id: str
    structure: WorkbookStructure
    cells: Iterable[CellRecord]
    name: str | None = None  # file name, used to match external links
    path: Path | None = None
    version_id: str | None = None


@dataclass(frozen=True, slots=True)
class Cycle:
    """A circular reference: the regions of one strongly connected group and, when the cell-level
    check ran, the cells of one cycle found in it (``verified``)."""

    regions: tuple[Region, ...]
    cells: tuple[tuple[str, str, str], ...]  # (file_id, sheet, A1) along the cycle
    verified: bool


# ===========================================================================
# Rule arithmetic
# ===========================================================================


def _axis_fwd(v1: int, rel1: bool, v2: int, rel2: bool, a: int, f1: int, f2: int, mx: int) -> tuple[int, int]:
    """Union over f in [f1, f2] of [min(e1, e2), max(e1, e2)] (contiguous)."""
    lo = hi = 0
    first = True
    for v, rel in ((v1, rel1), (v2, rel2)):
        if rel:
            p, q = v + f1 - a, v + f2 - a
        else:
            p = q = v
        if first:
            lo, hi, first = p, q, False
        else:
            lo, hi = min(lo, p), max(hi, q)
    return max(1, lo), min(mx, hi)


def _axis_inv(
    v1: int, rel1: bool, v2: int, rel2: bool, a: int, x1: int, x2: int, lo: int, hi: int
) -> tuple[int, int] | None:
    """Cells f in [lo, hi] whose interval [min(e1, e2), max(e1, e2)] meets [x1, x2]."""
    ge_all = le_all = False
    ge_t: int | None = None
    le_t: int | None = None
    for v, rel in ((v1, rel1), (v2, rel2)):
        if rel:
            t = x1 - v + a
            u = x2 - v + a
            ge_t = t if ge_t is None else min(ge_t, t)
            le_t = u if le_t is None else max(le_t, u)
        else:
            if v >= x1:
                ge_all = True
            if v <= x2:
                le_all = True
    if ge_all:
        flo = lo
    elif ge_t is None:
        return None
    else:
        flo = max(lo, ge_t)
    if le_all:
        fhi = hi
    elif le_t is None:
        return None
    else:
        fhi = min(hi, le_t)
    if flo > fhi:
        return None
    return flo, fhi


def _fwd(reg: _Region, rd: _Read, piece: Rect) -> Rect:
    rows = _axis_fwd(rd.rv1, rd.rrel1, rd.rv2, rd.rrel2, reg.r1, piece[0], piece[2], MAX_ROWS)
    cols = _axis_fwd(rd.cv1, rd.crel1, rd.cv2, rd.crel2, reg.c1, piece[1], piece[3], MAX_COLS)
    return (rows[0], cols[0], rows[1], cols[1])


def _inv(reg: _Region, rd: _Read, x: Rect) -> Rect | None:
    rows = _axis_inv(rd.rv1, rd.rrel1, rd.rv2, rd.rrel2, reg.r1, x[0], x[2], reg.r1, reg.r2)
    if rows is None:
        return None
    cols = _axis_inv(rd.cv1, rd.crel1, rd.cv2, rd.crel2, reg.c1, x[1], x[3], reg.c1, reg.c2)
    if cols is None:
        return None
    return (rows[0], cols[0], rows[1], cols[1])


def _accelerate(reg: _Region, rd: _Read, came: Rect, sub: Rect) -> Rect:
    """Close a self-chain in one step (running balances: each row reads the row above).

    For a region one cell wide whose read moves strictly up (or down) with the cell and covers the
    region's own column: if one step from the reached rows ``came`` gives rows touching them, every
    further step stays contiguous and grows by at least one row, so the closure runs to the
    region's end. Symmetric for regions one cell high. Exact, not an approximation.
    """
    if rd.sheet != reg.sheet:
        return sub
    if reg.c1 == reg.c2 and rd.rrel1 and rd.rrel2:
        cols = _axis_fwd(rd.cv1, rd.crel1, rd.cv2, rd.crel2, reg.c1, reg.c1, reg.c1, MAX_COLS)
        if not cols[0] <= reg.c1 <= cols[1]:
            return sub
        o1, o2 = rd.rv1 - reg.r1, rd.rv2 - reg.r1
        dlo, dhi = min(o1, o2), max(o1, o2)
        if dhi < 0 and sub[0] <= came[2] + 1:
            return (sub[0], sub[1], reg.r2, sub[3])
        if dlo > 0 and sub[2] >= came[0] - 1:
            return (reg.r1, sub[1], sub[2], sub[3])
    elif reg.r1 == reg.r2 and rd.crel1 and rd.crel2:
        rows = _axis_fwd(rd.rv1, rd.rrel1, rd.rv2, rd.rrel2, reg.r1, reg.r1, reg.r1, MAX_ROWS)
        if not rows[0] <= reg.r1 <= rows[1]:
            return sub
        o1, o2 = rd.cv1 - reg.c1, rd.cv2 - reg.c1
        dlo, dhi = min(o1, o2), max(o1, o2)
        if dhi < 0 and sub[1] <= came[3] + 1:
            return (sub[0], sub[1], sub[2], reg.c2)
        if dlo > 0 and sub[3] >= came[1] - 1:
            return (sub[0], reg.c1, sub[2], sub[3])
    return sub


# ===========================================================================
# Reference items (what one parse says a formula reads)
# ===========================================================================


@dataclass(slots=True)
class _Item:
    sig: tuple[Any, ...]
    sheets: tuple[int, ...]
    rect: Rect | None
    certain: bool
    kind: str
    text: str


# functions whose result is always a number (or an error), so "Sheet!B" & f(...) stays in column B
_NUMERIC_FUNCS_TEXT = """
ROW COLUMN ROWS COLUMNS COUNT COUNTA COUNTBLANK COUNTIF COUNTIFS SUM SUMIF SUMIFS SUMPRODUCT MAX MIN
MAXIFS MINIFS AVERAGE INT ROUND ROUNDUP ROUNDDOWN TRUNC ABS LEN MATCH XMATCH VALUE N MOD CEILING FLOOR
LARGE SMALL RANK AGGREGATE SEARCH FIND DAY MONTH YEAR
"""
_NUMERIC_FUNCS = frozenset(_NUMERIC_FUNCS_TEXT.split())
_INDIRECT_PREFIX = re.compile(r"^(?:(?P<sheet>'(?:[^']|'')+'|[^'!:\[\]]+)!)?\$?(?P<col>[A-Za-z]{1,3})\$?$")
_DYNAMIC_EVERYTHING = frozenset(
    {"unknown_function", "addin_function", "pivot_source", "analysis_too_large", "unbounded_reference"}
)
_UNRESOLVED_WILD = frozenset({"circular_name", "name_too_deep", "name_too_large", "bad_name_formula"})
_UNRESOLVED_LINK = frozenset({"missing_external_link", "external_name", "external_table"})


def _strip(n: Any) -> Any:
    while isinstance(n, fm.Paren):
        n = n.expr
    return n


def _children(n: Any) -> tuple[Any, ...]:
    if isinstance(n, fm.Binary):
        return (n.left, n.right)
    if isinstance(n, (fm.Unary, fm.Postfix)):
        return (n.operand,)
    if isinstance(n, fm.Paren):
        return (n.expr,)
    if isinstance(n, fm.Func):
        return n.args
    if isinstance(n, fm.Call):
        return (n.callee, *n.args)
    if isinstance(n, fm.Array):
        return tuple(e for row in n.rows for e in row)
    return ()


def _walk(ast: Any) -> Iterator[Any]:
    stack = [ast]
    while stack:
        n = stack.pop()
        if n is None:
            continue
        yield n
        stack.extend(_children(n))


def _concat_parts(n: Any) -> list[Any]:
    n = _strip(n)
    if isinstance(n, fm.Binary) and n.op == "&":
        return _concat_parts(n.left) + _concat_parts(n.right)
    if isinstance(n, fm.Func) and fm.normalize_function_name(n.name) in ("CONCAT", "CONCATENATE"):
        out: list[Any] = []
        for a in n.args:
            out.extend(_concat_parts(a))
        return out
    return [n]


def _row_bound(n: Any) -> tuple[int, int] | None:
    """Rows a number-valued expression can give, or None when it may not be a number."""
    n = _strip(n)
    if isinstance(n, fm.Number):
        try:
            v = float(n.text)
        except ValueError:
            return None
        if v.is_integer() and 1 <= v <= MAX_ROWS:
            return (int(v), int(v))
        return (1, MAX_ROWS)
    if isinstance(n, fm.Func):
        name = fm.normalize_function_name(n.name)
        if name in ("MATCH", "XMATCH") and len(n.args) >= 2:
            a = _strip(n.args[1])
            if isinstance(a, fm.RefNode) and a.area is not None:
                ar = a.area
                if ar.r1 is not None and ar.r2 is not None and ar.c1 is not None and ar.c2 is not None:
                    h, w = abs(ar.r2 - ar.r1) + 1, abs(ar.c2 - ar.c1) + 1
                    if h == 1 or w == 1:
                        return (1, min(MAX_ROWS, max(h, w)))
            return (1, MAX_ROWS)
        if name in _NUMERIC_FUNCS:
            return (1, MAX_ROWS)
        return None
    if isinstance(n, fm.Binary) and n.op in ("+", "-", "*", "/", "^"):
        return (1, MAX_ROWS)
    if isinstance(n, fm.Unary) and n.op in ("+", "-"):
        return (1, MAX_ROWS)
    if isinstance(n, fm.Postfix) and n.op == "%":
        return (1, MAX_ROWS)
    return None


# ===========================================================================
# Builder
# ===========================================================================


class _Builder:
    def __init__(self, limits: GraphLimits) -> None:
        self.lim = limits
        self.books: list[_Book] = []
        self.sheets: list[_Sheet] = []
        self.regions: list[_Region] = []
        self.runs: dict[int, list[tuple[int, int, int, int, int | None, str | None, Rect | None]]] = {}
        self.keys: dict[str, int] = {}
        self.unloaded: dict[tuple[str, str], int] = {}
        self._names: list[str] = []
        self._by_name: dict[str, list[int]] = {}
        self.formula_cells = 0
        self.split_cells = 0
        self.read_count = 0

    # -- books and sheets ----------------------------------------------------

    def add_book(
        self,
        file_id: str,
        name: str,
        path: Path | None,
        version_id: str | None,
        structure: WorkbookStructure,
        cells: Iterable[CellRecord],
    ) -> None:
        if len(self.books) >= self.lim.max_workbooks:
            raise _limit("max_workbooks", len(self.books) + 1, self.lim.max_workbooks)
        if any(b.file_id == file_id for b in self.books):
            raise GraphError(
                Reason(
                    code=ReasonCode.name_conflict,
                    message=f"workbook {file_id!r} given twice",
                    params={"file_id": file_id},
                )
            )
        book = _Book(
            idx=len(self.books),
            file_id=file_id,
            name=name,
            path=path,
            version_id=version_id,
            sheet_ids={},
            sheet_order=[],
            structure=structure,
        )
        self.books.append(book)
        for s in structure.sheets:
            if _key(s.name) in book.sheet_ids:
                continue
            book.sheet_ids[_key(s.name)] = self._new_sheet(book.idx, s.name, file_id)
            book.sheet_order.append(s.name)
        self._collect_runs(book, cells)

    def _new_sheet(self, book: int, name: str, file_id: str) -> int:
        if len(self.sheets) >= self.lim.max_sheets:
            raise _limit("max_sheets", len(self.sheets) + 1, self.lim.max_sheets)
        sid = len(self.sheets)
        self.sheets.append(_Sheet(sid, book, name, file_id))
        self.runs[sid] = []
        return sid

    def _unloaded_sheet(self, label: str, sheet: str) -> int:
        k = (label, _key(sheet))
        sid = self.unloaded.get(k)
        if sid is None:
            sid = self._new_sheet(-1, sheet, label)
            self.unloaded[k] = sid
        return sid

    # -- streaming: cells to runs ------------------------------------------

    def _collect_runs(self, book: _Book, cells: Iterable[CellRecord]) -> None:
        open_: dict[int, list[Any]] = {}
        cur_sheet: str | None = None
        sid = -1
        last = (0, 0)
        runs: list[tuple[int, int, int, int, int | None, str | None, Rect | None]] = []
        seen_sheets: set[str] = set()

        def flush() -> None:
            for col, o in open_.items():
                runs.append((sid, col, o[1], o[2], o[0], o[3], None))
            open_.clear()
            if sid >= 0:
                self.runs[sid].extend(runs)
            runs.clear()

        for cell in cells:
            f = cell.formula
            kind = getattr(cell, "formula_kind", None)
            if f is None and kind is None:
                continue
            if cell.sheet != cur_sheet:
                flush()
                if _key(cell.sheet) in seen_sheets:
                    raise ValueError(f"cells of sheet {cell.sheet!r} are not contiguous")
                seen_sheets.add(_key(cell.sheet))
                cur_sheet = cell.sheet
                got = book.sheet_ids.get(_key(cell.sheet))
                if got is None:
                    got = book.sheet_ids[_key(cell.sheet)] = self._new_sheet(
                        book.idx, cell.sheet, book.file_id
                    )
                    book.sheet_order.append(cell.sheet)
                sid = got
                last = (0, 0)
            pos = (cell.row, cell.col)
            if pos <= last:
                raise ValueError(f"cells out of reader order at {cell.sheet}!{cell.ref}")
            last = pos
            self.formula_cells += 1
            book.formula_cells += 1
            if self.formula_cells > self.lim.max_formula_cells:
                raise _limit("max_formula_cells", self.formula_cells, self.lim.max_formula_cells)
            aref = getattr(cell, "array_ref", None)
            if kind == "array" and aref:
                try:
                    rect = parse_range(aref)
                except ValueError:
                    rect = (cell.row, cell.col, cell.row, cell.col)
                runs.append((sid, cell.col, cell.row, cell.row, None, f, rect))
                continue
            if f is None:  # shared formula the reader could not expand
                runs.append((sid, cell.col, cell.row, cell.row, None, None, None))
                continue
            key = cell.formula_r1c1
            if key is None:
                try:
                    key = fm.to_r1c1(f, cell.ref)
                except fm.FormulaSyntaxError:
                    key = None
            kid: int | None = None
            if key is not None:
                kid = self.keys.setdefault(key, len(self.keys))
            o = open_.get(cell.col)
            if kid is not None and o is not None and o[0] == kid and o[2] == cell.row - 1:
                o[2] = cell.row
                continue
            if o is not None:
                runs.append((sid, cell.col, o[1], o[2], o[0], o[3], None))
                del open_[cell.col]
            if kid is None:
                runs.append((sid, cell.col, cell.row, cell.row, None, f, None))
            else:
                open_[cell.col] = [kid, cell.row, cell.row, f]
        flush()

    # -- links ----------------------------------------------------------------

    def resolve_links(self, links: Mapping[str, Mapping[int, str]] | None) -> None:
        by_name: dict[str, list[int]] = {}
        for b in self.books:
            by_name.setdefault(_basename(b.name), []).append(b.idx)
        by_id = {b.file_id: b.idx for b in self.books}
        for b in self.books:
            assert b.structure is not None
            explicit = (links or {}).get(b.file_id, {})
            for x in b.structure.external_links:
                target: int | None = None
                if x.index in explicit:
                    target = by_id.get(explicit[x.index])
                else:
                    cands = by_name.get(_basename(x.target), [])
                    cands = [c for c in cands if c != b.idx]
                    if len(cands) == 1:
                        target = cands[0]
                b.ext_map[x.index] = target
                b.externals.append(
                    ExternalWorkbook(
                        index=x.index,
                        target=x.target,
                        file_id=self.books[target].file_id if target is not None else None,
                        resolved=target is not None,
                    )
                )
        self._by_name = by_name

    def _book_by_name(self, name: str, exclude: int) -> int | None:
        cands = [c for c in self._by_name.get(_basename(name), []) if c != exclude]
        return cands[0] if len(cands) == 1 else None

    # -- regions ----------------------------------------------------------------

    def make_regions(self) -> None:
        self._names = [""] * len(self.keys)
        for k, v in self.keys.items():
            self._names[v] = k
        for book in self.books:
            st = book.structure
            assert st is not None
            first = book.sheet_order[0] if book.sheet_order else "Sheet1"
            ctx0 = fm.context_from_structure(st, first, "A1")
            if not ctx0.sheet_order:
                ctx0 = dataclasses.replace(ctx0, sheet_order=tuple(book.sheet_order))
            for sid in sorted(book.sheet_ids.values()):
                for seg in self._segments(self.runs.pop(sid, [])):
                    self._region(book, ctx0, sid, *seg)
            book.structure = None
        self.runs.clear()
        self.keys.clear()
        self._resolve_spills()

    def _segments(
        self, runs: list[tuple[int, int, int, int, int | None, str | None, Rect | None]]
    ) -> list[tuple[Rect, int | None, str | None, str]]:
        """(rect, key id, anchor text, kind) with equal runs in adjacent columns merged."""
        out: list[tuple[Rect, int | None, str | None, str]] = []
        groups: dict[tuple[int, int, int], list[tuple[int, str]]] = {}
        for _sid, col, r1, r2, kid, text, arect in runs:
            if kid is None:
                if arect is not None:
                    out.append((arect, None, text, "array"))
                else:
                    out.append(((r1, col, r2, col), None, text, "single"))
            else:
                groups.setdefault((kid, r1, r2), []).append((col, text or ""))
        for (kid, r1, r2), cols in groups.items():
            cols.sort()
            start, prev, text = cols[0][0], cols[0][0], cols[0][1]
            for c, t in cols[1:]:
                if c == prev + 1:
                    prev = c
                    continue
                out.append(((r1, start, r2, prev), kid, text, "formula"))
                start, prev, text = c, c, t
            out.append(((r1, start, r2, prev), kid, text, "formula"))
        out.sort(key=lambda s: (s[0][1], s[0][0]))
        return out

    def _region(
        self,
        book: _Book,
        ctx0: FormulaContext,
        sid: int,
        rect: Rect,
        kid: int | None,
        text: str | None,
        kind: str,
    ) -> None:
        anchor = _a1(rect[0], rect[1])
        sheet_name = self.sheets[sid].name
        ctx = dataclasses.replace(ctx0, sheet=sheet_name, cell=anchor)
        if text is None:
            reg = self._add_region(book, sid, rect, "", None, kind)
            reg.dynamic = True
            reg.wild = (book.idx,)
            reg.issues = (_Issue("other", "shared formula the reader could not expand", [], True),)
            reg.formula_cells = 1
            return
        parsed = fm.parse(text, ctx)
        items, issues, wild, extra = self._analyse(book, sid, parsed, ctx)
        r1c1 = parsed.r1c1 if kid is None else self._names[kid]
        cells = _area(rect)
        if kind == "formula" and _area(rect) > 1 and not parsed.error:
            specs = self._probe(book, sid, ctx, text, rect, items)
            if specs is None:
                self._split(book, ctx0, sid, rect, text)
                return
        else:
            specs = [(False, False, False, False)] * len(items)
        reg = self._add_region(book, sid, rect, r1c1, text, kind)
        reg.formula_cells = cells
        reads: list[_Read] = []
        for it, (rr1, rr2, cr1, cr2) in zip(items, specs, strict=True):
            if it.rect is None:
                continue
            for s in it.sheets:
                reads.append(
                    _Read(
                        s,
                        it.rect[0],
                        it.rect[2],
                        rr1,
                        rr2,
                        it.rect[1],
                        it.rect[3],
                        cr1,
                        cr2,
                        it.certain,
                        it.kind,
                        it.text,
                    )
                )
        for s, rr in extra:
            reads.append(_Read(s, rr[0], rr[2], False, False, rr[1], rr[3], False, False, False, "reach", ""))
        self._finish_region(book, reg, parsed, reads, issues, wild)

    def _add_region(
        self, book: _Book, sid: int, rect: Rect, r1c1: str, text: str | None, kind: str
    ) -> _Region:
        if len(self.regions) >= self.lim.max_regions:
            raise _limit("max_regions", len(self.regions) + 1, self.lim.max_regions)
        reg = _Region(len(self.regions), sid, rect[0], rect[1], rect[2], rect[3], r1c1, text, kind)
        self.regions.append(reg)
        book.regions.append(reg.id)
        return reg

    def _finish_region(
        self,
        book: _Book,
        reg: _Region,
        parsed: fm.ParsedFormulaDetail,
        reads: list[_Read],
        issues: list[_Issue],
        wild: set[int],
    ) -> None:
        if len(reads) > self.lim.max_reads_per_formula:
            raise _limit("max_reads_per_formula", len(reads), self.lim.max_reads_per_formula)
        self.read_count += len(reads)
        if self.read_count > self.lim.max_reads:
            raise _limit("max_reads", self.read_count, self.lim.max_reads)
        reg.reads = tuple(reads)
        reg.functions = parsed.functions
        reg.dynamic = parsed.dynamic
        reg.volatile = parsed.volatile
        reg.wild = tuple(sorted(wild))
        # reach of OFFSET items is the region footprint of its approximate reads
        for iss in issues:
            if iss.kind == "offset" and not iss.everything:
                iss.reach = [(r.sheet, _fwd(reg, r, reg.rect)) for r in reads if r.kind == "approx"]
        reg.issues = tuple(issues)
        for b in reg.wild:
            self.books[b].wild_regions.append(reg.id)

    # -- what one parse reads ------------------------------------------------

    def _sheet_in(self, book: _Book, name: str | None) -> int | None:
        if name is None:
            return None
        return book.sheet_ids.get(_key(name))

    def _item(
        self,
        book: _Book,
        ref: Ref,
        det: fm.RefDetail,
        certain: bool,
        kind: str,
        issues: list[_Issue],
        wild: set[int],
    ) -> _Item:
        rect: Rect | None = None
        if ref.range is not None:
            try:
                rect = parse_range(ref.range)
            except ValueError:
                rect = None
        names = ref.sheets_3d or ((ref.sheet,) if ref.sheet is not None else ())
        sheets: list[int] = []
        external = ref.kind == RefKind.external or det.workbook is not None
        if external:
            target: int | None = None
            label = ""
            if ref.external_index is not None:
                target = book.ext_map.get(ref.external_index)
                label = next((x.target for x in book.externals if x.index == ref.external_index), "")
                if not label:
                    label = f"[{ref.external_index}]"
            elif det.workbook is not None:
                target = self._book_by_name(det.workbook, book.idx)
                label = det.workbook
            if target is None:
                ulabel = f"external:{_basename(label) or label}"
                for n in names:
                    sheets.append(self._unloaded_sheet(ulabel, n))
                issues.append(_Issue("missing_linked_file", f"linked workbook not in the graph: {label}"))
            else:
                tb = self.books[target]
                for n in names:
                    s = self._sheet_in(tb, n)
                    if s is None:
                        issues.append(
                            _Issue("other", f"sheet {n!r} not found in linked workbook {tb.file_id}")
                        )
                    else:
                        sheets.append(s)
                if det.unresolved in ("external_name", "external_table"):
                    wild.add(target)
        else:
            for n in names:
                s = self._sheet_in(book, n)
                if s is None:
                    if det.unresolved != "unknown_sheet":
                        issues.append(_Issue("other", f"sheet {n!r} not found"))
                else:
                    sheets.append(s)
        if det.unresolved and det.unresolved != "unindexed_external":
            if det.unresolved in _UNRESOLVED_WILD or det.unresolved == "sheet_order_missing":
                wild.add(book.idx)
                issues.append(
                    _Issue("other", f"reference {ref.text!r} not resolvable: {det.unresolved}", [], True)
                )
            elif det.unresolved in _UNRESOLVED_LINK:
                issues.append(_Issue("missing_linked_file", f"reference {ref.text!r}: {det.unresolved}"))
            else:
                issues.append(_Issue("other", f"reference {ref.text!r} not resolvable: {det.unresolved}"))
        sig = (
            "area" if ref.kind in (RefKind.cell, RefKind.range) else ref.kind,
            _key(ref.sheet) if ref.sheet else None,
            ref.external_index,
            tuple(_key(s) for s in ref.sheets_3d),
            det.unresolved,
            det.approximate,
            det.spill,
            rect is None,
            certain,
        )
        return _Item(sig, tuple(sheets), rect, certain, kind, ref.text)

    def _items(
        self, book: _Book, parsed: fm.ParsedFormulaDetail, issues: list[_Issue], wild: set[int]
    ) -> list[_Item]:
        items: list[_Item] = []
        for ref, det in zip(parsed.refs, parsed.details, strict=False):
            kind = "approx" if det.approximate else ("spill" if det.spill else "ref")
            items.append(self._item(book, ref, det, not det.approximate, kind, issues, wild))
        for ref in parsed.over_approximation:
            items.append(self._item(book, ref, fm.RefDetail(approximate=True), False, "approx", issues, wild))
        return items

    def _analyse(
        self, book: _Book, sid: int, parsed: fm.ParsedFormulaDetail, ctx: FormulaContext
    ) -> tuple[list[_Item], list[_Issue], set[int], list[tuple[int, Rect]]]:
        issues: list[_Issue] = []
        wild: set[int] = set()
        extra: list[tuple[int, Rect]] = []
        if parsed.error:
            wild.add(book.idx)
            issues.append(_Issue("other", f"formula could not be parsed: {parsed.error_code}", [], True))
            return [], issues, wild, extra
        items = self._items(book, parsed, issues, wild)
        kinds = {u.kind for u in parsed.dynamic_uses}
        if "indirect" in kinds:
            reach, everything, detail = self._indirect_reach(book, sid, parsed.ast, ctx)
            if everything:
                wild.add(book.idx)
            extra.extend(reach)
            issues.append(_Issue("indirect", detail, list(reach), everything))
        if "offset" in kinds:
            offsets = sum(
                1
                for n in _walk(parsed.ast)
                if isinstance(n, fm.Func) and fm.normalize_function_name(n.name) == "OFFSET"
            )
            if offsets and offsets == len(parsed.over_approximation):
                issues.append(
                    _Issue("offset", "OFFSET with literal arguments: its exact area is a possible read")
                )
            else:
                wild.add(book.idx)
                issues.append(_Issue("offset", "OFFSET whose area depends on cell values", [], True))
        for k in sorted(kinds & _DYNAMIC_EVERYTHING):
            wild.add(book.idx)
            fn = sorted({u.function for u in parsed.dynamic_uses if u.kind == k and u.function})
            ik = k if k in ("unknown_function", "addin_function", "pivot_source") else "other"
            issues.append(_Issue(ik, f"{k}: {', '.join(fn) or 'reference'} may read any cell", [], True))
        if "external_data_connection" in kinds:
            fn = sorted(
                {
                    u.function
                    for u in parsed.dynamic_uses
                    if u.kind == "external_data_connection" and u.function
                }
            )
            issues.append(
                _Issue("external_data_connection", f"value comes from outside the workbook: {', '.join(fn)}")
            )
        if parsed.dynamic and not parsed.dynamic_uses:
            wild.add(book.idx)
            issues.append(_Issue("other", "dynamic formula without a stated cause", [], True))
        # one item per (kind, detail)
        seen: set[tuple[str, str]] = set()
        uniq: list[_Issue] = []
        for i in issues:
            if (i.kind, i.detail) not in seen:
                seen.add((i.kind, i.detail))
                uniq.append(i)
        return items, uniq, wild, extra

    def _indirect_reach(
        self, book: _Book, sid: int, ast: Any, ctx: FormulaContext
    ) -> tuple[list[tuple[int, Rect]], bool, str]:
        reach: list[tuple[int, Rect]] = []
        details: list[str] = []
        for n in _walk(ast):
            if not (isinstance(n, fm.Func) and fm.normalize_function_name(n.name) == "INDIRECT"):
                continue
            if not n.args:
                continue
            if len(n.args) > 1:
                a1 = _strip(n.args[1])
                a1_style = (
                    (isinstance(a1, fm.Bool) and a1.value)
                    or isinstance(a1, fm.Missing)
                    or (isinstance(a1, fm.Number) and a1.text not in ("0", "0.0"))
                )
                if not a1_style:
                    return [], True, "INDIRECT in R1C1 style or with a computed style: may read any cell"
            parts = _concat_parts(n.args[0])
            merged: list[Any] = []
            for p in parts:
                p = _strip(p)
                if isinstance(p, fm.Str) and merged and isinstance(merged[-1], fm.Str):
                    merged[-1] = fm.Str(merged[-1].value + p.value)
                else:
                    merged.append(p)
            if len(merged) == 1 and isinstance(merged[0], fm.Str):
                sub = fm.parse("=" + merged[0].value, ctx)
                if sub.error or sub.dynamic or not sub.refs:
                    return [], True, "INDIRECT of a text that is not a reference: may read any cell"
                for ref, det in zip(sub.refs, sub.details, strict=False):
                    if det.unresolved or ref.range is None or ref.kind == RefKind.external:
                        return (
                            [],
                            True,
                            f"INDIRECT target {merged[0].value!r} not resolvable: may read any cell",
                        )
                    for nm in ref.sheets_3d or (ref.sheet,):
                        s = self._sheet_in(book, nm)
                        if s is not None:
                            reach.append((s, parse_range(ref.range)))
                details.append(f"literal target {merged[0].value!r}")
                continue
            if len(merged) == 2 and isinstance(merged[0], fm.Str):
                m = _INDIRECT_PREFIX.match(merged[0].value)
                bound = _row_bound(merged[1])
                if m and bound is not None:
                    col = fm.col_to_index(m.group("col"))
                    sname = m.group("sheet")
                    if sname is not None and sname.startswith("'"):
                        sname = sname[1:-1].replace("''", "'")
                    s = sid if sname is None else self._sheet_in(book, sname)
                    if col <= MAX_COLS:
                        if s is not None:
                            rect = (bound[0], col, bound[1], col)
                            reach.append((s, rect))
                            details.append(
                                f"possible reach bounded to {self.sheets[s].name}!{format_range(rect)}"
                            )
                        else:
                            details.append(f"target sheet {sname!r} not found")
                        continue
            return [], True, "INDIRECT with a computed target: may read any cell"
        return reach, False, "; ".join(details) or "INDIRECT"

    # -- relative or absolute: probes ----------------------------------------

    def _probe(
        self, book: _Book, sid: int, ctx: FormulaContext, text: str, rect: Rect, items: list[_Item]
    ) -> list[tuple[bool, bool, bool, bool]] | None:
        r1, c1, r2, c2 = rect
        probes: list[tuple[int, int]] = []
        for p in ((r2, c1), (r1, c2), ((r1 + r2) // 2, (c1 + c2) // 2), (r2, c2)):
            if p != (r1, c1) and p not in probes:
                probes.append(p)
        anchor = _a1(r1, c1)
        got: list[tuple[int, int, list[_Item]]] = []
        for pr, pc in probes:
            cell = _a1(pr, pc)
            try:
                ptext = fm.translate(text, anchor, cell)
            except fm.FormulaSyntaxError:
                return None
            pp = fm.parse(ptext, dataclasses.replace(ctx, cell=cell))
            if pp.error:
                return None
            pitems = self._items(book, pp, [], set())
            if len(pitems) != len(items) or any(
                a.sig != b.sig or a.sheets != b.sheets for a, b in zip(items, pitems, strict=True)
            ):
                return None
            got.append((pr - r1, pc - c1, pitems))
        specs: list[tuple[bool, bool, bool, bool]] = []
        for i, it in enumerate(items):
            if it.rect is None:
                specs.append((False, False, False, False))
                continue
            rows: tuple[bool, bool] | None = None
            cols: tuple[bool, bool] | None = None
            for dr, dc, pitems in got:
                pr_ = pitems[i].rect
                assert pr_ is not None
                if rows is None and dr:
                    rows = _flags(it.rect[0], it.rect[2], pr_[0], pr_[2], dr)
                    if rows is None:
                        return None
                if cols is None and dc:
                    cols = _flags(it.rect[1], it.rect[3], pr_[1], pr_[3], dc)
                    if cols is None:
                        return None
            rr = rows or (False, False)
            cc = cols or (False, False)
            # every probe must agree with the linear rule
            for dr, dc, pitems in got:
                pr_ = pitems[i].rect
                assert pr_ is not None
                pred = _predict(it.rect, rr, cc, dr, dc)
                if pred != pr_:
                    return None
            specs.append((rr[0], rr[1], cc[0], cc[1]))
        return specs

    def _split(self, book: _Book, ctx0: FormulaContext, sid: int, rect: Rect, text: str) -> None:
        n = _area(rect)
        self.split_cells += n
        if self.split_cells > self.lim.max_split_cells:
            raise _limit("max_split_cells", self.split_cells, self.lim.max_split_cells)
        anchor = _a1(rect[0], rect[1])
        for r in range(rect[0], rect[2] + 1):
            for c in range(rect[1], rect[3] + 1):
                cell = _a1(r, c)
                try:
                    t = fm.translate(text, anchor, cell)
                except fm.FormulaSyntaxError:
                    t = text
                try:
                    key = fm.to_r1c1(t, cell)
                except fm.FormulaSyntaxError:
                    key = t
                self._region_single(book, ctx0, sid, (r, c, r, c), t, key)

    def _region_single(
        self, book: _Book, ctx0: FormulaContext, sid: int, rect: Rect, text: str, key: str
    ) -> None:
        cell = _a1(rect[0], rect[1])
        ctx = dataclasses.replace(ctx0, sheet=self.sheets[sid].name, cell=cell)
        parsed = fm.parse(text, ctx)
        items, issues, wild, extra = self._analyse(book, sid, parsed, ctx)
        reg = self._add_region(book, sid, rect, key, text, "single")
        reg.formula_cells = 1
        reads = [
            _Read(
                s,
                it.rect[0],
                it.rect[2],
                False,
                False,
                it.rect[1],
                it.rect[3],
                False,
                False,
                it.certain,
                it.kind,
                it.text,
            )
            for it in items
            if it.rect is not None
            for s in it.sheets
        ]
        reads += [
            _Read(s, rr[0], rr[2], False, False, rr[1], rr[3], False, False, False, "reach", "")
            for s, rr in extra
        ]
        self._finish_region(book, reg, parsed, reads, issues, wild)

    def _resolve_spills(self) -> None:
        arrays: dict[tuple[int, int, int], Rect] = {}
        for reg in self.regions:
            if reg.kind == "array":
                arrays[(reg.sheet, reg.r1, reg.c1)] = reg.rect
        for reg in self.regions:
            if not any(r.kind == "spill" for r in reg.reads):
                continue
            new: list[_Read] = []
            for r in reg.reads:
                if r.kind != "spill":
                    new.append(r)
                    continue
                fixed = not (r.rrel1 or r.rrel2 or r.crel1 or r.crel2)
                hit = arrays.get((r.sheet, r.rv1, r.cv1)) if fixed else None
                if hit is not None:
                    new.append(
                        _Read(
                            r.sheet,
                            hit[0],
                            hit[2],
                            False,
                            False,
                            hit[1],
                            hit[3],
                            False,
                            False,
                            r.certain,
                            "ref",
                            r.text,
                        )
                    )
                else:
                    fp = _fwd(reg, r, reg.rect)
                    new.append(
                        _Read(
                            r.sheet,
                            fp[0],
                            MAX_ROWS,
                            False,
                            False,
                            fp[1],
                            MAX_COLS,
                            False,
                            False,
                            False,
                            "reach",
                            r.text,
                        )
                    )
                    reg.issues = (
                        *reg.issues,
                        _Issue("other", f"spill range of {r.text!r} not known", [(r.sheet, fp)]),
                    )
            reg.reads = tuple(new)


def _flags(a1: int, a2: int, p1: int, p2: int, d: int) -> tuple[bool, bool] | None:
    for q1, q2 in ((p1, p2), (p2, p1)):
        s1, s2 = q1 - a1, q2 - a2
        if s1 in (0, d) and s2 in (0, d):
            return (s1 == d, s2 == d)
    return None


def _predict(rect: Rect, rr: tuple[bool, bool], cc: tuple[bool, bool], dr: int, dc: int) -> Rect:
    e1 = rect[0] + (dr if rr[0] else 0)
    e2 = rect[2] + (dr if rr[1] else 0)
    f1 = rect[1] + (dc if cc[0] else 0)
    f2 = rect[3] + (dc if cc[1] else 0)
    return (min(e1, e2), min(f1, f2), max(e1, e2), max(f1, f2))


# ===========================================================================
# The graph
# ===========================================================================

_Hit = tuple[int, int]  # (region id, read index)


class FormulaDependencyGraph:
    """W3 ``DependencyGraph``: regions, reads with ranges, interval indexes, exact queries."""

    def __init__(self, b: _Builder) -> None:
        self.limits = b.lim
        self._books = b.books
        self._sheets = b.sheets
        self._regions = b.regions
        self._split_cells = b.split_cells
        self._by_id = {bk.file_id: bk for bk in self._books}
        self._verifications: dict[str, list[GraphVerification]] = {}
        self._cycles: list[Cycle] | None = None
        reg_entries: dict[int, list[tuple[int, int, int, int, Any]]] = {}
        cert: dict[int, list[tuple[int, int, int, int, Any]]] = {}
        unc: dict[int, list[tuple[int, int, int, int, Any]]] = {}
        for reg in self._regions:
            reg_entries.setdefault(reg.sheet, []).append((reg.r1, reg.c1, reg.r2, reg.c2, reg.id))
            for i, rd in enumerate(reg.reads):
                fp = _fwd(reg, rd, reg.rect)
                (cert if rd.certain else unc).setdefault(rd.sheet, []).append(
                    (fp[0], fp[1], fp[2], fp[3], (reg.id, i))
                )
        self._reg_idx = {s: _Index(e) for s, e in reg_entries.items()}
        self._cert_idx = {s: _Index(e) for s, e in cert.items()}
        self._unc_idx = {s: _Index(e) for s, e in unc.items()}

    # -- construction --------------------------------------------------------

    @classmethod
    def build(
        cls,
        workbooks: Sequence[WorkbookRef],
        *,
        links: Mapping[str, Mapping[int, str]] | None = None,
        limits: GraphLimits | None = None,
    ) -> FormulaDependencyGraph:
        """Read each workbook with X1 and build one graph. ``links`` optionally maps
        ``file_id -> {externalLink index: target file_id}``; otherwise links resolve by file name
        among the workbooks given."""
        from desk.xlsx.reader import read_cells, read_structure

        b = _Builder(limits or DEFAULT_LIMITS)
        for wb in workbooks:
            structure = read_structure(wb.path)
            cells = read_cells(wb.path, r1c1=True, ranges=False)
            b.add_book(wb.file_id, Path(wb.path).name, Path(wb.path), wb.version_id, structure, cells)
        return cls._finish(b, links)

    @classmethod
    def from_cells(
        cls,
        books: Sequence[BookCells],
        *,
        links: Mapping[str, Mapping[int, str]] | None = None,
        limits: GraphLimits | None = None,
    ) -> FormulaDependencyGraph:
        """Build from cells already in memory or streamed by the caller (reader order)."""
        b = _Builder(limits or DEFAULT_LIMITS)
        for bk in books:
            name = bk.name or (bk.path.name if bk.path else bk.file_id)
            b.add_book(bk.file_id, name, bk.path, bk.version_id, bk.structure, bk.cells)
        return cls._finish(b, links)

    @classmethod
    def _finish(cls, b: _Builder, links: Mapping[str, Mapping[int, str]] | None) -> FormulaDependencyGraph:
        b.resolve_links(links)
        b.make_regions()
        return cls(b)

    # -- lookups -----------------------------------------------------------------

    def _book(self, file_id: str) -> _Book:
        bk = self._by_id.get(file_id)
        if bk is None:
            raise UnknownWorkbook(
                Reason(
                    code=ReasonCode.unknown_file,
                    message=f"workbook {file_id!r} is not in the graph",
                    params={"file_id": file_id},
                )
            )
        return bk

    def _sheet(self, file_id: str, sheet: str) -> int:
        bk = self._book(file_id)
        sid = bk.sheet_ids.get(_key(sheet))
        if sid is None:
            raise UnknownSheet(
                Reason(
                    code=ReasonCode.missing_sheet,
                    message=f"no sheet {sheet!r} in {file_id}",
                    params={"sheet": sheet},
                )
            )
        return sid

    @staticmethod
    def _rect(ref: str) -> Rect:
        try:
            return parse_range(ref)
        except ValueError as e:
            raise GraphError(
                Reason(code=ReasonCode.unparseable_value, message=str(e), params={"ref": ref})
            ) from e

    @property
    def file_ids(self) -> list[str]:
        return [b.file_id for b in self._books]

    @property
    def region_count(self) -> int:
        return len(self._regions)

    @property
    def split_cells(self) -> int:
        """Cells that had to be parsed one by one (regions whose probes disagreed)."""
        return self._split_cells

    def _out(self, rid: int | None, sheet: int, rect: Rect, depth: int, unresolved: bool) -> Region:
        sh = self._sheets[sheet]
        r1c1 = self._regions[rid].r1c1 if rid is not None else None
        return Region(sh.file_id, sh.name, format_range(rect), r1c1, depth, unresolved)

    def regions(self, file_id: str | None = None) -> list[Region]:
        """Every formula region (graph node), in sheet then column order."""
        books = [self._book(file_id)] if file_id else self._books
        out = []
        for bk in books:
            for rid in bk.regions:
                reg = self._regions[rid]
                out.append(self._out(rid, reg.sheet, reg.rect, 0, reg.unresolved))
        return out

    # -- dependents ----------------------------------------------------------------

    def _hits(self, idx: dict[int, _Index], sheet: int, rect: Rect) -> list[_Hit]:
        ix = idx.get(sheet)
        return ix.query(rect[0], rect[1], rect[2], rect[3]) if ix else []

    def dependents(self, file_id: str, sheet: str, ref: str, transitive: bool = True) -> list[Region]:
        """Formula cells that read any cell of ``ref``, grouped by workbook, sheet, column."""
        sid = self._sheet(file_id, sheet)
        rect = self._rect(ref)
        return self._dependents([(sid, rect)], transitive)

    def dependents_of(self, cells: Iterable[tuple[str, str, str]], transitive: bool = True) -> list[Region]:
        """Dependents of several (file_id, sheet, range) at once (a change set's cells)."""
        seeds = [(self._sheet(f, s), self._rect(r)) for f, s, r in cells]
        return self._dependents(seeds, transitive)

    def _dependents(self, seeds: list[tuple[int, Rect]], transitive: bool) -> list[Region]:
        lim = self.limits
        steps = 0
        cert_cov: dict[int, _IntervalCover | _RectCover] = {}
        unc_cov: dict[int, _IntervalCover | _RectCover] = {}
        found: list[tuple[int, Rect, int, bool]] = []
        regions = self._regions

        def cov(d: dict[int, _IntervalCover | _RectCover], rid: int) -> _IntervalCover | _RectCover:
            c = d.get(rid)
            if c is None:
                c = d[rid] = _new_cover(regions[rid].rect)
            return c

        def tick(n: int = 1) -> None:
            nonlocal steps
            steps += n
            if steps > lim.max_query_steps:
                raise _limit("max_query_steps", steps, lim.max_query_steps)
            if len(found) > lim.max_query_results:
                raise _limit("max_query_results", len(found), lim.max_query_results)

        # phase 1: certain edges only
        q: deque[tuple[int, Rect, int, int | None]] = deque((s, r, 0, None) for s, r in seeds)
        certain_items: list[tuple[int, Rect, int, int | None]] = list(q)
        while q:
            sheet, rect, depth, came = q.popleft()
            hits = self._hits(self._cert_idx, sheet, rect)
            tick(1 + len(hits))
            for rid, ri in hits:
                reg = regions[rid]
                rd = reg.reads[ri]
                sub = _inv(reg, rd, rect)
                if sub is None:
                    continue
                if transitive and came == rid:
                    sub = _accelerate(reg, rd, rect, sub)
                for piece in cov(cert_cov, rid).take(sub):
                    found.append((rid, piece, depth + 1, True))
                    if transitive:
                        item = (reg.sheet, piece, depth + 1, rid)
                        q.append(item)
                        certain_items.append(item)
        # phase 2: uncertain edges and wildcards
        q2: deque[tuple[int, Rect, int, int | None]] = deque()
        wild_done: set[int] = set()

        def reach_uncertain(sheet: int, rect: Rect, depth: int, came: int | None, all_reads: bool) -> None:
            hits = self._hits(self._unc_idx, sheet, rect)
            if all_reads:
                hits = hits + self._hits(self._cert_idx, sheet, rect)
            tick(1 + len(hits))
            cand: list[tuple[int, Rect]] = []
            for rid, ri in hits:
                reg = regions[rid]
                rd = reg.reads[ri]
                sub = _inv(reg, rd, rect)
                if sub is None:
                    continue
                if transitive and came == rid:
                    sub = _accelerate(reg, rd, rect, sub)
                cand.append((rid, sub))
            book = self._sheets[sheet].book
            if book >= 0 and book not in wild_done:
                wild_done.add(book)
                for rid in self._books[book].wild_regions:
                    cand.append((rid, regions[rid].rect))
            for rid, sub in cand:
                cc = cert_cov.get(rid)
                pieces = cc.uncovered(sub) if cc is not None else [sub]
                for p in pieces:
                    for piece in cov(unc_cov, rid).take(p):
                        found.append((rid, piece, depth + 1, False))
                        if transitive:
                            q2.append((regions[rid].sheet, piece, depth + 1, rid))

        for sheet, rect, depth, came in certain_items:
            reach_uncertain(sheet, rect, depth, came, all_reads=False)
        while q2:
            sheet, rect, depth, came = q2.popleft()
            reach_uncertain(sheet, rect, depth, came, all_reads=True)
        return self._coalesce(found)

    def _coalesce(self, found: list[tuple[int, Rect, int, bool]]) -> list[Region]:
        found.sort(key=lambda x: (x[0], not x[3], x[1][1], x[1][0]))
        merged: list[tuple[int, Rect, int, bool]] = []
        for rid, rect, depth, certain in found:
            if merged:
                prid, pr, pd, pc = merged[-1]
                if prid == rid and pc == certain:
                    if pr[1] == rect[1] and pr[3] == rect[3] and pr[2] + 1 == rect[0]:
                        merged[-1] = (rid, (pr[0], pr[1], rect[2], pr[3]), min(pd, depth), pc)
                        continue
                    if pr[0] == rect[0] and pr[2] == rect[2] and pr[3] + 1 == rect[1]:
                        merged[-1] = (rid, (pr[0], pr[1], pr[2], rect[3]), min(pd, depth), pc)
                        continue
            merged.append((rid, rect, depth, certain))
        out = [(self._regions[rid], rect, depth, certain) for rid, rect, depth, certain in merged]
        out.sort(key=lambda x: (self._sheet_rank(x[0].sheet), x[1][1], x[1][0]))
        return [self._out(reg.id, reg.sheet, rect, depth, not certain) for reg, rect, depth, certain in out]

    def _sheet_rank(self, sid: int) -> tuple[int, int]:
        sh = self._sheets[sid]
        return (sh.book if sh.book >= 0 else len(self._books), sid)

    # -- precedents ----------------------------------------------------------------

    def precedents(self, file_id: str, sheet: str, ref: str, transitive: bool = False) -> list[Region]:
        """Ranges that the formula cells of ``ref`` read (as read: input cells and formula cells
        alike), at every depth when ``transitive``. Possible reads of dynamic formulas and
        over-approximations are returned with ``unresolved=True``."""
        sid = self._sheet(file_id, sheet)
        rect = self._rect(ref)
        return self._precedents(sid, rect, transitive)

    def _precedents(self, sid: int, rect: Rect, transitive: bool) -> list[Region]:
        lim = self.limits
        steps = 0
        regions = self._regions
        cert_cov: dict[int, _IntervalCover | _RectCover] = {}
        unc_cov: dict[int, _IntervalCover | _RectCover] = {}
        emitted: dict[tuple[int, Rect, bool], int] = {}

        def cov(d: dict[int, _IntervalCover | _RectCover], rid: int) -> _IntervalCover | _RectCover:
            c = d.get(rid)
            if c is None:
                c = d[rid] = _new_cover(regions[rid].rect)
            return c

        def tick(n: int = 1) -> None:
            nonlocal steps
            steps += n
            if steps > lim.max_query_steps:
                raise _limit("max_query_steps", steps, lim.max_query_steps)
            if len(emitted) > lim.max_query_results:
                raise _limit("max_query_results", len(emitted), lim.max_query_results)

        def emit(sheet: int, r: Rect, certain: bool, depth: int) -> None:
            k = (sheet, r, certain)
            if k not in emitted or emitted[k] > depth:
                emitted[k] = depth

        def pieces_in(sheet: int, r: Rect) -> list[tuple[int, Rect]]:
            ix = self._reg_idx.get(sheet)
            if ix is None:
                return []
            out = []
            for rid in ix.query(r[0], r[1], r[2], r[3]):
                i = _intersect(regions[rid].rect, r)
                if i is not None:
                    out.append((rid, i))
            return out

        q: deque[tuple[int, Rect, int]] = deque()
        for rid, piece in pieces_in(sid, rect):
            for p in cov(cert_cov, rid).take(piece):
                q.append((rid, p, 0))
        certain_pieces: list[tuple[int, Rect, int]] = list(q)
        while q:
            rid, piece, depth = q.popleft()
            reg = regions[rid]
            tick(1 + len(reg.reads))
            for rd in reg.reads:
                if not rd.certain:
                    continue
                r = _fwd(reg, rd, piece)
                emit(rd.sheet, r, True, depth + 1)
                if transitive:
                    for nrid, np_ in pieces_in(rd.sheet, r):
                        for p in cov(cert_cov, nrid).take(np_):
                            item = (nrid, p, depth + 1)
                            q.append(item)
                            certain_pieces.append(item)
        q2: deque[tuple[int, Rect, int]] = deque()
        wild_done: set[int] = set()

        def expand(rid: int, piece: Rect, depth: int, all_reads: bool) -> None:
            reg = regions[rid]
            tick(1 + len(reg.reads))
            for rd in reg.reads:
                if rd.certain and not all_reads:
                    continue
                r = _fwd(reg, rd, piece)
                emit(rd.sheet, r, False, depth + 1)
                if transitive:
                    for nrid, np_ in pieces_in(rd.sheet, r):
                        cc = cert_cov.get(nrid)
                        for p0 in cc.uncovered(np_) if cc is not None else [np_]:
                            for p in cov(unc_cov, nrid).take(p0):
                                q2.append((nrid, p, depth + 1))
            for b in reg.wild:
                for s in self._books[b].sheet_ids.values():
                    emit(s, parse_range(WHOLE_SHEET), False, depth + 1)
                if transitive and b not in wild_done:
                    wild_done.add(b)
                    for nrid in self._books[b].regions:
                        nreg = regions[nrid]
                        cc = cert_cov.get(nrid)
                        for p0 in cc.uncovered(nreg.rect) if cc is not None else [nreg.rect]:
                            for p in cov(unc_cov, nrid).take(p0):
                                q2.append((nrid, p, depth + 1))

        for rid, piece, depth in certain_pieces:
            expand(rid, piece, depth, all_reads=False)
        while q2:
            rid, piece, depth = q2.popleft()
            expand(rid, piece, depth, all_reads=True)
        certain_keys = {(s, r) for (s, r, c) in emitted if c}
        rows = [(s, r, d, c) for (s, r, c), d in emitted.items() if c or (s, r) not in certain_keys]
        rows.sort(key=lambda x: (self._sheet_rank(x[0]), x[1][1], x[1][0], x[1][3], x[1][2], not x[3]))
        return [self._out(self._formula_at(s, r), s, r, d, not c) for s, r, d, c in rows]

    def _formula_at(self, sheet: int, rect: Rect) -> int | None:
        """The region id when ``rect`` lies inside one formula region, else None."""
        ix = self._reg_idx.get(sheet)
        if ix is None:
            return None
        for rid in ix.query(rect[0], rect[1], rect[2], rect[3]):
            reg = self._regions[rid]
            if reg.r1 <= rect[0] and rect[2] <= reg.r2 and reg.c1 <= rect[1] and rect[3] <= reg.c2:
                return rid
        return None

    # -- unresolved ----------------------------------------------------------------

    def unresolved(self) -> list[Region]:
        """Every formula region with a dynamic, approximate or unresolvable reference."""
        out = []
        for bk in self._books:
            for rid in bk.regions:
                reg = self._regions[rid]
                if reg.unresolved:
                    out.append(self._out(rid, reg.sheet, reg.rect, 0, True))
        return out

    def _addr(self, sheet: int, rect: Rect) -> RangeAddress:
        sh = self._sheets[sheet]
        fid = sh.file_id if sh.book >= 0 else None
        return RangeAddress(file_id=fid, sheet=sh.name, range=format_range(rect))

    def unresolved_items(self, file_id: str | None = None) -> list[UnresolvedItem]:
        """Model ``unresolved`` entries for a workbook (default: the first one), cycles included."""
        bk = self._book(file_id) if file_id else self._books[0]
        out: list[UnresolvedItem] = []
        n = 0
        for rid in bk.regions:
            reg = self._regions[rid]
            issues = list(reg.issues)
            if not issues and any(not r.certain for r in reg.reads):
                approx = [(r.sheet, _fwd(reg, r, reg.rect)) for r in reg.reads if not r.certain]
                issues.append(_Issue("other", "over-approximated reference (range operator)", approx))
            for iss in issues:
                n += 1
                out.append(
                    UnresolvedItem(
                        id=f"u{n}_{_a1(reg.r1, reg.c1).lower()}",
                        kind=iss.kind,  # type: ignore[arg-type]
                        location=self._addr(reg.sheet, reg.rect),
                        formula=reg.formula,
                        reach=[self._addr(s, r) for s, r in iss.reach],
                        reaches_everything=iss.everything,
                        detail=iss.detail[:2000],
                    )
                )
        for cyc in self.cycles():
            if not cyc.regions or cyc.regions[0].file_id != bk.file_id:
                continue
            n += 1
            first = cyc.regions[0]
            where = ", ".join(f"{s}!{c}" for _f, s, c in cyc.cells[:20])
            out.append(
                UnresolvedItem(
                    id=f"u{n}_cycle",
                    kind="other",
                    location=RangeAddress(file_id=first.file_id, sheet=first.sheet, range=first.range),
                    formula=None,
                    reach=[
                        RangeAddress(file_id=r.file_id, sheet=r.sheet, range=r.range) for r in cyc.regions
                    ],
                    reaches_everything=False,
                    detail=(
                        "circular_reference: " + (where if cyc.verified else "possible, too large to check")
                    )[:2000],
                )
            )
        return out

    # -- summary -----------------------------------------------------------------

    def to_summary(self, file_id: str | None = None) -> DependencySummary:
        """``DependencySummary`` of one workbook (default: the first). Regions here are per column
        (the contract's ``column_id`` granularity): segments of one formula in a column separated
        only by non-formula cells form one region; ``cell_count`` counts the formula cells."""
        bk = self._book(file_id) if file_id else self._books[0]
        edges = cross_sheet = cross_wb = 0
        cols: dict[tuple[int, int], list[tuple[int, int, _Region]]] = {}
        for rid in bk.regions:
            reg = self._regions[rid]
            n = reg.formula_cells
            for rd in reg.reads:
                edges += n
                tsh = self._sheets[rd.sheet]
                if tsh.book != bk.idx:
                    cross_wb += n
                elif rd.sheet != reg.sheet:
                    cross_sheet += n
            for c in range(reg.c1, reg.c2 + 1):
                cols.setdefault((reg.sheet, c), []).append((reg.r1, reg.r2, reg))
        regions: list[FormulaRegion] = []
        for (sheet, c), segs in sorted(cols.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            segs.sort(key=lambda s: s[0])
            groups: list[list[tuple[int, int, _Region]]] = []
            for seg in segs:
                reg = seg[2]
                if reg.kind == "array" and c != reg.c1:
                    continue
                prev = groups[-1][-1][2] if groups else None
                if (
                    prev is not None
                    and reg.r1c1
                    and prev.r1c1 == reg.r1c1
                    and reg.kind != "array"
                    and prev.kind != "array"
                ):
                    groups[-1].append(seg)
                else:
                    groups.append([seg])
            for g in groups:
                head = g[0][2]
                if head.kind == "array":
                    rng, count, r1 = format_range(head.rect), _area(head.rect), head.r1
                else:
                    r1 = g[0][0]
                    rng = format_range((r1, c, g[-1][1], c))
                    count = sum(b - a + 1 for a, b, _reg in g)
                reads = [
                    self._addr(rd.sheet, _fwd(head, rd, (head.r1, c, head.r1, c)))
                    for rd in head.reads
                    if rd.certain
                ]
                regions.append(
                    FormulaRegion(
                        id=f"r{len(regions) + 1}_{_a1(r1, c).lower()}",
                        sheet=self._sheets[sheet].name,
                        range=rng,
                        formula_r1c1=head.r1c1 or (head.formula or "="),
                        cell_count=max(1, count),
                        reads=reads,
                        functions=list(head.functions),
                        volatile=head.volatile,
                        dynamic=head.dynamic,
                    )
                )
        return DependencySummary(
            formula_cells=bk.formula_cells,
            region_count=len(regions),
            input_ranges=self._input_ranges(bk),
            edges=edges,
            cross_sheet_edges=cross_sheet,
            cross_workbook_edges=cross_wb,
            regions=regions,
            external_workbooks=list(bk.externals),
            verification=list(self._verifications.get(bk.file_id, [])),
        )

    def _input_ranges(self, bk: _Book) -> int:
        """Distinct ranges read by the workbook's formulas that hold no formula cell (graph leaves)."""
        seen: set[tuple[int, Rect]] = set()
        for rid in bk.regions:
            reg = self._regions[rid]
            for rd in reg.reads:
                if rd.certain:
                    seen.add((rd.sheet, _fwd(reg, rd, reg.rect)))
        n = 0
        for sheet, r in seen:
            ix = self._reg_idx.get(sheet)
            if ix is None or not ix.query(r[0], r[1], r[2], r[3]):
                n += 1
        return n

    # -- cycles -----------------------------------------------------------------

    def cycles(self) -> list[Cycle]:
        """Circular references over certain edges (computed once, then cached)."""
        if self._cycles is None:
            self._cycles = self._find_cycles()
        return self._cycles

    def _region_edges(self) -> dict[int, set[int]]:
        """precedent region -> dependent regions, certain edges only."""
        out: dict[int, set[int]] = {}
        count = 0
        for reg in self._regions:
            for rd in reg.reads:
                if not rd.certain:
                    continue
                fp = _fwd(reg, rd, reg.rect)
                ix = self._reg_idx.get(rd.sheet)
                if ix is None:
                    continue
                for aid in ix.query(fp[0], fp[1], fp[2], fp[3]):
                    a = self._regions[aid]
                    i = _intersect(a.rect, fp)
                    if i is None or _inv(reg, rd, i) is None:
                        continue
                    s = out.setdefault(aid, set())
                    if reg.id not in s:
                        s.add(reg.id)
                        count += 1
                        if count > self.limits.max_cycle_edges:
                            raise _limit("max_cycle_edges", count, self.limits.max_cycle_edges)
        return out

    def _find_cycles(self) -> list[Cycle]:
        edges = self._region_edges()
        sccs = _tarjan(len(self._regions), edges)
        out: list[Cycle] = []
        for comp in sccs:
            if len(comp) == 1:
                rid = comp[0]
                if rid not in edges.get(rid, ()):
                    continue
            members = set(comp)
            if self._monotone(members):
                continue
            cyc = self._cell_cycle(members)
            regs = tuple(
                self._out(rid, self._regions[rid].sheet, self._regions[rid].rect, 0, False)
                for rid in sorted(members, key=lambda r: (self._sheet_rank(self._regions[r].sheet), r))
            )
            if cyc is None:
                continue
            cells, verified = cyc
            out.append(Cycle(regs, cells, verified))
        return out

    def _internal_reads(self, members: set[int]) -> Iterator[tuple[_Region, _Read]]:
        for rid in members:
            reg = self._regions[rid]
            for rd in reg.reads:
                if not rd.certain:
                    continue
                fp = _fwd(reg, rd, reg.rect)
                ix = self._reg_idx.get(rd.sheet)
                if ix is None:
                    continue
                for aid in ix.query(fp[0], fp[1], fp[2], fp[3]):
                    if aid in members:
                        i = _intersect(self._regions[aid].rect, fp)
                        if i is not None and _inv(reg, rd, i) is not None:
                            yield reg, rd
                            break

    def _monotone(self, members: set[int]) -> bool:
        """True when every edge inside the group moves strictly one way in a lexicographic cell
        order on one sheet (so no cell can reach itself)."""
        sheets = {self._regions[r].sheet for r in members}
        if len(sheets) != 1:
            return False
        orders = {"row_dec", "row_inc", "col_dec", "col_inc"}
        for reg, rd in self._internal_reads(members):
            if rd.sheet != reg.sheet:
                return False
            ok: set[str] = set()
            rr = rd.rrel1 and rd.rrel2
            cr = rd.crel1 and rd.crel2
            ro = (rd.rv1 - reg.r1, rd.rv2 - reg.r1)
            co = (rd.cv1 - reg.c1, rd.cv2 - reg.c1)
            if rr and max(ro) <= 0 and (max(ro) < 0 or (cr and max(co) < 0)):
                ok.add("row_dec")
            if rr and min(ro) >= 0 and (min(ro) > 0 or (cr and min(co) > 0)):
                ok.add("row_inc")
            if cr and max(co) <= 0 and (max(co) < 0 or (rr and max(ro) < 0)):
                ok.add("col_dec")
            if cr and min(co) >= 0 and (min(co) > 0 or (rr and min(ro) > 0)):
                ok.add("col_inc")
            orders &= ok
            if not orders:
                return False
        return True

    def _cell_cycle(self, members: set[int]) -> tuple[tuple[tuple[str, str, str], ...], bool] | None:
        lim = self.limits
        total = sum(_area(self._regions[r].rect) for r in members)
        if total > lim.max_cycle_cells:
            return ((), False)
        regs = [self._regions[r] for r in members]
        by_sheet: dict[int, list[_Region]] = {}
        for g in regs:
            by_sheet.setdefault(g.sheet, []).append(g)
        nodes: list[tuple[int, int, int]] = []
        for g in regs:
            for r in range(g.r1, g.r2 + 1):
                for c in range(g.c1, g.c2 + 1):
                    nodes.append((g.id, r, c))
        index = {(self._regions[rid].sheet, r, c): i for i, (rid, r, c) in enumerate(nodes)}
        adj: list[list[int]] = [[] for _ in nodes]
        count = 0
        for i, (rid, r, c) in enumerate(nodes):
            g = self._regions[rid]
            for rd in g.reads:
                if not rd.certain:
                    continue
                rr = _fwd(g, rd, (r, c, r, c))
                for a in by_sheet.get(rd.sheet, []):
                    x = _intersect(a.rect, rr)
                    if x is None:
                        continue
                    for pr in range(x[0], x[2] + 1):
                        for pc in range(x[1], x[3] + 1):
                            adj[i].append(index[(a.sheet, pr, pc)])
                            count += 1
                            if count > lim.max_cycle_edges:
                                return ((), False)
        path = _find_cycle(adj)
        if path is None:
            return None
        cells = tuple(
            (
                self._sheets[self._regions[nodes[i][0]].sheet].file_id,
                self._sheets[self._regions[nodes[i][0]].sheet].name,
                _a1(nodes[i][1], nodes[i][2]),
            )
            for i in path
        )
        return (cells, True)

    # -- verification -----------------------------------------------------------

    def verify(self, tracer: PrecedentTracer, sample: Sequence[tuple[str, str]]) -> list[Mismatch]:
        """Compare direct precedents of sampled (sheet, cell) of the first workbook with the
        engine's own tracing. A cell matches when every certain read is in the engine's list and
        every engine reference is within our certain plus possible reads."""
        bk = self._books[0]
        return self.verify_book(bk.file_id, tracer, sample)

    def verify_book(
        self, file_id: str, tracer: PrecedentTracer, sample: Sequence[tuple[str, str]]
    ) -> list[Mismatch]:
        bk = self._book(file_id)
        if len(sample) > self.limits.max_verify_sample:
            raise _limit("max_verify_sample", len(sample), self.limits.max_verify_sample)
        if bk.path is None:
            raise GraphError(
                Reason(
                    code=ReasonCode.unknown_file,
                    message="workbook has no path to trace",
                    params={"file_id": file_id},
                )
            )
        traced = tracer.trace(bk.path, list(sample))
        out: list[Mismatch] = []
        for sheet, cell in sample:
            sid = self._sheet(file_id, sheet)
            r, c = _cell(cell)
            ours = self._precedents(sid, (r, c, r, c), transitive=False)
            cert: list[tuple[int, Rect]] = []
            poss: list[tuple[int, Rect]] = []
            for reg in ours:
                s = self._sheet_of(reg.file_id, reg.sheet)
                if s is None:
                    continue
                (poss if reg.unresolved else cert).append((s, parse_range(reg.range)))
            eng_raw = traced.get((sheet, cell), traced.get((sheet, cell.upper()), []))
            eng: list[tuple[int, Rect]] = []
            bad = False
            for t in eng_raw:
                p = self._engine_ref(bk, sid, t)
                if p is None:
                    bad = True
                else:
                    eng.append(p)
            ok = not bad and _covered(cert, eng) and _covered(eng, cert + poss)
            if not ok:
                out.append(
                    Mismatch(
                        sheet=sheet,
                        cell=cell,
                        ours=tuple(f"{self._sheets[s].name}!{format_range(x)}" for s, x in cert),
                        engine=tuple(eng_raw),
                    )
                )
        engine_name = getattr(tracer, "engine", None)
        if engine_name in (e.value for e in Engine):
            self._verifications.setdefault(file_id, []).append(
                GraphVerification(
                    engine=Engine(engine_name),
                    sampled_cells=len(sample),
                    mismatches=len(out),
                    verified_at=dt.datetime.now(dt.UTC),
                )
            )
        return out

    def _sheet_of(self, file_id: str, sheet: str) -> int | None:
        bk = self._by_id.get(file_id)
        if bk is not None:
            return bk.sheet_ids.get(_key(sheet))
        for sh in self._sheets:
            if sh.book < 0 and sh.file_id == file_id and _key(sh.name) == _key(sheet):
                return sh.id
        return None

    _ENGINE_LO = re.compile(
        r"^(?:'(?P<file>[^']*)'#)?\$?(?P<sheet>'(?:[^']|'')+'|[^.]+)\.(?P<rng>[$A-Za-z0-9:.]+)$"
    )
    _ENGINE_XL = re.compile(r"^(?:(?P<q>'(?:[^']|'')+')|(?P<u>[^!]+))!(?P<rng>[$A-Za-z0-9:]+)$")

    def _engine_ref(self, bk: _Book, sid: int, text: str) -> tuple[int, Rect] | None:
        t = text.strip().lstrip("=")
        book = bk
        sheet_name: str | None = None
        rng = t
        m = self._ENGINE_XL.match(t)
        if m:
            quoted = m.group("q")
            sheet_part = quoted[1:-1].replace("''", "'") if quoted is not None else m.group("u")
            rng = m.group("rng")
            wb = re.match(r"^\[(?P<wb>[^\]]+)\](?P<sheet>.*)$", sheet_part)
            if wb:
                name = wb.group("wb")
                sheet_part = wb.group("sheet")
                target = bk.ext_map.get(int(name)) if name.isdigit() else self._by_name_lookup(name, bk.idx)
                if target is None:
                    return None
                book = self._books[target]
            sheet_name = sheet_part
        else:
            m2 = self._ENGINE_LO.match(t)
            if m2:
                if m2.group("file"):
                    target = self._by_name_lookup(m2.group("file"), bk.idx)
                    if target is None:
                        return None
                    book = self._books[target]
                s = m2.group("sheet")
                sheet_name = s[1:-1].replace("''", "'") if s.startswith("'") else s
                rng = m2.group("rng").replace("$", "")
                if ":" in rng:
                    a, b = rng.split(":", 1)
                    b = b.split(".")[-1]
                    rng = f"{a}:{b}"
        s_id = sid if sheet_name is None else book.sheet_ids.get(_key(sheet_name))
        if s_id is None:
            return None
        try:
            return (s_id, parse_range(rng))
        except ValueError:
            return None

    def _by_name_lookup(self, name: str, exclude: int) -> int | None:
        k = _basename(name)
        cands = [b.idx for b in self._books if _basename(b.name) == k and b.idx != exclude]
        return cands[0] if len(cands) == 1 else None


def _covered(a: list[tuple[int, Rect]], b: list[tuple[int, Rect]]) -> bool:
    """Every cell of a lies in b."""
    for s, r in a:
        rest = _minus_all([r], (x for t, x in b if t == s))
        if rest:
            return False
    return True


def _tarjan(n: int, edges: Mapping[int, set[int]]) -> list[list[int]]:
    """Strongly connected components with at least one edge, iteratively."""
    index = 0
    idx: dict[int, int] = {}
    low: dict[int, int] = {}
    on: set[int] = set()
    stack: list[int] = []
    out: list[list[int]] = []
    nodes = set(edges)
    for vs in edges.values():
        nodes |= vs
    for root in sorted(nodes):
        if root in idx:
            continue
        work: list[tuple[int, Iterator[int]]] = [(root, iter(sorted(edges.get(root, ()))))]
        idx[root] = low[root] = index
        index += 1
        stack.append(root)
        on.add(root)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in idx:
                    idx[w] = low[w] = index
                    index += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(sorted(edges.get(w, ())))))
                    advanced = True
                    break
                if w in on:
                    low[v] = min(low[v], idx[w])
            if advanced:
                continue
            work.pop()
            if work:
                u = work[-1][0]
                low[u] = min(low[u], low[v])
            if low[v] == idx[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1 or v in edges.get(v, ()):
                    out.append(sorted(comp))
    return out


def _find_cycle(adj: list[list[int]]) -> list[int] | None:
    """One directed cycle (node list) or None, by iterative three-colour DFS."""
    n = len(adj)
    color = [0] * n
    parent = [-1] * n
    for s in range(n):
        if color[s]:
            continue
        stack: list[tuple[int, int]] = [(s, 0)]
        color[s] = 1
        while stack:
            v, i = stack[-1]
            if i < len(adj[v]):
                stack[-1] = (v, i + 1)
                w = adj[v][i]
                if color[w] == 0:
                    color[w] = 1
                    parent[w] = v
                    stack.append((w, 0))
                elif color[w] == 1:
                    path = [v]
                    x = v
                    while x != w:
                        x = parent[x]
                        path.append(x)
                    path.reverse()
                    return path
            else:
                color[v] = 2
                stack.pop()
    return None
