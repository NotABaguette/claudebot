"""X1: streaming, memory-bounded reader over the OOXML (SpreadsheetML) package.

One extractor for the checks, the workbook model and the screens. It reads; nothing here can write
or save a workbook (zip files are opened read-only, no part is ever re-serialised).

How it reads
------------
- The package is opened with :mod:`zipfile` and checked at the door: size, number of parts, duplicate
  or unsafe part names, encryption, declared and actual decompressed sizes and compression ratio
  (zip bombs), and the prolog of every XML part (any ``<!DOCTYPE``/``<!ENTITY`` is refused, so
  entity-expansion bombs and external entities never reach a parser).
- Worksheets, shared strings and external-link caches are streamed with ``lxml.etree.iterparse``
  (entities not resolved, no network, no DTD loading, ``huge_tree`` off); rows are cleared as soon
  as they are consumed, so memory does not grow with the number of rows.
- Every other part (workbook, relationships, styles, tables, comments, drawings) is small and is
  parsed whole with ``defusedxml`` (``forbid_dtd=True``) under a size cap.
- Values come from the cached ``<v>`` text of the sheet part, as exact :class:`~decimal.Decimal`
  numbers (python-calamine returns floats, which cannot carry the stored digits exactly). The same
  values are cross-checked against python-calamine by :func:`calamine_values` in the test suite.
- Formulas are returned as stored (``_xlfn.`` prefixes kept) with a leading ``=``. Shared formulas
  are expanded to the per-cell text by shifting relative references with openpyxl's formula
  tokenizer; references into external workbooks (``[1]Sheet!A2``) are shifted like any other
  reference (LibreOffice gets these wrong, which is why the fixtures avoid writing them shared).
  ``formula_r1c1`` gives the same formula in R1C1 notation relative to the cell.

Supported: number, shared string (incl. rich text and ``_xHHHH_`` escapes), inline string, boolean,
error, ISO date (``t="d"``), formula string results; dates detected from the number format (1900
and 1904 systems, the 1900 leap-year bug); shared, array (incl. dynamic arrays) and data-table
formulas; table objects; defined names with scopes; data validations (main and x14); conditional
formats (main and x14, presence and type); merged cells; sheet views (RTL, frozen panes);
hyperlinks; comments presence; charts, images, pivots (counts); external links (targets, sheet
names, cached values); macros (VBA project, macro sheets); workbook and sheet protection; strict
OOXML namespaces.

Not supported (stated, never guessed): encrypted or legacy ``.xls``/``.xlsb`` files (refused with a
typed error); references written as ``Sheet1!A1:Sheet1!B2`` (one sheet prefix per area is
assumed; Excel never writes the other form); OLE/DDE link details beyond the service and topic;
threaded-comment text (presence counts the legacy comment part, which Excel always writes too).
"""

from __future__ import annotations

import bisect
import contextlib
import datetime as dt
import hashlib
import posixpath
import re
import zipfile
import zlib
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote

import defusedxml.ElementTree as DET
from defusedxml import DefusedXmlException
from lxml import etree
from openpyxl.formula.tokenizer import Token, Tokenizer
from openpyxl.styles.numbers import BUILTIN_FORMATS

from desk.interfaces import (
    CellRecord,
    CellType,
    ConditionalFormat,
    DataValidation,
    DeskError,
    Protection,
    RawValue,
    SheetInfo,
    TableObject,
    WorkbookStructure,
)
from desk.types import (
    BoolValue,
    CellValue,
    DateCellValue,
    DefinedName,
    EmptyValue,
    ErrorValue,
    ExcelError,
    ExternalWorkbook,
    FileVersionRef,
    Fingerprint,
    InspectCell,
    InspectResult,
    NumberValue,
    Reason,
    ReasonCode,
    TextValue,
)

KiB = 1024
MiB = 1024 * KiB
GiB = 1024 * MiB

MAX_ROW = 1_048_576
MAX_COL = 16_384
MAX_FORMULA_CHARS = 8192  # Excel's own limit on the text of one formula

# ===========================================================================
# Errors and limits
# ===========================================================================


class WorkbookUnreadable(DeskError):
    """The file is not a readable OOXML workbook (not a zip, encrypted, malformed XML, missing part)."""


class UnsafeWorkbook(WorkbookUnreadable):
    """The file was refused for safety: XML DTD or entities, zip bomb, size or count limits."""


class SheetNotFound(DeskError):
    """The workbook has no worksheet of that name."""


def _unreadable(message: str, **params: Any) -> WorkbookUnreadable:
    return WorkbookUnreadable(Reason(code=ReasonCode.unsupported_media_type, message=message, params=params))


def _unsafe(
    message: str, code: ReasonCode = ReasonCode.unsupported_media_type, **params: Any
) -> UnsafeWorkbook:
    # A dedicated ``unsafe_file`` reason code is proposed in office/contracts/CHANGES.md.
    return UnsafeWorkbook(Reason(code=code, message=message, params={"unsafe": True, **params}))


def _missing_sheet(name: str) -> SheetNotFound:
    return SheetNotFound(
        Reason(code=ReasonCode.missing_sheet, message=f"no worksheet named {name!r}", params={"sheet": name})
    )


@dataclass(frozen=True, slots=True)
class ReaderLimits:
    """Safety limits. Defaults admit any workbook Excel itself can produce in practice."""

    max_file_bytes: int = 512 * MiB  # compressed file size
    max_parts: int = 10_000
    max_part_bytes: int = 2 * GiB  # decompressed size of one part, enforced while streaming
    max_total_bytes: int = 8 * GiB  # sum of declared decompressed sizes
    max_ratio: int = 300  # decompressed / compressed, for parts larger than ratio_floor_bytes
    ratio_floor_bytes: int = 16 * MiB
    max_small_part_bytes: int = 64 * MiB  # parts parsed whole (workbook, rels, styles, tables, ...)
    max_shared_strings: int = 5_000_000
    max_prolog_bytes: int = 64 * KiB
    # per sheet:
    max_merges: int = 1_000_000
    max_hyperlinks: int = 1_000_000
    max_array_formulas: int = 1_000_000
    max_range_index_work: int = 50_000_000  # range entries touched while sweeping merges/links/arrays
    max_formula_chars_per_sheet: int = 512 * MiB  # formula text emitted (A1 plus R1C1), in chars


DEFAULT_LIMITS = ReaderLimits()

# ===========================================================================
# Record types (internal value types; wire shapes are in desk.types)
# ===========================================================================

FormulaKind = Literal["normal", "shared", "array", "data_table", "shared_unparsed"]


@dataclass(frozen=True, slots=True)
class ReadCell(CellRecord):
    """A :class:`~desk.interfaces.CellRecord` with the extra facts the reader knows.

    ``array_ref`` is set on every cell inside an array formula's range (the anchor carries the
    formula). ``serial`` is the stored serial number of a date-typed cell. ``formula_kind`` is
    ``shared_unparsed`` when a shared formula could not be tokenised (its text is then ``None``).
    """

    formula_kind: FormulaKind | None = None
    array_ref: str | None = None
    serial: Decimal | None = None
    style_index: int = 0


@dataclass(frozen=True, slots=True)
class SheetDetails:
    """Everything :func:`read_details` learns about one sheet."""

    info: SheetInfo
    kind: Literal["worksheet", "chartsheet", "dialogsheet", "macrosheet"]
    cells: int
    formulas: int
    errors: int
    shared_formula_groups: int
    array_formulas: int
    merges: tuple[str, ...]
    data_validations: tuple[DataValidation, ...]
    conditional_formats: tuple[ConditionalFormat, ...]
    hyperlinks: tuple[str, ...]
    comments: tuple[str, ...]
    tables: tuple[str, ...]
    charts: int
    images: int
    pivots: int
    frozen_pane: str | None  # top-left cell of the scrolling pane when panes are frozen
    computed_range: str | None  # bounding box of the non-empty cells


@dataclass(frozen=True, slots=True)
class ExternalLinkDetails:
    """One external link part."""

    index: int  # position in workbook externalReferences, the n of [n] in formulas
    part: str
    kind: Literal["externalBook", "ddeLink", "oleLink", "unknown"]
    target: str  # verbatim and untrusted; display only
    sheet_names: tuple[str, ...]
    cached_cells: int
    defined_names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WorkbookDetails:
    """The contract structure plus the facts the fingerprint and the screens need."""

    structure: WorkbookStructure
    sheets: tuple[SheetDetails, ...]
    external_links: tuple[ExternalLinkDetails, ...]
    date1904: bool
    vba_part: str | None
    macro_sheets: int
    pivot_caches: int


@dataclass(frozen=True, slots=True)
class ExternalCachedCell:
    """One cached cell of an external link."""

    link_index: int
    sheet: str
    ref: str
    value: RawValue


# ===========================================================================
# A1 helpers
# ===========================================================================

_CELL_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?([0-9]{1,7})$")


def col_letter(col: int) -> str:
    """1 -> A, 27 -> AA."""
    s = ""
    while col:
        col, r = divmod(col - 1, 26)
        s = chr(65 + r) + s
    return s


def col_index(letters: str) -> int:
    """A -> 1, AA -> 27."""
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def cell_ref(row: int, col: int) -> str:
    return f"{col_letter(col)}{row}"


