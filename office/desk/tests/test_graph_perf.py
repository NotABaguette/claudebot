"""W3 performance: a generated 200,000-formula workbook (written to a temp dir, never committed)
builds within 60 s and answers a transitive query within 100 ms; one million formula cells streamed
into the graph stay a handful of regions and a few megabytes. Synthetic data; tests code only."""

from __future__ import annotations

import statistics
import time
import tracemalloc
from collections.abc import Iterator
from pathlib import Path

from graph_helpers import structure
from xlsx_build import build, sheet_xml

from desk.interfaces import CellRecord, WorkbookRef
from desk.model.graph import BookCells, FormulaDependencyGraph

ROWS = 50_000  # 4 formula columns -> 200,000 formula cells, plus a summary sheet


def _data_sheet() -> str:
    out = []
    last = ROWS + 1
    for r in range(2, last + 1):
        out.append(
            f'<row r="{r}"><c r="A{r}"><v>{r // 7}</v></c><c r="B{r}"><v>{r % 13}</v></c>'
            f'<c r="C{r}"><v>{r % 101}.5</v></c>'
            f'<c r="D{r}"><f>B{r}*C{r}</f></c>'
            f'<c r="E{r}"><f>D{r}*1.05</f></c>'
            f'<c r="F{r}"><f>IF(A{r}=A{r - 1},F{r - 1},0)+E{r}</f></c>'
            f'<c r="G{r}"><f>E{r}/SUM($E$2:$E${last})</f></c></row>'
        )
    return sheet_xml("".join(out))


def _summary_sheet() -> str:
    rows = []
    for r in range(1, 201):
        rows.append(
            f'<row r="{r}"><c r="A{r}"><v>{r}</v></c>'
            f'<c r="B{r}"><f>SUMIFS(Data!$E:$E,Data!$A:$A,A{r})</f></c></row>'
        )
    rows.append('<row r="201"><c r="B201"><f>SUM(B1:B200)</f></c></row>')
    return sheet_xml("".join(rows))


def test_200k_formula_workbook(tmp_path: Path) -> None:
    path = build(tmp_path / "big.xlsx", [("Data", _data_sheet()), ("Summary", _summary_sheet())])
    t0 = time.perf_counter()
    g = FormulaDependencyGraph.build([WorkbookRef("fil_big", path)])
    build_s = time.perf_counter() - t0
    s = g.to_summary()
    assert s.formula_cells == 4 * ROWS + 201
    assert g.region_count <= 10
    assert build_s < 60, build_s

    timings = []
    res = []
    for _ in range(7):
        t = time.perf_counter()
        res = g.dependents("fil_big", "Data", "B2")
        timings.append(time.perf_counter() - t)
    median = statistics.median(timings)
    got = {(r.sheet, r.range) for r in res}
    # D2 -> E2 -> F2 and the running balance below it, all of G (normalised by the E total), Summary
    assert ("Data", "D2") in got and ("Data", "E2") in got
    assert ("Data", f"F2:F{ROWS + 1}") in got
    assert ("Data", f"G2:G{ROWS + 1}") in got
    assert ("Summary", "B1:B201") in got or {("Summary", "B1:B200"), ("Summary", "B201")} <= got
    assert median < 0.1, median

    t = time.perf_counter()
    pre = g.precedents("fil_big", "Summary", "B201", transitive=True)
    assert time.perf_counter() - t < 0.1
    assert any(r.sheet == "Data" and r.range == "B2:B50001" for r in pre)
    print(f"\n200k build {build_s:.2f}s, transitive dependents median {median * 1000:.2f} ms")


def _million() -> Iterator[CellRecord]:
    templates = [
        ("C", "=A{r}*B{r}", "=RC[-2]*RC[-1]"),
        ("D", "=C{r}*1.1", "=RC[-1]*1.1"),
        ("E", "=D{r}+E{p}", "=RC[-1]+R[-1]C"),
        ("F", "=SUM($D$2:D{r})", "=SUM(R2C4:RC[-2])"),
        ("G", "=E{r}-F{r}", "=RC[-2]-RC[-1]"),
    ]
    cols = {"C": 3, "D": 4, "E": 5, "F": 6, "G": 7}
    for r in range(2, 200_002):
        for col, a1, r1c1 in templates:
            yield CellRecord("S", f"{col}{r}", r, cols[col], "n", None, a1.format(r=r, p=r - 1), r1c1)


def test_million_cells_stay_small() -> None:
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        g = FormulaDependencyGraph.from_cells([BookCells("fil_m", structure(["S"]), _million())])
        current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert g.to_summary().formula_cells == 1_000_000
    assert g.region_count == 5
    assert current - before < 2 * 1024 * 1024, current - before  # the graph itself
    assert peak - before < 16 * 1024 * 1024, peak - before  # nothing per cell is kept while streaming
    res = g.dependents("fil_m", "S", "A100000")
    assert {r.range for r in res} == {
        "C100000",
        "D100000",
        "E100000:E200001",
        "F100000:F200001",
        "G100000:G200001",
    }
    assert g.cycles() == []
