"""N2: dates and calendars. Synthetic cases only; nothing here measures accuracy on company files.

The pinned tables were generated with jdatetime / hijridate and cross-checked row by row against ICU
(Node Intl, calendars "persian" and "islamic-umalqura"): 0 mismatches. They also match public anchors
(Nowruz 1403 = 2024-03-20, Nowruz 1404 = 2025-03-21, 22 Bahman 1357 = 1979-02-11, 1 Ramadan 1445 =
2024-03-11, 1 Shawwal 1446 = 2025-03-30, 10 Dhu al-Hijjah 1446 = 2025-06-06). Pinning them means a
library upgrade cannot silently move a date.
"""

import datetime as dt

import pytest

pytest.importorskip("jdatetime", reason="N2 needs the normalize extra: uv sync --extra normalize")
pytest.importorskip("hijridate", reason="N2 needs the normalize extra: uv sync --extra normalize")

from hypothesis import given, settings
from hypothesis import strategies as st

from desk.normalize.dates import (
    HIJRI_VERIFIED_YEARS,
    date_candidates,
    infer_column_calendar,
    jalali_is_leap_33,
    month_bounds,
    parse_date,
    to_calendar,
)
from desk.types import Calendar, DateValue

TODAY = dt.date(2026, 12, 12)
J, H, G, U = Calendar.jalali, Calendar.hijri, Calendar.gregorian, Calendar.unknown
FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
AR = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")

# (jalali year, month, day, Gregorian ISO)
JALALI_REF = [
    (1300, 1, 1, "1921-03-21"),
    (1310, 1, 1, "1931-03-22"),
    (1320, 1, 1, "1941-03-21"),
    (1330, 1, 1, "1951-03-22"),
    (1342, 1, 1, "1963-03-21"),
    (1354, 1, 1, "1975-03-21"),
    (1357, 1, 1, "1978-03-21"),
    (1365, 1, 1, "1986-03-21"),
    (1370, 1, 1, "1991-03-21"),
    (1375, 1, 1, "1996-03-20"),
    (1379, 1, 1, "2000-03-20"),
    (1383, 1, 1, "2004-03-20"),
    (1387, 1, 1, "2008-03-20"),
    (1391, 1, 1, "2012-03-20"),
    (1395, 1, 1, "2016-03-20"),
    (1398, 1, 1, "2019-03-21"),
    (1399, 1, 1, "2020-03-20"),
    (1400, 1, 1, "2021-03-21"),
    (1401, 1, 1, "2022-03-21"),
    (1402, 1, 1, "2023-03-21"),
    (1403, 1, 1, "2024-03-20"),
    (1404, 1, 1, "2025-03-21"),
    (1405, 1, 1, "2026-03-21"),
    (1407, 1, 1, "2028-03-20"),
    (1408, 1, 1, "2029-03-20"),
    (1409, 1, 1, "2030-03-21"),
    (1420, 1, 1, "2041-03-20"),
    (1450, 1, 1, "2071-03-21"),
    (1499, 1, 1, "2120-03-21"),
    (1399, 12, 30, "2021-03-20"),
    (1403, 12, 30, "2025-03-20"),
    (1408, 12, 30, "2030-03-20"),
    (1412, 12, 30, "2034-03-20"),
    (1375, 12, 30, "1997-03-20"),
    (1379, 12, 30, "2001-03-20"),
    (1400, 12, 29, "2022-03-20"),
    (1404, 12, 29, "2026-03-20"),
    (1405, 12, 29, "2027-03-20"),
    (1407, 12, 29, "2029-03-19"),
    (1403, 6, 31, "2024-09-21"),
    (1403, 7, 1, "2024-09-22"),
    (1403, 7, 30, "2024-10-21"),
    (1403, 11, 30, "2025-02-18"),
    (1357, 11, 22, "1979-02-11"),
    (1404, 9, 21, "2025-12-12"),
    (1404, 10, 1, "2025-12-22"),
    (1402, 4, 15, "2023-07-06"),
    (1385, 2, 31, "2006-05-21"),
    (1410, 8, 8, "2031-10-30"),
    (1449, 12, 29, "2071-03-19"),
]

