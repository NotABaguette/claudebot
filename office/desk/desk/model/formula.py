"""W1 formula parser and reference resolver.

Turns an Excel formula, as stored in OOXML (English function names, ``,`` separators, ``_xlfn.`` /
``_xlws.`` / ``_xlpm.`` prefixes, external links as ``[n]``), into an AST and the set of things it
reads. Implements ``desk.interfaces.FormulaParser``. No evaluation.

What is built
-------------
- Hand-written tokenizer and Pratt parser (no third-party dependency). PLAN suggested openpyxl's
  tokenizer; it does not split range operators from operands, has no notion of spill ``#`` or of
  ``[n]`` external prefixes and builds no tree, so a wrapper would have re-tokenised most of it.
- ``parse(formula, ctx)`` returns a ``ParsedFormulaDetail`` (a ``ParsedFormula`` subclass that
  compares equal to the plain contract value) with every reference resolved to sheet + A1 range:
  cells, ranges, whole rows and columns, cross-sheet with quoted names (Persian, Arabic, escaped
  apostrophes), 3-D sheet ranges (expanded with ``ctx.sheet_order``), defined names with sheet
  scope before workbook scope (relative names are applied relative to the using cell, with Excel's
  wrap-around), nested names, LAMBDA names, every structured-reference form, external workbook
  references by externalLink index, spill references (``A1#`` and ``_xlfn.ANCHORARRAY``).
- ``dynamic`` is set for ``INDIRECT``, ``OFFSET``, unknown and add-in functions, external-data
  functions (RTD, CUBE*, WEBSERVICE ...), ``GETPIVOTDATA``, and range operators whose ends cannot
  be bounded statically (``A1:OFFSET(...)``). Nothing dynamic is ever guessed; where it is safe the
  result carries a static over-approximation (range operators over ``INDEX``/``CHOOSE``/``IF``/
  ``XLOOKUP`` give the bounding box of every reference they could return; ``OFFSET`` with literal
  arguments gives its exact area in ``over_approximation``).
- ``lookup_signature(parsed)`` for VLOOKUP, HLOOKUP, LOOKUP, XLOOKUP, INDEX/MATCH (and XMATCH),
  MATCH, SUMIFS / COUNTIFS / AVERAGEIFS / MAXIFS / MINIFS, SUMIF / COUNTIF / AVERAGEIF and
  SUMPRODUCT criteria.
- ``ParsedFormula.r1c1`` is the formula with A1 areas rewritten to R1C1 relative to ``ctx.cell``
  (everything else kept byte for byte), so copies of one relative formula give the same text.
- ``format_formula(ast)`` prints the canonical file form; parse -> print -> parse is the identity
  on the AST. ``translate(formula, origin, target)`` shifts relative references (shared-formula
  expansion helper; X1 owns expansion itself).
- Malformed input never raises from ``parse``: the result carries ``error`` (``"<code> at <pos>:
  <message>"``) and ``error_code``, ``refs`` is empty and ``dynamic`` is True (nothing about what
  it reads is known). ``parse_ast`` raises the typed ``FormulaSyntaxError`` instead.

What is not built
-----------------
- R1C1 input. Formulas are read in A1 form only (OOXML stores A1).
- Intersection (space) and implicit intersection (``@``) are over-approximated by their operands.
- The T1 fixture check ("every T1 formula parses and its references equal the manifest") waits for
  T1 to land; the table-driven suite covers the same kinds.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from desk.interfaces import FormulaContext, LookupUse, ParsedFormula, Ref, RefKind, TableObject

__all__ = [
    "MAX_COLS",
    "MAX_ROWS",
    "Array",
    "Binary",
    "Bool",
    "Call",
    "DynamicUse",
    "Err",
    "ExcelFormulaParser",
    "FormulaSyntaxError",
    "Func",
    "Missing",
    "NameNode",
    "Node",
    "Number",
    "Paren",
    "ParsedFormulaDetail",
    "Postfix",
    "RefDetail",
    "RefNode",
    "Str",
    "StructNode",
    "Unary",
    "context",
    "context_from_structure",
    "format_formula",
    "lookup_signature",
    "names_from_defined",
    "parse",
    "parse_ast",
    "to_r1c1",
    "translate",
]

MAX_ROWS = 1_048_576
MAX_COLS = 16_384
MAX_FORMULA_LEN = 32_768  # Excel's own limit is 8,192; defined names and generators can be longer
MAX_NESTING = 100  # parentheses, function calls, array constants and prefix operators
MAX_DEPTH = 500  # AST depth (long chains like A1+A2+...); guards the recursive passes
MAX_NAME_DEPTH = 32
# Bound on defined-name expansions and emitted references for one top-level parse, so names that refer to
# each other repeatedly (N1 = N2+N2, N2 = N3+N3, ...) cannot make analysis exponential.
MAX_NAME_EXPANSIONS = 2_000
MAX_EMITS = 20_000
# Bound on tree nodes visited in one parse, counting nodes inside expanded names: the real measure of work.
MAX_WALKED_NODES = 200_000

# ===========================================================================
# Function catalogue
# ===========================================================================

_KNOWN_FUNCTIONS_TEXT = """
ABS ACCRINT ACCRINTM ACOS ACOSH ACOT ACOTH ADDRESS AGGREGATE AMORDEGRC AMORLINC AND ANCHORARRAY ARABIC
AREAS ARRAYTOTEXT ASC ASIN ASINH ATAN ATAN2 ATANH AVEDEV AVERAGE AVERAGEA AVERAGEIF AVERAGEIFS BAHTTEXT
BASE BESSELI BESSELJ BESSELK BESSELY BETA.DIST BETA.INV BETADIST BETAINV BIN2DEC BIN2HEX BIN2OCT
BINOM.DIST BINOM.DIST.RANGE BINOM.INV BINOMDIST BITAND BITLSHIFT BITOR BITRSHIFT BITXOR BYCOL BYROW
CALL CEILING CEILING.MATH CEILING.PRECISE CELL CHAR CHIDIST CHIINV CHISQ.DIST CHISQ.DIST.RT CHISQ.INV
CHISQ.INV.RT CHISQ.TEST CHITEST CHOOSE CHOOSECOLS CHOOSEROWS CLEAN CODE COLUMN COLUMNS COMBIN COMBINA
COMPLEX CONCAT CONCATENATE CONFIDENCE CONFIDENCE.NORM CONFIDENCE.T CONVERT CORREL COS COSH COT COTH
COUNT COUNTA COUNTBLANK COUNTIF COUNTIFS COUPDAYBS COUPDAYS COUPDAYSNC COUPNCD COUPNUM COUPPCD COVAR
COVARIANCE.P COVARIANCE.S CRITBINOM CSC CSCH CUBEKPIMEMBER CUBEMEMBER CUBEMEMBERPROPERTY
CUBERANKEDMEMBER CUBESET CUBESETCOUNT CUBEVALUE CUMIPMT CUMPRINC DATE DATEDIF DATEVALUE DAVERAGE DAY
DAYS DAYS360 DB DBCS DCOUNT DCOUNTA DDB DEC2BIN DEC2HEX DEC2OCT DECIMAL DEGREES DELTA DETECTLANGUAGE
DEVSQ DGET DISC DMAX DMIN DOLLAR DOLLARDE DOLLARFR DPRODUCT DROP DSTDEV DSTDEVP DSUM DURATION DVAR
DVARP ECMA.CEILING EDATE EFFECT ENCODEURL EOMONTH ERF ERF.PRECISE ERFC ERFC.PRECISE ERROR.TYPE
EUROCONVERT EVEN EXACT EXP EXPAND EXPON.DIST EXPONDIST F.DIST F.DIST.RT F.INV F.INV.RT F.TEST FACT
FACTDOUBLE FALSE FDIST FIELDVALUE FILTER FILTERXML FIND FINDB FINV FISHER FISHERINV FIXED FLOOR
FLOOR.MATH FLOOR.PRECISE FORECAST FORECAST.ETS FORECAST.ETS.CONFINT FORECAST.ETS.SEASONALITY
FORECAST.ETS.STAT FORECAST.LINEAR FORMULATEXT FREQUENCY FTEST FV FVSCHEDULE GAMMA GAMMA.DIST GAMMA.INV
GAMMADIST GAMMAINV GAMMALN GAMMALN.PRECISE GAUSS GCD GEOMEAN GESTEP GETPIVOTDATA GROUPBY GROWTH
HARMEAN HEX2BIN HEX2DEC HEX2OCT HLOOKUP HOUR HSTACK HYPERLINK HYPGEOM.DIST HYPGEOMDIST IF IFERROR
IFNA IFS IMABS IMAGE IMAGINARY IMARGUMENT IMCONJUGATE IMCOS IMCOSH IMCOT IMCSC IMCSCH IMDIV IMEXP
IMLN IMLOG10 IMLOG2 IMPOWER IMPRODUCT IMREAL IMSEC IMSECH IMSIN IMSINH IMSQRT IMSUB IMSUM IMTAN INDEX
INDIRECT INFO INT INTERCEPT INTRATE IPMT IRR ISBLANK ISERR ISERROR ISEVEN ISFORMULA ISLOGICAL ISNA
ISNONTEXT ISNUMBER ISO.CEILING ISODD ISOMITTED ISOWEEKNUM ISPMT ISREF ISTEXT JIS KURT LAMBDA LARGE
LCM LEFT LEFTB LEN LENB LET LINEST LN LOG LOG10 LOGEST LOGINV LOGNORM.DIST LOGNORM.INV LOGNORMDIST
LOOKUP LOWER MAKEARRAY MAP MATCH MAX MAXA MAXIFS MDETERM MDURATION MEDIAN MID MIDB MIN MINA MINIFS
MINUTE MINVERSE MIRR MMULT MOD MODE MODE.MULT MODE.SNGL MONTH MROUND MULTINOMIAL MUNIT N NA
NEGBINOM.DIST NEGBINOMDIST NETWORKDAYS NETWORKDAYS.INTL NOMINAL NORM.DIST NORM.INV NORM.S.DIST
NORM.S.INV NORMDIST NORMINV NORMSDIST NORMSINV NOT NOW NPER NPV NUMBERVALUE OCT2BIN OCT2DEC OCT2HEX
ODD ODDFPRICE ODDFYIELD ODDLPRICE ODDLYIELD OFFSET OR PDURATION PEARSON PERCENTILE PERCENTILE.EXC
PERCENTILE.INC PERCENTOF PERCENTRANK PERCENTRANK.EXC PERCENTRANK.INC PERMUT PERMUTATIONA PHI PHONETIC
PI PIVOTBY PMT POISSON POISSON.DIST POWER PPMT PRICE PRICEDISC PRICEMAT PROB PRODUCT PROPER PV PY
QUARTILE QUARTILE.EXC QUARTILE.INC QUOTIENT RADIANS RAND RANDARRAY RANDBETWEEN RANK RANK.AVG RANK.EQ
RATE RECEIVED REDUCE REGEXEXTRACT REGEXREPLACE REGEXTEST REGISTER.ID REPLACE REPLACEB REPT RIGHT
RIGHTB ROMAN ROUND ROUNDDOWN ROUNDUP ROW ROWS RRI RSQ RTD SCAN SEARCH SEARCHB SEC SECH SECOND
SEQUENCE SERIESSUM SHEET SHEETS SIGN SIN SINGLE SINH SKEW SKEW.P SLN SLOPE SMALL SORT SORTBY SQRT
SQRTPI STANDARDIZE STDEV STDEV.P STDEV.S STDEVA STDEVP STDEVPA STEYX STOCKHISTORY SUBSTITUTE SUBTOTAL
SUM SUMIF SUMIFS SUMPRODUCT SUMSQ SUMX2MY2 SUMX2PY2 SUMXMY2 SWITCH SYD T T.DIST T.DIST.2T T.DIST.RT
T.INV T.INV.2T T.TEST TAKE TAN TANH TBILLEQ TBILLPRICE TBILLYIELD TDIST TEXT TEXTAFTER TEXTBEFORE
TEXTJOIN TEXTSPLIT TIME TIMEVALUE TINV TOCOL TODAY TOROW TRANSLATE TRANSPOSE TREND TRIM TRIMMEAN
TRIMRANGE TRUE TRUNC TTEST TYPE UNICHAR UNICODE UNIQUE UPPER USDOLLAR VALUE VALUETOTEXT VAR VAR.P
VAR.S VARA VARP VARPA VDB VLOOKUP VSTACK WEBSERVICE WEEKDAY WEEKNUM WEIBULL WEIBULL.DIST WORKDAY
WORKDAY.INTL WRAPCOLS WRAPROWS XIRR XLOOKUP XMATCH XNPV XOR YEAR YEARFRAC YIELD YIELDDISC YIELDMAT
Z.TEST ZTEST
"""

KNOWN_FUNCTIONS: frozenset[str] = frozenset(_KNOWN_FUNCTIONS_TEXT.split())
VOLATILE_FUNCTIONS = frozenset(
    {"NOW", "TODAY", "RAND", "RANDBETWEEN", "RANDARRAY", "OFFSET", "INDIRECT", "CELL", "INFO"}
)
EXTERNAL_DATA_FUNCTIONS = frozenset(
    {
        "RTD",
        "WEBSERVICE",
        "STOCKHISTORY",
        "CALL",
        "REGISTER.ID",
        "PY",
        "TRANSLATE",
        "DETECTLANGUAGE",
        "CUBEKPIMEMBER",
        "CUBEMEMBER",
        "CUBEMEMBERPROPERTY",
        "CUBERANKEDMEMBER",
        "CUBESET",
        "CUBESETCOUNT",
        "CUBEVALUE",
    }
)
_LOOKUP_FUNCTIONS = frozenset(
    {
        "VLOOKUP",
        "HLOOKUP",
        "LOOKUP",
        "XLOOKUP",
        "MATCH",
        "XMATCH",
        "INDEX",
        "SUMIFS",
        "COUNTIFS",
        "AVERAGEIFS",
        "MAXIFS",
        "MINIFS",
        "SUMIF",
        "COUNTIF",
        "AVERAGEIF",
        "SUMPRODUCT",
    }
)
_ERRORS = (
    "#GETTING_DATA",
    "#EXTERNAL!",
    "#UNKNOWN!",
    "#BLOCKED!",
    "#CONNECT!",
    "#PYTHON!",
    "#DIV/0!",
    "#VALUE!",
    "#SPILL!",
    "#FIELD!",
    "#CALC!",
    "#BUSY!",
    "#NULL!",
    "#NAME?",
    "#NUM!",
    "#REF!",
    "#N/A",
)
_SPECIAL_ITEMS = {
    "#all": "#All",
    "#data": "#Data",
    "#headers": "#Headers",
    "#totals": "#Totals",
    "#this row": "#This Row",
}


def normalize_function_name(name: str) -> str:
    """Upper case with the ``_xlfn.`` and ``_xlws.`` storage prefixes removed."""
    n = name.upper()
    while True:
        if n.startswith("_XLFN.") or n.startswith("_XLWS."):
            n = n[6:]
        else:
            return n


def _var_key(name: str) -> str:
    n = name.casefold()
    return n[6:] if n.startswith("_xlpm.") else n


# ===========================================================================
# Errors
# ===========================================================================


class FormulaSyntaxError(ValueError):
    """The formula text could not be parsed. ``code`` is machine-readable, ``pos`` a character offset."""

    def __init__(self, code: str, pos: int, message: str) -> None:
        super().__init__(f"{code} at {pos}: {message}")
        self.code = code
        self.pos = pos
        self.message = message


# ===========================================================================
# AST
# ===========================================================================


@dataclass(frozen=True, slots=True)
class Area:
    """An A1 area as written: column and row numbers (1-based) and absolute flags.

    Whole columns have ``r1 = r2 = None``; whole rows have ``c1 = c2 = None``. ``single`` is True
    for a single cell written without ``:``.
    """

    c1: int | None
    r1: int | None
    c2: int | None
    r2: int | None
    ac1: bool = False
    ar1: bool = False
    ac2: bool = False
    ar2: bool = False
    single: bool = False


@dataclass(frozen=True, slots=True)
class Number:
    text: str


@dataclass(frozen=True, slots=True)
class Str:
    value: str


@dataclass(frozen=True, slots=True)
class Bool:
    value: bool


@dataclass(frozen=True, slots=True)
class Err:
    code: str


@dataclass(frozen=True, slots=True)
class Missing:
    """An omitted function argument, as in ``IF(A1,,1)``."""


@dataclass(frozen=True, slots=True)
class RefNode:
    """A cell, range, whole row or column; ``area`` None is a ``#REF!`` reference."""

    workbook: str | None
    sheet: str | None
    sheet2: str | None
    area: Area | None
    span: tuple[int, int] = field(default=(0, 0), compare=False)


