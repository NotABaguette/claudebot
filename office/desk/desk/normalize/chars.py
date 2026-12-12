"""Character tables shared by the normalisation modules (N1-N3).

Only tables and tiny helpers live here; the parsing rules are in numbers.py, dates.py, ids.py and keys.py.
"""

from __future__ import annotations

from desk.types import DigitSet

PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"  # U+06F0-06F9
ARABIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"  # U+0660-0669
ASCII_DIGITS = "0123456789"

DIGIT_MAP = str.maketrans(PERSIAN_DIGITS + ARABIC_DIGITS, ASCII_DIGITS * 2)

# Direction controls: LRM, RLM, ALM, LRE..RLO, LRI..PDI.
BIDI_CONTROLS = frozenset("‎‏؜‪‫‬‭‮⁦⁧⁨⁩")
# Invisible characters that never carry meaning inside a number or identifier.
ZWNJ = "‌"
ZWJ = "‍"
INVISIBLES = frozenset("​⁠﻿­᠎") | {ZWNJ, ZWJ}
# Spaces that may appear as thousands separators or padding.
SPACES = frozenset("            　")

TATWEEL = "ـ"
# Arabic harakat, superscript alef and Quranic annotation marks.
DIACRITICS = frozenset(
    [chr(c) for c in range(0x064B, 0x0660)]
    + ["ٰ"]
    + [chr(c) for c in range(0x06D6, 0x06DD)]
    + [chr(c) for c in range(0x06DF, 0x06E5)]
    + [chr(c) for c in range(0x06E7, 0x06E9)]
    + [chr(c) for c in range(0x06EA, 0x06EE)]
)


def digit_set(text: str) -> DigitSet:
    """Which digit sets occur in text."""
    seen = set()
    for ch in text:
        if ch in ASCII_DIGITS:
            seen.add(DigitSet.ascii)
        elif ch in PERSIAN_DIGITS:
            seen.add(DigitSet.persian)
        elif ch in ARABIC_DIGITS:
            seen.add(DigitSet.arabic_indic)
    if not seen:
        return DigitSet.none
    if len(seen) > 1:
        return DigitSet.mixed
    return seen.pop()


def digit_flags(text: str) -> list[str]:
    """Flags persian_digits / arabic_digits / mixed_digit_sets for the digits in text."""
    flags: list[str] = []
    has_fa = any(ch in PERSIAN_DIGITS for ch in text)
    has_ar = any(ch in ARABIC_DIGITS for ch in text)
    has_ascii = any(ch in ASCII_DIGITS for ch in text)
    if has_fa:
        flags.append("persian_digits")
    if has_ar:
        flags.append("arabic_digits")
    if has_fa + has_ar + has_ascii > 1:
        flags.append("mixed_digit_sets")
    return flags


def strip_controls(text: str) -> tuple[str, list[str]]:
    """Remove direction controls and invisible characters; flags bidi_stripped / invisible_stripped."""
    flags: list[str] = []
    if any(ch in BIDI_CONTROLS for ch in text):
        flags.append("bidi_stripped")
        text = "".join(ch for ch in text if ch not in BIDI_CONTROLS)
    if any(ch in INVISIBLES for ch in text):
        flags.append("invisible_stripped")
        text = "".join(ch for ch in text if ch not in INVISIBLES)
    return text, flags
