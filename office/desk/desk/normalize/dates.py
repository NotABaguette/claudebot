"""N2: dates in the Jalali (Solar Hijri), Hijri (Umm al-Qura) and Gregorian calendars.

``parse_date`` never raises and never guesses a calendar. The calendar comes from, in order: a month
name or era marker in the text (فروردین, رمضان, March, ه.ش, هـ, AH, م ...), then ``calendar_hint``,
then the year itself (1600 and later is Gregorian). Years 1300-1599 with no signal are ambiguous between
Jalali and Hijri: ``calendar=unknown``, ``iso=None``, flag ``ambiguous_calendar``. ``date_candidates``
lists every reading so that a caller with more context (a whole column: ``infer_column_calendar``)
can decide.

Conversions use well-tested libraries, checked in tests against pinned tables that were themselves
cross-checked against ICU:

* Jalali: ``jdatetime``, which agrees with the 33-year leap rule ((8y + 29) mod 33 < 8) for every year
  1200-1599 (tested), so 1399, 1403 and 1408 are leap years and 1404 is not.
* Hijri: ``hijridate`` (official Umm al-Qura tables, 1343-1500 AH). It agrees with ICU's
  islamic-umalqura calendar on every month start 1420-1450 AH (1999-2029) and not outside it, so a
  Hijri date outside 1420-1450 AH is returned with flag ``hijri_table_uncertain``.

Numeric dates: a 4-digit first group is year/month/day; a 4-digit last group is day/month/year (the
DESIGN.md rule for Gregorian; also accepted for Jalali and Hijri, where bidi reversal produces it). A
D/M/Y Gregorian date where both day and month are 12 or less is flagged ``day_month_order_assumed``; a
"month" above 12 that would fit month/day/year is refused (``possible_month_first``). Two-digit years
are refused (``two_digit_year``).
"""

from __future__ import annotations

import calendar as _gregorian_calendar
import datetime as dt
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import jdatetime
from hijridate import Gregorian, Hijri

from desk.normalize.chars import DIACRITICS, DIGIT_MAP, TATWEEL, digit_flags, strip_controls
from desk.types import Calendar, DateValue

__all__ = [
    "HIJRI_MAX_YEAR",
    "HIJRI_MIN_YEAR",
    "HIJRI_VERIFIED_YEARS",
    "DateCandidate",
    "date_candidates",
    "infer_column_calendar",
    "jalali_is_leap_33",
    "month_bounds",
    "parse_date",
    "to_calendar",
]

HIJRI_MIN_YEAR = 1343
HIJRI_MAX_YEAR = 1500
HIJRI_VERIFIED_YEARS = range(1420, 1451)
"""Hijri years whose month starts two independent Umm al-Qura implementations agree on."""

AMBIGUOUS_YEARS = range(1300, 1600)
"""Years with no calendar signal that could be Jalali or Hijri (and are implausible as Gregorian)."""

_JALALI_PLAUSIBLE = range(1200, 1600)
_GREGORIAN_MIN = 1600
_GREGORIAN_USUAL = range(1900, 2101)


def jalali_is_leap_33(year: int) -> bool:
    """The 33-year arithmetic leap rule for Jalali years."""
    return (year * 8 + 29) % 33 < 8


# ---------------------------------------------------------------------------
# Text folding for date parsing
# ---------------------------------------------------------------------------

_LETTER_FOLD = str.maketrans(
    {
        "ي": "ی",
        "ى": "ی",
        "ئ": "ی",
        "ك": "ک",
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ة": "ه",
        "ۀ": "ه",
        "ؤ": "و",
        "'": None,
        "’": None,
        "‘": None,
        "ʿ": None,
        "ʾ": None,
        "`": None,
    }
)


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("‌", " ").replace("‍", "")
    text, _ = strip_controls(text)
    text = "".join(ch for ch in text if ch not in DIACRITICS and ch != TATWEEL)
    return text.translate(DIGIT_MAP).translate(_LETTER_FOLD).lower()


_SEP = r"[\s\-_.]*"
_LB = r"(?<![^\W\d_])"
_RB = r"(?![^\W\d_])"


def _alternation(names: Iterable[str]) -> str:
    folded = sorted({_fold(n) for n in names}, key=len, reverse=True)
    return "|".join(_SEP.join(re.escape(part) for part in n.split()) for n in folded)