@dataclass(frozen=True, slots=True)
class NameNode:
    """A defined name, LET/LAMBDA variable or table name, optionally sheet- or workbook-qualified."""

    name: str
    workbook: str | None = None
    sheet: str | None = None
    span: tuple[int, int] = field(default=(0, 0), compare=False)


@dataclass(frozen=True, slots=True)
class StructNode:
    """A structured reference. ``table`` None is the bare form (``[@Qty]``) inside a table."""

    table: str | None
    workbook: str | None
    items: tuple[str, ...]
    col1: str | None
    col2: str | None
    span: tuple[int, int] = field(default=(0, 0), compare=False)


@dataclass(frozen=True, slots=True)
class Array:
    rows: tuple[tuple[Node, ...], ...]


@dataclass(frozen=True, slots=True)
class Func:
    name: str  # as written, prefixes kept
    args: tuple[Node, ...]
    span: tuple[int, int] = field(default=(0, 0), compare=False)


@dataclass(frozen=True, slots=True)
class Call:
    """Calling the result of an expression, e.g. ``LAMBDA(x,x+1)(A1)``."""

    callee: Node
    args: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Unary:
    op: str  # '-', '+', '@'
    operand: Node


@dataclass(frozen=True, slots=True)
class Postfix:
    op: str  # '%', '#'
    operand: Node


@dataclass(frozen=True, slots=True)
class Binary:
    op: str  # arithmetic, comparison, '&', ':' (range), ',' (union), ' ' (intersection)
    left: Node
    right: Node


@dataclass(frozen=True, slots=True)
class Paren:
    expr: Node


Node = (
    Number
    | Str
    | Bool
    | Err
    | Missing
    | RefNode
    | NameNode
    | StructNode
    | Array
    | Func
    | Call
    | Unary
    | Postfix
    | Binary
    | Paren
)


def _children(n: Node) -> tuple[Node, ...]:
    if isinstance(n, Binary):
        return (n.left, n.right)
    if isinstance(n, (Unary, Postfix)):
        return (n.operand,)
    if isinstance(n, Paren):
        return (n.expr,)
    if isinstance(n, Func):
        return n.args
    if isinstance(n, Call):
        return (n.callee, *n.args)
    if isinstance(n, Array):
        return tuple(e for row in n.rows for e in row)
    return ()


# ===========================================================================
# A1 helpers
# ===========================================================================


