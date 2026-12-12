"""Small matching helpers for desk work in pandas: normalised keys and amount tolerance.

    import sys; sys.path.insert(0, "/mnt/memory/skills/.packs/forge/desk/scripts")
    from deskmatch import norm_key, parse_amount, amounts_match, match_frames

They only compare. A match is a lead to check against the workbook model and the documents, not evidence:
every value you propose still needs its own citation.
"""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation

# Persian (U+06F0-U+06F9) and Arabic-Indic (U+0660-U+0669) digits to ASCII; Arabic yeh and kaf to the Persian
# letters; Arabic decimal and thousands separators to . and ,
_FOLD = str.maketrans(
    {**{chr(0x06F0 + i): str(i) for i in range(10)}, **{chr(0x0660 + i): str(i) for i in range(10)},
     "ي": "ی", "ى": "ی", "ك": "ک", "٫": ".", "٬": ",", "،": ","}
)
# tatweel, zero-width characters and bidi marks carry no meaning in a key or an amount
_INVISIBLE = re.compile("[ـ​-‏‪-‮⁦-⁩﻿]")


def _fold(text: str) -> str:
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text).translate(_FOLD))


def norm_key(value) -> str:
    """A key for matching: digits folded to ASCII, ي/ى→ی and ك→ک, case folded, only letters and digits kept.

    "INV-۰۰۱۲", "inv 0012" and "Inv/٠٠١٢" all become "inv0012". None and blank become "".
    Leading zeros are kept: 012 and 12 are different keys.
    """
    if value is None or (isinstance(value, float) and value != value):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # 1205.0 read from a sheet is the key 1205
    text = _fold(str(value)).casefold()
    return "".join(ch for ch in text if unicodedata.category(ch)[0] in "LN")


def parse_amount(value) -> Decimal | None:
    """An amount as an exact Decimal, or None when it is not one.

    Reads Persian and Arabic digits, the separators , ٬ and spaces, ٫ or . as the decimal point, and (1,200),
    1,200- or -1,200 as negative. A float is taken as written (str), so 0.1 stays 0.1.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(str(value)) if value == value and abs(value) != float("inf") else None
    text = _fold(str(value)).strip().replace("−", "-")
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1].strip()
    if text.endswith("-"):
        negative, text = not negative, text[:-1].strip()
    if text.startswith("-"):
        negative, text = not negative, text[1:].strip()
    text = re.sub(r"[,\s]", "", text)
    if not re.fullmatch(r"\d+(\.\d+)?", text):
        return None
    try:
        d = Decimal(text)
    except InvalidOperation:
        return None
    return -d if negative else d


def amounts_match(a, b, abs_tol="0", rel_tol="0") -> bool:
    """Whether two amounts agree within abs_tol (same units) or rel_tol (a fraction of the larger one).

    Unreadable amounts never match. Tolerances are strings or Decimals: amounts_match(x, y, abs_tol="1").
    """
    x, y = parse_amount(a), parse_amount(b)
    if x is None or y is None:
        return False
    diff = abs(x - y)
    return diff <= Decimal(abs_tol) or diff <= Decimal(rel_tol) * max(abs(x), abs(y))


def match_frames(left, right, left_key: str, right_key: str, left_amount: str | None = None, right_amount: str | None = None, abs_tol="0", rel_tol="0"):
    """Match two DataFrames on normalised keys, one row per key, and compare amounts if both columns are given.

    Returns a DataFrame with key, status, left_rows and right_rows (original index labels), left_amount,
    right_amount and difference. status is one of:
      matched          one row each side, amounts agree (or no amounts compared)
      amount_mismatch  one row each side, amounts differ beyond the tolerance or are unreadable
      left_only        the key is only on the left
      right_only       the key is only on the right
      duplicate        the key is on more than one row of a side: settle it by hand, never pick one
    Rows with a blank key are reported as status blank_key, one per row.
    """
    import pandas as pd

    def side(df, key, amount):
        out = pd.DataFrame({"key": df[key].map(norm_key), "row": df.index})
        out["amount"] = df[amount].map(parse_amount) if amount else None
        return out

    lsd, rsd = side(left, left_key, left_amount), side(right, right_key, right_amount)
    compare = bool(left_amount and right_amount)
    rows = []
    for name, sd in (("left", lsd), ("right", rsd)):
        for r in sd[sd["key"] == ""].itertuples():
            rows.append({"key": "", "status": "blank_key", "left_rows": [r.row] if name == "left" else [], "right_rows": [r.row] if name == "right" else [], "left_amount": r.amount if name == "left" else None, "right_amount": r.amount if name == "right" else None, "difference": None})
    lg = {k: g for k, g in lsd[lsd["key"] != ""].groupby("key", sort=False)}
    rg = {k: g for k, g in rsd[rsd["key"] != ""].groupby("key", sort=False)}
    for key in list(lg) + [k for k in rg if k not in lg]:
        lrows, rrows = lg.get(key), rg.get(key)
        rec = {"key": key, "left_rows": [] if lrows is None else list(lrows["row"]), "right_rows": [] if rrows is None else list(rrows["row"]), "left_amount": None, "right_amount": None, "difference": None}
        if len(rec["left_rows"]) > 1 or len(rec["right_rows"]) > 1:
            rec["status"] = "duplicate"
        elif not rec["right_rows"]:
            rec["status"], rec["left_amount"] = "left_only", lrows["amount"].iloc[0]
        elif not rec["left_rows"]:
            rec["status"], rec["right_amount"] = "right_only", rrows["amount"].iloc[0]
        else:
            la, ra = lrows["amount"].iloc[0], rrows["amount"].iloc[0]
            rec["left_amount"], rec["right_amount"] = la, ra
            if not compare:
                rec["status"] = "matched"
            else:
                rec["difference"] = la - ra if la is not None and ra is not None else None
                rec["status"] = "matched" if amounts_match(la, ra, abs_tol, rel_tol) else "amount_mismatch"
        rows.append(rec)
    return pd.DataFrame(rows, columns=["key", "status", "left_rows", "right_rows", "left_amount", "right_amount", "difference"])
