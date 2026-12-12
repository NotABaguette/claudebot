"""N3: match keys, script detection and lookalike detection for Persian, Arabic and English text.

Stored values never change: everything here builds *keys* for matching and searching, or reports.

``match_key`` folds what people type interchangeably: Arabic ي ى / Persian ی, Arabic ك / Persian ک,
hamza carriers (أ إ آ ٱ to ا, ؤ to و, ئ to ی), ة and ۀ to ه, diacritics, tatweel, presentation forms
(NFKC), both digit sets, Latin case and accents, punctuation, and invisible characters. The half-space
(ZWNJ) is removed in keys (it stays in the stored text). Keys from the same ``lang`` are comparable:
fa and None use the Persian letters ی ک as the representative, ar uses ي ك; the equivalence classes are
the same, only the representative letter differs. Never compare keys built with different ``lang``.

``looks_identical`` answers "renders alike but is a different string" (Arabic ي vs Persian ی, digit
sets, invisible characters, tatweel, Cyrillic/Greek homoglyphs, stray spaces) - the differences that
silently break lookups. ``lookalike_differences`` names them for the diff screen.
"""

from __future__ import annotations

import unicodedata

from desk.interfaces import Script
from desk.normalize.chars import (
    ARABIC_DIGITS,
    BIDI_CONTROLS,
    DIACRITICS,
    DIGIT_MAP,
    INVISIBLES,
    PERSIAN_DIGITS,
    SPACES,
    TATWEEL,
    ZWNJ,
    digit_flags,
)
from desk.types import Lang

__all__ = [
    "ScriptReport",
    "detect_script",
    "lookalike_differences",
    "looks_identical",
    "match_key",
    "match_key_flags",
    "script_report",
    "text_flags",
]

_YEH_FORMS = "يىیئېۍۑ"  # Arabic yeh, alef maksura, Persian yeh, yeh with hamza, other yeh forms
_KAF_FORMS = "كکڪ"
_HEH_FORMS = "ہەھۀة"
_ALEF_FORMS = "أإآٱ"

_KEY_FOLD_FA = str.maketrans(
    {**dict.fromkeys(_YEH_FORMS, "ی"), **dict.fromkeys(_KAF_FORMS, "ک"), **dict.fromkeys(_HEH_FORMS, "ه")}
    | dict.fromkeys(_ALEF_FORMS, "ا")
    | {"ؤ": "و", "ء": None}
)
_KEY_FOLD_AR = str.maketrans(
    {**dict.fromkeys(_YEH_FORMS, "ي"), **dict.fromkeys(_KAF_FORMS, "ك"), **dict.fromkeys(_HEH_FORMS, "ه")}
    | dict.fromkeys(_ALEF_FORMS, "ا")
    | {"ؤ": "و", "ء": None}
)
_DROP = set(BIDI_CONTROLS) | set(INVISIBLES) | DIACRITICS | {TATWEEL}
_REMOVED_PUNCT = set(".'’‘`ʿʾ")


def _strip_latin_accents(text: str) -> str:
    out = []
    for ch in text:
        if "LATIN" in unicodedata.name(ch, ""):
            base = unicodedata.normalize("NFKD", ch)
            out.append("".join(c for c in base if not unicodedata.combining(c)))
        else:
            out.append(ch)
    return "".join(out)


def match_key_flags(text: str, lang: Lang | str | None = None) -> tuple[str, list[str]]:
    """match_key plus flags saying what was folded (half_space_removed, lookalike_characters ...)."""
    flags: list[str] = []
    if ZWNJ in text:
        flags.append("half_space_removed")
    if any(ch in BIDI_CONTROLS for ch in text):
        flags.append("bidi_stripped")
    flags += [f for f in digit_flags(text) if f == "mixed_digit_sets"]
    t = unicodedata.normalize("NFKC", text)
    t = "".join(ch for ch in t if ch not in _DROP)
    t = t.translate(DIGIT_MAP)
    is_ar = str(lang) == "ar" if lang is not None else False
    folded = t.translate(_KEY_FOLD_AR if is_ar else _KEY_FOLD_FA)
    if any(ch in "يىك" for ch in t) and any(ch in "یک" for ch in t):
        flags.append("lookalike_characters")
    t = _strip_latin_accents(folded).casefold()
    out = []
    for ch in t:
        if ch in _REMOVED_PUNCT:
            continue
        cat = unicodedata.category(ch)
        if ch in SPACES or cat[0] in "PSZC":
            out.append(" ")
        else:
            out.append(ch)
    return " ".join("".join(out).split()), flags