def parse_cell(ref: str) -> tuple[int, int]:
    """'B3' or '$B$3' -> (3, 2)."""
    m = _CELL_RE.match(ref.strip())
    if not m:
        raise ValueError(f"not a cell reference: {ref!r}")
    return int(m.group(2)), col_index(m.group(1))


def parse_range(ref: str) -> tuple[int, int, int, int]:
    """'A1', 'A1:B2', 'A:B' or '1:3' -> (r1, c1, r2, c2), normalised so r1<=r2 and c1<=c2."""
    ref = ref.strip().replace("$", "")
    if ":" not in ref:
        r, c = parse_cell(ref)
        return r, c, r, c
    a, b = ref.split(":", 1)
    if a.isalpha() and b.isalpha():
        c1, c2 = col_index(a), col_index(b)
        return 1, min(c1, c2), MAX_ROW, max(c1, c2)
    if a.isdigit() and b.isdigit():
        r1, r2 = int(a), int(b)
        return min(r1, r2), 1, max(r1, r2), MAX_COL
    r1, c1 = parse_cell(a)
    r2, c2 = parse_cell(b)
    return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)


def _range_text(r1: int, c1: int, r2: int, c2: int) -> str:
    a = cell_ref(r1, c1)
    return a if (r1, c1) == (r2, c2) else f"{a}:{cell_ref(r2, c2)}"


_Range = tuple[int, int, int, int, str]  # r1, c1, r2, c2, label


class _RangeIndex:
    """Which labelled range (merge, hyperlink, array) contains a cell.

    Memory is one tuple per range. Lookups sweep down the rows: ranges sorted by first row enter
    an active set when the sweep reaches them and leave it after their last row. The active set
    is kept sorted by first column with a running maximum of last columns, so a lookup is one
    bisect: some active range starting at or left of ``col`` reaches ``col`` exactly when the
    widest of them does. Rows are normally visited in order; a row that goes backwards restarts
    the sweep. Every range entry touched is charged to ``budget``, so crafted overlapping
    ranges are refused instead of costing time quadratic in their number.
    """

    def __init__(self, ranges: Iterable[_Range] = (), *, budget: int = 0, what: str = "range") -> None:
        self._ranges: list[_Range] = sorted(ranges)
        self.count = len(self._ranges)
        self._budget = budget or DEFAULT_LIMITS.max_range_index_work
        self._what = what
        self._work = 0
        self._ordered = True
        self._dirty = bool(self._ranges)
        self._row = 0
        self._next = 0  # first range not yet entered
        self._active: list[_Range] = []
        self._c1s: list[int] = []
        self._reach: list[tuple[int, str]] = []  # running (max c2, its label) over _active
        self._min_r2 = MAX_ROW + 1

    def add(self, rg: _Range) -> None:
        """Add a range found while sweeping (an array anchor at the current row)."""
        if self._ranges and rg < self._ranges[-1]:
            self._ordered = False
        self._ranges.append(rg)
        self.count += 1
        self._dirty = True

    def find(self, row: int, col: int) -> str | None:
        if row != self._row or self._dirty:
            self._sync(row)
        p = bisect.bisect_right(self._c1s, col) - 1
        if p < 0:
            return None
        c2, label = self._reach[p]
        return label if c2 >= col else None

    def _spend(self, n: int) -> None:
        self._work += n
        if self._work > self._budget:
            raise _unsafe(
                f"{self._what} ranges overlap too much to index (budget {self._budget})",
                cause="range_index",
            )

    def _sync(self, row: int) -> None:
        changed = self._dirty
        if row < self._row or not self._ordered:
            if not self._ordered:
                self._spend(len(self._ranges))
                self._ranges.sort()
                self._ordered = True
            self._next, self._active, self._min_r2, changed = 0, [], MAX_ROW + 1, True
        self._row = row
        rs, i, n = self._ranges, self._next, len(self._ranges)
        while i < n and rs[i][0] <= row:
            if rs[i][2] >= row:
                self._active.append(rs[i])
                self._min_r2 = min(self._min_r2, rs[i][2])
            i += 1
        if i != self._next:
            self._spend(i - self._next)
            self._next, changed = i, True
        if self._min_r2 < row:
            self._active = [a for a in self._active if a[2] >= row]
            changed = True
        if changed:
            self._spend(len(self._active) + 1)
            self._active.sort(key=lambda a: a[1])
            self._c1s = [a[1] for a in self._active]
            reach: list[tuple[int, str]] = []
            best: tuple[int, str] = (0, "")
            for a in self._active:
                if a[3] > best[0]:
                    best = (a[3], a[4])
                reach.append(best)
            self._reach = reach
            self._min_r2 = min((a[2] for a in self._active), default=MAX_ROW + 1)
        self._dirty = False


# ===========================================================================
# Formulas: shared-formula expansion and R1C1
# ===========================================================================

_REF_CELL = re.compile(r"^(\$?)([A-Za-z]{1,3})(\$?)([0-9]{1,7})$")
_REF_COL = re.compile(r"^(\$?)([A-Za-z]{1,3})$")
_REF_ROW = re.compile(r"^(\$?)([0-9]{1,7})$")

# One end of an area: (col_abs, col or None, row_abs, row or None)
_End = tuple[bool, int | None, bool, int | None]


def _split_sheet_prefix(tok: str) -> tuple[str, str]:
    """'[1]PO!$A$2' -> ('[1]PO!', '$A$2'); "'My sheet'!A1" -> ("'My sheet'!", 'A1')."""
    if tok.startswith("'"):
        i = 1
        while True:
            j = tok.find("'", i)
            if j < 0:
                return "", tok
            if tok.startswith("''", j):
                i = j + 2
                continue
            if tok[j + 1 : j + 2] == "!":
                return tok[: j + 2], tok[j + 2 :]
            return "", tok
    k = tok.rfind("!")
    if k >= 0:
        return tok[: k + 1], tok[k + 1 :]
    return "", tok


def _parse_end(text: str) -> tuple[str, _End] | None:
    m = _REF_CELL.match(text)
    if m:
        col, row = col_index(m.group(2)), int(m.group(4))
        if col <= MAX_COL and 1 <= row <= MAX_ROW:
            return "cell", (m.group(1) == "$", col, m.group(3) == "$", row)
        return None
    m = _REF_COL.match(text)
    if m:
        col = col_index(m.group(2))
        return ("col", (m.group(1) == "$", col, False, None)) if col <= MAX_COL else None
    m = _REF_ROW.match(text)
    if m:
        row = int(m.group(2))
        return ("row", (False, None, m.group(1) == "$", row)) if 1 <= row <= MAX_ROW else None
    return None


@dataclass(frozen=True, slots=True)
class _Ref:
    prefix: str
    kind: str  # cell, area, cols, rows
    ends: tuple[_End, ...]
    text: str


def _parse_ref_token(tok: str) -> _Ref | None:
    prefix, ref = _split_sheet_prefix(tok)
    if not ref or "[" in ref or "!" in ref:
        return None  # structured reference, external name or unsupported form: left untouched
    parts = ref.split(":")
    if len(parts) == 1:
        p = _parse_end(parts[0])
        if p is None or p[0] != "cell":
            return None  # a defined name, or a bare column/row word
        return _Ref(prefix, "cell", (p[1],), tok)
    if len(parts) == 2:
        a, b = _parse_end(parts[0]), _parse_end(parts[1])
        if a is None or b is None or a[0] != b[0]:
            return None
        kind = {"cell": "area", "col": "cols", "row": "rows"}[a[0]]
        return _Ref(prefix, kind, (a[1], b[1]), tok)
    return None


def _end_a1(e: _End) -> str:
    cabs, col, rabs, row = e
    s = ""
    if col is not None:
        s += ("$" if cabs else "") + col_letter(col)
    if row is not None:
        s += ("$" if rabs else "") + str(row)
    return s


def _end_r1c1(e: _End, row0: int, col0: int) -> str:
    cabs, col, rabs, row = e
    s = ""
    if row is not None:
        s += f"R{row}" if rabs else ("R" if row == row0 else f"R[{row - row0}]")
    if col is not None:
        s += f"C{col}" if cabs else ("C" if col == col0 else f"C[{col - col0}]")
    return s


class FormulaTemplate:
    """A tokenised formula whose references can be shifted (shared formulas) or written in R1C1.

    Only operand tokens of subtype RANGE that are plain A1 references (optionally with a sheet,
    3D or external-workbook prefix) are touched; strings, structured references, names, functions
    and errors are copied verbatim.
    """

    __slots__ = ("items", "text")

    def __init__(self, text: str) -> None:
        self.text = text
        items: list[str | _Ref] = []
        for tok in Tokenizer("=" + text).items:
            if tok.type == Token.OPERAND and tok.subtype == Token.RANGE:
                ref = _parse_ref_token(tok.value)
                items.append(ref if ref is not None else tok.value)
            else:
                items.append(tok.value)
        if "".join(i if isinstance(i, str) else i.text for i in items) != text:
            raise ValueError("tokeniser did not round-trip the formula")
        self.items = items

    def shifted(self, drow: int, dcol: int) -> str:
        """The formula as it reads in a cell ``drow`` rows and ``dcol`` columns from the master."""
        if drow == 0 and dcol == 0:
            return self.text
        out: list[str] = []
        for it in self.items:
            if isinstance(it, str):
                out.append(it)
                continue
            ends: list[str] = []
            bad = False
            for cabs, col, rabs, row in it.ends:
                if col is not None and not cabs:
                    col += dcol
                    bad |= not 1 <= col <= MAX_COL
                if row is not None and not rabs:
                    row += drow
                    bad |= not 1 <= row <= MAX_ROW
                ends.append(_end_a1((cabs, col, rabs, row)))
            out.append(it.prefix + ("#REF!" if bad else ":".join(ends)))
        return "".join(out)

    def r1c1(self, row: int, col: int) -> str:
        """R1C1 text of the formula as written in cell (row, col), without the leading '='."""
        out: list[str] = []
        for it in self.items:
            if isinstance(it, str):
                out.append(it)
                continue
            ends = [_end_r1c1(e, row, col) for e in it.ends]
            if it.kind in ("cols", "rows") and ends[0] == ends[1]:
                ends = ends[:1]
            out.append(it.prefix + ":".join(ends))
        return "".join(out)


