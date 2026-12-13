"""The case's reconciliation report, as a printable PDF and an xlsx workbook."""

from __future__ import annotations

import io
from typing import Any

from desk.integrity.pdfwrite import PdfWriter, text_width

STATUS_FILL = {
    "pass": (0.80, 0.94, 0.81),
    "fail": (1.0, 0.80, 0.80),
    "missing": (1.0, 0.92, 0.61),
    "stale": (0.85, 0.85, 1.0),
    "not_applicable": (0.92, 0.92, 0.92),
}


def _clip(s: str, width: float, size: float) -> str:
    s = str(s)
    while s and text_width(s, size) > width:
        s = s[:-2] + "~" if len(s) > 2 else ""
    return s


def pdf_report(summary: dict[str, Any], results: list[dict[str, Any]], recons: list[dict[str, Any]]) -> bytes:
    w = PdfWriter(title=f"Integrity report {summary['id']}")
    y = 60.0

    def need(h: float) -> None:
        nonlocal y
        if y + h > 800:
            w.new_page()
            y = 50.0

    w.text(50, y, "Document integrity report", 16, bold=True)
    y += 20
    w.text(50, y, f"Case {summary['id']}: {summary.get('title') or ''}", 10)
    y += 14
    status = summary["status"] + (
        f" by {summary['approved_by']} at {summary['approved_at']}" if summary.get("approved_by") else ""
    )
    w.text(
        50,
        y,
        f"Pack: {summary['pack_id']}   Status: {status}   Checked: {summary.get('checked_at') or 'never'}",
        9,
    )
    y += 14
    counts = ", ".join(f"{k}: {v}" for k, v in sorted(summary.get("counts", {}).items()))
    w.text(50, y, f"Checks: {counts}   Blockers: {len(summary.get('blockers', []))}", 9)
    y += 22
    w.text(50, y, "Documents (sha256 of the version checked)", 11, bold=True)
    y += 14
    for d in summary["documents"]:
        need(12)
        w.text(50, y, _clip(f"{d['name']} v{d['version']} [{d.get('doc_type') or d['kind']}]", 230, 8), 8)
        w.text(290, y, d["sha256"], 7)
        y += 11
    y += 12
    w.text(50, y, "Checks", 11, bold=True)
    y += 14
    for r in results:
        need(24)
        w.rect(50, y - 9, 70, 12, fill=STATUS_FILL.get(r["status"], (1, 1, 1)))
        w.text(53, y, r["status"].upper(), 7, bold=True)
        w.text(126, y, _clip(r["title"], 410, 8), 8)
        y += 11
        extra = r.get("exception")
        vals = r.get("detail", {}).get("values")
        if extra:
            w.text(
                126,
                y,
                _clip(
                    f"Exception accepted by {extra['by']}: {extra['reason']}"
                    + ("" if extra["valid"] else " (lapsed)"),
                    410,
                    7,
                ),
                7,
            )
            y += 10
        elif r["status"] != "pass" and vals:
            w.text(126, y, _clip("; ".join(f"{k} = {v}" for k, v in vals.items()), 410, 7), 7)
            y += 10
        elif r["status"] != "pass" and r.get("detail", {}).get("a") is not None:
            a, b = r["detail"]["a"], r["detail"]["b"]
            w.text(126, y, _clip(f"pass A: {a and a['raw']!r} / pass B: {b and b['raw']!r}", 410, 7), 7)
            y += 10
    for rec in recons:
        need(40)
        y += 12
        w.text(50, y, _clip(f"Report {rec['file']} ({rec['report']})", 490, 11), 11, bold=True)
        y += 14
        for c in rec["cells"]:
            if c["status"] == "match":
                continue
            need(11)
            w.text(
                50,
                y,
                _clip(
                    f"{c['sheet']}!{c['cell']} {c['status']}: sheet {c.get('value')!r}, documents {c.get('source')!r} ({c['expr']})",
                    490,
                    7,
                ),
                7,
            )
            y += 10
        ok = rec["counts"].get("match", 0)
        w.text(50, y, f"{ok} cell(s) match their source.", 7)
        y += 10
    need(20)
    y += 14
    w.text(
        50,
        y,
        "Values are read from the documents' text layer twice, independently; every cell and check cites its source.",
        7,
    )
    return w.to_bytes()