def col_to_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def index_to_col(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


_CELL = r"(\$?)([A-Za-z]{1,3})(\$?)([0-9]{1,7})"
_END = r"(?![\w.\\?(\[!‌‍])"
_AREA_RE = re.compile(
    rf"{_CELL}(?::{_CELL})?{_END}"
    rf"|(\$?)([A-Za-z]{{1,3}}):(\$?)([A-Za-z]{{1,3}}){_END}"
    rf"|(\$?)([0-9]{{1,7}}):(\$?)([0-9]{{1,7}}){_END}"
)
_CELL_ONLY_RE = re.compile(r"\$?([A-Za-z]{1,3})\$?([0-9]{1,7})")
_SC = r"[\w.‌‍]"
_SHEET_RE = re.compile(rf"([^\W\d]{_SC}*)(?::([^\W\d]{_SC}*))?!")
_WORD_RE = re.compile(r"[\w.\\?‌‍]+")
_NUMBER_RE = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_SIMPLE_SHEET_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
_R1C1_LIKE_RE = re.compile(r"(?i)(r[0-9]*c?[0-9]*|c[0-9]*)")


def _area_from_match(m: re.Match[str]) -> Area | None:
    """Build an Area from an _AREA_RE match; None when outside the sheet's bounds."""
    g = m.groups()
    if g[1] is not None:
        c1, r1 = col_to_index(g[1]), int(g[3])
        if g[5] is not None:
            c2, r2 = col_to_index(g[5]), int(g[7])
            area = Area(c1, r1, c2, r2, g[0] == "$", g[2] == "$", g[4] == "$", g[6] == "$")
        else:
            c2, r2 = c1, r1
            area = Area(c1, r1, c1, r1, g[0] == "$", g[2] == "$", g[0] == "$", g[2] == "$", single=True)
        if not (1 <= c1 <= MAX_COLS and 1 <= c2 <= MAX_COLS and 1 <= r1 <= MAX_ROWS and 1 <= r2 <= MAX_ROWS):
            return None
        return area
    if g[9] is not None:
        c1, c2 = col_to_index(g[9]), col_to_index(g[11])
        if not (1 <= c1 <= MAX_COLS and 1 <= c2 <= MAX_COLS):
            return None
        return Area(c1, None, c2, None, g[8] == "$", False, g[10] == "$", False)
    r1, r2 = int(g[13]), int(g[15])
    if not (1 <= r1 <= MAX_ROWS and 1 <= r2 <= MAX_ROWS):
        return None
    return Area(None, r1, None, r2, False, g[12] == "$", False, g[14] == "$")


def _parse_cell(cell: str) -> tuple[int, int] | None:
    """(row, col) of an A1 cell such as 'H5' or '$H$5'; None when invalid."""
    m = _CELL_ONLY_RE.fullmatch(cell.strip())
    if not m:
        return None
    c, r = col_to_index(m.group(1)), int(m.group(2))
    if not (1 <= c <= MAX_COLS and 1 <= r <= MAX_ROWS):
        return None
    return r, c


def _range_text(c1: int | None, r1: int | None, c2: int | None, r2: int | None) -> tuple[RefKind, str]:
    if r1 is None or r2 is None:
        return RefKind.whole_column, f"{index_to_col(c1 or 1)}:{index_to_col(c2 or MAX_COLS)}"
    if c1 is None or c2 is None:
        return RefKind.whole_row, f"{r1}:{r2}"
    if c1 == c2 and r1 == r2:
        return RefKind.cell, f"{index_to_col(c1)}{r1}"
    return RefKind.range, f"{index_to_col(c1)}{r1}:{index_to_col(c2)}{r2}"


# ===========================================================================
# Tokenizer
# ===========================================================================


@dataclass(slots=True)
class _Tok:
    kind: str  # NUM STR BOOL ERR REF NAME STRUCT FUNC OP COMMA SEMI LPAREN RPAREN LBRACE RBRACE SPILL EOF
    value: Any
    start: int
    end: int
    ws: bool  # whitespace before the token
    area_start: int = -1  # REF: where the A1 area text begins (after any prefix)


_WS = " \t\r\n"
_DIGITS = frozenset("0123456789")  # str.isdigit() is also True for Persian and Arabic digits


def _is_index(s: str) -> bool:
    return s.isascii() and s.isdigit()


def _local(workbook: str | None) -> bool:
    """No workbook prefix, or ``[0]``, which is this workbook."""
    return workbook is None or workbook == "0"


_OPERAND_END = frozenset({"REF", "NAME", "STRUCT", "RPAREN"})


def _scan_group(text: str, i: int, end: int) -> tuple[str, int]:
    """Bracket group starting at text[i] == '['; returns (inner text, index after ']'). ``'`` escapes."""
    depth = 0
    j = i
    while j < end:
        ch = text[j]
        if ch == "'":
            j += 2
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return text[i + 1 : j], j + 1
        j += 1
    raise FormulaSyntaxError("unterminated_bracket", i, "'[' without matching ']'")


def _unescape(s: str) -> str:
    out = []
    k = 0
    while k < len(s):
        if s[k] == "'" and k + 1 < len(s):
            out.append(s[k + 1])
            k += 2
        else:
            out.append(s[k])
            k += 1
    return "".join(out)


def _split_top(s: str, base: int) -> list[tuple[str, str]]:
    """Split ``[a],[b]:[c]`` into (separator, inner) pairs; separator '' for the first."""
    parts: list[tuple[str, str]] = []
    k = 0
    sep = ""
    while k < len(s):
        if s[k] != "[":
            raise FormulaSyntaxError(
                "bad_structured_reference", base + k, "expected '[' in structured reference"
            )
        inner, nk = _scan_group(s, k, len(s))
        parts.append((sep, inner))
        k = nk
        while k < len(s) and s[k] == " ":
            k += 1
        if k < len(s):
            if s[k] not in ",:":
                raise FormulaSyntaxError("bad_structured_reference", base + k, "expected ',' or ':'")
            sep = s[k]
            k += 1
            while k < len(s) and s[k] == " ":
                k += 1
            if k >= len(s):
                raise FormulaSyntaxError("bad_structured_reference", base + k, "dangling separator")
    return parts


def _parse_struct_inner(s: str, base: int) -> tuple[tuple[str, ...], str | None, str | None]:
    """Inner text of ``Table[...]`` -> (special items, first column, last column)."""
    st = s.strip(" ")
    if st == "":
        return (), None, None
    if st.startswith("@"):
        rest = st[1:].strip(" ")
        if rest == "":
            return ("#This Row",), None, None
        if rest.startswith("["):
            parts = _split_top(rest, base)
            cols = _columns_from(parts, base, allow_items=False)
            return ("#This Row",), cols[0], cols[1]
        return ("#This Row",), _unescape(rest), None
    if st.startswith("#"):
        item = _SPECIAL_ITEMS.get(st.casefold())
        if item is None:
            raise FormulaSyntaxError("bad_structured_reference", base, f"unknown special item {st!r}")
        return (item,), None, None
    if st.startswith("["):
        parts = _split_top(st, base)
        items: list[str] = []
        col_parts: list[tuple[str, str]] = []
        for sep, inner in parts:
            key = inner.strip(" ").casefold()
            if key.startswith("#") and key in _SPECIAL_ITEMS and not col_parts:
                if sep == ":":
                    raise FormulaSyntaxError("bad_structured_reference", base, "':' between special items")
                if _SPECIAL_ITEMS[key] in items:
                    raise FormulaSyntaxError("bad_structured_reference", base, "repeated special item")
                items.append(_SPECIAL_ITEMS[key])
            elif inner.strip(" ") == "@" and not col_parts:
                items.append("#This Row")
            else:
                col_parts.append((sep, inner))
        if col_parts and items and col_parts[0][0] != ",":
            raise FormulaSyntaxError("bad_structured_reference", base, "expected ',' before the column")
        if col_parts:
            col_parts[0] = ("", col_parts[0][1])
        c1, c2 = _columns_from(col_parts, base, allow_items=False) if col_parts else (None, None)
        return tuple(items), c1, c2
    return (), _unescape(st), None


def _columns_from(
    parts: list[tuple[str, str]], base: int, *, allow_items: bool
) -> tuple[str | None, str | None]:
    if not parts or len(parts) > 2:
        raise FormulaSyntaxError("bad_structured_reference", base, "expected one column or a column range")
    names = []
    for sep, inner in parts:
        if inner.startswith("#") and not allow_items and inner.casefold() in _SPECIAL_ITEMS:
            raise FormulaSyntaxError("bad_structured_reference", base, "special item after a column")
        if "[" in inner.replace("'[", ""):
            raise FormulaSyntaxError("bad_structured_reference", base, "nested brackets in a column name")
        names.append((sep, _unescape(inner)))
    if len(names) == 2 and names[1][0] != ":":
        raise FormulaSyntaxError("bad_structured_reference", base, "columns must be joined with ':'")
    return names[0][1], (names[1][1] if len(names) == 2 else None)


class _Lexer:
    def __init__(self, text: str, start: int, end: int) -> None:
        self.t = text
        self.start = start
        self.end = end

    def tokens(self) -> list[_Tok]:
        out: list[_Tok] = []
        i = self.start
        ws = False
        t, end = self.t, self.end
        while i < end:
            if t[i] in _WS:
                ws = True
                i += 1
                continue
            tok = self._one(i, ws, out[-1] if out else None)
            out.append(tok)
            i = tok.end
            ws = False
        out.append(_Tok("EOF", None, end, end, ws))
        return out

    # -- one token ---------------------------------------------------------------

    def _one(self, i: int, ws: bool, prev: _Tok | None) -> _Tok:
        t, end = self.t, self.end
        c = t[i]
        if c == '"':
            return self._string(i, ws)
        if c == "'":
            return self._quoted(i, ws)
        if c == "[":
            return self._bracket(i, ws)
        if c == "#":
            if prev is not None and not ws and prev.kind in _OPERAND_END:
                return _Tok("SPILL", "#", i, i + 1, ws)
            up = t[i : i + 14].upper()
            for e in _ERRORS:
                if up.startswith(e):
                    return _Tok("ERR", e, i, i + len(e), ws)
            raise FormulaSyntaxError("bad_error_literal", i, "unknown error literal")
        if c in _DIGITS or (c == "." and i + 1 < end and t[i + 1] in _DIGITS):
            m = _AREA_RE.match(t, i, end)
            if m and m.group(14) is not None:
                area = _area_from_match(m)
                if area is None:
                    raise FormulaSyntaxError("bad_reference", i, "row outside the sheet")
                return _Tok("REF", RefNode(None, None, None, area, (i, m.end())), i, m.end(), ws, i)
            m = _NUMBER_RE.match(t, i, end)
            assert m is not None
            return _Tok("NUM", m.group(0), i, m.end(), ws)
        if c == "$" or c.isalpha() or c in "_\\":
            m = _SHEET_RE.match(t, i, end)
            if m and not _CELL_ONLY_RE.fullmatch(m.group(1)):
                return self._target(i, m.end(), None, m.group(1), m.group(2), ws)
            m = _AREA_RE.match(t, i, end)
            if m:
                area = _area_from_match(m)
                if area is not None:
                    return _Tok("REF", RefNode(None, None, None, area, (i, m.end())), i, m.end(), ws, i)
                if m.group(5) is not None or m.group(9) is not None:
                    raise FormulaSyntaxError("bad_reference", i, "reference outside the sheet")
            if c == "$":
                raise FormulaSyntaxError("bad_reference", i, "'$' not followed by a reference")
            return self._word(i, ws)
        if c in "<>":
            two = t[i : i + 2]
            if two in ("<=", ">=", "<>"):
                return _Tok("OP", two, i, i + 2, ws)
            return _Tok("OP", c, i, i + 1, ws)
        simple = {
            ",": "COMMA",
            ";": "SEMI",
            "(": "LPAREN",
            ")": "RPAREN",
            "{": "LBRACE",
            "}": "RBRACE",
        }
        if c in simple:
            return _Tok(simple[c], c, i, i + 1, ws)
        if c in "+-*/^&=%@:":
            return _Tok("OP", c, i, i + 1, ws)
        raise FormulaSyntaxError("unexpected_character", i, f"unexpected character {c!r}")

    def _string(self, i: int, ws: bool) -> _Tok:
        t, end = self.t, self.end
        j = i + 1
        buf = []
        while j < end:
            if t[j] == '"':
                if j + 1 < end and t[j + 1] == '"':
                    buf.append('"')
                    j += 2
                    continue
                return _Tok("STR", "".join(buf), i, j + 1, ws)
            buf.append(t[j])
            j += 1
        raise FormulaSyntaxError("unterminated_string", i, "string without closing quote")

    def _quoted(self, i: int, ws: bool) -> _Tok:
        t, end = self.t, self.end
        j = i + 1
        buf = []
        while j < end:
            if t[j] == "'":
                if j + 1 < end and t[j + 1] == "'":
                    buf.append("'")
                    j += 2
                    continue
                break
            buf.append(t[j])
            j += 1
        else:
            raise FormulaSyntaxError("unterminated_sheet_name", i, "quoted sheet name without closing quote")
        if j + 1 >= end or t[j + 1] != "!":
            raise FormulaSyntaxError("bad_sheet_name", j, "quoted sheet name must be followed by '!'")
        content = "".join(buf)
        workbook: str | None = None
        if "[" in content:
            # sheet and book names cannot hold brackets; a directory can, so take the last pair
            cl = content.rfind("]")
            o = content.rfind("[", 0, cl) if cl >= 0 else -1
            if cl < 0 or o < 0:
                raise FormulaSyntaxError("bad_sheet_name", i, "'[' without ']' in quoted prefix")
            workbook = content[:o] + content[o + 1 : cl]
            content = content[cl + 1 :]
            if workbook == "":
                raise FormulaSyntaxError("bad_sheet_name", i, "empty workbook name")
        s1: str | None
        s2: str | None = None
        if content == "":
            if workbook is None:
                raise FormulaSyntaxError("bad_sheet_name", i, "empty sheet name")
            s1 = None
        elif ":" in content:
            s1, s2 = content.split(":", 1)
            if not s1 or not s2 or ":" in s2:
                raise FormulaSyntaxError("bad_sheet_name", i, "bad 3-D sheet range")
        else:
            s1 = content
        return self._target(i, j + 2, workbook, s1, s2, ws)

    def _bracket(self, i: int, ws: bool) -> _Tok:
        t, end = self.t, self.end
        inner, k = _scan_group(t, i, end)
        if "[" not in inner and inner.strip() != "" and k < end:
            if t[k] == "!":
                return self._target(i, k + 1, inner, None, None, ws)
            m = _SHEET_RE.match(t, k, end)
            if m:
                return self._target(i, m.end(), inner, m.group(1), m.group(2), ws)
        items, c1, c2 = _parse_struct_inner(inner, i + 1)
        return _Tok("STRUCT", StructNode(None, None, items, c1, c2, (i, k)), i, k, ws)

    def _target(self, i: int, j: int, workbook: str | None, s1: str | None, s2: str | None, ws: bool) -> _Tok:
        """What follows a ``prefix!``: an area, ``#REF!`` or a name."""
        t, end = self.t, self.end
        if t[j : j + 5].upper() == "#REF!":
            return _Tok("REF", RefNode(workbook, s1, s2, None, (i, j + 5)), i, j + 5, ws, j)
        if s1 is not None:
            m = _AREA_RE.match(t, j, end)
            if m:
                area = _area_from_match(m)
                if area is None:
                    raise FormulaSyntaxError("bad_reference", j, "reference outside the sheet")
                return _Tok("REF", RefNode(workbook, s1, s2, area, (i, m.end())), i, m.end(), ws, j)
        if j < end and (t[j].isalpha() or t[j] in "_\\"):
            m = _WORD_RE.match(t, j, end)
            assert m is not None
            k = m.end()
            if s2 is not None:
                raise FormulaSyntaxError("bad_reference", j, "a name cannot follow a 3-D sheet range")
            if k < end and t[k] == "(":
                raise FormulaSyntaxError("unsupported", j, "qualified function calls are not supported")
            if k < end and t[k] == "[" and s1 is None:
                inner, k2 = _scan_group(t, k, end)
                items, c1, c2 = _parse_struct_inner(inner, k + 1)
                return _Tok("STRUCT", StructNode(m.group(0), workbook, items, c1, c2, (i, k2)), i, k2, ws)
            return _Tok("NAME", NameNode(m.group(0), workbook, s1, (i, k)), i, k, ws)
        raise FormulaSyntaxError("bad_reference", j, "expected a reference or name after '!'")

    def _word(self, i: int, ws: bool) -> _Tok:
        t, end = self.t, self.end
        m = _WORD_RE.match(t, i, end)
        assert m is not None
        w, k = m.group(0), m.end()
        if k < end and t[k] == "(":
            return _Tok("FUNC", w, i, k, ws)
        if k < end and t[k] == "[":
            inner, k2 = _scan_group(t, k, end)
            items, c1, c2 = _parse_struct_inner(inner, k + 1)
            return _Tok("STRUCT", StructNode(w, None, items, c1, c2, (i, k2)), i, k2, ws)
        up = w.upper()
        if up in ("TRUE", "FALSE"):
            return _Tok("BOOL", up == "TRUE", i, k, ws)
        return _Tok("NAME", NameNode(w, None, None, (i, k)), i, k, ws)


# ===========================================================================
# Parser
# ===========================================================================

_INFIX = {
    "=": 10,
    "<>": 10,
    "<": 10,
    ">": 10,
    "<=": 10,
    ">=": 10,
    "&": 20,
    "+": 30,
    "-": 30,
    "*": 40,
    "/": 40,
    "^": 50,
}
_BP_PERCENT = 60
_BP_PREFIX = 70
_BP_UNION = 80
_BP_ISECT = 90
_BP_RANGE = 100
_BP_SPILL = 110
_ISECT_START = frozenset({"REF", "NAME", "STRUCT", "FUNC", "LPAREN"})


class _Parser:
    def __init__(self, toks: list[_Tok]) -> None:
        self.toks = toks
        self.i = 0
        self.nest = 0

    def peek(self) -> _Tok:
        return self.toks[self.i]

    def take(self) -> _Tok:
        tok = self.toks[self.i]
        self.i += 1
        return tok

    def enter(self, pos: int) -> None:
        self.nest += 1
        if self.nest > MAX_NESTING:
            raise FormulaSyntaxError("too_deep", pos, f"more than {MAX_NESTING} nested levels")

    def parse(self) -> Node:
        if self.peek().kind == "EOF":
            raise FormulaSyntaxError("empty_formula", self.peek().start, "empty formula")
        node = self.expr(0, True)
        tok = self.peek()
        if tok.kind != "EOF":
            raise FormulaSyntaxError("unexpected_token", tok.start, f"unexpected {tok.kind} {tok.value!r}")
        return node

    def expr(self, min_bp: int, union_ok: bool) -> Node:
        left = self.prefix(union_ok)
        while True:
            tok = self.peek()
            k = tok.kind
            if k == "OP" and tok.value in _INFIX:
                lbp = _INFIX[tok.value]
                if lbp <= min_bp:
                    break
                self.take()
                left = Binary(tok.value, left, self.expr(lbp, union_ok))
            elif k == "OP" and tok.value == "%":
                if min_bp >= _BP_PERCENT:
                    break
                self.take()
                left = Postfix("%", left)
            elif k == "OP" and tok.value == ":":
                if min_bp >= _BP_RANGE:
                    break
                self.take()
                left = Binary(":", left, self.expr(_BP_RANGE, union_ok))
            elif k == "COMMA" and union_ok:
                if min_bp >= _BP_UNION:
                    break
                self.take()
                left = Binary(",", left, self.expr(_BP_UNION, union_ok))
            elif k == "SPILL":
                if min_bp >= _BP_SPILL:
                    break
                self.take()
                left = Postfix("#", left)
            elif k == "LPAREN" and not tok.ws and isinstance(left, (Func, Call)):
                self.enter(tok.start)
                left = Call(left, self.args())
                self.nest -= 1
            elif tok.ws and k in _ISECT_START:
                if min_bp >= _BP_ISECT:
                    break
                left = Binary(" ", left, self.expr(_BP_ISECT, union_ok))
            else:
                break
        return left

    def prefix(self, union_ok: bool) -> Node:
        tok = self.take()
        k = tok.kind
        if k == "NUM":
            return Number(tok.value)
        if k == "STR":
            return Str(tok.value)
        if k == "BOOL":
            return Bool(tok.value)
        if k == "ERR":
            return Err(tok.value)
        if k in ("REF", "NAME", "STRUCT"):
            return tok.value
        if k == "OP" and tok.value in ("-", "+", "@"):
            self.enter(tok.start)
            operand = self.expr(_BP_PREFIX, union_ok)
            self.nest -= 1
            return Unary(tok.value, operand)
        if k == "LPAREN":
            self.enter(tok.start)
            inner = self.expr(0, True)
            close = self.take()
            if close.kind != "RPAREN":
                raise FormulaSyntaxError("unbalanced_parentheses", close.start, "expected ')'")
            self.nest -= 1
            return Paren(inner)
        if k == "FUNC":
            self.enter(tok.start)
            args = self.args()
            self.nest -= 1
            return Func(tok.value, args, (tok.start, self.toks[self.i - 1].end))
        if k == "LBRACE":
            self.enter(tok.start)
            arr = self.array()
            self.nest -= 1
            return arr
        if k == "EOF":
            raise FormulaSyntaxError("unexpected_end", tok.start, "formula ends where an operand is expected")
        raise FormulaSyntaxError("unexpected_token", tok.start, f"unexpected {tok.kind} {tok.value!r}")

    def args(self) -> tuple[Node, ...]:
        open_ = self.take()
        if open_.kind != "LPAREN":
            raise FormulaSyntaxError("unexpected_token", open_.start, "expected '('")
        if self.peek().kind == "RPAREN":
            self.take()
            return ()
        out: list[Node] = []
        while True:
            if self.peek().kind in ("COMMA", "RPAREN"):
                out.append(Missing())
            else:
                out.append(self.expr(0, False))
            tok = self.take()
            if tok.kind == "COMMA":
                continue
            if tok.kind == "RPAREN":
                return tuple(out)
            if tok.kind == "EOF":
                raise FormulaSyntaxError("unbalanced_parentheses", tok.start, "missing ')'")
            raise FormulaSyntaxError(
                "unexpected_token", tok.start, f"unexpected {tok.kind} {tok.value!r} in arguments"
            )

    def array(self) -> Array:
        rows: list[list[Node]] = [[]]
        while True:
            tok = self.take()
            if tok.kind == "OP" and tok.value in ("-", "+"):
                num = self.take()
                if num.kind != "NUM":
                    raise FormulaSyntaxError("bad_array", num.start, "sign must be followed by a number")
                rows[-1].append(Number(("-" if tok.value == "-" else "") + num.value))
            elif tok.kind == "NUM":
                rows[-1].append(Number(tok.value))
            elif tok.kind == "STR":
                rows[-1].append(Str(tok.value))
            elif tok.kind == "BOOL":
                rows[-1].append(Bool(tok.value))
            elif tok.kind == "ERR":
                rows[-1].append(Err(tok.value))
            else:
                raise FormulaSyntaxError(
                    "bad_array", tok.start, "array constants hold only numbers, text, booleans and errors"
                )
            sep = self.take()
            if sep.kind == "COMMA":
                continue
            if sep.kind == "SEMI":
                rows.append([])
                continue
            if sep.kind == "RBRACE":
                break
            raise FormulaSyntaxError("bad_array", sep.start, "expected ',', ';' or '}'")
        if len({len(r) for r in rows}) != 1:
            raise FormulaSyntaxError("bad_array", 0, "array rows of different lengths")
        return Array(tuple(tuple(r) for r in rows))


def _body_bounds(text: str) -> tuple[int, int]:
    """Start and end of the formula body: one leading '=' and ``{=...}`` array braces removed."""
    start, end = 0, len(text)
    while start < end and text[start] in _WS:
        start += 1
    while end > start and text[end - 1] in _WS:
        end -= 1
    if text.startswith("{=", start) and end - start >= 3 and text[end - 1] == "}":
        return start + 2, end - 1
    if start < end and text[start] == "=":
        start += 1
    return start, end


def _ast_depth(node: Node) -> int:
    best = 0
    stack: list[tuple[Node, int]] = [(node, 1)]
    while stack:
        n, d = stack.pop()
        if d > best:
            best = d
        for ch in _children(n):
            stack.append((ch, d + 1))
    return best


@lru_cache(maxsize=65_536)
def _parse_full(text: str) -> tuple[Node, tuple[_Tok, ...]]:
    if len(text) > MAX_FORMULA_LEN:
        raise FormulaSyntaxError(
            "too_long", MAX_FORMULA_LEN, f"formula longer than {MAX_FORMULA_LEN} characters"
        )
    start, end = _body_bounds(text)
    toks = _Lexer(text, start, end).tokens()
    node = _Parser(toks).parse()
    if _ast_depth(node) > MAX_DEPTH:
        raise FormulaSyntaxError("too_deep", 0, f"expression deeper than {MAX_DEPTH} levels")
    return node, tuple(toks)


def parse_ast(formula: str) -> Node:
    """Parse formula text (with or without the leading '=') into an AST. Raises FormulaSyntaxError."""
    if not isinstance(formula, str):
        raise FormulaSyntaxError("not_text", 0, "formula must be a string")
    return _parse_full(formula)[0]


# ===========================================================================
# Printing (canonical A1 file form) and R1C1
# ===========================================================================


def _needs_quote(sheet: str) -> bool:
    if not _SIMPLE_SHEET_RE.fullmatch(sheet):
        return True
    if _CELL_ONLY_RE.fullmatch(sheet) or _R1C1_LIKE_RE.fullmatch(sheet):
        return True
    return sheet.upper() in ("TRUE", "FALSE")


def _fmt_prefix(workbook: str | None, sheet: str | None, sheet2: str | None) -> str:
    if workbook is None and sheet is None:
        return ""
    sheets = (sheet or "") + (":" + sheet2 if sheet2 else "")
    quote = any(_needs_quote(s) for s in (sheet, sheet2) if s)
    if workbook is None:
        body = sheets
    elif _is_index(workbook):
        if not sheets:
            return f"[{workbook}]!"
        body = f"[{workbook}]{sheets}"
    else:
        cut = max(workbook.rfind(ch) for ch in "\\/[]") + 1
        body = f"{workbook[:cut]}[{workbook[cut:]}]{sheets}"
        quote = True
    if quote:
        return "'" + body.replace("'", "''") + "'!"
    return body + "!"


def _fmt_area_a1(a: Area) -> str:
    def part(c: int | None, r: int | None, ac: bool, ar: bool) -> str:
        s = ""
        if c is not None:
            s += ("$" if ac else "") + index_to_col(c)
        if r is not None:
            s += ("$" if ar else "") + str(r)
        return s

    p1 = part(a.c1, a.r1, a.ac1, a.ar1)
    if a.single:
        return p1
    return p1 + ":" + part(a.c2, a.r2, a.ac2, a.ar2)


def _fmt_area_r1c1(a: Area, orow: int, ocol: int) -> str:
    def rpart(r: int | None, ar: bool) -> str:
        if r is None:
            return ""
        if ar:
            return f"R{r}"
        off = r - orow
        return "R" if off == 0 else f"R[{off}]"

    def cpart(c: int | None, ac: bool) -> str:
        if c is None:
            return ""
        if ac:
            return f"C{c}"
        off = c - ocol
        return "C" if off == 0 else f"C[{off}]"

    p1 = rpart(a.r1, a.ar1) + cpart(a.c1, a.ac1)
    if a.single:
        return p1
    p2 = rpart(a.r2, a.ar2) + cpart(a.c2, a.ac2)
    if (a.r1 is None or a.c1 is None) and p1 == p2:
        return p1
    return p1 + ":" + p2


def _esc_col(name: str) -> str:
    return "".join("'" + ch if ch in "[]#'@" else ch for ch in name)


def _fmt_struct(n: StructNode) -> str:
    prefix = ""
    if n.workbook is not None:
        prefix = _fmt_prefix(n.workbook, None, None)
    head = prefix + (n.table or "")
    parts = [f"[{it}]" for it in n.items]
    if n.col1 is not None:
        cp = f"[{_esc_col(n.col1)}]"
        if n.col2 is not None:
            cp += f":[{_esc_col(n.col2)}]"
        parts.append(cp)
    if not parts:
        return head + "[]"
    if len(parts) == 1 and n.items:
        return head + "[" + n.items[0] + "]"
    return head + "[" + ",".join(parts) + "]"


_MERGEABLE = (RefNode, NameNode, Number, Bool)  # can end in a letter or digit
_NAMELIKE = (RefNode, NameNode, Number, Bool, Func, StructNode)  # can start with one


def _edge(node: Node, right: bool) -> Node:
    """The leaf printed at the right (or left) edge of a node."""
    while True:
        if isinstance(node, Binary):
            node = node.right if right else node.left
        elif (isinstance(node, Unary) and right) or (isinstance(node, Postfix) and not right):
            node = node.operand
        elif isinstance(node, Call) and not right:
            node = node.callee
        else:
            return node


def _fmt(node: Node) -> str:
    if isinstance(node, Binary):
        spine: list[Binary] = []
        cur: Node = node
        while isinstance(cur, Binary):
            spine.append(cur)
            cur = cur.left
        out = [_fmt(cur)]
        left: Node = cur
        for b in reversed(spine):
            # 'A1 : B2', 'B : B' and '1 : 3' must not print as one area token
            if (
                b.op == ":"
                and isinstance(_edge(left, True), _MERGEABLE)
                and isinstance(_edge(b.right, False), _NAMELIKE)
            ):
                out.append(" : ")
            else:
                out.append(b.op)
            out.append(_fmt(b.right))
            left = b.right
        return "".join(out)
    if isinstance(node, Number):
        return node.text
    if isinstance(node, Str):
        return '"' + node.value.replace('"', '""') + '"'
    if isinstance(node, Bool):
        return "TRUE" if node.value else "FALSE"
    if isinstance(node, Err):
        return node.code
    if isinstance(node, Missing):
        return ""
    if isinstance(node, RefNode):
        p = _fmt_prefix(node.workbook, node.sheet, node.sheet2)
        return p + ("#REF!" if node.area is None else _fmt_area_a1(node.area))
    if isinstance(node, NameNode):
        return _fmt_prefix(node.workbook, node.sheet, None) + node.name
    if isinstance(node, StructNode):
        return _fmt_struct(node)
    if isinstance(node, Array):
        return "{" + ";".join(",".join(_fmt(e) for e in row) for row in node.rows) + "}"
    if isinstance(node, Func):
        return node.name + "(" + ",".join(_fmt(a) for a in node.args) + ")"
    if isinstance(node, Call):
        return _fmt(node.callee) + "(" + ",".join(_fmt(a) for a in node.args) + ")"
    if isinstance(node, Unary):
        return node.op + _fmt(node.operand)
    if isinstance(node, Postfix):
        return _fmt(node.operand) + node.op
    if isinstance(node, Paren):
        return "(" + _fmt(node.expr) + ")"
    raise TypeError(f"not a formula node: {node!r}")


def format_formula(node: Node, *, leading_equals: bool = False) -> str:
    """Canonical A1 text of an AST (file form). parse_ast(format_formula(n)) == n."""
    return ("=" if leading_equals else "") + _fmt(node)


def _rewrite_areas(text: str, toks: Sequence[_Tok], fn: Any) -> str:
    """Rebuild the body with each REF token's area text replaced by fn(RefNode) (None keeps it)."""
    start, end = _body_bounds(text)
    out: list[str] = []
    pos = start
    for tok in toks:
        if tok.kind != "REF" or tok.value.area is None:
            continue
        rep = fn(tok.value)
        if rep is None:
            continue
        out.append(text[pos : tok.area_start])
        out.append(rep)
        pos = tok.end
    out.append(text[pos:end])
    return "".join(out)


def to_r1c1(formula: str, cell: str) -> str:
    """The formula with every A1 area written in R1C1 relative to ``cell``; '=' prefixed.

    Raises FormulaSyntaxError for malformed formulas or an invalid cell.
    """
    origin = _parse_cell(cell)
    if origin is None:
        raise FormulaSyntaxError("bad_context_cell", 0, f"invalid cell {cell!r}")
    _, toks = _parse_full(formula)
    orow, ocol = origin
    return "=" + _rewrite_areas(formula, toks, lambda r: _fmt_area_r1c1(r.area, orow, ocol))


def _shift_area(a: Area, dr: int, dc: int, wrap: bool) -> Area | None:
    def sh(v: int | None, absolute: bool, d: int, limit: int) -> int | bool | None:
        if v is None or absolute or d == 0:
            return v
        nv = v + d
        if wrap:
            return (nv - 1) % limit + 1
        if not 1 <= nv <= limit:
            return False
        return nv

    vals = (
        sh(a.c1, a.ac1, dc, MAX_COLS),
        sh(a.r1, a.ar1, dr, MAX_ROWS),
        sh(a.c2, a.ac2, dc, MAX_COLS),
        sh(a.r2, a.ar2, dr, MAX_ROWS),
    )
    if any(v is False for v in vals):
        return None
    c1, r1, c2, r2 = vals  # type: ignore[misc]
    return Area(c1, r1, c2, r2, a.ac1, a.ar1, a.ac2, a.ar2, a.single)  # type: ignore[arg-type]


def translate(formula: str, origin: str, target: str) -> str:
    """Shift the relative references of ``formula`` from cell ``origin`` to ``target``.

    The shared-formula rule: absolute parts stay, relative parts move; a reference pushed off the
    sheet becomes ``#REF!``. The rest of the text is kept as written. Keeps a leading '=' if given.
    Raises FormulaSyntaxError for malformed formulas or invalid cells.
    """
    o, t = _parse_cell(origin), _parse_cell(target)
    if o is None or t is None:
        raise FormulaSyntaxError("bad_context_cell", 0, f"invalid cell {origin!r} or {target!r}")
    _, toks = _parse_full(formula)
    dr, dc = t[0] - o[0], t[1] - o[1]

    def rep(r: RefNode) -> str | None:
        sa = _shift_area(r.area, dr, dc, wrap=False)  # type: ignore[arg-type]
        return "#REF!" if sa is None else _fmt_area_a1(sa)

    start, _ = _body_bounds(formula)
    return formula[:start] + _rewrite_areas(formula, toks, rep) + formula[_body_bounds(formula)[1] :]


# ===========================================================================
# Results
# ===========================================================================


@dataclass(frozen=True, slots=True)
class DynamicUse:
    """Why a formula is not statically resolvable. ``kind`` follows UnresolvedItem.kind where it can:
    indirect, offset, unknown_function, addin_function, external_data_connection, pivot_source, and
    unbounded_reference (a range operator whose end cannot be bounded), and analysis_too_large
    (defined names expand past the per-parse work bound, so the reference list is incomplete)."""

    kind: str
    function: str | None = None
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class RefDetail:
    """What ``Ref`` cannot say. ``unresolved`` names why a reference could not be (fully) resolved:
    unknown_name, unknown_table, unknown_column, no_this_row, no_headers, no_totals, empty_data,
    not_in_table, external_name, external_table, unknown_sheet, sheet_order_missing,
    missing_external_link, unindexed_external, circular_name, name_too_deep, name_too_large,
    bad_name_formula."""

    spill: bool = False  # A1# / ANCHORARRAY: the spill range anchored at this cell, size unknown
    approximate: bool = False  # over-approximation (bounding box of a range operator)
    unresolved: str | None = None
    workbook: str | None = None  # external workbook as written, when not an [n] index
    via_name: str | None = None  # defined name the reference came through


@dataclass(frozen=True, slots=True, eq=False)
class ParsedFormulaDetail(ParsedFormula):
    """``ParsedFormula`` plus what the AST knows. Compares and hashes as the plain contract value."""

    ast: Node | None = None
    details: tuple[RefDetail, ...] = ()  # aligned with refs
    dynamic_uses: tuple[DynamicUse, ...] = ()
    lookups: tuple[LookupUse, ...] = ()
    names_used: tuple[str, ...] = ()
    over_approximation: tuple[Ref, ...] = ()
    ref_errors: int = 0  # #REF! references in the text
    error_code: str | None = None

    def _core(self) -> tuple[Any, ...]:
        return (self.refs, self.functions, self.dynamic, self.volatile, self.r1c1, self.error)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, ParsedFormula):
            return self._core() == (
                other.refs,
                other.functions,
                other.dynamic,
                other.volatile,
                other.r1c1,
                other.error,
            )
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self._core())

    def plain(self) -> ParsedFormula:
        """The contract value alone."""
        return ParsedFormula(self.refs, self.functions, self.dynamic, self.volatile, self.r1c1, self.error)

    @property
    def unresolved_refs(self) -> tuple[Ref, ...]:
        return tuple(r for r, d in zip(self.refs, self.details, strict=True) if d.unresolved)