def shift_formula(formula: str, drow: int, dcol: int) -> str:
    """Shift the relative references of an A1 formula (with or without '=')."""
    eq = formula.startswith("=")
    body = formula[1:] if eq else formula
    res = FormulaTemplate(body).shifted(drow, dcol)
    return "=" + res if eq else res


def to_r1c1(formula: str, cell: str) -> str:
    """R1C1 form of an A1 formula (with or without '=') written in ``cell``."""
    eq = formula.startswith("=")
    body = formula[1:] if eq else formula
    row, col = parse_cell(cell)
    res = FormulaTemplate(body).r1c1(row, col)
    return "=" + res if eq else res


# ===========================================================================
# Package access with safety checks
# ===========================================================================


def _local(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    i = tag.rfind("}")
    return tag[i + 1 :] if i >= 0 else tag


def _ns(tag: str) -> str:
    return tag[1 : tag.find("}")] if tag.startswith("{") else ""


def _rid(el: Any) -> str | None:
    for k, v in el.attrib.items():
        if k.startswith("{") and _local(k) == "id" and "relationships" in k:
            return v
    return None


def _truthy(v: str | None) -> bool:
    return v is not None and v.strip().lower() in ("1", "true")


_ESCAPE_RE = re.compile(r"_x([0-9A-Fa-f]{4})_")


def _unescape(s: str) -> str:
    """Decode ST_Xstring escapes such as _x000D_ (and _x005F_ for a literal underscore)."""
    if "_x" not in s:
        return s
    return _ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 16)), s)


def _check_prolog(head: bytes, name: str) -> None:
    """Refuse any DTD or entity declaration before the root element."""
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = head.decode("utf-16", errors="replace")
    elif head[:4] in (b"<\x00?\x00", b"\x00<\x00?"):
        text = head.decode("utf-16-le" if head[0] == 0x3C else "utf-16-be", errors="replace")
    else:
        text = head.decode("utf-8", errors="replace")
    root = re.search(r"<[A-Za-z_]", text)
    prolog = text[: root.start()] if root else text
    if re.search(r"<!\s*(DOCTYPE|ENTITY|ELEMENT|ATTLIST)", prolog, re.IGNORECASE) or "<!ENTITY" in text:
        raise _unsafe(f"XML part {name} declares a DTD or entities; refused", part=name, cause="xml_dtd")
    if root is None and len(head) >= DEFAULT_LIMITS.max_prolog_bytes:
        raise _unsafe(
            f"XML part {name} has no root element in its first bytes", part=name, cause="xml_prolog"
        )


class _Limited:
    """Read-through counter that refuses a part decompressing beyond its allowance."""

    def __init__(self, raw: Any, cap: int, name: str) -> None:
        self._raw = raw
        self._cap = cap
        self._name = name
        self._count = 0

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = 1 * MiB
        data = self._raw.read(n)
        self._count += len(data)
        if self._count > self._cap:
            raise _unsafe(
                f"part {self._name} decompresses beyond its limit (possible zip bomb)",
                part=self._name,
                cause="zip_bomb",
                limit=self._cap,
            )
        return data

    def close(self) -> None:
        self._raw.close()


class _Chain:
    """Prepend already-read bytes to a stream."""

    def __init__(self, head: bytes, rest: _Limited) -> None:
        self._head = head
        self._rest = rest

    def read(self, n: int = -1) -> bytes:
        if self._head:
            if n is None or n < 0 or n >= len(self._head):
                out, self._head = self._head, b""
                return out
            out, self._head = self._head[:n], self._head[n:]
            return out
        return self._rest.read(n)


@dataclass(frozen=True, slots=True)
class _Rel:
    id: str
    type: str  # last segment of the relationship type URI
    target: str  # resolved part name, or the raw target when external
    external: bool


class _Package:
    """A read-only, checked view of the zip package."""

    def __init__(self, path: Path | str, limits: ReaderLimits | None = None) -> None:
        self.path = Path(path)
        self.limits = limits or DEFAULT_LIMITS
        lim = self.limits
        try:
            size = self.path.stat().st_size
        except OSError as e:
            raise _unreadable(f"cannot open {self.path.name}: {e.strerror}", cause="io") from e
        if size > lim.max_file_bytes:
            raise WorkbookUnreadable(
                Reason(
                    code=ReasonCode.file_too_large,
                    message=f"file is {size} bytes, limit {lim.max_file_bytes}",
                    params={"size": size, "limit": lim.max_file_bytes},
                )
            )
        with open(self.path, "rb") as f:
            magic = f.read(8)
        if magic.startswith(b"\xd0\xcf\x11\xe0"):
            raise _unreadable(
                "file is an OLE compound document (encrypted workbook or legacy .xls)", cause="ole_container"
            )
        try:
            self._zf = zipfile.ZipFile(self.path, "r")
        except (zipfile.BadZipFile, OSError, ValueError) as e:
            raise _unreadable(f"not a zip package: {e}", cause="not_zip") from e
        try:
            self._index = self._check_members()
            self._check_xml_prologs()
        except BaseException:
            self._zf.close()
            raise
        self._rels_cache: dict[str, list[_Rel]] = {}

    # -- checks -----------------------------------------------------------

    def _check_members(self) -> dict[str, zipfile.ZipInfo]:
        lim = self.limits
        infos = self._zf.infolist()
        if len(infos) > lim.max_parts:
            raise _unsafe(f"package has {len(infos)} parts, limit {lim.max_parts}", cause="too_many_parts")
        index: dict[str, zipfile.ZipInfo] = {}
        total = 0
        for info in infos:
            name = info.filename
            if info.is_dir():
                continue
            if name.startswith("/") or "\\" in name or ".." in name.split("/") or "\x00" in name:
                raise _unsafe(f"unsafe part name {name!r}", cause="part_name", part=name)
            if info.flag_bits & 0x1:
                raise _unreadable(f"part {name} is encrypted", cause="encrypted")
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise _unreadable(f"part {name} uses unsupported compression", cause="compression")
            key = name.lower()
            if key in index:
                raise _unsafe(f"duplicate part name {name!r}", cause="duplicate_part", part=name)
            if info.file_size > lim.max_part_bytes:
                raise _unsafe(f"part {name} declares {info.file_size} bytes", cause="part_size", part=name)
            if info.file_size > lim.ratio_floor_bytes and info.file_size > lim.max_ratio * max(
                info.compress_size, 1
            ):
                raise _unsafe(f"part {name} has a suspicious compression ratio", cause="zip_bomb", part=name)
            total += info.file_size
            index[key] = info
        if total > lim.max_total_bytes:
            raise _unsafe(f"package declares {total} decompressed bytes", cause="total_size")
        return index

    def _check_xml_prologs(self) -> None:
        for key, info in self._index.items():
            if key.endswith((".xml", ".rels", ".vml")) or key == "[content_types].xml":
                with self._open_raw(info) as raw:
                    head = raw.read(self.limits.max_prolog_bytes)
                _check_prolog(head, info.filename)

    # -- access -----------------------------------------------------------

    def close(self) -> None:
        self._zf.close()

    def __enter__(self) -> _Package:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def names(self) -> list[str]:
        return [i.filename for i in self._zf.infolist() if not i.is_dir()]

    def has(self, name: str) -> bool:
        return name.lower() in self._index

    def info(self, name: str) -> zipfile.ZipInfo:
        try:
            return self._index[name.lower()]
        except KeyError:
            raise _unreadable(f"missing part {name}", cause="missing_part", part=name) from None

    def _cap(self, info: zipfile.ZipInfo) -> int:
        lim = self.limits
        return min(lim.max_part_bytes, max(lim.ratio_floor_bytes, lim.max_ratio * max(info.compress_size, 1)))

    def _open_raw(self, info: zipfile.ZipInfo) -> Any:
        try:
            return self._zf.open(info, "r")
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError, ValueError) as e:
            raise _unreadable(f"cannot open part {info.filename}: {e}", cause="zip") from e

    def open(self, name: str) -> _Limited:
        info = self.info(name)
        return _Limited(self._open_raw(info), self._cap(info), info.filename)

    def read(self, name: str, cap: int | None = None) -> bytes:
        info = self.info(name)
        cap = min(cap or self.limits.max_small_part_bytes, self._cap(info))
        stream = _Limited(self._open_raw(info), cap, info.filename)
        chunks = []
        try:
            while True:
                b = stream.read(1 * MiB)
                if not b:
                    break
                chunks.append(b)
        except (zipfile.BadZipFile, zlib.error, EOFError) as e:
            raise _unreadable(f"corrupt part {name}: {e}", cause="zip") from e
        finally:
            stream.close()
        return b"".join(chunks)

    def iter_bytes(self, name: str) -> Iterator[bytes]:
        stream = self.open(name)
        try:
            while True:
                b = stream.read(1 * MiB)
                if not b:
                    return
                yield b
        except (zipfile.BadZipFile, zlib.error, EOFError) as e:
            raise _unreadable(f"corrupt part {name}: {e}", cause="zip") from e
        finally:
            stream.close()

    def xml(self, name: str) -> Any:
        """Parse a small part whole with defusedxml (DTDs forbidden)."""
        data = self.read(name)
        _check_prolog(data[: self.limits.max_prolog_bytes], name)
        try:
            return DET.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
        except DefusedXmlException as e:
            raise _unsafe(f"XML part {name} refused: {e}", part=name, cause="xml_dtd") from e
        except DET.ParseError as e:
            raise _unreadable(f"malformed XML in {name}: {e}", cause="xml", part=name) from e

    def iterparse(self, name: str, tags: Sequence[str]) -> Iterator[Any]:
        """Stream the ``end`` events of the given tags with a hardened lxml parser."""
        stream = self.open(name)
        try:
            head = stream.read(self.limits.max_prolog_bytes)
            _check_prolog(head, name)
            ctx = etree.iterparse(
                _Chain(head, stream),
                events=("end",),
                tag=list(tags),
                resolve_entities=False,
                no_network=True,
                load_dtd=False,
                dtd_validation=False,
                huge_tree=False,
                remove_comments=True,
                remove_pis=True,
            )
            try:
                for _, el in ctx:
                    yield el
            except etree.XMLSyntaxError as e:
                raise _unreadable(f"malformed XML in {name}: {e}", cause="xml", part=name) from e
            except (zipfile.BadZipFile, zlib.error, EOFError) as e:
                raise _unreadable(f"corrupt part {name}: {e}", cause="zip") from e
        finally:
            stream.close()

    def rels(self, part: str) -> list[_Rel]:
        """Relationships of a part ('' for the package)."""
        if part in self._rels_cache:
            return self._rels_cache[part]
        d, b = posixpath.split(part)
        rels_name = posixpath.join(d, "_rels", b + ".rels")
        out: list[_Rel] = []
        if self.has(rels_name):
            root = self.xml(rels_name)
            for el in root:
                if _local(el.tag) != "Relationship":
                    continue
                target = el.get("Target") or ""
                rtype = (el.get("Type") or "").rstrip("/").rsplit("/", 1)[-1]
                external = (el.get("TargetMode") or "").lower() == "external"
                if not external:
                    target = self._resolve(d, target)
                out.append(_Rel(el.get("Id") or "", rtype, target, external))
        self._rels_cache[part] = out
        return out

    def _resolve(self, base_dir: str, target: str) -> str:
        t = unquote(target.split("#", 1)[0])
        p = t.lstrip("/") if t.startswith("/") else posixpath.join(base_dir, t)
        p = posixpath.normpath(p)
        if p.startswith("../") or p == "..":
            return ""
        return p


