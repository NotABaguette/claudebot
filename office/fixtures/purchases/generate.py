# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["hijridate==2.6.0"]
# ///
"""T1 purchases and logistics fixtures.

Run:  uv run --python 3.12 office/fixtures/purchases/generate.py

Writes Purchases.xlsx, خرید.xlsx (Persian), مشتريات.xlsx (Arabic), Logistics.xlsx (reads
Purchases.xlsx through an external link), history/Purchases.v1..v6.xlsx, expected/*.json and
manifest.json. All data is synthetic. Every expected value, precedent, rule result, model diff
and impact report is computed from the same records the workbooks are built from.
"""

from __future__ import annotations

import copy
import datetime as dt
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "_lib"))
sys.path.insert(0, HERE)

from manifest import dump_json, part_hashes, sha256_file, workbook_counts  # noqa: E402
from ooxml import XlError, col_letter, quote_sheet, ref  # noqa: E402
import analysis as A  # noqa: E402
import contract as C  # noqa: E402
from build import COLS, SHEETS, VARIANTS, Book, build_logistics, build_purchases  # noqa: E402
from dataset import (PO_STATUSES, SHIP_STATUSES, VERSION_DATES, Entry, Invoice, Line, Shipment,  # noqa: E402
                     build_dataset, snapshot)

EXP = os.path.join(HERE, "expected")
HIST = os.path.join(HERE, "history")


def save(book: Book, path: str) -> str:
    book.wb.save(path)
    return path


def rel(p: str) -> str:
    return os.path.relpath(p, HERE)


# ------------------------------------------------------------------ rule enrichment and conversion

def keys_of(book: Book) -> dict:
    return {t: info.key for t, info in book.tables.items()}


def table_cols(book: Book) -> dict:
    return {t: info.columns for t, info in book.tables.items()}


def enrich(rules: list[dict], book: Book, fid: str) -> list[dict]:
    """Add contract-only fields (R1C1 of uniformity regions, quantities for cross equality)."""
    for r in rules:
        if r["kind"] == "formula_uniformity":
            t = book.tables[r["table"]]
            c = A.col_of(book, r["table"], r["columns"][0])
            rec = next(book.cells[(t.sheet, rr, c)] for rr in range(t.first_row + 1, t.last_row + 1)
                       if book.cells.get((t.sheet, rr, c)) and book.cells[(t.sheet, rr, c)].formula)
            row = next(rr for rr in range(t.first_row + 1, t.last_row + 1)
                       if book.cells.get((t.sheet, rr, c)) and book.cells[(t.sheet, rr, c)].formula)
            r["formula_r1c1"] = C.to_r1c1(rec.formula, ref(row, c))
        if r["kind"] == "cross_equality":
            def colq(table, col, key):
                return {"kind": "column", "file_id": fid, "table_id": C.tid(table), "column_id": C.cid(col),
                        "key_column": C.cid(key)}

            def aggq(table, col, group):
                return {"kind": "aggregate", "file_id": fid, "table_id": C.tid(table), "column_id": C.cid(col),
                        "function": "sum", "group_by": C.cid(group)}
            r["left"], r["right"] = {
                "R21": (colq("Summary", "Ordered_AED", "Code"), aggq("tblLines", "Amount_AED", "Supplier")),
                "R22": (colq("Invoices", "Net", "PO_No"), aggq("tblLines", "Amount", "PO_No")),
                "R23": (colq("Summary", "Invoiced_AED", "Code"), aggq("Payments", "Debit_AED", "Supplier")),
                "R24": (colq("tblLines", "Supplier", "PO_No"), colq("tblPO", "Supplier", "PO_No")),
            }[r["id"]]
    return rules


def to_contract_rules(rules: list[dict], book: Book, fid: str) -> list[dict]:
    rules = enrich(rules, book, fid)
    return [C.rule_obj(r, fid, keys_of(book), table_cols(book), book.display) for r in rules]


def transitions(snaps) -> tuple[dict, dict, int, int]:
    po_pairs: dict = {}
    sh_pairs: dict = {}
    n_po = n_sh = 0
    for a, b in zip(snaps, snaps[1:]):
        sa = {p.no: s for p, s in a.pos}
        for p, s in b.pos:
            if p.no in sa and sa[p.no] != s:
                po_pairs[(sa[p.no], s)] = po_pairs.get((sa[p.no], s), 0) + 1
                n_po += 1
        ha = {s.id: st for s, st, _d in a.shipments}
        for s, st, _d in b.shipments:
            if s.id in ha and ha[s.id] != st:
                sh_pairs[(ha[s.id], st)] = sh_pairs.get((ha[s.id], st), 0) + 1
                n_sh += 1
    return po_pairs, sh_pairs, n_po, n_sh


def transition_internal(po_pairs, sh_pairs, n_po, n_sh, V) -> list[dict]:
    rs = A.transition_rules(po_pairs, sh_pairs, n_po, n_sh, V)
    allowed_po = [(a, b) for a in PO_STATUSES for b in PO_STATUSES if a != b and A.allowed_po_transition(a, b)]
    allowed_sh = [(a, b) for a in SHIP_STATUSES for b in SHIP_STATUSES if a != b and A.allowed_ship_transition(a, b)]
    rs[0]["allowed"] = [{"from_state": V["po_status"][a], "to_state": V["po_status"][b]} for a, b in allowed_po]
    rs[1]["allowed"] = [{"from_state": V["ship_status"][a], "to_state": V["ship_status"][b]} for a, b in allowed_sh]
    return rs


# ------------------------------------------------------------------ workbook model (contract shape)

TYPE_MAP = {"identifier": "identifier", "text": "text", "code": "text", "currency_code": "text", "integer": "integer",
            "amount": "amount", "rate": "decimal", "date": "date", "status": "status"}


