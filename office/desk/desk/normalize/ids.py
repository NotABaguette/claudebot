"""N3: identifier checks - IBAN (UAE, Iranian Sheba and others), card numbers, Iranian national ID,
UAE tax registration number.

Every check returns an ``IdCheck``: the raw text, the cleaned form, ``valid`` and flags. Cleaning only
removes what cannot be part of the identifier (spaces, hyphens, direction controls) and maps Persian and
Arabic-Indic digits to ASCII; it never repairs a checksum. The one rewrite is left-padding an Iranian
national ID of 8-9 digits with zeros (spreadsheets drop the leading zeros), flagged ``zero_padded``.

The UAE TRN has no public check-digit algorithm (DESIGN.md section 6): ``validate_trn_format`` checks the
shape only and always flags ``format_only``.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from desk.normalize.chars import DIGIT_MAP, SPACES, digit_flags, strip_controls

__all__ = [
    "IBAN_LENGTHS",
    "IdCheck",
    "iban_check_digits",
    "luhn_ok",
    "validate_card",
    "validate_iban",
    "validate_ir_national_id",
    "validate_sheba",
    "validate_trn_format",
]


@dataclass(frozen=True)
class IdCheck:
    """Result of an identifier check. ``normalized`` is None when the text is not even shaped right."""

    raw: str
    kind: str
    valid: bool
    normalized: str | None = None
    country: str | None = None
    flags: tuple[str, ...] = ()


# IBAN lengths from the SWIFT IBAN registry for the countries this company is likely to see.
IBAN_LENGTHS: dict[str, int] = {
    "AE": 23,
    "IR": 26,
    "SA": 24,
    "QA": 29,
    "BH": 22,
    "KW": 30,
    "OM": 23,
    "JO": 30,
    "LB": 28,
    "EG": 29,
    "IQ": 23,
    "PK": 24,
    "TR": 26,
    "GB": 22,
    "DE": 22,
    "FR": 27,
    "IT": 27,
    "ES": 24,
    "NL": 18,
    "BE": 16,
    "CH": 21,
    "AT": 20,
    "LU": 20,
    "IE": 22,
    "PT": 25,
    "SE": 24,
    "NO": 15,
    "DK": 18,
    "FI": 18,
    "PL": 28,
}

_SEPARATORS = set(SPACES) | set("-‐‑–_.")


def _clean(raw: str) -> tuple[str, list[str]]:
    text, flags = strip_controls(raw)
    flags += digit_flags(text)
    text = unicodedata.normalize("NFKC", text).translate(DIGIT_MAP)
    text = "".join(ch for ch in text if ch not in _SEPARATORS)
    return text.upper(), flags


def _mod97(s: str) -> int:
    """ISO 7064 mod 97-10 over an alphanumeric string (letters A=10 ... Z=35)."""
    rem = 0
    for ch in s:
        v = int(ch, 36)
        rem = (rem * (100 if v > 9 else 10) + v) % 97
    return rem


def iban_check_digits(country: str, bban: str) -> str:
    """The two IBAN check digits for a country code and BBAN (used to build test fixtures)."""
    rem = _mod97(bban.upper() + country.upper() + "00")
    return f"{98 - rem:02d}"


def validate_iban(raw: str) -> IdCheck:
    """IBAN: country code, length from the registry, alphanumeric BBAN, mod-97 == 1.

    UAE IBANs must be AE + 21 digits; Iranian (Sheba) IR + 24 digits. A country not in IBAN_LENGTHS is
    checked by mod-97 alone and flagged unknown_country_length.
    """
    text, flags = _clean(raw)
    if not re.fullmatch(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{1,30}", text):
        return IdCheck(raw, "iban", False, None, None, (*flags, "bad_format"))
    country = text[:2]
    expected = IBAN_LENGTHS.get(country)
    if expected is None:
        flags.append("unknown_country_length")
    elif len(text) != expected:
        return IdCheck(raw, "iban", False, text, country, (*flags, "bad_length"))
    if country in ("AE", "IR") and not text[2:].isdigit():
        return IdCheck(raw, "iban", False, text, country, (*flags, "bad_format"))
    if _mod97(text[4:] + text[:4]) != 1:
        return IdCheck(raw, "iban", False, text, country, (*flags, "checksum_failed"))
    return IdCheck(raw, "iban", True, text, country, tuple(flags))


def validate_sheba(raw: str) -> IdCheck:
    """Iranian Sheba (IR IBAN). Also accepts the 24 digits written without "IR" (flagged
    sheba_without_prefix), as Iranian forms often do."""
    text, flags = _clean(raw)
    if re.fullmatch(r"[0-9]{24}", text):
        r = validate_iban("IR" + text)
        out = (*flags, *r.flags, "sheba_without_prefix")
        return IdCheck(raw, "ir_sheba", r.valid, r.normalized, "IR", out)
    r = validate_iban(raw)
    if r.country not in (None, "IR"):
        return IdCheck(raw, "ir_sheba", False, r.normalized, r.country, (*r.flags, "not_iranian"))
    return IdCheck(raw, "ir_sheba", r.valid, r.normalized, r.country, r.flags)


def luhn_ok(digits: str) -> bool:
    """Luhn mod-10 check over ASCII digits."""
    total = 0
    for i, ch in enumerate(reversed(digits)):
        v = int(ch)
        if i % 2 == 1:
            v *= 2
            if v > 9:
                v -= 9
        total += v
    return total % 10 == 0


def validate_card(raw: str) -> IdCheck:
    """Payment card number: 12-19 digits and Luhn. Masked numbers (``****``) are never valid."""
    text, flags = _clean(raw)
    if any(ch in "*X•#" for ch in text):
        return IdCheck(raw, "card", False, None, None, (*flags, "masked"))
    if not text.isdigit():
        return IdCheck(raw, "card", False, None, None, (*flags, "bad_format"))
    if not 12 <= len(text) <= 19:
        return IdCheck(raw, "card", False, text, None, (*flags, "bad_length"))
    if not luhn_ok(text):
        return IdCheck(raw, "card", False, text, None, (*flags, "checksum_failed"))
    return IdCheck(raw, "card", True, text, None, tuple(flags))


def _national_id_check(body9: str) -> int:
    s = sum(int(d) * (10 - i) for i, d in enumerate(body9)) % 11
    return s if s < 2 else 11 - s


def validate_ir_national_id(raw: str) -> IdCheck:
    """Iranian national ID (کد ملی): 10 digits, weighted mod-11 check digit, not all one digit.

    8 or 9 digits are left-padded with zeros (flag zero_padded): spreadsheets drop leading zeros.
    """
    text, flags = _clean(raw)
    if not text.isdigit():
        return IdCheck(raw, "ir_national_id", False, None, "IR", (*flags, "bad_format"))
    if len(text) in (8, 9):
        text = text.zfill(10)
        flags.append("zero_padded")
    if len(text) != 10:
        return IdCheck(raw, "ir_national_id", False, text, "IR", (*flags, "bad_length"))
    if len(set(text)) == 1:
        return IdCheck(raw, "ir_national_id", False, text, "IR", (*flags, "repeated_digits"))
    if _national_id_check(text[:9]) != int(text[9]):
        return IdCheck(raw, "ir_national_id", False, text, "IR", (*flags, "checksum_failed"))
    return IdCheck(raw, "ir_national_id", True, text, "IR", tuple(flags))


def validate_trn_format(raw: str) -> IdCheck:
    """UAE tax registration number, format only: 15 digits. No public check digit exists, so a valid
    result means "shaped like a TRN" (flag format_only). TRNs issued so far start with 100; any other
    start is flagged trn_prefix_unusual but not rejected."""
    text, flags = _clean(raw)
    flags.append("format_only")
    if not text.isdigit():
        return IdCheck(raw, "uae_trn", False, None, "AE", (*flags, "bad_format"))
    if len(text) != 15:
        return IdCheck(raw, "uae_trn", False, text, "AE", (*flags, "bad_length"))
    if not text.startswith("100"):
        flags.append("trn_prefix_unusual")
    return IdCheck(raw, "uae_trn", True, text, "AE", tuple(flags))
