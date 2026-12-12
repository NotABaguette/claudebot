"""Expected model, rules, links and dependency analysis computed from built books.

Rule checks here are a reference implementation for fixture expectations only: each rule's
support and exceptions are computed over the workbook's values (not copied by hand), so the
manifest and the files cannot drift apart.
"""

from __future__ import annotations

import re
from typing import Any

from ooxml import XlError, col_letter, quote_sheet, ref
from build import COLS, LOG_SHEETS, MAXROW, SHEETS, VARIANTS, Book, Ref
from dataset import INCOTERMS, PO_STATUSES, SHIP_STATUSES

TOL = 1e-9


def close(a, b, abs_tol: float = 0.0) -> bool:
    if isinstance(a, XlError) or isinstance(b, XlError) or a is None or b is None:
        return False
    return abs(a - b) <= max(abs_tol, TOL * max(1.0, abs(a), abs(b)))


# ------------------------------------------------------------------ table views

def rows(book: Book, table: str) -> list[dict]:
    t = book.tables[table]
    out = []
    ci = {c: i + 1 for i, c in enumerate(t.columns)}
    for r in range(t.first_row + 1, t.last_row + 1):
        d = {c: book.get(t.sheet, r, ci[c]) for c in t.columns}
        d["_row"] = r
        out.append(d)
    return out


def col_of(book: Book, table: str, col: str) -> int:
    return book.tables[table].columns.index(col) + 1


def cell_name(book: Book, sheet: str, r: int, c: int) -> str:
    return f"{quote_sheet(book.display[sheet])}!{ref(r, c)}"


def key_of(row: dict, key: list[str]) -> Any:
    return row[key[0]] if len(key) == 1 else {k: row[k] for k in key}


# ------------------------------------------------------------------ rules

PO_ORDER = ["Draft", "Approved", "Ordered", "Shipped", "Received", "Closed"]


def allowed_po_transition(a: str, b: str) -> bool:
    if a == b:
        return True
    if b == "Cancelled":
        return a in ("Draft", "Approved")
    if a in ("Cancelled", "Closed"):
        return False
    return a in PO_ORDER and b in PO_ORDER and PO_ORDER.index(b) > PO_ORDER.index(a)


def allowed_ship_transition(a: str, b: str) -> bool:
    return a == b or SHIP_STATUSES.index(b) > SHIP_STATUSES.index(a)


