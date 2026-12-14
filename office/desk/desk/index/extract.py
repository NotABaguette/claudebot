"""Text chunks with citations: xlsx by sheet and cell, pdf by page, docx by paragraph, text by line.

Every chunk carries a locator, which a search hit cites (the file path plus page, sheet and cell, paragraph
or line). Extraction uses the Desk's own readers (pdf through P1, so hidden text is not indexed).
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Any

from desk.pipeline import formats

CHUNK_CHARS = 1500
MAX_CHUNKS = 400
XLSX_ROWS = 40
MAX_XLSX_CELLS = 40_000
MAX_PDF_PAGES = 200


@dataclass
class Chunk:
    text: str
    locator: dict[str, Any] = field(default_factory=dict)


def chunks_of(path: str, data: bytes) -> list[Chunk]:
    kind = formats.kind_of(path)
    if kind == "xlsx":
        out = _xlsx(data)
    elif kind == "pdf":
        out = _pdf(data)
    elif kind == "docx":
        out = _blocks(formats.docx_text(data).split("\n"), "paragraph")
    elif kind == "text":
        out = _blocks(formats.decode_text(data)[: formats.MAX_TEXT_CHARS].split("\n"), "line")
    else:
        out = []
    return [c for c in out if c.text.strip()][:MAX_CHUNKS]


def indexable(path: str) -> bool:
    return formats.kind_of(path) != "other"


def _blocks(lines: list[str], unit: str) -> list[Chunk]:
    """Consecutive non-blank lines (or paragraphs) up to CHUNK_CHARS. The locator names the first one's
    number and keeps every line's number under "n", so a hit can cite the exact line."""
    out: list[Chunk] = []
    buf: list[str] = []
    nums: list[int] = []
    size = 0
    for i, line in enumerate(lines, 1):
        if not line.strip():
            continue
        if size + len(line) > CHUNK_CHARS and buf:
            out.append(Chunk("\n".join(buf), {unit: nums[0], "n": nums}))
            buf, nums, size = [], [], 0
        buf.append(line[: CHUNK_CHARS * 2])
        nums.append(i)
        size += len(line)
    if buf:
        out.append(Chunk("\n".join(buf), {unit: nums[0], "n": nums}))
    return out


def _xlsx(data: bytes) -> list[Chunk]:
    """Blocks of XLSX_ROWS rows per sheet. Each line is "B7: value" so a hit can cite its cell."""
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out: list[Chunk] = []
    cells = 0
    try:
        for ws in wb.worksheets:
            lines: list[str] = []
            first = last = 0
            for r, row in enumerate(ws.iter_rows(values_only=True), 1):
                vals = [(c, v) for c, v in enumerate(row, 1) if v is not None and str(v).strip()]
                if vals:
                    if not lines:
                        first = r
                    last = r
                    lines += [f"{get_column_letter(c)}{r}: {str(v)[:300]}" for c, v in vals]
                    cells += len(vals)
                if lines and (r - first + 1 >= XLSX_ROWS):
                    out.append(Chunk("\n".join(lines), {"sheet": ws.title, "range": f"{first}:{last}"}))
                    lines = []
                if cells > MAX_XLSX_CELLS:
                    break
            if lines:
                out.append(Chunk("\n".join(lines), {"sheet": ws.title, "range": f"{first}:{last}"}))
            if cells > MAX_XLSX_CELLS:
                break
    finally:
        wb.close()
    return out


def _pdf(data: bytes) -> list[Chunk]:
    got = formats.pdf_text(data, 1, MAX_PDF_PAGES)
    out: list[Chunk] = []
    for p in got["pages"]:
        text = p["text"] or ""
        for i in range(0, len(text), CHUNK_CHARS):
            out.append(Chunk(text[i : i + CHUNK_CHARS], {"page": p["page"]}))
    return out


def cite(path: str, locator: dict[str, Any], cell: str | None = None) -> str:
    """A human citation: "/Finance/q3.xlsx, Budget!B7", "/a.pdf, page 3", "/a.docx, paragraph 12"."""
    if "sheet" in locator:
        return (
            f"{path}, {locator['sheet']}!{cell}"
            if cell
            else f"{path}, {locator['sheet']} rows {locator['range']}"
        )
    if "page" in locator:
        return f"{path}, page {locator['page']}"
    if "paragraph" in locator:
        return f"{path}, paragraph {locator['paragraph']}"
    if "line" in locator:
        return f"{path}, line {locator['line']}"
    return path


def refine(text: str, locator: dict[str, Any], words: list[str]) -> tuple[dict[str, Any], str | None]:
    """The locator of the first line of a chunk that contains a query word: its cell for xlsx, its line
    or paragraph number otherwise. The per-line numbers ("n") are dropped from what is returned."""
    loc = {k: v for k, v in locator.items() if k != "n"}
    if "sheet" in loc:
        cell = cell_for(text, words)
        return ({**loc, "cell": cell} if cell else loc), cell
    nums = locator.get("n")
    unit = "line" if "line" in loc else "paragraph" if "paragraph" in loc else None
    if unit and isinstance(nums, list):
        for i, line in enumerate(text.split("\n")):
            if i < len(nums) and any(w in line.lower() for w in words):
                loc[unit] = nums[i]
                break
    return loc, None


def cell_for(text: str, words: list[str]) -> str | None:
    """The first "B7: ..." line of an xlsx chunk that contains a query word."""
    for line in text.split("\n"):
        ref, _, val = line.partition(": ")
        if val and any(w in val.lower() for w in words):
            return ref
    return None
