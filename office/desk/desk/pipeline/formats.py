"""Reading, converting and creating office files in memory, on top of the Desk's own readers.

xlsx goes through the X1 reader (desk.xlsx.reader) and the X2 surgical patcher; PDF through P1
(desk.pdf.ingest + textlayer, which strips text the rendered page does not show); docx is read from its
WordprocessingML with a hardened XML parser. Every function takes and returns bytes, so nothing here
touches the library or the network.
"""

from __future__ import annotations

import csv
import io
import tempfile
import zipfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

from desk.interfaces import DeskError
from desk.types import Reason, ReasonCode

Kind = Literal["xlsx", "docx", "pdf", "text", "other"]

TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ".yaml", ".yml", ".log", ".ini"}
MAX_TEXT_CHARS = 200_000
MAX_CELLS = 5_000


def kind_of(path: str) -> Kind:
    ext = Path(path).suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        return "xlsx"
    if ext == ".docx":
        return "docx"
    if ext == ".pdf":
        return "pdf"
    if ext in TEXT_EXT:
        return "text"
    return "other"


def refuse(code: ReasonCode, message: str, **params: Any) -> DeskError:
    return DeskError(
        Reason(code=code, message=message, params={k: v for k, v in params.items() if v is not None})
    )


@contextmanager
def as_file(data: bytes, suffix: str) -> Iterator[Path]:
    """The bytes as a private temporary file (the X1/X2 code works on paths)."""
    with tempfile.TemporaryDirectory(prefix="desk-") as d:
        p = Path(d) / f"in{suffix}"
        p.write_bytes(data)
        yield p


def clip(text: str, max_chars: int) -> tuple[str, bool]:
    limit = max(1, min(max_chars, MAX_TEXT_CHARS))
    return (text, False) if len(text) <= limit else (text[:limit], True)


# ---------------------------------------------------------------------------- text


def decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise refuse(ReasonCode.unsupported_media_type, "not a UTF-8 or UTF-16 text file")


# ---------------------------------------------------------------------------- xlsx


def xlsx_sheets(data: bytes) -> list[str]:
    from desk.xlsx.reader import sheet_names

    with as_file(data, ".xlsx") as p:
        return sheet_names(p)


def xlsx_read(
    data: bytes, file_ref: Any, sheet: str | None, cell_range: str | None, max_cells: int = 2000
) -> dict[str, Any]:
    """Cells of one sheet (the first by default) through X1's ``inspect``: values, formulas, formats."""
    from desk.xlsx.reader import inspect, sheet_names

    max_cells = max(1, min(max_cells, MAX_CELLS))
    with as_file(data, ".xlsx") as p:
        names = sheet_names(p)
        if not names:
            raise refuse(ReasonCode.missing_sheet, "the workbook has no worksheets")
        s = sheet or names[0]
        if s not in names:
            raise refuse(ReasonCode.missing_sheet, f"no sheet named {s!r}", sheets=", ".join(names)[:500])
        res = inspect(p, s, cell_range or "A1:ZZ2000", file_ref, max_cells=max_cells)
    cells = [
        {
            "cell": c.cell,
            **_plain(c.value.model_dump(mode="json")),
            **({"formula": c.formula} if c.formula else {}),
        }
        for c in res.cells
    ]
    return {"sheets": names, "sheet": s, "range": res.range, "cells": cells, "truncated": res.truncated}


def _plain(v: Mapping[str, Any]) -> dict[str, Any]:
    t = v.get("type")
    if t == "empty":
        return {"value": None}
    if t == "number":
        return {"value": v.get("value"), "type": "number"}
    return {"value": v.get("value"), "type": t}


def xlsx_to_csv(data: bytes, sheet: str | None) -> tuple[str, str]:
    """One sheet as CSV (cached values, as Excel last showed them)."""
    from desk.xlsx.reader import read_cells, sheet_names, to_cell_value

    with as_file(data, ".xlsx") as p:
        names = sheet_names(p)
        if not names:
            raise refuse(ReasonCode.missing_sheet, "the workbook has no worksheets")
        s = sheet or names[0]
        if s not in names:
            raise refuse(ReasonCode.missing_sheet, f"no sheet named {s!r}")
        grid: dict[int, dict[int, str]] = {}
        max_col = 0
        for rec in read_cells(p, [s], r1c1=False, ranges=False):
            v = to_cell_value(rec).model_dump(mode="json")
            val = v.get("value")
            grid.setdefault(rec.row, {})[rec.col] = "" if val is None else str(val)
            max_col = max(max_col, rec.col)
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    for r in range(1, (max(grid) if grid else 0) + 1):
        row = grid.get(r, {})
        w.writerow([row.get(c, "") for c in range(1, max_col + 1)])
    return s, out.getvalue()