def open_package(path: Path | str, limits: ReaderLimits | None = None) -> _Package:
    """Open and check a package (used by :mod:`desk.xlsx.fingerprint`)."""
    return _Package(path, limits)


def validate(path: Path | str, limits: ReaderLimits | None = None) -> None:
    """Run the door checks only; raises :class:`UnsafeWorkbook` or :class:`WorkbookUnreadable`."""
    _Package(path, limits).close()


# ===========================================================================
# Workbook-level parts: workbook, styles, shared strings
# ===========================================================================

_DATE_BUILTIN_IDS = set(range(14, 23)) | {45, 46, 47} | set(range(27, 37)) | set(range(50, 59))


def is_date_format(code: str | None) -> bool:
    """True when a number format code displays a date or time."""
    if not code:
        return False
    c = re.sub(r'"[^"]*"', "", code)
    c = re.sub(r"\\.", "", c)
    c = re.sub(r"\[[^\]]*\]", "", c)
    c = c.split(";", 1)[0]
    if "general" in c.lower():
        return False
    c = c.replace("_", "").replace("*", "")
    return re.search(r"[dmyhs]", c, re.IGNORECASE) is not None


def _canon(el: Any) -> str:
    if el is None:
        return ""
    attrs = ",".join(f"{_local(k)}={v}" for k, v in sorted(el.attrib.items()))
    return f"<{_local(el.tag)} {attrs}>" + "".join(_canon(ch) for ch in el) + (el.text or "").strip()


@dataclass(frozen=True, slots=True)
class _Style:
    number_format: str
    style_hash: str
    is_date: bool


class _Styles:
    def __init__(self, pkg: _Package, part: str | None) -> None:
        self.xfs: list[_Style] = []
        default = _Style("General", hashlib.sha256(b"default").hexdigest()[:16], False)
        self._default = default
        if not part or not pkg.has(part):
            return
        root = pkg.xml(part)
        numfmts: dict[int, str] = {}
        fonts: list[Any] = []
        fills: list[Any] = []
        borders: list[Any] = []
        xfs: list[Any] = []
        for el in root:
            ln = _local(el.tag)
            if ln == "numFmts":
                for nf in el:
                    try:
                        numfmts[int(nf.get("numFmtId", "-1"))] = nf.get("formatCode") or ""
                    except ValueError:
                        continue
            elif ln == "fonts":
                fonts = list(el)
            elif ln == "fills":
                fills = list(el)
            elif ln == "borders":
                borders = list(el)
            elif ln == "cellXfs":
                xfs = list(el)

        def pick(seq: list[Any], idx: str | None) -> Any:
            try:
                return seq[int(idx or 0)]
            except (ValueError, IndexError):
                return None

        for xf in xfs:
            try:
                fid = int(xf.get("numFmtId", "0"))
            except ValueError:
                fid = 0
            code = (
                numfmts.get(fid)
                or BUILTIN_FORMATS.get(fid)
                or ("General" if fid == 0 else f"[builtin {fid}]")
            )
            is_date = fid in _DATE_BUILTIN_IDS if fid not in numfmts else is_date_format(code)
            own = {
                k: v
                for k, v in xf.attrib.items()
                if _local(k) not in ("numFmtId", "fontId", "fillId", "borderId", "xfId")
            }
            canon = "|".join(
                [
                    code,
                    _canon(pick(fonts, xf.get("fontId"))),
                    _canon(pick(fills, xf.get("fillId"))),
                    _canon(pick(borders, xf.get("borderId"))),
                    ",".join(f"{_local(k)}={v}" for k, v in sorted(own.items())),
                    "".join(_canon(ch) for ch in xf),
                ]
            )
            self.xfs.append(_Style(code, hashlib.sha256(canon.encode()).hexdigest()[:16], is_date))

    def get(self, idx: int) -> _Style:
        if 0 <= idx < len(self.xfs):
            return self.xfs[idx]
        return self.xfs[0] if self.xfs else self._default


def _rich_text(el: Any) -> str:
    """Plain text of an <si> or <is>: <t> plus the <t> of each run, phonetic runs skipped."""
    parts: list[str] = []
    for ch in el:
        ln = _local(ch.tag)
        if ln == "t":
            parts.append(ch.text or "")
        elif ln == "r":
            for t in ch:
                if _local(t.tag) == "t":
                    parts.append(t.text or "")
    return _unescape("".join(parts))


@dataclass(slots=True)
class _SheetEntry:
    name: str
    index: int
    state: Literal["visible", "hidden", "very_hidden"]
    part: str
    kind: Literal["worksheet", "chartsheet", "dialogsheet", "macrosheet"]


_SHEET_KINDS = {
    "worksheet": "worksheet",
    "chartsheet": "chartsheet",
    "dialogsheet": "dialogsheet",
    "xlMacrosheet": "macrosheet",
    "xlIntlMacrosheet": "macrosheet",
}