def contract_model(book: Book, internal: dict, rules_c: list[dict], links: list[dict], fid: str, sha: str,
                   path: str, version: int, counts: dict) -> dict:
    V = VARIANTS.get(book.variant)
    tables = []
    for t in internal["tables"]:
        info = book.tables[t["id"]]
        cols = []
        for c in t["columns"]:
            ci = A.col_of(book, t["id"], c["key"])
            vals = [book.get(info.sheet, r, ci) for r in range(info.first_row + 1, info.last_row + 1)]
            nn = [v for v in vals if v not in (None, "")]
            loc = {"digit_set": "ascii", "multiplier": "1"}
            if c["type"] == "date":
                loc.update(calendar={"hijri_umm_al_qura": "hijri"}.get(c.get("calendar"), c.get("calendar")),
                           date_storage=c.get("storage"))
                if c.get("digits"):
                    loc["digit_set"] = {"latin": "ascii", "persian": "persian", "arabic_indic": "arabic_indic"}[c["digits"]]
            if c.get("currency"):
                loc["currency"] = c["currency"]
            if c.get("currency_from"):
                loc["currency_column"] = C.cid(c["currency_from"])
            if c.get("unit"):
                loc["unit"] = c["unit"]
            if c.get("digits") == "persian":
                loc["digit_set"] = "persian"
            elif c.get("digits") == "arabic_indic":
                loc["digit_set"] = "arabic_indic"
            elif c.get("digits") == "mixed by supplier":
                loc["digit_set"] = "mixed" if book.variant != "en" else "ascii"
            cm = {"id": C.cid(c["key"]), "header": c["header"], "header_cells": [f"{c['letter']}{info.first_row}"],
                  "letter": c["letter"], "type": TYPE_MAP.get(c["type"], "text"),
                  "role": "mixed" if c.get("constant_exceptions") else c["role"],
                  "formula_r1c1": (C.to_r1c1(c["formula_first_row"][1:], f"{c['letter']}{info.first_row + 1}")
                                   if c.get("formula_first_row") else None),
                  "required": c["required"], "identifier_scheme": ("iban" if c["key"] == "IBAN" else
                                                                     "other" if c.get("pattern") else None),
                  "locale": loc,
                  "non_empty": len(nn), "distinct": len({str(v) for v in nn}), "confidence": 1.0}
            cols.append(cm)
        key_vals = [tuple(book.get(info.sheet, r, A.col_of(book, t["id"], k)) for k in info.key)
                    for r in range(info.first_row + 1, info.last_row + 1)]
        ratio = len(set(key_vals)) / max(1, len(key_vals))
        tables.append({
            "id": C.tid(t["id"]), "name": t["id"], "sheet": t["sheet"], "range": t["range"],
            "header_rows": t["header_rows"], "first_data_row": t["data_rows"][0], "last_data_row": t["data_rows"][1],
            "totals_rows": t["totals_rows"], "table_object": t["id"] if t["kind"] == "table_object" else None,
            "source": "table_object" if t["kind"] == "table_object" else "inferred", "columns": cols,
            "keys": [{"id": "pk", "columns": [C.cid(k) for k in info.key], "kind": "primary",
                      "unique_ratio": round(ratio, 6), "stable_across_versions": True, "confidence": 1.0}],
            "row_count": t["data_rows"][1] - t["data_rows"][0] + 1, "confidence": 1.0})
    regions = []
    for rg in internal["dependency_summary"]["regions"]:
        rows_ = rg["rows"]
        rng = f"{rg['column']}{rows_[0][0]}" + (f":{rg['column']}{rows_[-1][1]}" if rows_[-1][1] != rows_[0][0] else "")
        info = book.regions[rg["id"]]
        sk = info["sheet"]
        first_cell = book.cells[(sk, rows_[0][0], info["col"])]
        reads = []
        for p in first_cell.prec:
            if p.dynamic:
                continue
            reads.append({"file_id": C.FILE_IDS.get(p.wb, p.wb), "sheet": _disp(book, p), "range": p.a1()})
        tbl = next((tid for tid, ti in book.tables.items() if ti.sheet == sk and
                    ti.first_row < rows_[0][0] <= ti.last_row and info["col"] <= len(ti.columns)), None)
        f = first_cell.formula
        funcs = sorted(set(m.replace("_xlfn.", "") for m in __import__("re").findall(r"([A-Z_.]+[A-Z])\(", f)))
        regions.append({"id": C.cid(rg["id"].replace(".", "_")), "sheet": rg["sheet"], "range": rng,
                        "formula_r1c1": C.to_r1c1(f, f"{rg['column']}{rows_[0][0]}"), "cell_count": rg["cells"],
                        "table_id": C.tid(tbl) if tbl else None,
                        "column_id": C.cid(book.tables[tbl].columns[info["col"] - 1]) if tbl else None,
                        "reads": reads, "functions": funcs, "volatile": "INDIRECT" in funcs,
                        "dynamic": "INDIRECT" in funcs})
    edges = xs = xw = 0
    for (sk, r, c), rec in book.cells.items():
        for p in rec.prec:
            edges += 1
            if p.wb != book.file:
                xw += 1
            elif p.sheet != sk:
                xs += 1
    unresolved = []
    for (sk, r, c), rec in sorted(book.cells.items()):
        dyn = [p for p in rec.prec if p.dynamic]
        if dyn:
            unresolved.append({"id": C.cid(f"{sk}_{col_letter(c)}{r}"), "kind": "indirect",
                               "location": {"file_id": fid, "sheet": book.display[sk], "range": ref(r, c)},
                               "formula": "=" + rec.formula,
                               "reach": [{"file_id": fid, "sheet": book.display[p.sheet], "range": p.a1()} for p in dyn],
                               "reaches_everything": False,
                               "detail": "possible reach bounded by MATCH over FX!A1:A10; treat as unresolved"})
    ext = [{"index": i + 1, "target": l.target, "file_id": C.FILE_IDS.get(l.target), "resolved": True}
           for i, l in enumerate(book.wb.external_links)]
    sheets = [{"name": book.display[sk], "index": i, "state": "visible", "rtl": book.rtl.get(sk, False),
               "used_range": counts["sheets"][i]["used_range"], "protected": False,
               "table_ids": [C.tid(t) for t, ti in book.tables.items() if ti.sheet == sk]}
              for i, sk in enumerate(book.sheet_order)]
    fp_sheets = [{"sheet": s["name"], "cells": s["cells"], "formulas": s["formulas"], "errors": s["errors"],
                  "merges": s["merges"], "validations": s["data_validations"],
                  "conditional_formats": s["conditional_formats"], "tables": len(s["tables"]), "charts": s["charts"],
                  "pivots": s["pivots"], "images": s["images"], "comments": s["comments"], "hyperlinks": 0}
                 for s in counts["sheets"]]
    return {
        "schema_version": 1, "id": f"mv_{fid[4:]}_v{version}", "version_number": 1, "previous_id": None,
        "desk_id": C.DESK,
        "file": {"file_id": fid, "version_id": f"fv_{fid[4:]}_v{version}", "sha256": sha, "name": book.file,
                 "path": rel(path)},
        "status": "draft", "created_at": C.TS,
        "discovery": {"started_at": C.TS, "finished_at": C.TS, "component_versions": {"generator": "T1 fixture"},
                      "history_versions_used": 6 if book.file == "Purchases.xlsx" else 0, "linked_file_ids":
                          [C.FILE_IDS["Logistics.xlsx"]] if book.file == "Purchases.xlsx" else
                          ([C.FILE_IDS["Purchases.xlsx"]] if book.file == "Logistics.xlsx" else [])},
        "sheets": sheets, "tables": tables, "links": links,
        "defined_names": [{"name": d["name"], "refers_to": d["refers_to"], "scope_sheet": None, "hidden": False}
                          for d in internal["defined_names"]],
        "dependency_summary": {"formula_cells": internal["dependency_summary"]["formula_cells"],
                               "region_count": len(regions), "input_ranges": 0, "edges": edges,
                               "cross_sheet_edges": xs, "cross_workbook_edges": xw, "regions": regions,
                               "external_workbooks": ext, "verification": []},
        "rules": rules_c, "unresolved": unresolved, "self_test": None,
        "ai_access": {"level": "read_write", "reasons": []},
        "compatibility": {"editor": "browser editor (unspecified)", "editor_version": None,
                          "verdict": "browser_with_care",
                          "features": [{"feature": feature_slug(n), "count": 1, "support": "unknown",
                                        "note": {"key": "fixture.note", "params": {"text": n}}}
                                       for n in internal["editor_compatibility"]]},
        "fingerprint": {"sha256": sha, "parts": part_hashes(path), "sheets": fp_sheets,
                        "defined_names": len(counts["defined_names"]), "external_links": len(counts["external_links"]),
                        "has_macros": False, "workbook_protected": False},
    }


FEATURE_SLUGS = (("XLOOKUP", "dynamic_array"), ("structured references", "table_object"), ("INDIRECT", "indirect"),
                 ("Jalali", "jalali_format"), ("Hijri", "hijri_format"), ("external link", "external_link"),
                 ("SUMPRODUCT", "closed_workbook_formula"))


def feature_slug(text: str) -> str:
    return next(slug for word, slug in FEATURE_SLUGS if word in text)


def pv(v):
    """Raw scenario value -> contract ProposedValue (numbers as decimal strings), with instruction evidence."""
    if isinstance(v, float):
        v = C.dec(v)
    return {"value": v, "evidence": [{"kind": "instruction", "work_item_id": "itm_fixture_scenario"}]}


def contract_op(op: dict) -> dict:
    op = dict(op)
    if op["op"] == "append_rows":
        op["rows"] = [{k: pv(v) for k, v in row.items()} for row in op["rows"]]
    elif op["op"] == "update_row":
        op["values"] = {k: pv(v) for k, v in op["values"].items()}
    elif op["op"] == "set_cell":
        op["value"] = pv(op["value"]["value"])
    return op


def _disp(book: Book, p) -> str:
    if p.wb == book.file:
        return book.display[p.sheet]
    return p.sheet