def match_key(text: str, lang: Lang | str | None = None) -> str:
    """Folded key for matching; never stored in place of the text. See the module docstring."""
    return match_key_flags(text, lang)[0]


# ---------------------------------------------------------------------------
# Script detection
# ---------------------------------------------------------------------------

_FA_STRONG = set("پچژگ")
_FA_WEAK = set("یکۀ") | set(PERSIAN_DIGITS)
_AR_STRONG = set("ةىإ")
_AR_WEAK = set("يك") | set(ARABIC_DIGITS)


def _is_arabic_letter(ch: str) -> bool:
    cp = ord(ch)
    in_block = (
        0x0600 <= cp <= 0x06FF or 0x0750 <= cp <= 0x077F or 0xFB50 <= cp <= 0xFDFF or 0xFE70 <= cp <= 0xFEFF
    )
    return in_block and ch.isalpha()


def _is_latin_letter(ch: str) -> bool:
    return ch.isalpha() and "LATIN" in unicodedata.name(ch, "")


class ScriptReport:
    """Letter counts behind detect_script. ``decided`` is False for Arabic-script text with no letter
    that tells Persian from Arabic (detect_script then says arabic, meaning the script)."""

    __slots__ = ("arabic_score", "arabic_script", "decided", "latin", "persian_score", "script")

    def __init__(self, text: str) -> None:
        t = unicodedata.normalize("NFKC", text)
        self.latin = sum(1 for ch in t if _is_latin_letter(ch))
        self.arabic_script = sum(1 for ch in t if _is_arabic_letter(ch))
        self.persian_score = 3 * sum(ch in _FA_STRONG for ch in t) + sum(ch in _FA_WEAK for ch in t)
        self.arabic_score = 3 * sum(ch in _AR_STRONG for ch in t) + sum(ch in _AR_WEAK for ch in t)
        self.decided = True
        self.script = self._decide()

    def _decide(self) -> Script:
        total = self.latin + self.arabic_script
        if total == 0:
            return Script.none
        if self.latin and self.arabic_script and min(self.latin, self.arabic_script) / total >= 0.2:
            return Script.mixed
        if self.latin > self.arabic_script:
            return Script.latin
        fa, ar = self.persian_score, self.arabic_score
        if fa and ar:
            if fa >= 2 * ar:
                return Script.persian
            if ar >= 2 * fa:
                return Script.arabic
            return Script.mixed
        if fa:
            return Script.persian
        if ar:
            return Script.arabic
        self.decided = False
        return Script.arabic


def script_report(text: str) -> ScriptReport:
    """Letter counts and the decision of detect_script."""
    return ScriptReport(text)


def detect_script(text: str) -> Script:
    """Dominant script: latin, persian, arabic, mixed (two scripts, or Persian and Arabic letters in
    comparable amounts) or none (no letters)."""
    return ScriptReport(text).script


# ---------------------------------------------------------------------------
# Lookalikes
# ---------------------------------------------------------------------------

# Cyrillic and Greek letters that render like Latin ones.
_HOMOGLYPHS = str.maketrans(
    {
        "а": "a",
        "е": "e",
        "о": "o",
        "р": "p",
        "с": "c",
        "у": "y",
        "х": "x",
        "і": "i",
        "ј": "j",
        "ѕ": "s",
        "А": "A",
        "В": "B",
        "Е": "E",
        "К": "K",
        "М": "M",
        "Н": "H",
        "О": "O",
        "Р": "P",
        "С": "C",
        "Т": "T",
        "Х": "X",
        "Ι": "I",
        "Α": "A",
        "Β": "B",
        "Ε": "E",
        "Ζ": "Z",
        "Η": "H",
        "Κ": "K",
        "Μ": "M",
        "Ν": "N",
        "Ο": "O",
        "Ρ": "P",
        "Τ": "T",
        "Υ": "Y",
        "Χ": "X",
        "ο": "o",
    }
)
_YEH_LOOK = "يىی"
_KAF_LOOK = "كک"
_HEH_LOOK = "ہەھ"