def xlsx_report(
    summary: dict[str, Any],
    results: list[dict[str, Any]],
    recons: list[dict[str, Any]],
    fields: list[dict[str, Any]],
) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    for row in [
        ["Case", summary["id"]],
        ["Title", summary.get("title")],
        ["Pack", summary["pack_id"]],
        ["Status", summary["status"]],
        ["Approved by", summary.get("approved_by")],
        ["Approved at", summary.get("approved_at")],
    ]:
        ws.append(row)
    ws.append([])
    ws.append(["Document", "Version", "Type", "sha256"])
    for d in summary["documents"]:
        ws.append([d["name"], d["version"], d.get("doc_type") or d["kind"], d["sha256"]])
    cs = wb.create_sheet("Checks")
    cs.append(["Check", "Title", "Status", "Severity", "Values", "Exception by", "Exception reason"])
    fills = {"pass": "C6EFCE", "fail": "FFC7CE", "missing": "FFEB9C", "stale": "D9D9FF"}
    for r in results:
        e = r.get("exception") or {}
        vals = r.get("detail", {}).get("values")
        cs.append(
            [
                r["id"],
                r["title"],
                r["status"],
                r["severity"],
                "; ".join(f"{k} = {v}" for k, v in (vals or {}).items()),
                e.get("by"),
                e.get("reason"),
            ]
        )
        if r["status"] in fills:
            cs.cell(cs.max_row, 3).fill = PatternFill("solid", fgColor=fills[r["status"]])
    fs = wb.create_sheet("Fields")
    fs.append(["Document", "Field", "Value", "Agree", "Pass A", "Pass B", "Page", "Box", "Source text"])
    for f in fields:
        fs.append(
            [
                f["file"],
                f["field"],
                _s(f["value"]),
                "yes" if f["agree"] else "NO",
                _s(f.get("a")),
                _s(f.get("b")),
                f.get("page"),
                f.get("box"),
                f.get("text"),
            ]
        )
    rs = wb.create_sheet("Reconciliation")
    rs.append(["Report", "Sheet", "Cell", "Status", "Sheet value", "Document value", "Source"])
    for rec in recons:
        for c in rec["cells"]:
            rs.append(
                [
                    rec["file"],
                    c["sheet"],
                    c["cell"],
                    c["status"],
                    _s(c.get("value")),
                    _s(c.get("source")),
                    c["expr"],
                ]
            )
    for sh in wb.worksheets:
        for cell in sh[1]:
            cell.font = Font(bold=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _s(v: Any) -> Any:
    return v if isinstance(v, (int, float, str)) or v is None else str(v)


def field_rows(extractions: dict[str, Any]) -> list[dict[str, Any]]:
    """Every extracted value with its citation, for the Fields sheet."""
    out = []
    for name, ex in sorted(extractions.items()):
        items = [(k, f) for k, f in ex.fields.items()] + [
            (f"{t}[{i}].{k}", c)
            for t, rows in ex.tables.items()
            for i, row in enumerate(rows, 1)
            for k, c in row.items()
        ]
        for k, f in items:
            cit = (f.a and f.a.citation) or (f.b and f.b.citation)
            out.append(
                {
                    "file": name,
                    "field": k,
                    "value": f.value,
                    "agree": f.agree,
                    "a": f.a and f.a.value,
                    "b": f.b and f.b.value,
                    "page": cit.page if cit else None,
                    "box": ",".join(f"{v:.0f}" for v in cit.box) if cit else None,
                    "text": cit.text if cit else None,
                }
            )
    return out
