"""A small, safe expression language for cross-document rules. Never uses eval.

Grammar (precedence low to high)::

    expr    := or
    or      := and ("or" and)*
    and     := not ("and" not)*
    not     := "not" not | cmp
    cmp     := add (("==" | "!=" | "<" | "<=" | ">" | ">=" | "~=") add)?
    add     := mul (("+" | "-") mul)*
    mul     := unary (("*" | "/") unary)*
    unary   := "-" unary | postfix
    postfix := primary ("." NAME | "[" expr "]")*
    primary := NUMBER | STRING | NAME | NAME "(" args ")" | "(" expr ")" | "[" args "]"

Names resolve against the case: a document type's id (``CI``) is that document's fields, ``row`` is the
current table row inside ``every``/``some``/``sum_of``/``map``, ``tol`` the pack's tolerances, ``lookups`` its
lookup tables. ``.field`` on a list maps over it (``CI.lines.qty`` is the list of quantities).

A missing value is None and makes the result unknown (None) rather than false, so a rule over a
document that is not in the case, or a field that could not be read, is reported as missing data, not
as a failed check. ``a ~= b`` is approximately equal within ``tol.default`` (absolute).

Limits: expressions up to 2000 characters, nesting depth 40, regex patterns up to 200 characters
applied to strings up to 2000 characters, lists up to 10 000 items.
"""

from __future__ import annotations

import datetime as dt
import difflib
import itertools
import math
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

MAX_LEN = 2000
MAX_DEPTH = 40
MAX_PATTERN = 200
MAX_SUBJECT = 2000
MAX_ITEMS = 10_000


class ExprError(ValueError):
    """A rule expression that cannot be parsed or evaluated (said to the person who wrote it)."""


# ---------------------------------------------------------------------------- lexer

_TOKEN = re.compile(
    r"\s*(?:(?P<num>\d+(?:\.\d+)?)|(?P<str>\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*')"
    r"|(?P<name>[A-Za-z_][A-Za-z0-9_]*)|(?P<op>==|!=|<=|>=|~=|[-+*/<>().,\[\]]))"
)


@dataclass(frozen=True)
class Tok:
    kind: str
    value: str
    pos: int


def tokenize(src: str) -> list[Tok]:
    if len(src) > MAX_LEN:
        raise ExprError(f"expression longer than {MAX_LEN} characters")
    out: list[Tok] = []
    i = 0
    while i < len(src):
        if src[i:].strip() == "":
            break
        m = _TOKEN.match(src, i)
        if not m or m.end() == i:
            raise ExprError(f"unexpected character {src[i:].strip()[:1]!r} at {i}")
        kind = m.lastgroup or ""
        val = m.group(kind)
        if kind == "str":
            val = re.sub(r"\\([\"'\\])", r"\1", val[1:-1])
        out.append(Tok(kind, val, m.start(kind)))
        i = m.end()
    out.append(Tok("end", "", len(src)))
    return out


# ---------------------------------------------------------------------------- AST


@dataclass(frozen=True)
class Node:
    op: str  # num | str | name | attr | index | call | list | unary | bin | not | and | or
    args: tuple[Any, ...]


