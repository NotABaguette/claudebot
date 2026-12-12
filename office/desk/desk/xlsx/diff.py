"""X4 cell diff: what changed between two versions of a workbook, cell by cell.

``diff(before, after, recalc_before, recalc_after, model)`` returns a :class:`CellDiffResult`, a
:class:`desk.interfaces.Diff` (the contract tuples ``direct``, ``ripple``, ``format_only``, ``added``,
``removed``, ``parts_changed``, ``lookalikes``) plus the detail the contract has no place for yet
(formula text before and after, where a moved row was, structural changes, alignment statistics).

Kinds
-----
- ``direct``: the stored content of the cell changed: an input value was typed, cleared or replaced, or
  a formula was edited, added or removed (a constant typed over a formula is ``direct``).
- ``ripple``: a formula cell whose formula is unchanged but whose value moved.
- ``format_only``: value and formula unchanged, the cell's style (font, fill, border, number format,
  alignment) changed.
- ``added`` / ``removed``: the cell belongs to a row, column or sheet that exists on one side only.
  A value typed into an empty cell of an existing row and column is ``direct``, not ``added``.
- ``lookalikes`` repeats the entries of the lists above whose ``lookalike`` is set: before and after
  render alike but differ in their characters (Arabic ي/ك against Persian ی/ک, Persian or Arabic digits
  against ASCII digits, zero-width and direction characters such as the ZWNJ, digits stored as text
  against the number). These silently break lookups, so they are reported apart.

Values are compared exactly: numbers as :class:`~decimal.Decimal` (``1.0`` equals ``1``; a date equals
the number of its serial, so a number-format change between them is ``format_only``), text by code
point, booleans and errors by value. Formula text is compared separately from the value: two formulas
are the same when their A1 text or their R1C1 text is equal, so a formula that moved with its row
(row inserted above) is not a change. Formula values come from ``recalc_before`` / ``recalc_after``
when given (cells the engine left ``uncomputed`` are not compared), otherwise from the values cached in
the file; a formula cell without a cached value (an X2 patch clears them on appended rows) is not
compared either and is counted in ``stats.values_unknown``. When the two values of one cell come from
different sources (the file's cache on one side, an engine on the other) numbers are compared with
X3's ``same_value`` tolerance instead, because engines and Excel round the last digit differently.

Alignment
---------
Sheets pair by name, then (for renamed sheets) by equal content, then by position.

Within a sheet, columns pair by header text (folded with N3 ``match_key``), so an inserted column does
not shift the rest; columns without a matching header pair by their offset from the nearest matched
column, so a renamed header is a ``direct`` change of the header cell and not a removed and added column.

Rows of a keyed table pair by primary key, so an inserted, deleted or re-sorted row does not show the
rest of the table as changed. The table and key come from the ``model`` (``TableModel`` with a primary
key: its header row is located by the key headers, so the model of another version still fits), else
from an Excel table object or an inferred header row, with the key inferred from a sample of rows (the
leftmost column, or pair of columns, whose values are present and unique). Keys are folded with
``match_key``, so a key that changed only by lookalike characters or digit set keeps its row and the key
cell is reported as a lookalike change. Duplicate keys pair first-come first-served. Rows above and
including the header pair by their offset from the header row; rows below the table (totals, check
cells) by their offset from the table's last row. A sheet without a usable key pairs rows by number.

Streaming and bounds
--------------------
Both versions are streamed with the X1 reader sheet by sheet, row by row, in lockstep. Only rows out of
place are held: a row whose key has not yet appeared on the other side waits in a pending set; past
``DiffLimits.memory_rows`` the pending rows go to a temporary SQLite file (rows encoded as JSON, no
pickling). Memory therefore stays flat in the number of rows: an append, an insert or a few edits hold
a handful of rows, a full re-sort spills to disk. The reported differences themselves are kept in
memory and bounded by ``max_differences``. Cells read, pending rows, sheets and differences are
bounded by :class:`DiffLimits`; exceeding one raises :class:`DiffLimitExceeded` (a typed
:class:`~desk.interfaces.DeskError` whose reason names the limit).

Part-level changes
------------------
``parts_changed`` lists every package part whose decompressed bytes differ, or that exists on one side
only. ``structure`` explains them: macros (VBA project added, removed or changed; macro sheets), external
links (added, removed, target or sheet list changed, cached values changed), defined names, styles,
sheets (added, removed, renamed, visibility, direction, protection), table objects, data validations,
conditional formats and workbook protection.

Ripple and the dependency graph
-------------------------------
When a W3 ``FormulaDependencyGraph`` of the after version is passed, every ripple cell is checked
against the dependents of the changed cells: ``explained`` is ``False`` for a ripple no changed cell
reaches (a volatile function, a stale cache, a linked workbook that changed), ``True`` otherwise.

Not done here: telling which change set wrote a cell (``overwrote_change_set_id``; H1 knows), aligning
two independent keyed tables side by side on one sheet (the larger keyed table sets the row pairing of
the sheet), recognising a formula that changed only because columns were inserted between its
references (it is reported ``direct`` with both texts), and cell values inside charts or pivot caches
(their parts are reported as changed).
"""

from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import itertools
import json
import os
import shutil
import sqlite3
import tempfile
from collections import deque
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

from desk.interfaces import CellKey, DeskError, Diff, RecalcResult
from desk.normalize.chars import BIDI_CONTROLS, DIGIT_MAP, INVISIBLES
from desk.normalize.keys import lookalike_differences, match_key
from desk.normalize.numbers import parse_amount
from desk.types import (
    CellAddress,
    CellDiff,
    CellValue,
    DateCellValue,
    EmptyValue,
    ErrorValue,
    ExcelError,
    LookalikeNote,
    NumberValue,
    Reason,
    ReasonCode,
    TableModel,
    TextValue,
    WorkbookModel,
)
from desk.xlsx.reader import (
    ReadCell,
    ReaderLimits,
    WorkbookDetails,
    col_letter,
    open_package,
    parse_range,
    read_cells,
    read_details,
    to_cell_value,
)
from desk.xlsx.recalc import same_value

__all__ = [
    "CellChange",
    "CellDiffResult",
    "CellDiffer",
    "DiffError",
    "DiffLimitExceeded",
    "DiffLimits",
    "DiffStats",
    "SheetAlignment",
    "StructureChange",
    "diff",
]

Kind = Literal["direct", "ripple", "format_only", "added", "removed"]
ValueOrigin = Literal["input", "cached", "engine", "unknown"]

# Until CHANGES.md "X4 change 2" is accepted the limit error carries file_too_large with params.limit.
_LIMIT_CODE = ReasonCode.file_too_large


# ===========================================================================
# Errors, limits, result types
# ===========================================================================


class DiffError(DeskError):
    """The diff could not be computed."""


class DiffLimitExceeded(DiffError):
    """A bound of :class:`DiffLimits` was exceeded; ``reason.params['limit']`` names it."""


def _limit(name: str, maximum: int) -> DiffLimitExceeded:
    return DiffLimitExceeded(
        Reason(
            code=_LIMIT_CODE,
            message=f"cell diff stopped: {name} exceeded its bound of {maximum}",
            params={"limit": name, "maximum": maximum, "component": "x4_diff"},
        )
    )


@dataclass(frozen=True, slots=True)
class DiffLimits:
    """Bounds on the work of one diff. Defaults admit any workbook X1 reads in practice."""

    max_cells: int = 200_000_000  # cells read, both versions together
    max_differences: int = 2_000_000  # cell differences reported
    max_sheets: int = 2_000  # worksheets per version
    memory_rows: int = 20_000  # out-of-place rows held in memory before spilling to disk
    max_pending_rows: int = 20_000_000  # out-of-place rows held in total (memory and disk)
    header_scan_rows: int = 30  # rows searched for a header row
    key_sample_rows: int = 500  # data rows sampled to infer a key
    max_graph_seeds: int = 200_000  # changed cells passed to the dependency graph
    reader: ReaderLimits | None = None


DEFAULT_LIMITS = DiffLimits()


