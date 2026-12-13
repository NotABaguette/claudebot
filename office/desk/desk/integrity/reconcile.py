"""Excel reconciliation: every mapped report cell against the source field it claims to show.

A report mapping (in the pack) says which cell shows which expression over the case's documents. Each
cell is compared within its tolerance and gets a status: match, mismatch, missing_source (the documents
do not say), or unmapped (a filled cell nobody can trace to a source). The annotated copy marks each cell
with a fill and a comment citing the source; the original workbook is never modified.
"""

from __future__ import annotations

import io
from typing import Any

from desk.integrity import expr
from desk.integrity.pack import ReportDef

GREEN, RED, AMBER, GREY = "C6EFCE", "FFC7CE", "FFEB9C", "E7E6E6"


def _cmp(cell: Any, src: Any, tol: float | None, default_tol: float) -> bool:
    a, b = expr.to_number(cell), expr.to_number(src)
    if a is not None and b is not None:
        return abs(a - b) <= (tol if tol is not None else default_tol) + 1e-9
    da, db = expr.to_date(cell), expr.to_date(src)
    if da and db:
        return da == db
    return expr.norm_text(cell) == expr.norm_text(src) or (expr.fuzzy_ratio(cell, src) or 0) >= 0.97


def reconcile(
    data: bytes, rep: ReportDef, scope: dict[str, Any], file: str, default_tol: float = 0.01
) -> dict[str, Any]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), data_only=True)
    ev = expr.Evaluator(scope, default_tol=default_tol)
    cells: list[dict[str, Any]] = []
    mapped: dict[str, set[str]] = {}

    def one(
        sheet: str,
        ref: str,
        src_expr: str,
        tol: float | None,
        label: str,
        local: dict[str, Any] | None = None,
    ) -> None:
        if sheet not in wb.sheetnames:
            cells.append(
                {"sheet": sheet, "cell": ref, "expr": src_expr, "status": "missing_sheet", "label": label}
            )
            return
        v = wb[sheet][ref].value
        try:
            src = ev.eval(src_expr, local)
        except expr.ExprError as e:
            cells.append(
                {
                    "sheet": sheet,
                    "cell": ref,
                    "expr": src_expr,
                    "status": "missing_source",
                    "value": v,
                    "error": str(e),
                    "label": label,
                }
            )
            return
        mapped.setdefault(sheet, set()).add(ref)
        status = (
            "missing_source" if src is None else "match" if _cmp(v, src, tol, default_tol) else "mismatch"
        )
        cells.append(
            {
                "sheet": sheet,
                "cell": ref,
                "expr": src_expr,
                "status": status,
                "value": _plain(v),
                "source": _plain(src),
                "label": label,
            }
        )

    for c in rep.cells:
        one(c.sheet or rep.sheet or wb.sheetnames[0], c.cell, c.expr, c.tolerance, c.label)
    for t in rep.tables:
        sheet = t.sheet or rep.sheet or wb.sheetnames[0]
        rows = ev.eval(t.source)
        rows = rows if isinstance(rows, list) else []
        for k, row in enumerate(rows):
            for col, src_expr in t.columns.items():
                one(
                    sheet,
                    f"{col}{t.start_row + k}",
                    src_expr,
                    t.tolerance,
                    f"{t.source}[{k + 1}]",
                    {"row": row, "i": k},
                )
        if sheet in wb.sheetnames:  # rows in the sheet beyond what the documents hold
            ws = wb[sheet]
            r = t.start_row + len(rows)
            while r <= ws.max_row and any(ws[f"{c}{r}"].value not in (None, "") for c in t.columns):
                for col in t.columns:
                    ref = f"{col}{r}"
                    mapped.setdefault(sheet, set()).add(ref)
                    cells.append(
                        {
                            "sheet": sheet,
                            "cell": ref,
                            "expr": f"{t.source}[{r - t.start_row + 1}]",
                            "status": "missing_source",
                            "value": _plain(ws[ref].value),
                            "label": "row not in the documents",
                        }
                    )
                r += 1
    if rep.flag_unmapped:
        for sheet, refs in mapped.items():
            ws = wb[sheet]
            mapped_cols = {"".join(ch for ch in x if ch.isalpha()) for x in refs}
            for row in ws.iter_rows(min_row=2):
                for c in row:
                    if c.value in (None, "") or c.coordinate in refs or c.column_letter not in mapped_cols:
                        continue
                    cells.append(
                        {
                            "sheet": sheet,
                            "cell": c.coordinate,
                            "expr": "",
                            "status": "unmapped",
                            "value": _plain(c.value),
                            "label": "no source mapped",
                        }
                    )
    counts: dict[str, int] = {}
    for c in cells:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    return {"file": file, "report": rep.name, "cells": cells, "counts": counts}


def annotated_copy(data: bytes, rec: dict[str, Any], citations: dict[str, str] | None = None) -> bytes:
    """A copy of the workbook with every checked cell coloured and commented. The original is untouched."""
    from openpyxl import load_workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import PatternFill

    wb = load_workbook(io.BytesIO(data))
    colours = {"match": GREEN, "mismatch": RED, "missing_source": AMBER, "unmapped": GREY}
    for c in rec["cells"]:
        if c["sheet"] not in wb.sheetnames or c["status"] not in colours:
            continue
        cell = wb[c["sheet"]][c["cell"]]
        cell.fill = PatternFill("solid", fgColor=colours[c["status"]])
        why = {
            "match": f"Matches {c['expr']} = {c.get('source')!r}",
            "mismatch": f"MISMATCH: the documents say {c.get('source')!r} ({c['expr']})",
            "missing_source": f"No source: {c['expr'] or 'not in the documents'}",
            "unmapped": "No source document is mapped to this cell",
        }[c["status"]]
        cite = (citations or {}).get(c["expr"])
        cell.comment = Comment(why + (f"\nSource: {cite}" if cite else ""), "Forge integrity desk")
    if "Integrity" not in wb.sheetnames:
        ws = wb.create_sheet("Integrity")
        ws.append(["Sheet", "Cell", "Status", "Value", "Source value", "Source"])
        for c in rec["cells"]:
            ws.append(
                [c["sheet"], c["cell"], c["status"], _str(c.get("value")), _str(c.get("source")), c["expr"]]
            )
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _plain(v: Any) -> Any:
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10]
    return v


def _str(v: Any) -> Any:
    return v if isinstance(v, (int, float, str)) or v is None else str(v)
