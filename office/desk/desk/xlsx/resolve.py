"""X6 operation resolver: turn bot operations addressed by meaning into the patcher's cell operations.

Bots address rows by table id and key map (``update_row``, ``append_rows``), never by cell
(DESIGN.md, "addressing by meaning"). ``resolve`` maps each operation of one workbook to the
``ResolvedOp`` list that X2 ``apply_cell_ops`` takes, using the workbook model (tables, columns, keys,
types, locales) and the cells of the base version. It never guesses: anything it cannot decide
becomes an ``OpIssue`` (a ``Reason``) and then nothing is resolved at all.

What it does
------------
- ``update_row``: finds the row whose primary (or a candidate) key equals ``op.key``, comparing N3
  match keys (Persian, Arabic and Latin digits, Arabic and Persian lookalike letters, half-spaces and
  invisible characters folded) and, for numeric key cells, numbers. No row is ``unknown_key``; more
  than one is ``duplicate_key``. Two stored keys that differ only by lookalike letters are a
  duplicate, not a choice. Changing a key column to a value another row already has is
  ``duplicate_key``.
- ``append_rows``: rows go to the next row of the table (``last_data_row + 1``, then one per row);
  styles come from the row above; every cell of the style row that holds a formula is listed in
  ``formula_cells`` so the patcher fills it down (X2's rule), and a value for such a column is
  ``formula_cell``. A calculated column whose last row holds a typed constant cannot be filled down and
  is ``calculated_column``. Rows below the table must be empty; a table with a totals row, an empty
  table, another table in the way or a protected sheet is ``op_not_allowed``. Required input columns
  must be given (``required_missing``).
- ``set_cell``: only outside tables (inside a table it is ``calculated_column`` for a calculated or
  mixed column, ``not_input_cell`` for header and totals rows, ``op_not_allowed`` for an input column:
  address the row by key). A formula cell is ``formula_cell``; a merged non-anchor cell is
  ``merged_non_anchor``; a missing sheet is ``missing_sheet``.
- Calculated and mixed columns are refused (``calculated_column``); unknown tables and columns are
  ``unknown_table`` / ``unknown_column``.
- Values are typed per column with N1-N3: amounts with unit and currency (fixed per column or per row
  through ``currency_column``; a Toman value into a Rial column, or the reverse, is ``unit_mismatch``;
  another currency is ``currency_mismatch``; an ambiguous ``ريال`` is ``currency_mismatch``), dates
  with the column's calendar and storage (serials get an ISO date; text dates are written in the
  column's calendar, digit set and the separator and field order of the column's own values; a date in
  another calendar is ``calendar_mismatch``; an undecidable one ``ambiguous_calendar``), identifiers
  (scheme checks for IBAN, card, Iranian national id, UAE TRN; digits must use the column's digit set:
  ``digit_set_mismatch``), integers, decimals, percentages, booleans and text. Unparseable values are
  ``unparseable_value``; a value of the wrong kind is ``type_mismatch``.
- Workbook gates: a read-only-for-AI model, a source that is not the model's version
  (``base_version_mismatch``), tables held for drift and, when asked, a model that is not confirmed.
- Every issue carries ``op_index``, ``column_id`` and ``address`` where they apply, plus
  ``params.table_id`` and ``params.row_key`` (the key as ``col=value; ...``) until the contract gives
  ``Reason`` its own fields (proposed in ``office/contracts/CHANGES.md``).
- Work is bounded by ``ResolveLimits`` (operations, rows, cells, table rows scanned, value length,
  issues). Each table is scanned once, whatever the number of operations on it.

Operations for other workbooks and file operations (``add_file``, ``move``, ``rename``, ``tag``,
``restore_file``) are not cell operations: they are skipped, and C1 calls ``resolve`` once per workbook.
Op indexes in results are always the index in the list passed in.

Not built: cell protection of individual cells on a protected sheet (it depends on the cell's style,
which a ``CellSource`` does not carry; the patcher refuses a locked cell with ``not_input_cell``),
merged and protection checks when no ``WorkbookDetails`` is passed, and status-domain checks (W2 rules
report an unknown status as a violation in the impact report).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, DivisionByZero, Inexact, InvalidOperation, localcontext
from pathlib import Path
from typing import Any

from desk.interfaces import CellRecord, CellSource
from desk.normalize import ids as _ids
from desk.normalize.chars import ARABIC_DIGITS, DIGIT_MAP, PERSIAN_DIGITS, digit_set
from desk.normalize.keys import match_key
from desk.normalize.numbers import parse_amount, parse_units
from desk.types import (
    AppendRowOp,
    AppendRowsOp,
    BoolValue,
    Calendar,
    CellAddress,
    CellValue,
    ColumnModel,
    ColumnType,
    DateCellValue,
    DigitSet,
    EmptyValue,
    NumberValue,
    OpResolution,
    ProposedValue,
    Reason,
    ReasonCode,
    ResolvedCell,
    ResolvedOp,
    SetCellOp,
    TableModel,
    TextValue,
    UpdateRowOp,
    WorkbookModel,
    WriteCellOp,
)

__all__ = [
    "ResolveLimits",
    "ResolveOptions",
    "Resolver",
    "iter_written_cells",
    "resolve",
    "resolve_path",
]

# ---------------------------------------------------------------------------
# Limits and options
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ResolveLimits:
    """Bounds on the work one ``resolve`` call does. Exceeding one is an issue, never a partial result."""

    max_ops: int = 2_000
    max_rows_per_op: int = 10_000
    max_rows_total: int = 50_000
    max_cells_total: int = 500_000
    max_table_rows: int = 1_048_576  # data rows scanned per table
    max_value_chars: int = 32_767  # Excel's cell text limit
    max_issues: int = 500


@dataclass(frozen=True, slots=True)
class ResolveOptions:
    """Policy switches. ``held_tables``: table ids held for drift (W9); ``require_confirmed_model``:
    refuse a model that is not ``confirmed``; ``locale_hint``: fa, ar or en for N1 (decimal slash)."""

    limits: ResolveLimits = field(default_factory=ResolveLimits)
    held_tables: frozenset[str] = frozenset()
    require_confirmed_model: bool = False
    locale_hint: str | None = None


DEFAULT_OPTIONS = ResolveOptions()

# ---------------------------------------------------------------------------
# A1 helpers
# ---------------------------------------------------------------------------

_CELL_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})$")
_RANGE_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?([0-9]{1,7}):\$?([A-Za-z]{1,3})\$?([0-9]{1,7})$")
MAX_ROW = 1_048_576


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def _col_letter(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _parse_cell(ref: str) -> tuple[int, int] | None:
    m = _CELL_RE.match(ref.strip())
    if not m:
        return None
    return _col_index(m.group(1)), int(m.group(2))


def _parse_range(text: str) -> tuple[int, int, int, int] | None:
    """(c1, r1, c2, r2) of an A1 range or single cell."""
    m = _RANGE_RE.match(text.strip())
    if m:
        c1, r1, c2, r2 = _col_index(m.group(1)), int(m.group(2)), _col_index(m.group(3)), int(m.group(4))
        return min(c1, c2), min(r1, r2), max(c1, c2), max(r1, r2)
    one = _parse_cell(text)
    if one:
        return one[0], one[1], one[0], one[1]
    return None


# ---------------------------------------------------------------------------
# Issues
# ---------------------------------------------------------------------------


def _key_text(key: Mapping[str, Any] | None) -> str | None:
    if not key:
        return None
    return "; ".join(f"{k}={v}" for k, v in key.items())[:500]


class _Issue(Exception):
    """A typed refusal for one value or operation; collected, never propagated out of ``resolve``."""

    def __init__(self, code: ReasonCode, message: str, **params: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.params = {
            k: v for k, v in params.items() if isinstance(v, str | int | float | bool) or v is None
        }


class _Collector:
    def __init__(self, file_id: str, limit: int) -> None:
        self.file_id = file_id
        self.limit = limit
        self.items: list[Reason] = []
        self.truncated = False

    def add(
        self,
        code: ReasonCode,
        message: str,
        *,
        op_index: int | None,
        table_id: str | None = None,
        key: Mapping[str, Any] | None = None,
        column_id: str | None = None,
        row_offset: int | None = None,
        sheet: str | None = None,
        cell: str | None = None,
        **params: Any,
    ) -> None:
        if len(self.items) >= self.limit:
            self.truncated = True
            return
        p: dict[str, Any] = {}
        if table_id is not None:
            p["table_id"] = table_id
        kt = _key_text(key)
        if kt is not None:
            p["row_key"] = kt
        for k, v in params.items():
            if isinstance(v, str | int | float | bool) or v is None:
                p[k] = v[:500] if isinstance(v, str) else v
        address = None
        if sheet is not None and cell is not None:
            try:
                address = CellAddress(file_id=self.file_id, sheet=sheet, cell=cell)
            except ValueError:
                address = None
        self.items.append(
            Reason(
                code=code,
                message=message[:2000],
                params=p,
                op_index=op_index,
                row_offset=row_offset,
                column_id=column_id,
                address=address,
            )
        )

    def add_issue(self, issue: _Issue, **where: Any) -> None:
        self.add(issue.code, issue.message, **where, **issue.params)


# ---------------------------------------------------------------------------
# Key matching
# ---------------------------------------------------------------------------

_PLAIN_NUMBER = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)$")
_Token = tuple[str, Any]


def _number_token(d: Decimal) -> _Token:
    try:
        n = d.normalize()
    except InvalidOperation:
        return ("s", str(d))
    if n == n.to_integral_value():
        n = n.quantize(Decimal(1))
    return ("n", n)


def _cell_token(rec: CellRecord | None) -> _Token | None:
    """Comparison token of a stored key cell, or None for an empty cell."""
    if rec is None or rec.value is None:
        return None
    v = rec.value
    if isinstance(v, bool):
        return ("b", v)
    if isinstance(v, Decimal):
        return _number_token(v)
    if isinstance(v, dt.datetime):
        return ("d", v.date() if v.time() == dt.time(0) else v)
    text = str(v)
    k = match_key(text)
    return ("s", k) if k else None


def _value_tokens(value: str | int) -> list[_Token]:
    """Every token a key value as written could equal: as text (folded) and, if numeric, as number."""
    if isinstance(value, bool):
        return [("b", value)]
    if isinstance(value, int):
        return [_number_token(Decimal(value)), ("s", match_key(str(value)))]
    out: list[_Token] = []
    k = match_key(value)
    if k:
        out.append(("s", k))
    ascii_text = value.translate(DIGIT_MAP).strip()
    if _PLAIN_NUMBER.match(ascii_text):
        with contextlib.suppress(InvalidOperation):
            out.append(_number_token(Decimal(ascii_text)))
    iso = _iso_date(ascii_text)
    if iso is not None:
        out.append(("d", iso))
    return out


# ---------------------------------------------------------------------------
# Value typing
# ---------------------------------------------------------------------------

_ISO_DATE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$")
_ISO_DATETIME = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?$")
_TEXT_DATE = re.compile(r"^([0-9]+)([/\-.])([0-9]+)\2([0-9]+)$")
_REFUSED_NUMBER_FLAGS = frozenset({"ambiguous_slash", "irregular_grouping"})
_IRR_UNITS = frozenset({"rial", "toman"})
_CURRENCY_ALIASES: dict[str, tuple[str, str | None]] = {
    "IRT": ("IRR", "toman"),
    "TOMAN": ("IRR", "toman"),
    "IRR": ("IRR", "rial"),
    "RIAL": ("IRR", "rial"),
}


def _iso_date(text: str) -> dt.date | None:
    m = _ISO_DATE.match(text)
    if not m or int(m.group(1)) < 1600:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _currency_of(text: str | None) -> tuple[str | None, str | None]:
    """(ISO currency, unit) of a currency cell such as USD, IRR, IRT, تومان or ریال."""
    if not text:
        return None, None
    t = text.strip()
    if t.upper() in _CURRENCY_ALIASES:
        return _CURRENCY_ALIASES[t.upper()]
    if re.fullmatch(r"[A-Za-z]{3}", t):
        return t.upper(), None
    u = parse_units(t, header=False)
    if u.currency or u.unit:
        if "ambiguous_currency" in u.flags:
            return None, u.unit
        return u.currency, u.unit
    return None, None


def _canonical_unit(unit: str | None, currency: str | None) -> str | None:
    """rial or toman for Iranian amounts, from the column's unit text or its currency."""
    if unit:
        u = unit.casefold()
        if "toman" in u or "تومان" in u or "تومن" in u:
            return "toman"
        if "rial" in u or "ریال" in u or "ريال" in u:
            return "rial"
    if currency == "IRR":
        return "rial"
    return None


