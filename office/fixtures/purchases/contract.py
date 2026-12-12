"""Converters from the generator's internal records to P00 contract shapes (office/contracts, v1):
CellValue, RuleViolation, Rule, WorkbookModel parts, ImpactReport, ModelDiff, ops.

Identifiers follow the contract patterns with fixed fixture values (fil_purchases, mv_purchases_v6,
dsk_fixture, ...). Timestamps are fixed so output stays deterministic.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from ooxml import XlError, col_index, col_letter, parse_ref
from locale_text import from_serial

DESK = "dsk_fixture"
TS = "2026-01-01T00:00:00Z"
FILE_IDS = {"Purchases.xlsx": "fil_purchases", "خرید.xlsx": "fil_purchases_fa", "مشتريات.xlsx": "fil_purchases_ar",
            "Logistics.xlsx": "fil_logistics"}
TABLE_IDS = {"tblLines": "po_lines", "tblPO": "po", "tblFX": "fx"}


def tid(table: str) -> str:
    return TABLE_IDS.get(table, table.lower())


def cid(col: str) -> str:
    return col.lower()


def dec(x: float | int) -> str:
    d = Decimal(repr(float(x))) if isinstance(x, float) else Decimal(int(x))
    s = format(d.normalize(), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def cv(v: Any) -> dict:
    """Internal value -> CellValue."""
    if v is None or v == "":
        return {"type": "empty"}
    if isinstance(v, dict) and "date_serial" in v:
        n = v["date_serial"]
        return {"type": "date", "value": from_serial(int(n)).isoformat(), "serial": dec(n)}
    if isinstance(v, dict) and "error" in v:
        return {"type": "error", "value": v["error"]}
    if isinstance(v, XlError):
        return {"type": "error", "value": str(v)}
    if isinstance(v, bool):
        return {"type": "bool", "value": v}
    if isinstance(v, (int, float)):
        return {"type": "number", "value": dec(v)}
    return {"type": "text", "value": str(v)}


def addr(sheet: str, cell: str, file_id: str | None = None) -> dict:
    a = {"sheet": sheet, "cell": cell}
    if file_id:
        a["file_id"] = file_id
    return a


def split_cell(name: str) -> tuple[str, str]:
    sheet, cell = name.rsplit("!", 1)
    if sheet.startswith("'"):
        sheet = sheet[1:-1].replace("''", "'")
    return sheet, cell


def row_key(k: Any) -> dict:
    if isinstance(k, dict):
        return {cid(a): b for a, b in k.items()}
    return {"key": k}


def violation(e: dict, key_cols: list[str] | None = None) -> dict:
    rk = e.get("key")
    if isinstance(rk, dict):
        rk = {cid(a): b for a, b in rk.items()}
    elif key_cols and len(key_cols) == 1:
        rk = {cid(key_cols[0]): rk}
    else:
        rk = {"key": rk}
    v = {"table_id": tid(e["table"]), "row_key": rk, "row": e["row"],
         "cells": [addr(*split_cell(c)) for c in e["cells"]]}
    if "expected" in e:
        v["expected"] = cv(e["expected"])
        v["actual"] = cv(e["actual"])
    if e.get("note"):
        v["detail"] = {"key": "fixture.note", "params": {"text": e["note"]}}
    return v


SOURCE = {"formula": "formula", "data": "data_fit", "history": "version_history",
          "validation_list+data": "validation_list", "formula+data": "formula", "formula+label": "label",
          "data+validation_list": "validation_list", "formula+data_fit": "formula"}


def tol(t: dict | None) -> dict | None:
    if not t:
        return None
    return {"absolute": dec(t["abs"]), "relative": "0"}


def expr_slug(expr: str, cols: list[str]) -> str:
    out = expr
    for c in sorted(cols, key=len, reverse=True):
        out = re.sub(rf"\b{re.escape(c)}\b", cid(c), out)
    return out


def rule_obj(r: dict, file_id: str, keys: dict[str, list[str]], tables_cols: dict[str, list[str]],
             sheet_of: dict[str, str]) -> dict:
    """Internal rule result -> contract Rule (discriminated by kind)."""
    kind = r["kind"]
    t = r["table"]
    base = {"id": "rul_" + r["id"].lower(), "file_ids": [file_id], "status": r.get("status", "inferred"),
            "support": r["support"], "exceptions": [violation(e, keys.get(e["table"])) for e in r["exceptions"]],
            "exception_count": len(r["exceptions"]),
            "source": {"kind": SOURCE.get(r["source"], "data_fit"), "detail": r["source"]},
            "template": {"key": f"rule.{kind}", "params": {"expression": r["expression"]}},
            "text": {"en": r["expression"], "fa": None, "ar": None},
            "confidence": round(r["support"]["held"] / max(1, r["support"]["tested"]), 6),
            "kind": kind}
    cols = r["columns"]
    allc = tables_cols.get(t, [])
    if kind == "row_arithmetic":
        lhs, rhs = r["expression"].split("==")
        base.update(table_id=tid(t), target_column=cid(cols[0]), expression=expr_slug(r["expression"], allc + ["VATRate"]))
        if r.get("tolerance"):
            base["tolerance"] = tol(r["tolerance"])
    elif kind == "formula_uniformity":
        base.update(table_id=tid(t), column_id=cid(cols[0]), formula_r1c1=r["formula_r1c1"])
    elif kind == "running_balance":
        base.update(table_id=tid(t), balance_column=cid(cols[0]),
                    expression="balance_aed == prev(balance_aed) + debit_aed - credit_aed",
                    partition_by=[cid(c) for c in r.get("group_by", [])], order_by=[], opening_balance="0",
                    tolerance=tol(r.get("tolerance")))
    elif kind == "cross_equality":
        base.update(left=r["left"], right=r["right"])
        if r.get("tolerance"):
            base["tolerance"] = tol(r["tolerance"])
    elif kind == "check_cell":
        s, c = split_cell(r["expression"].split(" ")[0])
        base.update(cell=addr(s, c), expected={"type": "number", "value": "0"},
                    tolerance={"absolute": "0.005", "relative": "0"})
    elif kind == "total_coverage":
        sk, rr, cc = r["total_cell"]
        base.update(total=addr(sheet_of[sk], f"{col_letter(cc)}{rr}"), table_id=tid(t), column_id=cid(cols[0]),
                    function="sum")
    elif kind == "unique":
        base.update(table_id=tid(t), columns=[cid(c) for c in cols], match="exact")
    elif kind == "sequence":
        base.update(table_id=tid(t), column_id=cid(cols[0]), order="strictly_increasing", gaps_allowed=False,
                    pattern=r"^PO-2025-\d{4}$")
    elif kind == "referential":
        to = r["to"]
        base.update(table_id=tid(t), columns=[cid(c) for c in cols],
                    target={"file_id": file_id, "table_id": tid(to["table"]), "column_ids": [cid(to["column"])]},
                    match="exact")
    elif kind == "date_order":
        base.update(table_id=tid(t), columns=[cid(c) for c in cols], allow_equal=True, skip_empty=True)
    elif kind == "status_domain":
        base.update(table_id=tid(t), column_id=cid(cols[0]), values=r["domain"], match="exact")
    elif kind == "status_transition":
        states = r["order"] + [s for s in r.get("terminal", []) if s not in r["order"]]
        base.update(table_id=tid(t), column_id=cid(cols[0]), key_columns=[cid(c) for c in keys[t]], states=states,
                    allowed=r["allowed"], allow_unchanged=True)
    elif kind == "unit_consistency":
        base.update(table_id=tid(t), column_ids=[cid(c) for c in r.get("unit_columns", {}) if c != "Currency"],
                    selector_column=cid(cols[0]))
    elif kind == "required":
        base.update(table_id=tid(t), columns=[cid(c) for c in cols])
        if r.get("condition"):
            k, v = next(iter(r["condition"].items()))
            base["when"] = f"{cid(k)} == '{v}'"
    else:
        raise ValueError(kind)
    return base


# ------------------------------------------------------------------ R1C1

_A1 = re.compile(r"(?<![A-Za-z0-9_.\]])(\$?)([A-Z]{1,3})(\$?)([1-9][0-9]{0,6})(?![0-9(A-Za-z_])")
_COL = re.compile(r"(?<![A-Za-z0-9_.\]])(\$?)([A-Z]{1,3}):(\$?)([A-Z]{1,3})(?![0-9(A-Za-z_])")


def to_r1c1(formula: str, anchor: str) -> str:
    """Relative A1 references -> R1C1 relative to the anchor cell. Text in quotes and structured
    references in brackets are left untouched."""
    ar, ac = parse_ref(anchor)
    out = []
    i = 0
    seg = ""

    def conv(s: str) -> str:
        def cell(m):
            cabs, col, rabs, row = m.group(1), m.group(2), m.group(3), int(m.group(4))
            c = col_index(col)
            rs = f"R{row}" if rabs else ("R" if row == ar else f"R[{row - ar}]")
            cs = f"C{c}" if cabs else ("C" if c == ac else f"C[{c - ac}]")
            return rs + cs

        def whole(m):
            a, b = col_index(m.group(2)), col_index(m.group(4))
            fa = f"C{a}" if m.group(1) else ("C" if a == ac else f"C[{a - ac}]")
            fb = f"C{b}" if m.group(3) else ("C" if b == ac else f"C[{b - ac}]")
            return fa if fa == fb else f"{fa}:{fb}"
        return _A1.sub(cell, _COL.sub(whole, s))

    depth = 0
    while i < len(formula):
        ch = formula[i]
        if ch == '"' and depth == 0:
            j = formula.index('"', i + 1)
            while j + 1 < len(formula) and formula[j + 1] == '"':
                j = formula.index('"', j + 2)
            out.append(conv(seg))
            seg = ""
            out.append(formula[i:j + 1])
            i = j + 1
            continue
        if ch == "'" and depth == 0:
            j = formula.index("'", i + 1)
            out.append(conv(seg))
            seg = ""
            out.append(formula[i:j + 1])
            i = j + 1
            continue
        if ch == "[":
            if depth == 0:
                out.append(conv(seg))
                seg = ""
            depth += 1
            out.append(ch)
            i += 1
            continue
        if ch == "]":
            depth -= 1
            out.append(ch)
            i += 1
            continue
        if depth:
            out.append(ch)
        else:
            seg += ch
        i += 1
    out.append(conv(seg))
    return "=" + "".join(out)