class _Workbook:
    """Workbook part, its relationships, styles and (lazily) shared strings."""

    def __init__(self, pkg: _Package) -> None:
        self.pkg = pkg
        wb_part = next((r.target for r in pkg.rels("") if r.type == "officeDocument" and not r.external), "")
        if not wb_part or not pkg.has(wb_part):
            raise _unreadable("package has no workbook part", cause="no_workbook")
        self.part = wb_part
        root = pkg.xml(wb_part)
        rels = {r.id: r for r in pkg.rels(wb_part)}
        self.rels = list(rels.values())
        self.date1904 = False
        self.workbook_protected = False
        self.sheets: list[_SheetEntry] = []
        self.defined_names: list[DefinedName] = []
        self.external_rids: list[str] = []
        raw_names: list[tuple[str, str, int | None, bool]] = []
        for el in root:
            ln = _local(el.tag)
            if ln == "workbookPr":
                self.date1904 = _truthy(el.get("date1904"))
            elif ln == "workbookProtection":
                self.workbook_protected = _truthy(el.get("lockStructure"))
            elif ln == "sheets":
                for i, sh in enumerate(x for x in el if _local(x.tag) == "sheet"):
                    rel = rels.get(_rid(sh) or "")
                    kind = _SHEET_KINDS.get(rel.type, "worksheet") if rel else "worksheet"
                    state = sh.get("state") or "visible"
                    st: Literal["visible", "hidden", "very_hidden"] = (
                        "very_hidden"
                        if state == "veryHidden"
                        else "hidden"
                        if state == "hidden"
                        else "visible"
                    )
                    self.sheets.append(
                        _SheetEntry(sh.get("name") or f"Sheet{i + 1}", i, st, rel.target if rel else "", kind)  # type: ignore[arg-type]
                    )
            elif ln == "definedNames":
                for dn in el:
                    if _local(dn.tag) != "definedName":
                        continue
                    loc = dn.get("localSheetId")
                    raw_names.append(
                        (
                            dn.get("name") or "",
                            dn.text or "",
                            int(loc) if loc is not None and loc.isdigit() else None,
                            _truthy(dn.get("hidden")),
                        )
                    )
            elif ln == "externalReferences":
                self.external_rids = [_rid(x) or "" for x in el if _local(x.tag) == "externalReference"]
        for name, text, loc, hidden in raw_names:
            scope = self.sheets[loc].name if loc is not None and loc < len(self.sheets) else None
            self.defined_names.append(
                DefinedName(name=name, refers_to="=" + text, scope_sheet=scope, hidden=hidden)
            )
        self.defined_names.sort(key=lambda d: (d.name.upper(), d.scope_sheet or ""))
        styles_part = next((r.target for r in self.rels if r.type == "styles"), None)
        self.styles = _Styles(pkg, styles_part)
        self._sst_part = next((r.target for r in self.rels if r.type == "sharedStrings"), None)
        self._sst: list[str] | None = None

    def sheet(self, name: str) -> _SheetEntry:
        for s in self.sheets:
            if s.name == name and s.kind in ("worksheet", "macrosheet"):
                return s
        raise _missing_sheet(name)

    def worksheets(self) -> list[_SheetEntry]:
        return [s for s in self.sheets if s.kind == "worksheet"]

    def shared_strings(self) -> list[str]:
        if self._sst is None:
            sst: list[str] = []
            part = self._sst_part
            if part and self.pkg.has(part):
                limit = self.pkg.limits.max_shared_strings
                for el in self.pkg.iterparse(part, ["{*}si"]):
                    sst.append(_rich_text(el))
                    if len(sst) > limit:
                        raise _unsafe(f"more than {limit} shared strings", cause="shared_strings")
                    el.clear()
                    parent = el.getparent()
                    if parent is not None:
                        while el.getprevious() is not None:
                            del parent[0]
            self._sst = sst
        return self._sst

    def comment_refs(self, entry: _SheetEntry) -> tuple[str, ...]:
        refs: list[str] = []
        for rel in self.pkg.rels(entry.part):
            if rel.type == "comments" and not rel.external and self.pkg.has(rel.target):
                root = self.pkg.xml(rel.target)
                for el in root.iter():
                    if _local(el.tag) == "comment" and el.get("ref"):
                        refs.append(el.get("ref").replace("$", ""))
        if not refs:
            for rel in self.pkg.rels(entry.part):
                if rel.type == "threadedComment" and not rel.external and self.pkg.has(rel.target):
                    root = self.pkg.xml(rel.target)
                    for el in root.iter():
                        if _local(el.tag) == "threadedComment" and el.get("ref") and not el.get("parentId"):
                            refs.append(el.get("ref").replace("$", ""))
        return tuple(refs)


# ===========================================================================
# Values
# ===========================================================================

_ERRORS = {e.value: e for e in ExcelError}


def serial_to_datetime(serial: Decimal, date1904: bool = False) -> dt.datetime | None:
    """Excel serial to a naive datetime; None for serials that name no real date (0 is kept as
    the zero date for time-only values; 60 in the 1900 system is the non-existent 1900-02-29)."""
    if serial < 0 or serial >= 2958466:
        return None
    whole = int(serial)
    frac = serial - whole
    if date1904:
        base = dt.datetime(1904, 1, 1)
    elif whole == 60:
        return None
    elif whole == 0:
        base = dt.datetime(1899, 12, 30)
    elif whole < 60:
        base = dt.datetime(1899, 12, 31)
    else:
        base = dt.datetime(1899, 12, 30)
    micros = int((frac * 86_400_000_000).to_integral_value())
    rest = micros % 1_000_000
    if rest < 1000 or rest > 999_000:  # snap float noise to the nearest second
        micros = round(micros / 1_000_000) * 1_000_000
    return base + dt.timedelta(days=whole, microseconds=micros)


def _number(text: str) -> Decimal | None:
    try:
        d = Decimal(text.strip())
    except (InvalidOperation, AttributeError):
        return None
    return d if d.is_finite() else None


def to_cell_value(rec: CellRecord) -> CellValue:
    """Contract value of a read cell."""
    v = rec.value
    if rec.type == "n" and isinstance(v, Decimal):
        return NumberValue(type="number", value=v)
    if rec.type == "s" and isinstance(v, str):
        return TextValue(type="text", value=v[:32767])
    if rec.type == "b" and isinstance(v, bool):
        return BoolValue(type="bool", value=v)
    if rec.type == "e" and isinstance(v, ExcelError):
        return ErrorValue(type="error", value=v)
    if rec.type == "d" and isinstance(v, dt.datetime):
        iso = v.date().isoformat() if v.time() == dt.time(0) else v.isoformat(timespec="seconds")
        serial = rec.serial if isinstance(rec, ReadCell) else None
        return DateCellValue(type="date", value=iso, serial=serial)
    return EmptyValue(type="empty")


# ===========================================================================
# Sheet streaming
# ===========================================================================

_STRUCT_TAGS = [
    "{*}row",
    "{*}dimension",
    "{*}sheetView",
    "{*}sheetProtection",
    "{*}mergeCell",
    "{*}conditionalFormatting",
    "{*}dataValidation",
    "{*}hyperlink",
    "{*}tablePart",
]


@dataclass(slots=True)
class _Stats:
    cells: int = 0
    formulas: int = 0
    errors: int = 0
    shared_groups: int = 0
    arrays: int = 0
    min_row: int = 0
    min_col: int = 0
    max_row: int = 0
    max_col: int = 0
    dimension: str | None = None
    rtl: bool = False
    frozen: str | None = None
    protected: bool = False
    merges: list[str] = field(default_factory=list)
    hyperlinks: list[str] = field(default_factory=list)
    dvs: list[DataValidation] = field(default_factory=list)
    cfs: list[ConditionalFormat] = field(default_factory=list)
    table_rids: list[str] = field(default_factory=list)
    seen_view: bool = False

    def extend(self, row: int, col: int) -> None:
        if not self.max_row:
            self.min_row, self.min_col, self.max_row, self.max_col = row, col, row, col
            return
        self.min_row = min(self.min_row, row)
        self.min_col = min(self.min_col, col)
        self.max_row = max(self.max_row, row)
        self.max_col = max(self.max_col, col)


def _drop(el: Any) -> None:
    """Free a consumed element and its already-consumed siblings."""
    el.clear()
    parent = el.getparent()
    if parent is not None:
        while el.getprevious() is not None:
            del parent[0]


def _child_text(el: Any, name: str) -> str | None:
    for ch in el:
        if _local(ch.tag) == name:
            if len(ch):  # x14: <x14:formula1><xm:f>..</xm:f></x14:formula1>
                for g in ch:
                    if _local(g.tag) == "f":
                        return g.text
            return ch.text
    return None


def _struct_element(el: Any, ln: str, st: _Stats, sheet: str) -> None:
    ns = _ns(el.tag)
    x14 = "office/spreadsheetml/2009" in ns
    if ln == "dimension":
        st.dimension = (el.get("ref") or "").replace("$", "") or None
    elif ln == "sheetView":
        if not st.seen_view:
            st.seen_view = True
            st.rtl = _truthy(el.get("rightToLeft"))
            for ch in el:
                if _local(ch.tag) == "pane" and (ch.get("state") or "") in ("frozen", "frozenSplit"):
                    st.frozen = ch.get("topLeftCell")
    elif ln == "sheetProtection":
        st.protected = _truthy(el.get("sheet"))
    elif ln == "mergeCell":
        if el.get("ref"):
            st.merges.append(el.get("ref").replace("$", ""))
    elif ln == "hyperlink":
        if el.get("ref"):
            st.hyperlinks.append(el.get("ref").replace("$", ""))
    elif ln == "tablePart":
        rid = _rid(el)
        if rid:
            st.table_rids.append(rid)
    elif ln == "dataValidation":
        sqref = el.get("sqref") or _child_text(el, "sqref") or ""
        st.dvs.append(
            DataValidation(
                sheet=sheet,
                sqref=sqref,
                type=el.get("type") or "any",
                formula1=_child_text(el, "formula1"),
                formula2=_child_text(el, "formula2"),
            )
        )
    elif ln == "conditionalFormatting":
        types = [r.get("type") or "" for r in el if _local(r.tag) == "cfRule"]
        sqref = el.get("sqref") or _child_text(el, "sqref") or ""
        st.cfs.append(ConditionalFormat(sheet=sheet, sqref=sqref, type=",".join(types), extended=x14))


