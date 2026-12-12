r"""W2 rule language and evaluator: one engine that checks any rule against any workbook version.

``RuleEngine`` implements :class:`desk.interfaces.RuleEvaluator`. It reads cells through any
:class:`~desk.interfaces.CellSource` (X1's ``XlsxCellSource`` in production), locates tables and columns
through the :class:`~desk.types.WorkbookModel`, normalises values with N1-N3 and checks every rule kind of
``rule.schema.json``. Nothing in this module is specific to one workbook: everything it knows about a file
comes from the model.

Expression grammar (pinned; proposed for the contract in ``office/contracts/CHANGES.md``)
========================================================================================

Rule expressions (``row_arithmetic.expression``, ``running_balance.expression``) and conditions
(``required.when``, ``aggregate.where``) are parsed by a hand-written recursive-descent parser. There is no
Python ``eval``/``exec``/``compile``, no attribute access, no subscripting and no name lookup outside the
rule's table: the parser builds a small typed tree and the evaluator walks closures built from it.

Lexical rules::

    whitespace  := " " | TAB | CR | LF              (ignored between tokens)
    NUMBER      := DIGIT+ ("." DIGIT+)?              ASCII digits only, at most 30 digits
    IDENT       := [a-z][a-z0-9_]{0,63}              a column id of the rule's table, or a defined name
    STRING      := '"' CHAR* '"' | "'" CHAR* "'"     no escapes, no control characters, at most 256 chars
    operators   := + - * / ( ) , [ ] = == != <> < <= > >=
    keywords    := and or not in true false          (reserved: never read as column ids)

Grammar (lowest precedence first; ``a < b < c`` is rejected, comparisons do not chain)::

    or_expr   := and_expr ("or" and_expr)*
    and_expr  := not_expr ("and" not_expr)*
    not_expr  := "not" not_expr | cmp_expr
    cmp_expr  := add_expr [ CMPOP add_expr | ["not"] "in" "[" literal ("," literal)* "]" ]
    CMPOP     := "=" | "==" | "!=" | "<>" | "<" | "<=" | ">" | ">="
    add_expr  := mul_expr (("+" | "-") mul_expr)*
    mul_expr  := unary (("*" | "/") unary)*
    unary     := ("-" | "+") unary | atom
    atom      := NUMBER | STRING | "true" | "false" | IDENT | call | "(" or_expr ")"
    call      := FUNC "(" [or_expr ("," or_expr)*] ")"
    literal   := ["-"] NUMBER | STRING | "true" | "false"     (at most 64 per list)

Functions: ``round(x)`` / ``round(x, n)`` (n an integer literal -15..15, half away from zero as Excel),
``abs(x)``, ``min(a, b, ...)`` and ``max(a, b, ...)`` (2-16 arguments), ``coalesce(a, b, ...)`` (first
non-empty argument, 2-16), ``present(col)`` and ``empty(col)`` (conditions), ``prev(col)`` (the value of
``col`` in the previous row of the same partition; ``running_balance`` only).

Typing (checked when the rule is loaded): a *condition* (``required.when``, ``aggregate.where``) must be a
comparison, an ``in`` test, ``present``/``empty``, ``true``/``false`` or ``not``/``and``/``or`` of those.
An *expression* must be a value (number, column, call, arithmetic). For ``row_arithmetic`` and
``running_balance`` the expression may also be written as an equation ``target = expr`` or
``target == expr`` (either side may be the target): the target side must be exactly the rule's
``target_column`` / ``balance_column`` and the other side is the expression. ``qty * unit_price`` and
``amount == qty * unit_price`` therefore mean the same rule. Text literals are not allowed in arithmetic.

Identifiers resolve first to column ids of the rule's table, then (case-insensitively) to an ASCII defined
name of the home workbook whose ``refers_to`` is a number (``=0.05``) or one cell (``=Sheet!$B$2``).
Anything else is rejected at load with :class:`RuleLoadError`.

Limits (all raise typed errors): expression text 500 characters (contract), 200 tokens, nesting depth 32,
256 tree nodes; evaluation work (rows x tree nodes) at most ``RuleEngine.max_work`` per rule
(:class:`RuleLimitExceeded`). Arithmetic is exact :class:`~decimal.Decimal` with 34 significant digits;
overflow, invalid operations and division by zero give the error value ``#DIV/0!``/``#NUM!``.

Value semantics (documented and tested)
=======================================

* **Normalisation per column** (from the model's ``ColumnModel.type`` and ``locale``): numbers stay exact
  decimals as stored; numbers written as text in a numeric column go through N1 ``parse_amount`` (Persian
  and Arabic digits, separators, Rial/Toman); the column's header multiplier is applied and a ``toman``
  column is converted to Rial (x10) so mixed-unit columns compare in one base unit. Dates are compared as
  ISO dates: date cells directly, serials converted, text through N2 ``parse_date`` with the column's
  calendar (Jalali, Hijri, Gregorian). Text is compared through N3 ``match_key`` (Arabic/Persian yeh and
  kaf, digit sets, half-space and bidi controls folded) unless a rule says ``match: exact``.
* **Precision.** Values in a workbook are binary doubles. Before any numeric comparison both sides are
  rounded to 15 significant digits (Excel's own precision), then the rule's tolerance applies:
  ``|actual - expected| <= max(absolute, relative * |expected|)``. A tolerance of zero means exact at
  Excel precision.
* **Empty cells.** In arithmetic an empty cell is 0 (contract). ``present(c)`` is false and ``empty(c)``
  true for an empty cell or text of only spaces. In comparisons empty equals 0 against a number and ""
  against text. Rows whose cells are all empty are not table rows. Per kind: ``referential``,
  ``status_domain``, ``unique`` and ``sequence`` skip empty values (``required`` covers them);
  ``date_order`` skips them when ``skip_empty``; ``row_arithmetic`` does not test a row whose target and
  inputs are all empty; ``check_cell`` treats an empty check cell as a violation.
* **Error cells** (``#N/A``, ``#DIV/0!`` ...) and text that does not parse in a numeric or date column are
  *error values*. They propagate through arithmetic; a comparison with an error operand is false. A row
  where the checked value is an error is a violation (``detail.key`` ``rule.error_value``) - an error in a
  calculated column is a fault a reviewer must see. ``required`` treats an error as missing.
* **Uncomputed cells** (``RecalcResult.uncomputed``) are unknown: rows that need them are not tested.

Table rows: from the model's first data row; rows after its last data row are included while they are
contiguous and not blank (appended rows), stopping at a header or totals row or the first blank row; blank
rows inside the model's range are skipped. Each sheet is read once per ``check_all``.

Violations name the table, the row key (primary key columns, values as written), the sheet row and every
cell involved (``CellAddress`` with ``file_id``), so a reviewer can jump to them; ``expected`` and
``actual`` are set where the rule computes a value.

``compare`` tells pre-existing faults from new ones: a violation is identified by rule, table, row key
(folded) or, without a key, sheet row, and the sheets and columns of its cells - not by values, so a
pre-existing fault whose numbers moved stays pre-existing. Identities are counted as a multiset (two rows
sharing a duplicated key are two violations).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import itertools
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from decimal import (
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import Any

from pydantic import TypeAdapter

from desk.interfaces import CellSource, RecalcResult, RuleResult, TableObject
from desk.model.formula import context as formula_context
from desk.model.formula import names_from_defined
from desk.model.formula import parse as parse_formula
from desk.normalize.dates import parse_date
from desk.normalize.keys import match_key
from desk.normalize.numbers import parse_amount, to_ascii_digits
from desk.types import (
    AggregateQuantity,
    BoolValue,
    CellAddress,
    CellQuantity,
    CellValue,
    CheckCellRule,
    ColumnModel,
    ColumnQuantity,
    ColumnType,
    CrossEqualityRule,
    DateCellValue,
    DateOrderRule,
    EmptyValue,
    ErrorValue,
    ExcelError,
    FormulaUniformityRule,
    ItemStatus,
    LinkEnd,
    MessageTemplate,
    NumberValue,
    ReferentialRule,
    RequiredRule,
    RowArithmeticRule,
    Rule,
    RuleOutcome,
    RuleResults,
    RuleViolation,
    RunningBalanceRule,
    SequenceRule,
    StatusDomainRule,
    StatusTransitionRule,
    Support,
    TableModel,
    TextValue,
    Tolerance,
    TotalCoverageRule,
    UniqueRule,
    UnitConsistencyRule,
    WorkbookModel,
)
from desk.xlsx.reader import col_index, parse_range, serial_to_datetime

__all__ = [
    "MAX_DEPTH",
    "MAX_EXPRESSION_LENGTH",
    "MAX_NODES",
    "MAX_TOKENS",
    "WARN_SUPPORT",
    "CompiledExpression",
    "RuleEngine",
    "RuleError",
    "RuleLimitExceeded",
    "RuleLoadError",
    "RuleSourceMissing",
    "compile_condition",
    "compile_expression",
    "load_rule",
    "violation_identity",
]

MAX_EXPRESSION_LENGTH = 500
MAX_TOKENS = 200
MAX_DEPTH = 32
MAX_NODES = 256
MAX_STRING = 256
MAX_NUMBER_DIGITS = 30
MAX_LIST = 64
MAX_ARGS = 16
MAX_PATTERN = 100
MAX_SEQUENCE_VALUE = 256
MAX_MAGNITUDE = 308
"""Largest decimal exponent accepted from a cell (an IEEE double's range); larger is the error #NUM!."""
DEFAULT_MAX_WORK = 50_000_000
WARN_SUPPORT = 0.99
"""An unconfirmed rule newly violated warns when its support is at least this (contract RuleOutcome)."""

_RULE_ADAPTER: TypeAdapter[Rule] = TypeAdapter(Rule)
_FILE_ID = re.compile(r"^fil_[0-9A-Za-z][0-9A-Za-z_-]{0,63}$")


# ===========================================================================
# Typed errors
# ===========================================================================


class RuleError(ValueError):
    """Base of W2's typed errors. ``code`` is a stable machine-readable slug."""

    def __init__(self, code: str, message: str, *, position: int | None = None, rule_id: str | None = None):
        where = f" at {position}" if position is not None else ""
        who = f"{rule_id}: " if rule_id else ""
        super().__init__(f"{who}{code}{where}: {message}")
        self.code = code
        self.position = position
        self.rule_id = rule_id


class RuleLoadError(RuleError):
    """A rule or expression is malformed or does not fit the model (rejected at load)."""


class RuleLimitExceeded(RuleError):
    """Evaluation would exceed the work bound (rows x expression size)."""


class RuleSourceMissing(RuleError):
    """No cell source (or model) was given for a workbook the rule reads."""


# ===========================================================================
# Values
# ===========================================================================


@dataclasses.dataclass(frozen=True, slots=True)
class CellErr:
    """An error value: an Excel error code, an unparseable value or an unknown (uncomputed) cell."""

    code: str

    @property
    def unknown(self) -> bool:
        return self.code == "uncomputed"


UNCOMPUTED = CellErr("uncomputed")
DIV0 = CellErr("#DIV/0!")
NUM = CellErr("#NUM!")
VALUE = CellErr("#VALUE!")
UNPARSEABLE = CellErr("unparseable")

Val = Decimal | str | bool | dt.date | CellErr | None
"""A normalised value. None is empty."""

_CTX = Context(prec=34, rounding=ROUND_HALF_EVEN, Emax=999_999, Emin=-999_999)
_CTX.traps[InvalidOperation] = True
_CTX.traps[DivisionByZero] = True
_CTX.traps[Overflow] = True
_CTX15 = Context(prec=15, rounding=ROUND_HALF_EVEN, Emax=999_999, Emin=-999_999)
_ZERO = Decimal(0)


def r15(d: Decimal) -> Decimal:
    """Round to 15 significant digits (Excel precision)."""
    try:
        return _CTX15.plus(d)
    except ArithmeticError:  # pragma: no cover - magnitudes are bounded at read (MAX_MAGNITUDE)
        return d


def close(actual: Decimal, expected: Decimal, tol: Tolerance | None) -> bool:
    """``|a - e| <= max(absolute, relative * |e|)`` after rounding both to 15 significant digits."""
    a, e = r15(actual), r15(expected)
    if a == e:
        return True
    if tol is None:
        return False
    try:
        with localcontext(_CTX):
            diff = abs(a - e)
            bound = max(tol.absolute, tol.relative * abs(e))
    except ArithmeticError:
        return False
    return diff <= bound


def _bounded(d: Decimal) -> Decimal | CellErr:
    """Numbers beyond a double's range cannot come from a workbook: an error, never a huge string."""
    return d if d.is_finite() and -MAX_MAGNITUDE <= d.adjusted() <= MAX_MAGNITUDE else NUM


def _expected_value(v: Val) -> CellValue:
    """A computed expected value for display: numbers at Excel precision (15 significant digits)."""
    if isinstance(v, Decimal):
        return NumberValue(type="number", value=r15(v).normalize())
    return _to_cell_value(v)


def _blank_text(s: str) -> bool:
    return not s.strip()


def is_empty(v: Val) -> bool:
    return v is None or (isinstance(v, str) and _blank_text(v))


def canonical_text(v: Val) -> str:
    """Text form used for keys and messages: numbers without exponent or trailing zeros, ISO dates."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, Decimal):
        if v == v.to_integral_value():
            return str(int(v))
        return format(v.normalize(), "f")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, CellErr):
        return v.code
    return v


def _ascii_fold_table() -> dict[int, str | None]:
    import unicodedata

    table: dict[int, str | None] = {}
    for code in range(128):
        ch = chr(code)
        if ch in ".'`":
            table[code] = None
        elif unicodedata.category(ch)[0] in "PSZC":
            table[code] = " "
        else:
            table[code] = ch.lower()
    return table


_ASCII_FOLD = _ascii_fold_table()
_FOLD_CACHE: dict[str, str] = {}
_FOLD_CACHE_MAX = 200_000


def fold_text(t: str) -> str:
    """N3 ``match_key`` of a text, with an exact ASCII fast path and a bounded cache (same results)."""
    if t.isascii():
        return " ".join(t.translate(_ASCII_FOLD).split())
    k = _FOLD_CACHE.get(t)
    if k is None:
        k = match_key(t)
        if len(_FOLD_CACHE) >= _FOLD_CACHE_MAX:
            _FOLD_CACHE.clear()
        _FOLD_CACHE[t] = k
    return k


def fold(v: Val, mode: str = "match_key") -> str:
    """Key of a value for matching: exact canonical text, or N3 match_key of it."""
    t = canonical_text(v)
    return t if mode == "exact" else fold_text(t)


def _num(v: Val) -> Decimal | CellErr:
    """Operand of arithmetic: empty is 0, numbers as is, numeric text through N1, others an error."""
    if v is None:
        return _ZERO
    if isinstance(v, Decimal):
        return v
    if isinstance(v, CellErr):
        return v
    if isinstance(v, str):
        if _blank_text(v):
            return _ZERO
        a = parse_amount(v)
        return _bounded(a.value) if a.value is not None else UNPARSEABLE
    return VALUE  # bool and date are not numbers in rule arithmetic


def _to_cell_value(v: Val) -> CellValue:
    if v is None:
        return EmptyValue(type="empty")
    if isinstance(v, bool):
        return BoolValue(type="bool", value=v)
    if isinstance(v, Decimal):
        return NumberValue(type="number", value=v)
    if isinstance(v, dt.date):
        return DateCellValue(type="date", value=v.isoformat())
    if isinstance(v, CellErr):
        try:
            return ErrorValue(type="error", value=ExcelError(v.code))
        except ValueError:
            return TextValue(type="text", value=v.code)
    return TextValue(type="text", value=v[:32767])


def _from_cell_value(cv: CellValue) -> Any:
    """CellValue (RecalcResult) -> CellRecord value and type."""
    if isinstance(cv, NumberValue):
        return cv.value, "n"
    if isinstance(cv, TextValue):
        return cv.value, "s"
    if isinstance(cv, BoolValue):
        return cv.value, "b"
    if isinstance(cv, ErrorValue):
        return cv.value, "e"
    if isinstance(cv, DateCellValue):
        return dt.datetime.fromisoformat(cv.value), "d"
    return None, "empty"


# ===========================================================================
# Expression language: lexer
# ===========================================================================

_KEYWORDS = frozenset({"and", "or", "not", "in", "true", "false"})
_FUNCTIONS = frozenset({"round", "abs", "min", "max", "coalesce", "prev", "present", "empty"})
_CMP_OPS = frozenset({"=", "==", "!=", "<>", "<", "<=", ">", ">="})
_WS = " \t\r\n"


@dataclasses.dataclass(frozen=True, slots=True)
class _Tok:
    kind: str  # num, str, ident, kw, op, end
    text: str
    pos: int


def _lex(src: str) -> list[_Tok]:
    if not isinstance(src, str):
        raise RuleLoadError("not_text", "expression must be a string")
    if not src.strip():
        raise RuleLoadError("empty", "expression is empty")
    if len(src) > MAX_EXPRESSION_LENGTH:
        raise RuleLoadError("too_long", f"expression longer than {MAX_EXPRESSION_LENGTH} characters")
    toks: list[_Tok] = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        if ch in _WS:
            i += 1
            continue
        if len(toks) >= MAX_TOKENS:
            raise RuleLoadError("too_many_tokens", f"more than {MAX_TOKENS} tokens", position=i)
        if "0" <= ch <= "9":
            j = i
            while j < n and "0" <= src[j] <= "9":
                j += 1
            if j < n and src[j] == ".":
                k = j + 1
                while k < n and "0" <= src[k] <= "9":
                    k += 1
                if k == j + 1:
                    raise RuleLoadError("bad_number", "a decimal point needs digits after it", position=j)
                j = k
            text = src[i:j]
            if sum(c.isdigit() for c in text) > MAX_NUMBER_DIGITS:
                raise RuleLoadError("number_too_long", f"more than {MAX_NUMBER_DIGITS} digits", position=i)
            if j < n and (src[j].isalpha() or src[j] == "_" or src[j] == "."):
                raise RuleLoadError("bad_number", f"unexpected {src[j]!r} after a number", position=j)
            toks.append(_Tok("num", text, i))
            i = j
            continue
        if "a" <= ch <= "z":
            j = i
            while j < n and ("a" <= src[j] <= "z" or "0" <= src[j] <= "9" or src[j] == "_"):
                j += 1
            if j < n and (src[j].isalnum() or src[j] in "_."):
                raise RuleLoadError(
                    "bad_character", f"unexpected {src[j]!r} in an identifier (ids are [a-z0-9_])", position=j
                )
            text = src[i:j]
            if len(text) > 64:
                raise RuleLoadError(
                    "identifier_too_long", "identifiers are at most 64 characters", position=i
                )
            toks.append(_Tok("kw" if text in _KEYWORDS else "ident", text, i))
            i = j
            continue
        if ch in "\"'":
            j = src.find(ch, i + 1)
            if j < 0:
                raise RuleLoadError("unterminated_string", "string literal is not closed", position=i)
            body = src[i + 1 : j]
            if len(body) > MAX_STRING:
                raise RuleLoadError("string_too_long", f"string longer than {MAX_STRING}", position=i)
            if any(ord(c) < 32 or 0x7F <= ord(c) <= 0x9F for c in body):
                raise RuleLoadError("bad_character", "control character in a string", position=i)
            toks.append(_Tok("str", body, i))
            i = j + 1
            continue
        two = src[i : i + 2]
        if two in ("==", "!=", "<>", "<=", ">="):
            toks.append(_Tok("op", two, i))
            i += 2
            continue
        if ch in "+-*/(),[]=<>":
            toks.append(_Tok("op", ch, i))
            i += 1
            continue
        raise RuleLoadError("bad_character", f"unexpected character {ch!r}", position=i)
    toks.append(_Tok("end", "", n))
    return toks


# ===========================================================================
# Expression language: tree
# ===========================================================================


@dataclasses.dataclass(frozen=True, slots=True)
class Node:
    """A node of an expression tree. ``op`` is the node kind; ``args`` its children."""

    op: str  # num str bool col name prev call neg bin cmp in pred not and or
    value: Any = None
    args: tuple[Node, ...] = ()
    pos: int = 0

    def walk(self) -> Iterable[Node]:
        stack = [self]
        while stack:
            n = stack.pop()
            yield n
            stack.extend(reversed(n.args))


_COND_OPS = frozenset({"cmp", "in", "pred", "not", "and", "or", "bool"})
_VALUE_OPS = frozenset({"num", "str", "bool", "col", "name", "prev", "call", "neg", "bin"})


class _Parser:
    def __init__(self, toks: list[_Tok]):
        self.toks = toks
        self.i = 0
        self.depth = 0
        self.nodes = 0

    def peek(self) -> _Tok:
        return self.toks[self.i]

    def take(self) -> _Tok:
        t = self.toks[self.i]
        if t.kind != "end":
            self.i += 1
        return t

    def accept(self, kind: str, text: str | None = None) -> _Tok | None:
        t = self.peek()
        if t.kind == kind and (text is None or t.text == text):
            return self.take()
        return None

    def expect(self, kind: str, text: str) -> _Tok:
        t = self.peek()
        if t.kind == kind and t.text == text:
            return self.take()
        raise self.unexpected(t, f"expected {text!r}")

    @staticmethod
    def unexpected(t: _Tok, why: str) -> RuleLoadError:
        if t.kind == "end":
            return RuleLoadError("unexpected_end", f"expression ends early: {why}", position=t.pos)
        return RuleLoadError("unexpected_token", f"unexpected {t.text!r}: {why}", position=t.pos)

    def node(self, op: str, value: Any = None, args: tuple[Node, ...] = (), pos: int = 0) -> Node:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise RuleLoadError("too_many_nodes", f"more than {MAX_NODES} tree nodes", position=pos)
        return Node(op, value, args, pos)

    def enter(self, pos: int) -> None:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise RuleLoadError("too_deep", f"nesting deeper than {MAX_DEPTH}", position=pos)

    def leave(self) -> None:
        self.depth -= 1

    # grammar ---------------------------------------------------------------

    def parse(self) -> Node:
        n = self.or_expr()
        t = self.peek()
        if t.kind != "end":
            raise self.unexpected(t, "expected the end of the expression")
        return n

    def or_expr(self) -> Node:
        left = self.and_expr()
        while (t := self.accept("kw", "or")) is not None:
            left = self.node("or", None, (left, self.and_expr()), t.pos)
        return left

    def and_expr(self) -> Node:
        left = self.not_expr()
        while (t := self.accept("kw", "and")) is not None:
            left = self.node("and", None, (left, self.not_expr()), t.pos)
        return left

    def not_expr(self) -> Node:
        t = self.peek()
        if t.kind == "kw" and t.text == "not":
            self.take()
            self.enter(t.pos)
            inner = self.not_expr()
            self.leave()
            return self.node("not", None, (inner,), t.pos)
        return self.cmp_expr()

    def cmp_expr(self) -> Node:
        left = self.add_expr()
        t = self.peek()
        if t.kind == "op" and t.text in _CMP_OPS:
            self.take()
            right = self.add_expr()
            nxt = self.peek()
            if nxt.kind == "op" and nxt.text in _CMP_OPS:
                raise RuleLoadError("chained_comparison", "comparisons do not chain", position=nxt.pos)
            op = {"==": "=", "<>": "!="}.get(t.text, t.text)
            return self.node("cmp", op, (left, right), t.pos)
        negated = False
        nxt = self.toks[self.i + 1] if t.kind != "end" else t
        if t.kind == "kw" and t.text == "not" and nxt.kind == "kw" and nxt.text == "in":
            self.take()
            negated = True
            t = self.peek()
        if t.kind == "kw" and t.text == "in":
            self.take()
            self.expect("op", "[")
            items: list[Node] = [self.literal()]
            while self.accept("op", ","):
                items.append(self.literal())
                if len(items) > MAX_LIST:
                    raise RuleLoadError("bad_list", f"more than {MAX_LIST} items in a list", position=t.pos)
            self.expect("op", "]")
            return self.node("in", negated, (left, *items), t.pos)
        if negated:
            raise self.unexpected(t, "expected 'in'")
        return left

    def literal(self) -> Node:
        t = self.take()
        if t.kind == "str":
            return self.node("str", t.text, (), t.pos)
        if t.kind == "kw" and t.text in ("true", "false"):
            return self.node("bool", t.text == "true", (), t.pos)
        neg = False
        if t.kind == "op" and t.text == "-":
            neg = True
            t = self.take()
        if t.kind == "num":
            v = Decimal(t.text)
            return self.node("num", -v if neg else v, (), t.pos)
        raise RuleLoadError(
            "bad_list", "list items must be literals (numbers, strings, true, false)", position=t.pos
        )

    def add_expr(self) -> Node:
        left = self.mul_expr()
        while True:
            t = self.peek()
            if t.kind == "op" and t.text in "+-" and len(t.text) == 1:
                self.take()
                left = self.node("bin", t.text, (left, self.mul_expr()), t.pos)
            else:
                return left

    def mul_expr(self) -> Node:
        left = self.unary()
        while True:
            t = self.peek()
            if t.kind == "op" and t.text in ("*", "/"):
                self.take()
                left = self.node("bin", t.text, (left, self.unary()), t.pos)
            else:
                return left

    def unary(self) -> Node:
        t = self.peek()
        if t.kind == "op" and t.text in ("-", "+"):
            self.take()
            self.enter(t.pos)
            inner = self.unary()
            self.leave()
            return inner if t.text == "+" else self.node("neg", None, (inner,), t.pos)
        return self.atom()

    def atom(self) -> Node:
        t = self.take()
        if t.kind == "num":
            return self.node("num", Decimal(t.text), (), t.pos)
        if t.kind == "str":
            return self.node("str", t.text, (), t.pos)
        if t.kind == "kw" and t.text in ("true", "false"):
            return self.node("bool", t.text == "true", (), t.pos)
        if t.kind == "op" and t.text == "(":
            self.enter(t.pos)
            inner = self.or_expr()
            self.expect("op", ")")
            self.leave()
            return inner
        if t.kind == "ident":
            if self.peek().kind == "op" and self.peek().text == "(":
                return self.call(t)
            return self.node("col", t.text, (), t.pos)
        raise self.unexpected(t, "expected a number, string, column or '('")

    def call(self, name: _Tok) -> Node:
        if name.text not in _FUNCTIONS:
            raise RuleLoadError("unknown_function", f"unknown function {name.text!r}", position=name.pos)
        self.expect("op", "(")
        self.enter(name.pos)
        args: list[Node] = []
        if not self.accept("op", ")"):
            args.append(self.or_expr())
            while self.accept("op", ","):
                args.append(self.or_expr())
                if len(args) > MAX_ARGS:
                    raise RuleLoadError("bad_arity", f"more than {MAX_ARGS} arguments", position=name.pos)
            self.expect("op", ")")
        self.leave()
        fn = name.text
        if fn in ("present", "empty"):
            if len(args) != 1 or args[0].op != "col":
                raise RuleLoadError("bad_arity", f"{fn}() takes one column id", position=name.pos)
            return self.node("pred", fn, (args[0],), name.pos)
        if fn == "prev":
            if len(args) != 1 or args[0].op != "col":
                raise RuleLoadError("bad_arity", "prev() takes one column id", position=name.pos)
            return self.node("prev", args[0].value, (), name.pos)
        lo, hi = {"round": (1, 2), "abs": (1, 1), "min": (2, MAX_ARGS), "max": (2, MAX_ARGS)}.get(
            fn, (2, MAX_ARGS)
        )
        if not lo <= len(args) <= hi:
            raise RuleLoadError("bad_arity", f"{fn}() takes {lo}-{hi} arguments", position=name.pos)
        if fn == "round" and len(args) == 2:
            a = args[1]
            digits = (
                a.value
                if a.op == "num"
                else (-a.args[0].value if a.op == "neg" and a.args[0].op == "num" else None)
            )
            if digits is None or digits != digits.to_integral_value() or not -15 <= digits <= 15:
                raise RuleLoadError(
                    "bad_round_digits", "round() digits must be an integer literal -15..15", position=a.pos
                )
        return self.node("call", fn, tuple(args), name.pos)


def _check_types(n: Node, want: str) -> None:
    """want: 'value' (arithmetic operand / comparison operand) or 'cond'."""
    if want == "cond":
        if n.op not in _COND_OPS:
            raise RuleLoadError(
                "type_error", "a condition must be a comparison, in, present/empty or logic", position=n.pos
            )
    elif n.op not in _VALUE_OPS:
        raise RuleLoadError("type_error", "a value was expected, not a condition", position=n.pos)
    if n.op in ("and", "or", "not"):
        for a in n.args:
            _check_types(a, "cond")
    elif n.op == "cmp":
        for a in n.args:
            _check_types(a, "value")
    elif n.op == "in":
        _check_types(n.args[0], "value")
    elif n.op in ("bin", "neg"):
        for a in n.args:
            _check_types(a, "value")
            if a.op in ("str", "bool"):
                raise RuleLoadError("type_error", "text and true/false are not numbers", position=a.pos)
    elif n.op == "call":
        for a in n.args:
            _check_types(a, "value")
            if n.value != "coalesce" and a.op in ("str", "bool"):
                raise RuleLoadError("type_error", f"{n.value}() needs numbers", position=a.pos)


@dataclasses.dataclass(frozen=True, slots=True)
class CompiledExpression:
    """A parsed and checked expression or condition.

    ``tree`` is the expression (for an equation: the side that is not the target); ``columns`` are the
    column ids it reads (including ``prev`` columns); ``names`` the defined names it reads; ``nodes`` its
    size (the work per row).
    """

    text: str
    kind: str  # expression | condition
    tree: Node
    columns: tuple[str, ...]
    prev_columns: tuple[str, ...]
    names: tuple[str, ...]
    nodes: int
    target: str | None = None  # the equation's target column, when written as an equation


def _parse(text: str) -> Node:
    return _Parser(_lex(text)).parse()


def _resolve(tree: Node, columns: set[str], names: set[str]) -> Node:
    """Replace col nodes that name a defined name by name nodes; reject unknown identifiers."""

    def fix(n: Node) -> Node:
        if n.op == "col":
            if n.value in columns:
                return n
            if n.value in names:
                return Node("name", n.value, (), n.pos)
            raise RuleLoadError(
                "unknown_identifier", f"{n.value!r} is not a column of the table", position=n.pos
            )
        if n.op in ("prev",) and n.value not in columns:
            raise RuleLoadError(
                "unknown_identifier", f"{n.value!r} is not a column of the table", position=n.pos
            )
        if n.op == "pred" and n.args[0].value not in columns:
            raise RuleLoadError(
                "unknown_identifier", f"{n.args[0].value!r} is not a column of the table", position=n.pos
            )
        if not n.args or n.op == "pred":
            return n
        return dataclasses.replace(n, args=tuple(fix(a) for a in n.args))

    return fix(tree)


def _finish(text: str, kind: str, tree: Node, target: str | None) -> CompiledExpression:
    cols: list[str] = []
    prev: list[str] = []
    nm: list[str] = []
    count = 0
    for n in tree.walk():
        count += 1
        if n.op == "col" and n.value not in cols:
            cols.append(n.value)
        elif n.op == "pred" and n.args[0].value not in cols:
            cols.append(n.args[0].value)
        elif n.op == "prev":
            if n.value not in prev:
                prev.append(n.value)
        elif n.op == "name" and n.value not in nm:
            nm.append(n.value)
    return CompiledExpression(text, kind, tree, tuple(cols), tuple(prev), tuple(nm), count, target)


def compile_expression(
    text: str,
    columns: Iterable[str],
    *,
    names: Iterable[str] = (),
    target: str | None = None,
    allow_prev: bool = False,
) -> CompiledExpression:
    """Parse and check a rule expression. With ``target`` an equation ``target = expr`` is accepted.

    Raises :class:`RuleLoadError` for anything malformed.
    """
    cols = set(columns)
    tree = _parse(text)
    eq_target: str | None = None
    if tree.op == "cmp" and tree.value == "=":
        if target is None:
            raise RuleLoadError(
                "type_error",
                "an equation is allowed only for row arithmetic and running balance",
                position=tree.pos,
            )
        left, right = tree.args
        if left.op == "col" and left.value == target:
            tree = right
        elif right.op == "col" and right.value == target:
            tree = left
        else:
            raise RuleLoadError(
                "not_an_equation_target",
                f"one side of the equation must be the column {target!r}",
                position=tree.pos,
            )
        eq_target = target
    _check_types(tree, "value")
    if tree.op in ("str", "bool"):
        raise RuleLoadError("type_error", "an expression must compute a number", position=tree.pos)
    tree = _resolve(tree, cols, set(names) - cols)
    if not allow_prev and any(n.op == "prev" for n in tree.walk()):
        raise RuleLoadError(
            "prev_not_allowed", "prev() is allowed only in running_balance", position=tree.pos
        )
    return _finish(text, "expression", tree, eq_target)


def compile_condition(text: str, columns: Iterable[str], *, names: Iterable[str] = ()) -> CompiledExpression:
    """Parse and check a row condition. Raises :class:`RuleLoadError`."""
    cols = set(columns)
    tree = _parse(text)
    _check_types(tree, "cond")
    tree = _resolve(tree, cols, set(names) - cols)
    if any(n.op == "prev" for n in tree.walk()):
        raise RuleLoadError(
            "prev_not_allowed", "prev() is allowed only in running_balance", position=tree.pos
        )
    return _finish(text, "condition", tree, None)


# ===========================================================================
# Expression language: evaluation (closures over column arrays)
# ===========================================================================

Fn = Callable[[int], Val]


def _cmp_values(op: str, a: Val, b: Val) -> bool:
    if isinstance(a, CellErr) or isinstance(b, CellErr):
        return False
    # Bring empty to the other side's type.
    if a is None and b is None:
        return op in ("=", "<=", ">=")
    if isinstance(a, bool) or isinstance(b, bool):
        if isinstance(a, bool) and isinstance(b, bool):
            return _order(op, int(a), int(b))
        return op == "!="
    if isinstance(a, dt.date) or isinstance(b, dt.date):
        da, db = _as_date(a), _as_date(b)
        if da is None or db is None:
            return op == "!="
        return _order(op, da, db)
    if isinstance(a, Decimal) or isinstance(b, Decimal):
        na, nb = _num(a), _num(b)
        if isinstance(na, CellErr) or isinstance(nb, CellErr):
            # text that is not a number against a number
            return op == "!="
        return _order(op, r15(na), r15(nb))
    ta = fold_text(a or "")
    tb = fold_text(b or "")
    return _order(op, ta, tb)


def _as_date(v: Val) -> dt.date | None:
    if isinstance(v, dt.date):
        return v
    if isinstance(v, str):
        return parse_date(v).iso
    return None


def _order(op: str, a: Any, b: Any) -> bool:
    if op == "=":
        return a == b
    if op == "!=":
        return a != b
    if op == "<":
        return a < b
    if op == "<=":
        return a <= b
    if op == ">":
        return a > b
    return a >= b


def _arith(op: str, a: Val, b: Val) -> Val:
    x, y = _num(a), _num(b)
    if isinstance(x, CellErr):
        return x
    if isinstance(y, CellErr):
        return y
    try:
        if op == "+":
            return _CTX.add(x, y)
        if op == "-":
            return _CTX.subtract(x, y)
        if op == "*":
            return _CTX.multiply(x, y)
        return _CTX.divide(x, y)
    except DivisionByZero:
        return DIV0
    except (InvalidOperation, Overflow):
        return DIV0 if op == "/" and y == 0 else NUM


@dataclasses.dataclass
class _Env:
    """What compiled closures read: normalised column arrays, defined-name values, previous-row index."""

    columns: Mapping[str, Sequence[Val]]
    names: Mapping[str, Val]
    prev_index: Sequence[int] | None = None


def _build(n: Node, env: _Env) -> Fn:
    op = n.op
    if op == "num" or op == "str" or op == "bool":
        v = n.value
        return lambda i: v
    if op == "col":
        arr = env.columns[n.value]
        return arr.__getitem__
    if op == "name":
        v = env.names.get(n.value)
        return lambda i: v
    if op == "prev":
        arr = env.columns[n.value]
        pidx = env.prev_index
        if pidx is None:  # pragma: no cover - guarded at load
            raise RuleLoadError("prev_not_allowed", "prev() outside running_balance")
        return lambda i: arr[pidx[i]] if pidx[i] >= 0 else None
    if op == "neg":
        f = _build(n.args[0], env)

        def neg(i: int) -> Val:
            x = _num(f(i))
            return x if isinstance(x, CellErr) else _CTX.minus(x)

        return neg
    if op == "bin":
        fa, fb = _build(n.args[0], env), _build(n.args[1], env)
        o = n.value
        return lambda i: _arith(o, fa(i), fb(i))
    if op == "call":
        fns = [_build(a, env) for a in n.args]
        name = n.value
        if name == "abs":
            f0 = fns[0]

            def fabs(i: int) -> Val:
                x = _num(f0(i))
                return x if isinstance(x, CellErr) else abs(x)

            return fabs
        if name == "round":
            f0 = fns[0]
            a1 = n.args[1] if len(n.args) > 1 else None
            digits = 0 if a1 is None else int(a1.value if a1.op == "num" else -a1.args[0].value)
            q = Decimal(1).scaleb(-digits)

            def fround(i: int) -> Val:
                x = _num(f0(i))
                if isinstance(x, CellErr):
                    return x
                try:
                    return x.quantize(q, rounding=ROUND_HALF_UP, context=_CTX)
                except InvalidOperation:
                    return NUM

            return fround
        if name in ("min", "max"):
            pick = min if name == "min" else max

            def fminmax(i: int) -> Val:
                vals = []
                for f in fns:
                    x = _num(f(i))
                    if isinstance(x, CellErr):
                        return x
                    vals.append(x)
                return pick(vals)

            return fminmax
        if name == "coalesce":

            def fco(i: int) -> Val:
                for f in fns:
                    x = f(i)
                    if not is_empty(x):
                        return x
                return None

            return fco
        raise RuleLoadError("unknown_function", name)  # pragma: no cover - parser rejects
    if op == "cmp":
        fa, fb = _build(n.args[0], env), _build(n.args[1], env)
        o = n.value
        return lambda i: _cmp_values(o, fa(i), fb(i))
    if op == "in":
        f0 = _build(n.args[0], env)
        items = [a.value for a in n.args[1:]]
        negated = bool(n.value)

        def fin(i: int) -> Val:
            x = f0(i)
            if isinstance(x, CellErr):
                return False
            hit = any(_cmp_values("=", x, it) for it in items)
            return hit != negated

        return fin
    if op == "pred":
        arr = env.columns[n.args[0].value]
        if n.value == "present":
            return lambda i: not is_empty(arr[i])
        return lambda i: is_empty(arr[i])
    if op == "not":
        f0 = _build(n.args[0], env)
        return lambda i: not f0(i)
    if op == "and":
        fa, fb = _build(n.args[0], env), _build(n.args[1], env)
        return lambda i: bool(fa(i)) and bool(fb(i))
    if op == "or":
        fa, fb = _build(n.args[0], env), _build(n.args[1], env)
        return lambda i: bool(fa(i)) or bool(fb(i))
    raise RuleLoadError("internal", f"unknown node {op}")  # pragma: no cover


# ===========================================================================
# Restricted patterns (sequence)
# ===========================================================================


@dataclasses.dataclass(frozen=True, slots=True)
class _PatItem:
    chars: Callable[[str], bool]
    lo: int
    hi: int


@dataclasses.dataclass(frozen=True, slots=True)
class _Pattern:
    """A sequence pattern: ``PO-{n}`` templates or a restricted regular expression.

    Restricted regex: literals, ``.``, ``\\d \\w \\s`` and escaped punctuation, simple classes ``[A-Z0-9_-]``,
    quantifiers ``? * + {m} {m,n}`` (bounds <= 64), anchors ``^ $``. No groups, alternation, backreferences
    or lookaround. Matching is a linear-time position-set simulation, never backtracking.
    """

    text: str
    template: re.Pattern[str] | None
    items: tuple[_PatItem, ...]
    anchored_start: bool
    anchored_end: bool

    def number(self, value: str) -> int | None:
        """The sequence number of a value, or None when it does not match the pattern."""
        v = to_ascii_digits(value)
        if len(v) > MAX_SEQUENCE_VALUE:
            return None
        if self.template is not None:
            m = self.template.fullmatch(v)
            return int(m.group(1)) if m else None
        if not self._match(v):
            return None
        return _last_number(v)

    def cost(self, value: str) -> int:
        """Work units ``_match`` spends on ``value`` (charged to the rule's work budget)."""
        return len(self.items) * (len(value) + 1)

    def _match(self, v: str) -> bool:
        """Position-set simulation, O(items x len(v)): for each item, the run of matching characters
        from every position is precomputed once, and the positions reachable after the item are marked
        as intervals in a difference array, so no position is ever revisited per repeat count."""
        n = len(v)
        pos = [False] * (n + 1)
        if self.anchored_start:
            pos[0] = True
        else:
            pos = [True] * (n + 1)
        for it in self.items:
            run = [0] * (n + 1)  # run[p]: matching characters starting at p
            for p in range(n - 1, -1, -1):
                run[p] = run[p + 1] + 1 if it.chars(v[p]) else 0
            diff = [0] * (n + 2)
            for p in range(n + 1):
                if not pos[p]:
                    continue
                top = p + min(it.hi, run[p])
                bottom = p + it.lo
                if bottom <= top:
                    diff[bottom] += 1
                    diff[top + 1] -= 1
            acc = 0
            any_pos = False
            for p in range(n + 1):
                acc += diff[p]
                pos[p] = acc > 0
                any_pos = any_pos or pos[p]
            if not any_pos:
                return False
        return pos[n] if self.anchored_end else any(pos)


_DIGIT_RUN = re.compile(r"[0-9]+")
MAX_SEQUENCE_DIGITS = 30  # a longer digit run is not a sequence number (and int() of it may be refused)


def _last_number(v: str) -> int | None:
    runs = _DIGIT_RUN.findall(to_ascii_digits(v))
    if not runs or len(runs[-1]) > MAX_SEQUENCE_DIGITS:
        return None
    return int(runs[-1])


def _compile_pattern(text: str) -> _Pattern:
    if len(text) > MAX_PATTERN:
        raise RuleLoadError("bad_pattern", f"pattern longer than {MAX_PATTERN}")
    if "{n}" in text:
        if text.count("{n}") != 1:
            raise RuleLoadError("bad_pattern", "a template has exactly one {n}")
        a, b = text.split("{n}")
        return _Pattern(text, re.compile(re.escape(a) + r"([0-9]{1,30})" + re.escape(b)), (), True, True)
    i, n = 0, len(text)
    start = end = False
    if text.startswith("^"):
        start, i = True, 1
    if text.endswith("$") and not text.endswith("\\$"):
        end, n = True, n - 1
    items: list[_PatItem] = []
    while i < n:
        ch = text[i]
        if ch in "()|":
            raise RuleLoadError("bad_pattern", "groups and alternation are not allowed", position=i)
        if ch == "\\":
            if i + 1 >= n:
                raise RuleLoadError("bad_pattern", "dangling backslash", position=i)
            e = text[i + 1]
            pred: Callable[[str], bool]
            if e == "d":
                pred = str.isdigit
            elif e == "w":
                pred = lambda c: c.isalnum() or c == "_"  # noqa: E731
            elif e == "s":
                pred = str.isspace
            elif not e.isalnum():
                pred = e.__eq__
            else:
                raise RuleLoadError("bad_pattern", f"escape \\{e} is not allowed", position=i)
            i += 2
        elif ch == "[":
            j = text.find("]", i + 1)
            if j < 0:
                raise RuleLoadError("bad_pattern", "unclosed character class", position=i)
            pred = _char_class(text[i + 1 : j], i)
            i = j + 1
        elif ch == ".":
            pred = lambda c: True  # noqa: E731
            i += 1
        elif ch in "?*+{":
            raise RuleLoadError("bad_pattern", "quantifier without something to repeat", position=i)
        else:
            pred = ch.__eq__
            i += 1
        lo, hi = 1, 1
        if i < n and text[i] in "?*+{":
            q = text[i]
            if q == "?":
                lo, hi, i = 0, 1, i + 1
            elif q == "*":
                lo, hi, i = 0, MAX_SEQUENCE_VALUE, i + 1
            elif q == "+":
                lo, hi, i = 1, MAX_SEQUENCE_VALUE, i + 1
            else:
                m = re.match(r"\{([0-9]{1,2})(?:,([0-9]{1,2}))?\}", text[i:])
                if not m:
                    raise RuleLoadError("bad_pattern", "quantifier must be {m} or {m,n}", position=i)
                lo = int(m.group(1))
                hi = int(m.group(2)) if m.group(2) else lo
                if hi < lo or hi > 64:
                    raise RuleLoadError(
                        "bad_pattern", "quantifier bounds must be 0 <= m <= n <= 64", position=i
                    )
                i += m.end()
            if i < n and text[i] in "?*+{":
                raise RuleLoadError("bad_pattern", "nested quantifiers are not allowed", position=i)
        items.append(_PatItem(pred, lo, hi))
        if len(items) > 32:
            raise RuleLoadError("bad_pattern", "pattern too long")
    return _Pattern(text, None, tuple(items), start, end)


def _char_class(body: str, pos: int) -> Callable[[str], bool]:
    if not body:
        raise RuleLoadError("bad_pattern", "empty character class", position=pos)
    negate = body.startswith("^")
    if negate:
        body = body[1:]
    singles: set[str] = set()
    ranges: list[tuple[str, str]] = []
    preds: list[Callable[[str], bool]] = []
    i = 0
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            e = body[i + 1]
            if e == "d":
                preds.append(str.isdigit)
            elif e == "w":
                preds.append(lambda ch: ch.isalnum() or ch == "_")
            elif e == "s":
                preds.append(str.isspace)
            else:
                singles.add(e)
            i += 2
            continue
        if i + 2 < len(body) and body[i + 1] == "-":
            ranges.append((c, body[i + 2]))
            i += 3
            continue
        singles.add(c)
        i += 1

    def pred(ch: str) -> bool:
        hit = ch in singles or any(a <= ch <= b for a, b in ranges) or any(p(ch) for p in preds)
        return hit != negate

    return pred


# ===========================================================================
# Loading rules against a model
# ===========================================================================


@dataclasses.dataclass(frozen=True, slots=True)
class LoadedRule:
    """A rule checked against its model: expressions compiled, tables and columns resolved."""

    rule: Any
    expression: CompiledExpression | None = None
    condition: CompiledExpression | None = None
    left_where: CompiledExpression | None = None
    right_where: CompiledExpression | None = None
    pattern: _Pattern | None = None


def _table(model: WorkbookModel, table_id: str, rule_id: str) -> TableModel:
    for t in model.tables:
        if t.id == table_id:
            return t
    raise RuleLoadError("unknown_table", f"table {table_id!r} is not in the model", rule_id=rule_id)


def _cols(t: TableModel, ids: Iterable[str], rule_id: str) -> None:
    have = {c.id for c in t.columns}
    for c in ids:
        if c not in have:
            raise RuleLoadError("unknown_column", f"column {c!r} is not in table {t.id!r}", rule_id=rule_id)


def _name_ids(model: WorkbookModel) -> list[str]:
    out = []
    for d in model.defined_names:
        if d.scope_sheet is None and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", d.name):
            out.append(d.name.lower())
    return out


def _model_for(
    file_id: str, home: WorkbookModel, models: Mapping[str, WorkbookModel] | None, rule_id: str
) -> WorkbookModel:
    if file_id == home.file.file_id:
        return home
    if models and file_id in models:
        return models[file_id]
    raise RuleSourceMissing("missing_model", f"no workbook model for {file_id}", rule_id=rule_id)


def load_rule(
    rule: Rule | Mapping[str, Any],
    model: WorkbookModel,
    models: Mapping[str, WorkbookModel] | None = None,
) -> LoadedRule:
    """Validate a rule (a pydantic Rule or its JSON) against the model and compile its expressions.

    Raises :class:`RuleLoadError` for a malformed rule, expression or pattern, an unknown table or column,
    and :class:`RuleSourceMissing` when a cross-workbook rule names a workbook without a model.
    """
    if isinstance(rule, Mapping):
        try:
            rule = _RULE_ADAPTER.validate_python(rule)
        except Exception as e:  # pydantic ValidationError -> typed
            raise RuleLoadError("invalid_rule", str(e).splitlines()[0] if str(e) else "invalid rule") from e
    rid = rule.id
    names = _name_ids(model)
    try:
        if isinstance(rule, RowArithmeticRule):
            t = _table(model, rule.table_id, rid)
            _cols(t, [rule.target_column], rid)
            ex = compile_expression(
                rule.expression, [c.id for c in t.columns], names=names, target=rule.target_column
            )
            return LoadedRule(rule, expression=ex)
        if isinstance(rule, RunningBalanceRule):
            t = _table(model, rule.table_id, rid)
            _cols(t, [rule.balance_column, *rule.partition_by, *rule.order_by], rid)
            ex = compile_expression(
                rule.expression,
                [c.id for c in t.columns],
                names=names,
                target=rule.balance_column,
                allow_prev=True,
            )
            return LoadedRule(rule, expression=ex)
        if isinstance(rule, RequiredRule):
            t = _table(model, rule.table_id, rid)
            _cols(t, rule.columns, rid)
            cond = compile_condition(rule.when, [c.id for c in t.columns], names=names) if rule.when else None
            return LoadedRule(rule, condition=cond)
        if isinstance(rule, CrossEqualityRule):
            wheres = []
            for q in (rule.left, rule.right):
                where = None
                if isinstance(q, (AggregateQuantity, ColumnQuantity)):
                    m = _model_for(q.file_id, model, models, rid)
                    t = _table(m, q.table_id, rid)
                    ids = [q.column_id]
                    if isinstance(q, AggregateQuantity):
                        ids += [q.group_by] if q.group_by else []
                    else:
                        ids.append(q.key_column)
                    _cols(t, ids, rid)
                    if isinstance(q, AggregateQuantity) and q.where:
                        where = compile_condition(q.where, [c.id for c in t.columns], names=_name_ids(m))
                elif isinstance(q, CellQuantity) and q.address.file_id:
                    _model_for(q.address.file_id, model, models, rid)
                wheres.append(where)
            lg, rg = _grouping(rule.left), _grouping(rule.right)
            if (lg == "grouped" and rg == "scalar") or (lg == "scalar" and rg == "grouped"):
                raise RuleLoadError(
                    "bad_quantities", "a grouped side needs a keyed column or grouped side", rule_id=rid
                )
            return LoadedRule(rule, left_where=wheres[0], right_where=wheres[1])
        if isinstance(rule, CheckCellRule):
            if rule.cell.file_id:
                _model_for(rule.cell.file_id, model, models, rid)
            return LoadedRule(rule)
        if isinstance(rule, TotalCoverageRule):
            t = _table(model, rule.table_id, rid)
            _cols(t, [rule.column_id, *rule.criteria_columns], rid)
            return LoadedRule(rule)
        if isinstance(rule, FormulaUniformityRule):
            t = _table(model, rule.table_id, rid)
            _cols(t, [rule.column_id], rid)
            return LoadedRule(rule)
        if isinstance(rule, UniqueRule):
            _cols(_table(model, rule.table_id, rid), rule.columns, rid)
            return LoadedRule(rule)
        if isinstance(rule, SequenceRule):
            _cols(_table(model, rule.table_id, rid), [rule.column_id, *rule.partition_by], rid)
            return LoadedRule(rule, pattern=_compile_pattern(rule.pattern) if rule.pattern else None)
        if isinstance(rule, ReferentialRule):
            _cols(_table(model, rule.table_id, rid), rule.columns, rid)
            target = rule.target
            if target.table_id:
                tm = _model_for(target.file_id, model, models, rid)
                tt = _table(tm, target.table_id, rid)
                _cols(tt, target.column_ids, rid)
                if len(target.column_ids) != len(rule.columns):
                    raise RuleLoadError(
                        "bad_target", "target key columns must match the referencing columns", rule_id=rid
                    )
            elif target.range is None:
                raise RuleLoadError("bad_target", "the target needs a table or a range", rule_id=rid)
            elif len(rule.columns) != 1:
                raise RuleLoadError("bad_target", "a range target takes one referencing column", rule_id=rid)
            return LoadedRule(rule)
        if isinstance(rule, DateOrderRule):
            _cols(_table(model, rule.table_id, rid), rule.columns, rid)
            return LoadedRule(rule)
        if isinstance(rule, StatusDomainRule):
            _cols(_table(model, rule.table_id, rid), [rule.column_id], rid)
            return LoadedRule(rule)
        if isinstance(rule, StatusTransitionRule):
            _cols(_table(model, rule.table_id, rid), [rule.column_id, *rule.key_columns], rid)
            return LoadedRule(rule)
        if isinstance(rule, UnitConsistencyRule):
            ids = [*rule.column_ids] + ([rule.selector_column] if rule.selector_column else [])
            _cols(_table(model, rule.table_id, rid), ids, rid)
            return LoadedRule(rule)
    except RuleError as e:
        if e.rule_id is None:
            raise type(e)(e.code, str(e).split(": ", 1)[-1], position=e.position, rule_id=rid) from e
        raise
    raise RuleLoadError("unknown_kind", "unknown rule kind", rule_id=rid)


def _grouping(q: Any) -> str:
    if isinstance(q, ColumnQuantity):
        return "column"
    if isinstance(q, AggregateQuantity) and q.group_by:
        return "grouped"
    return "scalar"


# ===========================================================================
# Workspace: books, sheets and tables read once per check_all
# ===========================================================================


@dataclasses.dataclass(slots=True)
class _Rec:
    """Cell record reduced to what rules need (value replaced from RecalcResult when given)."""

    value: Any
    type: str
    formula: str | None
    formula_r1c1: str | None


_NUMERIC_TYPES = frozenset({ColumnType.amount, ColumnType.decimal, ColumnType.integer, ColumnType.percent})
_LANG = {"persian": "fa", "arabic_indic": "ar"}


class _Table:
    """One table in one workbook version: its data rows and normalised column arrays."""

    def __init__(self, book: _Book, model: TableModel):
        self.book = book
        self.model = model
        self.id = model.id
        self.sheet = model.sheet
        self.columns: dict[str, ColumnModel] = {c.id: c for c in model.columns}
        self.col_index = {c.id: col_index(c.letter) for c in model.columns}
        grid = book.grid(model.sheet)
        idxs = set(self.col_index.values())
        self.rows: list[int] = []
        totals = set(model.totals_rows)
        headers = set(model.header_rows)
        last_known = max(model.last_data_row, model.first_data_row - 1)
        r = model.first_data_row
        max_row = max(grid) if grid else 0
        while r <= max_row:
            cells = grid.get(r)
            filled = False
            if cells is not None:
                for c in idxs:
                    rc = cells.get(c)
                    if rc is not None and not _rec_blank(rc):
                        filled = True
                        break
            if r in totals or r in headers:
                if r > last_known:
                    break
            elif filled:
                self.rows.append(r)
            elif r > last_known:
                break
            r += 1
        self._grid = grid
        self._norm: dict[str, list[Val]] = {}
        self._raw: dict[str, list[Val]] = {}
        self._keys: list[dict[str, str | int] | None] | None = None
        pk = next((k for k in model.keys if k.kind == "primary"), model.keys[0] if model.keys else None)
        self.key_columns: tuple[str, ...] = tuple(pk.columns) if pk else ()

    def __len__(self) -> int:
        return len(self.rows)

    def rec(self, i: int, col: str) -> _Rec | None:
        cells = self._grid.get(self.rows[i])
        return cells.get(self.col_index[col]) if cells else None

    def raw(self, col: str) -> list[Val]:
        """Values as stored (numbers, text, dates), without column normalisation."""
        if col not in self._raw:
            c = self.col_index[col]
            out: list[Val] = []
            for r in self.rows:
                cells = self._grid.get(r)
                out.append(_rec_value(cells.get(c)) if cells else None)
            self._raw[col] = out
        return self._raw[col]

    def values(self, col: str) -> list[Val]:
        """Values normalised for the column's type and locale (see the module docstring)."""
        if col not in self._norm:
            cm = self.columns[col]
            self._norm[col] = [_normalise(v, cm) for v in self.raw(col)]
        return self._norm[col]

    def address(self, i: int, col: str) -> CellAddress:
        return CellAddress(
            file_id=self.book.file_id_or_none,
            sheet=self.sheet,
            cell=f"{self.columns[col].letter}{self.rows[i]}",
        )

    def row_key(self, i: int) -> dict[str, str | int] | None:
        if self._keys is None:
            if not self.key_columns:
                self._keys = [None] * len(self.rows)
            else:
                arrays = [self.raw(c) for c in self.key_columns]
                keys: list[dict[str, str | int] | None] = []
                for j in range(len(self.rows)):
                    k: dict[str, str | int] = {}
                    for c, arr in zip(self.key_columns, arrays, strict=True):
                        v = arr[j]
                        if is_empty(v) or isinstance(v, CellErr):
                            k = {}
                            break
                        if isinstance(v, Decimal) and v == v.to_integral_value() and abs(v) < 10**15:
                            k[c] = int(v)
                        else:
                            k[c] = canonical_text(v)
                    keys.append(k or None)
                self._keys = keys
        return self._keys[i]

    def violation(
        self,
        i: int,
        cols: Sequence[str],
        expected: CellValue | None = None,
        actual: CellValue | None = None,
        detail: MessageTemplate | None = None,
        extra_cells: Sequence[CellAddress] = (),
    ) -> RuleViolation:
        return RuleViolation(
            table_id=self.id,
            row_key=self.row_key(i),
            row=self.rows[i],
            cells=[self.address(i, c) for c in dict.fromkeys(cols)] + list(extra_cells),
            expected=expected,
            actual=actual,
            detail=detail,
        )


def _rec_blank(rec: _Rec) -> bool:
    v = rec.value
    return v is None or (isinstance(v, str) and not v.strip() and rec.formula is None)


def _rec_value(rec: _Rec | None) -> Val:
    if rec is None:
        return None
    if rec.type == "uncomputed":
        return UNCOMPUTED
    v = rec.value
    if v is None:
        return None
    if isinstance(v, ExcelError):
        return CellErr(str(v.value))
    if isinstance(v, Decimal):
        return _bounded(v)
    if isinstance(v, bool | str):
        return v
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    return str(v)


def _normalise(v: Val, cm: ColumnModel) -> Val:
    if v is None or isinstance(v, CellErr | bool):
        return v
    t = cm.type
    loc = cm.locale
    if t in _NUMERIC_TYPES:
        unit_given = False
        if isinstance(v, str):
            if _blank_text(v):
                return None
            a = parse_amount(v, locale_hint=_LANG.get(str(loc.digit_set.value)))
            if a.value is None:
                return UNPARSEABLE
            if isinstance(_bounded(a.value), CellErr):
                return NUM
            unit_given = a.unit is not None
            num = a.value
            if a.unit == "percent":
                num = _CTX.divide(num, Decimal(100))
        elif isinstance(v, Decimal):
            num = v
        else:
            return VALUE
        if not unit_given:
            if loc.multiplier != 1:
                num = _CTX.multiply(num, loc.multiplier)
            if (loc.unit or "").strip().lower() in ("toman", "تومان"):
                num = _CTX.multiply(num, Decimal(10))
        return num
    if t in (ColumnType.date, ColumnType.datetime):
        if isinstance(v, dt.date):
            return v
        if isinstance(v, Decimal):
            d = serial_to_datetime(v)
            return d.date() if d else UNPARSEABLE
        if _blank_text(v):
            return None
        cal = loc.calendar.value if loc.calendar is not None else None
        dv = parse_date(v, cal if cal not in (None, "unknown") else None)
        return dv.iso if dv.iso is not None else UNPARSEABLE
    return v


class _Book:
    """One workbook version: source, model, sheet grids (read once) and tables."""

    def __init__(self, file_id: str, source: CellSource, model: WorkbookModel, values: RecalcResult | None):
        self.file_id = file_id
        self.file_id_or_none = file_id if _FILE_ID.match(file_id or "") else None
        self.source = source
        self.model = model
        self._values = values
        self._grids: dict[str, dict[int, dict[int, _Rec]]] = {}
        self._tables: dict[str, _Table] = {}
        self._sheet_names: dict[str, str] | None = None

    def _keys(self) -> set[str]:
        keys = {self.file_id}
        f = self.source.file
        if f is not None:
            keys.add(f.file_id)
            if f.name:
                keys.add(f.name)
        if self.model.file.name:
            keys.add(self.model.file.name)
        return keys

    def sheet_name(self, sheet: str) -> str:
        if self._sheet_names is None:
            self._sheet_names = {s.casefold(): s for s in self.source.sheet_names()}
        real = self._sheet_names.get(sheet.casefold())
        if real is None:
            raise RuleSourceMissing("missing_sheet", f"sheet {sheet!r} is not in {self.file_id}")
        return real

    def grid(self, sheet: str) -> dict[int, dict[int, _Rec]]:
        sheet = self.sheet_name(sheet)
        g = self._grids.get(sheet)
        if g is not None:
            return g
        g = {}
        for rec in self.source.cells(sheet):
            row = g.get(rec.row)
            if row is None:
                row = g[rec.row] = {}
            row[rec.col] = rec  # a CellRecord has the same attributes as _Rec
        if self._values is not None:
            keys = self._keys()
            unc = self._values.uncomputed
            for (wb, sh, ref), cv in self._values.values.items():
                if wb in keys and sh == sheet:
                    r, c = _rc(ref)
                    row = g.setdefault(r, {})
                    old = row.get(c)
                    value, typ = _from_cell_value(cv)
                    row[c] = _Rec(value, typ, old.formula if old else None, old.formula_r1c1 if old else None)
            for wb, sh, ref in unc:
                if wb in keys and sh == sheet:
                    r, c = _rc(ref)
                    row = g.setdefault(r, {})
                    old = row.get(c)
                    row[c] = _Rec(
                        None, "uncomputed", old.formula if old else None, old.formula_r1c1 if old else None
                    )
        self._grids[sheet] = g
        return g

    def cell(self, sheet: str, ref: str) -> tuple[_Rec | None, str]:
        r, c = _rc(ref)
        real = self.sheet_name(sheet)
        return self.grid(real).get(r, {}).get(c), real

    def table(self, table_id: str) -> _Table:
        t = self._tables.get(table_id)
        if t is None:
            t = _Table(self, _table(self.model, table_id, ""))
            self._tables[table_id] = t
        return t

    def name_value(self, name: str) -> Val:
        for d in self.model.defined_names:
            if d.scope_sheet is None and d.name.lower() == name:
                ref = d.refers_to.lstrip("=").strip()
                try:
                    return Decimal(ref)
                except InvalidOperation:
                    pass
                m = re.fullmatch(r"(?:'((?:[^']|'')+)'|([^!]+))!\$?([A-Z]{1,3})\$?([0-9]{1,7})", ref)
                if m:
                    sheet = (m.group(1) or "").replace("''", "'") or m.group(2)
                    rec, _ = self.cell(sheet, f"{m.group(3)}{m.group(4)}")
                    return _rec_value(rec)
                return VALUE
        return None


_RC = re.compile(r"^\$?([A-Z]{1,3})\$?([0-9]{1,7})$")


def _rc(ref: str) -> tuple[int, int]:
    m = _RC.match(ref.upper())
    if not m:
        raise RuleLoadError("bad_cell", f"not a cell reference: {ref!r}")
    return int(m.group(2)), col_index(m.group(1))


class _Workspace:
    def __init__(
        self,
        sources: Mapping[str, CellSource],
        model: WorkbookModel,
        models: Mapping[str, WorkbookModel] | None,
        values: RecalcResult | None,
    ):
        self.sources = sources
        self.home = model
        self.models = dict(models or {})
        self.models.setdefault(model.file.file_id, model)
        self.values = values
        self.books: dict[str, _Book] = {}

    def book(self, file_id: str | None = None) -> _Book:
        fid = file_id or self.home.file.file_id
        b = self.books.get(fid)
        if b is not None:
            return b
        src = self.sources.get(fid)
        if src is None and fid == self.home.file.file_id and len(self.sources) == 1:
            src = next(iter(self.sources.values()))
        if src is None:
            raise RuleSourceMissing("missing_source", f"no cell source for {fid}")
        m = self.models.get(fid)
        if m is None:
            raise RuleSourceMissing("missing_model", f"no workbook model for {fid}")
        b = _Book(fid, src, m, self.values)
        self.books[fid] = b
        return b


# ===========================================================================
# Kind checkers
# ===========================================================================


@dataclasses.dataclass
class _Outcome:
    tested: int = 0
    violations: list[RuleViolation] = dataclasses.field(default_factory=list)
    bad_rows: set[Any] = dataclasses.field(default_factory=set)

    def fail(self, v: RuleViolation, row_id: Any = None) -> None:
        self.violations.append(v)
        self.bad_rows.add(row_id if row_id is not None else len(self.violations))


def _detail(template_key: str, **params: Any) -> MessageTemplate:
    clean = {
        k: (v if isinstance(v, str | int | bool) or v is None else canonical_text(v))
        for k, v in params.items()
    }
    return MessageTemplate(key=template_key, params=clean)


class _Checker:
    def __init__(self, ws: _Workspace, max_work: int, previous: _Workspace | None):
        self.ws = ws
        self.max_work = max_work
        self.previous = previous

    def work(self, rule_id: str, rows: int, nodes: int) -> None:
        if rows * max(nodes, 1) > self.max_work:
            raise RuleLimitExceeded(
                "work_limit",
                f"{rows} rows x {nodes} nodes exceeds the bound {self.max_work}",
                rule_id=rule_id,
            )

    def env(self, t: _Table, ex: CompiledExpression, prev_index: Sequence[int] | None = None) -> _Env:
        cols = {c: t.values(c) for c in (*ex.columns, *ex.prev_columns)}
        names = {n: _normalise_name(t.book.name_value(n)) for n in ex.names}
        return _Env(cols, names, prev_index)

    # --- row arithmetic ---------------------------------------------------

    def row_arithmetic(self, lr: LoadedRule) -> _Outcome:
        rule: RowArithmeticRule = lr.rule
        ex = lr.expression
        assert ex is not None
        t = self.ws.book().table(rule.table_id)
        self.work(rule.id, len(t), ex.nodes)
        f = _build(ex.tree, self.env(t, ex))
        target = t.values(rule.target_column)
        inputs = [t.values(c) for c in ex.columns]
        out = _Outcome()
        with localcontext(_CTX):
            for i in range(len(t)):
                actual = target[i]
                if is_empty(actual) and all(is_empty(a[i]) for a in inputs):
                    continue
                expected = f(i)
                if _unknown(actual) or _unknown(expected):
                    continue
                out.tested += 1
                self._equal_or_fail(
                    out, t, i, rule.target_column, ex.columns, expected, actual, rule.tolerance
                )
        return out

    def _equal_or_fail(
        self,
        out: _Outcome,
        t: _Table,
        i: int,
        target: str,
        inputs: Sequence[str],
        expected: Val,
        actual: Val,
        tol: Tolerance,
    ) -> None:
        cells = [target, *inputs]
        if isinstance(actual, CellErr) or isinstance(expected, CellErr):
            bad = actual if isinstance(actual, CellErr) else expected
            out.fail(
                t.violation(
                    i, cells, None, _to_cell_value(actual), _detail("rule.error_value", error=bad.code)
                ),
                i,
            )
            return
        a, e = _num(actual), _num(expected)
        if isinstance(a, CellErr) or isinstance(e, CellErr):
            out.fail(
                t.violation(
                    i, cells, None, _to_cell_value(actual), _detail("rule.error_value", error="#VALUE!")
                ),
                i,
            )
            return
        if not close(a, e, tol):
            out.fail(t.violation(i, cells, _expected_value(e), _to_cell_value(actual)), i)

    # --- running balance --------------------------------------------------

    def running_balance(self, lr: LoadedRule) -> _Outcome:
        rule: RunningBalanceRule = lr.rule
        ex = lr.expression
        assert ex is not None
        t = self.ws.book().table(rule.table_id)
        self.work(rule.id, len(t), ex.nodes)
        n = len(t)
        order = list(range(n))
        if rule.order_by:
            keys = [t.values(c) for c in rule.order_by]
            order.sort(key=lambda i: tuple(_sort_key(k[i]) for k in keys))
        parts = [t.values(c) for c in rule.partition_by]
        last: dict[tuple[str, ...], int] = {}
        prev_index = [-1] * n
        firsts: set[int] = set()
        for i in order:
            pk = tuple(fold(p[i]) for p in parts)
            j = last.get(pk)
            if j is None:
                firsts.add(i)
            else:
                prev_index[i] = j
            last[pk] = i
        opening = rule.opening_balance if rule.opening_balance is not None else _ZERO
        # prev(balance) of a partition's first row is the opening balance: give it a virtual row.
        env = self.env(t, ex, prev_index)
        cols = dict(env.columns)
        bal_arr = list(t.values(rule.balance_column))
        if rule.balance_column in ex.prev_columns:
            cols = {k: [*v, None] for k, v in cols.items()}
            cols[rule.balance_column] = [*bal_arr, opening]
            prev_index = [n if p < 0 else p for p in prev_index]
        env = _Env(cols, env.names, prev_index)
        f = _build(ex.tree, env)
        out = _Outcome()
        with localcontext(_CTX):
            for i in order:
                actual = bal_arr[i]
                expected = f(i)
                if _unknown(actual) or _unknown(expected):
                    continue
                if is_empty(actual) and all(
                    is_empty(t.values(c)[i]) for c in ex.columns if c != rule.balance_column
                ):
                    continue
                out.tested += 1
                self._equal_or_fail(
                    out, t, i, rule.balance_column, ex.columns, expected, actual, rule.tolerance
                )
        return out

    # --- required ---------------------------------------------------------

    def required(self, lr: LoadedRule) -> _Outcome:
        rule: RequiredRule = lr.rule
        t = self.ws.book().table(rule.table_id)
        cond = None
        if lr.condition is not None:
            self.work(rule.id, len(t), lr.condition.nodes)
            cond = _build(lr.condition.tree, self.env(t, lr.condition))
        arrays = [(c, t.values(c)) for c in rule.columns]
        out = _Outcome()
        with localcontext(_CTX):
            for i in range(len(t)):
                if cond is not None and not cond(i):
                    continue
                out.tested += 1
                missing = [
                    c
                    for c, arr in arrays
                    if is_empty(arr[i]) or (isinstance(arr[i], CellErr) and not arr[i].unknown)
                ]
                if missing:
                    out.fail(
                        t.violation(
                            i,
                            missing,
                            None,
                            EmptyValue(type="empty"),
                            _detail("rule.required.missing", columns=", ".join(missing)),
                        ),
                        i,
                    )
        return out

    # --- unique -----------------------------------------------------------

    def unique(self, lr: LoadedRule) -> _Outcome:
        rule: UniqueRule = lr.rule
        t = self.ws.book().table(rule.table_id)
        arrays = [t.raw(c) for c in rule.columns]
        groups: dict[tuple[str, ...], list[int]] = {}
        out = _Outcome()
        for i in range(len(t)):
            vals = [a[i] for a in arrays]
            if all(is_empty(v) for v in vals):
                continue
            out.tested += 1
            groups.setdefault(tuple(fold(v, rule.match) for v in vals), []).append(i)
        for rows in groups.values():
            if len(rows) > 1:
                shown = " / ".join(canonical_text(a[rows[0]]) for a in arrays)
                for i in rows:
                    others = [t.rows[j] for j in rows if j != i]
                    out.fail(
                        t.violation(
                            i,
                            rule.columns,
                            None,
                            _to_cell_value(arrays[0][i])
                            if len(arrays) == 1
                            else TextValue(type="text", value=shown),
                            _detail(
                                "rule.unique.duplicate",
                                value=shown,
                                count=len(rows),
                                other_rows=", ".join(map(str, others)),
                            ),
                        ),
                        i,
                    )
        return out

    # --- sequence ---------------------------------------------------------

    def sequence(self, lr: LoadedRule) -> _Outcome:
        rule: SequenceRule = lr.rule
        t = self.ws.book().table(rule.table_id)
        vals = t.raw(rule.column_id)
        parts = [t.values(c) for c in rule.partition_by]
        last: dict[tuple[str, ...], int] = {}
        out = _Outcome()
        strict = rule.order == "strictly_increasing"
        spent = 0
        for i in range(len(t)):
            v = vals[i]
            if is_empty(v):
                continue
            out.tested += 1
            if lr.pattern is not None and not isinstance(v, CellErr):
                spent += lr.pattern.cost(to_ascii_digits(canonical_text(v))[: MAX_SEQUENCE_VALUE + 1])
                if spent > self.max_work:
                    raise RuleLimitExceeded(
                        "work_limit",
                        f"sequence pattern matching exceeds the bound {self.max_work}",
                        rule_id=lr.rule.id,
                    )
            num = _seq_number(v, lr.pattern)
            if num is None:
                out.fail(
                    t.violation(
                        i,
                        [rule.column_id],
                        None,
                        _to_cell_value(v),
                        _detail("rule.sequence.pattern", pattern=rule.pattern or ""),
                    ),
                    i,
                )
                continue
            pk = tuple(fold(p[i]) for p in parts)
            prev = last.get(pk)
            ok = True
            if prev is not None:
                if strict:
                    ok = num > prev and (rule.gaps_allowed or num == prev + 1)
                else:
                    ok = num >= prev and (rule.gaps_allowed or num in (prev, prev + 1))
            if ok:
                last[pk] = num
            else:
                expected = (
                    None
                    if rule.gaps_allowed
                    else TextValue(type="text", value=str(prev + 1 if prev is not None else num))
                )
                out.fail(
                    t.violation(
                        i,
                        [rule.column_id],
                        expected,
                        _to_cell_value(v),
                        _detail("rule.sequence.order", previous=prev, number=num),
                    ),
                    i,
                )
        return out

    # --- referential ------------------------------------------------------

    def referential(self, lr: LoadedRule) -> _Outcome:
        rule: ReferentialRule = lr.rule
        t = self.ws.book().table(rule.table_id)
        keys, lookalikes = self._target_keys(rule.target, rule.match, len(rule.columns))
        arrays = [t.raw(c) for c in rule.columns]
        out = _Outcome()
        for i in range(len(t)):
            vals = [a[i] for a in arrays]
            if all(is_empty(v) for v in vals):
                continue
            if any(_unknown(v) for v in vals):
                continue
            out.tested += 1
            if any(isinstance(v, CellErr) for v in vals):
                bad = next(v for v in vals if isinstance(v, CellErr))
                out.fail(
                    t.violation(
                        i,
                        rule.columns,
                        None,
                        _to_cell_value(bad),
                        _detail("rule.error_value", error=bad.code),
                    ),
                    i,
                )
                continue
            k = tuple(fold(v, rule.match) for v in vals)
            if k in keys:
                continue
            shown = " / ".join(canonical_text(v) for v in vals)
            near = lookalikes.get(tuple(fold(v) for v in vals))
            if near is not None:
                detail = _detail("rule.referential.lookalike", value=shown, target_value=near)
            else:
                detail = _detail("rule.referential.orphan", value=shown)
            out.fail(t.violation(i, rule.columns, None, TextValue(type="text", value=shown), detail), i)
        return out

    def _target_keys(
        self, target: LinkEnd, match: str, width: int
    ) -> tuple[set[tuple[str, ...]], dict[tuple[str, ...], str]]:
        book = self.ws.book(target.file_id)
        rows: list[list[Val]] = []
        if target.table_id:
            tt = book.table(target.table_id)
            arrays = [tt.raw(c) for c in target.column_ids]
            rows = [[a[i] for a in arrays] for i in range(len(tt))]
        else:
            assert target.range is not None
            r1, c1, r2, c2 = parse_range(target.range.range)
            grid = book.grid(target.range.sheet)
            for r in sorted(grid):
                if r1 <= r <= r2:
                    for c, rec in grid[r].items():
                        if c1 <= c <= c2:
                            rows.append([_rec_value(rec)])
        keys: set[tuple[str, ...]] = set()
        folded: dict[tuple[str, ...], str] = {}
        for vals in rows:
            if all(is_empty(v) for v in vals):
                continue
            keys.add(tuple(fold(v, match) for v in vals))
            folded.setdefault(tuple(fold(v) for v in vals), " / ".join(canonical_text(v) for v in vals))
        return keys, folded

    # --- date order -------------------------------------------------------

    def date_order(self, lr: LoadedRule) -> _Outcome:
        rule: DateOrderRule = lr.rule
        t = self.ws.book().table(rule.table_id)
        arrays = [(c, t.values(c)) for c in rule.columns]
        out = _Outcome()
        for i in range(len(t)):
            present: list[tuple[str, Val]] = []
            empty_cols: list[str] = []
            for c, arr in arrays:
                v = arr[i]
                if is_empty(v):
                    empty_cols.append(c)
                else:
                    present.append((c, v))
            if any(_unknown(v) for _, v in present):
                continue
            if empty_cols and not rule.skip_empty:
                out.tested += 1
                out.fail(
                    t.violation(
                        i, empty_cols, None, EmptyValue(type="empty"), _detail("rule.date_order.empty")
                    ),
                    i,
                )
                continue
            if len(present) < 2:
                continue
            out.tested += 1
            bad = [c for c, v in present if not isinstance(v, dt.date)]
            if bad:
                out.fail(
                    t.violation(
                        i, bad, None, _to_cell_value(t.raw(bad[0])[i]), _detail("rule.date_order.unparseable")
                    ),
                    i,
                )
                continue
            for (ca, va), (cb, vb) in itertools.pairwise(present):
                if va > vb or (va == vb and not rule.allow_equal):
                    out.fail(
                        t.violation(
                            i,
                            [ca, cb],
                            _to_cell_value(vb),
                            _to_cell_value(va),
                            _detail("rule.date_order.reversed", first=ca, second=cb),
                        ),
                        i,
                    )
                    break
        return out

    # --- status domain ----------------------------------------------------

    def status_domain(self, lr: LoadedRule) -> _Outcome:
        rule: StatusDomainRule = lr.rule
        t = self.ws.book().table(rule.table_id)
        allowed = {fold(v, rule.match) for v in rule.values}
        vals = t.raw(rule.column_id)
        out = _Outcome()
        for i in range(len(t)):
            v = vals[i]
            if is_empty(v) or _unknown(v):
                continue
            out.tested += 1
            if isinstance(v, CellErr) or fold(v, rule.match) not in allowed:
                out.fail(
                    t.violation(
                        i,
                        [rule.column_id],
                        None,
                        _to_cell_value(v),
                        _detail("rule.status_domain.unknown", value=canonical_text(v)),
                    ),
                    i,
                )
        return out

    # --- status transition ------------------------------------------------

    def status_transition(self, lr: LoadedRule) -> _Outcome:
        rule: StatusTransitionRule = lr.rule
        out = _Outcome()
        if self.previous is None:
            return out  # nothing to compare with: no transitions tested
        t = self.ws.book().table(rule.table_id)
        pt = self.previous.book().table(rule.table_id)
        before: dict[tuple[str, ...], Val] = {}
        pk = [pt.raw(c) for c in rule.key_columns]
        pstat = pt.raw(rule.column_id)
        for j in range(len(pt)):
            k = tuple(fold(a[j]) for a in pk)
            if all(not x for x in k):
                continue
            before.setdefault(k, pstat[j])
        allowed = {(fold(a.from_state), fold(a.to_state)) for a in rule.allowed}
        states = {fold(s) for s in rule.states}
        ck = [t.raw(c) for c in rule.key_columns]
        stat = t.raw(rule.column_id)
        for i in range(len(t)):
            k = tuple(fold(a[i]) for a in ck)
            if k not in before:
                continue
            a, b = before[k], stat[i]
            if is_empty(a) and is_empty(b):
                continue
            out.tested += 1
            fa, fb = fold(a), fold(b)
            if fa == fb and rule.allow_unchanged and fa in states:
                continue
            if (fa, fb) in allowed:
                continue
            reason = (
                "rule.status_transition.unknown_state"
                if fb not in states or fa not in states
                else "rule.status_transition.not_allowed"
            )
            out.fail(
                t.violation(
                    i,
                    [rule.column_id],
                    _to_cell_value(a),
                    _to_cell_value(b),
                    _detail(reason, from_state=canonical_text(a), to_state=canonical_text(b)),
                ),
                i,
            )
        return out

    # --- unit consistency -------------------------------------------------

    def unit_consistency(self, lr: LoadedRule) -> _Outcome:
        rule: UnitConsistencyRule = lr.rule
        t = self.ws.book().table(rule.table_id)
        sel = t.raw(rule.selector_column) if rule.selector_column else None
        want_unit = (rule.unit or "").strip().lower() or None
        out = _Outcome()
        cols = [(c, t.raw(c), t.columns[c]) for c in rule.column_ids]
        for i in range(len(t)):
            if all(is_empty(arr[i]) for _, arr, _ in cols):
                continue
            out.tested += 1
            row_currency: str | None = rule.currency
            if sel is not None:
                s = sel[i]
                code = _currency_code(s)
                if code is None:
                    out.fail(
                        t.violation(
                            i,
                            [rule.selector_column or ""],
                            None,
                            _to_cell_value(s),
                            _detail("rule.unit_consistency.selector", value=canonical_text(s)),
                        ),
                        i,
                    )
                    continue
                if rule.currency and code != rule.currency:
                    out.fail(
                        t.violation(
                            i,
                            [rule.selector_column or ""],
                            TextValue(type="text", value=rule.currency),
                            _to_cell_value(s),
                            _detail("rule.unit_consistency.currency", expected=rule.currency, actual=code),
                        ),
                        i,
                    )
                    continue
                row_currency = code
            for c, arr, cm in cols:
                v = arr[i]
                if not isinstance(v, str) or _blank_text(v):
                    continue
                a = parse_amount(v, locale_hint=_LANG.get(str(cm.locale.digit_set.value)))
                expect_cur = cm.locale.currency or row_currency
                if a.value is None:
                    out.fail(
                        t.violation(
                            i,
                            [c],
                            None,
                            _to_cell_value(v),
                            _detail("rule.unit_consistency.unparseable", value=v),
                        ),
                        i,
                    )
                    break
                col_unit = want_unit or ((cm.locale.unit or "").strip().lower() or None)
                if a.currency and expect_cur and a.currency != expect_cur:
                    out.fail(
                        t.violation(
                            i,
                            [c],
                            TextValue(type="text", value=expect_cur),
                            _to_cell_value(v),
                            _detail("rule.unit_consistency.currency", expected=expect_cur, actual=a.currency),
                        ),
                        i,
                    )
                    break
                if a.unit in ("toman", "rial") and col_unit in ("toman", "rial") and a.unit != col_unit:
                    out.fail(
                        t.violation(
                            i,
                            [c],
                            TextValue(type="text", value=col_unit),
                            _to_cell_value(v),
                            _detail("rule.unit_consistency.unit", expected=col_unit, actual=a.unit),
                        ),
                        i,
                    )
                    break
        return out

    # --- formula uniformity -----------------------------------------------

    def formula_uniformity(self, lr: LoadedRule) -> _Outcome:
        rule: FormulaUniformityRule = lr.rule
        t = self.ws.book().table(rule.table_id)
        want = _canon_formula(rule.formula_r1c1)
        seen: dict[str, bool] = {}
        out = _Outcome()
        for i in range(len(t)):
            rec = t.rec(i, rule.column_id)
            out.tested += 1
            got = rec.formula_r1c1 if rec is not None else None
            if got is not None:
                same = seen.get(got)
                if same is None:
                    same = seen[got] = _canon_formula(got) == want
                if same:
                    continue
            if rec is None or (rec.formula is None and _rec_blank(rec)):
                key, actual = "rule.formula_uniformity.empty", EmptyValue(type="empty")
            elif rec.formula is None:
                key, actual = "rule.formula_uniformity.constant", _to_cell_value(_rec_value(rec))
            else:
                key, actual = (
                    "rule.formula_uniformity.different",
                    TextValue(type="text", value=got or rec.formula),
                )
            out.fail(
                t.violation(
                    i, [rule.column_id], TextValue(type="text", value=rule.formula_r1c1), actual, _detail(key)
                ),
                i,
            )
        return out

    # --- total coverage ---------------------------------------------------

    def total_coverage(self, lr: LoadedRule) -> _Outcome:
        rule: TotalCoverageRule = lr.rule
        book = self.ws.book(rule.total.file_id)
        tbook = self.ws.book()
        t = tbook.table(rule.table_id)
        rec, total_sheet = book.cell(rule.total.sheet, rule.total.cell)
        total_addr = CellAddress(
            file_id=book.file_id_or_none, sheet=total_sheet, cell=rule.total.cell.replace("$", "")
        )
        out = _Outcome()
        col = t.col_index[rule.column_id]
        if rec is None or rec.formula is None:
            out.tested = 1
            expected = self._aggregate(rule.function, t.values(rule.column_id))
            actual = _rec_value(rec)
            na = _num(actual)
            if (
                rec is None
                or expected is None
                or isinstance(na, CellErr)
                or not close(na, expected, rule.tolerance)
            ):
                out.fail(
                    RuleViolation(
                        table_id=t.id,
                        cells=[total_addr],
                        expected=_expected_value(expected) if expected is not None else None,
                        actual=_to_cell_value(actual),
                        detail=_detail("rule.total_coverage.no_formula"),
                    )
                )
            return out
        ranges = self._formula_ranges(
            book, total_sheet, rule.total.cell.replace("$", ""), rec.formula, t.sheet
        )
        if ranges is None:
            out.tested = 1
            out.fail(
                RuleViolation(
                    table_id=t.id,
                    cells=[total_addr],
                    actual=TextValue(type="text", value=rec.formula),
                    detail=_detail("rule.total_coverage.unresolved", formula=rec.formula),
                )
            )
            return out
        cols = [(r1, c1, r2, c2) for (r1, c1, r2, c2) in ranges if c1 <= col <= c2]
        for i, row in enumerate(t.rows):
            out.tested += 1
            if not any(r1 <= row <= r2 for r1, _, r2, _ in cols):
                out.fail(
                    t.violation(
                        i,
                        [rule.column_id],
                        None,
                        None,
                        _detail(
                            "rule.total_coverage.not_covered",
                            total=f"{total_sheet}!{total_addr.cell}",
                            formula=rec.formula,
                        ),
                        extra_cells=[total_addr],
                    ),
                    i,
                )
        return out

    def _formula_ranges(
        self, book: _Book, sheet: str, cell: str, formula: str, table_sheet: str
    ) -> list[tuple[int, int, int, int]] | None:
        m = book.model
        tables = [
            TableObject(
                name=tm.table_object,
                display_name=tm.table_object,
                sheet=tm.sheet,
                ref=tm.range,
                columns=tuple(c.header for c in tm.columns),
                header_row_count=len(tm.header_rows),
                totals_row_count=len(tm.totals_rows),
                calculated_columns={},
                part="",
            )
            for tm in m.tables
            if tm.table_object
        ]
        ctx = formula_context(
            sheet,
            cell,
            defined_names=names_from_defined(m.defined_names),
            tables=tables,
            sheet_order=[s.name for s in m.sheets],
        )
        parsed = parse_formula(formula, ctx)
        if parsed.dynamic or parsed.error:
            return None
        out = []
        for ref in parsed.refs:
            if ref.external_index is not None or ref.range is None:
                continue
            if (ref.sheet or sheet).casefold() != table_sheet.casefold():
                continue
            try:
                out.append(parse_range(ref.range))
            except Exception:  # pragma: no cover - W1 gives A1 ranges
                continue
        return out

    @staticmethod
    def _aggregate(fn: str, vals: Sequence[Val]) -> Decimal | None:
        nums = [v for v in vals if isinstance(v, Decimal)]
        with localcontext(_CTX):
            if fn in ("count", "countifs"):
                return Decimal(len(nums))
            if fn == "average":
                return sum(nums, _ZERO) / len(nums) if nums else None
            if fn in ("sum", "sumifs", "subtotal", "aggregate"):
                return sum(nums, _ZERO)
        return None

    # --- check cell -------------------------------------------------------

    def check_cell(self, lr: LoadedRule) -> _Outcome:
        rule: CheckCellRule = lr.rule
        book = self.ws.book(rule.cell.file_id)
        rec, sheet = book.cell(rule.cell.sheet, rule.cell.cell)
        addr = CellAddress(file_id=book.file_id_or_none, sheet=sheet, cell=rule.cell.cell.replace("$", ""))
        actual = _rec_value(rec)
        out = _Outcome()
        if _unknown(actual):
            return out
        out.tested = 1
        if not _value_matches(actual, rule.expected, rule.tolerance):
            out.fail(RuleViolation(cells=[addr], expected=rule.expected, actual=_to_cell_value(actual)))
        return out

    # --- cross equality ---------------------------------------------------

    def cross_equality(self, lr: LoadedRule) -> _Outcome:
        rule: CrossEqualityRule = lr.rule
        left = self._quantity(rule.left, lr.left_where, rule.id)
        right = self._quantity(rule.right, lr.right_where, rule.id)
        out = _Outcome()
        tol = rule.tolerance
        lk, rk = left.kind, right.kind
        if lk == "scalar" and rk == "scalar":
            out.tested = 1
            if not _equal_values(left.scalar, right.scalar, tol):
                out.fail(
                    RuleViolation(
                        cells=left.cells + right.cells,
                        expected=_expected_value(right.scalar),
                        actual=_to_cell_value(left.scalar),
                    )
                )
            return out
        if lk == "column":
            self._column_vs(out, left, right, tol, flip=False)
        elif rk == "column":
            self._column_vs(out, right, left, tol, flip=True)
        else:  # grouped vs grouped
            for g in sorted(set(left.groups) | set(right.groups)):
                out.tested += 1
                a, b = left.groups.get(g), right.groups.get(g)
                if a is None and b is None:
                    continue
                if not _equal_values(a, b, tol):
                    out.fail(
                        RuleViolation(
                            table_id=left.table.id if left.table else None,
                            expected=_expected_value(b),
                            actual=_expected_value(a),
                            detail=_detail(
                                "rule.cross_equality.group",
                                group=left.group_names.get(g) or right.group_names.get(g) or g,
                            ),
                        ),
                        ("g", g),
                    )
        return out

    def _column_vs(self, out: _Outcome, col: _Quantity, other: _Quantity, tol: Tolerance, flip: bool) -> None:
        t = col.table
        assert t is not None
        for i in range(len(t)):
            key = col.keys[i]
            v = col.values[i]
            if not key or _unknown(v):
                continue
            extra: list[CellAddress] = []
            if other.kind == "scalar":
                ref: Val = other.scalar
                extra = other.cells
            elif other.kind == "grouped":
                ref = other.groups.get(key, _empty_aggregate(other.function))
            else:  # column vs column: every row of the other side with this key
                rows = other.by_key.get(key)
                if not rows:
                    out.tested += 1
                    out.fail(
                        t.violation(
                            i,
                            [col.column],
                            None,
                            _to_cell_value(v),
                            _detail("rule.cross_equality.no_match", key=col.raw_keys[i]),
                        ),
                        i,
                    )
                    continue
                assert other.table is not None
                ref = None
                mismatch = None
                for j in rows:
                    ref = other.values[j]
                    if not _equal_values(v, ref, tol):
                        mismatch = j
                        break
                if mismatch is None:
                    out.tested += 1
                    continue
                extra = [other.table.address(mismatch, other.column)]
            if _unknown(ref):
                continue
            out.tested += 1
            if not _equal_values(v, ref, tol):
                out.fail(
                    t.violation(
                        i,
                        [col.column],
                        _expected_value(ref),
                        _to_cell_value(v),
                        _detail("rule.cross_equality.mismatch", key=col.raw_keys[i]),
                        extra_cells=extra,
                    ),
                    i,
                )

    def _quantity(self, q: Any, where: CompiledExpression | None, rule_id: str) -> _Quantity:
        if isinstance(q, CellQuantity):
            book = self.ws.book(q.address.file_id)
            rec, sheet = book.cell(q.address.sheet, q.address.cell)
            addr = CellAddress(
                file_id=book.file_id_or_none, sheet=sheet, cell=q.address.cell.replace("$", "")
            )
            return _Quantity("scalar", scalar=_rec_value(rec), cells=[addr])
        book = self.ws.book(q.file_id)
        t = book.table(q.table_id)
        vals = t.values(q.column_id)
        if isinstance(q, ColumnQuantity):
            raw_keys = [canonical_text(k) for k in t.raw(q.key_column)]
            keys = [fold(k) if k else "" for k in raw_keys]
            by_key: dict[str, list[int]] = {}
            for i, k in enumerate(keys):
                if k:
                    by_key.setdefault(k, []).append(i)
            return _Quantity(
                "column",
                table=t,
                column=q.column_id,
                values=vals,
                keys=keys,
                raw_keys=raw_keys,
                by_key=by_key,
            )
        mask = None
        if where is not None:
            self.work(rule_id, len(t), where.nodes)
            f = _build(where.tree, self.env(t, where))
            with localcontext(_CTX):
                mask = [bool(f(i)) for i in range(len(t))]
        if q.group_by:
            gvals = t.raw(q.group_by)
            buckets: dict[str, list[Val]] = {}
            names: dict[str, str] = {}
            for i in range(len(t)):
                if mask is not None and not mask[i]:
                    continue
                g = fold(gvals[i])
                if not g:
                    continue
                buckets.setdefault(g, []).append(vals[i])
                names.setdefault(g, canonical_text(gvals[i]))
            groups = {g: _agg(q.function, b) for g, b in buckets.items()}
            return _Quantity("grouped", table=t, groups=groups, group_names=names, function=q.function)
        sel = [vals[i] for i in range(len(t)) if mask is None or mask[i]]
        return _Quantity("scalar", table=t, scalar=_agg(q.function, sel), function=q.function)


@dataclasses.dataclass
class _Quantity:
    kind: str  # scalar | grouped | column
    scalar: Val = None
    cells: list[CellAddress] = dataclasses.field(default_factory=list)
    table: _Table | None = None
    column: str = ""
    values: Sequence[Val] = ()
    keys: Sequence[str] = ()
    raw_keys: Sequence[str] = ()
    by_key: Mapping[str, list[int]] = dataclasses.field(default_factory=dict)
    groups: Mapping[str, Val] = dataclasses.field(default_factory=dict)
    group_names: Mapping[str, str] = dataclasses.field(default_factory=dict)
    function: str = "sum"


def _agg(fn: str, vals: Sequence[Val]) -> Val:
    if any(isinstance(v, CellErr) and not v.unknown for v in vals):
        return next(v for v in vals if isinstance(v, CellErr))
    if any(_unknown(v) for v in vals):
        return UNCOMPUTED
    if fn == "count":
        return Decimal(sum(1 for v in vals if not is_empty(v)))
    nums = [n for n in (_num(v) for v in vals if not is_empty(v)) if isinstance(n, Decimal)]
    with localcontext(_CTX):
        if fn == "sum":
            return sum(nums, _ZERO)
        if not nums:
            return None
        return min(nums) if fn == "min" else max(nums)


def _empty_aggregate(fn: str) -> Val:
    return _ZERO if fn in ("sum", "count") else None


def _unknown(v: Val) -> bool:
    return isinstance(v, CellErr) and v.unknown


def _normalise_name(v: Val) -> Val:
    return v


def _sort_key(v: Val) -> tuple[int, Any]:
    if v is None:
        return (9, "")
    if isinstance(v, Decimal):
        return (0, v)
    if isinstance(v, dt.date):
        return (1, v)
    if isinstance(v, str):
        return (2, fold_text(v))
    return (3, canonical_text(v))


def _seq_number(v: Val, pattern: _Pattern | None) -> int | None:
    if isinstance(v, CellErr):
        return None
    if pattern is not None:
        return pattern.number(canonical_text(v))
    if isinstance(v, Decimal):
        if not v.is_finite() or v.adjusted() >= MAX_SEQUENCE_DIGITS:
            return None
        return int(v) if v == v.to_integral_value() else None
    text = canonical_text(v)
    if len(text) > MAX_SEQUENCE_VALUE:
        return None
    return _last_number(text)


_CURRENCY_WORDS = {
    "ریال": "IRR",
    "rial": "IRR",
    "تومان": "IRR",
    "toman": "IRR",
    "درهم": "AED",
    "dirham": "AED",
    "دلار": "USD",
    "dollar": "USD",
    "یورو": "EUR",
    "euro": "EUR",
    "$": "USD",
    "€": "EUR",
}


def _currency_code(v: Val) -> str | None:
    if not isinstance(v, str):
        return None
    s = to_ascii_digits(v).strip()
    if re.fullmatch(r"[A-Za-z]{3}", s):
        return s.upper()
    return _CURRENCY_WORDS.get(s.lower()) or _CURRENCY_WORDS.get(fold_text(s))


def _canon_formula(f: str) -> str:
    """R1C1 formula without the leading '=', the _xlfn./_xlws. prefixes and spaces outside strings."""
    f = f.strip()
    if f.startswith("="):
        f = f[1:]
    out: list[str] = []
    in_str = False
    for ch in f:
        if ch == '"':
            in_str = not in_str
            out.append(ch)
        elif in_str or not ch.isspace():
            out.append(ch)
    s = "".join(out)
    return re.sub(r"(?i)_xl(fn|ws)\.", "", s)


def _equal_values(a: Val, b: Val, tol: Tolerance | None) -> bool:
    """Equality for cross-sheet values: numbers within tolerance, dates, text by match key."""
    if isinstance(a, CellErr) or isinstance(b, CellErr):
        return isinstance(a, CellErr) and isinstance(b, CellErr) and a.code == b.code
    if is_empty(a) and is_empty(b):
        return True
    if isinstance(a, Decimal) or isinstance(b, Decimal):
        na, nb = _num(a), _num(b)
        if isinstance(na, CellErr) or isinstance(nb, CellErr):
            return False
        return close(na, nb, tol)
    if isinstance(a, dt.date) or isinstance(b, dt.date):
        return _as_date(a) is not None and _as_date(a) == _as_date(b)
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    return fold_text(canonical_text(a)) == fold_text(canonical_text(b))


def _value_matches(actual: Val, expected: CellValue, tol: Tolerance) -> bool:
    if isinstance(expected, NumberValue):
        if actual is None or isinstance(actual, CellErr):
            return False
        n = _num(actual)
        return not isinstance(n, CellErr) and close(n, expected.value, tol)
    if isinstance(expected, BoolValue):
        return isinstance(actual, bool) and actual == expected.value
    if isinstance(expected, TextValue):
        return isinstance(actual, str) and fold_text(actual) == fold_text(expected.value)
    if isinstance(expected, DateCellValue):
        return _as_date(actual) == dt.date.fromisoformat(expected.value[:10])
    if isinstance(expected, ErrorValue):
        return isinstance(actual, CellErr) and actual.code == expected.value.value
    return is_empty(actual)


# ===========================================================================
# The engine
# ===========================================================================

_DISPATCH = {
    "row_arithmetic": _Checker.row_arithmetic,
    "running_balance": _Checker.running_balance,
    "required": _Checker.required,
    "unique": _Checker.unique,
    "sequence": _Checker.sequence,
    "referential": _Checker.referential,
    "date_order": _Checker.date_order,
    "status_domain": _Checker.status_domain,
    "status_transition": _Checker.status_transition,
    "unit_consistency": _Checker.unit_consistency,
    "formula_uniformity": _Checker.formula_uniformity,
    "total_coverage": _Checker.total_coverage,
    "check_cell": _Checker.check_cell,
    "cross_equality": _Checker.cross_equality,
}


class RuleEngine:
    """:class:`desk.interfaces.RuleEvaluator` implementation.

    Beyond the Protocol, ``check`` and ``check_all`` take keyword arguments (proposed in CHANGES.md):
    ``models`` (file_id -> WorkbookModel of linked workbooks, for cross-workbook rules), ``previous`` and
    ``previous_model`` (the prior version's sources and model, for ``status_transition``).
    """

    def __init__(self, *, max_work: int = DEFAULT_MAX_WORK, warn_support: float = WARN_SUPPORT):
        self.max_work = max_work
        self.warn_support = warn_support

    # --- loading ----------------------------------------------------------

    def validate_expression(self, expression: str, columns: Iterable[str]) -> None:
        """Raise :class:`RuleLoadError` (a ValueError) for a malformed expression or unknown column.

        Accepts any of the grammar's forms: a condition, an expression, or an equation ``col = expr``
        (``prev()`` allowed). The most specific error is raised when none fits.
        """
        cols = list(columns)
        tree = _parse(expression)  # syntax errors raise here
        target = None
        if tree.op == "cmp" and tree.value == "=":
            left, right = tree.args
            target = left.value if left.op == "col" else (right.value if right.op == "col" else None)
        attempts: list[Callable[[], object]] = [
            lambda: compile_condition(expression, cols),
            lambda: compile_expression(expression, cols, target=target, allow_prev=True),
        ]
        errors: list[RuleLoadError] = []
        for attempt in attempts:
            try:
                attempt()
                return
            except RuleLoadError as e:
                errors.append(e)
        specific = [e for e in errors if e.code not in ("type_error", "prev_not_allowed")]
        raise (specific or errors)[0]

    def load(
        self,
        rules: Iterable[Rule | Mapping[str, Any]],
        model: WorkbookModel,
        models: Mapping[str, WorkbookModel] | None = None,
    ) -> list[LoadedRule]:
        """Validate and compile every rule; the first malformed one raises :class:`RuleLoadError`."""
        return [load_rule(r, model, models) for r in rules]

    # --- checking ---------------------------------------------------------

    def check(
        self,
        rule: Rule,
        sources: Mapping[str, CellSource],
        model: WorkbookModel,
        values: RecalcResult | None = None,
        *,
        models: Mapping[str, WorkbookModel] | None = None,
        previous: Mapping[str, CellSource] | None = None,
        previous_model: WorkbookModel | None = None,
    ) -> RuleResult:
        return self.check_all(
            [rule], sources, model, values, models=models, previous=previous, previous_model=previous_model
        )[0]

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
    ) -> list[RuleResult]:
        loaded = [r if isinstance(r, LoadedRule) else load_rule(r, model, models) for r in rules]
        ws = _Workspace(sources, model, models, values)
        prev_ws = (
            _Workspace(previous, previous_model or model, models, None) if previous is not None else None
        )
        checker = _Checker(ws, self.max_work, prev_ws)
        results = []
        for lr in loaded:
            try:
                out = _DISPATCH[lr.rule.kind](checker, lr)
            except RuleError as e:
                if e.rule_id is None:
                    raise type(e)(
                        e.code, str(e).split(": ", 1)[-1], position=e.position, rule_id=lr.rule.id
                    ) from e
                raise
            held = out.tested - len(out.bad_rows)
            results.append(
                RuleResult(
                    rule_id=lr.rule.id,
                    ok=not out.violations,
                    support=Support(held=max(held, 0), tested=out.tested),
                    violations=tuple(out.violations),
                )
            )
        return results

    # --- comparing --------------------------------------------------------

    def compare(
        self, rules: Sequence[Rule], before: Sequence[RuleResult], after: Sequence[RuleResult]
    ) -> RuleResults:
        """Split rule results into held, newly violated, newly satisfied and pre-existing.

        A rule with both new and remaining old violations appears in ``newly_violated`` (new ones only)
        and in ``pre_existing`` (the old ones still present). A rule all of whose old violations are gone
        and that has no new one is ``newly_satisfied``; a rule that lost some but not all old violations
        is ``pre_existing`` only. Effects: a newly violated confirmed rule blocks; an inferred rule with
        support >= ``warn_support`` warns; rejected and waived rules never have an effect.
        """
        by_id = {r.id: r for r in rules}
        b = {r.rule_id: r for r in before}
        out = RuleResults()
        for res in after:
            rule = by_id.get(res.rule_id)
            if rule is None:
                raise RuleLoadError("unknown_rule", f"no rule {res.rule_id} in the rule list")
            prev = b.get(res.rule_id)
            old = Counter(violation_identity(v) for v in prev.violations) if prev else Counter()
            new_v: list[RuleViolation] = []
            kept_v: list[RuleViolation] = []
            remaining = Counter(old)
            for v in res.violations:
                k = violation_identity(v)
                if remaining[k] > 0:
                    remaining[k] -= 1
                    kept_v.append(v)
                else:
                    new_v.append(v)

            def outcome(
                violations: list[RuleViolation],
                effect: str,
                rule: Any = rule,
                prev: Any = prev,
                res: Any = res,
            ) -> RuleOutcome:
                return RuleOutcome(
                    rule_id=rule.id,
                    kind=rule.kind,
                    status=rule.status,
                    file_ids=list(rule.file_ids),
                    template=rule.template,
                    support_before=prev.support if prev else None,
                    support_after=res.support,
                    violations=violations,
                    effect=effect,
                )

            if new_v:
                out.newly_violated.append(outcome(new_v, self._effect(rule, prev)))
            if kept_v:
                out.pre_existing.append(outcome(kept_v, "none"))
            if not new_v and not kept_v:
                if prev is not None and prev.violations:
                    out.newly_satisfied.append(outcome([], "none"))
                else:
                    out.held.append(outcome([], "none"))
        return out

    def _effect(self, rule: Any, prev: RuleResult | None) -> str:
        if rule.status == ItemStatus.confirmed:
            return "blocks"
        if rule.status != ItemStatus.inferred:
            return "none"
        sup = rule.support if rule.support.tested else (prev.support if prev else None)
        if sup is None or sup.tested == 0:
            return "none"
        return "warns" if sup.held / sup.tested >= self.warn_support else "none"


def violation_identity(v: RuleViolation) -> tuple[Any, ...]:
    """Identity of a violation across versions: table, folded row key (or sheet row without a key),
    and the sheets and column letters of its cells (row numbers left out when the row is keyed)."""
    key = tuple(sorted((k, fold_text(str(x))) for k, x in v.row_key.items())) if v.row_key else None
    cells = []
    for c in v.cells:
        m = re.match(r"\$?([A-Z]{1,3})\$?([0-9]+)", c.cell)
        col, row = (m.group(1), m.group(2)) if m else (c.cell, "")
        cells.append(
            (
                c.file_id,
                c.sheet,
                col if (key is not None or v.row is not None) and _row_cell(v, row) else c.cell,
            )
        )
    return (v.table_id, key, None if key is not None else v.row, tuple(cells))


def _row_cell(v: RuleViolation, row: str) -> bool:
    """True when the cell lies on the violation's own row (its row number is then implied by the key)."""
    return v.row is not None and row == str(v.row)