# (hijri year, month, day, Gregorian ISO, length of that Hijri month); Umm al-Qura, 1420-1450 AH only.
HIJRI_REF = [
    (1420, 1, 1, "1999-04-17", 29),
    (1425, 1, 1, "2004-02-21", 30),
    (1430, 1, 1, "2008-12-29", 29),
    (1435, 1, 1, "2013-11-04", 30),
    (1440, 1, 1, "2018-09-11", 29),
    (1441, 1, 1, "2019-08-31", 30),
    (1442, 1, 1, "2020-08-20", 29),
    (1443, 1, 1, "2021-08-09", 30),
    (1444, 1, 1, "2022-07-30", 29),
    (1445, 1, 1, "2023-07-19", 29),
    (1446, 1, 1, "2024-07-07", 29),
    (1447, 1, 1, "2025-06-26", 30),
    (1448, 1, 1, "2026-06-16", 29),
    (1450, 1, 1, "2028-05-25", 30),
    (1445, 9, 1, "2024-03-11", 30),
    (1445, 9, 30, "2024-04-09", 30),
    (1445, 10, 1, "2024-04-10", 29),
    (1445, 10, 29, "2024-05-08", 29),
    (1446, 9, 1, "2025-03-01", 29),
    (1446, 9, 29, "2025-03-29", 29),
    (1446, 10, 1, "2025-03-30", 30),
    (1446, 10, 30, "2025-04-28", 30),
    (1446, 12, 1, "2025-05-28", 29),
    (1446, 12, 29, "2025-06-25", 29),
    (1447, 9, 1, "2026-02-18", 30),
    (1447, 9, 30, "2026-03-19", 30),
    (1444, 12, 1, "2023-06-19", 30),
    (1444, 12, 30, "2023-07-18", 30),
    (1445, 12, 1, "2024-06-07", 30),
    (1445, 12, 30, "2024-07-06", 30),
    (1445, 8, 29, "2024-03-10", 29),
    (1446, 3, 12, "2024-09-15", 30),
    (1447, 6, 22, "2025-12-13", 29),
    (1440, 7, 27, "2019-04-03", 29),
    (1420, 12, 29, "2000-04-04", 30),
    (1450, 12, 1, "2029-04-15", 29),
    (1443, 2, 29, "2021-10-06", 29),
    (1421, 6, 15, "2000-09-13", 29),
]


def test_tables_have_the_planned_size() -> None:
    assert len(JALALI_REF) == 50
    assert len(HIJRI_REF) >= 30


# ---------------------------------------------------------------------------
# Jalali
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("y", "m", "d", "iso"), JALALI_REF)
def test_jalali_reference(y: int, m: int, d: int, iso: str) -> None:
    for raw in (f"{y}/{m:02d}/{d:02d}", f"{y}/{m}/{d}".translate(FA), f"{y}-{m:02d}-{d:02d}".translate(AR)):
        v = parse_date(raw, "jalali", today=TODAY)
        assert v.iso == dt.date.fromisoformat(iso), (raw, v)
        assert v.calendar == J
    assert to_calendar(dt.date.fromisoformat(iso), "jalali") == f"{y:04d}/{m:02d}/{d:02d}"


@pytest.mark.parametrize(
    ("year", "leap"),
    [
        (1399, True),
        (1403, True),
        (1408, True),
        (1412, True),
        (1404, False),
        (1405, False),
        (1407, False),
        (1400, False),
    ],
)
def test_jalali_leap_years_by_33_year_rule(year: int, leap: bool) -> None:
    assert jalali_is_leap_33(year) is leap
    v = parse_date(f"{year}/12/30", "jalali", today=TODAY)
    assert (v.iso is not None) is leap
    if not leap:
        assert "invalid_date" in v.flags


def test_jdatetime_agrees_with_33_year_rule_over_the_whole_range() -> None:
    import jdatetime

    assert [y for y in range(1200, 1600) if jdatetime.date(y, 1, 1).isleap() != jalali_is_leap_33(y)] == []


# ---------------------------------------------------------------------------
# Hijri (Umm al-Qura)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("y", "m", "d", "iso", "length"), HIJRI_REF)
def test_hijri_reference(y: int, m: int, d: int, iso: str, length: int) -> None:
    v = parse_date(f"{y}/{m:02d}/{d:02d}", "hijri", today=TODAY)
    assert v.iso == dt.date.fromisoformat(iso), v
    assert "hijri_table_uncertain" not in v.flags
    assert to_calendar(dt.date.fromisoformat(iso), "hijri") == f"{y:04d}/{m:02d}/{d:02d}"
    first, last = month_bounds("hijri", y, m)
    assert (last - first).days + 1 == length