def _scan_structure(wb: _Workbook, entry: _SheetEntry) -> _Stats:
    st = _Stats()
    lim = wb.pkg.limits
    last_row = 0
    for el in wb.pkg.iterparse(entry.part, _STRUCT_TAGS):
        ln = _local(el.tag)
        if ln != "row":
            _struct_element(el, ln, st, entry.name)
            if len(st.merges) > lim.max_merges:
                raise _too_many("merges", lim.max_merges, entry.name)
            if len(st.hyperlinks) > lim.max_hyperlinks:
                raise _too_many("hyperlinks", lim.max_hyperlinks, entry.name)
            continue
        prev_col = 0
        try:
            row = int(el.get("r") or 0)
        except ValueError:
            row = 0
        if not row:
            row = last_row + 1  # rows without r follow the previous row
        last_row = row
        for c in el:
            if _local(c.tag) != "c":
                continue
            r = c.get("r")
            col = parse_cell(r)[1] if r else prev_col + 1
            prev_col = col
            has_v = has_f = False
            for ch in c:
                ln2 = _local(ch.tag)
                if ln2 == "f":
                    has_f = True
                    ft = ch.get("t")
                    if ft == "shared" and ch.get("ref"):
                        st.shared_groups += 1
                    elif ft == "array":
                        st.arrays += 1
                elif (ln2 == "v" and ch.text is not None) or ln2 == "is":
                    has_v = True
            if has_v or has_f:
                st.cells += 1
                st.extend(row, col)
                if has_f:
                    st.formulas += 1
                if c.get("t") == "e" and has_v:
                    st.errors += 1
        _drop(el)
    return st


def _too_many(kind: str, limit: int, sheet: str) -> UnsafeWorkbook:
    return _unsafe(
        f"sheet {sheet} has more than {limit} {kind}", cause="too_many_ranges", sheet=sheet, kind=kind
    )


def _sheet_ranges(wb: _Workbook, entry: _SheetEntry) -> tuple[_RangeIndex, _RangeIndex]:
    """Merges and hyperlinks (they follow sheetData, so a light first pass collects them)."""
    lim = wb.pkg.limits
    merges: list[_Range] = []
    links: list[_Range] = []
    for el in wb.pkg.iterparse(entry.part, ["{*}row", "{*}mergeCell", "{*}hyperlink"]):
        ln = _local(el.tag)
        ref = (el.get("ref") or "").replace("$", "")
        if ln in ("mergeCell", "hyperlink") and ref:
            into, cap = (merges, lim.max_merges) if ln == "mergeCell" else (links, lim.max_hyperlinks)
            with contextlib.suppress(ValueError):  # a malformed ref marks no cell
                into.append((*parse_range(ref), ref))
            if len(into) > cap:
                raise _too_many("merges" if ln == "mergeCell" else "hyperlinks", cap, entry.name)
        _drop(el)
    budget = lim.max_range_index_work
    return (
        _RangeIndex(merges, budget=budget, what="merge"),
        _RangeIndex(links, budget=budget, what="hyperlink"),
    )


@dataclass(slots=True)
class _Shared:
    row: int
    col: int
    template: FormulaTemplate | None
    r1c1: str | None


def _template(text: str, cache: dict[str, FormulaTemplate | None]) -> FormulaTemplate | None:
    if len(text) > MAX_FORMULA_CHARS:  # longer than Excel allows: never tokenised or shifted
        return None
    if text in cache:
        return cache[text]
    try:
        t: FormulaTemplate | None = FormulaTemplate(text)
    except Exception:  # the tokenizer raises plain exceptions on malformed input
        t = None
    if len(cache) > 4096:
        cache.clear()
    cache[text] = t
    return t


def _iter_sheet_cells(
    wb: _Workbook,
    entry: _SheetEntry,
    *,
    r1c1: bool,
    include_empty: bool,
    ranges: bool,
    bounds: tuple[int, int, int, int] | None = None,
) -> Iterator[ReadCell]:
    pkg = wb.pkg
    styles = wb.styles
    sst = wb.shared_strings()
    date1904 = wb.date1904
    comments = set(wb.comment_refs(entry))
    if ranges:
        merge_idx, link_idx = _sheet_ranges(wb, entry)
    else:
        merge_idx = link_idx = _RangeIndex(())
    lim = pkg.limits
    shared: dict[str, _Shared] = {}
    cache: dict[str, FormulaTemplate | None] = {}
    arrays = _RangeIndex(budget=lim.max_range_index_work, what="array formula")
    formula_chars = 0
    name = entry.name
    last_row = 0
    for el in pkg.iterparse(entry.part, ["{*}row"]):
        try:
            row = int(el.get("r") or 0)
        except ValueError:
            row = 0
        if not row:
            row = last_row + 1
        last_row = row
        if row > MAX_ROW:
            raise _unreadable(f"row {row} beyond the sheet limit in {name}", cause="row_limit")
        if bounds and row > bounds[2]:
            _drop(el)
            break
        if bounds and row < bounds[0]:
            # still register shared-formula masters that later rows refer to
            for c in el:
                for ch in c:
                    if _local(ch.tag) == "f" and ch.get("t") == "shared" and ch.get("ref") and ch.text:
                        r = c.get("r")
                        if r:
                            rr, cc = parse_cell(r)
                            shared[ch.get("si") or ""] = _Shared(rr, cc, _template(ch.text, cache), None)
            _drop(el)
            continue
        prev_col = 0
        for c in el:
            if _local(c.tag) != "c":
                continue
            r = c.get("r")
            if r:
                try:
                    _, col = parse_cell(r)
                except ValueError as e:
                    raise _unreadable(f"bad cell reference {r!r} in {name}", cause="cell_ref") from e
            else:
                col = prev_col + 1
            prev_col = col
            if col > MAX_COL:
                raise _unreadable(f"column beyond the sheet limit in {name}", cause="col_limit")
            if bounds and not bounds[1] <= col <= bounds[3]:
                # shared masters outside the column window are still needed
                for ch in c:
                    if _local(ch.tag) == "f" and ch.get("t") == "shared" and ch.get("ref") and ch.text:
                        shared[ch.get("si") or ""] = _Shared(row, col, _template(ch.text, cache), None)
                continue
            ref = cell_ref(row, col)
            t = c.get("t") or "n"
            try:
                s_idx = int(c.get("s") or 0)
            except ValueError:
                s_idx = 0
            v_el = f_el = is_el = None
            for ch in c:
                ln = _local(ch.tag)
                if ln == "v":
                    v_el = ch
                elif ln == "f":
                    f_el = ch
                elif ln == "is":
                    is_el = ch

            # -- formula --------------------------------------------------
            formula: str | None = None
            fr1c1: str | None = None
            kind: FormulaKind | None = None
            array_ref: str | None = None
            if f_el is not None:
                ftype = f_el.get("t") or "normal"
                text = f_el.text
                if ftype == "shared":
                    si = f_el.get("si") or ""
                    if f_el.get("ref") and text:
                        tpl = _template(text, cache)
                        shared[si] = _Shared(row, col, tpl, None)
                    master = shared.get(si)
                    if text and not f_el.get("ref"):
                        tpl = _template(text, cache)
                        formula = "=" + text
                        kind = "shared"
                        if r1c1 and tpl is not None:
                            fr1c1 = "=" + tpl.r1c1(row, col)
                    elif master is not None and master.template is not None:
                        formula = "=" + master.template.shifted(row - master.row, col - master.col)
                        kind = "shared"
                        if r1c1:
                            if master.r1c1 is None:
                                master.r1c1 = "=" + master.template.r1c1(master.row, master.col)
                            fr1c1 = master.r1c1
                    else:
                        kind = "shared_unparsed"
                        if master is not None and row == master.row and col == master.col and text:
                            formula = "=" + text
                elif ftype == "array":
                    kind = "array"
                    formula = "=" + (text or "")
                    aref = (f_el.get("ref") or ref).replace("$", "")
                    array_ref = aref
                    try:
                        r1, c1, r2, c2 = parse_range(aref)
                        if (r1, c1) != (r2, c2):
                            if arrays.count >= lim.max_array_formulas:
                                raise _too_many("array formulas", lim.max_array_formulas, name)
                            arrays.add((r1, c1, r2, c2, aref))
                    except ValueError:
                        pass
                    if r1c1 and text:
                        tpl = _template(text, cache)
                        if tpl is not None:
                            fr1c1 = "=" + tpl.r1c1(row, col)
                elif ftype == "dataTable":
                    kind = "data_table"
                    args = [a for a in (f_el.get("r1"), f_el.get("r2")) if a]
                    formula = "=TABLE(" + ",".join(args) + ")"
                else:
                    kind = "normal"
                    formula = "=" + (text or "")
                    if r1c1 and text:
                        tpl = _template(text, cache)
                        if tpl is not None:
                            fr1c1 = "=" + tpl.r1c1(row, col)
            if array_ref is None and arrays.count:
                array_ref = arrays.find(row, col)
            if formula is not None:
                formula_chars += len(formula) + len(fr1c1 or "")
                if formula_chars > lim.max_formula_chars_per_sheet:
                    raise _unsafe(
                        f"sheet {name} expands to more than {lim.max_formula_chars_per_sheet} "
                        "characters of formula text",
                        cause="formula_budget",
                        sheet=name,
                    )

            # -- value ----------------------------------------------------
            value: RawValue = None
            ctype: CellType = "empty"
            serial: Decimal | None = None
            vtext = v_el.text if v_el is not None else None
            style = styles.get(s_idx)
            if t == "inlineStr" and is_el is not None:
                value, ctype = _rich_text(is_el), "s"
            elif vtext is not None:
                if t == "s":
                    try:
                        value, ctype = sst[int(vtext)], "s"
                    except (ValueError, IndexError) as e:
                        raise _unreadable(f"bad shared string index at {name}!{ref}", cause="sst") from e
                elif t in ("str", "inlineStr"):
                    value, ctype = _unescape(vtext), "s"
                elif t == "b":
                    value, ctype = vtext.strip() in ("1", "true", "TRUE"), "b"
                elif t == "e":
                    value, ctype = _ERRORS.get(vtext.strip(), ExcelError.unknown), "e"
                elif t == "d":
                    try:
                        value, ctype = dt.datetime.fromisoformat(vtext.strip()), "d"
                    except ValueError:
                        value, ctype = vtext, "s"
                else:
                    num = _number(vtext)
                    if num is None:
                        value, ctype = vtext, "s"
                    elif style.is_date:
                        when = serial_to_datetime(num, date1904)
                        if when is None:
                            value, ctype = num, "n"
                        else:
                            value, ctype, serial = when, "d", num
                    else:
                        value, ctype = num, "n"
            if (
                ctype == "empty"
                and formula is None
                and kind is None
                and array_ref is None
                and not include_empty
            ):
                continue
            yield ReadCell(
                sheet=name,
                ref=ref,
                row=row,
                col=col,
                type=ctype,
                value=value,
                formula=formula,
                formula_r1c1=fr1c1,
                number_format=style.number_format,
                style_hash=style.style_hash,
                merged_in=merge_idx.find(row, col) if merge_idx.count else None,
                has_comment=ref in comments,
                has_link=link_idx.find(row, col) is not None if link_idx.count else False,
                formula_kind=kind,
                array_ref=array_ref,
                serial=serial,
                style_index=s_idx,
            )
        _drop(el)