def contract_links(links: list[dict], fid: str, cross_fid: str | None = None) -> list[dict]:
    out = []
    for i, l in enumerate(links):
        src_file = fid
        tgt_file = fid
        if l.get("workbook") == "Logistics.xlsx":
            tgt_file = C.FILE_IDS["Logistics.xlsx"]
        if l.get("workbook") == "Purchases.xlsx":
            tgt_file = C.FILE_IDS["Purchases.xlsx"]

        def end(e, file_id):
            d = {"file_id": file_id, "table_id": C.tid(e["table"]) if e.get("table") else None,
                 "column_ids": [C.cid(e["column"])] if e.get("column") else []}
            if e.get("cell"):
                s, c = C.split_cell(e["cell"])
                d["range"] = {"file_id": file_id, "sheet": s, "range": c}
            return d
        exc = [{"value": str(x["value"]), "kind": "lookalike_mismatch" if x.get("lookalike_of") else "orphan"}
               for x in l["exceptions"]]
        out.append({"id": f"link_{i + 1:02d}", "kind": l["kind"], "source": end(l["from"], src_file),
                    "target": end(l["to"], tgt_file), "cross_workbook": src_file != tgt_file,
                    "function": l["via"], "coverage": l["coverage"], "exceptions": exc,
                    "evidence": [l["via"]], "confidence": 1.0})
    return out


# ------------------------------------------------------------------ scenarios

def build_pair(snap, base_purch: Book | None = None, base_log: Book | None = None):
    p = build_purchases(snap, "en")
    bounds = base_log.extra["bounds"] if base_log is not None else None
    lg = build_logistics(p, snap, bounds)
    return p, lg


def cell_rec_value(b: Book, sk, r, c):
    rec = b.cells.get((sk, r, c))
    return None if rec is None else rec.value


def run_scenario(sc: dict, snap6, base: dict) -> dict:
    """Apply a scenario to a copy of the v6 snapshot and compute the expected impact report."""
    snap = snap6.clone()
    snap.freight_sum_end = base["purch"].extra["freight_sum_end"]
    if sc.get("refused"):
        return {"expected_outcome": "refused", "op_resolution": {"resolved": [], "issues": sc["issues"]}}
    direct_spec = sc["apply"](snap, base)
    after_p, after_l = build_pair(snap, base["purch"], base["log"])
    books_after = {after_p.file: after_p, after_l.file: after_l}
    books_before = {base["purch"].file: base["purch"], base["log"].file: base["log"]}
    # direct cells
    direct = []
    for (sk, r, c, op_index) in direct_spec:
        rec_b = base["purch"].cells.get((sk, r, c))
        rec_a = after_p.cells.get((sk, r, c))
        tbl = next((t for t, ti in after_p.tables.items() if ti.sheet == sk and ti.first_row < r <= ti.last_row), None)
        rk = None
        if tbl:
            ti = after_p.tables[tbl]
            rk = {C.cid(k): after_p.get(sk, r, A.col_of(after_p, tbl, k)) for k in ti.key}
        direct.append({"address": C.addr(after_p.display[sk], ref(r, c), C.FILE_IDS[after_p.file]),
                       "before": C.cv(A._j(rec_b.value) if rec_b else None), "after": C.cv(A._j(rec_a.value)),
                       "op_index": op_index, "table_id": C.tid(tbl) if tbl else None,
                       "column_id": C.cid(after_p.tables[tbl].columns[c - 1]) if tbl else None, "row_key": rk})
    g = A.Graph([after_p, after_l])
    seeds = [(after_p.file, sk, r, c) for sk, r, c, _ in direct_spec]
    deps, unresolved = g.dependents(seeds)
    moved = A.diff_values(books_before, books_after)
    moved_keys = {m["_key"] for m in moved}
    direct_keys = set(seeds)
    groups = {}
    for node in sorted(deps, key=lambda n: (n[0], books_after[n[0]].sheet_order.index(n[1]), n[3], n[2])):
        wb, sk, r, c = node
        b = books_after[wb]
        rec = b.cells[(sk, r, c)]
        before = cell_rec_value(books_before[wb], sk, r, c)
        dc = {"cell": ref(r, c), "formula": "=" + rec.formula,
              "values": [{"source": "libreoffice", "before": C.cv(A._j(before)), "after": C.cv(A._j(rec.value))}],
              "moved": node in moved_keys, "engines_agree": True}
        groups.setdefault((wb, sk), []).append(dc)
    dep_groups = []
    for (wb, sk), cells in groups.items():
        b = books_after[wb]
        dep_groups.append({"file_id": C.FILE_IDS[wb], "workbook_name": wb, "sheet": b.display[sk],
                           "count": len(cells), "cells": cells, "truncated": False})
    # values moved outside the dependents (should be none) are reported for transparency
    stray = [m for m in moved if m["_key"] not in deps and m["_key"] not in direct_keys]
    # rules
    rb, ra = base["rules_internal"], A.check_rules(after_p)
    delta = A.rule_delta(rb, ra)
    tr_viol = []
    sa = {p.no: s for p, s in snap6.pos}
    for p, s in snap.pos:
        if p.no in sa and not A.allowed_po_transition(sa[p.no], s):
            row = next(r for r in range(2, after_p.tables["tblPO"].last_row + 1) if after_p.get("PO", r, 1) == p.no)
            tr_viol.append({"table": "tblPO", "key": p.no, "row": row,
                            "cells": [A.cell_name(after_p, "PO", row, A.col_of(after_p, "tblPO", "Status"))],
                            "expected": f"a status after {sa[p.no]}", "actual": s,
                            "note": f"backward transition {sa[p.no]} -> {s}"})
    if tr_viol:
        delta["newly_violated"].append({"rule": "R85", "kind": "status_transition", "exceptions": tr_viol})
    all_rules = {r["id"]: r for r in rb}
    for r in base["transition_rules"]:
        all_rules[r["id"]] = r
        if r["id"] not in [x["rule"] for x in delta["newly_violated"]]:
            delta["held"].append(r["id"])
    ra_by = {r["id"]: r for r in ra}

    def outcome(rid, viols, effect="none"):
        r0 = all_rules[rid]
        r1 = ra_by.get(rid, r0)
        keys = keys_of(after_p)
        return {"rule_id": "rul_" + rid.lower(), "kind": r0["kind"], "status": "inferred",
                "file_ids": [C.FILE_IDS["Purchases.xlsx"]],
                "template": {"key": f"rule.{r0['kind']}", "params": {"expression": r0["expression"]}},
                "support_before": r0["support"], "support_after": r1["support"] if rid not in ("R85", "R86") else
                {"held": 0, "tested": 1} if viols else r0["support"],
                "violations": [C.violation(e, keys.get(e["table"])) for e in viols], "effect": effect}
    rules_out = {
        "held": [outcome(rid, []) for rid in sorted(set(delta["held"]))],
        "newly_violated": [outcome(x["rule"], x["exceptions"], "warns") for x in delta["newly_violated"]],
        "newly_satisfied": [outcome(x["rule"], x["exceptions"]) for x in delta["newly_satisfied"]],
        "pre_existing": [outcome(x["rule"], [e for e in ra_by[x["rule"]]["exceptions"]
                                             if A._ekey(e) in {A._ekey(y) for y in all_rules[x["rule"]]["exceptions"]}])
                         for x in delta["pre_existing"]],
    }
    # formula integrity
    integ = integrity(base["purch"], after_p, after_l, sc.get("appended", []))
    unres = []
    for node in sorted(unresolved):
        wb, sk, r, c = node
        rec = books_after[wb].cells[(sk, r, c)]
        dyn = [p for p in rec.prec if p.dynamic]
        unres.append({"item": {"id": C.cid(f"{sk}_{col_letter(c)}{r}"), "kind": "indirect",
                               "location": {"file_id": C.FILE_IDS[wb], "sheet": books_after[wb].display[sk],
                                            "range": ref(r, c)},
                               "formula": "=" + rec.formula,
                               "reach": [{"file_id": C.FILE_IDS[wb], "sheet": books_after[wb].display[p.sheet],
                                          "range": p.a1()} for p in dyn], "reaches_everything": False},
                      "reached_from": [C.addr(after_p.display[sk2], ref(r2, c2), C.FILE_IDS[after_p.file])
                                       for sk2, r2, c2, _ in direct_spec]})
    n_new = len(rules_out["newly_violated"])
    reasons = [{"code": "unconfirmed_rule_warning", "message": f"inferred rule {x['rule_id']} newly violated",
                "params": {"rule_id": x["rule_id"]}} for x in rules_out["newly_violated"]]
    for x in integ:
        if not x["ok"]:
            reasons.append({"code": {"aggregation_covers_rows": "aggregation_not_covering",
                                     "no_new_error_value": "new_error_value",
                                     "uniformity_kept": "uniformity_broken",
                                     "no_reference_to_empty": "reference_to_empty",
                                     "no_formula_replaced": "formula_replaced"}[x["check"]],
                            "message": f"formula integrity check {x['check']} failed", "params": {}})
    if unres:
        reasons.append({"code": "unresolved_reached", "message": "change reaches a dynamic (INDIRECT) formula",
                        "params": {}})
    files_aff = len({g["file_id"] for g in dep_groups} | {C.FILE_IDS[after_p.file]})
    report = {
        "schema_version": 1, "id": f"imp_{sc['id'].lower()}", "desk_id": C.DESK, "change_set_id": f"cs_{sc['id'].lower()}",
        "created_at": C.TS,
        "base_files": [base["file_refs"]["Purchases.xlsx"]], "linked_files": [base["file_refs"]["Logistics.xlsx"]],
        "model_versions": ["mv_purchases_v6"], "engines": {"libreoffice": "expected (generator-computed)"},
        "direct": direct, "dependents": dep_groups, "rules": rules_out, "formula_integrity": integ,
        "unresolved": unres, "engine_disagreements": [], "uncomputed": [],
        "summary": {"direct_cells": len(direct), "dependent_cells": len(deps),
                    "moved_cells": sum(1 for m in moved if m["_key"] not in direct_keys),
                    "files_affected": files_aff, "rules_checked": len(all_rules), "newly_violated": n_new,
                    "unresolved": len(unres), "engine_disagreements": 0},
        "blocking": False, "reasons": reasons,
    }
    for m in moved:
        m.pop("_key", None)
    for m in stray:
        m.pop("_key", None)
    return {"expected_outcome": "impact_report", "resolved_ops": sc.get("resolved", []),
            "impact_report": report, "values_moved": moved, "moved_outside_dependents": stray}