_JALALI_MONTHS: dict[int, tuple[str, ...]] = {
    1: ("فروردین", "farvardin"),
    2: ("اردیبهشت", "ordibehesht", "ordibehesht"),
    3: ("خرداد", "khordad"),
    4: ("تیر", "tir"),
    5: ("مرداد", "امرداد", "mordad", "amordad"),
    6: ("شهریور", "shahrivar", "shahrivar"),
    7: ("مهر", "mehr"),
    8: ("آبان", "aban"),
    9: ("آذر", "azar"),
    10: ("دی", "dey", "dei"),
    11: ("بهمن", "bahman"),
    12: ("اسفند", "esfand", "isfand"),
}
_GREGORIAN_MONTHS: dict[int, tuple[str, ...]] = {
    1: ("january", "jan", "ژانویه", "ژانویهٔ", "يناير", "كانون الثاني", "جانفي"),
    2: ("february", "feb", "فوریه", "فبراير", "شباط", "فيفري"),
    3: ("march", "mar", "مارس", "آذار"),
    4: ("april", "apr", "آوریل", "اوریل", "أبريل", "إبريل", "نيسان", "افريل"),
    5: ("may", "مه", "می", "مايو", "أيار", "ماي"),
    6: ("june", "jun", "ژوئن", "یونیو", "يونيو", "يونيه", "حزيران", "جوان"),
    7: ("july", "jul", "ژوئیه", "جولای", "يوليو", "يوليه", "تموز", "جويلية"),
    8: ("august", "aug", "اوت", "آگوست", "أغسطس", "آب", "اوت"),
    9: ("september", "sep", "sept", "سپتامبر", "سبتمبر", "أيلول"),
    10: ("october", "oct", "اکتبر", "أكتوبر", "تشرين الأول"),
    11: ("november", "nov", "نوامبر", "نوفمبر", "تشرين الثاني"),
    12: ("december", "dec", "دسامبر", "ديسمبر", "كانون الأول"),
}
_HIJRI_MONTHS: dict[int, tuple[str, ...]] = {
    1: ("محرم", "محرم الحرام", "muharram", "moharram", "muharam"),
    2: ("صفر", "صفر المظفر", "safar"),
    3: ("ربيع الأول", "ربیع الاول", "ربيع الاول", "rabi al awwal", "rabi ul awwal", "rabi al awal", "rabi i"),
    4: (
        "ربيع الثاني",
        "ربيع الآخر",
        "ربیع الثانی",
        "ربیع الآخر",
        "rabi al thani",
        "rabi al akhir",
        "rabi ul akhir",
        "rabi us sani",
        "rabi ii",
    ),
    5: (
        "جمادى الأولى",
        "جمادی الاولی",
        "جمادی الاول",
        "جمادى الاول",
        "jumada al ula",
        "jumada al awwal",
        "jumada al oola",
        "jumada i",
        "jamadi ul awal",
    ),
    6: (
        "جمادى الآخرة",
        "جمادى الثانية",
        "جمادی الثانیه",
        "جمادی الثانی",
        "جمادی الآخر",
        "jumada al akhirah",
        "jumada al akhira",
        "jumada al thani",
        "jumada ii",
        "jamadi us sani",
    ),
    7: ("رجب", "rajab"),
    8: ("شعبان", "shaban", "shaaban"),
    9: ("رمضان", "ramadan", "ramazan", "ramadhan"),
    10: ("شوال", "shawwal", "shawal"),
    11: (
        "ذو القعدة",
        "ذي القعدة",
        "ذی القعده",
        "ذیقعده",
        "dhu al qadah",
        "dhul qadah",
        "dhu al qidah",
        "zul qadah",
    ),
    12: (
        "ذو الحجة",
        "ذي الحجة",
        "ذی الحجه",
        "ذیحجه",
        "dhu al hijjah",
        "dhul hijjah",
        "dhu al hijja",
        "zul hijjah",
    ),
}

