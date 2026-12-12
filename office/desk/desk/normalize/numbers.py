"""N1: numbers, digits, currencies and header multipliers in Persian, Arabic and English.

``parse_amount`` never raises and never guesses: anything it cannot decide gives ``value=None`` with
flags saying why, and every rewrite it does make (Toman to Rial, a multiplier, a slash read as a decimal
mark, a trailing minus) is recorded as a flag. ``raw`` is always the text exactly as received.

Rules (DESIGN.md section 6):

* Digits: Persian (U+06F0-06F9) and Arabic-Indic (U+0660-0669) map to ASCII. A number mixing digit
  sets is still parsed (the mapping is exact) and flagged ``mixed_digit_sets``.
* Separators: ``٬`` ``,`` ``،`` and spaces are thousands separators; ``٫`` ``.`` are decimal marks.
  Groups must be regular (3-3-3, or Indian 2-2-3, flagged); otherwise ``irregular_grouping``.
  ``1.234,56`` and ``1.234.567`` are refused (``separator_order`` / ``multiple_decimal_marks``).
* ``/`` is a decimal mark in Persian amounts: accepted when the locale is fa/ar or the digits are
  Persian/Arabic, always flagged ``ambiguous_slash``; refused otherwise. Two slashes look like a date.
* Negatives: leading minus, trailing minus (RTL), parentheses (also mirrored ``)123(``). Two different
  negative markers are refused (``conflicting_signs``).
* Units: the currency is never assumed. Toman becomes Rial x10 (``toman_converted``). ``ريال`` written
  with an Arabic yeh, the ``﷼`` sign and the bare English "riyal" are ambiguous between Iranian rial and
  the Gulf riyals unless qualified (``ambiguous_currency``); a Persian locale resolves them to IRR
  (``currency_from_locale``). A unit in the cell that differs from the unit in the header is refused
  (``unit_conflict``) - this is the 10x Rial/Toman trap.
* Multipliers: from the header (``field``) or the cell, in three languages ("in thousands", ``'000``,
  "میلیون ریال", "بالآلاف", "5 mn"). Applied and recorded in ``Amount.multiplier`` plus
  ``multiplier_applied``. Header and cell both carrying one is refused (``multiplier_conflict``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, Inexact, InvalidOperation, localcontext
from typing import Any

from desk.normalize.chars import (
    ARABIC_DIGITS,
    ASCII_DIGITS,
    DIGIT_MAP,
    PERSIAN_DIGITS,
    SPACES,
    digit_flags,
    strip_controls,
)
from desk.types import Amount

__all__ = [
    "UnitInfo",
    "check_rial_toman",
    "format_amount",
    "parse_amount",
    "parse_units",
    "to_ascii_digits",
]


def to_ascii_digits(raw: str) -> str:
    """Map Persian and Arabic-Indic digits to ASCII; every other character is kept."""
    return raw.translate(DIGIT_MAP)


# ---------------------------------------------------------------------------
# Units and multipliers
# ---------------------------------------------------------------------------

# "not preceded / followed by a letter" (digits may touch: "۱۰۰۰ریال").
_LB = r"(?<![^\W\d_])"
_RB = r"(?![^\W\d_])"

_YEH = "[يیى]"


@dataclass(frozen=True)
class _CurrencyToken:
    pattern: str
    currency: str | None
    unit: str
    flags: tuple[str, ...] = ()


# Order matters: qualified forms before bare ones (each match is removed before the next pattern runs).
_CURRENCY_TOKENS: tuple[_CurrencyToken, ...] = (
    _CurrencyToken(r"تومان|تومن|tomans?|TMN", "IRR", "toman"),
    _CurrencyToken(rf"(?:ريال|ریال|rials?|riyals?)\s*(?:ا{_YEH}ران{_YEH}?|iranian)", "IRR", "rial"),
    _CurrencyToken(rf"(?:ريال|ریال|riyals?)\s*(?:سعود{_YEH}|saudi)|saudi\s+riyals?|SAR", "SAR", "riyal"),
    _CurrencyToken(rf"(?:ريال|ریال|rials?)\s*(?:عمان{_YEH}|omani)|omani\s+rials?|OMR", "OMR", "rial"),
    _CurrencyToken(rf"(?:ريال|ریال|riyals?)\s*(?:قطر{_YEH}|qatari)|qatari\s+riyals?|QAR", "QAR", "riyal"),
    _CurrencyToken(r"iranian\s+rials?|IRR|ریال|rials?", "IRR", "rial"),
    # Arabic-yeh spelling, the rial sign and English "riyal" are shared by IRR, SAR, QAR, OMR, YER.
    _CurrencyToken(r"ريال|﷼|riyals?", None, "riyal", ("ambiguous_currency",)),
    _CurrencyToken(
        r"د\.\s?إ\.?|درهم(?:\s*(?:اماراتی|إماراتي|اماراتي))?|AED|dhs?\.?|dirhams?",
        "AED",
        "dirham",
    ),
    _CurrencyToken(r"US\$|USD|\$|دلار(?:\s*آمریکا)?|دولار(?:\s*أمريكي)?|dollars?", "USD", "dollar"),
    _CurrencyToken(r"EUR|€|یورو|يورو|euros?", "EUR", "euro"),
    _CurrencyToken(r"GBP|£|pounds?\s+sterling", "GBP", "pound"),
    _CurrencyToken(r"KWD|BHD|CNY|INR|TRY|JPY|CHF|CAD|AUD|RUB|PKR|EGP|YER", None, "iso"),
    _CurrencyToken(r"%|٪|﹪|percent|درصد|بالمئة|بالمائة", None, "percent"),
)

_CURRENCY_RES = tuple(
    (re.compile(_LB + "(?:" + t.pattern + ")" + _RB, re.IGNORECASE), t) for t in _CURRENCY_TOKENS
)

# Header-only multiplier spellings ("(000)" in a cell would be a negative zero).
_HEADER_MULTIPLIERS: tuple[tuple[str, Decimal], ...] = (
    (r"\(\s*000\s*\)|'\s?000|’\s?000|\b000s\b", Decimal(1000)),
    (r"\(\s*000\s*,?\s*000\s*\)|'\s?000\s?,?\s?000\b", Decimal(1000000)),
)
_WORD_MULTIPLIERS: tuple[tuple[str, Decimal], ...] = (
    (r"thousands?|هزار|ألف|الف|آلاف|الاف|بالآلاف|بالالاف|بالألف", Decimal(1000)),
    (r"lakhs?|lacs?", Decimal(100000)),
    (r"millions?|mn|mio|میلیون|ملیون|مليون|ملايين|بالملايين|بالمليون", Decimal(1000000)),
    (r"crores?", Decimal(10000000)),
    (r"billions?|bn|میلیارد|ملیارد|مليار|مليارات|بليون", Decimal(1000000000)),
)
# Suffix letters glued to a number in a cell: 5k, 2.5M.
_SUFFIX_MULTIPLIERS = {"k": Decimal(1000), "K": Decimal(1000), "M": Decimal(1000000)}

_WORD_MULT_RES = tuple(
    (re.compile(_LB + "(?:" + p + ")" + _RB, re.IGNORECASE), v) for p, v in _WORD_MULTIPLIERS
)
_HEADER_MULT_RES = tuple((re.compile(p), v) for p, v in reversed(_HEADER_MULTIPLIERS))


@dataclass(frozen=True)
class UnitInfo:
    """Currency, unit and multiplier found in a header or a cell, and the text left over."""

    currency: str | None = None
    unit: str | None = None
    multiplier: Decimal = Decimal(1)
    flags: tuple[str, ...] = ()
    rest: str = ""
    units_found: tuple[tuple[str | None, str], ...] = field(default=())
    multipliers_found: tuple[Decimal, ...] = field(default=())


def parse_units(text: str, *, header: bool = True, locale_hint: str | None = None) -> UnitInfo:
    """Find currency/unit and multiplier tokens in a header (or, with header=False, in a cell).

    Several distinct multipliers multiply ("هزار میلیارد ریال" is 10^12 Rial, flagged
    compound_multiplier); a repeated one counts once ("in thousands ('000)").
    """
    text, _ = strip_controls(_JOINERS_NEAR_LETTERS.sub(" ", text))
    flags: list[str] = []
    units: list[tuple[str | None, str]] = []
    unit_flags: list[str] = []
    rest = text
    for rx, tok in _CURRENCY_RES:
        if rx.search(rest):
            if tok.unit == "iso":
                for m in rx.finditer(rest):
                    units.append((m.group(0).upper(), m.group(0).lower()))
            else:
                units.append((tok.currency, tok.unit))
                unit_flags.extend(tok.flags)
            rest = rx.sub(" ", rest)
    mults: list[Decimal] = []
    if header:
        for rx, v in _HEADER_MULT_RES:
            if rx.search(rest):
                mults.append(v)
                rest = rx.sub(" ", rest)
    for rx, v in _WORD_MULT_RES:
        if rx.search(rest):
            mults.append(v)
            rest = rx.sub(" ", rest)

    distinct_units = list(dict.fromkeys(units))
    currency: str | None = None
    unit: str | None = None
    if len(distinct_units) == 1:
        currency, unit = distinct_units[0]
        flags.extend(unit_flags)
        if currency is None and unit == "riyal" and _lang(locale_hint) == "fa":
            currency = "IRR"
            unit = "rial"
            flags = [f for f in flags if f != "ambiguous_currency"]
            flags.append("currency_from_locale")
    elif len(distinct_units) > 1:
        flags.append("unit_conflict")

    distinct_mults = list(dict.fromkeys(mults))
    multiplier = Decimal(1)
    for v in distinct_mults:
        multiplier *= v
    if len(distinct_mults) > 1:
        flags.append("compound_multiplier")
    return UnitInfo(
        currency=currency,
        unit=unit,
        multiplier=multiplier,
        flags=tuple(flags),
        rest=rest,
        units_found=tuple(distinct_units),
        multipliers_found=tuple(distinct_mults),
    )


# A half-space next to a letter separates words ("میلیارد\u200cریال"); between digits it is noise.
_JOINERS_NEAR_LETTERS = re.compile(r"(?<=[^\W\d_])[\u200c\u200d]|[\u200c\u200d](?=[^\W\d_])")


def _lang(locale_hint: str | None) -> str | None:
    if not locale_hint:
        return None
    return locale_hint.replace("_", "-").split("-")[0].lower()


# ---------------------------------------------------------------------------
# The number itself
# ---------------------------------------------------------------------------

_MINUS = "-−‐‑–﹣－"  # hyphen-minus, minus sign, hyphen, non-breaking hyphen, en dash, small/full-width
_THOUSANDS = {",", "٬", "،"}
_DECIMAL = {".", "٫"}
_SCI = re.compile(r"^(\d+(?:\.\d+)?)[eE]([+-]?\d{1,3})$")


class _Refuse(Exception):
    def __init__(self, *flags: str) -> None:
        self.flags = flags


def _split_sign(s: str) -> tuple[str, int, list[str]]:
    flags: list[str] = []
    markers = 0
    sign = 1
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
        sign, markers = -1, markers + 1
        flags.append("negative_parentheses")
    elif s.startswith(")") and s.endswith("("):
        s = s[1:-1].strip()
        sign, markers = -1, markers + 1
        flags += ["negative_parentheses", "mirrored_parentheses"]
    if s[:1] in _MINUS:
        s = s[1:].strip()
        sign, markers = -1, markers + 1
    elif s[:1] == "+":
        s = s[1:].strip()
        if markers:
            raise _Refuse("conflicting_signs")
    if s[-1:] in _MINUS:
        s = s[:-1].strip()
        sign, markers = -1, markers + 1
        flags.append("trailing_minus")
    if markers > 1:
        raise _Refuse("conflicting_signs")
    if "(" in s or ")" in s or any(ch in _MINUS or ch == "+" for ch in s):
        raise _Refuse("conflicting_signs" if markers else "unparseable")
    return s, sign, flags


def _check_groups(groups: list[str]) -> list[str]:
    if any(not g.isdigit() for g in groups):
        raise _Refuse("irregular_grouping")
    if 1 <= len(groups[0]) <= 3 and all(len(g) == 3 for g in groups[1:]):
        return []
    indian = len(groups) >= 3 and 1 <= len(groups[0]) <= 2 and len(groups[-1]) == 3
    if indian and all(len(g) == 2 for g in groups[1:-1]):
        return ["indian_grouping"]
    raise _Refuse("irregular_grouping")


def _parse_core(s: str, slash_ok: bool) -> tuple[Decimal, list[str]]:
    """s: ASCII digits plus separators, no sign. Returns the unsigned value and flags."""
    flags: list[str] = []
    m = _SCI.match(s)
    if m:
        return Decimal(m.group(1)) * (Decimal(10) ** int(m.group(2))), ["scientific_notation"]
    allowed = set(ASCII_DIGITS) | _THOUSANDS | _DECIMAL | SPACES | {"/"}
    if not s or any(ch not in allowed for ch in s) or not any(ch.isdigit() for ch in s):
        raise _Refuse("unparseable")
    n_slash = s.count("/")
    decimals = [i for i, ch in enumerate(s) if ch in _DECIMAL]
    if n_slash:
        if n_slash > 1:
            raise _Refuse("looks_like_date")
        if decimals:
            raise _Refuse("multiple_decimal_marks")
        flags.append("ambiguous_slash")
        if not slash_ok:
            raise _Refuse("ambiguous_slash")
        decimals = [s.index("/")]
    if len(decimals) > 1:
        raise _Refuse("multiple_decimal_marks")
    if decimals:
        int_part, frac = s[: decimals[0]], s[decimals[0] + 1 :]
        if frac and not frac.isdigit():
            raise _Refuse("separator_order")
        if not int_part and not frac:
            raise _Refuse("unparseable")
    else:
        int_part, frac = s, ""
    seps = {ch for ch in int_part if not ch.isdigit()}
    if seps:
        if len(seps) > 1:
            raise _Refuse("mixed_separators")
        sep = seps.pop()
        flags += _check_groups(int_part.split(sep))
        if sep in SPACES:
            flags.append("space_grouping")
        int_digits = int_part.replace(sep, "")
    else:
        int_digits = int_part
    if len(int_digits) > 1 and int_digits.startswith("0"):
        flags.append("leading_zeros")
    text = (int_digits or "0") + ("." + frac if frac else "")
    return Decimal(text), flags


_NUMBER_CHARS = set(ASCII_DIGITS + PERSIAN_DIGITS + ARABIC_DIGITS)


def parse_amount(
    raw: Any,
    field: str | None = None,
    locale_hint: str | None = None,
) -> Amount:
    """Parse an amount. ``field`` is the column header or field label (it may carry the unit and a
    multiplier, e.g. "مبلغ (میلیون ریال)"); ``locale_hint`` is fa, ar or en (region suffix allowed).

    Never raises: on failure ``value`` is None and ``flags`` say why. ``unit`` is canonical
    (rial, toman, riyal, dirham, dollar, euro, pound, percent, or an ISO code in lower case).
    Percentages keep the number as written (12% gives 12, unit percent).
    """
    raw_text = raw if isinstance(raw, str) else _raw_to_text(raw)
    try:
        return _parse_amount(raw, raw_text, field, locale_hint)
    except Exception:  # pragma: no cover - last-resort guard, the contract says never raise
        return Amount(raw=raw_text, value=None, flags=["unparseable", "internal_error"])


def _raw_to_text(raw: Any) -> str:
    if raw is None:
        return ""
    if isinstance(raw, float):
        return repr(raw)
    return str(raw)


def _parse_amount(raw: Any, raw_text: str, field: str | None, locale_hint: str | None) -> Amount:
    flags: list[str] = []
    if isinstance(raw, bool) or raw is None:
        return Amount(raw=raw_text, flags=["empty" if raw is None else "unparseable"])
    if isinstance(raw, float):
        flags.append("from_float")
        if raw != raw or raw in (float("inf"), float("-inf")):
            return Amount(raw=raw_text, flags=[*flags, "unparseable"])

    text, ctl = strip_controls(_JOINERS_NEAR_LETTERS.sub(" ", raw_text))
    if text != raw_text and "invisible_stripped" not in ctl and _JOINERS_NEAR_LETTERS.search(raw_text):
        ctl.append("invisible_stripped")
    flags += ctl
    flags += digit_flags(text)
    non_ascii_digits = any(ch in PERSIAN_DIGITS or ch in ARABIC_DIGITS for ch in text)

    head = parse_units(field, header=True, locale_hint=locale_hint) if field else UnitInfo()
    cell = parse_units(text, header=False, locale_hint=locale_hint)
    body = cell.rest

    # Suffix multipliers glued to the number (5k, 2.5M).
    suffix = re.search(r"(?<=[0-9۰-۹٠-٩])\s?([kKM])\s*$", body.strip())
    cell_mults = list(cell.multipliers_found)
    if suffix:
        cell_mults.append(_SUFFIX_MULTIPLIERS[suffix.group(1)])
        body = body.strip()[: suffix.start(1)]

    def done(value: Decimal | None, extra: list[str], currency=None, unit=None, mult=Decimal(1)) -> Amount:
        return Amount(
            raw=raw_text,
            value=value,
            currency=currency,
            unit=unit,
            multiplier=mult,
            flags=list(dict.fromkeys(flags + extra)),
        )

    for f in (*head.flags, *cell.flags):
        if f not in ("unit_conflict",):
            flags.append(f)

    # Unit: cell and header must agree; never assume one.
    unit_pairs = list(dict.fromkeys(head.units_found + cell.units_found))
    if "unit_conflict" in head.flags or "unit_conflict" in cell.flags or len(unit_pairs) > 1:
        return done(None, ["unit_conflict"])
    currency, unit = (cell.currency, cell.unit) if cell.units_found else (head.currency, head.unit)

    # Multiplier: header or cell, not both.
    cell_mult = Decimal(1)
    for v in dict.fromkeys(cell_mults):
        cell_mult *= v
    if head.multiplier != 1 and cell_mult != 1:
        return done(None, ["multiplier_conflict"], currency, unit)
    multiplier = head.multiplier if head.multiplier != 1 else cell_mult

    body = body.strip("".join(SPACES))
    if not body:
        return done(None, ["empty"] if not text.strip() else ["unparseable"], currency, unit)
    if body in set(_MINUS) | {"—", "―"}:
        return done(None, ["dash_placeholder"], currency, unit)
    if any(ch.isalpha() for ch in body) and not _SCI.match(body.strip()):
        return done(None, ["unparseable"], currency, unit)

    try:
        ascii_body = to_ascii_digits(body)
        sci = re.fullmatch(r"([-+]?)(\d+(?:\.\d+)?[eE][+-]?\d{1,3})", ascii_body)
        if sci:
            core, sign, sign_flags = sci.group(2), (-1 if sci.group(1) == "-" else 1), []
        else:
            core, sign, sign_flags = _split_sign(ascii_body)
        lang = _lang(locale_hint)
        slash_ok = lang in ("fa", "ar") or non_ascii_digits
        value, core_flags = _parse_core(core, slash_ok)
    except _Refuse as r:
        extra = list(r.flags)
        if "unparseable" not in extra:
            extra.append("unparseable")
        return done(None, extra, currency, unit, multiplier)

    with localcontext() as ctx:
        ctx.prec = 80
        ctx.traps[Inexact] = True
        try:
            value = value * sign * multiplier
            if unit == "toman":
                value = value * 10
                core_flags.append("toman_converted")
        except (Inexact, InvalidOperation):
            return done(None, ["unparseable", "too_many_digits"], currency, unit, multiplier)
    if value == 0:
        value = abs(value)  # no negative zero: "(0)" is 0
    if multiplier != 1:
        core_flags.append("multiplier_applied")
    return done(value, sign_flags + core_flags, currency, unit, multiplier)


# ---------------------------------------------------------------------------
# Formatting (the inverse, for helper columns and round-trip tests)
# ---------------------------------------------------------------------------

FORMAT_STYLES = (
    "ascii",
    "persian",
    "arabic",
    "persian_arabic_comma",
    "persian_slash",
    "parentheses",
    "trailing_minus",
    "space",
    "indian",
    "plain",
)


def format_amount(value: Decimal, style: str = "ascii") -> str:
    """Write a number the way people write it in one of FORMAT_STYLES.

    ascii: -1,234.5; persian: -۱٬۲۳۴٫۵; arabic: -١٬٢٣٤٫٥; persian_arabic_comma: ۱،۲۳۴٫۵;
    persian_slash: ۱۲۳۴/۵ (no grouping); parentheses: (1,234.5); trailing_minus: ۱٬۲۳۴٫۵-;
    space: 1 234.5 (narrow no-break space); indian: 12,34,567.5; plain: 1234.5.
    """
    if style not in FORMAT_STYLES:
        raise ValueError(f"unknown style {style!r}")
    neg = value < 0
    text = format(abs(value), "f")
    int_part, _, frac = text.partition(".")

    def group3(s: str, sep: str) -> str:
        out = []
        while len(s) > 3:
            out.insert(0, s[-3:])
            s = s[:-3]
        out.insert(0, s)
        return sep.join(out)

    def group_indian(s: str) -> str:
        if len(s) <= 3:
            return s
        head, tail = s[:-3], s[-3:]
        out = []
        while len(head) > 2:
            out.insert(0, head[-2:])
            head = head[:-2]
        out.insert(0, head)
        return ",".join([*out, tail])

    fa = str.maketrans(ASCII_DIGITS, PERSIAN_DIGITS)
    ar = str.maketrans(ASCII_DIGITS, ARABIC_DIGITS)
    if style in ("ascii", "parentheses"):
        body = group3(int_part, ",") + ("." + frac if frac else "")
    elif style == "plain":
        body = int_part + ("." + frac if frac else "")
    elif style == "space":
        body = group3(int_part, " ") + ("." + frac if frac else "")
    elif style == "indian":
        body = group_indian(int_part) + ("." + frac if frac else "")
    elif style == "persian" or style == "trailing_minus":
        body = (group3(int_part, "٬") + ("٫" + frac if frac else "")).translate(fa)
    elif style == "arabic":
        body = (group3(int_part, "٬") + ("٫" + frac if frac else "")).translate(ar)
    elif style == "persian_arabic_comma":
        body = (group3(int_part, "،") + ("٫" + frac if frac else "")).translate(fa)
    else:  # persian_slash
        body = (int_part + ("/" + frac if frac else "")).translate(fa)
    if not neg:
        return body
    if style == "parentheses":
        return f"({body})"
    if style == "trailing_minus":
        return f"{body}-"
    return f"-{body}"


# ---------------------------------------------------------------------------
# Cross-checks
# ---------------------------------------------------------------------------


def check_rial_toman(a: Amount, b: Amount) -> list[str]:
    """Flag the 10x Rial/Toman trap between two amounts that should be equal.

    Returns ["rial_toman_suspect"] when both values are known, non-zero, exactly a factor of 10 apart
    and neither is in a currency other than IRR. Empty list otherwise.
    """
    if a.value is None or b.value is None or a.value == 0 or b.value == 0:
        return []
    if any(c not in (None, "IRR") for c in (a.currency, b.currency)):
        return []
    if a.value == b.value * 10 or b.value == a.value * 10:
        return ["rial_toman_suspect"]
    return []