# ===========================================================================
# Public API
# ===========================================================================


def read_cells(
    path: Path | str,
    sheets: Sequence[str] | None = None,
    *,
    r1c1: bool = True,
    include_empty: bool = False,
    ranges: bool = True,
    limits: ReaderLimits | None = None,
) -> Iterator[ReadCell]:
    """Stream the non-empty cells of the worksheets, sheet by sheet, row by row.

    ``include_empty`` also yields cells that carry only a style. ``ranges=False`` skips the light
    first pass that fills ``merged_in`` and ``has_link``; ``r1c1=False`` skips the R1C1 text.
    """
    pkg = _Package(path, limits)
    try:
        wb = _Workbook(pkg)
        entries = wb.worksheets() if sheets is None else [wb.sheet(n) for n in sheets]
        for entry in entries:
            if not entry.part or not pkg.has(entry.part):
                raise _unreadable(f"sheet {entry.name} has no part", cause="missing_part")
            yield from _iter_sheet_cells(wb, entry, r1c1=r1c1, include_empty=include_empty, ranges=ranges)
    finally:
        pkg.close()


def _iter_range(
    path: Path | str, sheet: str, rng: str | None, limits: ReaderLimits | None
) -> Iterator[ReadCell]:
    bounds = parse_range(rng) if rng else None
    pkg = _Package(path, limits)
    try:
        wb = _Workbook(pkg)
        entry = wb.sheet(sheet)
        yield from _iter_sheet_cells(wb, entry, r1c1=True, include_empty=False, ranges=True, bounds=bounds)
    finally:
        pkg.close()


def _table_objects(wb: _Workbook, entry: _SheetEntry, rids: Iterable[str]) -> list[TableObject]:
    pkg = wb.pkg
    rels = {r.id: r for r in pkg.rels(entry.part)}
    parts = [rels[rid].target for rid in rids if rid in rels and not rels[rid].external]
    # tables related to the sheet but missing from tableParts are still tables of the sheet
    parts += [
        r.target for r in rels.values() if r.type == "table" and not r.external and r.target not in parts
    ]
    out: list[TableObject] = []
    for part in parts:
        if not pkg.has(part):
            continue
        root = pkg.xml(part)
        cols: list[str] = []
        calc: dict[str, str] = {}
        for el in root:
            if _local(el.tag) == "tableColumns":
                for tc in el:
                    if _local(tc.tag) != "tableColumn":
                        continue
                    cname = _unescape(tc.get("name") or "")
                    cols.append(cname)
                    for ch in tc:
                        if _local(ch.tag) == "calculatedColumnFormula" and ch.text:
                            calc[cname] = "=" + ch.text
        try:
            hdr = int(root.get("headerRowCount", "1"))
            tot = int(root.get("totalsRowCount", "0"))
        except ValueError:
            hdr, tot = 1, 0
        out.append(
            TableObject(
                name=root.get("name") or root.get("displayName") or "",
                display_name=root.get("displayName") or root.get("name") or "",
                sheet=entry.name,
                ref=(root.get("ref") or "").replace("$", ""),
                columns=tuple(cols),
                header_row_count=hdr,
                totals_row_count=tot,
                calculated_columns=calc,
                part=part,
            )
        )
    return out


def _drawing_counts(wb: _Workbook, entry: _SheetEntry) -> tuple[int, int]:
    charts = images = 0
    pkg = wb.pkg
    for rel in pkg.rels(entry.part):
        if rel.type != "drawing" or rel.external or not pkg.has(rel.target):
            continue
        root = pkg.xml(rel.target)
        for el in root.iter():
            ln = _local(el.tag)
            if ln == "chart" and _rid(el):
                charts += 1
            elif ln == "pic":
                images += 1
    return charts, images


def _external_links(wb: _Workbook) -> list[ExternalLinkDetails]:
    pkg = wb.pkg
    rels = {r.id: r for r in wb.rels}
    rids = list(wb.external_rids)
    # links related to the workbook but not listed in externalReferences keep their part order
    rids += [r.id for r in wb.rels if r.type == "externalLink" and r.id not in rids]
    out: list[ExternalLinkDetails] = []
    for i, rid in enumerate(rids, start=1):
        rel = rels.get(rid)
        if rel is None or rel.external or not pkg.has(rel.target):
            continue
        part = rel.target
        kind: Literal["externalBook", "ddeLink", "oleLink", "unknown"] = "unknown"
        target = ""
        sheet_names: list[str] = []
        names: list[str] = []
        cached = 0
        book_rid = None
        tags = [
            "{*}externalBook",
            "{*}ddeLink",
            "{*}oleLink",
            "{*}sheetName",
            "{*}definedName",
            "{*}cell",
            "{*}row",
        ]
        for el in pkg.iterparse(part, tags):
            ln = _local(el.tag)
            if ln == "sheetName":
                sheet_names.append(el.get("val") or "")
            elif ln == "definedName":
                names.append(el.get("name") or "")
            elif ln == "cell":
                cached += 1
            elif ln == "row":
                _drop(el)
            elif ln == "externalBook":
                kind, book_rid = "externalBook", _rid(el)
            elif ln == "ddeLink":
                kind = "ddeLink"
                target = f"dde:{el.get('ddeService') or ''}|{el.get('ddeTopic') or ''}"
            elif ln == "oleLink":
                kind, book_rid = "oleLink", _rid(el)
        if book_rid:
            lrel = next((r for r in pkg.rels(part) if r.id == book_rid), None)
            if lrel is not None:
                target = lrel.target
        out.append(
            ExternalLinkDetails(
                index=i,
                part=part,
                kind=kind,
                target=target[:2048],
                sheet_names=tuple(sheet_names),
                cached_cells=cached,
                defined_names=tuple(names),
            )
        )
    return out