class _Parser:
    def __init__(self, src: str) -> None:
        self.toks = tokenize(src)
        self.i = 0
        self.depth = 0

    def peek(self) -> Tok:
        return self.toks[self.i]

    def take(self, value: str | None = None, kind: str | None = None) -> Tok:
        t = self.peek()
        if (value is not None and t.value != value) or (kind is not None and t.kind != kind):
            want = value or kind
            raise ExprError(f"expected {want!r} at {t.pos}, found {t.value or 'the end'!r}")
        self.i += 1
        return t

    def accept(self, *values: str) -> Tok | None:
        t = self.peek()
        if t.kind in ("op", "name") and t.value in values:
            self.i += 1
            return t
        return None

    def parse(self) -> Node:
        n = self.expr()
        if self.peek().kind != "end":
            raise ExprError(f"unexpected {self.peek().value!r} at {self.peek().pos}")
        return n

    def expr(self) -> Node:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise ExprError("expression nested too deeply")
        try:
            return self.or_()
        finally:
            self.depth -= 1

    def or_(self) -> Node:
        n = self.and_()
        while self.accept("or"):
            n = Node("or", (n, self.and_()))
        return n

    def and_(self) -> Node:
        n = self.not_()
        while self.accept("and"):
            n = Node("and", (n, self.not_()))
        return n

    def not_(self) -> Node:
        if self.accept("not"):
            return Node("not", (self.not_(),))
        return self.cmp()

    def cmp(self) -> Node:
        n = self.add()
        t = self.accept("==", "!=", "<", "<=", ">", ">=", "~=")
        if t:
            n = Node("bin", (t.value, n, self.add()))
        return n

    def add(self) -> Node:
        n = self.mul()
        while t := self.accept("+", "-"):
            n = Node("bin", (t.value, n, self.mul()))
        return n

    def mul(self) -> Node:
        n = self.unary()
        while t := self.accept("*", "/"):
            n = Node("bin", (t.value, n, self.unary()))
        return n

    def unary(self) -> Node:
        if self.accept("-"):
            return Node("unary", (self.unary(),))
        return self.postfix()

    def postfix(self) -> Node:
        n = self.primary()
        while True:
            if self.accept("."):
                n = Node("attr", (n, self.take(kind="name").value))
            elif self.accept("["):
                idx = self.expr()
                self.take("]")
                n = Node("index", (n, idx))
            else:
                return n

    def args(self, close: str) -> tuple[Node, ...]:
        out: list[Node] = []
        if self.accept(close):
            return ()
        while True:
            out.append(self.expr())
            if self.accept(close):
                return tuple(out)
            self.take(",")

    def primary(self) -> Node:
        t = self.peek()
        if t.kind == "num":
            self.i += 1
            return Node("num", (float(t.value),))
        if t.kind == "str":
            self.i += 1
            return Node("str", (t.value,))
        if t.kind == "name":
            self.i += 1
            if t.value in ("true", "false", "null"):
                return Node("num", ({"true": True, "false": False, "null": None}[t.value],))
            if self.accept("("):
                return Node("call", (t.value, self.args(")")))
            return Node("name", (t.value,))
        if self.accept("("):
            n = self.expr()
            self.take(")")
            return n
        if self.accept("["):
            return Node("list", self.args("]"))
        raise ExprError(f"unexpected {t.value or 'end of expression'!r} at {t.pos}")


_CACHE: dict[str, Node] = {}


def parse(src: str) -> Node:
    n = _CACHE.get(src)
    if n is None:
        n = _Parser(src).parse()
        if len(_CACHE) < 4096:
            _CACHE[src] = n
    return n


def names(node: Node) -> set[str]:
    """The top-level names an expression reads (document types, ``tol``, ...), for knowing what it needs."""
    out: set[str] = set()

    def walk(n: Any) -> None:
        if isinstance(n, Node):
            if n.op == "name":
                out.add(n.args[0])
            elif n.op == "call":
                for a in n.args[1]:
                    walk(a)
            else:
                for a in n.args:
                    walk(a)

    walk(node)
    return out


# ---------------------------------------------------------------------------- helpers


def norm_text(s: Any) -> str:
    t = unicodedata.normalize("NFKC", str(s or "")).casefold()
    t = re.sub(r"[^\w]+", " ", t)
    for a, b in (
        (" limited", " ltd"),
        (" company", " co"),
        (" corporation", " corp"),
        (" incorporated", " inc"),
    ):
        t = t.replace(a, b)
    return " ".join(t.split())


def fuzzy_ratio(a: Any, b: Any) -> float | None:
    if a is None or b is None:
        return None
    x, y = norm_text(a), norm_text(b)
    if not x and not y:
        return 1.0
    seq = difflib.SequenceMatcher(None, x, y).ratio()
    tx, ty = set(x.split()), set(y.split())
    tok = len(tx & ty) / max(1, len(tx | ty))
    return round(max(seq, tok), 4)


_ISO6346_VALUES = {}
_v = 10
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    if _v % 11 == 0:
        _v += 1
    _ISO6346_VALUES[_c] = _v
    _v += 1


def iso6346(code: Any) -> bool | None:
    """The ISO 6346 check digit of a container number (4 letters, 6 digits, check digit)."""
    if code is None:
        return None
    s = re.sub(r"[\s-]", "", str(code)).upper()
    if not re.fullmatch(r"[A-Z]{3}[UJZR]\d{7}", s):
        return False
    total = sum((_ISO6346_VALUES[c] if c.isalpha() else int(c)) * (2**i) for i, c in enumerate(s[:10]))
    return (total % 11) % 10 == int(s[10])