def integrity(before: Book, after: Book, log: Book, appended: list[tuple[str, int]]) -> list[dict]:
    res = []
    replaced = [(sk, r, c) for (sk, r, c), rec in before.cells.items()
                if rec.formula is not None and (after.cells.get((sk, r, c)) is None or
                                                after.cells[(sk, r, c)].formula is None)]
    res.append({"check": "no_formula_replaced", "ok": not replaced,
                "issues": [{"address": C.addr(after.display[sk], ref(r, c)),
                            "detail": {"key": "integrity.formula_replaced", "params": {}}} for sk, r, c in replaced]})
    uni_issues = []
    for sk, r in appended:
        for (s2, r2, c2), rec in before.cells.items():
            if s2 == sk and r2 == r - 1 and rec.region and rec.formula is not None:
                ra = after.cells.get((sk, r, c2))
                if ra is None or ra.region != rec.region:
                    uni_issues.append({"address": C.addr(after.display[sk], ref(r, c2)),
                                       "detail": {"key": "integrity.not_filled_down", "params": {}}})
    res.append({"check": "uniformity_kept", "ok": not uni_issues, "issues": uni_issues})
    cov = []
    for sk, r in appended:
        t = next(ti for ti in after.tables.values() if ti.sheet == sk and ti.last_row >= r and ti.first_row < r)
        first = t.first_row + 1
        for b in (after, log):
            for (s2, r2, c2), rec in sorted(b.cells.items()):
                if rec.formula is None:
                    continue
                for p in rec.prec:
                    if p.wb == after.file and p.sheet == sk and p.r1 <= first and first <= p.r2 < r and p.r2 != p.r1:
                        cov.append({"address": C.addr(b.display[s2], ref(r2, c2), C.FILE_IDS[b.file]),
                                    "detail": {"key": "integrity.aggregation_misses_row",
                                               "params": {"range": f"{after.display[sk]}!{p.a1()}",
                                                          "appended_row": r, "formula": "=" + rec.formula}}})
                        break
    res.append({"check": "aggregation_covers_rows", "ok": not cov, "issues": cov})
    res.append({"check": "no_reference_to_empty", "ok": True, "issues": []})
    new_err = [(sk, r, c) for (sk, r, c), rec in after.cells.items()
               if isinstance(rec.value, XlError) and not isinstance(cell_rec_value(before, sk, r, c), XlError)]
    res.append({"check": "no_new_error_value", "ok": not new_err,
                "issues": [{"address": C.addr(after.display[sk], ref(r, c)),
                            "detail": {"key": "integrity.new_error", "params": {}}} for sk, r, c in new_err]})
    return res