@pytest.mark.parametrize(
    ("y", "m"), [(1445, 9), (1446, 9), (1445, 10), (1446, 12), (1447, 9), (1444, 12), (1445, 8)]
)
def test_hijri_month_boundaries_are_contiguous(y: int, m: int) -> None:
    first, last = month_bounds("hijri", y, m)
    ny, nm = (y, m + 1) if m < 12 else (y + 1, 1)
    assert month_bounds("hijri", ny, nm)[0] == last + dt.timedelta(days=1)
    length = (last - first).days + 1
    assert length in (29, 30)
    assert parse_date(f"{y}/{m}/{length}", "hijri", today=TODAY).iso == last
    if length == 29:
        assert "invalid_date" in parse_date(f"{y}/{m}/30", "hijri", today=TODAY).flags


def test_hijri_outside_verified_range_is_flagged() -> None:
    v = parse_date("1400/01/01", "hijri", today=TODAY)
    assert v.iso is not None and "hijri_table_uncertain" in v.flags
    assert 1445 in HIJRI_VERIFIED_YEARS
    assert "out_of_supported_range" in parse_date("1342/01/01", "hijri", today=TODAY).flags


# ---------------------------------------------------------------------------
# Month names in three languages, markers, weekdays
# ---------------------------------------------------------------------------

NAMED: list[tuple[str, Calendar, str | None, set[str]]] = [
    # Jalali month names
    ("۱۵ فروردین ۱۴۰۳", J, "2024-04-03", {"persian_digits"}),
    ("15 Farvardin 1403", J, "2024-04-03", set()),
    ("۱ اردیبهشت ۱۴۰۳", J, "2024-04-20", set()),
    ("۳۱ شهریور ۱۴۰۳", J, "2024-09-21", set()),
    ("۱ مهر ۱۴۰۳", J, "2024-09-22", set()),
    ("۹ آذر ۱۴۰۳", J, "2024-11-29", set()),
    ("۳۰ اسفند ۱۴۰۳", J, "2025-03-20", set()),
    ("۲۲ بهمن ۱۳۵۷", J, "1979-02-11", set()),
    ("1 Dey 1403", J, "2024-12-21", set()),
    ("١٥ فروردين ١٤٠٣", J, "2024-04-03", {"arabic_digits"}),  # Arabic yeh and digits
    ("۱۵ فروردین ۱۴۰۳ ه.ش", J, "2024-04-03", set()),
    ("شنبه ۲۲ بهمن ۱۳۵۷", J, "1979-02-11", {"weekday_mismatch"}),  # it was a Sunday
    ("یکشنبه ۲۲ بهمن ۱۳۵۷", J, "1979-02-11", set()),
    ("یک‌شنبه ۲۲ بهمن ۱۳۵۷", J, "1979-02-11", set()),
    ("سه‌شنبه ۱ فروردین ۱۴۰۲", J, "2023-03-21", set()),
    ("مورخ ۱۴۰۳/۰۱/۱۵", U, None, {"ambiguous_calendar"}),
    ("۱۴۰۳/۰۱/۱۵ ه.ش", J, "2024-04-03", set()),
    ("۱۴۰۳/۰۱/۱۵ هجری شمسی", J, "2024-04-03", set()),
    # Hijri month names and markers
    ("١ رمضان ١٤٤٥", H, "2024-03-11", set()),
    ("1 Ramadan 1445", H, "2024-03-11", set()),
    ("1 Shawwal 1446", H, "2025-03-30", set()),
    ("١٠ ذو الحجة ١٤٤٦", H, "2025-06-06", set()),
    ("10 Dhu al-Hijjah 1446", H, "2025-06-06", set()),
    ("10 Dhul-Hijjah 1446 AH", H, "2025-06-06", set()),
    ("١ محرم ١٤٤٦هـ", H, "2024-07-07", set()),
    ("۱ محرم ۱۴۴۶ ه.ق", H, "2024-07-07", set()),
    ("12 ربيع الأول 1446", H, "2024-09-15", set()),
    ("۱۲ ربیع‌الاول ۱۴۴۶", H, "2024-09-15", set()),
    ("22 Jumada al-Akhirah 1447", H, "2025-12-13", set()),
    ("٢٢ جمادى الآخرة ١٤٤٧", H, "2025-12-13", set()),
    ("29 Safar 1443", H, "2021-10-06", set()),
    ("١٤٤٥/٠٩/٠١هـ", H, "2024-03-11", set()),
    ("1445/09/01 AH", H, "2024-03-11", set()),
    ("1445/09/01H", H, "2024-03-11", set()),
    ("30 Shawwal 1445", H, None, {"invalid_date"}),  # Shawwal 1445 has 29 days
    # Gregorian month names
    ("15 March 2024", G, "2024-03-15", set()),
    ("March 15, 2024", G, "2024-03-15", set()),
    ("15th Mar 2024", G, "2024-03-15", set()),
    ("Friday, 15 March 2024", G, "2024-03-15", set()),
    ("Saturday, 15 March 2024", G, "2024-03-15", {"weekday_mismatch"}),
    ("۱۵ مارس ۲۰۲۴", G, "2024-03-15", set()),
    ("١٥ مارس ٢٠٢٤", G, "2024-03-15", set()),
    ("١٥ مارس ٢٠٢٤م", G, "2024-03-15", set()),
    ("۲۰ ژوئیه ۲۰۲۴", G, "2024-07-20", set()),
    ("۱ مه ۲۰۲۴", G, "2024-05-01", set()),
    ("٢٠ أغسطس ٢٠٢٤", G, "2024-08-20", set()),
    ("٢٠ آب ٢٠٢٤", G, "2024-08-20", set()),
    ("٥ كانون الثاني ٢٠٢٥", G, "2025-01-05", set()),
    ("٥ تشرين الأول ٢٠٢٥", G, "2025-10-05", set()),
    ("١٥ آذار ٢٠٢٤", G, "2024-03-15", set()),  # Levantine March, not Persian Azar
    ("٩ آذر ١٤٠٣", J, "2024-11-29", set()),
    ("يوم الجمعة ١٥ مارس ٢٠٢٤", G, "2024-03-15", set()),
    ("31 April 2024", G, None, {"invalid_date"}),
    ("29 February 2023", G, None, {"invalid_date"}),
    ("29 February 2024", G, "2024-02-29", set()),
]