@dataclass(frozen=True, slots=True)
class CellChange:
    """One differing cell with everything known about it (the contract ``CellDiff`` carries less).

    ``sheet``/``ref`` is the cell's address in the after version (in the before version for
    ``removed``); ``before_sheet``/``before_ref`` where the cell was (``None`` for ``added``).
    """

    kind: Kind
    sheet: str
    ref: str
    before_sheet: str | None
    before_ref: str | None
    before: CellValue | None
    after: CellValue | None
    formula_before: str | None = None
    formula_after: str | None = None
    value_changed: bool = False
    formula_changed: bool = False
    format_changed: bool = False
    style_before: str | None = None
    style_after: str | None = None
    origin_before: ValueOrigin = "input"
    origin_after: ValueOrigin = "input"
    lookalike: LookalikeNote | None = None
    lookalike_categories: tuple[str, ...] = ()
    table_id: str | None = None
    column_id: str | None = None
    row_key: Mapping[str, str | int] | None = None
    explained: bool | None = None  # ripple reached by a changed cell (only with a graph)

    @property
    def moved(self) -> bool:
        """The cell's position differs between the versions (its row or column moved)."""
        return self.before_ref is not None and (self.before_ref, self.before_sheet) != (self.ref, self.sheet)


@dataclass(frozen=True, slots=True)
class StructureChange:
    """A workbook-level change: macros, external links, names, styles, sheets, tables, validations."""

    kind: str  # e.g. macros_changed, external_link_target_changed, defined_name_added, sheet_renamed
    target: str  # what it concerns: a part, a name, a sheet, a table, a link index
    before: str | None = None
    after: str | None = None


@dataclass(frozen=True, slots=True)
class SheetAlignment:
    """How the rows and columns of one sheet were paired."""

    sheet: str  # after name (before name for a removed sheet)
    before_sheet: str | None
    mode: Literal["keyed", "positional", "added", "removed"]
    key_source: Literal["model", "table_object", "inferred", "none"] = "none"
    table_id: str | None = None
    key_headers: tuple[str, ...] = ()
    header_row_before: int | None = None
    header_row_after: int | None = None
    rows_paired: int = 0
    rows_moved: int = 0
    rows_added: int = 0
    rows_removed: int = 0
    columns_added: tuple[str, ...] = ()  # after column letters
    columns_removed: tuple[str, ...] = ()  # before column letters
    columns_moved: int = 0
    note: str | None = None


@dataclass(slots=True)
class DiffStats:
    """Work done and things not compared."""

    cells_read: int = 0
    cells_compared: int = 0
    values_unknown: int = 0  # formula cells whose value was not known on a side (not compared)
    tolerance_compared: int = 0  # formula values from different sources compared with tolerance
    rows_spilled: int = 0
    sheets: int = 0


@dataclass(frozen=True, slots=True)
class CellDiffResult(Diff):
    """The X4 ``Diff`` plus the detail behind it (same cells, richer records)."""

    changes: tuple[CellChange, ...] = ()
    structure: tuple[StructureChange, ...] = ()
    alignments: tuple[SheetAlignment, ...] = ()
    stats: DiffStats = field(default_factory=DiffStats)

    def changes_of(self, kind: Kind) -> list[CellChange]:
        return [c for c in self.changes if c.kind == kind]


# ===========================================================================
# Values
# ===========================================================================

_EMPTY_KEY: tuple[Any, ...] = ("empty",)
_UNKNOWN = object()


def _num_text(d: Decimal) -> str:
    if d == d.to_integral_value():
        return str(int(d))
    return format(d.normalize(), "f")


def _raw_key(c: ReadCell) -> tuple[Any, ...]:
    """Comparable identity of a cell's stored value (no pydantic objects on the hot path)."""
    t, v = c.type, c.value
    if t == "n":
        return ("n", v)
    if t == "s":
        return ("s", v) if v != "" else _EMPTY_KEY
    if t == "d":
        if c.serial is not None:
            return ("n", c.serial)
        return ("d", v.isoformat() if isinstance(v, dt.datetime) else str(v))
    if t == "b":
        return ("b", bool(v))
    if t == "e":
        return ("e", v.value if isinstance(v, ExcelError) else str(v))
    return _EMPTY_KEY


def _cv_key(v: CellValue | None) -> tuple[Any, ...]:
    if v is None or isinstance(v, EmptyValue):
        return _EMPTY_KEY
    if isinstance(v, NumberValue):
        return ("n", Decimal(v.value))
    if isinstance(v, TextValue):
        return ("s", v.value) if v.value != "" else _EMPTY_KEY
    if isinstance(v, DateCellValue):
        if v.serial is not None:
            return ("n", Decimal(v.serial))
        return ("d", v.value if "T" in v.value else v.value + "T00:00:00")
    if isinstance(v, ErrorValue):
        return ("e", v.value.value if isinstance(v.value, ExcelError) else str(v.value))
    return ("b", bool(v.value))


def _key_text(c: ReadCell | None) -> str | None:
    """Folded key text of a key cell (N3 match key for text, canonical digits for numbers)."""
    if c is None:
        return None
    t, v = c.type, c.value
    if t == "s" and isinstance(v, str):
        k = match_key(v)
        return k or None
    if t == "n" and isinstance(v, Decimal):
        return _num_text(v)
    if t == "d":
        if c.serial is not None:
            return _num_text(c.serial)
        return str(v)
    if t == "b":
        return "true" if v else "false"
    if t == "e":
        return None
    return None


def _key_value(c: ReadCell | None) -> str | int | None:
    """Key value as written, for ``RowKey``."""
    if c is None:
        return None
    v = c.value
    if c.type == "n" and isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() and abs(v) < 10**15 else _num_text(v)
    if c.type == "d" and isinstance(v, dt.datetime):
        return v.date().isoformat() if v.time() == dt.time(0) else v.isoformat(timespec="seconds")
    if c.type == "s" and isinstance(v, str):
        return v
    if c.type == "b":
        return "TRUE" if v else "FALSE"
    return None


def _is_formula(c: ReadCell | None) -> bool:
    return c is not None and (c.formula is not None or c.array_ref is not None)


# ===========================================================================
# Lookalikes
# ===========================================================================

_LETTER_CATS = {"yeh_variant", "kaf_variant", "heh_variant", "presentation_forms", "tatweel"}
_INVISIBLE_CATS = {"invisible_characters", "whitespace"}


def _char_detail(a: str, b: str) -> str:
    sa, sb = set(a), set(b)
    gone = sorted(sa - sb)
    new = sorted(sb - sa)

    def fmt(chs: list[str]) -> str:
        return " ".join(f"{ch if ch.isprintable() and not ch.isspace() else ''}U+{ord(ch):04X}" for ch in chs)

    parts = []
    if gone:
        parts.append(f"before {fmt(gone[:8])}")
    if new:
        parts.append(f"after {fmt(new[:8])}")
    return "; ".join(parts)


def _text_lookalike(a: str, b: str) -> tuple[LookalikeNote, tuple[str, ...]] | None:
    cats = lookalike_differences(a, b)
    if not cats:
        return None
    cs = set(cats)
    if cs & _LETTER_CATS:
        kind = "arabic_persian_letters"
    elif "digit_set" in cs:
        kind = "mixed_digit_sets"
    elif cs & _INVISIBLE_CATS:
        kind = "invisible_characters"
    else:  # homoglyph (Cyrillic/Greek inside Latin): CHANGES.md "X4 change 3" proposes its own kind
        kind = "arabic_persian_letters"
    detail = f"{', '.join(cats)}: {_char_detail(a, b)}"
    return LookalikeNote(kind=kind, detail=detail[:500]), tuple(cats)


def _digits_as_text(number: Decimal, text: str) -> str | None:
    """Detail when ``text`` is ``number`` written as text (any digit set, separators allowed)."""
    t = "".join(ch for ch in text if ch not in BIDI_CONTROLS and ch not in INVISIBLES).strip()
    if not t or not any(ch.isdigit() for ch in t):
        return None
    amount = parse_amount(t)
    if amount.value is None or amount.unit is not None or amount.multiplier != 1:
        return None
    if Decimal(amount.value) != number:
        return None
    digits = "ascii"
    if t != t.translate(DIGIT_MAP):
        digits = "persian/arabic"
    return f"number {_num_text(number)} against text '{text}' ({digits} digits)"


def _lookalike(a: CellValue | None, b: CellValue | None) -> tuple[LookalikeNote, tuple[str, ...]] | None:
    if isinstance(a, TextValue) and isinstance(b, TextValue):
        return _text_lookalike(a.value, b.value)
    pair = (a, b) if isinstance(a, NumberValue) else (b, a)
    num, txt = pair
    if isinstance(num, NumberValue) and isinstance(txt, TextValue):
        d = _digits_as_text(Decimal(num.value), txt.value)
        if d is not None:
            return LookalikeNote(kind="digits_as_text", detail=d[:500]), ("digits_as_text",)
    return None


# ===========================================================================
# Pending rows (out-of-place rows of a keyed table), spilling to SQLite
# ===========================================================================

Row = tuple[int, dict[int, ReadCell]]