# ===========================================================================
# Context indexes (cached per mapping object)
# ===========================================================================


def _norm_sheet_key(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        s = s[1:-1].replace("''", "'")
    return s.casefold()


class _IdCache:
    def __init__(self, size: int = 32) -> None:
        self.size = size
        self.data: dict[int, tuple[Any, int, Any]] = {}

    def get(self, obj: Any, build: Any) -> Any:
        key = id(obj)
        hit = self.data.get(key)
        n = len(obj)
        if hit is not None and hit[0] is obj and hit[1] == n:
            return hit[2]
        value = build(obj)
        if len(self.data) >= self.size:
            self.data.pop(next(iter(self.data)))
        self.data[key] = (obj, n, value)
        return value


_NAME_INDEX = _IdCache()
_TABLE_INDEX = _IdCache()
_SHEET_INDEX = _IdCache()


def _build_name_index(names: Mapping[str, str]) -> dict[tuple[str | None, str], tuple[str, str, str | None]]:
    idx: dict[tuple[str | None, str], tuple[str, str, str | None]] = {}
    for k, v in names.items():
        if "!" in k:
            sh, nm = k.rsplit("!", 1)
            st = sh.strip()
            if len(st) >= 2 and st[0] == "'" and st[-1] == "'":
                st = st[1:-1].replace("''", "'")
            idx[(st.casefold(), nm.casefold())] = (nm, v, st)
        else:
            idx[(None, k.casefold())] = (k, v, None)
    return idx


def _build_table_index(tables: Mapping[str, TableObject]) -> dict[str, TableObject]:
    idx: dict[str, TableObject] = {}
    for k, t in tables.items():
        for key in (k, t.name, t.display_name):
            if key:
                idx.setdefault(key.casefold(), t)
    return idx


def _build_sheet_index(order: Sequence[str]) -> dict[str, tuple[int, str]]:
    return {s.casefold(): (i, s) for i, s in enumerate(order)}


def _basename(path: str) -> str:
    p = path.replace("\\", "/").rstrip("/")
    return p.rsplit("/", 1)[-1].casefold()


# ===========================================================================
# Analyzer
# ===========================================================================


@dataclass(frozen=True, slots=True)
class _Area:
    sheet: str | None
    workbook: str | None
    c1: int | None
    r1: int | None
    c2: int | None
    r2: int | None


@dataclass(slots=True)
class _Emit:
    ref: Ref
    detail: RefDetail
    area: _Area | None


Ext = list[_Area] | None


def _union(exts: Iterable[Ext]) -> Ext:
    out: list[_Area] = []
    for e in exts:
        if e is None:
            return None
        out.extend(e)
    return out


def _bbox(areas: list[_Area]) -> _Area | None:
    if not areas:
        return None
    first = areas[0]
    key = ((first.sheet or "").casefold(), first.workbook)
    for a in areas[1:]:
        if ((a.sheet or "").casefold(), a.workbook) != key:
            return None
    rows_all = any(a.r1 is None for a in areas)
    cols_all = any(a.c1 is None for a in areas)
    c1 = None if cols_all else min(a.c1 for a in areas if a.c1 is not None)
    c2 = None if cols_all else max(a.c2 for a in areas if a.c2 is not None)
    r1 = None if rows_all else min(a.r1 for a in areas if a.r1 is not None)
    r2 = None if rows_all else max(a.r2 for a in areas if a.r2 is not None)
    if rows_all and cols_all:
        r1, r2 = 1, MAX_ROWS
    return _Area(first.sheet, first.workbook, c1, r1, c2, r2)


def _strip(n: Node) -> Node:
    while True:
        if isinstance(n, Paren):
            n = n.expr
        elif isinstance(n, Unary) and n.op == "@":
            n = n.operand
        else:
            return n


def _literal_int(n: Node) -> int | None:
    n = _strip(n)
    sign = 1
    if isinstance(n, Unary) and n.op in "+-":
        sign = -1 if n.op == "-" else 1
        n = _strip(n.operand)
    if isinstance(n, Number):
        try:
            v = float(n.text)
        except ValueError:
            return None
        if v.is_integer():
            return sign * int(v)
    return None


class _Analyzer:
    def __init__(self, text: str, ctx: FormulaContext, origin: tuple[int, int]) -> None:
        self.text = text
        self.ctx = ctx
        self.orow, self.ocol = origin
        self.emits: list[_Emit] = []
        self.functions: list[str] = []
        self.dyn: list[DynamicUse] = []
        self.volatile = False
        self.names_used: list[str] = []
        self.lookups: list[LookupUse | None] = []
        self.lookup_slot: dict[int, int] = {}
        self.over: list[Ref] = []
        self.ref_errors = 0
        self.node_refs: dict[int, list[_Emit]] = {}
        self.sheet = ctx.sheet
        self.shift: tuple[int, int] | None = None
        self.name_stack: list[tuple[str, str, tuple[str | None, str]]] = []
        self.name_expansions = 0
        self.walked = 0
        self.names = _NAME_INDEX.get(ctx.defined_names, _build_name_index) if ctx.defined_names else {}
        self.tables = _TABLE_INDEX.get(ctx.tables, _build_table_index) if ctx.tables else {}
        self.sheets = _SHEET_INDEX.get(ctx.sheet_order, _build_sheet_index) if ctx.sheet_order else {}

    # -- helpers -----------------------------------------------------------------

    def _src(self, span: tuple[int, int]) -> str:
        return self.text[span[0] : span[1]]

    def _canon_sheet(self, s: str) -> tuple[str, bool | None]:
        if not self.sheets:
            return s, None
        hit = self.sheets.get(s.casefold())
        if hit is None:
            return s, False
        return hit[1], True

    def _ext_index(self, workbook: str) -> tuple[int | None, str | None]:
        """(externalLink index, unresolved reason)."""
        if _is_index(workbook):
            idx = int(workbook)
            if self.ctx.external_links and idx not in self.ctx.external_links:
                return idx, "missing_external_link"
            return idx, None
        base = _basename(workbook)
        hits = [i for i, tgt in (self.ctx.external_links or {}).items() if _basename(tgt) == base]
        if len(hits) == 1:
            return hits[0], None
        return None, "unindexed_external"

    def _dyn(self, kind: str, function: str | None = None, detail: str | None = None) -> None:
        self.dyn.append(DynamicUse(kind, function, detail))

    def _too_large(self, detail: str) -> None:
        """The reference list is now incomplete: say so (once), so nothing treats it as the full set."""
        if not any(d.kind == "analysis_too_large" for d in self.dyn):
            self._dyn("analysis_too_large", None, detail)

    def _emit(
        self,
        node: Any,
        kind: RefKind,
        sheet: str | None,
        rng: str | None,
        text: str,
        area: _Area | None,
        *,
        external_index: int | None = None,
        sheets_3d: tuple[str, ...] = (),
        name: str | None = None,
        spill: bool = False,
        approximate: bool = False,
        unresolved: str | None = None,
        workbook: str | None = None,
    ) -> _Emit:
        via = None
        if self.name_stack:
            outer, outer_text, _ = self.name_stack[0]
            via = outer
            kind = RefKind.defined_name
            name = outer
            text = outer_text
        ref = Ref(kind, sheet, rng, external_index, sheets_3d, name, text)
        e = _Emit(ref, RefDetail(spill, approximate, unresolved, workbook, via), area)
        self.emits.append(e)
        self.node_refs.setdefault(id(node), []).append(e)
        return e

    # -- walk --------------------------------------------------------------------

    def walk(self, node: Node, env: dict[str, Ext], emit: bool = True, spill: bool = False) -> Ext:
        self.walked += 1
        if self.walked > MAX_WALKED_NODES:
            self._too_large(f"stopped after visiting {MAX_WALKED_NODES} nodes")
            return None
        if isinstance(node, RefNode):
            return self._ref(node, emit, spill)
        if isinstance(node, NameNode):
            return self._name(node, env, emit, spill)
        if isinstance(node, StructNode):
            return self._struct(node, emit, spill)
        if isinstance(node, Func):
            return self._func(node, env, spill)
        if isinstance(node, Binary):
            return self._binary(node, env)
        if isinstance(node, Paren):
            return self.walk(node.expr, env, emit, spill)
        if isinstance(node, Unary):
            ext = self.walk(node.operand, env, emit, spill)
            return ext if node.op == "@" else None
        if isinstance(node, Postfix):
            self.walk(node.operand, env, True, spill=node.op == "#")
            return None
        if isinstance(node, Call):
            self.walk(node.callee, env)
            for a in node.args:
                self.walk(a, env)
            return None
        if isinstance(node, Err) and node.code == "#REF!":
            self.ref_errors += 1  # a reference Excel replaced after its target was deleted
        return None  # literals, arrays, missing

    def _ref(self, node: RefNode, emit: bool, spill: bool) -> Ext:
        if node.area is None:
            self.ref_errors += 1
            return None
        a = node.area
        if self.shift is not None:
            a = _shift_area(a, self.shift[0], self.shift[1], wrap=True) or a
        c1, c2 = (a.c1, a.c2) if a.c1 is None or a.c2 is None or a.c1 <= a.c2 else (a.c2, a.c1)
        r1, r2 = (a.r1, a.r2) if a.r1 is None or a.r2 is None or a.r1 <= a.r2 else (a.r2, a.r1)
        kind, rng = _range_text(c1, r1, c2, r2)
        text = self._src(node.span)
        unresolved: str | None = None
        ext_index: int | None = None
        workbook: str | None = None
        sheets_3d: tuple[str, ...] = ()
        if not _local(node.workbook):
            ext_index, unresolved = self._ext_index(node.workbook)  # type: ignore[arg-type]
            if ext_index is None:
                workbook = node.workbook
            kind = RefKind.external
            sheet = node.sheet
            if node.sheet2 is not None:
                sheets_3d = (node.sheet or "", node.sheet2)
        else:
            raw = node.sheet if node.sheet is not None else self.sheet
            sheet, known = self._canon_sheet(raw)
            if known is False:
                unresolved = "unknown_sheet"
            if node.sheet2 is not None:
                kind = RefKind.sheet_3d
                s2, known2 = self._canon_sheet(node.sheet2)
                if known is None:
                    sheets_3d = (sheet, s2)
                    unresolved = "sheet_order_missing"
                elif known and known2:
                    i1, i2 = self.sheets[sheet.casefold()][0], self.sheets[s2.casefold()][0]
                    lo, hi = min(i1, i2), max(i1, i2)
                    sheets_3d = tuple(self.ctx.sheet_order[lo : hi + 1])
                    sheet = sheets_3d[0]
                else:
                    sheets_3d = (sheet, s2)
                    unresolved = "unknown_sheet"
        if sheets_3d:
            areas = [
                _Area(s, workbook or (str(ext_index) if ext_index else None), c1, r1, c2, r2)
                for s in sheets_3d
            ]
        else:
            areas = [_Area(sheet, None if _local(node.workbook) else node.workbook, c1, r1, c2, r2)]
        if emit:
            self._emit(
                node,
                kind,
                sheet,
                rng,
                text,
                areas[0],
                external_index=ext_index,
                sheets_3d=sheets_3d,
                spill=spill,
                unresolved=unresolved,
                workbook=workbook,
            )
        return None if spill else areas

    def _lookup_name(self, name: str, qual: str | None) -> tuple[str, str, str | None] | None:
        nk = name.casefold()
        sheet_key = (qual if qual is not None else self.sheet).casefold()
        hit = self.names.get((sheet_key, nk))
        if hit is None:
            hit = self.names.get((None, nk))
        return hit

    def _name(self, node: NameNode, env: dict[str, Ext], emit: bool, spill: bool) -> Ext:
        text = self._src(node.span)
        if not _local(node.workbook):
            idx, why = self._ext_index(node.workbook)  # type: ignore[arg-type]
            self._emit(
                node,
                RefKind.external,
                node.sheet,
                None,
                text,
                None,
                external_index=idx,
                name=node.name,
                unresolved=why or "external_name",
                workbook=None if idx is not None else node.workbook,
            )
            return None
        if node.sheet is None and _var_key(node.name) in env:
            return env[_var_key(node.name)]
        res = self._lookup_name(node.name, node.sheet)
        if res is not None:
            return self._walk_name(res, node.name, text, node, emit, spill)
        if node.sheet is None:
            table = self.tables.get(node.name.casefold())
            if table is not None:
                sn = StructNode(table.name, None, (), None, None, node.span)
                return self._struct(sn, emit, spill, name_override=table.name, key_node=node)
        self._emit(
            node, RefKind.defined_name, None, None, text, None, name=node.name, unresolved="unknown_name"
        )
        return None

    def _walk_name(
        self,
        res: tuple[str, str, str | None],
        display: str,
        text: str,
        node: Any,
        emit: bool,
        spill: bool,
    ) -> Ext:
        nm, refers_to, scope = res
        key = (scope.casefold() if scope else None, nm.casefold())
        self.names_used.append(f"{self._canon_sheet(scope)[0]}!{nm}" if scope else nm)
        self.name_expansions += 1
        too_large = self.name_expansions > MAX_NAME_EXPANSIONS or len(self.emits) > MAX_EMITS
        circular = any(k == key for _, _, k in self.name_stack)
        if too_large or circular or len(self.name_stack) >= MAX_NAME_DEPTH:
            if too_large:
                why = "name_too_large"
                self._too_large(f"stopped after {MAX_NAME_EXPANSIONS} name expansions")
            elif circular:
                why = "circular_name"
            else:
                why = "name_too_deep"
            self._emit(node, RefKind.defined_name, None, None, text, None, name=display, unresolved=why)
            return None
        try:
            ast = parse_ast(refers_to)
        except FormulaSyntaxError:
            self._emit(
                node,
                RefKind.defined_name,
                None,
                None,
                text,
                None,
                name=display,
                unresolved="bad_name_formula",
            )
            return None
        saved = (self.sheet, self.shift, self.text)
        if scope is not None:
            self.sheet = self._canon_sheet(scope)[0]
        self.shift = (self.orow - 1, self.ocol - 1)
        outer = self.name_stack[0] if self.name_stack else (display, text, key)
        self.name_stack.append((outer[0], outer[1], key))
        self.text = refers_to
        start = len(self.emits)
        try:
            ext = self.walk(ast, {}, emit, spill)
        finally:
            self.name_stack.pop()
            self.sheet, self.shift, self.text = saved
        self.node_refs.setdefault(id(node), []).extend(self.emits[start:])
        return ext

    def _table_for_cell(self) -> TableObject | None:
        if self.name_stack:
            return None
        for t in self.tables.values():
            if t.sheet.casefold() != self.ctx.sheet.casefold():
                continue
            m = _AREA_RE.fullmatch(t.ref.replace("$", ""))
            if not m:
                continue
            a = _area_from_match(m)
            if (
                a
                and a.c1
                and a.c2
                and a.r1
                and a.r2
                and a.c1 <= self.ocol <= a.c2
                and a.r1 <= self.orow <= a.r2
            ):
                return t
        return None

    def _struct(
        self,
        node: StructNode,
        emit: bool,
        spill: bool,
        name_override: str | None = None,
        key_node: Any = None,
    ) -> Ext:
        text = self._src(node.span)
        key_node = key_node or node
        if not _local(node.workbook):
            idx, why = self._ext_index(node.workbook)  # type: ignore[arg-type]
            self._emit(
                key_node,
                RefKind.external,
                None,
                None,
                text,
                None,
                external_index=idx,
                name=text,
                unresolved=why or "external_table",
            )
            return None
        table = self.tables.get(node.table.casefold()) if node.table else self._table_for_cell()
        # bare '[@Qty]' is named after the table it sits in
        name = (table.name if table else "") + text if node.table is None else (name_override or text)
        if table is None:
            why = "unknown_table" if node.table else "not_in_table"
            self._emit(key_node, RefKind.structured, None, None, text, None, name=name, unresolved=why)
            return None
        rng, why, area = self._resolve_struct(table, node)
        sheet = self._canon_sheet(table.sheet)[0]
        kind_area = _Area(sheet, None, *area) if area else None
        if emit or why:
            self._emit(
                key_node,
                RefKind.structured,
                sheet if rng else table.sheet,
                rng,
                text,
                kind_area,
                name=name,
                spill=spill,
                unresolved=why,
            )
        return [kind_area] if kind_area and not spill else None

    def _resolve_struct(
        self, table: TableObject, node: StructNode
    ) -> tuple[str | None, str | None, tuple[int, int, int, int] | None]:
        m = _AREA_RE.fullmatch(table.ref.replace("$", ""))
        a = _area_from_match(m) if m else None
        if a is None or a.c1 is None or a.r1 is None or a.c2 is None or a.r2 is None:
            return None, "unknown_table", None
        c1, r1, c2, r2 = a.c1, a.r1, a.c2, a.r2
        h, t = table.header_row_count, table.totals_row_count
        data = (r1 + h, r2 - t) if r1 + h <= r2 - t else None
        spans: dict[str, tuple[int, int] | None] = {
            "#All": (r1, r2),
            "#Headers": (r1, r1 + h - 1) if h else None,
            "#Data": data,
            "#Totals": (r2 - t + 1, r2) if t else None,
            "#This Row": (self.orow, self.orow) if data and data[0] <= self.orow <= data[1] else None,
        }
        reasons = {
            "#Headers": "no_headers",
            "#Totals": "no_totals",
            "#Data": "empty_data",
            "#This Row": "no_this_row",
        }
        rows: list[int] = []
        for it in node.items or ("#Data",):
            sp = spans[it]
            if sp is None:
                return None, reasons.get(it, "unknown_table"), None
            rows.extend(sp)
        cols = [col.casefold() for col in table.columns]
        if node.col1 is None:
            cc1, cc2 = c1, c2
        else:
            try:
                i1 = cols.index(node.col1.casefold())
                i2 = cols.index(node.col2.casefold()) if node.col2 is not None else i1
            except ValueError:
                return None, "unknown_column", None
            cc1, cc2 = c1 + min(i1, i2), c1 + max(i1, i2)
        rr1, rr2 = min(rows), max(rows)
        return _range_text(cc1, rr1, cc2, rr2)[1], None, (cc1, rr1, cc2, rr2)

    def _binary(self, node: Binary, env: dict[str, Ext]) -> Ext:
        if node.op == ":":
            return self._range_op(node, env)
        spine: list[Binary] = []
        cur: Node = node
        while isinstance(cur, Binary) and cur.op != ":":
            spine.append(cur)
            cur = cur.left
        ext = self.walk(cur, env)
        for b in reversed(spine):
            right = self.walk(b.right, env)
            if b.op == ",":
                ext = _union([ext, right])
            elif b.op == " ":
                ext = ext if ext is not None else right
            else:
                ext = None
        return ext

    def _range_op(self, node: Binary, env: dict[str, Ext]) -> Ext:
        plain_l = isinstance(node.left, RefNode)
        plain_r = isinstance(node.right, RefNode)
        le = self.walk(node.left, env, emit=not plain_l)
        re_ = self.walk(node.right, env, emit=not plain_r)
        both = _union([le, re_])
        box = _bbox(both) if both else None
        if box is None:
            self._dyn("unbounded_reference", None, self._src_of(node))
            if plain_l:
                self.walk(node.left, env)
            if plain_r:
                self.walk(node.right, env)
            return None
        kind, rng = _range_text(box.c1, box.r1, box.c2, box.r2)
        ext_index = None
        workbook = None
        unresolved = None
        if box.workbook is not None:
            kind = RefKind.external
            ext_index, unresolved = self._ext_index(box.workbook)
            workbook = box.workbook if ext_index is None else None
        self._emit(
            node,
            kind,
            box.sheet,
            rng,
            self._src_of(node),
            box,
            external_index=ext_index,
            approximate=not (plain_l and plain_r),
            unresolved=unresolved,
            workbook=workbook,
        )
        return [box]

    def _src_of(self, node: Node) -> str:
        """Source text of a node, from the spans of its first and last spanned descendants."""
        lo, hi = None, None
        stack = [node]
        while stack:
            n = stack.pop()
            sp = getattr(n, "span", None)
            if sp is not None and sp != (0, 0):
                lo = sp[0] if lo is None else min(lo, sp[0])
                hi = sp[1] if hi is None else max(hi, sp[1])
                continue
            stack.extend(_children(n))
        if lo is None or hi is None:
            return format_formula(node)
        return self.text[lo:hi]

    def _func(self, node: Func, env: dict[str, Ext], spill: bool) -> Ext:
        raw = node.name
        fname = normalize_function_name(raw)
        self.functions.append(fname)
        args = node.args
        if fname in _LOOKUP_FUNCTIONS:
            self.lookup_slot[id(node)] = len(self.lookups)
            self.lookups.append(None)
        if _var_key(raw) in env:
            for a in args:
                self.walk(a, env)
            return None
        if fname == "LET" and len(args) >= 3 and len(args) % 2 == 1:
            env2 = dict(env)
            for k in range(0, len(args) - 1, 2):
                nm, val = args[k], args[k + 1]
                ext = self.walk(val, env2)
                if isinstance(nm, NameNode) and nm.sheet is None and nm.workbook is None:
                    env2[_var_key(nm.name)] = ext
                else:
                    self.walk(nm, env2)
            return self.walk(args[-1], env2)
        if fname == "LAMBDA" and args:
            env2 = dict(env)
            for p in args[:-1]:
                if isinstance(p, NameNode) and p.sheet is None and p.workbook is None:
                    env2[_var_key(p.name)] = None
            self.walk(args[-1], env2)
            return None
        if fname not in KNOWN_FUNCTIONS:
            res = self._lookup_name(raw, None)
            if res is not None:
                self._walk_name(res, raw, self._src(node.span), node, True, False)
            elif raw.upper().startswith(("_XLL.", "_XLUDF.")):
                self._dyn("addin_function", fname)
            else:
                self._dyn("unknown_function", fname)
            for a in args:
                self.walk(a, env)
            return None
        if fname in VOLATILE_FUNCTIONS:
            self.volatile = True
        if fname == "INDIRECT":
            self._dyn("indirect", fname, self._src(node.span))
        elif fname == "OFFSET":
            self._dyn("offset", fname, self._src(node.span))
        elif fname in EXTERNAL_DATA_FUNCTIONS:
            self._dyn("external_data_connection", fname)
        elif fname == "GETPIVOTDATA":
            self._dyn("pivot_source", fname)
        if fname == "ANCHORARRAY" and args:
            self.walk(args[0], env, True, spill=True)
            for a in args[1:]:
                self.walk(a, env)
            return None
        exts = [self.walk(a, env) for a in args]
        if fname == "OFFSET":
            self._offset_over(node)
        if fname in _LOOKUP_FUNCTIONS:
            self._lookup(fname, node)

        def ex(i: int) -> Ext:
            return exts[i] if i < len(exts) and not isinstance(args[i], Missing) else None

        if fname in ("INDEX", "SINGLE", "TRIMRANGE"):
            return ex(0)
        if fname == "CHOOSE":
            return _union(exts[1:]) if len(exts) > 1 else None
        if fname == "IF":
            branches = [exts[i] for i in (1, 2) if i < len(exts) and not isinstance(args[i], Missing)]
            return _union(branches) if branches else None
        if fname == "IFS":
            return _union(exts[1::2]) if len(exts) > 1 else None
        if fname == "SWITCH" and len(exts) >= 3:
            results = [exts[i] for i in range(2, len(exts), 2)]
            if len(exts) % 2 == 0:
                results.append(exts[-1])
            return _union(results)
        if fname == "XLOOKUP" and len(exts) >= 3:
            outs = [exts[2]]
            if len(exts) > 3 and not isinstance(args[3], Missing):
                outs.append(exts[3])
            return _union(outs)
        return None

    # -- over-approximations and lookups ----------------------------------------

    def _single(self, n: Node) -> _Emit | None:
        n = _strip(n)
        es = self.node_refs.get(id(n))
        if es and len(es) == 1:
            return es[0]
        return None

    def _offset_over(self, node: Func) -> None:
        args = node.args
        if len(args) < 3:
            return
        base = self._single(args[0])
        if base is None or base.area is None or base.area.c1 is None or base.area.r1 is None:
            return
        a = base.area
        assert a.c2 is not None and a.r2 is not None
        nums = [0 if isinstance(x, Missing) else _literal_int(x) for x in args[1:3]]
        if any(v is None for v in nums):
            return
        dr, dc = nums  # type: ignore[misc]
        h = a.r2 - a.r1 + 1
        w = a.c2 - a.c1 + 1
        if len(args) > 3 and not isinstance(args[3], Missing):
            h = _literal_int(args[3])  # type: ignore[assignment]
        if len(args) > 4 and not isinstance(args[4], Missing):
            w = _literal_int(args[4])  # type: ignore[assignment]
        if h is None or w is None or h < 1 or w < 1:
            return
        r1, c1 = a.r1 + dr, a.c1 + dc  # type: ignore[operator]
        r2, c2 = r1 + h - 1, c1 + w - 1
        if not (r1 >= 1 and r2 <= MAX_ROWS and c1 >= 1 and c2 <= MAX_COLS):
            return
        kind, rng = _range_text(c1, r1, c2, r2)
        self.over.append(Ref(kind, a.sheet, rng, None, (), None, self._src(node.span)))

    def _derive(self, e: _Emit | None, *, col: int | None = None, row: int | None = None) -> Ref | None:
        """A sub-range of a lookup table: the col-th column (1-based) or row-th row."""
        if e is None:
            return None
        a = e.area
        if a is None:
            return e.ref if col is None and row is None else None
        c1, r1, c2, r2 = a.c1, a.r1, a.c2, a.r2
        if col is not None:
            if c1 is None or c2 is None or col < 1 or c1 + col - 1 > c2:
                return None
            c1 = c2 = c1 + col - 1
        if row is not None:
            if r1 is None or r2 is None or row < 1 or r1 + row - 1 > r2:
                return None
            r1 = r2 = r1 + row - 1
        kind, rng = _range_text(c1, r1, c2, r2)
        if e.ref.kind not in (RefKind.cell, RefKind.range, RefKind.whole_column, RefKind.whole_row):
            kind = e.ref.kind
        return Ref(kind, e.ref.sheet, rng, e.ref.external_index, e.ref.sheets_3d, e.ref.name, e.ref.text)

    def _ref_of(self, args: tuple[Node, ...], i: int) -> Ref | None:
        if i >= len(args):
            return None
        e = self._single(args[i])
        return e.ref if e else None

    def _lookup(self, fname: str, node: Func) -> None:
        a = node.args
        slot = self.lookup_slot[id(node)]
        use: LookupUse | None = None
        if fname in ("VLOOKUP", "HLOOKUP") and len(a) >= 3:
            tbl = self._single(a[1])
            idx = _literal_int(a[2])
            if fname == "VLOOKUP":
                first = self._derive(tbl, col=1)
                result = self._derive(tbl, col=idx) if idx is not None else (tbl.ref if tbl else None)
            else:
                first = self._derive(tbl, row=1)
                result = self._derive(tbl, row=idx) if idx is not None else (tbl.ref if tbl else None)
            use = LookupUse(fname, self._ref_of(a, 0), first, result)
        elif fname == "XLOOKUP" and len(a) >= 3:
            use = LookupUse(fname, self._ref_of(a, 0), self._ref_of(a, 1), self._ref_of(a, 2))
        elif fname == "LOOKUP" and len(a) >= 2:
            result = self._ref_of(a, 2) if len(a) > 2 else self._ref_of(a, 1)
            use = LookupUse(fname, self._ref_of(a, 0), self._ref_of(a, 1), result)
        elif fname in ("MATCH", "XMATCH") and len(a) >= 2:
            use = LookupUse(fname, self._ref_of(a, 0), self._ref_of(a, 1), None)
        elif fname == "INDEX" and len(a) >= 2:
            for arg in a[1:3]:
                inner = _strip(arg)
                if isinstance(inner, Func) and normalize_function_name(inner.name) in ("MATCH", "XMATCH"):
                    ma = inner.args
                    use = LookupUse(
                        "INDEX/MATCH", self._ref_of(ma, 0), self._ref_of(ma, 1), self._ref_of(a, 0)
                    )
                    mslot = self.lookup_slot.get(id(inner))
                    if mslot is not None:
                        self.lookups[mslot] = None
                    break
        elif fname in ("SUMIFS", "AVERAGEIFS", "MAXIFS", "MINIFS", "COUNTIFS"):
            off = 0 if fname == "COUNTIFS" else 1
            crit: list[tuple[Ref, Ref | None]] = []
            for k in range(off, len(a) - 1, 2):
                cr = self._ref_of(a, k)
                if cr is not None:
                    crit.append((cr, self._ref_of(a, k + 1)))
            result = self._ref_of(a, 0) if off else None
            if crit or result:
                use = LookupUse(
                    fname, crit[0][1] if crit else None, crit[0][0] if crit else None, result, tuple(crit)
                )
        elif fname in ("SUMIF", "COUNTIF", "AVERAGEIF") and len(a) >= 2:
            rng = self._ref_of(a, 0)
            if rng is not None:
                result = None if fname == "COUNTIF" else (self._ref_of(a, 2) if len(a) > 2 else rng)
                use = LookupUse(fname, self._ref_of(a, 1), rng, result, ((rng, self._ref_of(a, 1)),))
        elif fname == "SUMPRODUCT":
            use = self._sumproduct(a)
        self.lookups[slot] = use

    def _sumproduct(self, args: tuple[Node, ...]) -> LookupUse | None:
        crit: list[tuple[Ref, Ref | None]] = []
        values: list[Ref] = []

        def multi(e: _Emit | None) -> bool:
            return e is not None and e.ref.kind not in (RefKind.cell,) and e.ref.range is not None

        def visit(n: Node) -> None:
            n = _strip(n)
            if isinstance(n, Unary) and n.op in "+-":
                visit(n.operand)
            elif isinstance(n, Binary) and n.op in ("*", "+", "-", "/"):
                visit(n.left)
                visit(n.right)
            elif isinstance(n, Binary) and n.op in ("=", "<>", "<", ">", "<=", ">="):
                le, re_ = self._single(n.left), self._single(n.right)
                if multi(le):
                    crit.append((le.ref, re_.ref if re_ and not multi(re_) else None))  # type: ignore[union-attr]
                elif multi(re_):
                    crit.append((re_.ref, le.ref if le else None))  # type: ignore[union-attr]
            else:
                e = self._single(n)
                if multi(e):
                    values.append(e.ref)  # type: ignore[union-attr]

        for arg in args:
            visit(arg)
        if not crit:
            return None
        return LookupUse("SUMPRODUCT", crit[0][1], crit[0][0], values[0] if values else None, tuple(crit))

    # -- result ------------------------------------------------------------------

    def result(self, ast: Node, r1c1: str) -> ParsedFormulaDetail:
        refs: list[Ref] = []
        details: list[RefDetail] = []
        seen: set[Ref] = set()
        for e in self.emits:
            if e.ref in seen:
                continue
            seen.add(e.ref)
            refs.append(e.ref)
            details.append(e.detail)
        functions = tuple(dict.fromkeys(self.functions))
        return ParsedFormulaDetail(
            refs=tuple(refs),
            functions=functions,
            dynamic=bool(self.dyn),
            volatile=self.volatile,
            r1c1=r1c1,
            error=None,
            ast=ast,
            details=tuple(details),
            dynamic_uses=tuple(self.dyn),
            lookups=tuple(u for u in self.lookups if u is not None),
            names_used=tuple(dict.fromkeys(self.names_used)),
            over_approximation=tuple(dict.fromkeys(self.over)),
            ref_errors=self.ref_errors,
        )


# ===========================================================================
# Public entry points
# ===========================================================================


def _failed(formula: Any, code: str, message: str) -> ParsedFormulaDetail:
    return ParsedFormulaDetail(
        refs=(),
        functions=(),
        dynamic=True,
        volatile=False,
        r1c1=formula if isinstance(formula, str) else "",
        error=message,
        error_code=code,
    )


def parse(formula: str, ctx: FormulaContext) -> ParsedFormulaDetail:
    """Parse ``formula`` in ``ctx`` and resolve everything it reads. Never raises."""
    try:
        if not isinstance(formula, str):
            return _failed(formula, "not_text", "not_text at 0: formula must be a string")
        origin = _parse_cell(ctx.cell)
        if origin is None:
            return _failed(formula, "bad_context_cell", f"bad_context_cell at 0: invalid cell {ctx.cell!r}")
        ast, toks = _parse_full(formula)
        orow, ocol = origin
        r1c1 = "=" + _rewrite_areas(formula, toks, lambda r: _fmt_area_r1c1(r.area, orow, ocol))
        an = _Analyzer(formula, ctx, origin)
        an.walk(ast, {})
        return an.result(ast, r1c1)
    except FormulaSyntaxError as e:
        return _failed(formula, e.code, str(e))
    except RecursionError:
        return _failed(formula, "too_deep", "too_deep at 0: formula nested too deeply")
    except Exception as e:  # never raise; the message keeps the cause visible
        return _failed(formula, "internal_error", f"internal_error at 0: {type(e).__name__}: {e}")


def lookup_signature(parsed: ParsedFormula) -> LookupUse | None:
    """The first (outermost, leftmost) lookup of a formula parsed by ``parse``.

    A plain ``ParsedFormula`` built elsewhere carries no tree; if its functions include a lookup
    function this raises ValueError rather than answer None wrongly.
    """
    if isinstance(parsed, ParsedFormulaDetail):
        return parsed.lookups[0] if parsed.lookups else None
    if not _LOOKUP_FUNCTIONS.intersection(parsed.functions):
        return None
    raise ValueError("lookup_signature needs a ParsedFormula produced by desk.model.formula.parse")


class ExcelFormulaParser:
    """``desk.interfaces.FormulaParser`` implementation."""

    def parse(self, formula: str, ctx: FormulaContext) -> ParsedFormula:
        return parse(formula, ctx)

    def lookup_signature(self, parsed: ParsedFormula) -> LookupUse | None:
        return lookup_signature(parsed)


# ===========================================================================
# Context builders
# ===========================================================================


def names_from_defined(defined: Iterable[Any]) -> dict[str, str]:
    """``FormulaContext.defined_names`` from ``desk.types.DefinedName`` items."""
    out: dict[str, str] = {}
    for d in defined:
        key = d.name.upper() if d.scope_sheet is None else f"{d.scope_sheet}!{d.name.upper()}"
        out[key] = d.refers_to
    return out


def context(
    sheet: str,
    cell: str,
    *,
    defined_names: Mapping[str, str] | None = None,
    tables: Iterable[TableObject] | Mapping[str, TableObject] | None = None,
    external_links: Mapping[int, str] | None = None,
    sheet_order: Sequence[str] = (),
) -> FormulaContext:
    """Convenience constructor for FormulaContext."""
    if tables is None:
        tmap: dict[str, TableObject] = {}
    elif isinstance(tables, Mapping):
        tmap = dict(tables)
    else:
        tmap = {t.name.upper(): t for t in tables}
    return FormulaContext(
        sheet=sheet,
        cell=cell,
        defined_names=dict(defined_names or {}),
        tables=tmap,
        external_links=dict(external_links or {}),
        sheet_order=tuple(sheet_order),
    )


def context_from_structure(structure: Any, sheet: str, cell: str) -> FormulaContext:
    """FormulaContext from an X1 ``WorkbookStructure``. Build once per workbook and use
    ``dataclasses.replace(ctx, sheet=..., cell=...)`` per formula so the name and table indexes are
    reused."""
    return context(
        sheet,
        cell,
        defined_names=names_from_defined(structure.defined_names),
        tables=structure.table_objects,
        external_links={x.index: x.target for x in structure.external_links},
        sheet_order=[s.name for s in structure.sheets],
    )