@pytest.mark.parametrize(("raw", "cal", "iso", "flags"), NAMED)
def test_named_dates(raw: str, cal: Calendar, iso: str | None, flags: set[str]) -> None:
    v = parse_date(raw, today=TODAY)
    assert v.raw == raw
    assert v.calendar == cal, v
    assert v.iso == (dt.date.fromisoformat(iso) if iso else None), v
    assert flags <= set(v.flags), v.flags
    DateValue.model_validate_json(v.model_dump_json())


# ---------------------------------------------------------------------------
# Numeric dates and calendar decisions
# ---------------------------------------------------------------------------

NUMERIC: list[tuple[str, str | Calendar | None, Calendar, str | None, set[str]]] = [
    # (raw, hint, calendar, iso, flags)
    ("2024-03-20", None, G, "2024-03-20", set()),
    ("2024/03/20", None, G, "2024-03-20", set()),
    ("٢٠٢٤/٠٣/٢٠", None, G, "2024-03-20", {"arabic_digits"}),
    ("20/03/2024", None, G, "2024-03-20", set()),
    ("20.03.2024", None, G, "2024-03-20", set()),
    ("03/04/2024", None, G, "2024-04-03", {"day_month_order_assumed"}),
    ("04/04/2024", None, G, "2024-04-04", set()),
    ("03/25/2024", None, G, None, {"invalid_date", "possible_month_first"}),
    ("2024-03-20T10:30:00+04:00", None, G, "2024-03-20", {"time_ignored"}),
    ("2024/03/20 14:30", None, G, "2024-03-20", {"time_ignored"}),
    ("20240320", None, G, "2024-03-20", {"compact_date"}),
    ("2024/02/30", None, G, None, {"invalid_date"}),
    ("15 03 2024", None, U, None, {"unparseable"}),
    # 13xx-14xx without a signal: never guessed
    ("1403/01/15", None, U, None, {"ambiguous_calendar"}),
    ("۱۴۰۳/۰۱/۱۵", None, U, None, {"ambiguous_calendar", "persian_digits"}),
    ("١٤٤٥/٠٩/٠١", None, U, None, {"ambiguous_calendar"}),
    ("14030115", None, U, None, {"ambiguous_calendar", "compact_date"}),
    ("15/01/1403", None, U, None, {"ambiguous_calendar"}),
    ("1350/01/01", None, U, None, {"ambiguous_calendar"}),
    ("1499/12/29", None, U, None, {"ambiguous_calendar"}),
    # with a hint
    ("1403/01/15", "jalali", J, "2024-04-03", set()),
    ("۱۴۰۳/۱/۱۵", "jalali", J, "2024-04-03", set()),
    ("15/01/1403", "jalali", J, "2024-04-03", set()),
    ("14030115", "jalali", J, "2024-04-03", {"compact_date"}),
    ("1445/09/01", "hijri", H, "2024-03-11", set()),
    ("1445/09/01", Calendar.hijri, H, "2024-03-11", set()),
    ("1404/12/30", "jalali", J, None, {"invalid_date"}),
    ("1403/13/01", "jalali", J, None, {"invalid_date"}),
    ("1403/07/31", "jalali", J, None, {"invalid_date"}),
    # hint against the text
    ("2024/03/20", "jalali", U, None, {"calendar_hint_conflict"}),
    ("1403/01/15", "gregorian", U, None, {"calendar_hint_conflict"}),
    ("15 March 2024", "jalali", G, "2024-03-15", {"calendar_hint_conflict"}),
    ("1403/01/15", "unknown", U, None, {"ambiguous_calendar"}),
    # future-date cross-check: the hint says Jalali but as Jalali 1445 is 2066; as Hijri it is 2024
    ("1445/09/01", "jalali", J, "2066-11-21", {"future_date", "calendar_suspect"}),
    ("1405/10/01", "jalali", J, "2026-12-22", {"future_date"}),
    ("2027/01/01", None, G, "2027-01-01", {"future_date"}),
    # refusals
    ("03/01/15", None, U, None, {"two_digit_year"}),
    ("۰۳/۰۱/۱۵", "jalali", U, None, {"two_digit_year"}),
    ("1403/01-15", None, U, None, {"unparseable"}),
    ("1250/01/01", None, U, None, {"implausible_year"}),
    ("", None, U, None, {"empty"}),
    ("فردا", None, U, None, {"unparseable"}),
    ("not a date", None, U, None, {"unparseable"}),
    ("اسفند ۱۴۰۳", None, J, None, {"incomplete_date"}),
    ("15 March Ramadan 1445", None, U, None, {"several_month_names"}),
    ("15 رمضان 1445 ه.ش", None, U, None, {"calendar_conflict"}),
    # bidi and invisible characters
    ("‏۱۴۰۳/۰۱/۱۵‏", "jalali", J, "2024-04-03", {"bidi_stripped"}),
    ("⁧١٥ مارس ٢٠٢٤⁩", None, G, "2024-03-15", {"bidi_stripped"}),
]