def check_rules(book: Book) -> list[dict]:
    """All rules of the Purchases model with support and exceptions (canonical names, en values)."""
    out: list[dict] = []
    V = VARIANTS[book.variant]
    inv_po_status = {v: k for k, v in V["po_status"].items()}
    inv_ship_status = {v: k for k, v in V["ship_status"].items()}

    def rule(rid, kind, table, columns, expression, source, tested, exceptions, tolerance=None, extra=None):
        r = {"id": rid, "kind": kind, "table": table, "columns": columns, "expression": expression,
             "tolerance": tolerance, "source": source, "status": "inferred",
             "support": {"held": tested - len({_ek(e) for e in exceptions}), "tested": tested},
             "exceptions": exceptions}
        if extra:
            r.update(extra)
        out.append(r)

    def exc(table, row, cols_, expected=None, actual=None, note=None):
        t = book.tables[table]
        e = {"table": table, "key": key_of(row, t.key), "row": row["_row"],
             "cells": [cell_name(book, t.sheet, row["_row"], col_of(book, table, c)) for c in cols_]}
        if expected is not None or actual is not None:
            e["expected"] = _j(expected)
            e["actual"] = _j(actual)
        if note:
            e["note"] = note
        return e

    L = rows(book, "tblLines")
    P = rows(book, "tblPO")
    S = rows(book, "Shipments")
    I = rows(book, "Invoices")
    E = rows(book, "Payments")
    SU = rows(book, "Suppliers")
    IT = rows(book, "Items")
    CA = rows(book, "Categories")
    FXR = rows(book, "tblFX")
    SM = rows(book, "Summary")
    sup_codes = {s["Code"] for s in SU}
    sup_cur = {s["Code"]: s["Currency"] for s in SU}
    po_by = {p["PO_No"]: p for p in P}

    # row arithmetic ----------------------------------------------------
    rule("R01", "row_arithmetic", "tblLines", ["Amount", "Quantity", "Unit_Price"], "Amount == Quantity * Unit_Price",
         "formula", len(L), [exc("tblLines", l, ["Amount"], l["Quantity"] * l["Unit_Price"], l["Amount"])
                             for l in L if not close(l["Amount"], l["Quantity"] * l["Unit_Price"])])
    rule("R02", "row_arithmetic", "tblLines", ["Amount_AED", "Amount", "Rate"], "Amount_AED == Amount * Rate",
         "formula", len(L), [exc("tblLines", l, ["Amount_AED"], l["Amount"] * l["Rate"], l["Amount_AED"])
                             for l in L if not close(l["Amount_AED"], l["Amount"] * l["Rate"])])
    rule("R10", "row_arithmetic", "Invoices", ["Total", "Net", "VAT"], "Total == Net + VAT", "data", len(I),
         [exc("Invoices", v, ["Total"], round(v["Net"] + v["VAT"], 2), v["Total"])
          for v in I if not close(v["Total"], v["Net"] + v["VAT"], 0.005)], {"abs": 0.005})
    rule("R11", "row_arithmetic", "Invoices", ["VAT", "Net"], "VAT == Net * VATRate", "data", len(I),
         [exc("Invoices", v, ["VAT"], v["Net"] * 0.05, v["VAT"]) for v in I
          if not close(v["VAT"], v["Net"] * 0.05, 0.5)], {"abs": 0.5},
         {"note": "VATRate is the defined name (0.05); VAT is rounded to 2 places, or to whole Rial/Toman"})
    rule("R12", "row_arithmetic", "Invoices", ["Total_AED", "Total", "Rate"], "Total_AED == Total * Rate", "formula",
         len(I), [exc("Invoices", v, ["Total_AED"], v["Total"] * v["Rate"], v["Total_AED"])
                  for v in I if not close(v["Total_AED"], v["Total"] * v["Rate"])])

    # formula uniformity: every formula region with one relative formula per data row --------
    uni = [("U01", "tblLines", "Amount", "PO_Lines.Amount"), ("U02", "tblLines", "Rate", "PO_Lines.Rate"),
           ("U03", "tblLines", "Amount_AED", "PO_Lines.Amount_AED"), ("U04", "tblPO", "Lines", "PO.Lines"),
           ("U05", "tblPO", "Total_AED", "PO.Total_AED"), ("U06", "Items", "GL_Account", "Items.GL_Account"),
           ("U07", "Invoices", "Rate", "Invoices.Rate"), ("U08", "Invoices", "Total_AED", "Invoices.Total_AED"),
           ("U09", "Payments", "Debit_AED", "Payments.Debit_AED"),
           ("U10", "Payments", "Balance_AED", "Payments.Balance_AED")]
    for rid, table, col, region in uni:
        t = book.tables[table]
        c = col_of(book, table, col)
        excs = []
        n = 0
        for row in rows(book, table):
            n += 1
            rec = book.cells.get((t.sheet, row["_row"], c))
            if rec is None or rec.formula is None or rec.region != region:
                excs.append(exc(table, row, [col], "formula", "constant" if rec else "empty",
                                "value typed over a calculated cell"))
        rule(rid, "formula_uniformity", table, [col], f"every row of {col} carries the region formula ({region})",
             "formula", n, excs)

    # running balance ---------------------------------------------------
    excs = []
    prev: dict[str, float] = {}
    for e in E:
        exp = prev.get(e["Supplier"], 0.0) + _n(e["Debit_AED"]) - _n(e["Credit_AED"])
        if not close(e["Balance_AED"], exp, 0.005):
            excs.append(exc("Payments", e, ["Balance_AED"], exp, e["Balance_AED"]))
        prev[e["Supplier"]] = _n(e["Balance_AED"])
    rule("R20", "running_balance", "Payments", ["Balance_AED", "Debit_AED", "Credit_AED"],
         "Balance_AED == previous Balance_AED of the same Supplier (0 for its first row) + Debit_AED - Credit_AED",
         "formula+data", len(E), excs, {"abs": 0.005}, {"group_by": ["Supplier"], "order": "row"})

    # cross-sheet equality ------------------------------------------------
    by_sup_lines: dict[str, float] = {}
    for l in L:
        by_sup_lines[l["Supplier"]] = by_sup_lines.get(l["Supplier"], 0.0) + _n(l["Amount_AED"])
    rule("R21", "cross_equality", "Summary", ["Ordered_AED"],
         "Summary.Ordered_AED[Code] == SUM(tblLines.Amount_AED where Supplier == Code)", "formula", len(SM),
         [exc("Summary", s, ["Ordered_AED"], by_sup_lines.get(s["Code"], 0.0), s["Ordered_AED"]) for s in SM
          if not close(s["Ordered_AED"], by_sup_lines.get(s["Code"], 0.0), 0.005)])
    po_amount: dict[str, float] = {}
    for l in L:
        po_amount[l["PO_No"]] = po_amount.get(l["PO_No"], 0.0) + _n(l["Amount"])
    rule("R22", "cross_equality", "Invoices", ["Net"],
         "Invoices.Net == SUM(tblLines.Amount where PO_No == Invoices.PO_No)", "data", len(I),
         [exc("Invoices", v, ["Net"], round(po_amount.get(v["PO_No"], 0.0), 2), v["Net"]) for v in I
          if not close(v["Net"], po_amount.get(v["PO_No"], 0.0), 0.01)], {"abs": 0.01})
    debit_by: dict[str, float] = {}
    for e in E:
        debit_by[e["Supplier"]] = debit_by.get(e["Supplier"], 0.0) + _n(e["Debit_AED"])
    rule("R23", "cross_equality", "Summary", ["Invoiced_AED"],
         "Summary.Invoiced_AED[Code] == SUM(Payments.Debit_AED where Supplier == Code)", "data", len(SM),
         [exc("Summary", s, ["Invoiced_AED"], debit_by.get(s["Code"], 0.0), s["Invoiced_AED"]) for s in SM
          if not close(s["Invoiced_AED"], debit_by.get(s["Code"], 0.0), 0.01)], {"abs": 0.01})
    rule("R24", "cross_equality", "tblLines", ["Supplier"], "tblLines.Supplier == tblPO.Supplier of the line's PO_No",
         "data", len(L), [exc("tblLines", l, ["Supplier"], po_by[l["PO_No"]]["Supplier"] if l["PO_No"] in po_by
                              else None, l["Supplier"]) for l in L
                          if l["PO_No"] not in po_by or po_by[l["PO_No"]]["Supplier"] != l["Supplier"]])
    rule("R25", "unit_consistency", "tblLines", ["Currency"], "tblLines.Currency == Suppliers.Currency of Supplier",
         "data", len(L), [exc("tblLines", l, ["Currency"], sup_cur.get(l["Supplier"]), l["Currency"]) for l in L
                          if sup_cur.get(l["Supplier"]) != l["Currency"]],
         extra={"unit_columns": {"Unit_Price": "Currency", "Amount": "Currency", "Amount_AED": "AED"}})
    rule("R26", "unit_consistency", "Invoices", ["Currency"], "Invoices.Currency == Suppliers.Currency of Supplier",
         "data", len(I), [exc("Invoices", v, ["Currency"], sup_cur.get(v["Supplier"]), v["Currency"]) for v in I
                          if sup_cur.get(v["Supplier"]) != v["Currency"]],
         extra={"unit_columns": {"Net": "Currency", "VAT": "Currency", "Total": "Currency", "Total_AED": "AED"}})

    # check cell and coverage -------------------------------------------------
    chk_row = book.extra["chk_row"]
    chk = book.get("Summary", chk_row, 3)
    rule("R30", "check_cell", "Summary", [], f"{cell_name(book, 'Summary', chk_row, 3)} == 0", "formula+label", 1,
         [] if close(chk, 0.0, 0.005) else [{"table": "Summary", "key": "check", "row": chk_row,
                                             "cells": [cell_name(book, 'Summary', chk_row, 3)],
                                             "expected": 0, "actual": _j(chk)}])
    tot_row = book.extra["tot_row"]
    sm_first, sm_last = book.tables["Summary"].first_row + 1, book.tables["Summary"].last_row
    for k, cname in zip("CDEFG", ["Ordered_AED", "Invoiced_AED", "Paid_AED", "Open_Commitment_AED", "Payable_AED"]):
        ccol = " ABCDEFG".index(k)
        rec = book.cells[("Summary", tot_row, ccol)]
        m = re.match(rf"SUM\({k}(\d+):{k}(\d+)\)", rec.formula)
        a, b = int(m.group(1)), int(m.group(2))
        excs = [exc("Summary", s, [cname], "covered", "not covered") for s in SM if not (a <= s["_row"] <= b)]
        rule(f"R31{k.lower()}", "total_coverage", "Summary", [cname],
             f"{cell_name(book, 'Summary', tot_row, ccol)} sums every {cname} row", "formula", len(SM), excs,
             extra={"total_cell": (book.extra and ("Summary", tot_row, ccol)), "function": "sum"})
    rec = book.cells[("Shipments", 1, 11)]
    m = re.match(r"SUM\(H(\d+):H(\d+)\)", rec.formula)
    a, b = int(m.group(1)), int(m.group(2))
    excs = [exc("Shipments", s, ["Freight_AED"], "covered by Shipments!K1", "not covered",
                f"total range {rec.formula} ends at row {b}") for s in S if not (a <= s["_row"] <= b)]
    rule("R32", "total_coverage", "Shipments", ["Freight_AED"],
         f"{cell_name(book, 'Shipments', 1, 11)} sums every Freight_AED row", "formula", len(S), excs,
         extra={"total_cell": ("Shipments", 1, 11), "function": "sum", "formula": "=" + rec.formula})

    # uniqueness and sequence ---------------------------------------------
    def unique(rid, table, cols_):
        seen: dict = {}
        rs = rows(book, table)
        for row in rs:
            k = tuple(row[c] for c in cols_)
            seen.setdefault(k, []).append(row)
        excs = []
        for k, rr in seen.items():
            if len(rr) > 1:
                for row in rr:
                    excs.append(exc(table, row, cols_, "unique", "duplicate",
                                    f"{'/'.join(map(str, k))} appears {len(rr)} times"))
        rule(rid, "unique", table, cols_, f"({', '.join(cols_)}) is unique", "data", len(rs), excs)

    unique("R40", "tblPO", ["PO_No"])
    unique("R41", "Invoices", ["Inv_No"])
    unique("R42", "Shipments", ["Ship_ID"])
    unique("R43", "Suppliers", ["Code"])
    unique("R44", "Items", ["Item_Code"])
    unique("R45", "tblLines", ["PO_No", "Line_No"])
    unique("R46", "Payments", ["Entry_No"])
    excs = []
    for i, p in enumerate(P):
        if p["PO_No"] != f"PO-2025-{i + 1:04d}":
            excs.append(exc("tblPO", p, ["PO_No"], f"PO-2025-{i + 1:04d}", p["PO_No"]))
    rule("R47", "sequence", "tblPO", ["PO_No"], "PO_No increases by 1 per row with no gaps (PO-2025-0001, ...)",
         "data", len(P), excs)

    # referential integrity ---------------------------------------------
    def refi(rid, table, col, to_table, to_col, where=None, lookalike=False, source="data"):
        keys = {r[to_col] for r in rows(book, to_table)}
        rs = [r for r in rows(book, table) if where is None or where(r)]
        excs = []
        for r in rs:
            if r[col] not in keys:
                note = None
                if lookalike:
                    near = [k for k in keys if _fold(k) == _fold(r[col])]
                    if near:
                        note = f"lookalike of existing key {near[0]!r} (Arabic/Persian yeh or kaf)"
                excs.append(exc(table, r, [col], "existing key", r[col], note))
        rule(rid, "referential", table, [col], f"{table}.{col} in {to_table}.{to_col}", source, len(rs), excs,
             extra={"to": {"table": to_table, "column": to_col}})

    refi("R50", "tblPO", "Supplier", "Suppliers", "Code", source="validation_list+data")
    refi("R51", "tblLines", "PO_No", "tblPO", "PO_No", source="formula+data")
    refi("R52", "tblLines", "Item_Code", "Items", "Item_Code")
    refi("R53", "tblLines", "Supplier", "Suppliers", "Code", source="formula+data")
    refi("R54", "Invoices", "PO_No", "tblPO", "PO_No")
    refi("R55", "Invoices", "Supplier", "Suppliers", "Code", source="formula+data")
    refi("R56", "Shipments", "PO_No", "tblPO", "PO_No")
    refi("R57", "Payments", "Reference", "Invoices", "Inv_No", where=lambda r: r["Type"] == "INV", source="formula")
    refi("R58", "Items", "Category", "Categories", "Category", lookalike=True, source="formula")
    refi("R59", "tblLines", "Currency", "tblFX", "Currency", source="formula")
    refi("R60", "Invoices", "Currency", "tblFX", "Currency", source="formula")
    refi("R61", "Payments", "Supplier", "Suppliers", "Code", source="formula+data")

    # date order --------------------------------------------------------
    excs = [exc("Shipments", s, ["Ship_Date", "Delivery_Date"], ("date", s["Delivery_Date"]), ("date", s["Ship_Date"]),
                "Ship_Date is after Delivery_Date")
            for s in S if s["Delivery_Date"] is not None and s["Ship_Date"] > s["Delivery_Date"]]
    rule("R70", "date_order", "Shipments", ["Ship_Date", "Delivery_Date"], "Ship_Date <= Delivery_Date", "data",
         sum(1 for s in S if s["Delivery_Date"] is not None), excs)
    # status domain ---------------------------------------------------------
    rule("R80", "status_domain", "tblPO", ["Status"], "Status in " + "|".join(V["po_status"][s] for s in PO_STATUSES),
         "data+validation_list", len(P),
         [exc("tblPO", p, ["Status"], "domain", p["Status"]) for p in P if p["Status"] not in inv_po_status],
         extra={"domain": [V["po_status"][s] for s in PO_STATUSES]})
    rule("R81", "status_domain", "Shipments", ["Status"],
         "Status in " + "|".join(V["ship_status"][s] for s in SHIP_STATUSES), "data+validation_list", len(S),
         [exc("Shipments", s, ["Status"], "domain", s["Status"]) for s in S if s["Status"] not in inv_ship_status],
         extra={"domain": [V["ship_status"][s] for s in SHIP_STATUSES]})
    if "Incoterm" in book.tables["tblPO"].columns:
        rule("R82", "status_domain", "tblPO", ["Incoterm"], "Incoterm in " + "|".join(INCOTERMS),
             "data+validation_list", len(P),
             [exc("tblPO", p, ["Incoterm"], "domain", p["Incoterm"]) for p in P if p["Incoterm"] not in INCOTERMS],
             extra={"domain": list(INCOTERMS)})

    # required fields -----------------------------------------------------
    req = ["PO_No", "Line_No", "Item_Code", "Supplier", "Quantity", "Unit_Price", "Currency"]
    rule("R90", "required", "tblLines", req, "all input columns are filled", "data", len(L),
         [exc("tblLines", l, [c for c in req if l[c] in (None, "")]) for l in L if any(l[c] in (None, "") for c in req)])
    deliv = [s for s in S if inv_ship_status.get(s["Status"]) == "Delivered"]
    rule("R91", "required", "Shipments", ["Delivery_Date"], "Delivery_Date is filled when Status is Delivered",
         "data", len(deliv), [exc("Shipments", s, ["Delivery_Date"]) for s in deliv if s["Delivery_Date"] is None],
         extra={"condition": {"Status": V["ship_status"]["Delivered"]}})
    req = ["Inv_No", "Inv_Date", "Supplier", "PO_No", "Currency", "Net", "VAT", "Total"]
    rule("R92", "required", "Invoices", req, "all input columns are filled", "data", len(I),
         [exc("Invoices", v, [c for c in req if v[c] in (None, "")]) for v in I if any(v[c] in (None, "") for c in req)])
    return out