def scenarios(snap6, base: dict) -> list[dict]:
    P = base["purch"]
    po_rows = {p.no: (p, s) for p, s in snap6.pos}
    invoiced = {v.po for v in snap6.invoices}
    shipped = {s.po for s, _st, _d in snap6.shipments}
    sup = {s.code: s for s in snap6.suppliers}
    # an Ordered, USD PO without shipment or invoice
    cand = [p for p, s in snap6.pos if s == "Ordered" and p.no not in shipped and p.no not in invoiced
            and sup.get(p.supplier) and sup[p.supplier].currency == "USD"]
    po_free = cand[0]
    item_free = next(l.item for l in snap6.lines if l.po == po_free.no)
    n_lines_free = sum(1 for l in snap6.lines if l.po == po_free.no)
    received = [p for p, s in snap6.pos if s == "Received"][0]
    inv_po = [v for v in snap6.invoices if v.currency == "AED"][-1]
    line_inv = next(l for l in snap6.lines if l.po == inv_po.po)
    dup_no = base["faults"]["duplicate_invoice"]["number"]
    dup_sups = {v.supplier for v in snap6.invoices if v.no == dup_no}
    not_inv = [p for p, s in snap6.pos if s in ("Shipped", "Received", "Ordered") and p.no not in invoiced
               and p.no != po_free.no and any(l.po == p.no for l in snap6.lines)
               and sup.get(p.supplier) and sup[p.supplier].currency == "AED" and p.supplier not in dup_sups]
    po_ni = not_inv[0] if not_inv else None
    fid = C.FILE_IDS["Purchases.xlsx"]
    ncols = {sk: len(c) for sk, c in P.extra["cols"].items()}

    def new_row(sk):
        return P.tables[next(t for t, ti in P.tables.items() if ti.sheet == sk)].last_row + 1

    out = []

    # S01 ---------------------------------------------------------------
    r = new_row("PO_Lines")

    def s01(snap, base_):
        snap.lines.append(Line(po_free.no, n_lines_free + 1, item_free, po_free.supplier, 10, 125.0, "USD",
                               po_free.date))
        return [("PO_Lines", r, c, 0) for c in range(1, 8)]
    out.append(dict(id="S01", title="Append a line to an open USD order: supplier total, balance and Logistics move",
                    ops=[{"op": "append_rows", "file_id": fid, "table": "po_lines", "rows": [
                        {"po_no": po_free.no, "line_no": n_lines_free + 1, "item_code": item_free,
                         "supplier": po_free.supplier, "quantity": 10, "unit_price": 125.0, "currency": "USD"}]}],
                    apply=s01, appended=[("PO_Lines", r)],
                    expect="Summary Ordered_AED and Open_Commitment_AED of the supplier, the Summary totals, the "
                           "PO's Lines and Total_AED, the selected-currency total and Logistics Dashboard!B2 move; "
                           "no rule newly violated; Logistics SUMPRODUCT ranges do not cover the new row "
                           "(aggregation_covers_rows issue, cross-workbook)."))
    # S02 ---------------------------------------------------------------
    if po_ni is not None:
        r2 = new_row("Invoices")
        net = round(sum(l.qty * l.price for l in snap6.lines if l.po == po_ni.no), 2)
        vat = round(net * 0.05, 2)
        total10 = round((net + vat) * 10, 2)

        def s02(snap, base_):
            snap.invoices.append(Invoice("SI-25-9001", dt.date(2025, 11, 30), po_ni.supplier, po_ni.no, "AED",
                                         net, vat, total10, "77001"))
            return [("Invoices", r2, c, 0) for c in (1, 2, 3, 4, 5, 6, 7, 8, 11)]
        out.append(dict(id="S02", title="Append an invoice whose Total is ten times Net + VAT",
                        ops=[{"op": "append_rows", "file_id": fid, "table": "invoices", "rows": [
                            {"inv_no": "SI-25-9001", "inv_date": "2025-11-30", "supplier": po_ni.supplier,
                             "po_no": po_ni.no, "currency": "AED", "net": net, "vat": vat, "total": total10,
                             "supplier_ref": "REF-77001"}]}],
                        apply=s02, appended=[("Invoices", r2)],
                        expect="R10 row arithmetic newly violated for SI-25-9001; R23 newly violated for the "
                               "supplier (no ledger posting); Summary Invoiced/Payable move."))
    # S03 ---------------------------------------------------------------
    r3 = new_row("PO_Lines")

    def s03(snap, base_):
        snap.lines.append(Line(po_free.no, n_lines_free + 1, item_free, "SUP-099", 5, 80.0, "USD", po_free.date))
        return [("PO_Lines", r3, c, 0) for c in range(1, 8)]
    out.append(dict(id="S03", title="Append a line with an unknown supplier code",
                    ops=[{"op": "append_rows", "file_id": fid, "table": "po_lines", "rows": [
                        {"po_no": po_free.no, "line_no": n_lines_free + 1, "item_code": item_free,
                         "supplier": "SUP-099", "quantity": 5, "unit_price": 80.0, "currency": "USD"}]}],
                    apply=s03, appended=[("PO_Lines", r3)],
                    expect="R53 referential and R24 cross equality newly violated; R25 unit consistency newly "
                           "violated (no supplier currency); the check cell R30 becomes non-zero because the "
                           "line escapes every Summary row."))
    # S04 ---------------------------------------------------------------
    fx_row = next(rr for rr in range(2, 10) if P.get("FX", rr, 1) == "USD")

    def s04(snap, base_):
        for f in snap.fx:
            if f[0] == "USD":
                f[1] = 3.68
        return [("FX", fx_row, 2, 0)]
    out.append(dict(id="S04", title="Change the USD rate in tblFX (reaches the INDIRECT cell)",
                    ops=[{"op": "update_row", "file_id": fid, "table": "fx", "key": {"currency": "USD"},
                          "values": {"rate_aed": 3.68}}],
                    apply=s04, appended=[],
                    expect="every USD line, invoice, ledger debit and balance moves, Summary and Logistics move; "
                           "Summary!C3 (INDIRECT) is unresolved; the typed Amount_AED cell does not move "
                           "(pre-existing R02/U03 exception)."))
    # S05 ---------------------------------------------------------------
    po_row = next(rr for rr in range(2, P.tables["tblPO"].last_row + 1) if P.get("PO", rr, 1) == received.no)
    st_col = A.col_of(P, "tblPO", "Status")

    def s05(snap, base_):
        snap.pos = [(p, "Ordered" if p.no == received.no else s) for p, s in snap.pos]
        return [("PO", po_row, st_col, 0)]
    out.append(dict(id="S05", title="Move a Received order back to Ordered",
                    ops=[{"op": "update_row", "file_id": fid, "table": "po", "key": {"po_no": received.no},
                          "values": {"status": "Ordered"}}],
                    apply=s05, appended=[], expect="R85 status transition newly violated (Received -> Ordered)."))
    # S06 ---------------------------------------------------------------
    r6 = new_row("Shipments")
    sh_po = po_free

    def s06(snap, base_):
        d = dt.date(2025, 11, 29)
        snap.shipments.append((Shipment("SH-9001", sh_po.no, "CR-02", d, d, d, d, d, 640.0, "CONT7000001", 0.0),
                               "Booked", None))
        return [("Shipments", r6, c, 0) for c in (1, 2, 3, 4, 6, 7, 8)]
    out.append(dict(id="S06", title="Append a shipment next to the short SUM range",
                    ops=[{"op": "append_rows", "file_id": fid, "table": "shipments", "rows": [
                        {"ship_id": "SH-9001", "po_no": sh_po.no, "carrier": "CR-02", "ship_date": "2025-11-29",
                         "status": "Booked", "container": "CONT7000001", "freight_aed": 640.0}]}],
                    apply=s06, appended=[("Shipments", r6)],
                    expect="Shipments!K1 does not cover the new row: R32 gains a new exception (the old one stays "
                           "pre-existing) and aggregation_covers_rows fails."))
    # S07 ---------------------------------------------------------------
    r7 = new_row("Payments")
    pay_sup = snap6.entries[0].supplier

    def s07(snap, base_):
        snap.entries.append(Entry("L-99001", dt.date(2025, 11, 30), pay_sup, "PAY", "PAY-77", 1000.0))
        return [("Payments", r7, c, 0) for c in (1, 2, 3, 4, 5, 7)]
    out.append(dict(id="S07", title="Append a payment at the end of the supplier ledger",
                    ops=[{"op": "append_rows", "file_id": fid, "table": "payments", "rows": [
                        {"entry_no": "L-99001", "date": "2025-11-30", "supplier": pay_sup, "type": "PAY",
                         "reference": "PAY-77", "credit_aed": 1000.0}]}],
                    apply=s07, appended=[("Payments", r7)],
                    expect="the filled-down Balance_AED restarts at -1000 because the row above belongs to another "
                           "supplier: R20 running balance newly violated; Summary Paid/Open/Payable move."))
    # S08 ---------------------------------------------------------------
    r8 = new_row("Invoices")
    dup_target = snap6.invoices[5]
    other = next(s.code for s in snap6.suppliers if s.code != dup_target.supplier and s.currency == "AED")

    def s08(snap, base_):
        snap.invoices.append(Invoice(dup_target.no, dt.date(2025, 11, 30), other, po_free.no, "AED", 100.0, 5.0,
                                     105.0, "55001"))
        return [("Invoices", r8, c, 0) for c in (1, 2, 3, 4, 5, 6, 7, 8, 11)]
    out.append(dict(id="S08", title="Append an invoice reusing an existing invoice number",
                    ops=[{"op": "append_rows", "file_id": fid, "table": "invoices", "rows": [
                        {"inv_no": dup_target.no, "inv_date": "2025-11-30", "supplier": other, "po_no": po_free.no,
                         "currency": "AED", "net": 100.0, "vat": 5.0, "total": 105.0, "supplier_ref": "REF-55001"}]}],
                    apply=s08, appended=[("Invoices", r8)],
                    expect="R41 unique newly violated for the reused number; the seeded duplicate stays "
                           "pre-existing; R22 newly violated (Net differs from the PO's lines)."))
    # S09 refused ---------------------------------------------------------
    hc_row = 6
    out.append(dict(id="S09", title="Type a constant over a calculated cell (refused)", refused=True,
                    ops=[{"op": "set_cell", "file_id": fid, "sheet": "PO_Lines", "cell": f"J{hc_row}",
                          "value": {"value": 123}}],
                    issues=[{"code": "calculated_column", "message": "PO_Lines!J6 is in calculated column Amount_AED",
                             "params": {"table_id": "po_lines", "column_id": "amount_aed"}, "op_index": 0,
                             "column_id": "amount_aed", "address": C.addr("PO_Lines", f"J{hc_row}", fid)}],
                    expect="refused by the resolver (X6): calculated column"))
    # S10 ---------------------------------------------------------------
    l_row = next(rr for rr in range(2, P.tables["tblLines"].last_row + 1)
                 if P.get("PO_Lines", rr, 1) == line_inv.po and P.get("PO_Lines", rr, 2) == line_inv.line_no)

    def s10(snap, base_):
        for l in snap.lines:
            if l.po == line_inv.po and l.line_no == line_inv.line_no:
                l.qty = l.qty + 5
        return [("PO_Lines", l_row, 5, 0)]
    out.append(dict(id="S10", title="Change the quantity of a line on an invoiced order",
                    ops=[{"op": "update_row", "file_id": fid, "table": "po_lines",
                          "key": {"po_no": line_inv.po, "line_no": line_inv.line_no},
                          "values": {"quantity": line_inv.qty + 5}}],
                    apply=s10, appended=[],
                    expect="R22 newly violated: the invoice's Net no longer equals its order's lines; Logistics "
                           "Freight PO value, landed cost and Dashboard totals move."))
    # S11, S12 refused -----------------------------------------------------
    out.append(dict(id="S11", title="Update a PO that does not exist (refused)", refused=True,
                    ops=[{"op": "update_row", "file_id": fid, "table": "po", "key": {"po_no": "PO-2025-9999"},
                          "values": {"status": "Approved"}}],
                    issues=[{"code": "unknown_key", "message": "no row in po with po_no = PO-2025-9999",
                             "params": {"table_id": "po"}, "op_index": 0}],
                    expect="refused: unknown key"))
    dup = base["faults"]["duplicate_invoice"]["number"]
    out.append(dict(id="S12", title="Update an invoice by a duplicated number (refused)", refused=True,
                    ops=[{"op": "update_row", "file_id": fid, "table": "invoices", "key": {"inv_no": dup},
                          "values": {"supplier_ref": "REF-1"}}],
                    issues=[{"code": "duplicate_key", "message": f"two rows in invoices have inv_no = {dup}",
                             "params": {"table_id": "invoices"}, "op_index": 0}],
                    expect="refused: duplicate key (the seeded duplicate invoice number)"))
    return out