@pytest.mark.parametrize(("raw", "hint", "cal", "iso", "flags"), NUMERIC)
def test_numeric_dates(raw: str, hint, cal: Calendar, iso: str | None, flags: set[str]) -> None:
    v = parse_date(raw, hint, today=TODAY)
    assert v.raw == raw
    assert v.calendar == cal, v
    assert v.iso == (dt.date.fromisoformat(iso) if iso else None), v
    assert flags <= set(v.flags), v.flags
    DateValue.model_validate_json(v.model_dump_json())


@pytest.mark.parametrize("raw", [None, 12345, 3.5, "(" * 500, "۱" * 300, "/" * 50, "رمضان " * 100])
def test_never_raises(raw) -> None:
    v = parse_date(raw, today=TODAY)
    assert isinstance(v, DateValue) and v.iso is None


def test_typed_dates_pass_through() -> None:
    v = parse_date(dt.date(2024, 3, 20))
    assert (v.iso, v.calendar, v.flags) == (dt.date(2024, 3, 20), G, ["typed_date"])
    w = parse_date(dt.datetime(2024, 3, 20, 9, 30))
    assert w.iso == dt.date(2024, 3, 20) and "time_ignored" in w.flags


def test_date_candidates_lists_every_reading() -> None:
    cands = {c.calendar: c for c in date_candidates("1445/09/01", today=TODAY)}
    assert set(cands) == {J, H}  # Gregorian 1445 is refused as implausible
    assert cands[H].iso == dt.date(2024, 3, 11) and "future_date" not in cands[H].flags
    assert cands[J].iso == dt.date(2066, 11, 21) and "future_date" in cands[J].flags
    # Jalali day 31 does not exist in any Hijri month
    assert {c.calendar for c in date_candidates("1403/02/31", today=TODAY)} == {J}
    assert {c.calendar for c in date_candidates("15 Farvardin 1403", today=TODAY)} == {J}
    assert date_candidates("garbage") == []