def _enc_value(c: ReadCell) -> Any:
    v = c.value
    if isinstance(v, bool):
        return ["b", v]
    if isinstance(v, Decimal):
        return ["n", str(v)]
    if isinstance(v, dt.datetime):
        return ["d", v.isoformat()]
    if isinstance(v, ExcelError):
        return ["e", v.value]
    if v is None:
        return None
    return ["s", str(v)]


def _dec_value(x: Any) -> Any:
    if x is None:
        return None
    t, v = x
    if t == "b":
        return bool(v)
    if t == "n":
        return Decimal(v)
    if t == "d":
        return dt.datetime.fromisoformat(v)
    if t == "e":
        return ExcelError(v)
    return v


def _enc_row(row: Row) -> str:
    rn, cells = row
    out = []
    for c in cells.values():
        out.append(
            [
                c.ref,
                c.row,
                c.col,
                c.type,
                _enc_value(c),
                c.formula,
                c.formula_r1c1,
                c.number_format,
                c.style_hash,
                c.merged_in,
                c.has_comment,
                c.has_link,
                c.formula_kind,
                c.array_ref,
                None if c.serial is None else str(c.serial),
                c.style_index,
            ]
        )
    return json.dumps([rn, out], ensure_ascii=False)


def _dec_row(text: str, sheet: str) -> Row:
    rn, out = json.loads(text)
    cells: dict[int, ReadCell] = {}
    for x in out:
        c = ReadCell(
            sheet=sheet,
            ref=x[0],
            row=x[1],
            col=x[2],
            type=x[3],
            value=_dec_value(x[4]),
            formula=x[5],
            formula_r1c1=x[6],
            number_format=x[7],
            style_hash=x[8],
            merged_in=x[9],
            has_comment=x[10],
            has_link=x[11],
            formula_kind=x[12],
            array_ref=x[13],
            serial=None if x[14] is None else Decimal(x[14]),
            style_index=x[15],
        )
        cells[c.col] = c
    return rn, cells


class _Pending:
    """Rows waiting for their key to appear on the other side; FIFO per key; spills to SQLite."""

    def __init__(self, ctx: _Ctx, sheet: str) -> None:
        self._ctx = ctx
        self._sheet = sheet
        self._mem: dict[str, deque[tuple[int, Row]]] = {}
        self._n_mem = 0
        self._n_disk = 0
        self._seq = 0
        self._db: sqlite3.Connection | None = None

    def __len__(self) -> int:
        return self._n_mem + self._n_disk

    def __contains__(self, key: str) -> bool:
        if key in self._mem:
            return True
        if self._n_disk and self._db is not None:
            return self._db.execute("SELECT 1 FROM p WHERE k = ? LIMIT 1", (key,)).fetchone() is not None
        return False

    def push(self, key: str, row: Row) -> None:
        if len(self) >= self._ctx.limits.max_pending_rows:
            raise _limit("max_pending_rows", self._ctx.limits.max_pending_rows)
        self._seq += 1
        self._mem.setdefault(key, deque()).append((self._seq, row))
        self._n_mem += 1
        if self._n_mem > self._ctx.limits.memory_rows:
            self._spill()

    def _spill(self) -> None:
        db = self._db
        if db is None:
            db = self._db = sqlite3.connect(self._ctx.spill_path(), isolation_level=None)
            db.execute("PRAGMA journal_mode=OFF")
            db.execute("PRAGMA synchronous=OFF")
            db.execute(
                "CREATE TABLE IF NOT EXISTS p (seq INTEGER PRIMARY KEY, k TEXT NOT NULL, r TEXT NOT NULL)"
            )
            db.execute("CREATE INDEX IF NOT EXISTS pk ON p (k, seq)")
            db.execute("DELETE FROM p")
        rows = [(seq, k, _enc_row(r)) for k, q in self._mem.items() for seq, r in q]
        db.execute("BEGIN")
        db.executemany("INSERT INTO p (seq, k, r) VALUES (?, ?, ?)", rows)
        db.execute("COMMIT")
        self._n_disk += len(rows)
        self._ctx.stats.rows_spilled += len(rows)
        self._mem.clear()
        self._n_mem = 0

    def pop(self, key: str) -> Row | None:
        if self._n_disk and self._db is not None:  # rows on disk are older than every row in memory
            hit = self._db.execute("SELECT seq, r FROM p WHERE k = ? ORDER BY seq LIMIT 1", (key,)).fetchone()
            if hit is not None:
                self._db.execute("DELETE FROM p WHERE seq = ?", (hit[0],))
                self._n_disk -= 1
                return _dec_row(hit[1], self._sheet)
        q = self._mem.get(key)
        if not q:
            return None
        _seq, row = q.popleft()
        if not q:
            del self._mem[key]
        self._n_mem -= 1
        return row

    def drain(self) -> Iterator[Row]:
        """Every waiting row, oldest first; empties the set."""
        if self._n_disk and self._db is not None:
            for (r,) in self._db.execute("SELECT r FROM p ORDER BY seq"):
                yield _dec_row(r, self._sheet)
            self._db.execute("DELETE FROM p")
            self._n_disk = 0
        rows = sorted((seq, row) for q in self._mem.values() for seq, row in q)
        self._mem.clear()
        self._n_mem = 0
        for _seq, row in rows:
            yield row

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None


# ===========================================================================
# Context and row streams
# ===========================================================================


class _RecalcView:
    """Lookup of one workbook's values in a RecalcResult."""

    def __init__(self, res: RecalcResult, key: str) -> None:
        self.res = res
        self.key = key

    @classmethod
    def build(cls, res: RecalcResult | None, path: Path, hint: str | None) -> _RecalcView | None:
        if res is None:
            return None
        if hint is not None:
            return cls(res, hint)
        name = path.name
        books = {k[0] for k in res.values} | {k[0] for k in res.uncomputed}
        if name in books or not books:
            return cls(res, name)
        if len(books) == 1:
            return cls(res, next(iter(books)))
        return cls(res, name)

    def get(self, sheet: str, ref: str) -> Any:
        k: CellKey = (self.key, sheet, ref)
        if k in self.res.uncomputed:
            return _UNKNOWN
        v = self.res.values.get(k)
        return _UNKNOWN if v is None else v


class _Ctx:
    def __init__(self, limits: DiffLimits) -> None:
        self.limits = limits
        self.stats = DiffStats()
        self.changes: list[CellChange] = []
        self._tmp: str | None = None
        self._spills = 0

    def spill_path(self) -> str:
        if self._tmp is None:
            self._tmp = tempfile.mkdtemp(prefix="desk-x4-")
            os.chmod(self._tmp, 0o700)
        self._spills += 1
        return os.path.join(self._tmp, f"pending{self._spills}.sqlite")

    def add(self, ch: CellChange) -> None:
        if len(self.changes) >= self.limits.max_differences:
            raise _limit("max_differences", self.limits.max_differences)
        self.changes.append(ch)

    def close(self) -> None:
        if self._tmp is not None:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None


class _Rows:
    """Rows of one sheet, streamed, with a look-ahead buffer."""

    def __init__(self, ctx: _Ctx, path: Path, sheet: str) -> None:
        self._ctx = ctx
        self.sheet = sheet
        self._it = self._group(
            read_cells(path, [sheet], include_empty=True, ranges=False, limits=ctx.limits.reader)
        )
        self._buf: deque[Row] = deque()
        self._done = False

    def _group(self, cells: Iterator[ReadCell]) -> Iterator[Row]:
        cur = -1
        acc: dict[int, ReadCell] = {}
        st = self._ctx.stats
        mx = self._ctx.limits.max_cells
        for c in cells:
            st.cells_read += 1
            if st.cells_read > mx:
                raise _limit("max_cells", mx)
            if c.row != cur:
                if acc:
                    yield cur, acc
                cur, acc = c.row, {}
            acc[c.col] = c
        if acc:
            yield cur, acc

    def peek(self, n: int) -> list[Row]:
        while len(self._buf) < n and not self._done:
            try:
                self._buf.append(next(self._it))
            except StopIteration:
                self._done = True
        return list(self._buf)[:n]

    def next(self) -> Row | None:
        if self._buf:
            return self._buf.popleft()
        if self._done:
            return None
        try:
            return next(self._it)
        except StopIteration:
            self._done = True
            return None

    def push_back(self, row: Row) -> None:
        self._buf.appendleft(row)

    def __iter__(self) -> Iterator[Row]:
        while (r := self.next()) is not None:
            yield r


# ===========================================================================
# Sheet plan: header rows, key columns, column pairing
# ===========================================================================