def transition_rules(pairs_po: dict, pairs_ship: dict, n_changes_po: int, n_changes_ship: int, V: dict) -> list[dict]:
    def lst(pairs, m):
        return [{"from": m[a], "to": m[b], "count": n} for (a, b), n in sorted(pairs.items())]
    return [
        {"id": "R85", "kind": "status_transition", "table": "tblPO", "columns": ["Status"],
         "expression": "Status moves forward along " + " -> ".join(V["po_status"][s] for s in PO_ORDER) +
                       f"; {V['po_status']['Draft']} or {V['po_status']['Approved']} may move to "
                       f"{V['po_status']['Cancelled']}; never backwards",
         "source": "history", "status": "inferred", "tolerance": None,
         "support": {"held": n_changes_po, "tested": n_changes_po}, "exceptions": [],
         "observed": lst(pairs_po, V["po_status"]),
         "order": [V["po_status"][s] for s in PO_ORDER], "terminal": [V["po_status"]["Closed"],
                                                                     V["po_status"]["Cancelled"]]},
        {"id": "R86", "kind": "status_transition", "table": "Shipments", "columns": ["Status"],
         "expression": "Status moves forward along " + " -> ".join(V["ship_status"][s] for s in SHIP_STATUSES),
         "source": "history", "status": "inferred", "tolerance": None,
         "support": {"held": n_changes_ship, "tested": n_changes_ship}, "exceptions": [],
         "observed": lst(pairs_ship, V["ship_status"]), "order": [V["ship_status"][s] for s in SHIP_STATUSES]},
    ]