@pytest.mark.parametrize(
    ("column", "expected", "flags"),
    [
        (["1403/01/15", "1403/02/31", "1402/12/29"], J, []),  # day 31 rules out Hijri
        (["1445/09/01", "1446/01/10"], H, []),  # as Jalali these are in the 2060s
        (["1403/01/15", "1403/01/16"], U, ["ambiguous_calendar"]),
        (["2024-03-20", "20/03/2024"], G, []),
        (["۱۵ فروردین ۱۴۰۳", "1403/01/16"], J, []),
        (["۱۵ فروردین ۱۴۰۳", "1 Ramadan 1445"], U, ["calendar_conflict"]),
        ([], U, ["ambiguous_calendar"]),
    ],
)
def test_infer_column_calendar(column: list[str], expected: Calendar, flags: list[str]) -> None:
    assert infer_column_calendar(column, today=TODAY) == (expected, flags)


# ---------------------------------------------------------------------------
# to_calendar and month_bounds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cal", "y", "m", "first", "last"),
    [
        ("jalali", 1403, 12, "2025-02-19", "2025-03-20"),  # leap Esfand: 30 days
        ("jalali", 1404, 12, "2026-02-20", "2026-03-20"),  # common Esfand: 29 days
        ("jalali", 1403, 1, "2024-03-20", "2024-04-19"),
        ("jalali", 1403, 7, "2024-09-22", "2024-10-21"),
        ("hijri", 1445, 9, "2024-03-11", "2024-04-09"),
        ("hijri", 1446, 9, "2025-03-01", "2025-03-29"),
        ("gregorian", 2024, 2, "2024-02-01", "2024-02-29"),
        ("gregorian", 2023, 2, "2023-02-01", "2023-02-28"),
        (Calendar.gregorian, 2024, 12, "2024-12-01", "2024-12-31"),
    ],
)
def test_month_bounds(cal, y: int, m: int, first: str, last: str) -> None:
    assert month_bounds(cal, y, m) == (dt.date.fromisoformat(first), dt.date.fromisoformat(last))


@pytest.mark.parametrize(
    ("cal", "y", "m"), [("jalali", 1403, 13), ("hijri", 1501, 1), ("unknown", 1403, 1), ("julian", 2024, 1)]
)
def test_month_bounds_rejects(cal: str, y: int, m: int) -> None:
    with pytest.raises(ValueError):
        month_bounds(cal, y, m)


def test_to_calendar() -> None:
    d = dt.date(2025, 3, 21)
    assert to_calendar(d, "jalali") == "1404/01/01"
    assert to_calendar(d, "hijri") == "1446/09/21"
    assert to_calendar(d, "gregorian") == "2025/03/21"
    with pytest.raises(ValueError):
        to_calendar(d, "unknown")
    with pytest.raises(ValueError):
        to_calendar(dt.date(2090, 1, 1), "hijri")


# ---------------------------------------------------------------------------
# Round trips
# ---------------------------------------------------------------------------

jalali_span = st.dates(min_value=dt.date(1925, 1, 1), max_value=dt.date(2100, 12, 31))
hijri_span = st.dates(min_value=dt.date(1924, 8, 1), max_value=dt.date(2077, 11, 16))
FAR_FUTURE = dt.date(2200, 1, 1)


@settings(max_examples=300, deadline=None)
@given(d=jalali_span, persian=st.booleans())
def test_jalali_round_trip(d: dt.date, persian: bool) -> None:
    text = to_calendar(d, "jalali")
    if persian:
        text = text.translate(FA)
    assert parse_date(text, "jalali", today=FAR_FUTURE).iso == d


@settings(max_examples=300, deadline=None)
@given(d=hijri_span, arabic=st.booleans())
def test_hijri_round_trip(d: dt.date, arabic: bool) -> None:
    text = to_calendar(d, "hijri")
    if arabic:
        text = text.translate(AR)
    assert parse_date(text, "hijri", today=FAR_FUTURE).iso == d


@settings(max_examples=200, deadline=None)
@given(d=st.dates(min_value=dt.date(1900, 1, 1), max_value=dt.date(2100, 12, 31)))
def test_gregorian_round_trip(d: dt.date) -> None:
    assert parse_date(d.isoformat(), today=FAR_FUTURE).iso == d
    assert parse_date(d.strftime("%d/%m/%Y"), today=FAR_FUTURE).iso == d


@settings(max_examples=200, deadline=None)
@given(d=st.dates(min_value=dt.date(1999, 4, 17), max_value=dt.date(2029, 5, 14)))
def test_month_bounds_contain_the_date(d: dt.date) -> None:
    for cal in ("jalali", "hijri", "gregorian"):
        y, m, _ = (int(x) for x in to_calendar(d, cal).split("/"))
        first, last = month_bounds(cal, y, m)
        assert first <= d <= last