# ------------------------------------------------------------------ main

def main() -> None:
    os.makedirs(EXP, exist_ok=True)
    os.makedirs(HIST, exist_ok=True)
    for old_file in os.listdir(EXP):          # no stale outputs from an earlier scenario list
        if old_file.endswith(".json"):
            os.remove(os.path.join(EXP, old_file))
    ds = build_dataset()
    snaps = [snapshot(ds, v) for v in range(1, 7)]
    manifest: dict = {
        "schema": "forge-office/fixtures/purchases-manifest@1; embedded objects follow office/contracts v1 "
                  "(WorkbookModel, Rule, ModelDiff, ImpactReport, ops) where noted",
        "generator": "office/fixtures/purchases/generate.py", "data_kind": "synthetic",
        "ids": {"desk_id": C.DESK, "file_ids": C.FILE_IDS, "timestamps": C.TS},
        "workbooks": [],
    }
    hist_books = []
    file_refs = {}
    for v, snap in enumerate(snaps, start=1):
        b = build_purchases(snap, "en")
        p = save(b, os.path.join(HIST, f"Purchases.v{v}.xlsx"))
        hist_books.append(b)
        manifest["workbooks"].append({"file": rel(p), "role": f"history v{v}", "as_of": VERSION_DATES[v - 1].isoformat(),
                                      "sha256": sha256_file(p), "opens_in_libreoffice": True,
                                      "structure": workbook_counts(b.wb)})
    main_book = hist_books[-1]
    shutil.copyfile(os.path.join(HIST, "Purchases.v6.xlsx"), os.path.join(HERE, "Purchases.xlsx"))
    pth = os.path.join(HERE, "Purchases.xlsx")
    log = build_logistics(main_book, snaps[-1])
    lp = save(log, os.path.join(HERE, "Logistics.xlsx"))
    var_books = {"en": main_book}
    var_paths = {"en": pth}
    for vname in ("fa", "ar"):
        vb = build_purchases(snaps[-1], vname)
        var_paths[vname] = save(vb, os.path.join(HERE, VARIANTS[vname]["file"]))
        var_books[vname] = vb
    for vname in ("en", "fa", "ar"):
        b = var_books[vname]
        p = var_paths[vname]
        file_refs[b.file] = {"file_id": C.FILE_IDS[b.file], "version_id": f"fv_{C.FILE_IDS[b.file][4:]}_v6",
                             "sha256": sha256_file(p), "name": b.file, "path": rel(p)}
        manifest["workbooks"].append({"file": rel(p), "role": f"current, variant {vname}", "sha256": sha256_file(p),
                                      "opens_in_libreoffice": True, "structure": workbook_counts(b.wb)})
    file_refs["Logistics.xlsx"] = {"file_id": C.FILE_IDS["Logistics.xlsx"], "version_id": "fv_logistics_v6",
                                   "sha256": sha256_file(lp), "name": "Logistics.xlsx", "path": rel(lp)}
    manifest["workbooks"].append({"file": rel(lp), "role": "linked workbook (reads Purchases.xlsx)",
                                  "sha256": sha256_file(lp), "opens_in_libreoffice": True,
                                  "structure": workbook_counts(log.wb)})
    # transitions from history
    po_pairs, sh_pairs, n_po, n_sh = transitions(snaps)
    # models and rules per variant
    models = {}
    rules_internal_en = None
    for vname in ("en", "fa", "ar"):
        b = var_books[vname]
        fid = C.FILE_IDS[b.file]
        ri = A.check_rules(b)
        if vname == "en":
            rules_internal_en = ri
        tr = transition_internal(po_pairs, sh_pairs, n_po, n_sh, VARIANTS[vname])
        rules_c = to_contract_rules(ri + tr, b, fid)
        internal = A.expected_model(b, ri + tr, fid)
        links = contract_links(A.expected_links(b, log if vname == "en" else None), fid)
        model = contract_model(b, internal, rules_c, links, fid, sha256_file(var_paths[vname]), var_paths[vname], 6,
                               workbook_counts(b.wb))
        models[vname] = model
        dump_json(os.path.join(EXP, f"model_{vname}.json"), model)
    # logistics model (smaller: tables, links, regions)
    lfid = C.FILE_IDS["Logistics.xlsx"]
    lint = logistics_internal(log)
    lmodel = contract_model(log, lint, [], contract_links(A.logistics_links(log, main_book), lfid), lfid,
                            sha256_file(lp), lp, 6, workbook_counts(log.wb))
    dump_json(os.path.join(EXP, "model_logistics.json"), lmodel)
    # model diffs across history
    diffs = model_diffs(hist_books, snaps, po_pairs)
    dump_json(os.path.join(EXP, "model_diffs.json"), diffs)
    # precedents and dependents for listed cells
    pd_ = precedents_dependents(main_book, log)
    dump_json(os.path.join(EXP, "precedents_dependents.json"), pd_)
    # scenarios
    base = {"purch": main_book, "log": log, "rules_internal": rules_internal_en, "file_refs": file_refs,
            "faults": ds.faults, "transition_rules": transition_internal(po_pairs, sh_pairs, n_po, n_sh, VARIANTS["en"])}
    sc_index = []
    for sc in scenarios(snaps[-1], base):
        res = run_scenario(sc, snaps[-1], base)
        doc = {"id": sc["id"], "title": sc["title"], "base_files": ["Purchases.xlsx", "Logistics.xlsx"],
               "base_version": 6, "ops": [contract_op(o) for o in sc["ops"]], "expectation": sc["expect"], **res}
        path = os.path.join(EXP, f"scenario_{sc['id']}.json")
        dump_json(path, doc)
        summ = res.get("impact_report", {}).get("summary")
        sc_index.append({"id": sc["id"], "title": sc["title"], "file": rel(path), "outcome": res["expected_outcome"],
                         "summary": summ,
                         "newly_violated": [x["rule_id"] for x in res.get("impact_report", {}).get("rules", {})
                                            .get("newly_violated", [])],
                         "issues": [i["code"] for i in res.get("op_resolution", {}).get("issues", [])]})
    # faults
    manifest["faults"] = faults_section(ds.faults, models, var_books)
    manifest["variants"] = {v: {"file": var_books[v].file, "model": f"expected/model_{v}.json",
                                "sheets": [var_books[v].display[s] for s in SHEETS], "rtl": VARIANTS[v]["rtl"],
                                "po_date_storage": VARIANTS[v]["po_date"] if v != "en" else "serial",
                                "inv_date_storage": VARIANTS[v]["inv_date"] if v != "en" else "serial"}
                            for v in ("en", "fa", "ar")}
    manifest["logistics"] = {"file": "Logistics.xlsx", "model": "expected/model_logistics.json",
                             "external_links": [{"index": 1, "target": "Purchases.xlsx"}],
                             "cells_reading_purchases": sorted({f"{s}!{r}" for s, r in _ext_users(log)})}
    manifest["history"] = {
        "versions": [{"version": v, "file": f"history/Purchases.v{v}.xlsx", "as_of": VERSION_DATES[v - 1].isoformat(),
                      "rows": {"po": len(s.pos), "po_lines": len(s.lines), "shipments": len(s.shipments),
                               "invoices": len(s.invoices), "payments": len(s.entries)},
                      "incoterm_column": s.incoterm} for v, s in enumerate(snaps, start=1)],
        "current_equals": "history/Purchases.v6.xlsx (byte-identical copy at Purchases.xlsx)",
        "status_transitions": {
            "po": [{"from": a, "to": b, "count": n} for (a, b), n in sorted(po_pairs.items())],
            "shipments": [{"from": a, "to": b, "count": n} for (a, b), n in sorted(sh_pairs.items())],
            "backward_observed": [], "note": "every observed change moves forward; skipped states occur "
                                             "between snapshots"},
        "model_diffs": "expected/model_diffs.json",
    }
    manifest["precedents_dependents"] = "expected/precedents_dependents.json"
    manifest["scenarios"] = sc_index
    manifest["check_values"] = check_values(main_book, log)
    dump_json(os.path.join(HERE, "manifest.json"), manifest)
    print(f"T1: {len(manifest['workbooks'])} workbooks, {len(sc_index)} scenarios, "
          f"{len(models['en']['rules'])} rules")


