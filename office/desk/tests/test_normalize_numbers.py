"""N1: numbers and digits. Synthetic cases only; nothing here measures accuracy on company files."""

from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from desk.normalize.chars import digit_set
from desk.normalize.numbers import (
    FORMAT_STYLES,
    check_rial_toman,
    format_amount,
    parse_amount,
    parse_units,
    to_ascii_digits,
)
from desk.types import Amount, DigitSet

D = Decimal

# ---------------------------------------------------------------------------
# Digits
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("۰۱۲۳۴۵۶۷۸۹", "0123456789"),
        ("٠١٢٣٤٥٦٧٨٩", "0123456789"),
        ("0123456789", "0123456789"),
        ("۱۴۰۳/۰۱/۱۵", "1403/01/15"),
        ("فاکتور ۱۲۳", "فاکتور 123"),
        ("رقم ٤٥٦", "رقم 456"),
        ("۱۲٣", "123"),
        ("", ""),
    ],
)
def test_to_ascii_digits(raw: str, expected: str) -> None:
    assert to_ascii_digits(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("123", DigitSet.ascii),
        ("۱۲۳", DigitSet.persian),
        ("١٢٣", DigitSet.arabic_indic),
        ("۱۲٣", DigitSet.mixed),
        ("1۲", DigitSet.mixed),
        ("abc", DigitSet.none),
    ],
)
def test_digit_set(raw: str, expected: DigitSet) -> None:
    assert digit_set(raw) == expected


# ---------------------------------------------------------------------------
# parse_amount: table
# ---------------------------------------------------------------------------