@dataclass(slots=True)
class _Plan:
    mode: Literal["keyed", "positional"]
    key_source: Literal["model", "table_object", "inferred", "none"] = "none"
    table: TableModel | None = None
    header_b: int | None = None
    header_a: int | None = None
    key_cols_b: tuple[int, ...] = ()
    key_cols_a: tuple[int, ...] = ()
    key_headers: tuple[str, ...] = ()
    hdr_b: dict[int, str] = field(default_factory=dict)  # col -> header match key
    hdr_a: dict[int, str] = field(default_factory=dict)
    col_ids: dict[str, str] = field(default_factory=dict)  # header match key -> model column id
    key_ids: tuple[str, ...] = ()  # RowKey keys, aligned with key columns
    note: str | None = None


def _header_map(row: dict[int, ReadCell]) -> dict[int, str]:
    out: dict[int, str] = {}
    for col, c in row.items():
        if c.type == "s" and isinstance(c.value, str) and c.formula is None:
            k = match_key(c.value)
            if k:
                out[col] = k
    return out


def _find_header(sample: list[Row], wanted: Sequence[str], hint: int | None, scan: int) -> Row | None:
    want = set(wanted)
    rows = [r for r in sample if r[0] <= (hint or 0) + scan]
    if hint is not None:
        for r in rows:
            if r[0] == hint and want <= set(_header_map(r[1]).values()):
                return r
    for r in rows:
        if want <= set(_header_map(r[1]).values()):
            return r
    return None


def _infer_header(sample: list[Row], scan: int, first_row: int | None = None) -> Row | None:
    """The header row: the row of the first ``scan`` rows with the most plain-text cells (at least two,
    and at least 60% of its non-empty cells), followed by at least one row."""
    if first_row is not None:
        return next((r for r in sample if r[0] == first_row), None)
    best: Row | None = None
    best_n = 1
    top = sample[0][0] if sample else 0
    for i, (rn, cells) in enumerate(sample):
        if rn > top + scan:
            break
        vals = [c for c in cells.values() if c.type != "empty"]
        texts = [c for c in vals if c.type == "s" and c.formula is None and str(c.value).strip()]
        if len(texts) > best_n and len(texts) >= 0.6 * len(vals) and i + 1 < len(sample):
            best, best_n = sample[i], len(texts)
    return best


def _model_header(c: Any) -> str:
    """Header text of a model column (last header row of a multi-row header)."""
    return match_key(str(c.header).split(" / ")[-1])


def _infer_key(sample: list[Row], header: Row, allowed: set[int] | None) -> tuple[int, ...] | None:
    hdr = _header_map(header[1])
    cols = sorted(c for c in hdr if allowed is None or c in allowed)
    data = [r for r in sample if r[0] > header[0]]
    if len(data) < 2:
        return None

    def keys_of(combo: tuple[int, ...]) -> list[tuple[str | None, ...]] | None:
        out = []
        for _rn, cells in data:
            parts = []
            for c in combo:
                cell = cells.get(c)
                if cell is not None and _is_formula(cell):
                    return None
                parts.append(_key_text(cell))
            if all(p is None for p in parts):
                break  # end of the table
            if any(p is None for p in parts):
                return None
            out.append(tuple(parts))
        return out

    for combo in [(c,) for c in cols[:8]] + list(itertools.pairwise(cols[:4])):
        ks = keys_of(combo)
        if ks is None or len(ks) < 2:
            continue
        distinct = len(set(ks))
        # a few duplicates (a typo, a seeded fault) do not disqualify a key in a long table
        if distinct == len(ks) or (len(ks) >= 50 and distinct >= 0.98 * len(ks)):
            return combo
    return None


def _model_table(model: WorkbookModel | None, names: Iterable[str]) -> TableModel | None:
    if model is None:
        return None
    wanted = set(names)
    best: TableModel | None = None
    for t in model.tables:
        if t.sheet not in wanted or not any(k.kind == "primary" for k in t.keys):
            continue
        if best is None or t.row_count > best.row_count:
            best = t
    return best


def _plan(
    ctx: _Ctx,
    rb: _Rows,
    ra: _Rows,
    model: WorkbookModel | None,
    details_b: WorkbookDetails,
    details_a: WorkbookDetails,
    sb: str,
    sa: str,
) -> _Plan:
    lim = ctx.limits
    n = lim.header_scan_rows + lim.key_sample_rows
    samp_b, samp_a = rb.peek(n), ra.peek(n)
    table = _model_table(model, (sb, sa))
    if table is not None:
        cols = {c.id: c for c in table.columns}
        pk = next(k for k in table.keys if k.kind == "primary")
        if all(cid in cols for cid in pk.columns):
            heads = tuple(_model_header(cols[cid]) for cid in pk.columns)
            hb = _find_header(samp_b, heads, table.header_rows[-1], lim.header_scan_rows)
            ha = _find_header(samp_a, heads, table.header_rows[-1], lim.header_scan_rows)
            if hb is not None and ha is not None:
                mb, ma = _header_map(hb[1]), _header_map(ha[1])
                kb = tuple(next(c for c, k in sorted(mb.items()) if k == h) for h in heads)
                ka = tuple(next(c for c, k in sorted(ma.items()) if k == h) for h in heads)
                col_ids = {}
                for c in table.columns:
                    col_ids.setdefault(_model_header(c), c.id)
                return _Plan(
                    mode="keyed",
                    key_source="model",
                    table=table,
                    header_b=hb[0],
                    header_a=ha[0],
                    key_cols_b=kb,
                    key_cols_a=ka,
                    key_headers=heads,
                    hdr_b=mb,
                    hdr_a=ma,
                    col_ids=col_ids,
                    key_ids=tuple(pk.columns),
                )
            note = "model key headers not found; key inferred"
        else:
            note = "model key names unknown columns; key inferred"
    else:
        note = None
    # table object or inferred header
    tobj = next(
        (t for t in details_b.structure.table_objects if t.sheet == sb and t.header_row_count > 0), None
    )
    allowed: set[int] | None = None
    if tobj is not None:
        r1, c1, _r2, c2 = parse_range(tobj.ref)
        hb = _infer_header(samp_b, lim.header_scan_rows, first_row=r1)
        allowed = set(range(c1, c2 + 1))
        source: Literal["table_object", "inferred"] = "table_object"
    else:
        hb = _infer_header(samp_b, lim.header_scan_rows)
        source = "inferred"
    if hb is None:
        return _Plan(mode="positional", note=note or "no header row found")
    mb = _header_map(hb[1])
    kb = _infer_key(samp_b, hb, allowed)
    if kb is None:
        ha = _find_header(samp_a, tuple(mb[c] for c in sorted(mb))[:3], hb[0], lim.header_scan_rows)
        return _Plan(
            mode="positional",
            header_b=hb[0],
            header_a=ha[0] if ha else None,
            hdr_b=mb,
            hdr_a=_header_map(ha[1]) if ha else {},
            note=note or "no unique key column found",
        )
    heads = tuple(mb[c] for c in kb)
    ha = _find_header(samp_a, heads, hb[0], lim.header_scan_rows)
    if ha is None:
        return _Plan(
            mode="positional", header_b=hb[0], hdr_b=mb, note="key headers missing in the after version"
        )
    ma = _header_map(ha[1])
    ka = tuple(next(c for c, k in sorted(ma.items()) if k == h) for h in heads)
    return _Plan(
        mode="keyed",
        key_source=source,
        header_b=hb[0],
        header_a=ha[0],
        key_cols_b=kb,
        key_cols_a=ka,
        key_headers=heads,
        hdr_b=mb,
        hdr_a=ma,
        key_ids=tuple(f"col_{col_letter(c).lower()}" for c in ka),
        note=note,
    )