def _ek(e: dict) -> Any:
    k = e.get("key")
    return (e["table"], e["row"]) if isinstance(k, dict) or k is None else (e["table"], e["row"])


def _n(v) -> float:
    return 0.0 if v is None or isinstance(v, XlError) else float(v)


def _j(v):
    if isinstance(v, tuple) and v and v[0] == "date":
        return {"date_serial": v[1]}
    if isinstance(v, XlError):
        return {"error": str(v)}
    if isinstance(v, float) and v == int(v) and abs(v) < 1e15:
        return int(v)
    return v


def _fold(s: Any) -> Any:
    if not isinstance(s, str):
        return s
    return s.replace("ي", "ی").replace("ى", "ی").replace("ك", "ک")


# ------------------------------------------------------------------ localisation of rule output

def localise_rules(rules: list[dict], book: Book) -> list[dict]:
    """Add display names (sheet, table and column headers in the variant's language)."""
    V = VARIANTS[book.variant]
    out = []
    for r in rules:
        r = dict(r)
        t = r["table"]
        sk = book.tables[t].sheet
        r["sheet"] = book.display[sk]
        hd = V["headers"].get(sk, {})
        r["column_headers"] = [hd.get(c, c) for c in r["columns"]]
        if "to" in r:
            tsk = book.tables[r["to"]["table"]].sheet
            r["to"] = dict(r["to"], sheet=book.display[tsk], header=V["headers"][tsk].get(r["to"]["column"]))
        out.append(r)
    return out


