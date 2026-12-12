"""Helpers for the X4 cell-diff tests: small workbooks written with the fixtures' raw OOXML writer."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from x3_util import Workbook, vba_project_bin

from desk.xlsx.diff import CellChange, CellDiffResult


@dataclass(frozen=True)
class F:
    """A formula cell: formula text without '=', and its cached value."""

    formula: str
    cached: Any = None


@dataclass(frozen=True)
class S:
    """A styled value."""

    value: Any
    fmt: str = "General"
    bold: bool = False
    fill: str | None = None


def book(
    path: Path,
    sheets: dict[str, dict[str, Any]],
    *,
    names: dict[str, str] | None = None,
    macro: str | None = None,
    links: list[tuple[str, list[str]]] | None = None,
    rtl: tuple[str, ...] = (),
    protect: tuple[str, ...] = (),
) -> Path:
    """Write a workbook: ``{sheet: {A1: value | F(...) | S(...)}}``."""
    wb = Workbook(macro=macro is not None)
    for name, cells in sheets.items():
        ws = wb.add_sheet(name, rtl=name in rtl)
        if name in protect:
            ws.protection = True
        for ref, spec in cells.items():
            if isinstance(spec, F):
                ws.set(ref, spec.cached, spec.formula)
            elif isinstance(spec, S):
                ws.set(ref, spec.value, None, wb.styles.get(spec.fmt, bold=spec.bold, fill=spec.fill))
            else:
                ws.set(ref, spec)
    for n, formula in (names or {}).items():
        wb.define_name(n, formula)
    if macro is not None:
        wb.code_name = "ThisWorkbook"
        wb.sheets[0].code_name = "Sheet1"
        wb.vba_bin = vba_project_bin(["Sheet1"], "Module1", macro)
    for target, link_sheets in links or []:
        wb.add_external_link(target, link_sheets, {s: {"A1": 1} for s in link_sheets})
    wb.save(str(path))
    return path


def table(header: list[str], rows: list[list[Any]], top: int = 1, left: str = "A") -> dict[str, Any]:
    """Cells of a header row and data rows starting at ``top``."""
    from desk.xlsx.reader import col_index, col_letter

    c0 = col_index(left)
    out: dict[str, Any] = {}
    for j, h in enumerate(header):
        out[f"{col_letter(c0 + j)}{top}"] = h
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            if v is not None:
                out[f"{col_letter(c0 + j)}{top + 1 + i}"] = v
    return out


def where(r: CellDiffResult, kind: str | None = None) -> set[tuple[str, str]]:
    return {(c.sheet, c.ref) for c in r.changes if kind is None or c.kind == kind}


def one(r: CellDiffResult, sheet: str, ref: str) -> CellChange:
    hits = [c for c in r.changes if c.sheet == sheet and c.ref == ref]
    assert len(hits) == 1, (sheet, ref, hits)
    return hits[0]
