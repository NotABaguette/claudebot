"""Calendar and digit helpers for fixture generation (not the product's N1/N2 code).

Jalali conversion follows the jalaali-js algorithm (Borkowski break table), which gives
1399, 1403 and 1408 as leap years and 1404 as common, matching PLAN N2.
Hijri uses the Umm al-Qura table through the pinned `hijridate` package.
"""

from __future__ import annotations

import datetime as dt

FA_DIGITS = "۰۱۲۳۴۵۶۷۸۹"   # U+06F0..U+06F9 (Persian / Extended Arabic-Indic)
AR_DIGITS = "٠١٢٣٤٥٦٧٨٩"   # U+0660..U+0669 (Arabic-Indic)

EXCEL_EPOCH = dt.date(1899, 12, 30)


def serial(d: dt.date) -> int:
    return (d - EXCEL_EPOCH).days


def from_serial(n: int) -> dt.date:
    return EXCEL_EPOCH + dt.timedelta(days=n)


def to_fa(s: str) -> str:
    return "".join(FA_DIGITS[int(c)] if c.isdigit() and c.isascii() else c for c in str(s))


def to_ar(s: str) -> str:
    return "".join(AR_DIGITS[int(c)] if c.isdigit() and c.isascii() else c for c in str(s))


# ------------------------------------------------------------------ Jalali

_BREAKS = [-61, 9, 38, 199, 426, 686, 756, 818, 1111, 1181, 1210, 1635, 2060, 2097, 2192, 2262, 2324,
           2394, 2456, 3178]


def _tdiv(a: int, b: int) -> int:
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b > 0) else -q


def _tmod(a: int, b: int) -> int:
    return a - _tdiv(a, b) * b


def _jal_cal(jy: int) -> tuple[int, int, int]:
    """Port of jalaali-js jalCal: returns (leap, gy, march); leap == 0 means jy is a leap year."""
    gy = jy + 621
    leap_j = -14
    jp = _BREAKS[0]
    jump = 0
    for jm in _BREAKS[1:]:
        jump = jm - jp
        if jy < jm:
            break
        leap_j += _tdiv(jump, 33) * 8 + _tdiv(_tmod(jump, 33), 4)
        jp = jm
    n = jy - jp
    leap_j += _tdiv(n, 33) * 8 + _tdiv(_tmod(n, 33) + 3, 4)
    if _tmod(jump, 33) == 4 and jump - n == 4:
        leap_j += 1
    leap_g = _tdiv(gy, 4) - _tdiv((_tdiv(gy, 100) + 1) * 3, 4) - 150
    march = 20 + leap_j - leap_g
    if jump - n < 6:
        n = n - jump + _tdiv(jump + 4, 33) * 33
    leap = _tmod(_tmod(n + 1, 33) - 1, 4)
    if leap == -1:
        leap = 4
    return leap, gy, march


def jalali_is_leap(jy: int) -> bool:
    return _jal_cal(jy)[0] == 0


def _g2d(gy: int, gm: int, gd: int) -> int:
    return dt.date(gy, gm, gd).toordinal()


def to_jalali(d: dt.date) -> tuple[int, int, int]:
    gy = d.year
    jy = gy - 621
    leap, _gy, march = _jal_cal(jy)
    jdn1f = _g2d(gy, 3, march)
    k = d.toordinal() - jdn1f
    if k >= 0:
        if k <= 185:
            return jy, 1 + k // 31, k % 31 + 1
        k -= 186
    else:
        jy -= 1
        k += 179
        if leap == 1:
            k += 1
    return jy, 7 + k // 30, k % 30 + 1


def jalali_text(d: dt.date, digits: str = "fa") -> str:
    y, m, dd = to_jalali(d)
    s = f"{y:04d}/{m:02d}/{dd:02d}"
    return to_fa(s) if digits == "fa" else s


# ------------------------------------------------------------------ Hijri (Umm al-Qura)

def to_hijri(d: dt.date) -> tuple[int, int, int]:
    from hijridate import Gregorian  # pinned dependency
    h = Gregorian(d.year, d.month, d.day).to_hijri()
    return h.year, h.month, h.day


def hijri_text(d: dt.date, digits: str = "ar") -> str:
    y, m, dd = to_hijri(d)
    s = f"{y:04d}/{m:02d}/{dd:02d}"
    return to_ar(s) if digits == "ar" else s
