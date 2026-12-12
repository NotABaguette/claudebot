"""Helpers for the W2 rule tests: in-memory cell sources and the T1 manifest."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterator, Mapping
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

from desk.interfaces import CellRecord, CellSource
from desk.model.formula import to_r1c1
from desk.types import ExcelError, FileVersionRef, WorkbookModel
from desk.xlsx.reader import as_cell_source, col_index, col_letter, parse_range

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "purchases"
VARIANT_FILES = {"en": "Purchases.xlsx", "fa": "خرید.xlsx", "ar": "مشتريات.xlsx"}


def manifest() -> dict[str, Any]:
    return json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))


@cache
def model(variant: str = "en") -> WorkbookModel:
    data = json.loads((FIXTURES / "expected" / f"model_{variant}.json").read_text(encoding="utf-8"))
    return WorkbookModel.model_validate(data)


def scenario(sid: str) -> dict[str, Any]:
    return json.loads((FIXTURES / "expected" / f"scenario_{sid}.json").read_text(encoding="utf-8"))


def _split(ref: str) -> tuple[int, int]:
    letters = "".join(ch for ch in ref if ch.isalpha())
    return int(ref[len(letters) :]), col_index(letters)


def make_record(sheet: str, ref: str, value: Any, formula: str | None = None) -> CellRecord:
    """A CellRecord from a plain Python value (numbers become exact decimals)."""
    row, col = _split(ref)
    if value is None:
        typ, v = "empty", None
    elif isinstance(value, bool):
        typ, v = "b", value
    elif isinstance(value, int | float | Decimal):
        typ, v = "n", Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
    elif isinstance(value, ExcelError):
        typ, v = "e", value
    elif isinstance(value, dt.date):
        typ = "d"
        v = value if isinstance(value, dt.datetime) else dt.datetime(value.year, value.month, value.day)
    else:
        typ, v = "s", str(value)
    r1c1 = to_r1c1(formula, ref) if formula else None
    return CellRecord(
        sheet=sheet, ref=ref, row=row, col=col, type=typ, value=v, formula=formula, formula_r1c1=r1c1
    )


class MemorySource:
    """A CellSource over records held in memory (row-major order is kept per sheet)."""

    def __init__(self, sheets: Mapping[str, list[CellRecord]], file: FileVersionRef | None = None):
        self._sheets = {name: sorted(recs, key=lambda r: (r.row, r.col)) for name, recs in sheets.items()}
        self._file = file
        self.reads: dict[str, int] = {}

    @classmethod
    def from_rows(cls, sheet: str, rows: list[list[Any]], first_row: int = 1) -> MemorySource:
        recs = []
        for r, row in enumerate(rows, start=first_row):
            for c, value in enumerate(row, start=1):
                formula = None
                if isinstance(value, tuple):
                    value, formula = value
                if value is None and formula is None:
                    continue
                recs.append(make_record(sheet, f"{col_letter(c)}{r}", value, formula))
        return cls({sheet: recs})

    @classmethod
    def load(cls, source: CellSource) -> MemorySource:
        return cls({s: list(source.cells(s)) for s in source.sheet_names()}, source.file)

    @property
    def file(self) -> FileVersionRef | None:
        return self._file

    def sheet_names(self) -> list[str]:
        return list(self._sheets)

    def cells(self, sheet: str, range: str | None = None) -> Iterator[CellRecord]:
        self.reads[sheet] = self.reads.get(sheet, 0) + 1
        recs = self._sheets[sheet]
        if range is None:
            yield from recs
            return
        r1, c1, r2, c2 = parse_range(range)
        for rec in recs:
            if r1 <= rec.row <= r2 and c1 <= rec.col <= c2:
                yield rec

    def cell(self, sheet: str, ref: str) -> CellRecord | None:
        ref = ref.replace("$", "").upper()
        return next((r for r in self._sheets[sheet] if r.ref == ref), None)

    def with_changes(self, changes: Mapping[tuple[str, str], tuple[Any, str | None]]) -> MemorySource:
        """A copy with cells replaced or added: (sheet, ref) -> (value, formula); value None empties."""
        sheets = {name: {r.ref: r for r in recs} for name, recs in self._sheets.items()}
        for (sheet, ref), (value, formula) in changes.items():
            cells = sheets.setdefault(sheet, {})
            if value is None and formula is None:
                cells.pop(ref, None)
            else:
                cells[ref] = make_record(sheet, ref, value, formula)
        return MemorySource({n: list(c.values()) for n, c in sheets.items()}, self._file)


@cache
def base_source(variant: str = "en") -> MemorySource:
    return MemorySource.load(as_cell_source(FIXTURES / VARIANT_FILES[variant]))


def scenario_after(sid: str) -> MemorySource:
    """The Purchases workbook after a manifest scenario, from the scenario's moved values (formula cells
    carry the generator's recalculated values)."""
    s = scenario(sid)
    sheet_names = set(base_source().sheet_names())
    changes: dict[tuple[str, str], tuple[Any, str | None]] = {}
    for mv in s["values_moved"]:
        if mv["workbook"] != "Purchases.xlsx" or mv["sheet"] not in sheet_names:
            continue
        old = base_source().cell(mv["sheet"], mv["cell"])
        formula = mv["formula"] if mv["formula"] is not None else (old.formula if old else None)
        changes[(mv["sheet"], mv["cell"])] = (mv["after"], formula)
    return base_source().with_changes(changes)