class _ColMap:
    """Pairs before columns with after columns: by header, then by offset from the nearest pair."""

    def __init__(self, hdr_b: Mapping[int, str], hdr_a: Mapping[int, str]) -> None:
        cnt_b: dict[str, int] = {}
        cnt_a: dict[str, int] = {}
        for k in hdr_b.values():
            cnt_b[k] = cnt_b.get(k, 0) + 1
        for k in hdr_a.values():
            cnt_a[k] = cnt_a.get(k, 0) + 1
        inv_a = {k: c for c, k in hdr_a.items()}
        self.anchors: dict[int, int] = {
            c: inv_a[k] for c, k in hdr_b.items() if cnt_b[k] == 1 and cnt_a.get(k) == 1
        }
        self.inv_anchors = {v: k for k, v in self.anchors.items()}
        self._ab = sorted(self.anchors)
        self._aa = sorted(self.inv_anchors)
        self.hdr_b, self.hdr_a = hdr_b, hdr_a
        self._fwd: dict[int, int | None] = {}
        self._bwd: dict[int, int | None] = {}

    @staticmethod
    def _offset(c: int, keys: list[int], table: Mapping[int, int]) -> int:
        if not keys:
            return c
        import bisect

        i = bisect.bisect_right(keys, c) - 1
        if i >= 0:
            p = keys[i]
            return table[p] + (c - p)
        nxt = keys[0]
        return table[nxt] - (nxt - c)

    def _cand_a(self, cb: int) -> int | None:
        if cb in self.anchors:
            return self.anchors[cb]
        ca = self._offset(cb, self._ab, self.anchors)
        if ca < 1 or ca in self.inv_anchors:
            return None
        return ca

    def _cand_b(self, ca: int) -> int | None:
        if ca in self.inv_anchors:
            return self.inv_anchors[ca]
        cb = self._offset(ca, self._aa, self.inv_anchors)
        if cb < 1 or cb in self.anchors:
            return None
        return cb

    def fwd(self, cb: int) -> int | None:
        if cb not in self._fwd:
            ca = self._cand_a(cb)
            self._fwd[cb] = ca if ca is not None and self._cand_b(ca) == cb else None
        return self._fwd[cb]

    def bwd(self, ca: int) -> int | None:
        if ca not in self._bwd:
            cb = self._cand_b(ca)
            self._bwd[ca] = cb if cb is not None and self._cand_a(cb) == ca else None
        return self._bwd[ca]

    def moved(self) -> int:
        return sum(1 for b, a in self.anchors.items() if a != b)


# ===========================================================================
# Comparing cells and rows
# ===========================================================================


@dataclass(slots=True)
class _SheetState:
    sb: str | None
    sa: str | None
    plan: _Plan
    cmap: _ColMap
    view_b: _RecalcView | None
    view_a: _RecalcView | None
    rows_paired: int = 0
    rows_moved: int = 0
    rows_added: int = 0
    rows_removed: int = 0
    cols_added: set[int] = field(default_factory=set)
    cols_removed: set[int] = field(default_factory=set)


def _value(c: ReadCell | None, view: _RecalcView | None, sheet: str | None) -> tuple[Any, ValueOrigin]:
    """(comparison key or _UNKNOWN, origin)."""
    if c is None:
        return _EMPTY_KEY, "input"
    if not _is_formula(c):
        return _raw_key(c), "input"
    if view is not None and sheet is not None:
        v = view.get(sheet, c.ref)
        if v is _UNKNOWN:
            return _UNKNOWN, "unknown"
        return _cv_key(v), "engine"
    if c.type == "empty":
        return _UNKNOWN, "unknown"
    return _raw_key(c), "cached"


def _cell_value(c: ReadCell | None, origin: ValueOrigin, view: _RecalcView | None, sheet: str | None) -> Any:
    """Contract value of a side (None when not known)."""
    if c is None:
        return EmptyValue(type="empty")
    if origin == "engine" and view is not None and sheet is not None:
        v = view.get(sheet, c.ref)
        return None if v is _UNKNOWN else v
    if origin == "unknown":
        return None
    return to_cell_value(c)


def _same_formula(a: ReadCell | None, b: ReadCell | None) -> bool:
    fa = a.formula if a is not None else None
    fb = b.formula if b is not None else None
    aa = a.array_ref if a is not None else None
    ab = b.array_ref if b is not None else None
    if fa is None and fb is None:
        if aa is None or ab is None:
            return (aa is None) == (ab is None)
        r1, c1, r2, c2 = parse_range(aa)
        s1, d1, s2, d2 = parse_range(ab)
        return (r2 - r1, c2 - c1) == (s2 - s1, d2 - d1)
    if fa is None or fb is None:
        return False
    if fa == fb:
        return True
    ra = a.formula_r1c1 if a is not None else None
    rb = b.formula_r1c1 if b is not None else None
    return ra is not None and ra == rb


def _numeric(k: Any) -> Decimal | None:
    if isinstance(k, tuple) and len(k) == 2 and k[0] == "n":
        try:
            return Decimal(k[1])
        except (InvalidOperation, TypeError):
            return None
    return None


def _styled(c: ReadCell | None) -> bool:
    return c is not None and c.style_index != 0


def _compare_cells(
    ctx: _Ctx,
    st: _SheetState,
    cb: ReadCell | None,
    ca: ReadCell | None,
    row_key: Mapping[str, str | int] | None,
    in_table: bool,
) -> None:
    ctx.stats.cells_compared += 1
    if (
        cb is not None
        and ca is not None
        and cb.type == "empty"
        and ca.type == "empty"
        and not _is_formula(cb)
    ):
        if cb.style_hash != ca.style_hash and not _is_formula(ca):
            _emit(ctx, st, "format_only", cb, ca, None, None, "input", "input", row_key, in_table, fmt=True)
        return
    vb, ob = _value(cb, st.view_b, st.sb)
    va, oa = _value(ca, st.view_a, st.sa)
    formula_changed = not _same_formula(cb, ca)
    value_changed = False
    if vb is _UNKNOWN or va is _UNKNOWN:
        if _is_formula(cb) or _is_formula(ca):
            ctx.stats.values_unknown += 1
    elif vb != va:
        value_changed = True
        nb, na = _numeric(vb), _numeric(va)
        mixed = {ob, oa} == {"cached", "engine"}
        if mixed and nb is not None and na is not None:
            ctx.stats.tolerance_compared += 1
            value_changed = not same_value(
                NumberValue(type="number", value=nb), NumberValue(type="number", value=na)
            )
    if cb is None or ca is None:
        present = cb or ca
        format_changed = (
            present is not None and present.type == "empty" and _styled(present) and not value_changed
        )
    else:
        format_changed = cb.style_hash != ca.style_hash
    if not (value_changed or formula_changed or format_changed):
        return
    if formula_changed or (value_changed and not _is_formula(cb) and not _is_formula(ca)):
        kind: Kind = "direct"
    elif value_changed:
        kind = "ripple"
    else:
        kind = "format_only"
    _emit(
        ctx,
        st,
        kind,
        cb,
        ca,
        value_changed,
        formula_changed,
        ob,
        oa,
        row_key,
        in_table,
        fmt=format_changed,
    )


def _emit(
    ctx: _Ctx,
    st: _SheetState,
    kind: Kind,
    cb: ReadCell | None,
    ca: ReadCell | None,
    value_changed: bool | None,
    formula_changed: bool | None,
    ob: ValueOrigin,
    oa: ValueOrigin,
    row_key: Mapping[str, str | int] | None,
    in_table: bool,
    *,
    fmt: bool = False,
) -> None:
    before = None if kind == "added" else _cell_value(cb, ob, st.view_b, st.sb)
    after = None if kind == "removed" else _cell_value(ca, oa, st.view_a, st.sa)
    look = None
    if value_changed and before is not None and after is not None:
        look = _lookalike(before, after)
    plan = st.plan
    column_id = None
    if in_table and plan.table is not None:
        hk = plan.hdr_a.get(ca.col) if ca is not None else None
        if hk is None and cb is not None:
            hk = plan.hdr_b.get(cb.col)
        column_id = plan.col_ids.get(hk) if hk else None
    where = ca if kind != "removed" and ca is not None else cb
    assert where is not None
    sheet = st.sa if kind != "removed" else st.sb
    ctx.add(
        CellChange(
            kind=kind,
            sheet=sheet or where.sheet,
            ref=where.ref,
            before_sheet=st.sb if cb is not None else None,
            before_ref=cb.ref if cb is not None else None,
            before=before,
            after=after,
            formula_before=cb.formula if cb is not None else None,
            formula_after=ca.formula if ca is not None else None,
            value_changed=bool(value_changed) if value_changed is not None else kind in ("added", "removed"),
            formula_changed=bool(formula_changed),
            format_changed=fmt,
            style_before=cb.style_hash if cb is not None else None,
            style_after=ca.style_hash if ca is not None else None,
            origin_before=ob if cb is not None else "input",
            origin_after=oa if ca is not None else "input",
            lookalike=look[0] if look else None,
            lookalike_categories=look[1] if look else (),
            table_id=plan.table.id if in_table and plan.table is not None else None,
            column_id=column_id,
            row_key=row_key,
        )
    )


def _row_key_map(st: _SheetState, row: Row | None, cols: tuple[int, ...]) -> dict[str, str | int] | None:
    if row is None or not cols:
        return None
    out: dict[str, str | int] = {}
    for kid, c in zip(st.plan.key_ids, cols, strict=False):
        v = _key_value(row[1].get(c))
        if v is not None:
            out[kid] = v
    return out or None