def luhn(code: Any) -> bool | None:
    if code is None:
        return None
    s = re.sub(r"[\s-]", "", str(code))
    if not s.isdigit() or len(s) < 2:
        return False
    total = 0
    for i, ch in enumerate(reversed(s)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def mod97(code: Any) -> bool | None:
    """IBAN-style mod 97 check."""
    if code is None:
        return None
    s = re.sub(r"\s", "", str(code)).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{8,30}", s):
        return False
    r = s[4:] + s[:4]
    return int("".join(str(int(c, 36)) for c in r)) % 97 == 1


_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d.%m.%Y",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d %b %Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%Y/%m/%d",
)


def to_date(v: Any) -> dt.date | None:
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    s = str(v).strip()
    for f in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(s, f).date()
        except ValueError:
            continue
    return None


def to_number(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("\u00a0", " ")
    s = re.sub(r"^(?:[A-Z]{3}\s+|[$\u20ac\u00a3\u00a5]\s*)(?=[-\d])", "", s)  # USD 1,200 / $1,200
    s = re.sub(r"(?<=\d)\s*(?:[A-Za-z]{1,5}|[$\u20ac\u00a3\u00a5])$", "", s)  # 6,030.00 KGS / 54.60 CBM
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+(,\d+)?", s):  # 1.234.567,89
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d+,\d{1,2}", s):  # 12,5
        s = s.replace(",", ".")
    s = s.replace(",", "").replace(" ", "")
    try:
        return float(s)
    except ValueError:
        return None


def _num(v: Any) -> float | None:
    n = to_number(v)
    return n


def _list(v: Any) -> list[Any] | None:
    if v is None:
        return None
    if isinstance(v, (list, tuple)):
        if len(v) > MAX_ITEMS:
            raise ExprError(f"list longer than {MAX_ITEMS} items")
        return list(v)
    return [v]


# ---------------------------------------------------------------------------- evaluator

Scope = Mapping[str, Any]


class Evaluator:
    def __init__(self, scope: Scope, default_tol: float = 0.01) -> None:
        self.scope = dict(scope)
        self.default_tol = default_tol

    def eval(self, node: Node | str, local: Scope | None = None) -> Any:
        n = parse(node) if isinstance(node, str) else node
        return self._ev(n, dict(local or {}))

    def _name(self, name: str, local: dict[str, Any]) -> Any:
        if name in local:
            return local[name]
        if name in self.scope:
            return self.scope[name]
        return None

    def _ev(self, n: Node, local: dict[str, Any]) -> Any:
        op = n.op
        if op in ("num", "str"):
            return n.args[0]
        if op == "name":
            return self._name(n.args[0], local)
        if op == "list":
            return [self._ev(a, local) for a in n.args]
        if op == "attr":
            base = self._ev(n.args[0], local)
            return _get(base, n.args[1])
        if op == "index":
            base = self._ev(n.args[0], local)
            idx = self._ev(n.args[1], local)
            if base is None or idx is None:
                return None
            if isinstance(base, Mapping):
                return base.get(str(idx))
            if isinstance(base, (list, tuple)):
                i = int(idx)
                return base[i] if -len(base) <= i < len(base) else None
            return None
        if op == "unary":
            v = _num(self._ev(n.args[0], local))
            return None if v is None else -v
        if op == "not":
            v = self._ev(n.args[0], local)
            return None if v is None else not v
        if op == "and":
            a = self._ev(n.args[0], local)
            if a is False:
                return False
            b = self._ev(n.args[1], local)
            if b is False:
                return False
            return None if a is None or b is None else True
        if op == "or":
            a = self._ev(n.args[0], local)
            if a is True:
                return True
            b = self._ev(n.args[1], local)
            if b is True:
                return True
            return None if a is None or b is None else False
        if op == "bin":
            return self._bin(n.args[0], self._ev(n.args[1], local), self._ev(n.args[2], local))
        if op == "call":
            return self._call(n.args[0], n.args[1], local)
        raise ExprError(f"unknown node {op}")

    def _bin(self, o: str, a: Any, b: Any) -> Any:
        if a is None or b is None:
            return None
        if o in ("+", "-", "*", "/"):
            x, y = _num(a), _num(b)
            if x is None or y is None:
                if o == "+" and isinstance(a, str) and isinstance(b, str):
                    return a + b
                return None
            if o == "/":
                return None if y == 0 else x / y
            return x + y if o == "+" else x - y if o == "-" else x * y
        if o == "~=":
            x, y = _num(a), _num(b)
            if x is None or y is None:
                return norm_text(a) == norm_text(b)
            return abs(x - y) <= self.default_tol + 1e-9
        x, y = _num(a), _num(b)
        if x is None or y is None:
            da, db = to_date(a), to_date(b)
            if da and db:
                x, y = da.toordinal(), db.toordinal()
            else:
                sa, sb = norm_text(a), norm_text(b)
                if o == "==":
                    return sa == sb
                if o == "!=":
                    return sa != sb
                return None
        return {"==": x == y, "!=": x != y, "<": x < y, "<=": x <= y, ">": x > y, ">=": x >= y}[o]

    # functions -------------------------------------------------------------

    def _call(self, name: str, args: tuple[Node, ...], local: dict[str, Any]) -> Any:
        lazy = _LAZY.get(name)
        if lazy:
            return lazy(self, args, local)
        fn = _FUNCS.get(name)
        if fn is None:
            raise ExprError(f"unknown function {name!r}")
        return fn(*[self._ev(a, local) for a in args])

    def per_row(self, args: tuple[Node, ...], local: dict[str, Any]) -> list[Any] | None:
        if len(args) != 2:
            raise ExprError("every/some/sum_of/map take a list and an expression over row")
        rows = _list(self._ev(args[0], local))
        if rows is None:
            return None
        return [self._ev(args[1], {**local, "row": r, "i": k}) for k, r in enumerate(rows)]


def _get(base: Any, key: str) -> Any:
    if base is None:
        return None
    if isinstance(base, Mapping):
        return base.get(key)
    if isinstance(base, (list, tuple)):
        return [_get(b, key) for b in base]
    return None


def _all_known(vals: Sequence[Any]) -> bool:
    return all(v is not None for v in vals)


def _every(ev: Evaluator, args: tuple[Node, ...], local: dict[str, Any]) -> Any:
    vals = ev.per_row(args, local)
    if vals is None:
        return None
    if any(v is False for v in vals):
        return False
    return True if _all_known(vals) else None


def _some(ev: Evaluator, args: tuple[Node, ...], local: dict[str, Any]) -> Any:
    vals = ev.per_row(args, local)
    if vals is None:
        return None
    if any(v is True for v in vals):
        return True
    return False if _all_known(vals) else None


def _sum_of(ev: Evaluator, args: tuple[Node, ...], local: dict[str, Any]) -> Any:
    vals = ev.per_row(args, local)
    return _sum(vals)


def _map(ev: Evaluator, args: tuple[Node, ...], local: dict[str, Any]) -> Any:
    return ev.per_row(args, local)


def _failing(ev: Evaluator, args: tuple[Node, ...], local: dict[str, Any]) -> Any:
    """The row numbers (from 1) where the expression is false: for pointing at the bad lines."""
    vals = ev.per_row(args, local)
    return None if vals is None else [k + 1 for k, v in enumerate(vals) if v is False]


_LAZY: dict[str, Callable[[Evaluator, tuple[Node, ...], dict[str, Any]], Any]] = {
    "every": _every,
    "some": _some,
    "sum_of": _sum_of,
    "map": _map,
    "failing": _failing,
}


def _sum(v: Any) -> float | None:
    xs = _list(v)
    if xs is None:
        return None
    nums = [_num(x) for x in xs]
    if not _all_known(nums):
        return None
    return round(math.fsum(nums), 6)  # type: ignore[arg-type]


def _approx(a: Any, b: Any, abs_tol: Any = 0.01, rel_pct: Any = 0) -> bool | None:
    x, y, t, p = _num(a), _num(b), _num(abs_tol) or 0.0, _num(rel_pct) or 0.0
    if x is None or y is None:
        return None
    return abs(x - y) <= max(t, abs(y) * p / 100) + 1e-9


def _within_pct(a: Any, b: Any, pct: Any) -> bool | None:
    return _approx(a, b, 0, pct)


def _regex(s: Any, pattern: Any) -> bool | None:
    if s is None or pattern is None:
        return None
    p = str(pattern)
    if len(p) > MAX_PATTERN:
        raise ExprError(f"regex pattern longer than {MAX_PATTERN} characters")
    if re.search(r"\([^)]*[+*][^)]*\)[+*{]", p):
        raise ExprError("nested repetition in a regex pattern is not allowed")
    if isinstance(s, (list, tuple)):
        vals = [_regex(x, p) for x in s]
        return None if not _all_known(vals) else all(vals)
    subject = str(s)[:MAX_SUBJECT]
    return re.fullmatch(p, subject) is not None


def _check_digit(s: Any, algorithm: Any) -> bool | None:
    fn = {"iso6346": iso6346, "luhn": luhn, "mod97": mod97}.get(str(algorithm))
    if fn is None:
        raise ExprError(f"unknown check digit algorithm {algorithm!r}")
    if isinstance(s, (list, tuple)):
        vals = [fn(x) for x in s]
        return None if not _all_known(vals) else all(vals)
    return fn(s)


def _days(a: Any, b: Any) -> float | None:
    da, db = to_date(a), to_date(b)
    return None if da is None or db is None else float((db - da).days)


def _ordered(*vals: Any) -> bool | None:
    """Dates (or numbers) that never go backwards; missing values are skipped, all missing is unknown."""
    seq = vals[0] if len(vals) == 1 and isinstance(vals[0], (list, tuple)) else vals
    ds = [to_date(v) for v in seq if v is not None]
    if any(d is None for d in ds):
        return None
    known = [d for d in ds if d is not None]
    if len(known) < 2:
        return None
    return all(a <= b for a, b in itertools.pairwise(known))


def _lookup(table: Any, key: Any, column: Any = None) -> Any:
    if table is None or key is None:
        return None
    if isinstance(table, Mapping):
        hit = table.get(str(key)) if str(key) in table else table.get(norm_text(key))
        if hit is None:
            low = {norm_text(k): v for k, v in table.items()}
            hit = low.get(norm_text(key))
        if hit is None:
            return None
        return _get(hit, str(column)) if column is not None else hit
    if isinstance(table, (list, tuple)):
        keys = {norm_text(x) for x in table}
        return key if norm_text(key) in keys else None
    return None


def _in(x: Any, xs: Any) -> bool | None:
    if x is None or xs is None:
        return None
    return norm_text(x) in {norm_text(v) for v in (_list(xs) or [])}


def _count(v: Any) -> float | None:
    xs = _list(v)
    return None if xs is None else float(len(xs))


def _distinct(v: Any) -> float | None:
    xs = _list(v)
    return None if xs is None else float(len({norm_text(x) for x in xs if x is not None}))


def _minmax(f: Callable[..., Any]) -> Callable[..., Any]:
    def g(*vals: Any) -> Any:
        seq = vals[0] if len(vals) == 1 and isinstance(vals[0], (list, tuple)) else vals
        nums = [_num(v) for v in seq]
        return None if not nums or not _all_known(nums) else f(nums)

    return g


def _coalesce(*vals: Any) -> Any:
    return next((v for v in vals if v is not None and v != ""), None)


def _round(v: Any, n: Any = 2) -> float | None:
    x = _num(v)
    return None if x is None else round(x, int(_num(n) or 0))


def _match(items: Any, key: Any, value: Any) -> Any:
    """The first item (a dict) whose ~~key~~ equals ~~value~~ (normalised text or number); None if none."""
    xs = _list(items)
    if xs is None or value is None:
        return None
    for x in xs:
        if isinstance(x, Mapping):
            v = x.get(str(key))
            if v is None:
                continue
            a, b = _num(v), _num(value)
            if (a is not None and b is not None and a == b) or norm_text(v) == norm_text(value):
                return x
    return None


def _present(v: Any) -> bool:
    return v is not None and v != "" and v != []


_FUNCS: dict[str, Callable[..., Any]] = {
    "sum": _sum,
    "count": _count,
    "distinct": _distinct,
    "min": _minmax(min),
    "max": _minmax(max),
    "abs": lambda v: None if _num(v) is None else abs(_num(v)),  # type: ignore[arg-type]
    "round": _round,
    "number": _num,
    "date": lambda v: None if to_date(v) is None else to_date(v).isoformat(),  # type: ignore[union-attr]
    "days": _days,
    "ordered": _ordered,
    "approx": _approx,
    "within_pct": _within_pct,
    "fuzzy": fuzzy_ratio,
    "regex": _regex,
    "check_digit": _check_digit,
    "iso6346": lambda s: _check_digit(s, "iso6346"),
    "lookup": _lookup,
    "in": _in,
    "upper": lambda s: None if s is None else str(s).upper(),
    "lower": lambda s: None if s is None else str(s).lower(),
    "trim": lambda s: None if s is None else str(s).strip(),
    "len": lambda s: None if s is None else float(len(s)),
    "coalesce": _coalesce,
    "present": _present,
    "match": _match,
    "same": lambda *v: None if not _all_known(v) else len({norm_text(x) for x in v}) == 1,
}

FUNCTIONS = sorted([*_FUNCS, *_LAZY])