# ------------------------------------------------------------------ expected model

COLUMN_TYPES = {
    ("Suppliers", "Code"): ("identifier", {"pattern": r"^SUP-\d{3}$"}),
    ("Suppliers", "Name_EN"): ("text", {"script": "latin"}),
    ("Suppliers", "Name_Local"): ("text", {"script": "local"}),
    ("Suppliers", "Country"): ("code", {"domain": ["AE", "US", "DE", "CN", "IR"]}),
    ("Suppliers", "Currency"): ("currency_code", {}),
    ("Suppliers", "IBAN"): ("identifier", {"checksum": "iban_mod97", "optional": True}),
    ("Suppliers", "Phone"): ("text", {"digits": "variant"}),
    ("Suppliers", "Terms_Days"): ("integer", {"unit": "days"}),
    ("Items", "Item_Code"): ("identifier", {"pattern": r"^ITM-\d{4}$"}),
    ("Items", "Name_EN"): ("text", {"script": "latin"}),
    ("Items", "Name_Local"): ("text", {"script": "local"}),
    ("Items", "Category"): ("text", {"script": "local", "key_into": "Categories.Category"}),
    ("Items", "Unit"): ("code", {"domain": ["box", "pcs", "m", "kg", "set", "roll", "pair"]}),
    ("Items", "GL_Account"): ("integer", {}),
    ("Categories", "Category"): ("text", {"script": "local"}),
    ("Categories", "Category_EN"): ("text", {"script": "latin"}),
    ("Categories", "GL_Account"): ("integer", {}),
    ("Categories", "Budget_AED"): ("amount", {"currency": "AED"}),
    ("FX", "Currency"): ("currency_code", {}),
    ("FX", "Rate_AED"): ("rate", {"unit": "AED per unit of Currency"}),
    ("FX", "Unit"): ("text", {}),
    ("FX", "Source"): ("text", {}),
    ("PO", "PO_No"): ("identifier", {"pattern": r"^PO-2025-\d{4}$"}),
    ("PO", "PO_Date"): ("date", {}),
    ("PO", "Supplier"): ("identifier", {"key_into": "Suppliers.Code"}),
    ("PO", "Status"): ("status", {}),
    ("PO", "Buyer"): ("text", {}),
    ("PO", "Incoterm"): ("status", {"domain": INCOTERMS}),
    ("PO", "Lines"): ("integer", {}),
    ("PO", "Total_AED"): ("amount", {"currency": "AED"}),
    ("PO_Lines", "PO_No"): ("identifier", {"key_into": "tblPO.PO_No"}),
    ("PO_Lines", "Line_No"): ("integer", {}),
    ("PO_Lines", "Item_Code"): ("identifier", {"key_into": "Items.Item_Code"}),
    ("PO_Lines", "Supplier"): ("identifier", {"key_into": "Suppliers.Code"}),
    ("PO_Lines", "Quantity"): ("integer", {}),
    ("PO_Lines", "Unit_Price"): ("amount", {"currency_from": "Currency"}),
    ("PO_Lines", "Currency"): ("currency_code", {}),
    ("PO_Lines", "Amount"): ("amount", {"currency_from": "Currency"}),
    ("PO_Lines", "Rate"): ("rate", {"unit": "AED per unit of Currency"}),
    ("PO_Lines", "Amount_AED"): ("amount", {"currency": "AED"}),
    ("Shipments", "Ship_ID"): ("identifier", {"pattern": r"^SH-\d{4}$"}),
    ("Shipments", "PO_No"): ("identifier", {"key_into": "tblPO.PO_No"}),
    ("Shipments", "Carrier"): ("identifier", {"key_into": "Logistics.xlsx Carriers.Code"}),
    ("Shipments", "Ship_Date"): ("date", {"calendar": "gregorian", "storage": "serial"}),
    ("Shipments", "Delivery_Date"): ("date", {"calendar": "gregorian", "storage": "serial", "optional": True}),
    ("Shipments", "Status"): ("status", {}),
    ("Shipments", "Container"): ("identifier", {"pattern": r"^CONT\d{7}$"}),
    ("Shipments", "Freight_AED"): ("amount", {"currency": "AED"}),
    ("Invoices", "Inv_No"): ("identifier", {"pattern": r"^SI-25-\d{4}$"}),
    ("Invoices", "Inv_Date"): ("date", {}),
    ("Invoices", "Supplier"): ("identifier", {"key_into": "Suppliers.Code"}),
    ("Invoices", "PO_No"): ("identifier", {"key_into": "tblPO.PO_No"}),
    ("Invoices", "Currency"): ("currency_code", {}),
    ("Invoices", "Net"): ("amount", {"currency_from": "Currency"}),
    ("Invoices", "VAT"): ("amount", {"currency_from": "Currency"}),
    ("Invoices", "Total"): ("amount", {"currency_from": "Currency"}),
    ("Invoices", "Rate"): ("rate", {"unit": "AED per unit of Currency"}),
    ("Invoices", "Total_AED"): ("amount", {"currency": "AED"}),
    ("Invoices", "Supplier_Ref"): ("text", {"digits": "mixed by supplier"}),
    ("Payments", "Entry_No"): ("identifier", {"pattern": r"^L-\d{5}$"}),
    ("Payments", "Date"): ("date", {"calendar": "gregorian", "storage": "serial"}),
    ("Payments", "Supplier"): ("identifier", {"key_into": "Suppliers.Code"}),
    ("Payments", "Type"): ("status", {"domain": ["INV", "PAY"]}),
    ("Payments", "Reference"): ("identifier", {"key_into": "Invoices.Inv_No (Type = INV)"}),
    ("Payments", "Debit_AED"): ("amount", {"currency": "AED"}),
    ("Payments", "Credit_AED"): ("amount", {"currency": "AED"}),
    ("Payments", "Balance_AED"): ("amount", {"currency": "AED"}),
    ("Summary", "Code"): ("identifier", {"key_into": "Suppliers.Code"}),
    ("Summary", "Name"): ("text", {}),
}