def _decimal_div(a: Decimal, b: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.traps[Inexact] = True
        return a / b


@dataclass(slots=True)
class _ColumnFacts:
    """What the scan learned about a column (for text dates: the format of its own values)."""

    date_sample: str | None = None


@dataclass(slots=True)
class _RowContext:
    """Per-row facts typing needs: the row's currency text (given in the op or stored)."""

    values: dict[str, Any] = field(default_factory=dict)  # column id -> raw value given in the op
    stored: dict[str, CellRecord] = field(default_factory=dict)  # column id -> stored cell


class _Typer:
    def __init__(self, table: TableModel | None, options: ResolveOptions) -> None:
        self.table = table
        self.options = options
        self.columns = {c.id: c for c in table.columns} if table else {}

    # -- entry -------------------------------------------------------------
    def value(
        self, column: ColumnModel | None, pv: ProposedValue, row: _RowContext, facts: _ColumnFacts | None
    ) -> CellValue:
        raw = pv.value
        if raw is None:
            if column is not None and column.required:
                raise _Issue(ReasonCode.required_missing, f"{column.id} is required and cannot be cleared")
            return EmptyValue(type="empty")
        if isinstance(raw, str) and len(raw) > self.options.limits.max_value_chars:
            raise _Issue(ReasonCode.unparseable_value, "value longer than a cell can hold", length=len(raw))
        if column is None:
            return self._untyped(raw)
        t = column.type
        if t in (ColumnType.text, ColumnType.status):
            return self._text(raw)
        if t == ColumnType.identifier:
            return self._identifier(column, raw)
        if t == ColumnType.integer:
            return self._number(raw, integer=True)
        if t == ColumnType.decimal:
            return self._number(raw, integer=False)
        if t == ColumnType.percent:
            return self._percent(raw)
        if t == ColumnType.amount:
            return self._amount(column, raw, row)
        if t in (ColumnType.date, ColumnType.datetime):
            return self._date(column, raw, facts, with_time=t == ColumnType.datetime)
        if t == ColumnType.boolean:
            return self._boolean(raw)
        return self._untyped(raw)  # mixed, empty

    # -- kinds -------------------------------------------------------------
    @staticmethod
    def _untyped(raw: str | int | bool) -> CellValue:
        if isinstance(raw, bool):
            return BoolValue(type="bool", value=raw)
        if isinstance(raw, int):
            return NumberValue(type="number", value=Decimal(raw))
        return TextValue(type="text", value=raw)

    @staticmethod
    def _text(raw: str | int | bool) -> CellValue:
        if isinstance(raw, bool):
            raise _Issue(ReasonCode.type_mismatch, "a boolean is not text", given="bool")
        return TextValue(type="text", value=str(raw))

    def _identifier(self, column: ColumnModel, raw: str | int | bool) -> CellValue:
        if isinstance(raw, bool):
            raise _Issue(ReasonCode.type_mismatch, "a boolean is not an identifier", given="bool")
        text = str(raw)
        want = column.locale.digit_set
        have = digit_set(text)
        fixed = (DigitSet.ascii, DigitSet.persian, DigitSet.arabic_indic)
        if have != DigitSet.none and want in fixed and have != want:
            raise _Issue(
                ReasonCode.digit_set_mismatch,
                f"identifier written with {have.value} digits; the column stores {want.value} digits",
                given=have.value,
                expected=want.value,
            )
        scheme = column.identifier_scheme
        check = None
        if scheme == "iban":
            check = _ids.validate_iban(text)
        elif scheme == "card":
            check = _ids.validate_card(text)
        elif scheme == "ir_national_id":
            check = _ids.validate_ir_national_id(text)
        elif scheme == "uae_trn":
            check = _ids.validate_trn_format(text)
        if check is not None and not check.valid:
            raise _Issue(
                ReasonCode.unparseable_value,
                f"not a valid {scheme}",
                scheme=scheme,
                flags=",".join(check.flags),
            )
        return TextValue(type="text", value=text)

    def _parse_number(self, raw: str | int | bool) -> tuple[Decimal, Any]:
        if isinstance(raw, bool):
            raise _Issue(ReasonCode.type_mismatch, "a boolean is not a number", given="bool")
        if isinstance(raw, int):
            return Decimal(raw), None
        a = parse_amount(raw, None, self.options.locale_hint)
        if a.value is None:
            if "unit_conflict" in a.flags:
                raise _Issue(ReasonCode.unit_mismatch, "value names two units", flags=",".join(a.flags))
            raise _Issue(
                ReasonCode.unparseable_value, f"cannot read {raw!r} as a number", flags=",".join(a.flags)
            )
        bad = _REFUSED_NUMBER_FLAGS.intersection(a.flags)
        if bad:
            raise _Issue(
                ReasonCode.unparseable_value,
                f"{raw!r} is ambiguous ({', '.join(sorted(bad))}); write a plain decimal",
                flags=",".join(a.flags),
            )
        return Decimal(a.value), a

    def _number(self, raw: str | int | bool, *, integer: bool) -> CellValue:
        value, a = self._parse_number(raw)
        if a is not None and (a.unit is not None or a.currency is not None):
            raise _Issue(ReasonCode.type_mismatch, f"{raw!r} carries a unit; the column holds plain numbers")
        if integer and value != value.to_integral_value():
            raise _Issue(ReasonCode.type_mismatch, f"{raw!r} is not a whole number")
        return NumberValue(type="number", value=value)

    def _percent(self, raw: str | int | bool) -> CellValue:
        value, a = self._parse_number(raw)
        if a is not None and a.unit == "percent":
            value = _decimal_div(value, Decimal(100))
        elif a is not None and (a.unit is not None or a.currency is not None):
            raise _Issue(ReasonCode.unit_mismatch, f"{raw!r} carries a unit; the column holds percentages")
        return NumberValue(type="number", value=value)

    def _row_currency(self, column: ColumnModel, row: _RowContext) -> tuple[str | None, str | None]:
        loc = column.locale
        if loc.currency:
            return loc.currency, _canonical_unit(loc.unit, loc.currency)
        if loc.currency_column:
            if loc.currency_column in row.values:
                given = row.values[loc.currency_column]
                text = None if given is None else str(given)
            else:
                rec = row.stored.get(loc.currency_column)
                text = None if rec is None or rec.value is None else str(rec.value)
            cur, unit = _currency_of(text)
            return cur, _canonical_unit(unit, cur) if (unit or cur) else None
        return None, _canonical_unit(loc.unit, None)

    def _amount(self, column: ColumnModel, raw: str | int | bool, row: _RowContext) -> CellValue:
        value, a = self._parse_number(raw)
        if a is None or (a.unit is None and a.currency is None):
            return NumberValue(type="number", value=value)
        if a.unit == "percent":
            raise _Issue(ReasonCode.type_mismatch, f"{raw!r} is a percentage; the column holds amounts")
        col_cur, col_unit = self._row_currency(column, row)
        if "ambiguous_currency" in a.flags or (a.currency is None and a.unit == "riyal"):
            raise _Issue(
                ReasonCode.currency_mismatch,
                f"{raw!r} names an ambiguous currency (Iranian rial or a Gulf riyal)",
                expected=col_cur,
            )
        if col_cur is None:
            raise _Issue(
                ReasonCode.currency_mismatch,
                f"{raw!r} names a currency but the column's currency is not known; write the number alone",
                given=a.currency,
            )
        if a.currency is not None and a.currency != col_cur:
            raise _Issue(
                ReasonCode.currency_mismatch,
                f"{raw!r} is in {a.currency}; the column holds {col_cur}",
                given=a.currency,
                expected=col_cur,
            )
        given_unit = a.unit if a.unit in _IRR_UNITS else None
        if col_cur == "IRR" and given_unit is not None and given_unit != (col_unit or "rial"):
            raise _Issue(
                ReasonCode.unit_mismatch,
                f"{raw!r} is in {given_unit}; the column holds {col_unit or 'rial'} (a factor of ten)",
                given=given_unit,
                expected=col_unit or "rial",
            )
        divisor = Decimal(column.locale.multiplier)
        if col_unit == "toman":
            divisor *= 10
        try:
            stored = _decimal_div(value, divisor) if divisor != 1 else value
        except (Inexact, InvalidOperation, DivisionByZero) as exc:
            raise _Issue(
                ReasonCode.unparseable_value, f"{raw!r} does not divide into the column's unit"
            ) from exc
        return NumberValue(type="number", value=stored)

    @staticmethod
    def _boolean(raw: str | int | bool) -> CellValue:
        if isinstance(raw, bool):
            return BoolValue(type="bool", value=raw)
        if isinstance(raw, str) and raw.strip().casefold() in ("true", "false"):
            return BoolValue(type="bool", value=raw.strip().casefold() == "true")
        raise _Issue(ReasonCode.type_mismatch, f"{raw!r} is not true or false")

    def _date(
        self, column: ColumnModel, raw: str | int | bool, facts: _ColumnFacts | None, *, with_time: bool
    ) -> CellValue:
        if isinstance(raw, bool | int):
            raise _Issue(
                ReasonCode.type_mismatch, "dates are written as ISO text or in the column's calendar"
            )
        loc = column.locale
        cal = loc.calendar if loc.calendar not in (None, Calendar.unknown) else None
        ascii_text = raw.translate(DIGIT_MAP).strip()
        if with_time:
            m = _ISO_DATETIME.match(ascii_text)
            if m and int(m.group(1)) >= 1600:
                try:
                    stamp = dt.datetime(*(int(g) for g in m.groups() if g is not None))
                except ValueError as exc:
                    raise _Issue(ReasonCode.unparseable_value, f"{raw!r} is not a real date-time") from exc
                if loc.date_storage == "text":
                    raise _Issue(ReasonCode.type_mismatch, "the column stores dates as text without time")
                return DateCellValue(type="date", value=stamp.isoformat())
        iso = _iso_date(ascii_text)
        if iso is None:
            from desk.normalize.dates import parse_date

            dv = parse_date(raw, cal.value if cal else None)
            if "ambiguous_calendar" in dv.flags:
                raise _Issue(ReasonCode.ambiguous_calendar, f"{raw!r} could be Jalali or Hijri; write ISO")
            mismatch = "calendar_hint_conflict" in dv.flags or (
                cal is not None and dv.calendar not in (cal, Calendar.unknown)
            )
            if mismatch:
                raise _Issue(
                    ReasonCode.calendar_mismatch,
                    f"{raw!r} is not a {cal.value if cal else 'known'} date; "
                    "write ISO or the column's calendar",
                    given=dv.calendar.value,
                    expected=cal.value if cal else None,
                )
            if dv.iso is None:
                raise _Issue(
                    ReasonCode.unparseable_value, f"cannot read {raw!r} as a date", flags=",".join(dv.flags)
                )
            if "day_month_order_assumed" in dv.flags:
                raise _Issue(
                    ReasonCode.unparseable_value, f"{raw!r}: day and month order is ambiguous; write ISO"
                )
            if cal is None and dv.calendar != Calendar.gregorian:
                raise _Issue(ReasonCode.ambiguous_calendar, "the column's calendar is not known; write ISO")
            iso = dv.iso
        if loc.date_storage == "text":
            if cal is None:
                raise _Issue(
                    ReasonCode.ambiguous_calendar, "the column stores text dates in an unknown calendar"
                )
            return TextValue(type="text", value=self._render_text_date(iso, cal, loc, facts))
        return DateCellValue(type="date", value=iso.isoformat())

    @staticmethod
    def _render_text_date(iso: dt.date, cal: Calendar, loc: Any, facts: _ColumnFacts | None) -> str:
        from desk.normalize.dates import to_calendar

        try:
            y, m, d = to_calendar(iso, cal.value).split("/")
        except ValueError as exc:
            raise _Issue(
                ReasonCode.unparseable_value, f"{iso} cannot be written in the {cal.value} calendar"
            ) from exc
        sep, order, pad = "/", loc.date_order or "ymd", True
        sample = facts.date_sample if facts else None
        if sample:
            sm = _TEXT_DATE.match(sample.translate(DIGIT_MAP).strip())
            if sm:
                sep = sm.group(2)
                if loc.date_order is None:
                    order = "ymd" if len(sm.group(1)) == 4 else "dmy"
                inner = (sm.group(3), sm.group(4) if len(sm.group(1)) == 4 else sm.group(1))
                pad = any(len(g) == 2 and g.startswith("0") for g in inner) or all(len(g) == 2 for g in inner)
        if not pad:
            m, d = str(int(m)), str(int(d))
        parts = {"ymd": (y, m, d), "dmy": (d, m, y), "mdy": (m, d, y)}[order]
        text = sep.join(parts)
        if loc.digit_set == DigitSet.persian:
            text = text.translate(str.maketrans("0123456789", PERSIAN_DIGITS))
        elif loc.digit_set == DigitSet.arabic_indic:
            text = text.translate(str.maketrans("0123456789", ARABIC_DIGITS))
        return text


# ---------------------------------------------------------------------------
# Table scan
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _TableScan:
    """One pass over a table's data rows and the rows below it that appends need."""

    rows: dict[int, dict[int, CellRecord]] = field(default_factory=dict)  # row -> col -> cell
    below_nonempty: dict[int, str] = field(default_factory=dict)  # row -> first non-empty cell ref
    facts: dict[str, _ColumnFacts] = field(default_factory=dict)
    error: _Issue | None = None


def _scan_table(
    source: CellSource, table: TableModel, extra_rows: int, needed_cols: set[int], limits: ResolveLimits
) -> _TableScan:
    scan = _TableScan()
    rng = _parse_range(table.range)
    if rng is None:
        scan.error = _Issue(
            ReasonCode.unknown_table, f"table {table.id} has an unreadable range {table.range}"
        )
        return scan
    c1, _r1, c2, _r2 = rng
    first, last = table.first_data_row, table.last_data_row
    if last - first + 1 > limits.max_table_rows:
        scan.error = _Issue(
            ReasonCode.op_not_allowed,
            f"table {table.id} has more rows than the resolver scans ({limits.max_table_rows})",
            limit="max_table_rows",
        )
        return scan
    end = min(MAX_ROW, max(last, first - 1) + extra_rows)
    if end < first:
        return scan
    text_date_cols = {_col_index(c.letter): c.id for c in table.columns if c.locale.date_storage == "text"}
    a1 = f"{_col_letter(c1)}{first}:{_col_letter(c2)}{end}"
    try:
        for rec in source.cells(table.sheet, a1):
            if rec.row > last:
                if rec.value is not None or rec.formula is not None:
                    scan.below_nonempty.setdefault(rec.row, rec.ref)
                continue
            cid = text_date_cols.get(rec.col)
            if cid is not None and isinstance(rec.value, str):
                facts = scan.facts.setdefault(cid, _ColumnFacts())
                if facts.date_sample is None:
                    facts.date_sample = rec.value
            if rec.col in needed_cols or rec.row == last:
                scan.rows.setdefault(rec.row, {})[rec.col] = rec
    except Exception as exc:  # a reader refusal (missing sheet, unsafe package) is an issue, never a crash
        code = ReasonCode.missing_sheet if "sheet" in str(exc).lower() else ReasonCode.unknown_table
        scan.error = _Issue(code, f"cannot read table {table.id} on {table.sheet}: {exc}"[:500])
    return scan


# ---------------------------------------------------------------------------
# Resolver
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _Pending:
    """An update_row waiting for its table scan."""

    index: int
    op: UpdateRowOp
    table: TableModel
    key_cols: list[ColumnModel]
    targets: list[tuple[ColumnModel, ProposedValue]]


class Resolver:
    """Resolves the cell operations of one workbook. Use :func:`resolve`; the class keeps state per call."""

    def __init__(
        self,
        model: WorkbookModel,
        source: CellSource,
        *,
        details: Any | None = None,
        options: ResolveOptions | None = None,
    ) -> None:
        self.model = model
        self.source = source
        self.details = details
        self.options = options or DEFAULT_OPTIONS
        self.limits = self.options.limits
        self.file_id = model.file.file_id
        self.issues = _Collector(self.file_id, self.limits.max_issues)
        self.tables = {t.id: t for t in model.tables}
        self.rows_total = 0
        self.cells_total = 0
        self.written: dict[tuple[str, str], int] = {}  # (sheet, cell) -> op index that writes it
        self._merges: dict[str, list[tuple[int, int, int, int]]] = {}
        self._protected: dict[str, bool] = {s.name: s.protected for s in model.sheets}
        self._table_objects: dict[str, Any] = {}
        if details is not None:
            for sd in getattr(details, "sheets", ()):
                self._merges[sd.info.name] = [r for r in (_parse_range(m) for m in sd.merges) if r]
                self._protected[sd.info.name] = bool(sd.info.protected)
            for to in details.structure.table_objects:
                self._table_objects[to.name.casefold()] = to
        self._sheet_names: list[str] | None = None

    # -- helpers -------------------------------------------------------------
    def _sheets(self) -> list[str]:
        if self._sheet_names is None:
            try:
                self._sheet_names = list(self.source.sheet_names())
            except Exception:
                self._sheet_names = []
        return self._sheet_names

    def _merge_of(self, sheet: str, col: int, row: int) -> tuple[int, int, int, int] | None:
        for rg in self._merges.get(sheet, ()):
            if rg[0] <= col <= rg[2] and rg[1] <= row <= rg[3]:
                return rg
        return None

    def _claim(self, sheet: str, cell: str, index: int, **where: Any) -> bool:
        prev = self.written.get((sheet, cell))
        if prev is not None:
            self.issues.add(
                ReasonCode.op_not_allowed,
                f"{sheet}!{cell} is already written by operation {prev}; one change set writes a cell once",
                op_index=index,
                sheet=sheet,
                cell=cell,
                other_op_index=prev,
                **where,
            )
            return False
        self.written[(sheet, cell)] = index
        return True

    def _count(self, rows: int, cells: int, index: int, table_id: str | None) -> bool:
        self.rows_total += rows
        self.cells_total += cells
        if self.rows_total > self.limits.max_rows_total or self.cells_total > self.limits.max_cells_total:
            self.issues.add(
                ReasonCode.op_not_allowed,
                "change set is larger than the resolver accepts in one call",
                op_index=index,
                table_id=table_id,
                limit="max_rows_total" if self.rows_total > self.limits.max_rows_total else "max_cells_total",
            )
            return False
        return True

    def _table(self, op: UpdateRowOp | AppendRowsOp, index: int) -> TableModel | None:
        table = self.tables.get(op.table)
        if table is None:
            self.issues.add(
                ReasonCode.unknown_table,
                f"no table {op.table} in the model of {self.file_id}",
                op_index=index,
                table_id=op.table,
                key=getattr(op, "key", None),
            )
            return None
        if table.id in self.options.held_tables:
            self.issues.add(
                ReasonCode.table_held_for_drift,
                f"table {table.id} is held until its model drift is accepted",
                op_index=index,
                table_id=table.id,
                key=getattr(op, "key", None),
            )
            return None
        if table.sheet not in self._sheets():
            self.issues.add(
                ReasonCode.missing_sheet,
                f"sheet {table.sheet} of table {table.id} is not in the workbook",
                op_index=index,
                table_id=table.id,
                sheet_name=table.sheet,
            )
            return None
        if self.details is not None and table.table_object:
            to = self._table_objects.get(table.table_object.casefold())
            if to is None:
                self.issues.add(
                    ReasonCode.base_version_mismatch,
                    f"table object {table.table_object} of {table.id} is not in the workbook",
                    op_index=index,
                    table_id=table.id,
                )
                return None
            rng = _parse_range(to.ref)
            if rng is not None and rng[3] - to.totals_row_count != table.last_data_row and table.row_count:
                self.issues.add(
                    ReasonCode.base_version_mismatch,
                    f"table object {to.name} ends at row {rng[3]} but the model says {table.last_data_row}",
                    op_index=index,
                    table_id=table.id,
                )
                return None
        return table

    def _input_column(
        self, table: TableModel, column_id: str, index: int, *, key: Any = None, row_offset: int | None = None
    ) -> ColumnModel | None:
        col = next((c for c in table.columns if c.id == column_id), None)
        where = {
            "op_index": index,
            "table_id": table.id,
            "key": key,
            "column_id": column_id,
            "row_offset": row_offset,
        }
        if col is None:
            self.issues.add(ReasonCode.unknown_column, f"table {table.id} has no column {column_id}", **where)
            return None
        if col.role != "input":
            self.issues.add(
                ReasonCode.calculated_column,
                f"{col.id} ({col.header}) is a {col.role} column of {table.id}; "
                "only input columns are written",
                **where,
                role=col.role,
            )
            return None
        return col

    # -- entry ---------------------------------------------------------------
    def run(self, ops: Sequence[Any]) -> OpResolution:
        mine: list[tuple[int, Any]] = []
        for i, op in enumerate(ops):
            kind = getattr(op, "op", None)
            if kind not in ("update_row", "append_rows", "set_cell"):
                continue
            if op.file_id != self.file_id:
                continue
            mine.append((i, op))
        if len(mine) > self.limits.max_ops:
            self.issues.add(
                ReasonCode.op_not_allowed,
                f"{len(mine)} operations on one workbook; the resolver accepts {self.limits.max_ops}",
                op_index=mine[self.limits.max_ops][0],
                limit="max_ops",
            )
            return self._result([])
        if mine and not self._gates(mine):
            return self._result([])

        updates: list[_Pending] = []
        appends: list[tuple[int, AppendRowsOp, TableModel]] = []
        sets: list[tuple[int, SetCellOp]] = []
        for i, op in mine:
            if isinstance(op, UpdateRowOp):
                p = self._prepare_update(i, op)
                if p is not None:
                    updates.append(p)
            elif isinstance(op, AppendRowsOp):
                t = self._table(op, i)
                if t is not None:
                    appends.append((i, op, t))
            elif isinstance(op, SetCellOp):
                sets.append((i, op))

        # one scan per table: key, currency and target columns, plus rows below for appends
        scans: dict[str, _TableScan] = {}
        per_table_append_rows: dict[str, int] = {}
        for _i, op, t in appends:
            per_table_append_rows[t.id] = per_table_append_rows.get(t.id, 0) + len(op.rows)
        needed: dict[str, set[int]] = {}
        for p in updates:
            cols = needed.setdefault(p.table.id, set())
            for c in p.key_cols:
                cols.add(_col_index(c.letter))
            for c, _pv in p.targets:
                cols.add(_col_index(c.letter))
                if c.locale.currency_column:
                    cc = next((x for x in p.table.columns if x.id == c.locale.currency_column), None)
                    if cc is not None:
                        cols.add(_col_index(cc.letter))
            for k in p.table.keys:  # changing a key column must not collide with another row
                if any(c.id in k.columns for c, _ in p.targets):
                    for cid in k.columns:
                        cc = next((x for x in p.table.columns if x.id == cid), None)
                        if cc is not None:
                            cols.add(_col_index(cc.letter))
        for tid in set(needed) | set(per_table_append_rows):
            t = self.tables[tid]
            extra = per_table_append_rows.get(tid, 0)
            scans[tid] = _scan_table(
                self.source, t, extra + (1 if extra else 0), needed.get(tid, set()), self.limits
            )

        resolved: dict[int, list[ResolvedOp]] = {}
        for p in updates:
            resolved[p.index] = self._resolve_update(p, scans[p.table.id])
        next_row: dict[str, int] = {}
        for i, op, t in appends:
            resolved[i] = self._resolve_append(i, op, t, scans[t.id], next_row)
        for i, op in sets:
            resolved[i] = self._resolve_set(i, op)
        out: list[ResolvedOp] = []
        for i in sorted(resolved):
            out.extend(resolved[i])
        return self._result(out)

    def _result(self, resolved: list[ResolvedOp]) -> OpResolution:
        if self.issues.truncated:
            self.issues.limit += 1
            self.issues.add(
                ReasonCode.op_not_allowed,
                f"more than {self.limits.max_issues} issues; the rest are not listed",
                op_index=None,
                limit="max_issues",
            )
        if self.issues.items:
            return OpResolution(resolved=[], issues=self.issues.items)
        return OpResolution(resolved=resolved, issues=[])

    def _gates(self, mine: list[tuple[int, Any]]) -> bool:
        model = self.model
        first = mine[0][0]
        ok = True
        if model.ai_access.level == "read_only":
            for i, _op in mine:
                self.issues.add(
                    ReasonCode.workbook_read_only_for_ai,
                    f"{self.file_id} is read-only for AI",
                    op_index=i,
                    reasons=",".join(r.code.value for r in model.ai_access.reasons),
                )
            ok = False
        if model.status == "superseded" or (
            self.options.require_confirmed_model and model.status != "confirmed"
        ):
            self.issues.add(
                ReasonCode.model_not_confirmed,
                f"model {model.id} is {model.status}",
                op_index=first,
                model_status=model.status,
            )
            ok = False
        src_file = getattr(self.source, "file", None)
        if src_file is not None and (
            src_file.file_id != model.file.file_id or src_file.sha256 != model.file.sha256
        ):
            self.issues.add(
                ReasonCode.base_version_mismatch,
                f"the cells given are version {src_file.version_id}; "
                f"the model describes {model.file.version_id}",
                op_index=first,
                source_version=src_file.version_id,
                model_version=model.file.version_id,
            )
            ok = False
        return ok

    # -- update_row ------------------------------------------------------------
    def _prepare_update(self, index: int, op: UpdateRowOp) -> _Pending | None:
        table = self._table(op, index)
        if table is None:
            return None
        given = set(op.key)
        key_model = next((k for k in table.keys if k.kind == "primary" and set(k.columns) == given), None)
        if key_model is None:
            key_model = next((k for k in table.keys if set(k.columns) == given), None)
        if key_model is None:
            primary = next((k for k in table.keys if k.kind == "primary"), None)
            self.issues.add(
                ReasonCode.key_columns_missing,
                f"key {sorted(given)} is not a key of {table.id}"
                + (f"; its primary key is {primary.columns}" if primary else "; the table has no key"),
                op_index=index,
                table_id=table.id,
                key=op.key,
                expected=",".join(primary.columns) if primary else None,
            )
            return None
        cols = {c.id: c for c in table.columns}
        key_cols = [cols[c] for c in key_model.columns if c in cols]
        if len(key_cols) != len(key_model.columns):
            self.issues.add(
                ReasonCode.key_columns_missing,
                f"key {key_model.id} of {table.id} names a column the table does not have",
                op_index=index,
                table_id=table.id,
                key=op.key,
            )
            return None
        targets: list[tuple[ColumnModel, ProposedValue]] = []
        ok = True
        for cid, pv in op.values.items():
            col = self._input_column(table, cid, index, key=op.key)
            if col is None:
                ok = False
                continue
            targets.append((col, pv))
        if not ok:
            return None
        if not self._count(1, len(targets), index, table.id):
            return None
        return _Pending(index, op, table, key_cols, targets)

    def _resolve_update(self, p: _Pending, scan: _TableScan) -> list[ResolvedOp]:
        table, op, index = p.table, p.op, p.index
        where = {"op_index": index, "table_id": table.id, "key": op.key}
        if scan.error is not None:
            self.issues.add_issue(scan.error, **where)
            return []
        wanted: list[list[_Token]] = []
        for c in p.key_cols:
            toks = _value_tokens(op.key[c.id])
            if not toks:
                self.issues.add(
                    ReasonCode.unknown_key, f"key column {c.id} is empty", **where, column_id=c.id
                )
                return []
            wanted.append(toks)
        key_idx = [_col_index(c.letter) for c in p.key_cols]
        matches: list[int] = []
        for r in sorted(scan.rows):
            if r < table.first_data_row or r > table.last_data_row or r in table.totals_rows:
                continue
            cells = scan.rows[r]
            if all(_cell_token(cells.get(ci)) in toks for ci, toks in zip(key_idx, wanted, strict=True)):
                matches.append(r)
        if not matches:
            self.issues.add(
                ReasonCode.unknown_key,
                f"no row in {table.id} with {_key_text(op.key)}",
                **where,
            )
            return []
        if len(matches) > 1:
            self.issues.add(
                ReasonCode.duplicate_key,
                f"{len(matches)} rows in {table.id} have {_key_text(op.key)} (rows "
                + ", ".join(str(r) for r in matches[:20])
                + ")",
                **where,
                rows=",".join(str(r) for r in matches[:50]),
            )
            return []
        row = matches[0]
        cells = scan.rows.get(row, {})
        ctx = _RowContext(
            values={c.id: pv.value for c, pv in p.targets},
            stored={
                c.id: cells[_col_index(c.letter)] for c in table.columns if _col_index(c.letter) in cells
            },
        )
        typer = _Typer(table, self.options)
        out: list[ResolvedOp] = []
        new_key_parts: dict[str, CellValue] = {}
        for col, pv in p.targets:
            ref = f"{col.letter}{row}"
            cw = {**where, "column_id": col.id, "sheet": table.sheet, "cell": ref}
            rec = cells.get(_col_index(col.letter))
            if rec is not None and (rec.formula is not None or getattr(rec, "array_ref", None)):
                self.issues.add(
                    ReasonCode.formula_cell,
                    f"{table.sheet}!{ref} holds a formula although {col.id} is an input column",
                    **cw,
                )
                continue
            if not self._cell_writable(table.sheet, ref, cw):
                continue
            try:
                value = typer.value(col, pv, ctx, scan.facts.get(col.id))
            except _Issue as issue:
                self.issues.add_issue(issue, **cw)
                continue
            if not self._claim(table.sheet, ref, index, table_id=table.id, key=op.key, column_id=col.id):
                continue
            if any(col.id in k.columns for k in table.keys):
                new_key_parts[col.id] = value
            out.append(
                WriteCellOp(
                    kind="write_cell",
                    file_id=self.file_id,
                    sheet=table.sheet,
                    cell=ref,
                    value=value,
                    op_index=index,
                    table_id=table.id,
                    column_id=col.id,
                    row_key=dict(op.key),
                )
            )
        if new_key_parts:
            self._check_key_change(table, row, scan, new_key_parts, where)
        return out

    def _check_key_change(
        self, table: TableModel, row: int, scan: _TableScan, new: dict[str, CellValue], where: dict[str, Any]
    ) -> None:
        cols = {c.id: c for c in table.columns}
        for k in table.keys:
            if k.kind != "primary" or not any(c in new for c in k.columns):
                continue
            mine = scan.rows.get(row, {})
            target: list[_Token | None] = []
            for cid in k.columns:
                ci = _col_index(cols[cid].letter)
                if cid in new:
                    target.append(_written_token(new[cid]))
                else:
                    target.append(_cell_token(mine.get(ci)))
            if any(t is None for t in target):
                continue
            for r, cells in scan.rows.items():
                if r == row or r < table.first_data_row or r > table.last_data_row:
                    continue
                if all(
                    _cell_token(cells.get(_col_index(cols[cid].letter))) == t
                    for cid, t in zip(k.columns, target, strict=True)
                ):
                    self.issues.add(
                        ReasonCode.duplicate_key,
                        f"the new key of row {row} equals the key of row {r} in {table.id}",
                        **where,
                        other_row=r,
                    )
                    return

    def _cell_writable(self, sheet: str, ref: str, where: dict[str, Any]) -> bool:
        pos = _parse_cell(ref)
        if pos is None:
            return False
        rg = self._merge_of(sheet, *pos)
        if rg is not None and (rg[0], rg[1]) != pos:
            self.issues.add(
                ReasonCode.merged_non_anchor,
                f"{sheet}!{ref} is inside a merged range and is not its first cell",
                **where,
            )
            return False
        return True

    # -- append_rows -----------------------------------------------------------
    def _resolve_append(
        self, index: int, op: AppendRowsOp, table: TableModel, scan: _TableScan, next_row: dict[str, int]
    ) -> list[ResolvedOp]:
        where: dict[str, Any] = {"op_index": index, "table_id": table.id}
        if scan.error is not None:
            self.issues.add_issue(scan.error, **where)
            return []
        if len(op.rows) > self.limits.max_rows_per_op:
            self.issues.add(
                ReasonCode.op_not_allowed,
                f"{len(op.rows)} rows in one append; the resolver accepts {self.limits.max_rows_per_op}",
                **where,
                limit="max_rows_per_op",
            )
            return []
        if not self._count(len(op.rows), sum(len(r) for r in op.rows), index, table.id):
            return []
        if self._protected.get(table.sheet):
            self.issues.add(
                ReasonCode.op_not_allowed,
                f"sheet {table.sheet} is protected; rows cannot be appended",
                **where,
            )
            return []
        if any(t > table.last_data_row for t in table.totals_rows):
            self.issues.add(
                ReasonCode.op_not_allowed,
                f"table {table.id} has a totals row below its data; appending needs a row insert",
                **where,
            )
            return []
        if table.last_data_row < table.first_data_row:
            self.issues.add(
                ReasonCode.op_not_allowed,
                f"table {table.id} has no data row to copy styles and formulas from",
                **where,
            )
            return []
        rng = _parse_range(table.range)
        assert rng is not None  # checked by the scan
        c1, _r1, c2, _r2 = rng
        start = next_row.get(table.id, table.last_data_row + 1)
        stop = start + len(op.rows) - 1
        if stop > MAX_ROW:
            self.issues.add(ReasonCode.op_not_allowed, "rows would go beyond the last sheet row", **where)
            return []
        for r in range(start, stop + 1):
            if r in scan.below_nonempty:
                self.issues.add(
                    ReasonCode.op_not_allowed,
                    f"row {r} below table {table.id} is not empty ({scan.below_nonempty[r]}); "
                    "append only adds rows",
                    **where,
                    sheet=table.sheet,
                    cell=scan.below_nonempty[r],
                )
                return []
        for other in self.model.tables:
            if other.id == table.id or other.sheet != table.sheet:
                continue
            orng = _parse_range(other.range)
            if orng and orng[0] <= c2 and orng[2] >= c1 and orng[1] <= stop and orng[3] >= start:
                self.issues.add(
                    ReasonCode.op_not_allowed,
                    f"appended rows of {table.id} would run into table {other.id}",
                    **where,
                    other_table=other.id,
                )
                return []
        for r in range(start, stop + 1):
            for rg in self._merges.get(table.sheet, ()):
                if rg[1] <= r <= rg[3] and rg[0] <= c2 and rg[2] >= c1:
                    self.issues.add(
                        ReasonCode.merged_non_anchor,
                        f"row {r} meets a merged range; rows cannot be appended there",
                        **where,
                    )
                    return []
        next_row[table.id] = stop + 1

        # formula columns: every formula cell of the style row (X2 fills each one down)
        style_row = table.last_data_row
        style_cells = scan.rows.get(style_row, {})
        formula_cols: set[int] = set()
        for ci, rec in style_cells.items():
            if not (c1 <= ci <= c2):
                continue
            if getattr(rec, "array_ref", None):
                self.issues.add(
                    ReasonCode.formula_cell,
                    f"{table.sheet}!{rec.ref} is part of an array formula; it cannot be filled down",
                    **where,
                )
                return []
            if rec.formula is not None:
                formula_cols.add(ci)
        calc_formulas: dict[str, str] = {}
        if self.details is not None and table.table_object:
            to = self._table_objects.get(table.table_object.casefold())
            if to is not None:
                calc_formulas = dict(to.calculated_columns)
        ok = True
        for col in table.columns:
            ci = _col_index(col.letter)
            if col.role in ("calculated", "mixed") and ci not in formula_cols:
                if col.header in calc_formulas:
                    formula_cols.add(ci)
                    continue
                self.issues.add(
                    ReasonCode.calculated_column,
                    f"{table.sheet}!{col.letter}{style_row} in {col.role} column {col.id} holds a constant, "
                    "so its formula cannot be filled down into the new row",
                    **where,
                    column_id=col.id,
                    sheet=table.sheet,
                    cell=f"{col.letter}{style_row}",
                )
                ok = False
        if not ok:
            return []

        typer = _Typer(table, self.options)
        out: list[ResolvedOp] = []
        prev_style = start - 1  # the table's last row, or the row an earlier append added
        for offset, row_values in enumerate(op.rows):
            r = start + offset
            rw = {**where, "row_offset": offset}
            ctx = _RowContext(values={cid: pv.value for cid, pv in row_values.items()})
            cells: list[ResolvedCell] = []
            row_ok = True
            for cid, pv in row_values.items():
                col = self._input_column(table, cid, index, row_offset=offset)
                if col is None:
                    row_ok = False
                    continue
                ci = _col_index(col.letter)
                ref = f"{col.letter}{r}"
                cw = {**rw, "column_id": col.id, "sheet": table.sheet, "cell": ref}
                if ci in formula_cols:
                    self.issues.add(
                        ReasonCode.formula_cell,
                        f"{col.id}: the row above holds a formula in {col.letter}{style_row}; "
                        "a value would break the column",
                        **cw,
                    )
                    row_ok = False
                    continue
                try:
                    value = typer.value(col, pv, ctx, scan.facts.get(col.id))
                except _Issue as issue:
                    self.issues.add_issue(issue, **cw)
                    row_ok = False
                    continue
                if isinstance(value, EmptyValue):
                    continue
                cells.append(ResolvedCell(cell=ref, column_id=col.id, value=value))
            for col in table.columns:
                if (
                    col.role == "input"
                    and col.required
                    and _col_index(col.letter) not in formula_cols
                    and (col.id not in row_values or row_values[col.id].value is None)
                ):
                    self.issues.add(
                        ReasonCode.required_missing,
                        f"required column {col.id} ({col.header}) has no value in the new row",
                        **rw,
                        column_id=col.id,
                    )
                    row_ok = False
            if not row_ok:
                continue
            if not cells:
                self.issues.add(ReasonCode.required_missing, "the new row has no values", **rw)
                continue
            out.append(
                AppendRowOp(
                    kind="append_row",
                    file_id=self.file_id,
                    sheet=table.sheet,
                    table_id=table.id,
                    table_object=table.table_object,
                    row=r,
                    style_from_row=prev_style,
                    cells=cells,
                    formula_cells=[f"{_col_letter(ci)}{r}" for ci in sorted(formula_cols)],
                    op_index=index,
                    row_offset=offset,
                )
            )
            prev_style = r
        return out

    # -- set_cell ----------------------------------------------------------------
    def _resolve_set(self, index: int, op: SetCellOp) -> list[ResolvedOp]:
        pos = _parse_cell(op.cell)
        ref = op.cell.replace("$", "").upper()
        where: dict[str, Any] = {"op_index": index, "sheet": op.sheet, "cell": ref}
        if op.sheet not in self._sheets():
            self.issues.add(
                ReasonCode.missing_sheet,
                f"sheet {op.sheet} is not in the workbook",
                op_index=index,
                sheet_name=op.sheet,
            )
            return []
        if pos is None:
            self.issues.add(ReasonCode.not_input_cell, f"{op.cell} is not a cell reference", op_index=index)
            return []
        col_i, row_i = pos
        for t in self.model.tables:
            if t.sheet != op.sheet:
                continue
            rng = _parse_range(t.range)
            if rng is None or not (rng[0] <= col_i <= rng[2]):
                continue
            in_rows = rng[1] <= row_i <= rng[3] or row_i in t.totals_rows
            if not in_rows:
                continue
            col = next((c for c in t.columns if _col_index(c.letter) == col_i), None)
            tw = {**where, "table_id": t.id, "column_id": col.id if col else None}
            if row_i in t.header_rows or row_i < t.first_data_row:
                self.issues.add(
                    ReasonCode.not_input_cell, f"{op.sheet}!{ref} is a header cell of {t.id}", **tw
                )
                return []
            if row_i in t.totals_rows or row_i > t.last_data_row:
                self.issues.add(
                    ReasonCode.not_input_cell, f"{op.sheet}!{ref} is in the totals of {t.id}", **tw
                )
                return []
            if col is not None and col.role != "input":
                self.issues.add(
                    ReasonCode.calculated_column,
                    f"{op.sheet}!{ref} is in {col.role} column {col.header} of {t.id}",
                    **tw,
                    role=col.role,
                )
                return []
            self.issues.add(
                ReasonCode.op_not_allowed,
                f"{op.sheet}!{ref} is in table {t.id}; address its row by key with update_row",
                **tw,
            )
            return []
        try:
            rec = self.source.cell(op.sheet, ref)
        except Exception as exc:
            self.issues.add(ReasonCode.missing_sheet, f"cannot read {op.sheet}!{ref}: {exc}"[:500], **where)
            return []
        if rec is not None and (rec.formula is not None or getattr(rec, "array_ref", None)):
            self.issues.add(ReasonCode.formula_cell, f"{op.sheet}!{ref} holds a formula", **where)
            return []
        if rec is not None and rec.merged_in:
            mrg = _parse_range(rec.merged_in)
            if mrg is not None and (mrg[0], mrg[1]) != pos:
                self.issues.add(
                    ReasonCode.merged_non_anchor, f"{op.sheet}!{ref} is inside {rec.merged_in}", **where
                )
                return []
        if not self._cell_writable(op.sheet, ref, where):
            return []
        try:
            value = _type_like(rec, op.value, self.options)
        except _Issue as issue:
            self.issues.add_issue(issue, **where)
            return []
        if not self._count(0, 1, index, None) or not self._claim(op.sheet, ref, index):
            return []
        return [
            WriteCellOp(
                kind="write_cell", file_id=self.file_id, sheet=op.sheet, cell=ref, value=value, op_index=index
            )
        ]


def _written_token(value: CellValue) -> _Token | None:
    if isinstance(value, NumberValue):
        return _number_token(Decimal(value.value))
    if isinstance(value, TextValue):
        k = match_key(value.value)
        return ("s", k) if k else None
    if isinstance(value, BoolValue):
        return ("b", value.value)
    if isinstance(value, DateCellValue):
        try:
            return ("d", dt.date.fromisoformat(value.value[:10]))
        except ValueError:
            return None
    return None


def _type_like(rec: CellRecord | None, pv: ProposedValue, options: ResolveOptions) -> CellValue:
    """Type a set_cell value after the cell it replaces (no column model outside tables)."""
    raw = pv.value
    if raw is None:
        return EmptyValue(type="empty")
    typer = _Typer(None, options)
    if rec is not None and isinstance(raw, str) and not isinstance(rec.value, bool):
        if isinstance(rec.value, Decimal):
            return typer._number(raw, integer=False)
        if isinstance(rec.value, dt.datetime):
            fake = ColumnModel(id="cell", header="cell", letter="A", type=ColumnType.date, role="input")
            return typer._date(fake, raw, None, with_time=False)
    if isinstance(raw, str) and len(raw) > options.limits.max_value_chars:
        raise _Issue(ReasonCode.unparseable_value, "value longer than a cell can hold", length=len(raw))
    return typer._untyped(raw)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def resolve(
    ops: Sequence[Any],
    model: WorkbookModel,
    source: CellSource,
    *,
    details: Any | None = None,
    options: ResolveOptions | None = None,
) -> OpResolution:
    """Resolve the cell operations of ``model``'s workbook to ``ResolvedOp`` (X2 input) or issues.

    ``source`` gives the cells of the version the model describes. ``details`` (X1
    ``read_details``) adds merged-range, sheet-protection and table-object checks; without it those
    are left to the patcher, which refuses them too. Never raises for bad operations; every refusal is
    an issue and then ``resolved`` is empty.
    """
    return Resolver(model, source, details=details, options=options).run(ops)


def resolve_path(
    ops: Sequence[Any],
    model: WorkbookModel,
    path: Path | str,
    *,
    options: ResolveOptions | None = None,
) -> OpResolution:
    """``resolve`` over a workbook file, with the X1 details (merges, protection, table objects)."""
    from desk.xlsx.reader import as_cell_source, read_details

    return resolve(ops, model, as_cell_source(path), details=read_details(path), options=options)


def iter_written_cells(resolved: Iterable[ResolvedOp]) -> Iterable[tuple[str, str, CellValue]]:
    """(sheet, cell, value) of every input cell the resolved operations write (formula cells excluded)."""
    for op in resolved:
        if isinstance(op, WriteCellOp):
            yield op.sheet, op.cell, op.value
        else:
            for c in op.cells:
                yield op.sheet, c.cell, c.value