_MONTH_TABLE: list[tuple[re.Pattern[str], Calendar, int]] = []
for _cal, _table in (
    (Calendar.jalali, _JALALI_MONTHS),
    (Calendar.gregorian, _GREGORIAN_MONTHS),
    (Calendar.hijri, _HIJRI_MONTHS),
):
    for _m, _names in _table.items():
        for _n in _names:
            _MONTH_TABLE.append((re.compile(_LB + _alternation([_n]) + _RB), _cal, _m))
# Longest names first so "ربیع الاول" wins over "ربیع" and "تشرين الأول" over "الأول".
_MONTH_TABLE.sort(key=lambda t: len(t[0].pattern), reverse=True)

_WEEKDAYS: dict[int, tuple[str, ...]] = {
    0: ("دوشنبه", "الاثنين", "الإثنين", "monday", "mon"),
    1: ("سه شنبه", "سهشنبه", "الثلاثاء", "tuesday", "tue", "tues"),
    2: ("چهارشنبه", "چهار شنبه", "الأربعاء", "wednesday", "wed"),
    3: ("پنجشنبه", "پنج شنبه", "الخميس", "thursday", "thu", "thur", "thurs"),
    4: ("جمعه", "الجمعة", "friday", "fri"),
    5: ("شنبه", "السبت", "saturday", "sat"),
    6: ("یکشنبه", "یک شنبه", "الأحد", "sunday", "sun"),
}
_WEEKDAY_TABLE: list[tuple[re.Pattern[str], int]] = sorted(
    ((re.compile(_LB + _alternation([n]) + _RB), wd) for wd, names in _WEEKDAYS.items() for n in names),
    key=lambda t: len(t[0].pattern),
    reverse=True,
)

# Era markers. Jalali forms before the bare Hijri "ه".
_MARKERS: list[tuple[re.Pattern[str], Calendar]] = [
    (
        re.compile(_LB + r"(?:ه\s*\.?\s*ش\.?|هجری\s+شمسی|شمسی|solar\s+hijri|a\.?p\.?|s\.?h\.?)" + _RB),
        Calendar.jalali,
    ),
    (
        re.compile(_LB + r"(?:ه\s*\.?\s*ق\.?|هجری\s+قمری|هجری|قمری|a\.?h\.?)" + _RB + r"|(?<=\d)\s?h\b"),
        Calendar.hijri,
    ),
    (re.compile(_LB + r"(?:ه|ق)" + _RB), Calendar.hijri),
    (re.compile(_LB + r"(?:ش)" + _RB), Calendar.jalali),
    (re.compile(_LB + r"(?:میلادی|a\.?d\.?|c\.?e\.?|م)" + _RB + r"|(?<=\d)\s?g\b"), Calendar.gregorian),
]
_FILLER = re.compile(
    _LB + r"(?:روز|یوم|تاریخ|التاریخ|بتاریخ|مورخ|مورخه|سال|سنه|عام|date|dated|of|the|on|in|year)" + _RB
)
_TIME = re.compile(
    r"\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:am|pm|a\.m\.|p\.m\.|ق\.?\s?ظ|ب\.?\s?ظ|ص|م)?(?![^\W\d_])"
    r"|(?<=\d)t\d{2}:\d{2}\S*"
)
_ORDINAL = re.compile(r"(?<=\d)(?:st|nd|rd|th|ام)(?![^\W\d_])")
_NUMERIC = re.compile(r"^(\d+)\s*([/\-.؍])\s*(\d+)\s*\2\s*(\d+)$")


# ---------------------------------------------------------------------------
# Parsing into parts
# ---------------------------------------------------------------------------


@dataclass
class _Parts:
    year: int | None = None
    month: int | None = None
    day: int | None = None
    explicit: Calendar | None = None
    weekday: int | None = None
    day_first: bool = False
    flags: list[str] = field(default_factory=list)
    error: list[str] = field(default_factory=list)