def expected_model(book: Book, rules: list[dict], workbook_id: str) -> dict:
    V = VARIANTS[book.variant]
    tables = []
    for tid, t in book.tables.items():
        sk = t.sheet
        hd = V["headers"][sk]
        cols_out = []
        for i, c in enumerate(t.columns):
            ccol = i + 1
            data_rows = range(t.first_row + 1, t.last_row + 1)
            formulas = [book.cells.get((sk, r, ccol)) for r in data_rows]
            n_f = sum(1 for rec in formulas if rec and rec.formula is not None)
            role = "calculated" if n_f and n_f >= 0.5 * max(1, len(formulas)) else "input"
            typ, extra = COLUMN_TYPES.get((sk, c), ("amount", {"currency": "AED"}) if c.endswith("_AED")
                                          else ("text", {}))
            extra = dict(extra)
            if typ == "date" and "calendar" not in extra:
                mode = V["po_date"] if c == "PO_Date" else V["inv_date"]
                extra.update(_date_locale(mode))
            if typ == "status" and sk == "PO" and c == "Status":
                extra["domain"] = [V["po_status"][s] for s in PO_STATUSES]
            if typ == "status" and sk == "Shipments":
                extra["domain"] = [V["ship_status"][s] for s in SHIP_STATUSES]
            if extra.get("script") == "local":
                extra["script"] = "arabic" if book.variant == "ar" else "persian"
            if extra.get("digits") == "variant":
                extra["digits"] = {"en": "latin", "fa": "persian", "ar": "arabic_indic"}[book.variant]
            first = next((rec for rec in formulas if rec and rec.formula is not None), None)
            col = {"key": c, "header": hd.get(c, c), "letter": col_letter(ccol), "type": typ, "role": role,
                   "required": c not in ("IBAN", "Delivery_Date") and not extra.get("optional", False)}
            col.update({k: v for k, v in extra.items() if k != "optional"})
            if first is not None:
                col["formula_first_row"] = "=" + first.formula
                col["formula_region"] = first.region
                col["constant_exceptions"] = n_f != len(formulas) and [
                    ref(t.first_row + 1 + j, ccol) for j, rec in enumerate(formulas)
                    if rec is None or rec.formula is None] or []
            cols_out.append(col)
        tables.append({
            "id": tid, "kind": "table_object" if t.object else "range", "sheet": book.display[sk],
            "sheet_key": sk, "rtl": V["rtl"],
            "range": f"A{t.first_row}:{col_letter(len(t.columns))}{t.last_row}",
            "header_rows": [t.first_row], "data_rows": [t.first_row + 1, t.last_row], "totals_rows": [],
            "key": t.key, "columns": cols_out})
    summ = next(x for x in tables if x["id"] == "Summary")
    summ["totals_rows"] = [book.extra["tot_row"]]
    summ["title_rows"] = [1, 2, 3]
    ship = next(x for x in tables if x["id"] == "Shipments")
    ship["side_cells"] = [{"cell": cell_name(book, "Shipments", 1, 11), "role": "total",
                           "formula": "=" + book.cells[("Shipments", 1, 11)].formula}]
    regions = []
    for rid, info in sorted(book.regions.items()):
        cells = sorted(r for (sk, r, c), rec in book.cells.items() if rec.region == rid and rec.formula is not None)
        if not cells:
            continue
        sk = info["sheet"]
        runs = _runs(cells)
        regions.append({"id": rid, "sheet": book.display[sk], "column": col_letter(info["col"]),
                        "rows": [[a, b] for a, b in runs], "kind": info["kind"], "description": info["description"],
                        "formula_first": "=" + book.cells[(sk, cells[0], info["col"])].formula,
                        "cells": len(cells)})
    n_formulas = sum(1 for rec in book.cells.values() if rec.formula is not None)
    dynamic = [cell_name(book, sk, r, c) for (sk, r, c), rec in sorted(book.cells.items())
               if any(p.dynamic for p in rec.prec)]
    return {
        "workbook_id": workbook_id, "file": book.file, "variant": book.variant,
        "sheets": [{"name": book.display[sk], "key": sk, "rtl": V["rtl"]} for sk in book.sheet_order],
        "tables": tables,
        "defined_names": [{"name": n, "refers_to": "=" + f} for n, f, _l, _h in sorted(book.wb.defined_names)],
        "dependency_summary": {"formula_cells": n_formulas, "regions": regions},
        "rules": [r["id"] for r in rules],
        "unresolved": [{"cell": d, "reason": "INDIRECT: target computed at run time"} for d in dynamic],
        "engine_self_test": None,
        "editor_compatibility": [
            "XLOOKUP needs Excel 2021/365 or LibreOffice 24.8+",
            "structured references and table objects (tblLines, tblPO, tblFX)",
            "INDIRECT in Summary!C3 is volatile and dynamic",
        ] + (["dates in some columns are stored as text in the Jalali calendar"] if book.variant == "fa" else []) +
            (["dates in some columns are stored as text in the Hijri (Umm al-Qura) calendar"]
             if book.variant == "ar" else []),
    }


def _date_locale(mode: str) -> dict:
    return {"serial": {"calendar": "gregorian", "storage": "serial"},
            "jalali_fa_digits": {"calendar": "jalali", "storage": "text", "digits": "persian"},
            "jalali_latin_digits": {"calendar": "jalali", "storage": "text", "digits": "latin"},
            "hijri_ar_digits": {"calendar": "hijri_umm_al_qura", "storage": "text", "digits": "arabic_indic"},
            "hijri_latin_digits": {"calendar": "hijri_umm_al_qura", "storage": "text", "digits": "latin"}}[mode]