def _ext_users(log: Book):
    for (sk, r, c), rec in sorted(log.cells.items()):
        if any(p.wb != log.file for p in rec.prec):
            yield sk, f"{col_letter(c)}{r}" if False else ref(r, c)


def logistics_internal(log: Book) -> dict:
    tables = []
    for tid_, t in log.tables.items():
        cols = []
        for i, c in enumerate(t.columns):
            ci = i + 1
            recs = [log.cells.get((t.sheet, r, ci)) for r in range(t.first_row + 1, t.last_row + 1)]
            first = next((x for x in recs if x and x.formula), None)
            typ = "amount" if c.endswith("_AED") else "identifier" if c in ("Ship_ID", "PO_No", "Supplier", "Carrier", "Code") else "text"
            col = {"key": c, "header": c, "letter": col_letter(ci), "type": typ,
                   "role": "calculated" if first else "input", "required": True}
            if c.endswith("_AED"):
                col["currency"] = "AED"
            if first:
                col["formula_first_row"] = "=" + first.formula
            cols.append(col)
        tables.append({"id": tid_, "kind": "range", "sheet": t.sheet, "range": f"A1:{col_letter(len(t.columns))}{t.last_row}",
                       "header_rows": [1], "data_rows": [2, t.last_row], "totals_rows": [], "columns": cols})
    regions = []
    for rid, info in sorted(log.regions.items()):
        cells = sorted(r for (sk, r, c), rec in log.cells.items() if rec.region == rid and rec.formula)
        if cells:
            regions.append({"id": rid, "sheet": info["sheet"], "column": col_letter(info["col"]),
                            "rows": [list(x) for x in A._runs(cells)], "cells": len(cells)})
    return {"tables": tables, "defined_names": [],
            "dependency_summary": {"formula_cells": sum(1 for x in log.cells.values() if x.formula), "regions": regions},
            "editor_compatibility": ["external link to Purchases.xlsx", "SUMPRODUCT over a closed workbook"]}


def model_diffs(books: list[Book], snaps, po_pairs) -> list[dict]:
    out = []
    for i in range(1, len(books)):
        a, b = books[i - 1], books[i]
        ra, rb = A.check_rules(a), A.check_rules(b)
        sa = {r["id"]: r["support"] for r in ra}
        sb = {r["id"]: r["support"] for r in rb}
        changes = []
        ca, cb = a.tables["tblPO"].columns, b.tables["tblPO"].columns
        for c in cb:
            if c not in ca:
                changes.append({"entity": "column", "change": "added", "id": C.cid(c), "table_id": "po",
                                "after": {"letter": col_letter(cb.index(c) + 1), "header": c, "type": "status",
                                          "role": "input", "values": sorted({p.incoterm for p, _ in snaps[i].pos})},
                                "summary": {"key": "model_diff.column_added", "params": {"column": c, "table": "po"}}})
        for c in cb:
            if c in ca and ca.index(c) != cb.index(c):
                changes.append({"entity": "column", "change": "changed", "id": C.cid(c), "table_id": "po",
                                "fields_changed": ["letter"],
                                "before": {"letter": col_letter(ca.index(c) + 1)},
                                "after": {"letter": col_letter(cb.index(c) + 1)}})
                rid = {"Lines": "po_lines_count", "Total_AED": "po_total_aed"}.get(c)
                if rid:
                    changes.append({"entity": "region", "change": "changed", "id": f"po_{C.cid(c)}", "table_id": "po",
                                    "fields_changed": ["range"],
                                    "before": {"column": col_letter(ca.index(c) + 1)},
                                    "after": {"column": col_letter(cb.index(c) + 1)},
                                    "summary": {"key": "model_diff.region_moved",
                                                "params": {"formula_text_unchanged": True}}})
        if len(cb) != len(ca):
            changes.append({"entity": "table", "change": "changed", "id": "po", "table_id": "po",
                            "fields_changed": ["range", "columns"],
                            "before": {"columns": len(ca)}, "after": {"columns": len(cb)}})
        for rid in sorted(set(sb) - set(sa)):
            changes.append({"entity": "rule", "change": "added", "id": "rul_" + rid.lower(), "table_id": "po",
                            "after": {"kind": next(r["kind"] for r in rb if r["id"] == rid)}})
        structural = any(ch["change"] in ("removed",) or ch["entity"] in ("column", "table", "region")
                         for ch in changes)
        out.append({
            "schema_version": 1, "file_id": "fil_purchases", "from_model": f"mv_purchases_v{i}",
            "to_model": f"mv_purchases_v{i + 1}" if changes else None,
            "from_file_version": f"fv_purchases_v{i}", "to_file_version": f"fv_purchases_v{i + 1}",
            "classification": "structural" if structural else ("additive" if changes else "rows_only"),
            "changes": changes,
            "support_changes": [{"rule_id": "rul_" + rid.lower(), "before": sa[rid], "after": sb[rid]}
                                for rid in sorted(set(sa) & set(sb)) if sa[rid] != sb[rid]],
            "affected_tables": sorted({ch["table_id"] for ch in changes if ch.get("table_id")}),
        })
    return out


