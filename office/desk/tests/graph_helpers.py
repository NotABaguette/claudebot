"""Helpers for the W3 graph tests: in-memory workbooks and a naive per-cell graph to compare with."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping, Sequence

from desk.interfaces import CellRecord, Protection, Region, SheetInfo, TableObject, WorkbookStructure
from desk.model import formula as fm
from desk.model.graph import BookCells, parse_range
from desk.types import DefinedName, ExternalWorkbook
from desk.xlsx.reader import to_r1c1 as x1_r1c1

Cell = tuple[str, int, int]  # (sheet, row, col)


def structure(
    sheets: Sequence[str],
    *,
    names: Mapping[str, str] | None = None,
    tables: Sequence[TableObject] = (),
    links: Mapping[int, str] | None = None,
) -> WorkbookStructure:
    return WorkbookStructure(
        sheets=tuple(
            SheetInfo(name=s, index=i, state="visible", rtl=False, used_range=None, protected=False, part="")
            for i, s in enumerate(sheets)
        ),
        table_objects=tuple(tables),
        defined_names=tuple(DefinedName(name=k, refers_to=v) for k, v in (names or {}).items()),
        data_validations=(),
        conditional_formats=(),
        external_links=tuple(
            ExternalWorkbook(index=i, target=t, resolved=False) for i, t in (links or {}).items()
        ),
        protection=Protection(workbook_structure=False, sheets={}),
        has_macros=False,
    )


def a1(r: int, c: int) -> str:
    return f"{fm.index_to_col(c)}{r}"


def cell_records(formulas: Mapping[Cell, str], sheet_order: Sequence[str]) -> list[CellRecord]:
    """Formula cells in reader order with X1's R1C1 text."""
    rank = {s: i for i, s in enumerate(sheet_order)}
    out = []
    for (s, r, c), f in sorted(formulas.items(), key=lambda kv: (rank[kv[0][0]], kv[0][1], kv[0][2])):
        ref = a1(r, c)
        out.append(
            CellRecord(
                sheet=s, ref=ref, row=r, col=c, type="n", value=None, formula=f, formula_r1c1=x1_r1c1(f, ref)
            )
        )
    return out


def book(
    file_id: str,
    formulas: Mapping[Cell, str],
    sheets: Sequence[str],
    *,
    name: str | None = None,
    names: Mapping[str, str] | None = None,
    tables: Sequence[TableObject] = (),
    links: Mapping[int, str] | None = None,
    extra: Iterable[CellRecord] = (),
) -> BookCells:
    cells = cell_records(formulas, sheets)
    if extra:
        rank = {s: i for i, s in enumerate(sheets)}
        cells = sorted([*cells, *extra], key=lambda c: (rank[c.sheet], c.row, c.col))
    return BookCells(
        file_id=file_id,
        structure=structure(sheets, names=names, tables=tables, links=links),
        cells=cells,
        name=name or f"{file_id}.xlsx",
    )


def region_cells(
    regions: Iterable[Region], clip: tuple[int, int] | None = None
) -> set[tuple[str, str, int, int]]:
    out = set()
    for g in regions:
        r1, c1, r2, c2 = parse_range(g.range)
        if clip:
            r2, c2 = min(r2, clip[0]), min(c2, clip[1])
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                out.add((g.file_id, g.sheet, r, c))
    return out


class NaiveGraph:
    """Every formula cell parsed on its own by W1, every reference expanded to cells (clipped)."""

    def __init__(
        self, file_id: str, formulas: Mapping[Cell, str], sheets: Sequence[str], clip: tuple[int, int]
    ):
        self.file_id = file_id
        self.clip = clip
        st = structure(sheets)
        ctx0 = fm.context_from_structure(st, sheets[0], "A1")
        self.reads: dict[Cell, set[Cell]] = {}
        for (s, r, c), f in formulas.items():
            p = fm.parse(f, dataclasses.replace(ctx0, sheet=s, cell=a1(r, c)))
            assert not p.dynamic, f
            got: set[Cell] = set()
            for ref in p.refs:
                r1, c1, r2, c2 = parse_range(ref.range)
                for sh in ref.sheets_3d or (ref.sheet,):
                    for rr in range(r1, min(r2, clip[0]) + 1):
                        for cc in range(c1, min(c2, clip[1]) + 1):
                            got.add((sh, rr, cc))
            self.reads[(s, r, c)] = got
        self.deps: dict[Cell, set[Cell]] = {}
        for f, rs in self.reads.items():
            for x in rs:
                self.deps.setdefault(x, set()).add(f)

    def _cells(self, sheet: str, rect: tuple[int, int, int, int]) -> set[Cell]:
        r1, c1, r2, c2 = rect
        return {
            (sheet, r, c)
            for r in range(r1, min(r2, self.clip[0]) + 1)
            for c in range(c1, min(c2, self.clip[1]) + 1)
        }

    def dependents(self, sheet: str, rect: tuple[int, int, int, int], transitive: bool) -> set[Cell]:
        start = self._cells(sheet, rect)
        out: set[Cell] = set()
        frontier = list(start)
        while frontier:
            nxt = []
            for x in frontier:
                for f in self.deps.get(x, ()):
                    if f not in out:
                        out.add(f)
                        nxt.append(f)
            frontier = nxt if transitive else []
        return out

    def precedents(self, sheet: str, rect: tuple[int, int, int, int], transitive: bool) -> set[Cell]:
        start = [x for x in self._cells(sheet, rect) if x in self.reads]
        out: set[Cell] = set()
        expanded: set[Cell] = set(start)
        frontier = start
        while frontier:
            nxt = []
            for f in frontier:
                for x in self.reads[f]:
                    out.add(x)
                    if transitive and x in self.reads and x not in expanded:
                        expanded.add(x)
                        nxt.append(x)
            frontier = nxt
        return out

    def has_cycle(self) -> bool:
        color: dict[Cell, int] = {}
        for s in self.reads:
            if s in color:
                continue
            stack = [(s, iter(self.reads[s]))]
            color[s] = 1
            while stack:
                v, it = stack[-1]
                for w in it:
                    if w not in self.reads:
                        continue
                    if color.get(w) == 1:
                        return True
                    if w not in color:
                        color[w] = 1
                        stack.append((w, iter(self.reads[w])))
                        break
                else:
                    color[v] = 2
                    stack.pop()
        return False