def _parts(raw: str) -> _Parts:
    p = _Parts()
    _, ctl = strip_controls(raw)
    p.flags += ctl + digit_flags(raw)
    s = _fold(raw)
    if not s.strip():
        p.error = ["empty"]
        return p

    def take(rx: re.Pattern[str]) -> list[re.Match[str]]:
        nonlocal s
        found = list(rx.finditer(s))
        if found:
            s = rx.sub(" ", s)
        return found

    if take(_TIME):
        p.flags.append("time_ignored")

    month_hits: list[tuple[Calendar, int]] = []
    for rx, cal, m in _MONTH_TABLE:
        for _ in take(rx):
            month_hits.append((cal, m))
    weekday_hits = [wd for rx, wd in _WEEKDAY_TABLE for _ in take(rx)]
    marker_hits = [cal for rx, cal in _MARKERS for _ in take(rx)]
    take(_ORDINAL)
    take(_FILLER)

    if len(set(month_hits)) > 1:
        p.error = ["unparseable", "several_month_names"]
        return p
    if len(set(weekday_hits)) > 1:
        p.error = ["unparseable"]
        return p
    p.weekday = weekday_hits[0] if weekday_hits else None
    explicit = {cal for cal, _ in month_hits[:1]} | set(marker_hits)
    if len(explicit) > 1:
        p.error = ["calendar_conflict"]
        return p
    p.explicit = explicit.pop() if explicit else None

    s = s.replace(",", " ").replace("،", " ").strip()
    if any(ch.isalpha() for ch in s):
        p.error = ["unparseable", "unrecognized_text"]
        return p

    if month_hits:
        nums = re.findall(r"\d+", s)
        if re.search(r"[^\d\s/\-.]", s) or len(nums) != 2:
            p.error = ["unparseable"] if len(nums) != 1 else ["incomplete_date"]
            return p
        p.month = month_hits[0][1]
        long_ = [n for n in nums if len(n) >= 3]
        short = [n for n in nums if len(n) <= 2]
        if len(long_) != 1 or len(short) != 1:
            p.error = ["two_digit_year"] if not long_ else ["unparseable"]
            return p
        p.year, p.day = int(long_[0]), int(short[0])
        if len(long_[0]) != 4:
            p.error = ["unparseable", "year_not_four_digits"]
        return p

    s = s.strip()
    if re.fullmatch(r"\d{8}", s):
        p.year, p.month, p.day = int(s[:4]), int(s[4:6]), int(s[6:])
        p.flags.append("compact_date")
        return p
    m = _NUMERIC.match(s)
    if not m:
        p.error = ["unparseable"]
        return p
    a, b, c = m.group(1), m.group(3), m.group(4)
    if len(a) == 4 and len(b) <= 2 and len(c) <= 2:
        p.year, p.month, p.day = int(a), int(b), int(c)
    elif len(c) == 4 and len(a) <= 2 and len(b) <= 2:
        p.year, p.month, p.day = int(c), int(b), int(a)
        p.day_first = True
    elif max(len(a), len(b), len(c)) <= 2:
        p.error = ["two_digit_year"]
    else:
        p.error = ["unparseable"]
    return p


# ---------------------------------------------------------------------------
# Calendars
# ---------------------------------------------------------------------------


def _to_gregorian(cal: Calendar, y: int, m: int, d: int) -> tuple[dt.date | None, list[str]]:
    """Convert; returns (None, flags) when the date does not exist or is out of range."""
    if not 1 <= m <= 12 or d < 1:
        return None, ["invalid_date"]
    if cal == Calendar.gregorian:
        if y < _GREGORIAN_MIN:
            return None, ["implausible_year"]
        try:
            g = dt.date(y, m, d)
        except ValueError:
            return None, ["invalid_date"]
        return g, ([] if y in _GREGORIAN_USUAL else ["implausible_year"])
    if cal == Calendar.jalali:
        if y not in _JALALI_PLAUSIBLE:
            return None, ["implausible_year"]
        try:
            return jdatetime.date(y, m, d).togregorian(), []
        except ValueError:
            return None, ["invalid_date"]
    if cal == Calendar.hijri:
        if not HIJRI_MIN_YEAR <= y <= HIJRI_MAX_YEAR:
            return None, ["out_of_supported_range"]
        if d > Hijri(y, m, 1).month_length():
            return None, ["invalid_date"]
        flags = [] if y in HIJRI_VERIFIED_YEARS else ["hijri_table_uncertain"]
        g = Hijri(y, m, d).to_gregorian()
        return dt.date(g.year, g.month, g.day), flags
    return None, ["ambiguous_calendar"]


def _calendar(value: Any) -> Calendar | None:
    if value is None:
        return None
    try:
        cal = Calendar(str(value).lower())
    except ValueError:
        return None
    return None if cal == Calendar.unknown else cal