# (raw, field, locale, value or None, flags that must be present)
CASES: list[tuple[str, str | None, str | None, str | None, set[str]]] = [
    # plain and digit sets
    ("1250", None, None, "1250", set()),
    ("۱۲۵۰", None, None, "1250", {"persian_digits"}),
    ("١٢٥٠", None, None, "1250", {"arabic_digits"}),
    ("۱۲٥٠", None, None, "1250", {"persian_digits", "arabic_digits", "mixed_digit_sets"}),
    ("12۵0", None, None, "1250", {"mixed_digit_sets"}),
    # thousands separators
    ("1,234,567", None, None, "1234567", set()),
    ("۱٬۲۳۴٬۵۶۷", None, None, "1234567", {"persian_digits"}),
    ("١٬٢٣٤٬٥٦٧", None, None, "1234567", {"arabic_digits"}),
    ("۱،۲۳۴،۵۶۷", None, None, "1234567", set()),
    ("1 234 567", None, None, "1234567", {"space_grouping"}),
    ("1 234", None, None, "1234", {"space_grouping"}),
    ("1 234 567.25", None, None, "1234567.25", {"space_grouping"}),
    ("12,34,567", None, None, "1234567", {"indian_grouping"}),
    # decimal marks
    ("1,234.56", None, None, "1234.56", set()),
    ("۱٬۲۳۴٫۵۶", None, None, "1234.56", set()),
    ("١٢٣٤٫٥", None, None, "1234.5", set()),
    ("0.5", None, None, "0.5", set()),
    (".5", None, None, "0.5", set()),
    ("٫۵", None, None, "0.5", set()),
    ("12.", None, None, "12", set()),
    ("1.250", None, None, "1.250", set()),  # "." is a decimal mark, never a thousands separator
    # slash as Persian decimal mark
    ("۱۲/۵", None, None, "12.5", {"ambiguous_slash"}),
    ("12/5", None, "fa", "12.5", {"ambiguous_slash"}),
    ("12/5", None, "fa-IR", "12.5", {"ambiguous_slash"}),
    ("١٢/٥", None, None, "12.5", {"ambiguous_slash"}),
    ("12/5", None, "en", None, {"ambiguous_slash", "unparseable"}),
    ("12/5", None, None, None, {"ambiguous_slash", "unparseable"}),
    ("۱۴۰۳/۰۱/۱۵", None, "fa", None, {"looks_like_date", "unparseable"}),
    ("۱۲/۵.۳", None, "fa", None, {"multiple_decimal_marks"}),
    # refused separator patterns
    ("1.234.567", None, None, None, {"multiple_decimal_marks", "unparseable"}),
    ("1.234,56", None, None, None, {"separator_order", "unparseable"}),
    ("1,2345", None, None, None, {"irregular_grouping", "unparseable"}),
    ("12,5", None, "fa", None, {"irregular_grouping"}),
    ("۱۲,۵", None, None, None, {"irregular_grouping"}),
    ("1,,234", None, None, None, {"irregular_grouping"}),
    (",123", None, None, None, {"irregular_grouping"}),
    ("1,234٬567", None, None, None, {"mixed_separators"}),
    ("1 234,567", None, None, None, {"mixed_separators"}),
    ("12 34", None, None, None, {"irregular_grouping"}),
    # negatives
    ("-1250", None, None, "-1250", set()),
    ("−1250", None, None, "-1250", set()),
    ("(1,250)", None, None, "-1250", {"negative_parentheses"}),
    ("(۱٬۲۵۰)", None, None, "-1250", {"negative_parentheses"}),
    (")۱٬۲۵۰(", None, None, "-1250", {"negative_parentheses", "mirrored_parentheses"}),
    ("۱٬۲۵۰-", None, None, "-1250", {"trailing_minus"}),
    ("١٬٢٥٠-", None, None, "-1250", {"trailing_minus"}),
    ("1250-", None, None, "-1250", {"trailing_minus"}),
    ("+1250", None, None, "1250", set()),
    ("(-1250)", None, None, None, {"conflicting_signs"}),
    ("-1250-", None, None, None, {"conflicting_signs"}),
    ("(1250)-", None, None, None, {"conflicting_signs"}),
    ("12-50", None, None, None, {"unparseable"}),
    ("(0)", None, None, "0", {"negative_parentheses"}),
    # bidi and invisible characters
    ("‏۱٬۲۵۰‏", None, None, "1250", {"bidi_stripped"}),
    ("‫-1250‬", None, None, "-1250", {"bidi_stripped"}),
    ("⁧۱۲۵۰-⁩", None, None, "-1250", {"bidi_stripped", "trailing_minus"}),
    ("؜١٢٥٠", None, None, "1250", {"bidi_stripped"}),
    ("12‌50", None, None, "1250", {"invisible_stripped"}),
    ("﻿1250", None, None, "1250", {"invisible_stripped"}),
    # currencies in the cell
    ("۱٬۲۵۰ ریال", None, None, "1250", set()),
    ("۱۲۵۰ریال", None, None, "1250", set()),
    ("1,250 IRR", None, None, "1250", set()),
    ("۱٬۲۵۰ تومان", None, None, "12500", {"toman_converted"}),
    ("۱۲۵ تومن", None, None, "1250", {"toman_converted"}),
    ("125 Toman", None, None, "1250", {"toman_converted"}),
    ("AED 1,250.00", None, None, "1250.00", set()),
    ("1,250 درهم", None, None, "1250", set()),
    ("١٬٢٥٠ د.إ", None, None, "1250", set()),
    ("Dhs 500", None, None, "500", set()),
    ("$1,250", None, None, "1250", set()),
    ("US$ 99.95", None, None, "99.95", set()),
    ("۵۰۰ دلار", None, None, "500", set()),
    ("٥٠٠ دولار", None, None, "500", set()),
    ("€ 12", None, None, "12", set()),
    ("100 ريال سعودي", None, None, "100", set()),
    ("100 ريال عماني", None, None, "100", set()),
    ("100 ريال", None, None, "100", {"ambiguous_currency"}),
    ("﷼ 100", None, None, "100", {"ambiguous_currency"}),
    ("100 ريال", None, "fa", "100", {"currency_from_locale"}),
    ("12%", None, None, "12", set()),
    ("۱۲٪", None, None, "12", set()),
    # header units and multipliers (field)
    ("1,250", "Amount (AED)", None, "1250", set()),
    ("۱٬۲۵۰", "مبلغ (ریال)", None, "1250", set()),
    ("۱٬۲۵۰", "مبلغ (تومان)", None, "12500", {"toman_converted"}),
    ("۱٬۲۵۰", "مبلغ (میلیون ریال)", None, "1250000000", {"multiplier_applied"}),
    ("۱٬۲۵۰", "ارقام به میلیون ریال", None, "1250000000", {"multiplier_applied"}),
    ("۱٬۲۵۰", "مبلغ (هزار تومان)", None, "12500000", {"multiplier_applied", "toman_converted"}),
    ("۱۲", "مبلغ (هزار میلیارد ریال)", None, "12000000000000", {"compound_multiplier"}),
    ("1,250", "Amount (AED '000)", None, "1250000", {"multiplier_applied"}),
    ("1,250", "Revenue (in thousands of AED)", None, "1250000", {"multiplier_applied"}),
    ("1,250", "Revenue AED (000)", None, "1250000", {"multiplier_applied"}),
    ("1,250", "USD in millions", None, "1250000000", {"multiplier_applied"}),
    ("1,250", "Amount in thousands ('000)", None, "1250000", {"multiplier_applied"}),
    ("١٬٢٥٠", "المبلغ (بالآلاف درهم)", None, "1250000", {"multiplier_applied"}),
    ("١٬٢٥٠", "المبلغ بالمليون درهم", None, "1250000000", {"multiplier_applied"}),
    ("1.5", "AED mn", None, "1500000.0", {"multiplier_applied"}),
    ("2", "AED bn", None, "2000000000", {"multiplier_applied"}),
    ("1,250", "Sr. No", None, "1250", set()),
    # multipliers in the cell
    ("۵ میلیون تومان", None, None, "50000000", {"multiplier_applied", "toman_converted"}),
    ("2.5M AED", None, None, "2500000.0", {"multiplier_applied"}),
    ("5k", None, None, "5000", {"multiplier_applied"}),
    ("٣ مليون درهم", None, None, "3000000", {"multiplier_applied"}),
    ("12 lakh", None, None, "1200000", {"multiplier_applied"}),
    # conflicts: the 10x trap and double multipliers
    ("۱٬۲۵۰ ریال", "مبلغ (تومان)", None, None, {"unit_conflict"}),
    ("1,250 AED", "Amount (USD)", None, None, {"unit_conflict"}),
    ("5 million", "Amount in thousands", None, None, {"multiplier_conflict"}),
    ("1,250 AED USD", None, None, None, {"unit_conflict"}),
    ("1,250 درهم", "Amount (AED)", None, "1250", set()),
    # placeholders and junk
    ("", None, None, None, {"empty"}),
    ("   ", None, None, None, {"empty"}),
    ("-", None, None, None, {"dash_placeholder"}),
    ("—", None, None, None, {"dash_placeholder"}),
    ("ندارد", None, None, None, {"unparseable"}),
    ("N/A", None, None, None, {"unparseable"}),
    ("دو هزار", None, None, None, {"unparseable"}),
    ("12abc", None, None, None, {"unparseable"}),
    ("ریال", None, None, None, {"unparseable"}),
    # leading zeros (might be an identifier) and scientific notation
    ("007", None, None, "7", {"leading_zeros"}),
    ("1.2E+06", None, None, "1200000", {"scientific_notation"}),
]