def _runs(rows_: list[int]) -> list[tuple[int, int]]:
    out = []
    for r in rows_:
        if out and r == out[-1][1] + 1:
            out[-1] = (out[-1][0], r)
        else:
            out.append((r, r))
    return out


# ------------------------------------------------------------------ links

def expected_links(book: Book, logistics: Book | None) -> list[dict]:
    V = VARIANTS[book.variant]

    def keys(table, col):
        return {r[col] for r in rows(book, table)}

    def link(kind, frm, to, via, workbook=None, cross=False, values=None, lookalike=False):
        ft, fc = frm
        tt, tc = to
        src_book = logistics if cross and ft in ("Freight",) else book
        vals = values if values is not None else [r[fc] for r in rows(src_book, ft)]
        dst = keys(tt, tc) if not (cross and tt == "Carriers") else {r["Code"] for r in rows(logistics, "Carriers")}
        vals_nn = [v for v in vals if v not in (None, "")]
        missing = sorted({v for v in vals_nn if v not in dst}, key=str)
        e = {"kind": kind, "from": {"table": ft, "column": fc}, "to": {"table": tt, "column": tc}, "via": via,
             "coverage": round(1 - sum(1 for v in vals_nn if v not in dst) / max(1, len(vals_nn)), 6),
             "exceptions": [{"value": m, **({"lookalike_of": next((k for k in dst if _fold(k) == _fold(m)), None)}
                                            if lookalike else {})} for m in missing]}
        if workbook:
            e["workbook"] = workbook
        return e

    out = [
        link("formula_lookup", ("tblLines", "Currency"), ("tblFX", "Currency"), "XLOOKUP"),
        link("formula_lookup", ("Invoices", "Currency"), ("tblFX", "Currency"), "XLOOKUP"),
        link("formula_lookup", ("Items", "Category"), ("Categories", "Category"), "VLOOKUP", lookalike=True),
        link("formula_lookup", ("Payments", "Reference"), ("Invoices", "Inv_No"), "INDEX/MATCH",
             values=[r["Reference"] for r in rows(book, "Payments") if r["Type"] == "INV"]),
        link("formula_lookup", ("Summary", "Code"), ("Suppliers", "Code"), "INDEX/MATCH"),
        link("formula_lookup", ("Summary", "Code"), ("tblLines", "Supplier"), "SUMIFS criteria",
             values=[r["Code"] for r in rows(book, "Summary") if r["Code"] in keys("tblLines", "Supplier")]),
        link("formula_lookup", ("Summary", "Code"), ("Invoices", "Supplier"), "SUMIFS criteria",
             values=[r["Code"] for r in rows(book, "Summary") if r["Code"] in keys("Invoices", "Supplier")]),
        link("formula_lookup", ("Summary", "Code"), ("Payments", "Supplier"), "SUMIFS criteria",
             values=[r["Code"] for r in rows(book, "Summary") if r["Code"] in keys("Payments", "Supplier")]),
        link("formula_lookup", ("tblPO", "PO_No"), ("tblLines", "PO_No"), "COUNTIFS/SUMIFS criteria",
             values=[r["PO_No"] for r in rows(book, "tblPO") if r["PO_No"] in keys("tblLines", "PO_No")]),
        link("validation_list", ("tblPO", "Supplier"), ("Suppliers", "Code"), "data validation list =SupplierCodes"),
        link("value_inclusion", ("tblLines", "PO_No"), ("tblPO", "PO_No"), "values"),
        link("value_inclusion", ("tblLines", "Item_Code"), ("Items", "Item_Code"), "values"),
        link("value_inclusion", ("tblLines", "Supplier"), ("Suppliers", "Code"), "values"),
        link("value_inclusion", ("Invoices", "PO_No"), ("tblPO", "PO_No"), "values"),
        link("value_inclusion", ("Invoices", "Supplier"), ("Suppliers", "Code"), "values"),
        link("value_inclusion", ("Shipments", "PO_No"), ("tblPO", "PO_No"), "values"),
        link("value_inclusion", ("Payments", "Supplier"), ("Suppliers", "Code"), "values"),
    ]
    if logistics is not None:
        out += [
            link("value_inclusion", ("Shipments", "Carrier"), ("Carriers", "Code"), "values", workbook="Logistics.xlsx",
                 cross=True),
        ]
    for e in out:
        for end in ("from", "to"):
            t = e[end]["table"]
            if t in book.tables:
                sk = book.tables[t].sheet
                e[end]["sheet"] = book.display[sk]
                e[end]["header"] = V["headers"][sk].get(e[end]["column"], e[end]["column"])
    return out


def logistics_links(log: Book, purch: Book) -> list[dict]:
    def k(table, col):
        return {r[col] for r in rows(purch, table)}

    fr = rows(log, "Freight")
    out = []
    for frm, to, via in ((("Freight", "PO_No"), ("tblPO", "PO_No"), "INDEX/MATCH into [1]PO"),
                         (("Freight", "PO_No"), ("tblLines", "PO_No"), "SUMPRODUCT criteria over [1]PO_Lines"),
                         (("Freight", "Ship_ID"), ("Shipments", "Ship_ID"), "INDEX/MATCH into [1]Shipments")):
        dst = k(*to)
        vals = [r[frm[1]] for r in fr]
        miss = sorted({v for v in vals if v not in dst})
        out.append({"kind": "formula_lookup", "from": {"table": frm[0], "column": frm[1], "sheet": "Freight"},
                    "to": {"table": to[0], "column": to[1], "sheet": purch.display[purch.tables[to[0]].sheet]},
                    "workbook": "Purchases.xlsx", "via": via,
                    "coverage": round(1 - sum(1 for v in vals if v not in dst) / max(1, len(vals)), 6),
                    "exceptions": [{"value": m} for m in miss]})
    out.append({"kind": "formula_lookup", "from": {"table": "Dashboard", "cell": "Dashboard!B2"},
                "to": {"cell": f"Summary!C{purch.extra['tot_row']}", "defined_name": "OrderedTotal"},
                "workbook": "Purchases.xlsx", "via": "direct external cell reference", "coverage": 1.0,
                "exceptions": []})
    out.append({"kind": "formula_lookup", "from": {"table": "Freight", "column": "Carrier"},
                "to": {"table": "Carriers", "column": "Code"}, "via": "values (no formula)",
                "coverage": 1.0, "exceptions": []})
    return out