@dataclass(frozen=True)
class DateCandidate:
    """One possible reading of a date string."""

    calendar: Calendar
    iso: dt.date
    flags: tuple[str, ...] = ()


def _candidates(p: _Parts, today: dt.date) -> list[DateCandidate]:
    if p.error or p.year is None or p.month is None or p.day is None:
        return []
    cals = [p.explicit] if p.explicit else [Calendar.jalali, Calendar.hijri, Calendar.gregorian]
    out = []
    for cal in cals:
        iso, flags = _to_gregorian(cal, p.year, p.month, p.day)
        if iso is not None:
            out.append(DateCandidate(cal, iso, tuple(flags + (["future_date"] if iso > today else []))))
    return out


def date_candidates(raw: str, *, today: dt.date | None = None) -> list[DateCandidate]:
    """Every calendar reading of raw that exists (explicit month names or markers restrict it)."""
    try:
        return _candidates(_parts(raw), today or dt.date.today())
    except Exception:  # pragma: no cover - never raise
        return []


def parse_date(
    raw: Any,
    calendar_hint: str | Calendar | None = None,
    *,
    today: dt.date | None = None,
) -> DateValue:
    """Parse a date written in any of the three calendars and languages. Never raises.

    calendar_hint (jalali, hijri, gregorian) is used only when the text itself carries no calendar
    signal; a text signal that contradicts it wins and is flagged ``calendar_hint_conflict``. A date
    after ``today`` is flagged ``future_date``; when the calendar came from the hint and another
    calendar would give a past date, it is also flagged ``calendar_suspect``.
    """
    today = today or dt.date.today()
    if isinstance(raw, dt.datetime):
        flags = ["typed_date"] + (["time_ignored"] if raw.time() != dt.time(0) else [])
        return DateValue(raw=raw.isoformat(), iso=raw.date(), calendar=Calendar.gregorian, flags=flags)
    if isinstance(raw, dt.date):
        return DateValue(raw=raw.isoformat(), iso=raw, calendar=Calendar.gregorian, flags=["typed_date"])
    raw_text = raw if isinstance(raw, str) else ("" if raw is None else str(raw))
    try:
        return _parse_date(raw_text, _calendar(calendar_hint), today)
    except Exception:  # pragma: no cover - last-resort guard, the contract says never raise
        return DateValue(raw=raw_text, calendar=Calendar.unknown, flags=["unparseable", "internal_error"])


def _parse_date(raw: str, hint: Calendar | None, today: dt.date) -> DateValue:
    p = _parts(raw)

    def result(iso: dt.date | None, cal: Calendar, extra: list[str]) -> DateValue:
        return DateValue(raw=raw, iso=iso, calendar=cal, flags=list(dict.fromkeys(p.flags + extra)))

    if p.error:
        return result(None, p.explicit or Calendar.unknown, p.error)
    assert p.year is not None and p.month is not None and p.day is not None

    extra: list[str] = []
    from_hint = False
    if p.explicit:
        cal = p.explicit
        if hint and hint != cal:
            extra.append("calendar_hint_conflict")
    elif hint:
        cal, from_hint = hint, True
        plausible = {
            Calendar.jalali: p.year in _JALALI_PLAUSIBLE,
            Calendar.hijri: p.year in AMBIGUOUS_YEARS,  # the table range is checked on conversion
            Calendar.gregorian: p.year >= _GREGORIAN_MIN,
        }[cal]
        if not plausible:
            return result(None, Calendar.unknown, ["calendar_hint_conflict"])
    elif p.year >= _GREGORIAN_MIN:
        cal = Calendar.gregorian
    elif p.year in AMBIGUOUS_YEARS:
        return result(None, Calendar.unknown, ["ambiguous_calendar"])
    else:
        return result(None, Calendar.unknown, ["implausible_year"])

    if cal == Calendar.gregorian and p.day_first and p.month > 12 and p.day <= 12:
        return result(None, cal, [*extra, "invalid_date", "possible_month_first"])
    iso, conv_flags = _to_gregorian(cal, p.year, p.month, p.day)
    extra += conv_flags
    if iso is None:
        return result(None, cal, extra)
    if cal == Calendar.gregorian and p.day_first and p.day <= 12 and p.month <= 12 and p.day != p.month:
        extra.append("day_month_order_assumed")
    if p.weekday is not None and iso.weekday() != p.weekday:
        extra.append("weekday_mismatch")
    if iso > today:
        extra.append("future_date")
        if from_hint:
            for other in (Calendar.jalali, Calendar.hijri, Calendar.gregorian):
                if other == cal:
                    continue
                alt, _ = _to_gregorian(other, p.year, p.month, p.day)
                if alt is not None and dt.date(1900, 1, 1) <= alt <= today:
                    extra.append("calendar_suspect")
                    break
    return result(iso, cal, extra)


