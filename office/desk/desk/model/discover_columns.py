"""W4 columns: what a column holds, read from its cells and header with N1-N3.

Each decision carries a confidence and the evidence it rests on:

- **dates**: date-formatted serials (Gregorian, ``serial``), or text that N2 reads as a date
  (``text``); the calendar of text dates comes from N2 ``infer_column_calendar``; when N2 cannot
  decide (1403/11/05 exists as Jalali and Hijri), the calendar whose readings fall inside the span of
  the workbook's own serial dates wins, then the script of the workbook's headers (lower confidence),
  else ``unknown``. Never guessed beyond that.
- **numbers** (stored or as text N1 can parse, Persian and Arabic digits included): ``percent`` by
  format, ``amount`` by a thousands-grouped format or a currency in the header, ``integer`` when every
  value is whole, otherwise ``decimal``. Amounts take the header's currency (N1 ``parse_units``) or,
  without one, the table's currency-code column as ``currency_column``.
- **identifiers**: N3 checks (IBAN, card, Iranian national id) or code-shaped values (letters and
  digits, no spaces, one digit set). Code-like values in a column formatted as text (``@``) or typed
  with mixed digit sets are free-form references, i.e. text, unless they turn out to point at a key.
- **status**: few distinct short values backed by a list validation, a formula comparing the column
  with a literal, or a status-like header. Currency codes are text (they select a currency).
- **role**: ``calculated`` when at least half the cells carry one relative formula and none is typed
  over, ``mixed`` when formulas are typed over or differ, otherwise ``input``.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from desk.interfaces import CellRecord
from desk.model.discover_layout import is_filled
from desk.normalize.chars import digit_set
from desk.normalize.dates import date_candidates, infer_column_calendar
from desk.normalize.ids import validate_card, validate_iban, validate_ir_national_id
from desk.normalize.keys import match_key
from desk.normalize.numbers import parse_amount, parse_units
from desk.types import Calendar, ColumnType, DigitSet

__all__ = ["ColumnFacts", "ColumnProfile", "DateContext", "profile_column", "type_column"]

_CODE_RE = re.compile(r"^(?=[^\s]*\d)(?=[^\s]*[^\W\d_])\w+(?:[-/._]\w+)*$")
_CURRENCY_CODE_RE = re.compile(r"^[A-Z]{3}$")
_STATUS_WORDS = frozenset(
    match_key(w)
    for w in (
        "status",
        "state",
        "stage",
        "type",
        "kind",
        "وضعیت",
        "حالت",
        "مرحله",
        "نوع",
        "الحالة",
        "حالة",
        "المرحلة",
        "النوع",
    )
)
_THOUSANDS_FMT = re.compile(r"#,##0|0,000|#,#")
_MAX_STATUS_VALUES = 12


@dataclass(frozen=True, slots=True)
class DateContext:
    """What text-date calendars are judged against."""

    span: tuple[dt.date, dt.date] | None  # first and last serial date of the workbook
    script: str | None  # dominant script of the workbook's headers: latin, persian, arabic
    today: dt.date


@dataclass(slots=True)
class ColumnProfile:
    """The cells of one table column over its data rows."""

    col: int
    letter: str
    header: str
    header_cells: list[str]
    cells: list[CellRecord | None]  # one per data row
    rows: int

    def filled(self) -> list[CellRecord]:
        return [c for c in self.cells if is_filled(c)]


@dataclass(slots=True)
class ColumnFacts:
    """Type, role and locale of a column, with confidence and evidence."""

    type: ColumnType
    type_confidence: float
    type_evidence: list[str]
    role: str = "input"
    role_confidence: float = 1.0
    role_evidence: list[str] = field(default_factory=list)
    formula_r1c1: str | None = None
    formula_exceptions: list[str] = field(default_factory=list)  # cells breaking the column formula
    identifier_scheme: str | None = None
    digit_set: DigitSet = DigitSet.ascii
    calendar: Calendar | None = None
    date_storage: str | None = None
    date_order: str | None = None
    currency: str | None = None
    currency_column_letter: str | None = None
    unit: str | None = None
    multiplier: Decimal = Decimal(1)
    number_format: str | None = None
    non_empty: int = 0
    distinct: int = 0
    required: bool = False
    code_like: bool = False  # code-shaped values (may still be text: '@' format or mixed digits)
    currency_codes: bool = False  # values are ISO currency codes
    unique_ratio: float = 0.0
    values: frozenset[str] = frozenset()  # match keys of the values (for keys and links)


def _str(v: object) -> str:
    return str(v)


def _digit_set_of(texts: Sequence[str]) -> DigitSet:
    seen = {digit_set(t) for t in texts} - {DigitSet.none}
    if not seen:
        return DigitSet.ascii
    if len(seen) > 1 or DigitSet.mixed in seen:
        return DigitSet.mixed
    return seen.pop()


def _passing(counts: Counter[str], test, need: float) -> tuple[int, list[str]]:
    """Occurrences of values passing ``test`` (each distinct value tested once), stopping early as soon
    as the share ``need`` can no longer be reached. Returns (passing occurrences, passing values)."""
    total = sum(counts.values())
    budget = total - need * total  # occurrences allowed to fail
    failed = 0
    ok = 0
    passing: list[str] = []
    for value, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        if test(value):
            ok += n
            passing.append(value)
        else:
            failed += n
            if failed > budget:
                return ok, passing
    return ok, passing


def _dominant_format(cells: Sequence[CellRecord]) -> str | None:
    fmts = Counter(c.number_format for c in cells if c.number_format)
    if not fmts:
        return None
    return sorted(fmts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def profile_column(col: int, letter: str, header: str, header_cells: list[str], cells: list) -> ColumnProfile:
    return ColumnProfile(col, letter, header, header_cells, cells, len(cells))


def _role(p: ColumnProfile, f: ColumnFacts) -> None:
    filled = p.filled()
    formulas = [c for c in filled if c.formula is not None]
    if not formulas:
        f.role, f.role_confidence = "input", 0.98
        f.role_evidence = ["no formula in the data rows"]
        return
    r1c1 = Counter(c.formula_r1c1 or c.formula for c in formulas)
    order = {}
    for c in formulas:
        order.setdefault(c.formula_r1c1 or c.formula, c.row)
    dominant = sorted(r1c1.items(), key=lambda kv: (-kv[1], order[kv[0]]))[0][0]
    typed = [c for c in filled if c.formula is None]
    others = [c for c in formulas if (c.formula_r1c1 or c.formula) != dominant]
    share = len(formulas) / max(1, len(filled))
    if share < 0.5:
        f.role, f.role_confidence = "input", 0.85
        f.role_evidence = [
            f"{len(formulas)} of {len(filled)} cells are formulas (fewer than half): typed column",
            *(f"formula in {c.ref}" for c in formulas[:5]),
        ]
        return
    f.formula_r1c1 = dominant
    f.formula_exceptions = [c.ref for c in typed + others][:200]
    if not typed and not others:
        f.role, f.role_confidence = "calculated", 0.98
        f.role_evidence = [f"all {len(formulas)} cells carry {dominant}"]
    else:
        f.role, f.role_confidence = "mixed", 0.95
        ev = [f"{r1c1[dominant]} of {len(filled)} cells carry {dominant}"]
        if typed:
            ev.append(f"typed over: {', '.join(c.ref for c in typed[:10])}")
        if others:
            ev.append(f"other formulas: {', '.join(c.ref for c in others[:10])}")
        f.role_evidence = ev


def _calendar(raws: Sequence[str], ctx: DateContext) -> tuple[Calendar, float, list[str]]:
    cal, flags = infer_column_calendar(raws, today=ctx.today)
    if cal != Calendar.unknown:
        return cal, 0.95, [f"N2 infer_column_calendar decided {cal.value} on {len(raws)} values"]
    viable: set[Calendar] | None = None
    readings: dict[Calendar, list[dt.date]] = {}
    for raw in raws:
        cands = date_candidates(raw, today=ctx.today)
        ok = {c.calendar for c in cands if "future_date" not in c.flags}
        viable = ok if viable is None else viable & ok
        for c in cands:
            readings.setdefault(c.calendar, []).append(c.iso)
    viable = viable or set()
    ev = [
        f"N2 could not decide ({', '.join(flags)}); readable as {', '.join(sorted(v.value for v in viable))}"
    ]
    if ctx.span and viable:
        lo = ctx.span[0] - dt.timedelta(days=730)
        hi = ctx.span[1] + dt.timedelta(days=730)
        inside = []
        for cal_ in sorted(viable, key=lambda c: c.value):
            isos = readings.get(cal_, [])
            if isos and sum(1 for d in isos if lo <= d <= hi) >= 0.9 * len(isos):
                inside.append(cal_)
        if len(inside) == 1:
            ev.append(
                f"only the {inside[0].value} reading falls within the workbook's serial dates "
                f"({ctx.span[0].isoformat()} to {ctx.span[1].isoformat()}, two years either side)"
            )
            return inside[0], 0.9, ev
    hint = {"persian": Calendar.jalali, "arabic": Calendar.hijri}.get(ctx.script or "")
    if hint and hint in viable:
        ev.append(f"headers are in {ctx.script} script: {hint.value} taken with low confidence")
        return hint, 0.6, ev
    return Calendar.unknown, 0.5, ev


def _numeric(
    f: ColumnFacts,
    values: Sequence[Decimal],
    fmt: str | None,
    header: str,
    stored: str,
    ev: list[str],
) -> None:
    units = parse_units(header) if header else None
    f.number_format = fmt
    if units is not None and units.multiplier != 1:
        f.multiplier = units.multiplier
        ev.append(f"header multiplier x{units.multiplier}")
    whole = all(v == v.to_integral_value() for v in values)
    base = 0.95 if stored == "number" else 0.8
    if fmt and "%" in fmt:
        f.type, f.type_confidence = ColumnType.percent, base
        ev.append(f"percent number format {fmt!r}")
        return
    header_currency = units.currency if units is not None else None
    general = fmt in (None, "General")
    small_decimals = all(
        -v.as_tuple().exponent <= 2 for v in values if isinstance(v.as_tuple().exponent, int)
    )
    if fmt and _THOUSANDS_FMT.search(fmt):
        f.type, f.type_confidence = ColumnType.amount, base
        ev.append(f"thousands-grouped number format {fmt!r}")
    elif header_currency and general and small_decimals:
        f.type, f.type_confidence = ColumnType.amount, min(base, 0.8)
        ev.append(f"currency {header_currency} in the header, general format")
    elif whole:
        f.type, f.type_confidence = ColumnType.integer, base
        ev.append(f"all {len(values)} values are whole numbers" + (f", format {fmt!r}" if fmt else ""))
        return
    else:
        f.type, f.type_confidence = ColumnType.decimal, base
        ev.append("fractional values" + (f", format {fmt!r} without grouping" if fmt else ""))
        return
    if header_currency:
        f.currency = header_currency
        f.unit = units.unit if units is not None else None
        ev.append(f"currency {header_currency} from the header {header!r} (N1 parse_units)")


def type_column(
    p: ColumnProfile,
    ctx: DateContext,
    *,
    validation_values: frozenset[str] | None = None,
    compared_literals: frozenset[str] = frozenset(),
) -> ColumnFacts:
    """Type, role, locale and counts of one column."""
    filled = p.filled()
    non_empty = len(filled)
    values = [c for c in filled if c.type not in ("e", "empty")]
    distinct_raw = {_str(c.value) for c in filled}
    f = ColumnFacts(type=ColumnType.empty, type_confidence=0.5, type_evidence=[])
    f.non_empty = non_empty
    f.distinct = len(distinct_raw)
    f.required = p.rows > 0 and non_empty >= 0.98 * p.rows
    f.values = frozenset(match_key(v) for v in {_str(c.value) for c in values})
    f.unique_ratio = round(len(distinct_raw) / p.rows, 6) if p.rows else 0.0
    _role(p, f)
    ev = f.type_evidence
    if not values:
        ev.append("no values" if not filled else "only error values")
        return f
    kinds = Counter(c.type for c in values)
    n = len(values)
    share = {k: v / n for k, v in kinds.items()}
    errors = non_empty - n
    if errors:
        ev.append(f"{errors} error value(s) ignored")

    if share.get("d", 0) >= 0.9:
        times = any(
            isinstance(c.value, dt.datetime) and c.value.time() != dt.time(0, 0)
            for c in values
            if c.type == "d"
        )
        f.type = ColumnType.datetime if times else ColumnType.date
        f.type_confidence = 0.98 * share["d"]
        f.calendar, f.date_storage = Calendar.gregorian, "serial"
        f.number_format = _dominant_format(values)
        ev.append(f"{kinds['d']} of {n} values are date-formatted serials ({f.number_format!r})")
        return f
    if share.get("b", 0) >= 0.9:
        f.type, f.type_confidence = ColumnType.boolean, 0.95 * share["b"]
        ev.append(f"{kinds['b']} of {n} values are booleans")
        return f
    if share.get("n", 0) >= 0.9:
        nums = [c.value for c in values if c.type == "n" and isinstance(c.value, Decimal)]
        ev.append(f"{kinds['n']} of {n} values are numbers")
        _numeric(f, nums, _dominant_format(values), p.header, "number", ev)
        f.type_confidence *= share["n"]
        return f
    if share.get("s", 0) < 0.9:
        f.type, f.type_confidence = ColumnType.mixed, 0.6
        ev.append("value kinds: " + ", ".join(f"{k}={v}" for k, v in sorted(kinds.items())))
        return f

    texts = [str(c.value).strip() for c in values if c.type == "s"]
    s_share = share["s"]
    f.digit_set = _digit_set_of(texts)
    fmt = _dominant_format(values)
    text_formatted = fmt == "@"

    counts = Counter(texts)

    # N3 identifier schemes
    for scheme, check in (
        ("iban", validate_iban),
        ("card", validate_card),
        ("ir_national_id", validate_ir_national_id),
    ):
        ok, _ = _passing(counts, lambda t, check=check: check(t).valid, 0.9)
        if ok >= 0.9 * len(texts):
            f.type, f.identifier_scheme = ColumnType.identifier, scheme
            f.type_confidence = 0.98 * ok / len(texts)
            ev.append(f"{ok} of {len(texts)} values pass the N3 {scheme} check")
            return f

    # text dates (N2)
    n_readable, readable_values = _passing(counts, lambda t: bool(date_candidates(t, today=ctx.today)), 0.9)
    if n_readable >= 0.9 * len(texts):
        ok_set = set(readable_values)
        readable = [t for t in texts if t in ok_set]
        cal, conf, cal_ev = _calendar(sorted(ok_set), ctx)
        f.type, f.type_confidence = ColumnType.date, 0.95 * len(readable) / len(texts) * s_share
        f.calendar, f.date_storage = cal, "text"
        f.date_order = _date_order(readable)
        ev.append(f"{len(readable)} of {len(texts)} text values read as dates by N2")
        ev.extend(cal_ev)
        if cal == Calendar.unknown:
            f.type_confidence = min(f.type_confidence, 0.6)
        else:
            f.type_confidence = min(f.type_confidence, max(conf, 0.6))
        return f

    # numbers stored as text (N1)
    parsed_values: dict[str, Decimal] = {}

    def _parses(t: str) -> bool:
        a = parse_amount(t)
        if a.value is None:
            return False
        parsed_values[t] = Decimal(str(a.value))
        return True

    n_parsed, _ = _passing(counts, _parses, 0.95)
    leading = sum(1 for t in texts if len(t) > 1 and t[0] in "0۰٠" and t[1].isdigit())
    if n_parsed >= 0.95 * len(texts) and leading < 0.2 * len(texts):
        nums = [parsed_values[t] for t in texts if t in parsed_values]
        ev.append(f"{n_parsed} of {len(texts)} text values parse as numbers (N1), digits {f.digit_set.value}")
        _numeric(f, nums, fmt, p.header, "text", ev)
        return f
    if leading >= 0.2 * len(texts):
        ev.append(f"{leading} values keep leading zeros: digits are a code or a phone number, not a quantity")

    # currency codes
    if all(_CURRENCY_CODE_RE.match(t) for t in texts):
        known = {t for t in set(texts) if parse_units(t, header=False).currency == t}
        if len(known) >= 0.6 * len(set(texts)):
            f.type, f.type_confidence = ColumnType.text, 0.95 * s_share
            f.currency_codes = True
            ev.append(
                f"ISO currency codes ({', '.join(sorted(set(texts))[:8])}): selects the currency of amounts"
            )
            return f

    # code-shaped values
    code_like, _ = _passing(counts, lambda t: len(t) <= 40 and bool(_CODE_RE.match(t)), 0.95)
    if code_like >= 0.95 * len(texts):
        f.code_like = True
        if f.digit_set == DigitSet.mixed:
            f.type, f.type_confidence = ColumnType.text, 0.6
            ev.append(
                "code-like values written with mixed digit sets: a free-form reference, not an identifier"
            )
            return f
        if text_formatted:
            f.type, f.type_confidence = ColumnType.text, 0.6
            ev.append(
                "code-like values in a text-formatted (@) column that no check validates: "
                "a free-form reference"
            )
            return f
        f.type, f.type_confidence = ColumnType.identifier, 0.9 * code_like / len(texts) * s_share
        ev.append(f"{code_like} of {len(texts)} values are code-shaped (letters and digits, no spaces)")
        return f

    # status
    distinct = set(texts)
    short = all(len(t) <= 30 for t in distinct)
    few = 2 <= len(distinct) <= _MAX_STATUS_VALUES and len(distinct) * 3 <= len(texts)
    if few and short:
        signals = []
        conf = 0.0
        if validation_values:
            inside = sum(1 for t in texts if t in validation_values)
            if inside >= 0.9 * len(texts):
                signals.append(f"{inside} of {len(texts)} values are in a list validation of the column")
                conf = 0.95
        if compared_literals and compared_literals & distinct:
            signals.append(f"formulas compare the column with {', '.join(sorted(compared_literals)[:5])}")
            conf = max(conf, 0.9)
        words = set(match_key(p.header).split()) if p.header else set()
        if words & _STATUS_WORDS or match_key(p.header) in _STATUS_WORDS:
            signals.append(f"status-like header {p.header!r}")
            conf = max(conf, 0.75)
        if signals:
            f.type, f.type_confidence = ColumnType.status, conf * s_share
            ev.append(f"{len(distinct)} distinct values over {len(texts)} rows")
            ev.extend(signals)
            return f
        ev.append(f"{len(distinct)} distinct values but nothing marks them as a status domain")
    f.type, f.type_confidence = ColumnType.text, 0.9 * s_share
    ev.append(f"{len(texts)} text values")
    return f


def _date_order(raws: Sequence[str]) -> str | None:
    orders = set()
    for raw in raws[:50]:
        parts = re.split(
            r"[/\-.؍\s]+", raw.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "0123456789" * 2))
        )
        if len(parts) == 3 and all(x.isdigit() for x in parts):
            if len(parts[0]) == 4:
                orders.add("ymd")
            elif len(parts[2]) == 4:
                orders.add("dmy" if int(parts[0]) > 12 else ("mdy" if int(parts[1]) > 12 else "?"))
    orders.discard("?")
    return orders.pop() if len(orders) == 1 else None


def currency_column_for(facts: Mapping[str, ColumnFacts]) -> str | None:
    """Letter of the first currency-code column of a table."""
    for letter, f in facts.items():
        if f.currency_codes:
            return letter
    return None