# ------------------------------------------------------------------ dependency graph and impact

class Graph:
    def __init__(self, books: list[Book]) -> None:
        self.books = {b.file: b for b in books}
        self.single: dict[tuple, list] = {}
        self.ranges: dict[tuple, list] = {}
        for b in books:
            for (sk, r, c), rec in b.cells.items():
                if rec.formula is None:
                    continue
                node = (b.file, sk, r, c)
                for p in rec.prec:
                    if p.r1 == p.r2 and p.c1 == p.c2:
                        self.single.setdefault((p.wb, p.sheet, p.r1, p.c1), []).append((node, p.dynamic))
                    else:
                        self.ranges.setdefault((p.wb, p.sheet), []).append((p, node))

    def direct_dependents(self, cell: tuple) -> list[tuple]:
        wb, sk, r, c = cell
        out = list(self.single.get(cell, []))
        for p, node in self.ranges.get((wb, sk), []):
            if p.r1 <= r <= p.r2 and p.c1 <= c <= p.c2:
                out.append((node, p.dynamic))
        return out

    def dependents(self, cells: list[tuple]) -> tuple[set, set]:
        seen: set = set()
        unresolved: set = set()
        frontier = list(cells)
        while frontier:
            cur = frontier.pop()
            for node, dyn in self.direct_dependents(cur):
                if dyn:
                    unresolved.add(node)
                if node not in seen:
                    seen.add(node)
                    frontier.append(node)
        # anything downstream of an unresolved node is reached through it
        return seen, unresolved

    def precedents(self, cell: tuple) -> list[dict]:
        wb, sk, r, c = cell
        b = self.books[wb]
        rec = b.cells[(sk, r, c)]
        out = []
        for p in rec.prec:
            disp = self.books[p.wb].display[p.sheet] if p.wb in self.books else p.sheet
            out.append({"workbook": p.wb, "sheet": disp, "range": p.a1(), "via": p.via, "dynamic": p.dynamic})
        return out


def group_cells(cells: set, books: dict) -> dict:
    out: dict = {}
    for wb, sk, r, c in cells:
        out.setdefault(wb, {}).setdefault(books[wb].display[sk], {}).setdefault(col_letter(c), []).append(r)
    res: dict = {}
    for wb in sorted(out):
        res[wb] = {}
        for sh in sorted(out[wb]):
            ranges = []
            for colL in sorted(out[wb][sh], key=lambda x: (len(x), x)):
                for a, b in _runs(sorted(out[wb][sh][colL])):
                    ranges.append(f"{colL}{a}" if a == b else f"{colL}{a}:{colL}{b}")
            res[wb][sh] = ranges
    return res


def diff_values(before: dict, after: dict) -> list[dict]:
    """Cells whose value differs between two {file: Book} maps (same cell identities)."""
    out = []
    for wb, ba in after.items():
        bb = before.get(wb)
        keys = set(ba.cells) | set(bb.cells if bb else {})
        for k in sorted(keys, key=lambda k: (ba.sheet_order.index(k[0]) if k[0] in ba.sheet_order else 99, k[1], k[2])):
            va = ba.cells.get(k)
            vb = bb.cells.get(k) if bb else None
            a = va.value if va else None
            b = vb.value if vb else None
            if _same(a, b):
                continue
            out.append({"workbook": wb, "sheet": ba.display[k[0]], "cell": ref(k[1], k[2]),
                        "before": _j(b), "after": _j(a), "formula": ("=" + va.formula) if va and va.formula else None,
                        "_key": (wb, k[0], k[1], k[2])})
    return out


def _same(a, b) -> bool:
    if isinstance(a, XlError) or isinstance(b, XlError):
        return str(a) == str(b) and type(a) is type(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(a - b) <= TOL * max(1.0, abs(a), abs(b))
    return a == b


def rule_delta(before: list[dict], after: list[dict]) -> dict:
    b = {r["id"]: r for r in before}
    a = {r["id"]: r for r in after}
    held, newly, sat, pre = [], [], [], []
    for rid in sorted(set(a) | set(b)):
        ra, rb = a.get(rid), b.get(rid)
        ea = {_ekey(e): e for e in (ra["exceptions"] if ra else [])}
        eb = {_ekey(e): e for e in (rb["exceptions"] if rb else [])}
        new = [ea[k] for k in ea if k not in eb]
        gone = [eb[k] for k in eb if k not in ea]
        kept = [ea[k] for k in ea if k in eb]
        if new:
            newly.append({"rule": rid, "kind": (ra or rb)["kind"], "exceptions": new})
        if gone:
            sat.append({"rule": rid, "kind": (ra or rb)["kind"], "exceptions": gone})
        if kept:
            pre.append({"rule": rid, "kind": (ra or rb)["kind"], "count": len(kept),
                        "keys": [e["key"] for e in kept]})
        if not ea:
            held.append(rid)
    return {"held": held, "newly_violated": newly, "newly_satisfied": sat, "pre_existing": pre}


def _ekey(e: dict):
    k = e.get("key")
    if isinstance(k, dict):
        k = tuple(sorted(k.items()))
    return (e["table"], k, e["row"])