def precedents_dependents(p: Book, log: Book) -> dict:
    g = A.Graph([p, log])
    po_c = p.extra["ci"]["PO"]
    chk, tot = p.extra["chk_row"], p.extra["tot_row"]
    listed = [("Purchases.xlsx", "PO_Lines", 2, 8), ("Purchases.xlsx", "PO_Lines", 2, 9),
              ("Purchases.xlsx", "PO_Lines", 2, 10), ("Purchases.xlsx", "PO", 2, po_c["Lines"]),
              ("Purchases.xlsx", "PO", 2, po_c["Total_AED"]), ("Purchases.xlsx", "Items", 2, 6),
              ("Purchases.xlsx", "Invoices", 2, 9), ("Purchases.xlsx", "Invoices", 2, 10),
              ("Purchases.xlsx", "Payments", 2, 6), ("Purchases.xlsx", "Payments", 3, 8),
              ("Purchases.xlsx", "Shipments", 1, 11), ("Purchases.xlsx", "Summary", 5, 2),
              ("Purchases.xlsx", "Summary", 5, 3), ("Purchases.xlsx", "Summary", 5, 4),
              ("Purchases.xlsx", "Summary", tot, 3), ("Purchases.xlsx", "Summary", chk, 3),
              ("Purchases.xlsx", "Summary", 3, 3), ("Purchases.xlsx", "Summary", chk + 1, 3),
              ("Logistics.xlsx", "Freight", 2, 3), ("Logistics.xlsx", "Freight", 2, 4),
              ("Logistics.xlsx", "Freight", 2, 6), ("Logistics.xlsx", "Dashboard", 2, 2)]
    books = {p.file: p, log.file: log}
    prec = []
    for wb, sk, r, c in listed:
        rec = books[wb].cells[(sk, r, c)]
        prec.append({"cell": C.addr(books[wb].display[sk], ref(r, c), C.FILE_IDS[wb]), "formula": "=" + rec.formula,
                     "precedents": [dict(x, file_id=C.FILE_IDS.get(x["workbook"])) for x in g.precedents((wb, sk, r, c))],
                     "direct_dependents": A.group_cells({n for n, _d in g.direct_dependents((wb, sk, r, c))}, books)})
    fx_usd = next(rr for rr in range(2, 10) if p.get("FX", rr, 1) == "USD")
    seeds = [("Purchases.xlsx", "PO_Lines", 2, 5), ("Purchases.xlsx", "FX", fx_usd, 2),
             ("Purchases.xlsx", "Shipments", 2, 8), ("Purchases.xlsx", "Invoices", 2, 8),
             ("Purchases.xlsx", "Categories", 2, 1)]
    deps = []
    for s in seeds:
        d, unres = g.dependents([s])
        deps.append({"cell": C.addr(books[s[0]].display[s[1]], ref(s[2], s[3]), C.FILE_IDS[s[0]]),
                     "transitive_dependents": A.group_cells(d, books), "count": len(d),
                     "unresolved": [C.addr(books[n[0]].display[n[1]], ref(n[2], n[3]), C.FILE_IDS[n[0]])
                                    for n in sorted(unres)]})
    return {"note": "precedents are what each formula reads, resolved to A1 ranges (structured references and "
                    "defined names resolved; 'via' is the reference as written). Dependents are formula cells, "
                    "grouped by workbook, sheet and column runs. Dynamic (INDIRECT) reach is flagged.",
            "precedents": prec, "dependents": deps}


def faults_section(f: dict, models: dict, books: dict) -> list[dict]:
    en = books["en"]

    def find(table, col, pred):
        t = en.tables[table]
        for r in range(t.first_row + 1, t.last_row + 1):
            row = {c: en.get(t.sheet, r, i + 1) for i, c in enumerate(t.columns)}
            if pred(row):
                return r
        return None
    inv_rows = [find("Invoices", "Inv_No", lambda r, n=x["invoice"]: r["Inv_No"] == n) for x in f["row_arithmetic"]]
    hc = f["hardcoded_cell"]
    hc_row = find("tblLines", "PO_No", lambda r: r["PO_No"] == hc["po"] and r["Line_No"] == hc["line_no"])
    dup = f["duplicate_invoice"]
    dup_rows = [r for r in range(2, en.tables["Invoices"].last_row + 1) if en.get("Invoices", r, 1) == dup["number"]]
    ship_row = find("Shipments", "Ship_ID", lambda r: r["Ship_ID"] == f["delivery_before_ship"]["shipment"])
    item_row = find("Items", "Item_Code", lambda r: r["Item_Code"] == f["mixed_yeh_key"]["item"])
    orphan_row = find("tblPO", "PO_No", lambda r: r["PO_No"] == f["orphan_supplier"]["po"])
    short = en.cells[("Shipments", 1, 11)].formula
    last_sh = en.tables["Shipments"].last_row
    chk = en.extra["chk_row"]

    def loc(sheet_key, cell):
        return {v: f"{quote_sheet(books[v].display[sheet_key])}!{cell}" for v in books}
    return [
        {"id": "F1", "kind": "row_arithmetic_exceptions", "count": 6,
         "where": [loc("Invoices", f"H{r}") for r in inv_rows], "details": f["row_arithmetic"],
         "caught_by": ["rul_r10"], "how": "Total != Net + VAT beyond 0.005 on six invoice rows"},
        {"id": "F2", "kind": "orphan_supplier_code", "where": [loc("PO", f"C{orphan_row}")],
         "details": f["orphan_supplier"], "caught_by": ["rul_r50", "link exception (validation_list PO.Supplier -> "
                                                                    "Suppliers.Code, kind orphan)"],
         "how": "SUP-031 is not in Suppliers (draft PO with no lines, so totals are unaffected)"},
        {"id": "F3", "kind": "delivery_before_ship", "where": [loc("Shipments", f"E{ship_row}")],
         "details": f["delivery_before_ship"], "caught_by": ["rul_r70"], "how": "Delivery_Date < Ship_Date"},
        {"id": "F4", "kind": "duplicate_invoice_number", "where": [loc("Invoices", f"A{r}") for r in dup_rows],
         "details": dup, "caught_by": ["rul_r41", "rul_r23", "duplicate_key on update_row (scenario S12)"],
         "how": "same Inv_No twice; the ledger's INDEX/MATCH finds the first invoice for both postings, so the "
                "supplier's ledger debits differ from Summary Invoiced_AED"},
        {"id": "F5", "kind": "constant_over_calculated_cell", "where": [loc("PO_Lines", f"J{hc_row}")], "details": hc,
         "caught_by": ["rul_u03", "rul_r02"], "how": "Amount_AED typed at a stale rate 3.67 instead of =H*I"},
        {"id": "F6", "kind": "sum_range_misses_last_row", "where": [loc("Shipments", "K1")],
         "details": {"formula": "=" + short, "last_data_row": last_sh}, "caught_by": ["rul_r32"],
         "how": f"SUM ends at row {last_sh - 1}; row {last_sh} is not covered"},
        {"id": "F7", "kind": "lookup_key_mixed_yeh", "where": [loc("Items", f"D{item_row}"), loc("Items", f"F{item_row}")],
         "details": f["mixed_yeh_key"], "caught_by": ["rul_r58 (exception with lookalike note)",
                                                      "link exception (lookalike_mismatch)"],
         "how": "Persian variant and English file: Arabic ي (U+064A) in the category key; Arabic variant: Persian "
                "ی (U+06CC); VLOOKUP returns #N/A"},
        {"id": "F8", "kind": "indirect_formula", "where": [loc("Summary", "C3")],
         "details": {"formula": "=" + en.cells[("Summary", 3, 3)].formula},
         "caught_by": ["model.unresolved", "impact unresolved when a change reaches FX column B (scenario S04)"],
         "how": "INDIRECT target is computed at run time; never guessed"},
        {"id": "note", "kind": "check_cell", "where": [loc("Summary", f"C{chk}")],
         "details": {"value": en.get("Summary", chk, 3)}, "caught_by": ["rul_r30"],
         "how": "holds (0) in the base; S03 makes it non-zero"},
    ]


def check_values(p: Book, log: Book) -> list[dict]:
    """Sample cell values for readers and engines (full values: the workbooks' cached values)."""
    out = []
    picks = [("Summary", r, c) for r in range(2, p.extra["sel_row"] + 1) for c in range(1, 8)]
    last = p.tables["tblLines"].last_row
    picks += [("PO_Lines", r, c) for r in (2, 3, last // 2, last) for c in range(1, 11)]
    picks += [("Payments", r, c) for r in (2, 3) for c in range(1, 9)]
    picks += [("Shipments", 1, 11)]
    for sk, r, c in picks:
        rec = p.cells.get((sk, r, c))
        if rec is None or rec.value is None:
            continue
        out.append({"cell": f"{quote_sheet(p.display[sk])}!{ref(r, c)}", "workbook": p.file,
                    "value": C.cv(A._j(rec.value)), "formula": ("=" + rec.formula) if rec.formula else None})
    for (sk, r, c), rec in sorted(log.cells.items()):
        if sk == "Dashboard" and rec.value is not None:
            out.append({"cell": f"{sk}!{ref(r, c)}", "workbook": log.file, "value": C.cv(A._j(rec.value)),
                        "formula": ("=" + rec.formula) if rec.formula else None})
    return out


if __name__ == "__main__":
    main()