def cell_value(v: Any) -> dict[str, Any]:
    """A bot's plain value as a contract CellValue. Text starting with '=' is refused: the patcher writes
    values into input cells, never formulas."""
    if v is None:
        return {"type": "empty"}
    if isinstance(v, bool):
        return {"type": "bool", "value": v}
    if isinstance(v, (int, float)):
        try:
            return {"type": "number", "value": str(Decimal(str(v)))}
        except InvalidOperation as e:
            raise refuse(ReasonCode.unparseable_value, f"not a number: {v!r}") from e
    if isinstance(v, str):
        if v.startswith("="):
            raise refuse(ReasonCode.formula_replaced, "formulas cannot be written; send a value")
        return {"type": "text", "value": v}
    raise refuse(ReasonCode.type_mismatch, f"unsupported value: {type(v).__name__}")


def xlsx_patch(data: bytes, file_id: str, edits: Sequence[Mapping[str, Any]]) -> tuple[bytes, Any]:
    """Apply [{sheet, cell, value}] with X2's SurgicalPatcher; returns (new bytes, PatchReport).
    Raises PatchRefused (formula cell, merged non-anchor, missing sheet ...) with nothing written."""
    from desk.types import WriteCellOp
    from desk.xlsx.patcher import SurgicalPatcher

    ops = [
        WriteCellOp.model_validate(
            {
                "kind": "write_cell",
                "file_id": file_id,
                "sheet": e["sheet"],
                "cell": str(e["cell"]).replace("$", "").upper(),
                "value": cell_value(e.get("value")),
                "op_index": i,
            }
        )
        for i, e in enumerate(edits)
    ]
    with tempfile.TemporaryDirectory(prefix="desk-") as d:
        src, dst = Path(d) / "in.xlsx", Path(d) / "out.xlsx"
        src.write_bytes(data)
        report = SurgicalPatcher().apply_cell_ops(src, ops, dst, file_id=file_id)
        return dst.read_bytes(), report


def xlsx_create(sheets: Mapping[str, Sequence[Sequence[Any]]]) -> bytes:
    """A new workbook from {sheet: rows}. Values only: text starting with '=' is stored as text."""
    from openpyxl import Workbook

    wb = Workbook()
    first = True
    for name, rows in (sheets or {"Sheet1": []}).items():
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = str(name)[:31]
        for r, row in enumerate(rows, start=1):
            for c, v in enumerate(row, start=1):
                cell = ws.cell(row=r, column=c)
                if isinstance(v, str) and v.startswith("="):
                    cell.value = v
                    cell.data_type = "s"
                else:
                    cell.value = v
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------- docx

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def docx_text(data: bytes) -> str:
    """Paragraphs and table rows of a .docx body as plain text (tables tab-separated)."""
    from defusedxml import ElementTree as DET

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > 50 * 1024 * 1024:
                raise refuse(ReasonCode.file_too_large, "document.xml is too large")
            root = DET.fromstring(z.read(info))
    except (zipfile.BadZipFile, KeyError) as e:
        raise refuse(ReasonCode.unsafe_file, "not a readable .docx package") from e
    body = root.find(f"{_W}body")
    lines: list[str] = []

    def para(p: Any) -> str:
        parts = []
        for el in p.iter():
            if el.tag == f"{_W}t":
                parts.append(el.text or "")
            elif el.tag == f"{_W}tab":
                parts.append("\t")
            elif el.tag in (f"{_W}br", f"{_W}cr"):
                parts.append("\n")
        return "".join(parts)

    for el in list(body) if body is not None else []:
        if el.tag == f"{_W}p":
            lines.append(para(el))
        elif el.tag == f"{_W}tbl":
            for tr in el.iter(f"{_W}tr"):
                lines.append(
                    "\t".join(" ".join(para(p) for p in tc.iter(f"{_W}p")) for tc in tr.iter(f"{_W}tc"))
                )
    return "\n".join(lines)


_CT = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    "</Types>"
)
_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>'
)


def docx_create(text: str) -> bytes:
    """A minimal .docx, one paragraph per line (right-to-left when a line starts in Persian or Arabic)."""
    from xml.sax.saxutils import escape

    paras = []
    for line in text.split("\n"):
        rtl = any("\u0590" <= ch <= "\u08ff" for ch in line[:40])
        ppr = "<w:pPr><w:bidi/></w:pPr>" if rtl else ""
        rpr = "<w:rPr><w:rtl/></w:rPr>" if rtl else ""
        paras.append(f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{escape(line)}</w:t></w:r></w:p>')
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(paras)}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/document.xml", doc)
    return buf.getvalue()


# ---------------------------------------------------------------------------- pdf


def pdf_text(data: bytes, first_page: int = 1, max_pages: int = 20) -> dict[str, Any]:
    """Visible text of up to ``max_pages`` pages through P1 (hidden text is stripped by page_words)."""
    from desk.pdf.ingest import PdfError, ingest
    from desk.pdf.textlayer import page_words

    try:
        doc = ingest(data)
    except PdfError as e:
        raise refuse(ReasonCode.unsafe_file, f"cannot read this PDF: {e}") from e
    n = len(doc.pages)
    start = max(1, first_page)
    end = min(n, start + max(1, min(max_pages, 100)) - 1)
    pages = [{"page": i, "text": page_words(doc, i).text} for i in range(start, end + 1)]
    return {"page_count": n, "pages": pages, "more": end < n}