def _read_details(pkg: _Package) -> WorkbookDetails:
    wb = _Workbook(pkg)
    sheet_infos: list[SheetInfo] = []
    details: list[SheetDetails] = []
    tables: list[TableObject] = []
    dvs: list[DataValidation] = []
    cfs: list[ConditionalFormat] = []
    for entry in wb.sheets:
        if entry.kind in ("worksheet", "macrosheet") and entry.part and pkg.has(entry.part):
            st = _scan_structure(wb, entry)
        else:
            st = _Stats()
        computed = _range_text(st.min_row, st.min_col, st.max_row, st.max_col) if st.max_row else None
        info = SheetInfo(
            name=entry.name,
            index=entry.index,
            state=entry.state,
            rtl=st.rtl,
            used_range=st.dimension or computed,
            protected=st.protected,
            part=entry.part,
        )
        sheet_tables = _table_objects(wb, entry, st.table_rids) if entry.part else []
        charts, images = _drawing_counts(wb, entry) if entry.part else (0, 0)
        pivots = sum(1 for r in pkg.rels(entry.part) if r.type == "pivotTable") if entry.part else 0
        comments = wb.comment_refs(entry) if entry.part else ()
        sheet_infos.append(info)
        tables += sheet_tables
        dvs += st.dvs
        cfs += st.cfs
        details.append(
            SheetDetails(
                info=info,
                kind=entry.kind,
                cells=st.cells,
                formulas=st.formulas,
                errors=st.errors,
                shared_formula_groups=st.shared_groups,
                array_formulas=st.arrays,
                merges=tuple(st.merges),
                data_validations=tuple(st.dvs),
                conditional_formats=tuple(st.cfs),
                hyperlinks=tuple(st.hyperlinks),
                comments=comments,
                tables=tuple(t.name for t in sheet_tables),
                charts=charts,
                images=images,
                pivots=pivots,
                frozen_pane=st.frozen,
                computed_range=computed,
            )
        )
    links = _external_links(wb)
    vba_part = next((r.target for r in wb.rels if r.type == "vbaProject" and not r.external), None)
    if vba_part is None:
        vba_part = next((n for n in pkg.names() if n.lower().endswith("vbaproject.bin")), None)
    macro_sheets = sum(1 for s in wb.sheets if s.kind == "macrosheet")
    pivot_caches = sum(1 for r in wb.rels if r.type == "pivotCacheDefinition")
    structure = WorkbookStructure(
        sheets=tuple(sheet_infos),
        table_objects=tuple(tables),
        defined_names=tuple(wb.defined_names),
        data_validations=tuple(dvs),
        conditional_formats=tuple(cfs),
        external_links=tuple(
            ExternalWorkbook(index=link.index, target=link.target, file_id=None, resolved=False)
            for link in links
        ),
        protection=Protection(
            workbook_structure=wb.workbook_protected, sheets={i.name: i.protected for i in sheet_infos}
        ),
        has_macros=vba_part is not None or macro_sheets > 0,
    )
    return WorkbookDetails(
        structure=structure,
        sheets=tuple(details),
        external_links=tuple(links),
        date1904=wb.date1904,
        vba_part=vba_part,
        macro_sheets=macro_sheets,
        pivot_caches=pivot_caches,
    )


def read_details(path: Path | str, *, limits: ReaderLimits | None = None) -> WorkbookDetails:
    """Structure plus counts, merges, comments, hyperlinks, drawings and external-link details."""
    with _Package(path, limits) as pkg:
        return _read_details(pkg)


def read_structure(path: Path | str, *, limits: ReaderLimits | None = None) -> WorkbookStructure:
    """Package structure (contract :class:`~desk.interfaces.WorkbookStructure`)."""
    return read_details(path, limits=limits).structure


def read_external_cache(
    path: Path | str, *, limits: ReaderLimits | None = None
) -> Iterator[ExternalCachedCell]:
    """Stream the cached values stored with each external link (values as of the last refresh)."""
    pkg = _Package(path, limits)
    try:
        wb = _Workbook(pkg)
        links = _external_links(wb)
        for link in links:
            current_sheet = ""
            for el in pkg.iterparse(link.part, ["{*}sheetData", "{*}cell", "{*}row"]):
                ln = _local(el.tag)
                if ln == "cell":
                    parent = el.getparent()
                    sd = parent.getparent() if parent is not None else None
                    try:
                        sid = int(sd.get("sheetId")) if sd is not None else -1
                    except (TypeError, ValueError):
                        sid = -1
                    current_sheet = link.sheet_names[sid] if 0 <= sid < len(link.sheet_names) else str(sid)
                    vtext = _child_text(el, "v")
                    t = el.get("t") or "n"
                    value: RawValue
                    if vtext is None:
                        value = None
                    elif t == "b":
                        value = vtext.strip() in ("1", "true")
                    elif t == "e":
                        value = _ERRORS.get(vtext.strip(), ExcelError.unknown)
                    elif t in ("str", "s", "inlineStr"):
                        value = _unescape(vtext)
                    else:
                        num = _number(vtext)
                        value = num if num is not None else vtext
                    yield ExternalCachedCell(
                        link.index, current_sheet, (el.get("r") or "").replace("$", ""), value
                    )
                elif ln in ("row", "sheetData"):
                    _drop(el)
    finally:
        pkg.close()


def sheet_names(path: Path | str, *, limits: ReaderLimits | None = None) -> list[str]:
    """Worksheet names in order."""
    with _Package(path, limits) as pkg:
        return [s.name for s in _Workbook(pkg).worksheets()]


def inspect(
    path: Path | str,
    sheet: str,
    range: str,
    file: FileVersionRef,
    *,
    max_cells: int = 2000,
    limits: ReaderLimits | None = None,
) -> InspectResult:
    """Cells of a range for the ``xlsx_inspect`` bot tool (values, formulas, formats, merges)."""
    rng = range.replace("$", "").upper()
    r1, c1, r2, c2 = parse_range(rng)
    with _Package(path, limits) as pkg:
        wb = _Workbook(pkg)
        entry = wb.sheet(sheet)
        rtl = False
        for el in pkg.iterparse(entry.part, ["{*}sheetView", "{*}row"]):
            if _local(el.tag) == "sheetView":
                rtl = _truthy(el.get("rightToLeft"))
            break  # sheetViews precede sheetData: stop at the first view or the first row
    cells: list[InspectCell] = []
    truncated = False
    for rec in _iter_range(path, sheet, _range_text(r1, c1, r2, c2), limits):
        if len(cells) >= max_cells:
            truncated = True
            break
        cells.append(
            InspectCell(
                cell=rec.ref,
                value=to_cell_value(rec),
                formula=rec.formula,
                number_format=rec.number_format,
                merged_in=rec.merged_in,
                has_comment=rec.has_comment,
            )
        )
    return InspectResult(file=file, sheet=sheet, range=rng, rtl=rtl, cells=cells, truncated=truncated)


class XlsxCellSource:
    """:class:`~desk.interfaces.CellSource` over a workbook file; every call streams the sheet part."""

    def __init__(
        self, path: Path | str, file: FileVersionRef | None = None, limits: ReaderLimits | None = None
    ):
        self._path = Path(path)
        self._file = file
        self._limits = limits
        validate(self._path, limits)
        self._names: list[str] | None = None

    @property
    def file(self) -> FileVersionRef | None:
        return self._file

    def sheet_names(self) -> list[str]:
        if self._names is None:
            self._names = sheet_names(self._path, limits=self._limits)
        return list(self._names)

    def cells(self, sheet: str, range: str | None = None) -> Iterator[ReadCell]:
        return _iter_range(self._path, sheet, range, self._limits)

    def cell(self, sheet: str, ref: str) -> ReadCell | None:
        ref = ref.replace("$", "").upper()
        for rec in _iter_range(self._path, sheet, ref, self._limits):
            if rec.ref == ref:
                return rec
        return None


def as_cell_source(
    path: Path | str, file: FileVersionRef | None = None, *, limits: ReaderLimits | None = None
) -> XlsxCellSource:
    return XlsxCellSource(path, file, limits)


def calamine_values(path: Path | str, sheet: str, *, limits: ReaderLimits | None = None) -> dict[str, Any]:
    """Values of one sheet as python-calamine reads them (floats, str, bool, dates), keyed by A1.

    Used to cross-check the streaming reader. The package goes through the same door checks first.
    """
    from python_calamine import CalamineWorkbook

    validate(path, limits)
    book = CalamineWorkbook.from_path(str(path))
    sh = book.get_sheet_by_name(sheet)
    rows = sh.to_python(skip_empty_area=False)
    out: dict[str, Any] = {}
    for r, row in enumerate(rows, start=1):
        for c, v in enumerate(row, start=1):
            if v != "" and v is not None:
                out[cell_ref(r, c)] = v
    return out


class XlsxReader:
    """:class:`~desk.interfaces.WorkbookReader` implementation. Nothing here can save a workbook."""

    def __init__(self, limits: ReaderLimits | None = None) -> None:
        self.limits = limits

    def read_cells(self, path: Path, sheets: Sequence[str] | None = None) -> Iterator[ReadCell]:
        return read_cells(path, sheets, limits=self.limits)

    def read_structure(self, path: Path) -> WorkbookStructure:
        return read_structure(path, limits=self.limits)

    def fingerprint(self, path: Path) -> Fingerprint:
        from desk.xlsx.fingerprint import fingerprint

        return fingerprint(path, limits=self.limits)

    def inspect(self, path: Path, sheet: str, range: str, file: FileVersionRef) -> InspectResult:
        return inspect(path, sheet, range, file, limits=self.limits)

    def as_cell_source(self, path: Path, file: FileVersionRef | None = None) -> XlsxCellSource:
        return as_cell_source(path, file, limits=self.limits)


__all__ = [
    "DEFAULT_LIMITS",
    "ExternalCachedCell",
    "ExternalLinkDetails",
    "FormulaTemplate",
    "ReadCell",
    "ReaderLimits",
    "SheetDetails",
    "SheetNotFound",
    "UnsafeWorkbook",
    "WorkbookDetails",
    "WorkbookUnreadable",
    "XlsxCellSource",
    "XlsxReader",
    "as_cell_source",
    "calamine_values",
    "cell_ref",
    "col_index",
    "col_letter",
    "inspect",
    "is_date_format",
    "open_package",
    "parse_cell",
    "parse_range",
    "read_cells",
    "read_details",
    "read_external_cache",
    "read_structure",
    "serial_to_datetime",
    "sheet_names",
    "shift_formula",
    "to_cell_value",
    "to_r1c1",
    "validate",
]
