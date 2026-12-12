"""X5 post-apply proof: after every apply, prove that only the planned cells changed.

``prove(before, after, resolved_ops)`` re-derives everything from the two files and the resolved
operations. It shares no code with the patcher's own checks (X2 verifies its splices with its own zip
writer and regular expressions); it reads the archives with its own central-directory walker, the
parts with lxml and the cells with the X1 reader, and builds the expected state of every planned cell
from the operations alone.

What is proven (each failure is a :class:`~desk.types.ProofViolation`):

* **Archive.** Same members in the same archive and central-directory order. Every member that the
  operations cannot touch is the identical raw record: local header, compressed bytes and data
  descriptor, byte for byte, and its central-directory record is identical except the offset (the
  offsets are themselves checked: each local header sits where the central directory says and names
  the same member). The bytes before the first member and the end-of-central-directory record (but
  the directory's size and offset) are identical. The members that may change are: the worksheet
  parts of the sheets the operations (or the declared cached values) name, the shared-strings part,
  the workbook part, and the table parts of tables an append extends. Their metadata (method, flags,
  times, attributes, extra fields) is unchanged too. ``calcChain.xml`` is never among them.
* **Workbook part.** Equal outside ``calcPr``; ``calcPr`` keeps its other attributes and carries
  ``fullCalcOnLoad="1"``.
* **Shared strings.** Append-only: every existing ``<si>`` is canonically identical and in place; new
  entries are plain strings that a planned text value needs; ``uniqueCount`` (if written) is right.
* **Worksheets.** Everything outside ``sheetData`` and the ``dimension`` ref is canonically identical;
  the dimension grows only to the planned cells; untouched rows keep their attributes; every cell the
  plan does not name is canonically identical (``formula_changed`` / ``style_changed`` /
  ``extra_cell`` / ``missing_cell`` name the difference); every planned cell holds exactly the planned
  value (``value_mismatch``) with the planned style index (``style_changed``) and no formula; appended
  formula cells hold the style row's formula (equal R1C1) or the table's calculated-column formula;
  styled empty cells of an appended row copy the style row's style and hold nothing.
* **Tables.** Only ``ref`` (and the ``autoFilter`` ref) changes, and only by the appended rows.
* **calcChain.** Every entry on a touched sheet still names a formula cell.
* **Counts.** The X1 fingerprint of both files: workbook-level counts equal; per sheet the merge,
  validation, conditional-format, table, chart, pivot, image, comment and hyperlink counts equal, and
  cells, formulas and errors differ exactly by what the plan adds or removes.

``cached_values`` declares formula cells whose cached values C4 injected after the patch
(``desk.xlsx.patcher.inject_cached_values``): their formula and style must be unchanged and their value
must be the declared one. ``report`` (the patcher's :class:`~desk.types.PatchReport`) is cross-checked
when given: the output hash, the changed parts and, once X2's proposal is accepted, ``cells_styled``.

``self_test(path)`` runs a no-op patch and a reversible patch (one input cell changed and restored)
through the X2 patcher and this proof (DESIGN.md section 3, onboarding).
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import itertools
import struct
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from lxml import etree
from pydantic import TypeAdapter

from desk.interfaces import DeskError, PatchSelfTest, TableObject
from desk.types import (
    AppendRowOp,
    BoolValue,
    CellAddress,
    CellValue,
    DateCellValue,
    EmptyValue,
    ErrorValue,
    NumberValue,
    PatchReport,
    Proof,
    ProofViolation,
    ResolvedOp,
    SelfTestStep,
    TextValue,
    WriteCellOp,
)
from desk.xlsx.fingerprint import content_fingerprint, fingerprint
from desk.xlsx.reader import (
    ReadCell,
    cell_ref,
    open_package,
    parse_cell,
    parse_range,
    read_cells,
    read_details,
    to_cell_value,
    to_r1c1,
)

__all__ = ["MAX_VIOLATIONS", "PostApplyProver", "prove", "self_test"]

MAX_VIOLATIONS = 500
"""At most this many violations are listed; a proof with more is still failed."""

UNKNOWN_FILE_ID = "fil_unknown"
SELF_TEST_FILE_ID = "fil_selftest"

_MAX_COL = 16384
_CacheMap = Mapping[tuple[str, str], CellValue | None]


class _Stop(Exception):
    """The proof cannot continue (an archive or part cannot be read); the violation is recorded."""


# ---------------------------------------------------------------------------
# Violations
# ---------------------------------------------------------------------------


class _Violations:
    def __init__(self, file_id: str) -> None:
        self.file_id = file_id
        self.items: list[ProofViolation] = []
        self.total = 0

    def add(
        self,
        kind: str,
        *,
        part: str | None = None,
        sheet: str | None = None,
        cell: str | None = None,
        expected: object = None,
        actual: object = None,
    ) -> None:
        self.total += 1
        if len(self.items) >= MAX_VIOLATIONS:
            return
        address = None
        if sheet is not None and cell is not None:
            address = CellAddress(file_id=self.file_id, sheet=sheet, cell=cell)
        self.items.append(
            ProofViolation(
                kind=kind,  # type: ignore[arg-type]
                file_id=self.file_id,
                part=part,
                address=address,
                expected=None if expected is None else _clip(str(expected)),
                actual=None if actual is None else _clip(str(actual)),
            )
        )


def _clip(s: str, n: int = 300) -> str:
    return s if len(s) <= n else s[: n - 3] + "..."


# ---------------------------------------------------------------------------
# Archive layout (own central-directory walker, independent of the patcher's zip code)
# ---------------------------------------------------------------------------


class _ZipError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class _Member:
    name: str
    offset: int
    cd: bytes  # central-directory record
    header: bytes  # local header incl. name and extra field
    flags: int


@dataclass(frozen=True, slots=True)
class _Archive:
    data: bytes
    order: list[_Member]  # by offset
    cd_names: list[str]  # central-directory order
    cd_offset: int
    eocd: bytes

    def record(self, i: int) -> bytes:
        end = self.order[i + 1].offset if i + 1 < len(self.order) else self.cd_offset
        return self.data[self.order[i].offset : end]

    def prefix(self) -> bytes:
        return self.data[: self.order[0].offset] if self.order else self.data[: self.cd_offset]


def _archive(data: bytes) -> _Archive:
    pos = data.rfind(b"PK\x05\x06", max(0, len(data) - 22 - 0xFFFF))
    if pos < 0 or pos + 22 > len(data):
        raise _ZipError("no end-of-central-directory record")
    disk, cd_disk, n_disk, n_total, cd_size, cd_offset, clen = struct.unpack_from("<HHHHIIH", data, pos + 4)
    if pos + 22 + clen != len(data):
        raise _ZipError("bytes after the end-of-central-directory record")
    if disk or cd_disk or n_disk != n_total:
        raise _ZipError("multi-disk archive")
    if (
        n_total == 0xFFFF
        or 0xFFFFFFFF in (cd_size, cd_offset)
        or data[max(0, pos - 20) : pos - 16] == (b"PK\x06\x07")
    ):
        raise _ZipError("zip64 archive")
    if cd_offset + cd_size != pos:
        raise _ZipError("central directory size or offset is wrong")
    members: list[_Member] = []
    p = cd_offset
    for _ in range(n_total):
        if data[p : p + 4] != b"PK\x01\x02" or p + 46 > pos:
            raise _ZipError("bad central-directory record")
        (flags,) = struct.unpack_from("<H", data, p + 8)
        (csize,) = struct.unpack_from("<I", data, p + 20)
        n, m, k = struct.unpack_from("<HHH", data, p + 28)
        (off,) = struct.unpack_from("<I", data, p + 42)
        end = p + 46 + n + m + k
        if end > pos:
            raise _ZipError("central-directory record overruns the directory")
        raw_name = data[p + 46 : p + 46 + n]
        name = raw_name.decode("utf-8" if flags & 0x800 else "cp437", "replace")
        if off + 30 > cd_offset or data[off : off + 4] != b"PK\x03\x04":
            raise _ZipError(f"no local header for {name}")
        ln, lm = struct.unpack_from("<HH", data, off + 26)
        if data[off + 30 : off + 30 + ln] != raw_name:
            raise _ZipError(f"local header of {name} names another member")
        if off + 30 + ln + lm + csize > cd_offset:
            raise _ZipError(f"member {name} overruns the archive")
        members.append(_Member(name, off, data[p:end], data[off : off + 30 + ln + lm], flags))
        p = end
    if p != pos:
        raise _ZipError("central directory has trailing bytes")
    names = [m.name for m in members]
    if len(set(names)) != len(names):
        raise _ZipError("duplicate member names")
    order = sorted(members, key=lambda m: m.offset)
    for a, b in itertools.pairwise(order):
        if a.offset == b.offset:
            raise _ZipError("two members share a local header")
    return _Archive(data, order, names, cd_offset, data[pos:])


def _zero(b: bytes, *spans: tuple[int, int]) -> bytes:
    out = bytearray(b)
    for s, e in spans:
        out[s:e] = bytes(e - s)
    return bytes(out)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------------------
# XML helpers
# ---------------------------------------------------------------------------

_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)


def _xml(raw: bytes, part: str) -> Any:
    head = raw[:8192]
    if b"<!DOCTYPE" in head or b"<!ENTITY" in raw:
        raise _Stop(f"{part}: DOCTYPE or ENTITY declaration")
    try:
        return etree.fromstring(raw, _PARSER)
    except etree.XMLSyntaxError as exc:
        raise _Stop(f"{part}: malformed XML ({exc})") from exc


def _c14n(el: Any) -> bytes:
    return etree.tostring(el, method="c14n")


def _local(el: Any) -> str:
    tag = el.tag
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(el: Any, name: str) -> Any:
    for ch in el:
        if _local(ch) == name:
            return ch
    return None


@dataclass(slots=True)
class _SheetXml:
    root: Any
    rows: dict[int, Any]
    cells: dict[str, Any]  # ref -> <c>
    cols: list[tuple[int, int, int]]  # (min, max, style)
    dimension: str | None


def _sheet_xml(raw: bytes, part: str) -> _SheetXml:
    root = _xml(raw, part)
    rows: dict[int, Any] = {}
    cells: dict[str, Any] = {}
    cols: list[tuple[int, int, int]] = []
    dim = None
    for el in root:
        ln = _local(el)
        if ln == "dimension":
            dim = (el.get("ref") or "").replace("$", "") or None
        elif ln == "cols":
            for c in el:
                if _local(c) != "col":
                    continue
                try:
                    cols.append((int(c.get("min") or 0), int(c.get("max") or 0), int(c.get("style") or 0)))
                except ValueError:
                    continue
        elif ln == "sheetData":
            last = 0
            for r in el:
                if _local(r) != "row":
                    continue
                try:
                    rn = int(r.get("r") or 0) or last + 1
                except ValueError:
                    rn = last + 1
                last = rn
                if rn in rows:
                    raise _Stop(f"{part}: row {rn} appears twice")
                rows[rn] = r
                prev = 0
                for c in r:
                    if _local(c) != "c":
                        continue
                    ref = c.get("r")
                    if ref:
                        try:
                            _r, col = parse_cell(ref)
                        except ValueError as exc:
                            raise _Stop(f"{part}: bad cell reference {ref!r}") from exc
                    else:
                        col = prev + 1
                    prev = col
                    key = cell_ref(rn, col)
                    if key in cells:
                        raise _Stop(f"{part}: cell {key} appears twice")
                    cells[key] = c
    return _SheetXml(root, rows, cells, cols, dim)


def _col_style(sx: _SheetXml, col: int) -> int:
    for lo, hi, style in sx.cols:
        if lo <= col <= hi:
            return style
    return 0


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in ("1", "true")


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------


def _expected_serial(value: DateCellValue, date1904: bool) -> Decimal | None:
    text = value.value
    try:
        moment = (
            dt.datetime.fromisoformat(text)
            if "T" in text
            else dt.datetime.combine(dt.date.fromisoformat(text), dt.time())
        )
    except ValueError:
        return None
    epoch = dt.datetime(1904, 1, 1) if date1904 else dt.datetime(1899, 12, 30)
    delta = moment - epoch
    days = Decimal(delta.days) + Decimal(delta.seconds) / Decimal(86400)
    days += Decimal(delta.microseconds) / Decimal(86_400_000_000)
    if not date1904 and moment < dt.datetime(1900, 3, 1):
        days -= 1  # Excel's fictitious 1900-02-29
    return days


def _value_text(v: CellValue | None) -> str:
    if v is None:
        return "no value"
    if isinstance(v, EmptyValue):
        return "empty"
    if isinstance(v, ErrorValue):
        return f"error:{v.value.value}"
    if isinstance(v, DateCellValue):
        return f"date:{v.value}"
    return f"{v.type}:{v.value}"


def _cell_text(c: ReadCell | None) -> str:
    if c is None:
        return "absent"
    s = _value_text(to_cell_value(c))
    if c.type == "d" and c.serial is not None:
        s += f" (serial {c.serial})"
    if c.formula is not None:
        s = f"{c.formula} [{s}]"
    return s


def _matches(c: ReadCell, want: CellValue | None, date1904: bool, *, lenient_date: bool = False) -> bool:
    """Whether the read cell holds ``want`` (None: no value at all)."""
    if want is None or isinstance(want, EmptyValue):
        return c.type == "empty"
    if isinstance(want, NumberValue):
        try:
            n = Decimal(want.value)
        except InvalidOperation:
            return False
        if c.type == "n":
            return isinstance(c.value, Decimal) and c.value == n
        if c.type == "d":  # a number in a date-formatted cell reads back as a date
            return c.serial is not None and c.serial == n
        return False
    if isinstance(want, TextValue):
        return c.type == "s" and c.value == want.value
    if isinstance(want, BoolValue):
        return c.type == "b" and c.value is want.value
    if isinstance(want, ErrorValue):
        return c.type == "e" and getattr(c.value, "value", None) == want.value.value
    if isinstance(want, DateCellValue):
        serial = _expected_serial(want, date1904)
        if serial is None:
            return False
        if want.serial is not None and abs(Decimal(want.serial) - serial) > Decimal("1e-9"):
            return False
        if c.type == "d" and c.serial is not None:
            got = c.serial
        elif lenient_date and c.type == "n" and isinstance(c.value, Decimal):
            got = c.value
        else:
            return False
        return abs(got - serial) <= Decimal("1e-9")
    return False


def _counted(c: ReadCell | None) -> bool:
    return c is not None and (c.type != "empty" or c.formula is not None or c.formula_kind is not None)


# ---------------------------------------------------------------------------
# Expected state from the operations
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _Expect:
    kind: str  # "value" | "formula" | "styled"
    style: int
    value: CellValue | None = None
    r1c1: str | None = None  # formula cells: expected R1C1 text (None: source unknown)
    has_formula_source: bool = True
    op_index: int = 0


@dataclass(slots=True)
class _SheetPlan:
    name: str
    part: str
    expect: dict[str, _Expect]
    appended: dict[int, int]  # appended row -> style row
    write_rows: set[int]  # existing or new rows that hold written cells
    cached: dict[str, CellValue | None]  # ref -> declared cached value


@dataclass(slots=True)
class _Ctx:
    before: Path
    after: Path
    ops: list[WriteCellOp | AppendRowOp]
    v: _Violations
    cached: _CacheMap
    date1904: bool = False


_OPS: TypeAdapter[list[ResolvedOp]] = TypeAdapter(list[ResolvedOp])
_VALUE: TypeAdapter[CellValue] = TypeAdapter(CellValue)


def _coerce(ops: Sequence[Any]) -> list[WriteCellOp | AppendRowOp]:
    out: list[WriteCellOp | AppendRowOp] = []
    for op in ops:
        out.append(op if isinstance(op, WriteCellOp | AppendRowOp) else _OPS.validate_python([op])[0])
    return out


def _norm_ref(ref: str) -> str:
    r, c = parse_cell(ref)
    return cell_ref(r, c)


def _find_table(tables: Iterable[TableObject], sheet: str, name: str) -> TableObject | None:
    hits = [
        t
        for t in tables
        if t.sheet == sheet and name.casefold() in (t.name.casefold(), t.display_name.casefold())
    ]
    return hits[0] if len(hits) == 1 else None


def _build_plan(
    ctx: _Ctx,
    sheet: str,
    part: str,
    sx: _SheetXml,
    br: Mapping[str, ReadCell],
    tables: list[TableObject],
    table_rows: dict[str, list[int]],
) -> _SheetPlan:
    v = ctx.v
    plan = _SheetPlan(sheet, part, {}, {}, set(), {})
    for op in ctx.ops:
        if op.sheet != sheet:
            continue
        if isinstance(op, WriteCellOp):
            try:
                ref = _norm_ref(op.cell)
            except ValueError:
                v.add("missing_cell", part=part, expected=f"cell {op.cell!r}", actual="not a cell reference")
                continue
            row, col = parse_cell(ref)
            b = br.get(ref)
            if b is not None:
                style = b.style_index
            else:
                rel = sx.rows.get(row)
                if rel is not None and _truthy(rel.get("customFormat")) and (rel.get("s") or "").isdigit():
                    style = int(rel.get("s"))
                else:
                    style = _col_style(sx, col)
            plan.expect[ref] = _Expect("value", style, value=op.value, op_index=op.op_index)
            plan.write_rows.add(row)
            continue
        # append_row
        row = op.row
        c_lo, c_hi = 1, _MAX_COL
        table = None
        if op.table_object is not None:
            table = _find_table(tables, sheet, op.table_object)
            if table is None:
                v.add(
                    "part_changed",
                    part=part,
                    expected=f"table {op.table_object} on {sheet}",
                    actual="no such table in the original workbook",
                )
                continue
            _r1, c_lo, _r2, c_hi = parse_range(table.ref)
            table_rows.setdefault(table.part or "", []).append(row)
        style_cells: dict[int, tuple[int, str | None, bool]] = {}  # col -> (style, r1c1, has formula)
        src = op.style_from_row
        if src in plan.appended:
            for ref, e in plan.expect.items():
                r, c = parse_cell(ref)
                if r == src and c_lo <= c <= c_hi:
                    style_cells[c] = (e.style, e.r1c1, e.kind == "formula")
        else:
            for rc in br.values():
                if rc.row == src and c_lo <= rc.col <= c_hi:
                    has_f = rc.formula is not None or rc.formula_kind is not None
                    style_cells[rc.col] = (rc.style_index, rc.formula_r1c1, has_f)
        inputs: dict[int, CellValue] = {}
        for rcell in op.cells:
            try:
                r, c = parse_cell(rcell.cell)
            except ValueError:
                continue
            if r != row:
                v.add(
                    "extra_cell",
                    sheet=sheet,
                    cell=_norm_ref(rcell.cell),
                    expected=f"a cell of appended row {row}",
                    actual="planned outside the row",
                )
                continue
            inputs[c] = rcell.value
        fcols: list[int] = []
        for fref in op.formula_cells:
            try:
                r, c = parse_cell(fref)
            except ValueError:
                continue
            if r == row:
                fcols.append(c)
        for c, value in inputs.items():
            style = style_cells[c][0] if c in style_cells else _col_style(sx, c)
            plan.expect[cell_ref(row, c)] = _Expect("value", style, value=value, op_index=op.op_index)
        for c in fcols:
            style = style_cells[c][0] if c in style_cells else 0
            r1c1: str | None = None
            known = False
            if c in style_cells and style_cells[c][2]:
                r1c1, known = style_cells[c][1], True
            elif table is not None:
                _tr1, tc1, _tr2, _tc2 = parse_range(table.ref)
                idx = c - tc1
                if 0 <= idx < len(table.columns):
                    calc = table.calculated_columns.get(table.columns[idx])
                    if calc:
                        origin = cell_ref(_tr1 + table.header_row_count, c)
                        try:
                            r1c1, known = to_r1c1(calc, origin), True
                        except Exception:
                            r1c1, known = None, True
            plan.expect[cell_ref(row, c)] = _Expect(
                "formula", style, r1c1=r1c1, has_formula_source=known, op_index=op.op_index
            )
        for c, (style, _r1c1, _has_f) in style_cells.items():
            ref = cell_ref(row, c)
            if ref not in plan.expect:
                plan.expect[ref] = _Expect("styled", style, op_index=op.op_index)
        plan.appended[row] = src
    for (sh, ref), value in ctx.cached.items():
        if sh == sheet:
            try:
                plan.cached[_norm_ref(ref)] = value
            except ValueError:
                v.add(
                    "missing_cell", part=part, expected=f"cached cell {ref!r}", actual="not a cell reference"
                )
    return plan


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def _check_archive(ctx: _Ctx, a: _Archive, b: _Archive, allowed: set[str]) -> None:
    v = ctx.v
    names_a = [m.name for m in a.order]
    names_b = [m.name for m in b.order]
    if set(names_a) != set(names_b):
        v.add("count_changed", part=None, expected=f"{len(names_a)} package parts", actual=f"{len(names_b)}")
        for n in sorted(set(names_a) - set(names_b)):
            v.add("part_changed", part=n, expected="present", actual="removed")
        for n in sorted(set(names_b) - set(names_a)):
            v.add("part_changed", part=n, expected="absent", actual="added")
    elif names_a != names_b or a.cd_names != b.cd_names:
        v.add("part_changed", part=None, expected="original member order", actual="members reordered")
    if a.prefix() != b.prefix():
        v.add("part_changed", part=None, expected="identical bytes before the first member", actual="changed")
    if _zero(a.eocd, (12, 20)) != _zero(b.eocd, (12, 20)):
        v.add("part_changed", part=None, expected="identical end of central directory", actual="changed")
    idx_b = {m.name: i for i, m in enumerate(b.order)}
    for i, ma in enumerate(a.order):
        j = idx_b.get(ma.name)
        if j is None:
            continue
        mb = b.order[j]
        if ma.name in allowed:
            # content may change: sizes, CRC and offset may differ, nothing else in the records
            n = len(ma.header)
            if len(mb.header) != n or _zero(ma.header, (14, 26)) != _zero(mb.header, (14, 26)):
                v.add("part_changed", part=ma.name, expected="unchanged local header", actual="changed")
            if _zero(ma.cd, (16, 28), (42, 46)) != _zero(mb.cd, (16, 28), (42, 46)):
                v.add("part_changed", part=ma.name, expected="unchanged directory record", actual="changed")
            continue
        ra, rb = a.record(i), b.record(j)
        if ra != rb:
            v.add("part_changed", part=ma.name, expected=f"record sha256 {_sha(ra)}", actual=_sha(rb))
        elif _zero(ma.cd, (42, 46)) != _zero(mb.cd, (42, 46)):
            v.add("part_changed", part=ma.name, expected="unchanged directory record", actual="changed")


def _check_workbook(ctx: _Ctx, part: str, raw_a: bytes, raw_b: bytes) -> None:
    ra, rb = _xml(raw_a, part), _xml(raw_b, part)
    ca = next((e for e in ra if _local(e) == "calcPr"), None)
    cb = next((e for e in rb if _local(e) == "calcPr"), None)
    xa, xb = copy.deepcopy(ra), copy.deepcopy(rb)
    for root in (xa, xb):
        for e in [e for e in root if _local(e) == "calcPr"]:
            root.remove(e)
    if _c14n(xa) != _c14n(xb):
        ctx.v.add("part_changed", part=part, expected="workbook unchanged outside calcPr", actual="changed")
    if cb is None or not _truthy(cb.get("fullCalcOnLoad")):
        ctx.v.add("part_changed", part=part, expected='calcPr fullCalcOnLoad="1"', actual="missing")
        return
    if ca is not None:
        aa = {k: x for k, x in ca.attrib.items() if k != "fullCalcOnLoad"}
        bb = {k: x for k, x in cb.attrib.items() if k != "fullCalcOnLoad"}
        if aa != bb or len(ca) != len(cb):
            ctx.v.add("part_changed", part=part, expected=f"calcPr {aa}", actual=f"calcPr {bb}")


def _check_shared_strings(
    ctx: _Ctx, part: str, raw_a: bytes, raw_b: bytes, planned_texts: set[str], new_refs: set[int]
) -> None:
    from desk.xlsx.reader import _rich_text  # the reader's own decoding of <si> text

    ra, rb = _xml(raw_a, part), _xml(raw_b, part)
    sa = [e for e in ra if _local(e) == "si"]
    sb = [e for e in rb if _local(e) == "si"]
    if len(sb) < len(sa):
        ctx.v.add("count_changed", part=part, expected=f">= {len(sa)} shared strings", actual=len(sb))
        return
    for i, (x, y) in enumerate(zip(sa, sb, strict=False)):
        if _c14n(x) != _c14n(y):
            ctx.v.add(
                "part_changed",
                part=part,
                expected=f"shared string {i}: {_rich_text(x)!r}",
                actual=repr(_rich_text(y)),
            )
            if ctx.v.total > MAX_VIOLATIONS:
                return
    xa, xb = copy.deepcopy(ra), copy.deepcopy(rb)
    for root in (xa, xb):
        for e in [e for e in root if _local(e) == "si"]:
            root.remove(e)
        root.attrib.pop("count", None)
        root.attrib.pop("uniqueCount", None)
    if _c14n(xa) != _c14n(xb):
        ctx.v.add(
            "part_changed", part=part, expected="shared strings unchanged besides entries", actual="changed"
        )
    for i in range(len(sa), len(sb)):
        el = sb[i]
        kids = [_local(k) for k in el]
        text = _rich_text(el)
        if kids != ["t"] or text not in planned_texts:
            ctx.v.add(
                "part_changed",
                part=part,
                expected="new shared strings only for planned text values",
                actual=f"entry {i}: {text!r}",
            )
        elif i not in new_refs:
            ctx.v.add(
                "part_changed",
                part=part,
                expected="every new shared string used by a planned cell",
                actual=f"entry {i}: {text!r} unused",
            )
    uc = rb.get("uniqueCount")
    if uc is not None and ra.get("uniqueCount") is not None and uc != str(len(sb)):
        ctx.v.add("count_changed", part=part, expected=f"uniqueCount={len(sb)}", actual=f"uniqueCount={uc}")


def _check_table(ctx: _Ctx, part: str, raw_a: bytes, raw_b: bytes, rows: list[int]) -> None:
    ra, rb = _xml(raw_a, part), _xml(raw_b, part)
    try:
        r1, c1, r2, c2 = parse_range(ra.get("ref") or "")
    except ValueError:
        ctx.v.add("part_changed", part=part, expected="a table with a ref", actual=ra.get("ref"))
        return
    want_r2 = max([r2, *rows]) if rows else r2
    if sorted(rows) != list(range(r2 + 1, r2 + 1 + len(rows))):
        ctx.v.add(
            "part_changed",
            part=part,
            expected=f"appended rows directly below {ra.get('ref')}",
            actual=f"rows {sorted(rows)}",
        )
    want = cell_ref(r1, c1) + ":" + cell_ref(want_r2, c2)
    got = (rb.get("ref") or "").replace("$", "")
    if got != want:
        ctx.v.add("part_changed", part=part, expected=f"table ref {want}", actual=got or "none")
    fa, fb = _child(ra, "autoFilter"), _child(rb, "autoFilter")
    if fb is not None and fa is not None and (fb.get("ref") or "").replace("$", "") != want:
        ctx.v.add("part_changed", part=part, expected=f"autoFilter ref {want}", actual=fb.get("ref"))
    xa, xb = copy.deepcopy(ra), copy.deepcopy(rb)
    for root in (xa, xb):
        root.attrib.pop("ref", None)
        f = _child(root, "autoFilter")
        if f is not None:
            f.attrib.pop("ref", None)
    if _c14n(xa) != _c14n(xb):
        ctx.v.add("part_changed", part=part, expected="table unchanged besides its ref", actual="changed")


def _dimension_ok(before: str | None, after: str | None, touched: Iterable[str], had_rows: bool) -> bool:
    if before == after:
        return True
    if before is None or after is None:
        return False
    try:
        r1, c1, r2, c2 = parse_range(before)
        cells = [parse_cell(t) for t in touched]
    except ValueError:
        return False
    if not cells:
        return False
    rs = [r for r, _ in cells]
    cs = [c for _, c in cells]
    grown = (min([r1, *rs]), min([c1, *cs]), max([r2, *rs]), max([c2, *cs]))
    fresh = (min(rs), min(cs), max(rs), max(cs))
    try:
        got = parse_range(after)
    except ValueError:
        return False
    return got == grown or (not had_rows and (r1, c1, r2, c2) == (1, 1, 1, 1) and got == fresh)


def _classify(b_el: Any, a_el: Any) -> str:
    fb, fa = _child(b_el, "f"), _child(a_el, "f")
    if (fb is None) != (fa is None) or (fb is not None and _c14n(fb) != _c14n(fa)):
        return "formula_changed"
    if (b_el.get("s") or "0") != (a_el.get("s") or "0"):
        return "style_changed"
    return "extra_cell"


def _check_sheet(
    ctx: _Ctx,
    plan: _SheetPlan,
    sa: _SheetXml,
    sb: _SheetXml,
    br: Mapping[str, ReadCell],
    ar: Mapping[str, ReadCell],
) -> tuple[int, int, int]:
    """Cell-level proof of one rewritten worksheet; returns the expected (cells, formulas, errors) delta."""
    v, name, part = ctx.v, plan.name, plan.part
    # structure outside sheetData
    xa, xb = copy.deepcopy(sa.root), copy.deepcopy(sb.root)
    for root in (xa, xb):
        for e in root:
            if _local(e) == "sheetData":
                for ch in list(e):
                    e.remove(ch)
                e.text = None
            elif _local(e) == "dimension":
                e.attrib.pop("ref", None)
    if _c14n(xa) != _c14n(xb):
        v.add("part_changed", part=part, expected="worksheet unchanged outside its cells", actual="changed")
    touched = set(plan.expect)
    if not _dimension_ok(sa.dimension, sb.dimension, touched, bool(sa.rows)):
        v.add(
            "part_changed",
            part=part,
            expected=f"dimension {sa.dimension} grown to the plan",
            actual=sb.dimension,
        )
    # rows
    for r in sorted(set(sa.rows) | set(sb.rows)):
        ra, rb = sa.rows.get(r), sb.rows.get(r)
        if rb is None:
            v.add("missing_cell", part=part, expected=f"row {r}", actual="row removed")
            continue
        aa = dict(rb.attrib)
        aa.pop("r", None)
        if r in plan.appended:
            style_row = plan.appended[r]
            src = sa.rows.get(style_row)
            if style_row in plan.appended:
                src = sb.rows.get(style_row)
            src_attrs = dict(src.attrib) if src is not None else {}
            for k, x in aa.items():
                if k != "spans" and src_attrs.get(k) != x:
                    v.add(
                        "style_changed",
                        part=part,
                        expected=f"row {r} {k}={src_attrs.get(k)!r} (style row {style_row})",
                        actual=f"{k}={x!r}",
                    )
            continue
        if ra is None:
            if r not in plan.write_rows:
                v.add("extra_cell", part=part, expected=f"no row {r}", actual="row added")
            elif set(aa) - {"spans"}:
                v.add("style_changed", part=part, expected=f"new row {r} without attributes", actual=str(aa))
            continue
        ba = dict(ra.attrib)
        ba.pop("r", None)
        if r in plan.write_rows:
            ba.pop("spans", None)
            aa.pop("spans", None)
        if ba != aa:
            v.add("style_changed", part=part, expected=f"row {r} attributes {ba}", actual=str(aa))
    # cells
    d_cells = d_formulas = d_errors = 0
    refs = set(sa.cells) | set(sb.cells) | set(plan.expect) | set(plan.cached)

    def order(ref: str) -> tuple[int, int]:
        return parse_cell(ref)

    for ref in sorted(refs, key=order):
        if v.total > MAX_VIOLATIONS:
            break
        row = parse_cell(ref)[0]
        exp = plan.expect.get(ref)
        b, a = br.get(ref), ar.get(ref)
        b_el, a_el = sa.cells.get(ref), sb.cells.get(ref)
        if exp is None and ref not in plan.cached:
            if b_el is None:
                v.add("extra_cell", sheet=name, cell=ref, expected="absent", actual=_cell_text(a))
            elif a_el is None:
                if not (row in plan.appended and not _counted(b)):
                    v.add("missing_cell", sheet=name, cell=ref, expected=_cell_text(b), actual="absent")
            elif _c14n(b_el) != _c14n(a_el):
                kind = _classify(b_el, a_el)
                if kind == "formula_changed":
                    exp_t = b.formula if b is not None else None
                    act_t = a.formula if a is not None else None
                elif kind == "style_changed":
                    exp_t, act_t = b_el.get("s") or "0", a_el.get("s") or "0"
                else:
                    exp_t, act_t = _cell_text(b), _cell_text(a)
                v.add(kind, sheet=name, cell=ref, expected=exp_t, actual=act_t)
            elif b is not None and a is not None and (b.formula, b.array_ref) != (a.formula, a.array_ref):
                # same XML, different meaning: a shared-formula master or an array range changed
                v.add("formula_changed", sheet=name, cell=ref, expected=b.formula, actual=a.formula)
            continue
        if a is None:
            v.add("missing_cell", sheet=name, cell=ref, expected="a planned cell", actual="absent")
            continue
        cached_declared = ref in plan.cached
        cached_value = plan.cached.get(ref)
        if exp is None:
            # an existing formula cell whose cached value was injected
            if b is None or b_el is None or _child(b_el, "f") is None:
                v.add("extra_cell", sheet=name, cell=ref, expected="a formula cell", actual=_cell_text(a))
                continue
            fb, fa = _child(b_el, "f"), _child(a_el, "f") if a_el is not None else None
            if fa is None or _c14n(fb) != _c14n(fa):
                v.add("formula_changed", sheet=name, cell=ref, expected=b.formula, actual=a.formula)
            if a.style_index != b.style_index:
                v.add("style_changed", sheet=name, cell=ref, expected=b.style_index, actual=a.style_index)
            if not _matches(a, cached_value, ctx.date1904, lenient_date=True):
                v.add(
                    "value_mismatch",
                    sheet=name,
                    cell=ref,
                    expected=_value_text(cached_value),
                    actual=_cell_text(a),
                )
            d_errors += (a.type == "e") - (b.type == "e")
            continue
        if b is not None and (b.formula is not None or b.formula_kind is not None):
            v.add("formula_changed", sheet=name, cell=ref, expected=b.formula, actual=a.formula or "removed")
        if a.style_index != exp.style:
            v.add("style_changed", sheet=name, cell=ref, expected=exp.style, actual=a.style_index)
        if exp.kind == "value":
            if cached_declared:
                v.add(
                    "value_mismatch",
                    sheet=name,
                    cell=ref,
                    expected="a formula cell",
                    actual="a planned value",
                )
            if a.formula is not None or a.formula_kind is not None:
                v.add("formula_changed", sheet=name, cell=ref, expected="no formula", actual=a.formula)
            elif not _matches(a, exp.value, ctx.date1904):
                v.add(
                    "value_mismatch",
                    sheet=name,
                    cell=ref,
                    expected=_value_text(exp.value),
                    actual=_cell_text(a),
                )
            now_counted = not isinstance(exp.value, EmptyValue)
            d_cells += now_counted - _counted(b)
            d_errors += isinstance(exp.value, ErrorValue) - (b is not None and b.type == "e")
        elif exp.kind == "formula":
            if a.formula is None or a.formula_kind != "normal":
                v.add(
                    "formula_changed",
                    sheet=name,
                    cell=ref,
                    expected=exp.r1c1 or "a filled-down formula",
                    actual=a.formula or "no formula",
                )
            elif not exp.has_formula_source:
                v.add(
                    "formula_changed",
                    sheet=name,
                    cell=ref,
                    expected="no formula (nothing to fill down from)",
                    actual=a.formula,
                )
            elif exp.r1c1 is not None and a.formula_r1c1 != exp.r1c1:
                v.add("formula_changed", sheet=name, cell=ref, expected=exp.r1c1, actual=a.formula_r1c1)
            if not _matches(a, cached_value if cached_declared else None, ctx.date1904, lenient_date=True):
                v.add(
                    "value_mismatch",
                    sheet=name,
                    cell=ref,
                    expected=_value_text(cached_value) if cached_declared else "no cached value",
                    actual=_cell_text(a),
                )
            d_cells += 1 - _counted(b)
            d_formulas += 1
            d_errors += (a.type == "e") - (b is not None and b.type == "e")
        else:  # styled empty cell of an appended row
            if cached_declared:
                v.add(
                    "value_mismatch", sheet=name, cell=ref, expected="a formula cell", actual="styled empty"
                )
            if a.formula is not None or a.type != "empty":
                v.add("extra_cell", sheet=name, cell=ref, expected="styled empty cell", actual=_cell_text(a))
            d_cells -= _counted(b)
            d_errors -= b is not None and b.type == "e"
    return d_cells, d_formulas, d_errors


def _check_calc_chain(
    ctx: _Ctx, pkg_after: Any, wb_part: str, plans: Mapping[str, _SheetPlan], reads: Mapping[str, Any]
) -> None:
    chain = next((r.target for r in pkg_after.rels(wb_part) if r.type == "calcChain"), None)
    if not chain or not pkg_after.has(chain):
        return
    root = _xml(pkg_after.read(wb_part), wb_part)
    ids: dict[str, str] = {}
    for el in root:
        if _local(el) == "sheets":
            for sh in el:
                if _local(sh) == "sheet" and sh.get("sheetId"):
                    ids[sh.get("sheetId")] = sh.get("name") or ""
    croot = _xml(pkg_after.read(chain), chain)
    current = None
    for c in croot:
        if _local(c) != "c":
            continue
        current = c.get("i") or current
        sheet = ids.get(current or "")
        if sheet not in plans:
            continue
        try:
            ref = _norm_ref(c.get("r") or "")
        except ValueError:
            continue
        a = reads[sheet].get(ref)
        if a is None or (a.formula is None and a.formula_kind is None):
            ctx.v.add(
                "formula_changed",
                sheet=sheet,
                cell=ref,
                expected="a formula cell (calcChain entry)",
                actual=_cell_text(a),
            )


_COUNT_FIELDS = (
    "merges",
    "validations",
    "conditional_formats",
    "tables",
    "charts",
    "pivots",
    "images",
    "comments",
    "hyperlinks",
)


def _check_counts(
    ctx: _Ctx, sheet_parts: Mapping[str, str], deltas: Mapping[str, tuple[int, int, int]]
) -> None:
    v = ctx.v
    fa, fb = fingerprint(ctx.before), fingerprint(ctx.after)
    for f in ("defined_names", "external_links", "has_macros", "workbook_protected"):
        if getattr(fa, f) != getattr(fb, f):
            v.add(
                "count_changed", part=None, expected=f"{f}={getattr(fa, f)}", actual=f"{f}={getattr(fb, f)}"
            )
    sa = {s.sheet: s for s in fa.sheets}
    sb = {s.sheet: s for s in fb.sheets}
    if list(sa) != list(sb):
        v.add("count_changed", part=None, expected=f"sheets {list(sa)}", actual=f"sheets {list(sb)}")
    for name, x in sa.items():
        y = sb.get(name)
        if y is None:
            continue
        part = sheet_parts.get(name)
        dc, df, de = deltas.get(name, (0, 0, 0))
        for f in _COUNT_FIELDS:
            if getattr(x, f) != getattr(y, f):
                v.add(
                    "count_changed", part=part, expected=f"{name} {f}={getattr(x, f)}", actual=getattr(y, f)
                )
        for f, d in (("cells", dc), ("formulas", df), ("errors", de)):
            want = getattr(x, f) + d
            if getattr(y, f) != want:
                v.add("count_changed", part=part, expected=f"{name} {f}={want}", actual=getattr(y, f))


def _check_report(
    ctx: _Ctx,
    report: PatchReport,
    after_bytes: bytes,
    changed: set[str],
    styled: set[tuple[str, str]],
) -> None:
    v = ctx.v
    if report.output_sha256 != _sha(after_bytes):
        v.add(
            "part_changed",
            part=None,
            expected=f"file sha256 {report.output_sha256}",
            actual=_sha(after_bytes),
        )
    claimed = set(report.parts_changed)
    for p in sorted(claimed ^ changed):
        v.add(
            "part_changed",
            part=p,
            expected="listed as changed" if p in changed else "unchanged (listed as changed)",
            actual="changed" if p in changed else "unchanged",
        )
    claimed_styled = getattr(report, "cells_styled", None)
    if claimed_styled is None:
        return
    got: set[tuple[str, str]] = set()
    for item in claimed_styled:
        if isinstance(item, CellAddress):
            got.add((item.sheet, _norm_ref(item.cell)))
        elif isinstance(item, tuple):
            got.add((item[0], _norm_ref(item[1])))
        else:  # a bare CellRef: only meaningful with one touched sheet
            sheets = {s for s, _ in styled} or {op.sheet for op in ctx.ops}
            for s in sheets:
                got.add((s, _norm_ref(str(item))))
    for s, r in sorted(got - styled):
        v.add(
            "extra_cell", sheet=s, cell=r, expected="not a styled cell of an appended row", actual="reported"
        )
    for s, r in sorted(styled - got):
        v.add("missing_cell", sheet=s, cell=r, expected="reported as styled", actual="not reported")


# ---------------------------------------------------------------------------
# prove
# ---------------------------------------------------------------------------


def prove(
    before: Path | str,
    after: Path | str,
    resolved_ops: Sequence[ResolvedOp],
    *,
    file_id: str | None = None,
    cached_values: _CacheMap | None = None,
    report: PatchReport | None = None,
) -> Proof:
    """Prove that ``after`` is ``before`` with exactly ``resolved_ops`` applied (and nothing else).

    ``file_id`` names the workbook in violations when ``resolved_ops`` is empty. ``cached_values``
    lists formula cells whose cached values were injected after the patch, ``(sheet, ref) -> value``
    (``None``: no cached value). ``report`` is the patcher's report, cross-checked when given.
    Never raises for a bad ``after`` file: every problem is a violation.
    """
    before, after = Path(before), Path(after)
    ops = _coerce(resolved_ops)
    ids = {op.file_id for op in ops}
    if len(ids) > 1:
        raise ValueError("operations name more than one workbook")
    fid = ids.pop() if ids else (file_id or UNKNOWN_FILE_ID)
    cached: dict[tuple[str, str], CellValue | None] = {}
    for key, value in (cached_values or {}).items():
        cached[key] = (
            None
            if value is None
            else value
            if isinstance(
                value, EmptyValue | NumberValue | TextValue | BoolValue | DateCellValue | ErrorValue
            )
            else _VALUE.validate_python(value)
        )
    v = _Violations(fid)
    ctx = _Ctx(before, after, ops, v, cached)
    try:
        _prove(ctx, report)
    except _Stop as exc:
        v.add("part_changed", part=None, expected="a readable workbook", actual=str(exc))
    except DeskError as exc:
        v.add("part_changed", part=None, expected="a readable workbook", actual=exc.reason.message)
    except Exception as exc:  # a proof that cannot finish fails closed (zlib, zipfile, lxml, ...)
        v.add(
            "part_changed", part=None, expected="a readable workbook", actual=f"{type(exc).__name__}: {exc}"
        )
    return Proof(ok=v.total == 0, violations=v.items)


def _prove(ctx: _Ctx, report: PatchReport | None) -> None:
    v = ctx.v
    data_a, data_b = ctx.before.read_bytes(), ctx.after.read_bytes()
    try:
        arc_a = _archive(data_a)
    except _ZipError as exc:
        raise _Stop(f"original archive unreadable: {exc}") from exc
    try:
        arc_b = _archive(data_b)
    except _ZipError as exc:
        raise _Stop(f"result archive unreadable: {exc}") from exc

    details = read_details(ctx.before)
    ctx.date1904 = details.date1904
    sheet_parts = {d.info.name: d.info.part for d in details.sheets if d.kind == "worksheet" and d.info.part}
    tables = list(details.structure.table_objects)
    pkg_a = open_package(ctx.before)
    try:
        wb_part = next(
            (r.target for r in pkg_a.rels("") if r.type == "officeDocument" and not r.external), ""
        )
        sst_part = next((r.target for r in pkg_a.rels(wb_part) if r.type == "sharedStrings"), None)
    finally:
        pkg_a.close()

    touched = {op.sheet for op in ctx.ops} | {s for s, _ in ctx.cached}
    for s in sorted(touched):
        if s not in sheet_parts:
            v.add("part_changed", part=None, expected=f"worksheet {s}", actual="no such worksheet")
    touched &= set(sheet_parts)
    allowed: set[str] = {sheet_parts[s] for s in touched}
    if ctx.ops:
        allowed.add(wb_part)
        if sst_part:
            allowed.add(sst_part)
    for op in ctx.ops:
        if isinstance(op, AppendRowOp) and op.table_object is not None:
            t = _find_table(tables, op.sheet, op.table_object)
            if t is not None and t.part:
                allowed.add(t.part)

    _check_archive(ctx, arc_a, arc_b, allowed)

    pkg_a, pkg_b = open_package(ctx.before), open_package(ctx.after)
    try:
        names_b = set(pkg_b.names())
        contents: dict[str, tuple[bytes, bytes]] = {}
        for name in sorted(allowed):
            if pkg_a.has(name) and name in names_b:
                contents[name] = (pkg_a.read(name), pkg_b.read(name))
        changed = {n for n, (x, y) in contents.items() if x != y}

        # worksheets: plans and cell-level proof
        reads_b: dict[str, dict[str, ReadCell]] = {}
        plans: dict[str, _SheetPlan] = {}
        deltas: dict[str, tuple[int, int, int]] = {}
        table_rows: dict[str, list[int]] = {}
        styled: set[tuple[str, str]] = set()
        planned_texts: set[str] = set()
        planned_text_cells: list[tuple[str, str]] = []
        for s in sorted(touched):
            part = sheet_parts[s]
            raw_a, raw_b = contents.get(part, (b"", b""))
            sx_a = _sheet_xml(raw_a, part)
            br = {c.ref: c for c in read_cells(ctx.before, [s], include_empty=True, ranges=False)}
            plan = _build_plan(ctx, s, part, sx_a, br, tables, table_rows)
            plans[s] = plan
            for ref, e in plan.expect.items():
                if e.kind == "styled":
                    styled.add((s, ref))
                if e.kind == "value" and isinstance(e.value, TextValue):
                    planned_texts.add(e.value.value)
                    planned_text_cells.append((s, ref))
            ar = {c.ref: c for c in read_cells(ctx.after, [s], include_empty=True, ranges=False)}
            reads_b[s] = ar
            if part not in changed and not plan.expect and not plan.cached:
                continue
            sx_b = sx_a if raw_a == raw_b else _sheet_xml(raw_b, part)
            deltas[s] = _check_sheet(ctx, plan, sx_a, sx_b, br, ar)
            if v.total > MAX_VIOLATIONS:
                return

        # worksheets the plan does not touch but that changed: name the cells (already a violation)
        flagged = {x.part for x in v.items if x.kind == "part_changed"}
        for s, part in sheet_parts.items():
            if s in touched or part not in flagged or not pkg_a.has(part) or part not in names_b:
                continue
            raw_a, raw_b = pkg_a.read(part), pkg_b.read(part)
            if raw_a == raw_b:
                continue
            empty = _SheetPlan(s, part, {}, {}, set(), {})
            br = {c.ref: c for c in read_cells(ctx.before, [s], include_empty=True, ranges=False)}
            ar = {c.ref: c for c in read_cells(ctx.after, [s], include_empty=True, ranges=False)}
            _check_sheet(ctx, empty, _sheet_xml(raw_a, part), _sheet_xml(raw_b, part), br, ar)
            if v.total > MAX_VIOLATIONS:
                return

        # workbook part
        if wb_part in contents and (ctx.ops or wb_part in changed):
            _check_workbook(ctx, wb_part, *contents[wb_part])

        # shared strings
        if sst_part and sst_part in changed:
            new_refs: set[int] = set()
            after_sheets: dict[str, _SheetXml] = {}
            for s, ref in planned_text_cells:
                if s not in after_sheets:
                    after_sheets[s] = _sheet_xml(contents[sheet_parts[s]][1], sheet_parts[s])
                el = after_sheets[s].cells.get(ref)
                if el is not None and el.get("t") == "s":
                    vv = _child(el, "v")
                    if vv is not None and (vv.text or "").strip().isdigit():
                        new_refs.add(int(vv.text.strip()))
            _check_shared_strings(ctx, sst_part, *contents[sst_part], planned_texts, new_refs)

        # tables
        for t in tables:
            if not t.part or t.part not in allowed:
                continue
            rows = table_rows.get(t.part, [])
            if t.part in contents and (rows or t.part in changed):
                _check_table(ctx, t.part, *contents[t.part], rows)

        _check_calc_chain(ctx, pkg_b, wb_part, plans, reads_b)
    finally:
        pkg_a.close()
        pkg_b.close()

    _check_counts(ctx, sheet_parts, deltas)
    if report is not None:
        _check_report(ctx, report, data_b, changed, styled)


# ---------------------------------------------------------------------------
# self_test
# ---------------------------------------------------------------------------


def _step(ok: bool, detail: str | None = None) -> SelfTestStep:
    return SelfTestStep(ok=ok, detail=None if ok else _clip(detail or "failed", 1000))


def _summary(p: Proof) -> str:
    parts = []
    for x in p.violations[:5]:
        where = x.address.cell if x.address else x.part or ""
        parts.append(f"{x.kind} {where} expected {x.expected} got {x.actual}".strip())
    more = f" (+{len(p.violations) - 5} more)" if len(p.violations) > 5 else ""
    return "; ".join(parts) + more


def _candidates(path: Path) -> list[ReadCell]:
    nums: list[ReadCell] = []
    texts: list[ReadCell] = []
    for c in read_cells(path, r1c1=False, ranges=True):
        if c.formula is not None or c.formula_kind is not None or c.array_ref is not None:
            continue
        if c.merged_in is not None and not c.merged_in.startswith(c.ref + ":"):
            continue
        if c.type == "n" and isinstance(c.value, Decimal):
            nums.append(c)
        elif c.type == "s" and isinstance(c.value, str) and c.value:
            texts.append(c)
        if len(nums) >= 40:
            break
    return nums + texts[:20]


def _bumped(c: ReadCell) -> CellValue:
    if c.type == "n" and isinstance(c.value, Decimal):
        n = c.value + 1
        if len(n.normalize().as_tuple().digits) > 15:
            n = Decimal(1) if c.value != 1 else Decimal(2)
        return NumberValue(type="number", value=n)
    text = str(c.value)
    return TextValue(type="text", value=(text + " ۱") if len(text) < 32000 else "x")


def self_test(path: Path | str, *, file_id: str = SELF_TEST_FILE_ID) -> PatchSelfTest:
    """Engine self-test for onboarding: a no-op patch and a reversible patch must both pass the proof.

    The reversible patch changes one input cell (a number if there is one, else a text) and writes the
    original value back; each step must pass the proof, and the restored workbook must have the
    original content (X1 content fingerprint) and the original cell. Workbook part (``calcPr``) and
    shared-strings entries a text round trip appends are allowed to differ, as they would after any
    apply. Nothing is written next to ``path``: all copies live in a temporary directory.
    """
    from desk.xlsx.patcher import apply_cell_ops  # the patcher under test

    path = Path(path)
    suffix = path.suffix if path.suffix.lower() in (".xlsx", ".xlsm") else ".xlsx"
    with tempfile.TemporaryDirectory(prefix="desk-x5-") as tmp:
        work = Path(tmp)
        # 1. no-op patch
        try:
            out = work / ("noop" + suffix)
            apply_cell_ops(path, [], out, file_id=file_id)
            p = prove(path, out, [], file_id=file_id)
            if not p.ok:
                noop = _step(False, "no-op patch failed the proof: " + _summary(p))
            elif out.read_bytes() != path.read_bytes():
                noop = _step(False, "no-op patch did not copy the bytes")
            else:
                noop = _step(True)
        except (DeskError, OSError, ValueError) as exc:
            noop = _step(False, f"no-op patch failed: {exc}")

        # 2. reversible patch
        reversible = _step(False, "no input cell could be changed and restored")
        try:
            cands = _candidates(path)
            original_fp = content_fingerprint(path)
        except (DeskError, OSError, ValueError) as exc:
            return PatchSelfTest(noop=noop, reversible=_step(False, f"workbook unreadable: {exc}"))
        tried: list[str] = []
        for c in cands[:25]:
            fwd = WriteCellOp(
                kind="write_cell", file_id=file_id, sheet=c.sheet, cell=c.ref, value=_bumped(c), op_index=0
            )
            rev = fwd.model_copy(update={"value": to_cell_value(c)})
            p1, p2 = work / ("fwd" + suffix), work / ("rev" + suffix)
            try:
                apply_cell_ops(path, [fwd], p1)
            except DeskError:
                tried.append(f"{c.sheet}!{c.ref}")
                continue  # not an input cell for the patcher (locked, table header ...): try the next
            try:
                proof1 = prove(path, p1, [fwd])
                if not proof1.ok:
                    reversible = _step(False, f"forward patch of {c.sheet}!{c.ref}: {_summary(proof1)}")
                    break
                apply_cell_ops(p1, [rev], p2)
                proof2 = prove(p1, p2, [rev])
                if not proof2.ok:
                    reversible = _step(False, f"reverse patch of {c.sheet}!{c.ref}: {_summary(proof2)}")
                    break
                restored = next(
                    (x for x in read_cells(p2, [c.sheet], r1c1=False, ranges=False) if x.ref == c.ref), None
                )
                if content_fingerprint(p2) != original_fp:
                    reversible = _step(False, f"content not restored after {c.sheet}!{c.ref} round trip")
                elif (
                    restored is None
                    or to_cell_value(restored) != to_cell_value(c)
                    or restored.style_index != c.style_index
                ):
                    reversible = _step(False, f"{c.sheet}!{c.ref} not restored: {_cell_text(restored)}")
                else:
                    reversible = _step(True)
                break
            except (DeskError, OSError, ValueError) as exc:
                reversible = _step(False, f"round trip of {c.sheet}!{c.ref} failed: {exc}")
                break
        else:
            reversible = _fallback_round_trip(path, work, suffix, file_id, original_fp, tried)
    return PatchSelfTest(noop=noop, reversible=reversible)


def _fallback_round_trip(
    path: Path, work: Path, suffix: str, file_id: str, original_fp: Any, tried: list[str]
) -> SelfTestStep:
    """No existing input cell: write a number into an empty cell right of the used range and clear it."""
    from desk.xlsx.patcher import apply_cell_ops

    try:
        details = read_details(path)
    except (DeskError, OSError, ValueError) as exc:
        return _step(False, f"workbook unreadable: {exc}")
    for d in details.sheets:
        if d.kind != "worksheet" or d.info.protected:
            continue
        rng = d.info.used_range or "A1"
        try:
            _r1, _c1, _r2, c2 = parse_range(rng)
        except ValueError:
            c2 = 1
        if c2 + 2 > _MAX_COL:
            continue
        ref = cell_ref(1, c2 + 2)
        fwd = WriteCellOp(
            kind="write_cell",
            file_id=file_id,
            sheet=d.info.name,
            cell=ref,
            value=NumberValue(type="number", value=Decimal(1)),
            op_index=0,
        )
        rev = fwd.model_copy(update={"value": EmptyValue(type="empty")})
        p1, p2 = work / ("ffwd" + suffix), work / ("frev" + suffix)
        try:
            apply_cell_ops(path, [fwd], p1)
        except DeskError:
            continue
        try:
            proof1 = prove(path, p1, [fwd])
            if not proof1.ok:
                return _step(False, f"forward patch of {d.info.name}!{ref}: {_summary(proof1)}")
            apply_cell_ops(p1, [rev], p2)
            proof2 = prove(p1, p2, [rev])
            if not proof2.ok:
                return _step(False, f"reverse patch of {d.info.name}!{ref}: {_summary(proof2)}")
            if content_fingerprint(p2) != original_fp:
                return _step(False, f"content not restored after {d.info.name}!{ref} round trip")
            return _step(True)
        except (DeskError, OSError, ValueError) as exc:
            return _step(False, f"round trip of {d.info.name}!{ref} failed: {exc}")
    tried_s = ", ".join(tried[:10])
    return _step(
        False, "no input cell could be changed and restored" + (f" (tried {tried_s})" if tried else "")
    )


class PostApplyProver:
    """``desk.interfaces.Prover`` implementation (X5)."""

    def prove(
        self,
        before: Path,
        after: Path,
        resolved_ops: Sequence[ResolvedOp],
        *,
        file_id: str | None = None,
        cached_values: _CacheMap | None = None,
        report: PatchReport | None = None,
    ) -> Proof:
        return prove(before, after, resolved_ops, file_id=file_id, cached_values=cached_values, report=report)

    def self_test(self, path: Path) -> PatchSelfTest:
        return self_test(path)