@pytest.mark.parametrize(("raw", "field", "locale", "value", "flags"), CASES)
def test_parse_amount_table(
    raw: str, field: str | None, locale: str | None, value: str | None, flags: set[str]
) -> None:
    a = parse_amount(raw, field, locale)
    assert a.raw == raw
    if value is None:
        assert a.value is None, a
    else:
        assert a.value == D(value), a
        assert "unparseable" not in a.flags
    assert flags <= set(a.flags), a.flags
    # every result is a valid wire object
    Amount.model_validate_json(a.model_dump_json())


@pytest.mark.parametrize(
    ("raw", "field", "currency", "unit", "multiplier"),
    [
        ("۱٬۲۵۰ تومان", None, "IRR", "toman", "1"),
        ("۱٬۲۵۰", "مبلغ (میلیون ریال)", "IRR", "rial", "1000000"),
        ("1,250", "Amount (AED '000)", "AED", "dirham", "1000"),
        ("100 ريال", None, None, "riyal", "1"),
        ("100 ريال سعودي", None, "SAR", "riyal", "1"),
        ("12%", None, None, "percent", "1"),
        ("1250", None, None, None, "1"),
        ("1,000 KWD", None, "KWD", "kwd", "1"),
    ],
)
def test_parse_amount_units(raw: str, field: str | None, currency, unit, multiplier: str) -> None:
    a = parse_amount(raw, field)
    assert (a.currency, a.unit, a.multiplier) == (currency, unit, D(multiplier))


def test_currency_is_never_assumed() -> None:
    a = parse_amount("۱٬۲۵۰")
    assert a.currency is None and a.unit is None