def infer_column_calendar(raws: Iterable[str], *, today: dt.date | None = None) -> tuple[Calendar, list[str]]:
    """Decide the calendar of a column of date strings, or say it cannot be decided.

    Explicit signals (month names, era markers) must all agree. Otherwise a calendar is chosen only
    when it is the single one in which every parseable value exists and none lies in the future.
    Returns (calendar, flags); calendar is unknown with ambiguous_calendar or calendar_conflict when
    it cannot be decided.
    """
    today = today or dt.date.today()
    explicit: set[Calendar] = set()
    viable = {Calendar.jalali, Calendar.hijri, Calendar.gregorian}
    seen = 0
    for raw in raws:
        p = _parts(raw)
        if p.error:
            continue
        seen += 1
        if p.explicit:
            explicit.add(p.explicit)
        ok = {c.calendar for c in _candidates(p, today) if "future_date" not in c.flags}
        if p.explicit is None:
            viable &= ok
    if len(explicit) > 1:
        return Calendar.unknown, ["calendar_conflict"]
    if explicit:
        cal = explicit.pop()
        return cal, ([] if cal in viable or seen == 0 else ["calendar_suspect"])
    if seen and len(viable) == 1:
        return viable.pop(), []
    return Calendar.unknown, ["ambiguous_calendar"]


# ---------------------------------------------------------------------------
# Rendering and month bounds
# ---------------------------------------------------------------------------


def to_calendar(iso: dt.date, calendar: str | Calendar) -> str:
    """Render a Gregorian date in jalali, hijri or gregorian as 'YYYY/MM/DD' with ASCII digits.

    Raises ValueError for an unknown calendar or a date outside the Hijri table (1924-08-01 to
    2077-11-16).
    """
    cal = _calendar(calendar)
    if cal == Calendar.gregorian:
        y, m, d = iso.year, iso.month, iso.day
    elif cal == Calendar.jalali:
        j = jdatetime.date.fromgregorian(date=iso)
        y, m, d = j.year, j.month, j.day
    elif cal == Calendar.hijri:
        try:
            h = Gregorian(iso.year, iso.month, iso.day).to_hijri()
        except OverflowError as e:
            raise ValueError(str(e)) from e
        y, m, d = h.year, h.month, h.day
    else:
        raise ValueError(f"unknown calendar {calendar!r}")
    return f"{y:04d}/{m:02d}/{d:02d}"


def month_bounds(calendar: str | Calendar, year: int, month: int) -> tuple[dt.date, dt.date]:
    """First and last Gregorian dates of a calendar month. Raises ValueError when it does not exist."""
    cal = _calendar(calendar)
    if not 1 <= month <= 12:
        raise ValueError(f"month must be 1-12, got {month}")
    if cal == Calendar.gregorian:
        last = _gregorian_calendar.monthrange(year, month)[1]
        return dt.date(year, month, 1), dt.date(year, month, last)
    if cal == Calendar.jalali:
        first = jdatetime.date(year, month, 1)
        length = 31 if month <= 6 else 30 if month <= 11 else (30 if first.isleap() else 29)
        start = first.togregorian()
        return start, start + dt.timedelta(days=length - 1)
    if cal == Calendar.hijri:
        try:
            h = Hijri(year, month, 1)
        except OverflowError as e:
            raise ValueError(str(e)) from e
        g = h.to_gregorian()
        start = dt.date(g.year, g.month, g.day)
        return start, start + dt.timedelta(days=h.month_length() - 1)
    raise ValueError(f"unknown calendar {calendar!r}")