def _one_side(ctx: _Ctx, st: _SheetState, row: Row, side: Literal["b", "a"], rk: Any, in_table: bool) -> None:
    """Every cell of a row that exists on one side only."""
    kind: Kind = "removed" if side == "b" else "added"
    view = st.view_b if side == "b" else st.view_a
    sheet = st.sb if side == "b" else st.sa
    for c in row[1].values():
        if c.type == "empty" and not _is_formula(c):
            continue
        _v, origin = _value(c, view, sheet)
        if side == "b":
            _emit(ctx, st, kind, c, None, True, False, origin, "input", rk, in_table)
        else:
            _emit(ctx, st, kind, None, c, True, False, "input", origin, rk, in_table)


def _compare_rows(ctx: _Ctx, st: _SheetState, rb: Row | None, ra: Row | None, in_table: bool = False) -> None:
    if rb is None and ra is None:
        return
    keyed = in_table and st.plan.mode == "keyed"
    if ra is None:
        assert rb is not None
        st.rows_removed += 1
        _one_side(ctx, st, rb, "b", _row_key_map(st, rb, st.plan.key_cols_b) if keyed else None, in_table)
        return
    if rb is None:
        st.rows_added += 1
        _one_side(ctx, st, ra, "a", _row_key_map(st, ra, st.plan.key_cols_a) if keyed else None, in_table)
        return
    st.rows_paired += 1
    rk = _row_key_map(st, ra, st.plan.key_cols_a) if keyed else None
    cm = st.cmap
    cells_a = ra[1]
    seen_a: set[int] = set()
    for col_b, cb in rb[1].items():
        col_a = cm.fwd(col_b)
        if col_a is None:
            st.cols_removed.add(col_b)
            if cb.type != "empty" or _is_formula(cb):
                _v, ob = _value(cb, st.view_b, st.sb)
                _emit(ctx, st, "removed", cb, None, True, False, ob, "input", rk, in_table)
            continue
        seen_a.add(col_a)
        _compare_cells(ctx, st, cb, cells_a.get(col_a), rk, in_table)
    for col_a, ca in cells_a.items():
        if col_a in seen_a:
            continue
        col_b = cm.bwd(col_a)
        if col_b is None:
            st.cols_added.add(col_a)
            if ca.type != "empty" or _is_formula(ca):
                _v, oa = _value(ca, st.view_a, st.sa)
                _emit(ctx, st, "added", None, ca, True, False, "input", oa, rk, in_table)
            continue
        _compare_cells(ctx, st, None, ca, rk, in_table)


def _merge_offset(
    it_b: Iterable[Row], base_b: int, it_a: Iterable[Row], base_a: int
) -> Iterator[tuple[Row | None, Row | None]]:
    """Pair rows whose offsets from their bases are equal (sorted merge, streaming)."""
    ib, ia = iter(it_b), iter(it_a)
    rb, ra = next(ib, None), next(ia, None)
    while rb is not None or ra is not None:
        if ra is None or (rb is not None and rb[0] - base_b < ra[0] - base_a):
            yield rb, None
            rb = next(ib, None)
        elif rb is None or ra[0] - base_a < rb[0] - base_b:
            yield None, ra
            ra = next(ia, None)
        else:
            yield rb, ra
            rb, ra = next(ib, None), next(ia, None)


def _take_while(rows: _Rows, pred: Any) -> Iterator[Row]:
    while (r := rows.next()) is not None:
        if not pred(r):
            rows.push_back(r)
            return
        yield r


def _row_key(row: Row, cols: tuple[int, ...]) -> str | None:
    parts = [_key_text(row[1].get(c)) for c in cols]
    if all(p is None for p in parts):
        return None
    return "\x1f".join(p or "" for p in parts)


def _align_head(
    st: _SheetState, head_b: list[Row], head_a: list[Row], hb: int, ha: int
) -> Iterator[tuple[Row | None, Row | None]]:
    """Pair the header rows, and the rows above them by content (difflib over row signatures);
    unmatched stretches pair in order, the surplus is added or removed."""
    top_b = [r for r in head_b if r[0] < hb]
    top_a = [r for r in head_a if r[0] < ha]
    cm = st.cmap

    def sig_b(r: Row) -> tuple[Any, ...]:
        return tuple(sorted((cm.fwd(c) or -c, _raw_key(x), x.formula) for c, x in r[1].items()))

    def sig_a(r: Row) -> tuple[Any, ...]:
        return tuple(sorted((c, _raw_key(x), x.formula) for c, x in r[1].items()))

    sm = difflib.SequenceMatcher(a=[sig_b(r) for r in top_b], b=[sig_a(r) for r in top_a], autojunk=False)
    for _op, i1, i2, j1, j2 in sm.get_opcodes():
        xs, ys = top_b[i1:i2], top_a[j1:j2]
        for k in range(max(len(xs), len(ys))):
            yield (xs[k] if k < len(xs) else None), (ys[k] if k < len(ys) else None)
    yield next((r for r in head_b if r[0] == hb), None), next((r for r in head_a if r[0] == ha), None)


def _diff_keyed(ctx: _Ctx, st: _SheetState, rows_b: _Rows, rows_a: _Rows) -> None:
    plan = st.plan
    hb, ha = plan.header_b or 0, plan.header_a or 0
    # head: the header rows pair; the (few) rows above them are aligned by content
    head_b = list(_take_while(rows_b, lambda r: r[0] <= hb))
    head_a = list(_take_while(rows_a, lambda r: r[0] <= ha))
    for x, y in _align_head(st, head_b, head_a, hb, ha):
        _compare_rows(ctx, st, x, y)
    # body: by key, lockstep with pending sets
    pend_b, pend_a = _Pending(ctx, st.sb or ""), _Pending(ctx, st.sa or "")
    last_b, last_a = hb, ha
    done_b = done_a = False
    index_b = index_a = 0

    def body_next(rows: _Rows, cols: tuple[int, ...]) -> tuple[Row, str] | None:
        r = rows.next()
        if r is None:
            return None
        k = _row_key(r, cols)
        if k is None:
            rows.push_back(r)
            return None
        return r, k

    def pair(x: Row, y: Row, moved: bool) -> None:
        if moved:
            st.rows_moved += 1
        _compare_rows(ctx, st, x, y, in_table=True)

    try:
        while not (done_b and done_a):
            nb = None if done_b else body_next(rows_b, plan.key_cols_b)
            na = None if done_a else body_next(rows_a, plan.key_cols_a)
            if nb is None:
                done_b = True
            if na is None:
                done_a = True
            if nb is not None:
                last_b = nb[0][0]
                index_b += 1
            if na is not None:
                last_a = na[0][0]
                index_a += 1
            # same key on both sides and no older row with that key waiting (duplicates pair oldest first)
            if (
                nb is not None
                and na is not None
                and nb[1] == na[1]
                and nb[1] not in pend_b
                and na[1] not in pend_a
            ):
                pair(nb[0], na[0], index_b != index_a)
                continue
            if na is not None:
                m = pend_b.pop(na[1])
                if m is not None:
                    pair(m, na[0], True)
                else:
                    pend_a.push(na[1], na[0])
            if nb is not None:
                m = pend_a.pop(nb[1])
                if m is not None:
                    pair(nb[0], m, True)
                else:
                    pend_b.push(nb[1], nb[0])
        for r in pend_b.drain():
            _compare_rows(ctx, st, r, None, in_table=True)
        for r in pend_a.drain():
            _compare_rows(ctx, st, None, r, in_table=True)
    finally:
        pend_b.close()
        pend_a.close()
    # tail: rows below the table, by offset from the table's last row
    for x, y in _merge_offset(rows_b, last_b, rows_a, last_a):
        _compare_rows(ctx, st, x, y)


def _diff_positional(ctx: _Ctx, st: _SheetState, rows_b: _Rows, rows_a: _Rows) -> None:
    hb, ha = st.plan.header_b, st.plan.header_a
    off_b, off_a = (hb, ha) if hb is not None and ha is not None else (0, 0)
    for x, y in _merge_offset(rows_b, off_b, rows_a, off_a):
        _compare_rows(ctx, st, x, y)


# ===========================================================================
# Sheets and parts
# ===========================================================================


def _worksheets(details: WorkbookDetails) -> list[str]:
    return [s.info.name for s in details.sheets if s.kind == "worksheet"]


def _sheet_content_hash(ctx: _Ctx, path: Path, sheet: str) -> str:
    h = hashlib.sha256()
    for c in read_cells(path, [sheet], r1c1=False, ranges=False, limits=ctx.limits.reader):
        ctx.stats.cells_read += 1
        if ctx.stats.cells_read > ctx.limits.max_cells:
            raise _limit("max_cells", ctx.limits.max_cells)
        h.update(f"{c.ref}\x1f{_raw_key(c)!r}\x1f{c.formula}\x1e".encode())
    return h.hexdigest()