@pytest.mark.parametrize(
    "raw",
    [None, True, False, 1.5, float("nan"), float("inf"), 3, D("2.50"), "x" * 10_000, "(" * 50, "۱" * 200],
)
def test_never_raises(raw) -> None:
    a = parse_amount(raw)
    assert isinstance(a, Amount)
    assert isinstance(a.raw, str)


def test_non_string_inputs() -> None:
    assert parse_amount(3).value == 3
    assert parse_amount(D("2.50")).value == D("2.50")
    f = parse_amount(1.1)
    assert f.value == D("1.1") and "from_float" in f.flags
    assert parse_amount(None).flags == ["empty"]
    assert parse_amount(float("nan")).value is None


def test_too_many_digits_is_refused_not_rounded() -> None:
    a = parse_amount("1" * 120)
    assert a.value is None and "too_many_digits" in a.flags


def test_negative_zero_serialises() -> None:
    a = parse_amount("(0.00)")
    assert a.model_dump(mode="json")["value"] == "0.00"


# ---------------------------------------------------------------------------
# Header parsing on its own
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "currency", "multiplier", "flags"),
    [
        ("مبلغ به هزار ریال", "IRR", 1000, set()),
        ("مبلغ (ريال)", None, 1, {"ambiguous_currency"}),
        ("Amount (AED/USD)", None, 1, {"unit_conflict"}),
        ("المبلغ (ألف درهم إماراتي)", "AED", 1000, set()),
        ("Amount (in millions of Rials)", "IRR", 1_000_000, set()),
        ("Qty", None, 1, set()),
        ("‏مبلغ‌(میلیارد‌ریال)", "IRR", 1_000_000_000, set()),
    ],
)
def test_parse_units_header(header: str, currency, multiplier: int, flags: set[str]) -> None:
    u = parse_units(header)
    assert u.currency == currency
    assert u.multiplier == multiplier
    assert flags <= set(u.flags)


# ---------------------------------------------------------------------------
# 10x Rial/Toman cross-check
# ---------------------------------------------------------------------------


def test_check_rial_toman() -> None:
    rial = parse_amount("۱۲٬۵۰۰٬۰۰۰ ریال")
    same_in_toman = parse_amount("۱٬۲۵۰٬۰۰۰ تومان")
    misread = parse_amount("۱٬۲۵۰٬۰۰۰")  # unit lost: off by exactly 10
    assert rial.value == same_in_toman.value
    assert check_rial_toman(rial, same_in_toman) == []
    assert check_rial_toman(rial, misread) == ["rial_toman_suspect"]
    assert check_rial_toman(parse_amount("100 AED"), parse_amount("1000 AED")) == []
    assert check_rial_toman(parse_amount("0"), parse_amount("0")) == []


# ---------------------------------------------------------------------------
# Round trips: parse(format(x)) == x for each style
# ---------------------------------------------------------------------------

amounts = st.builds(
    lambda i, f, places: D(i) + (D(f) / (D(10) ** places) if places else D(0)),
    st.integers(min_value=-(10**15), max_value=10**15),
    st.integers(min_value=0, max_value=999),
    st.sampled_from([0, 1, 2, 3]),
)


@pytest.mark.parametrize("style", FORMAT_STYLES)
@settings(max_examples=150, deadline=None)
@given(x=amounts)
def test_round_trip(style: str, x: Decimal) -> None:
    text = format_amount(x, style)
    a = parse_amount(text)
    assert a.value == x, (text, a)
    if style == "persian_slash" and x != x.to_integral_value():
        assert "ambiguous_slash" in a.flags


@pytest.mark.parametrize(
    ("x", "style", "text"),
    [
        (D("-1234.5"), "ascii", "-1,234.5"),
        (D("-1234.5"), "persian", "-۱٬۲۳۴٫۵"),
        (D("-1234.5"), "arabic", "-١٬٢٣٤٫٥"),
        (D("1234.5"), "persian_arabic_comma", "۱،۲۳۴٫۵"),
        (D("1234.5"), "persian_slash", "۱۲۳۴/۵"),
        (D("-1234"), "parentheses", "(1,234)"),
        (D("-1234"), "trailing_minus", "۱٬۲۳۴-"),
        (D("1234567.5"), "indian", "12,34,567.5"),
        (D("100"), "indian", "100"),
    ],
)
def test_format_amount_examples(x: Decimal, style: str, text: str) -> None:
    assert format_amount(x, style) == text


def test_format_amount_rejects_unknown_style() -> None:
    with pytest.raises(ValueError):
        format_amount(D(1), "roman")