def _fold_yeh(t: str) -> str:
    return t.translate(str.maketrans(dict.fromkeys(_YEH_LOOK, "ی")))


def _fold_kaf(t: str) -> str:
    return t.translate(str.maketrans(dict.fromkeys(_KAF_LOOK, "ک")))


def _fold_heh(t: str) -> str:
    return t.translate(str.maketrans(dict.fromkeys(_HEH_LOOK, "ه")))


def _fold_digits(t: str) -> str:
    return t.translate(DIGIT_MAP)


def _fold_invisible(t: str) -> str:
    return "".join(ch for ch in t if ch not in BIDI_CONTROLS and ch not in INVISIBLES)


def _fold_tatweel(t: str) -> str:
    return t.replace(TATWEEL, "")


def _fold_homoglyph(t: str) -> str:
    return t.translate(_HOMOGLYPHS)


def _fold_space(t: str) -> str:
    return " ".join("".join(" " if ch in SPACES else ch for ch in t).split())


def _fold_forms(t: str) -> str:
    """Arabic presentation forms and full-width Latin to their base letters (NFKC on those only)."""
    out = []
    for ch in t:
        cp = ord(ch)
        if 0xFB50 <= cp <= 0xFDFF or 0xFE70 <= cp <= 0xFEFF or 0xFF01 <= cp <= 0xFF5E:
            out.append(unicodedata.normalize("NFKC", ch))
        else:
            out.append(ch)
    return "".join(out)


_LOOKALIKE_FOLDS = (
    ("presentation_forms", _fold_forms),
    ("invisible_characters", _fold_invisible),
    ("tatweel", _fold_tatweel),
    ("yeh_variant", _fold_yeh),
    ("kaf_variant", _fold_kaf),
    ("heh_variant", _fold_heh),
    ("digit_set", _fold_digits),
    ("homoglyph", _fold_homoglyph),
    ("whitespace", _fold_space),
)


def _skeleton(t: str, skip: str | None = None) -> str:
    for name, fn in _LOOKALIKE_FOLDS:
        if name != skip:
            t = fn(t)
    return t


def looks_identical(a: str, b: str) -> bool:
    """True when a != b but they render alike (ي/ی, ك/ک, digit sets, invisible characters ...)."""
    return a != b and _skeleton(a) == _skeleton(b)


def lookalike_differences(a: str, b: str) -> list[str]:
    """Which lookalike categories separate a and b; empty when they are equal or look different."""
    if not looks_identical(a, b):
        return []
    return [name for name, _ in _LOOKALIKE_FOLDS if _skeleton(a, skip=name) != _skeleton(b, skip=name)]


def text_flags(text: str) -> list[str]:
    """Flags for one stored string that will break lookups: lookalike_characters (Arabic and Persian
    yeh/kaf in one string, or the other language's letters in Persian/Arabic text), mixed_digit_sets,
    invisible_characters (direction controls, zero-width spaces; the half-space is legitimate),
    homoglyph (Cyrillic/Greek inside Latin text), presentation_forms, tatweel, outer_whitespace."""
    flags: list[str] = []
    has_ar = any(ch in "يك" for ch in text)
    has_fa = any(ch in "یک" for ch in text)
    script = detect_script(text)
    if (has_ar and has_fa) or (script == Script.persian and has_ar) or (script == Script.arabic and has_fa):
        flags.append("lookalike_characters")
    flags += [f for f in digit_flags(text) if f == "mixed_digit_sets"]
    if any(ch in BIDI_CONTROLS or (ch in INVISIBLES and ch != ZWNJ) for ch in text):
        flags.append("invisible_characters")
    if _fold_homoglyph(text) != text and any(_is_latin_letter(ch) for ch in text):
        flags.append("homoglyph")
    if _fold_forms(text) != text:
        flags.append("presentation_forms")
    if TATWEEL in text:
        flags.append("tatweel")
    if text != text.strip():
        flags.append("outer_whitespace")
    return flags