def _pair_sheets(
    ctx: _Ctx, before: Path, after: Path, names_b: list[str], names_a: list[str]
) -> tuple[list[tuple[str | None, str | None]], list[StructureChange]]:
    set_a = set(names_a)
    paired: dict[str, str] = {n: n for n in names_b if n in set_a}
    un_b = [n for n in names_b if n not in paired]
    un_a = [n for n in names_a if n not in paired.values()]
    changes: list[StructureChange] = []
    if un_b and un_a:
        hb = {n: _sheet_content_hash(ctx, before, n) for n in un_b}
        ha = {n: _sheet_content_hash(ctx, after, n) for n in un_a}
        for nb in list(un_b):
            match = next((na for na in un_a if ha[na] == hb[nb]), None)
            if match is not None:
                paired[nb] = match
                un_b.remove(nb)
                un_a.remove(match)
        for nb, na in zip(sorted(un_b, key=names_b.index), sorted(un_a, key=names_a.index), strict=False):
            if names_b.index(nb) == names_a.index(na):
                paired[nb] = na
        un_b = [n for n in un_b if n not in paired]
        un_a = [n for n in un_a if n not in paired.values()]
    for nb, na in paired.items():
        if nb != na:
            changes.append(StructureChange("sheet_renamed", na, nb, na))
    for n in un_b:
        changes.append(StructureChange("sheet_removed", n, n, None))
    for n in un_a:
        changes.append(StructureChange("sheet_added", n, None, n))
    inv = {v: k for k, v in paired.items()}
    order: list[tuple[str | None, str | None]] = [(inv.get(n), n) for n in names_a]
    order += [(n, None) for n in un_b]
    return order, changes


def _part_hashes(path: Path, limits: ReaderLimits | None) -> dict[str, str]:
    out: dict[str, str] = {}
    with open_package(path, limits) as pkg:
        for name in pkg.names():
            h = hashlib.sha256()
            for chunk in pkg.iter_bytes(name):
                h.update(chunk)
            out[name] = h.hexdigest()
    return out


def _structure_changes(
    db: WorkbookDetails,
    da: WorkbookDetails,
    pb: Mapping[str, str],
    pa: Mapping[str, str],
    renames: Mapping[str, str],
) -> list[StructureChange]:
    out: list[StructureChange] = []
    sb, sa = db.structure, da.structure
    # macros
    if db.vba_part is None and da.vba_part is not None:
        out.append(StructureChange("macros_added", da.vba_part, None, pa.get(da.vba_part)))
    elif db.vba_part is not None and da.vba_part is None:
        out.append(StructureChange("macros_removed", db.vba_part, pb.get(db.vba_part), None))
    elif db.vba_part is not None and da.vba_part is not None and pb.get(db.vba_part) != pa.get(da.vba_part):
        out.append(StructureChange("macros_changed", da.vba_part, pb.get(db.vba_part), pa.get(da.vba_part)))
    if db.macro_sheets != da.macro_sheets:
        out.append(
            StructureChange("macro_sheets_changed", "workbook", str(db.macro_sheets), str(da.macro_sheets))
        )
    # external links
    lb = {x.index: x for x in db.external_links}
    la = {x.index: x for x in da.external_links}
    for i in sorted(set(lb) | set(la)):
        x, y = lb.get(i), la.get(i)
        tgt = f"[{i}]"
        if x is None and y is not None:
            out.append(StructureChange("external_link_added", tgt, None, y.target))
        elif y is None and x is not None:
            out.append(StructureChange("external_link_removed", tgt, x.target, None))
        elif x is not None and y is not None:
            if x.target != y.target or x.kind != y.kind:
                out.append(StructureChange("external_link_target_changed", tgt, x.target, y.target))
            if x.sheet_names != y.sheet_names:
                out.append(
                    StructureChange(
                        "external_link_sheets_changed", tgt, ",".join(x.sheet_names), ",".join(y.sheet_names)
                    )
                )
            if pb.get(x.part) != pa.get(y.part) and x.target == y.target:
                out.append(StructureChange("external_link_cache_changed", tgt, x.part, y.part))
    # defined names
    nb = {(n.name.upper(), renames.get(n.scope_sheet or "", n.scope_sheet)): n for n in sb.defined_names}
    na = {(n.name.upper(), n.scope_sheet): n for n in sa.defined_names}
    for k in sorted(set(nb) | set(na), key=lambda k: (k[0], k[1] or "")):
        x2, y2 = nb.get(k), na.get(k)
        label = k[0] if k[1] is None else f"{k[1]}!{k[0]}"
        if x2 is None and y2 is not None:
            out.append(StructureChange("defined_name_added", label, None, y2.refers_to))
        elif y2 is None and x2 is not None:
            out.append(StructureChange("defined_name_removed", label, x2.refers_to, None))
        elif x2 is not None and y2 is not None and (x2.refers_to != y2.refers_to or x2.hidden != y2.hidden):
            out.append(StructureChange("defined_name_changed", label, x2.refers_to, y2.refers_to))
    # styles
    sty_b = [p for p in pb if p.endswith("styles.xml")]
    sty_a = [p for p in pa if p.endswith("styles.xml")]
    if [pb[p] for p in sty_b] != [pa[p] for p in sty_a]:
        out.append(StructureChange("styles_changed", (sty_a or sty_b or ["styles"])[0]))
    # sheets: visibility, direction, protection
    ib = {s.name: s for s in sb.sheets}
    ia = {s.name: s for s in sa.sheets}
    for name_b, s in ib.items():
        t = ia.get(renames.get(name_b, name_b))
        if t is None:
            continue
        if s.state != t.state:
            out.append(StructureChange("sheet_visibility_changed", t.name, s.state, t.state))
        if s.rtl != t.rtl:
            out.append(
                StructureChange(
                    "sheet_direction_changed", t.name, "rtl" if s.rtl else "ltr", "rtl" if t.rtl else "ltr"
                )
            )
        if s.protected != t.protected:
            out.append(
                StructureChange("sheet_protection_changed", t.name, str(s.protected), str(t.protected))
            )
    if sb.protection.workbook_structure != sa.protection.workbook_structure:
        out.append(
            StructureChange(
                "workbook_protection_changed",
                "workbook",
                str(sb.protection.workbook_structure),
                str(sa.protection.workbook_structure),
            )
        )
    # table objects
    tb = {t.name: t for t in sb.table_objects}
    ta = {t.name: t for t in sa.table_objects}
    for name in sorted(set(tb) | set(ta)):
        x3, y3 = tb.get(name), ta.get(name)
        if x3 is None and y3 is not None:
            out.append(StructureChange("table_added", name, None, f"{y3.sheet}!{y3.ref}"))
        elif y3 is None and x3 is not None:
            out.append(StructureChange("table_removed", name, f"{x3.sheet}!{x3.ref}", None))
        elif x3 is not None and y3 is not None:
            if x3.ref != y3.ref or renames.get(x3.sheet, x3.sheet) != y3.sheet:
                out.append(
                    StructureChange(
                        "table_range_changed", name, f"{x3.sheet}!{x3.ref}", f"{y3.sheet}!{y3.ref}"
                    )
                )
            if x3.columns != y3.columns:
                out.append(
                    StructureChange("table_columns_changed", name, ",".join(x3.columns), ",".join(y3.columns))
                )
            if dict(x3.calculated_columns) != dict(y3.calculated_columns):
                out.append(StructureChange("table_formulas_changed", name))
    # validations and conditional formats
    for kind, xs, ys in (
        (
            "data_validation",
            {
                (renames.get(v.sheet, v.sheet), v.sqref, v.type, v.formula1, v.formula2)
                for v in sb.data_validations
            },
            {(v.sheet, v.sqref, v.type, v.formula1, v.formula2) for v in sa.data_validations},
        ),
        (
            "conditional_format",
            {
                (renames.get(v.sheet, v.sheet), v.sqref, v.type, str(v.extended))
                for v in sb.conditional_formats
            },
            {(v.sheet, v.sqref, v.type, str(v.extended)) for v in sa.conditional_formats},
        ),
    ):
        for item in sorted(xs - ys, key=str):
            out.append(
                StructureChange(
                    f"{kind}_removed", f"{item[0]}!{item[1]}", "|".join(str(p) for p in item[2:]), None
                )
            )
        for item in sorted(ys - xs, key=str):
            out.append(
                StructureChange(
                    f"{kind}_added", f"{item[0]}!{item[1]}", None, "|".join(str(p) for p in item[2:])
                )
            )
    return out


# ===========================================================================
# Ripple explanation through the dependency graph
# ===========================================================================


def _explain(ctx: _Ctx, graph: Any, file_id: str) -> None:
    seeds = [
        (file_id, c.sheet, c.ref)
        for c in ctx.changes
        if c.kind in ("direct", "added") and (c.value_changed or c.formula_changed)
    ]
    if not seeds or not any(c.kind == "ripple" for c in ctx.changes):
        return
    if len(seeds) > ctx.limits.max_graph_seeds:
        raise _limit("max_graph_seeds", ctx.limits.max_graph_seeds)
    regions = graph.dependents_of(seeds, transitive=True)
    cover: dict[str, list[tuple[int, int, int, int]]] = {}
    for r in regions:
        if r.file_id == file_id:
            cover.setdefault(r.sheet, []).append(parse_range(r.range))
    out = []
    for c in ctx.changes:
        if c.kind == "ripple":
            row, col = _rc(c.ref)
            hit = any(r1 <= row <= r2 and c1 <= col <= c2 for r1, c1, r2, c2 in cover.get(c.sheet, ()))
            c = _replace(c, explained=hit)
        out.append(c)
    ctx.changes = out


def _rc(ref: str) -> tuple[int, int]:
    r1, c1, _r2, _c2 = parse_range(ref)
    return r1, c1


def _replace(c: CellChange, **kw: Any) -> CellChange:
    import dataclasses

    return dataclasses.replace(c, **kw)


# ===========================================================================
# Entry points
# ===========================================================================


def _to_contract(c: CellChange, file_id: str | None) -> CellDiff:
    return CellDiff(
        address=CellAddress(file_id=file_id, sheet=c.sheet, cell=c.ref),
        kind=c.kind,
        before=c.before,
        after=c.after,
        table_id=c.table_id,
        column_id=c.column_id,
        row_key=dict(c.row_key) if c.row_key else None,
        lookalike=c.lookalike,
    )


def diff(
    before: Path | str,
    after: Path | str,
    recalc_before: RecalcResult | None = None,
    recalc_after: RecalcResult | None = None,
    model: WorkbookModel | None = None,
    *,
    file_id: str | None = None,
    graph: Any = None,
    graph_file_id: str | None = None,
    recalc_key_before: str | None = None,
    recalc_key_after: str | None = None,
    limits: DiffLimits | None = None,
) -> CellDiffResult:
    """Cell diff of two versions of one workbook. See the module docstring for the semantics.

    ``file_id`` is set on every contract ``CellAddress``. ``recalc_key_*`` name the workbook key of the
    engine values (default: the file name, or the only workbook in the result). ``graph`` is a W3
    graph of the after version (``graph_file_id`` its key for this workbook, default ``file_id``).
    """
    lim = limits or DEFAULT_LIMITS
    before, after = Path(before), Path(after)
    ctx = _Ctx(lim)
    try:
        db = read_details(before, limits=lim.reader)
        da = read_details(after, limits=lim.reader)
        names_b, names_a = _worksheets(db), _worksheets(da)
        if max(len(names_b), len(names_a)) > lim.max_sheets:
            raise _limit("max_sheets", lim.max_sheets)
        pairs, sheet_changes = _pair_sheets(ctx, before, after, names_b, names_a)
        renames = {b: a for b, a in pairs if b is not None and a is not None}
        view_b = _RecalcView.build(recalc_before, before, recalc_key_before)
        view_a = _RecalcView.build(recalc_after, after, recalc_key_after)
        alignments: list[SheetAlignment] = []
        for sb, sa in pairs:
            ctx.stats.sheets += 1
            alignments.append(_diff_sheet(ctx, before, after, sb, sa, db, da, model, view_b, view_a))
        if graph is not None and (graph_file_id or file_id):
            _explain(ctx, graph, graph_file_id or file_id or "")
        pb = _part_hashes(before, lim.reader)
        pa = _part_hashes(after, lim.reader)
        parts = tuple(sorted(n for n in set(pb) | set(pa) if pb.get(n) != pa.get(n)))
        structure = sheet_changes + _structure_changes(db, da, pb, pa, renames)
        for n in parts:
            if n not in pb:
                structure.append(StructureChange("part_added", n, None, pa[n]))
            elif n not in pa:
                structure.append(StructureChange("part_removed", n, pb[n], None))
        order = {name: i for i, name in enumerate(names_a)}
        order_b = {name: len(order) + i for i, name in enumerate(names_b)}

        def sort_key(c: CellChange) -> tuple[int, int, int, int]:
            r, col = _rc(c.ref)
            idx = order_b.get(c.sheet, 0) if c.kind == "removed" else order.get(c.sheet, 0)
            return idx, r, col, 1 if c.kind == "removed" else 0

        changes = sorted(ctx.changes, key=sort_key)
        by_kind: dict[str, list[CellDiff]] = {
            k: [] for k in ("direct", "ripple", "format_only", "added", "removed")
        }
        looks: list[CellDiff] = []
        for c in changes:
            cd = _to_contract(c, file_id)
            by_kind[c.kind].append(cd)
            if c.lookalike is not None:
                looks.append(cd)
        return CellDiffResult(
            direct=tuple(by_kind["direct"]),
            ripple=tuple(by_kind["ripple"]),
            format_only=tuple(by_kind["format_only"]),
            added=tuple(by_kind["added"]),
            removed=tuple(by_kind["removed"]),
            parts_changed=parts,
            lookalikes=tuple(looks),
            changes=tuple(changes),
            structure=tuple(structure),
            alignments=tuple(alignments),
            stats=ctx.stats,
        )
    finally:
        ctx.close()


def _diff_sheet(
    ctx: _Ctx,
    before: Path,
    after: Path,
    sb: str | None,
    sa: str | None,
    db: WorkbookDetails,
    da: WorkbookDetails,
    model: WorkbookModel | None,
    view_b: _RecalcView | None,
    view_a: _RecalcView | None,
) -> SheetAlignment:
    if sb is None or sa is None:
        side: Literal["b", "a"] = "b" if sa is None else "a"
        name = sb if sa is None else sa
        assert name is not None
        st = _SheetState(sb, sa, _Plan(mode="positional"), _ColMap({}, {}), view_b, view_a)
        rows = _Rows(ctx, before if side == "b" else after, name)
        n = 0
        for r in rows:
            n += 1
            _one_side(ctx, st, r, side, None, False)
        return SheetAlignment(
            sheet=name,
            before_sheet=sb,
            mode="removed" if side == "b" else "added",
            rows_added=n if side == "a" else 0,
            rows_removed=n if side == "b" else 0,
        )
    rows_b, rows_a = _Rows(ctx, before, sb), _Rows(ctx, after, sa)
    plan = _plan(ctx, rows_b, rows_a, model, db, da, sb, sa)
    cmap = _ColMap(plan.hdr_b, plan.hdr_a) if plan.hdr_b and plan.hdr_a else _ColMap({}, {})
    st = _SheetState(sb, sa, plan, cmap, view_b, view_a)
    if plan.mode == "keyed":
        _diff_keyed(ctx, st, rows_b, rows_a)
    else:
        _diff_positional(ctx, st, rows_b, rows_a)
    return SheetAlignment(
        sheet=sa,
        before_sheet=sb,
        mode=plan.mode,
        key_source=plan.key_source,
        table_id=plan.table.id if plan.table is not None else None,
        key_headers=plan.key_headers,
        header_row_before=plan.header_b,
        header_row_after=plan.header_a,
        rows_paired=st.rows_paired,
        rows_moved=st.rows_moved,
        rows_added=st.rows_added,
        rows_removed=st.rows_removed,
        columns_added=tuple(col_letter(c) for c in sorted(st.cols_added)),
        columns_removed=tuple(col_letter(c) for c in sorted(st.cols_removed)),
        columns_moved=cmap.moved(),
        note=plan.note,
    )


class CellDiffer:
    """:class:`desk.interfaces.Differ` over :func:`diff`."""

    def __init__(self, limits: DiffLimits | None = None, *, file_id: str | None = None) -> None:
        self.limits = limits or DEFAULT_LIMITS
        self.file_id = file_id

    def diff(
        self,
        before: Path,
        after: Path,
        recalc_before: RecalcResult | None = None,
        recalc_after: RecalcResult | None = None,
        model: WorkbookModel | None = None,
    ) -> CellDiffResult:
        return diff(
            before, after, recalc_before, recalc_after, model, file_id=self.file_id, limits=self.limits
        )
