"""X1 hardening after the security review: each crafted workbook below blew up the first reader
(unbounded memory, quadratic time or a hash collision) and is now bounded or refused quickly."""

from __future__ import annotations

import hashlib
import time
import tracemalloc
from pathlib import Path

import pytest
from xlsx_build import build, sheet_xml

from desk.xlsx import fingerprint as F
from desk.xlsx import reader as R


def _cells(rows: range, cols: int = 1) -> str:
    return "".join(
        f'<row r="{r}">'
        + "".join(f'<c r="{R.col_letter(c)}{r}"><v>1</v></c>' for c in range(1, cols + 1))
        + "</row>"
        for r in rows
    )


def _merges(refs: list[str]) -> str:
    return (
        f'<mergeCells count="{len(refs)}">'
        + "".join(f'<mergeCell ref="{x}"/>' for x in refs)
        + "</mergeCells>"
    )


def _cause(ei: pytest.ExceptionInfo[R.UnsafeWorkbook]) -> str:
    return ei.value.reason.params["cause"]


# -- 1. fingerprint record encoding ------------------------------------------------------------


def test_fields_that_collided_under_separator_joining_now_hash_apart() -> None:
    a, b = ["c", "A1", "s:x\x1fy"], ["c", "A1", "s:x", "y"]
    old = lambda fs: ("\x1f".join(fs) + "\x1e").encode()  # noqa: E731  the first scheme
    assert old(a) == old(b)
    assert F._encode(a) != F._encode(b)
    # a record separator inside a field cannot fake a record boundary either
    one, two = hashlib.sha256(), hashlib.sha256()
    F._record(one, ["c", "A1\x1ec", "A2"])
    F._record(two, ["c", "A1"])
    F._record(two, ["c", "A2"])
    assert one.digest() != two.digest()
    # None and the empty string are different fields
    assert F._encode([None]) != F._encode([""])


def test_cell_text_with_separators_changes_the_content_hash(tmp_path: Path) -> None:
    # _x001F_ is how SpreadsheetML spells U+001F, which XML itself cannot carry
    def wb(name: str, a1: str, b1: str) -> Path:
        cell = '<c r="{}" t="inlineStr"><is><t>{}</t></is></c>'
        rows = f'<row r="1">{cell.format("A1", a1)}{cell.format("B1", b1)}</row>'
        return build(tmp_path / name, [("S", sheet_xml(rows))])

    x = F.content_fingerprint(wb("x.xlsx", "p_x001F_q", "r"))
    y = F.content_fingerprint(wb("y.xlsx", "p", "q_x001F_r"))
    assert x.sheets["S"] != y.sheets["S"]


# -- 2. merge and hyperlink ranges ------------------------------------------------------------


def test_many_short_merges_index_in_bounded_memory(tmp_path: Path) -> None:
    # 100k merges of 2000 rows each: the first index copied every range into each of its rows
    # (200 million list entries, gigabytes). Now memory is one tuple per range.
    refs = []
    for i in range(100_000):
        col, band = i % R.MAX_COL + 1, i // R.MAX_COL
        top = band * 2000 + 1
        refs.append(f"{R.col_letter(col)}{top}:{R.col_letter(col)}{top + 1999}")
    rows = _cells(range(1, 14_001, 50), cols=3)
    path = build(tmp_path / "merges.xlsx", [("S", sheet_xml(rows, after=_merges(refs)))])
    t0 = time.perf_counter()
    tracemalloc.start()
    try:
        cells = list(R.read_cells(path))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert time.perf_counter() - t0 < 20  # well under a second untraced
    assert peak < 96 * R.MiB
    by_ref = {c.ref: c for c in cells}
    assert by_ref["B51"].merged_in == "B1:B2000"
    assert by_ref["C2001"].merged_in == "C2001:C4000"


def test_merge_and_hyperlink_counts_are_capped(tmp_path: Path) -> None:
    refs = [f"A{r}" for r in range(1, 1_002)]
    path = build(tmp_path / "m.xlsx", [("S", sheet_xml(_cells(range(1, 3)), after=_merges(refs)))])
    lim = R.ReaderLimits(max_merges=1000)
    for call in (lambda: list(R.read_cells(path, limits=lim)), lambda: R.read_structure(path, limits=lim)):
        with pytest.raises(R.UnsafeWorkbook) as ei:
            call()
        assert _cause(ei) == "too_many_ranges"
    links = (
        "<hyperlinks>"
        + "".join(f'<hyperlink ref="B{r}" display="x"/>' for r in range(1, 1_002))
        + "</hyperlinks>"
    )
    path = build(tmp_path / "h.xlsx", [("S", sheet_xml(_cells(range(1, 3)), after=links))])
    with pytest.raises(R.UnsafeWorkbook) as ei:
        list(R.read_cells(path, limits=R.ReaderLimits(max_hyperlinks=1000)))
    assert _cause(ei) == "too_many_ranges"


def test_overlapping_ranges_are_refused_by_the_index_budget(tmp_path: Path) -> None:
    # 3000 stacked whole-sheet merges, and a fresh merge starting on every row: each row changes
    # the active set, so indexing work grows with rows x overlaps. The budget refuses it.
    refs = ["A1:XFD1048576"] * 3000 + [f"B{r}" for r in range(1, 20_001)]
    path = build(tmp_path / "o.xlsx", [("S", sheet_xml(_cells(range(1, 20_001)), after=_merges(refs)))])
    t0 = time.perf_counter()
    with pytest.raises(R.UnsafeWorkbook) as ei:
        list(R.read_cells(path, limits=R.ReaderLimits(max_range_index_work=2_000_000)))
    assert _cause(ei) == "range_index"
    assert time.perf_counter() - t0 < 5


def test_rows_out_of_order_still_find_their_ranges(tmp_path: Path) -> None:
    rows = '<row r="5"><c r="A5"><v>1</v></c></row><row r="2"><c r="A2"><v>2</v></c></row>'
    path = build(tmp_path / "b.xlsx", [("S", sheet_xml(rows, after=_merges(["A1:A3", "A4:A6"])))])
    got = {c.ref: c.merged_in for c in R.read_cells(path)}
    assert got == {"A5": "A4:A6", "A2": "A1:A3"}


# -- 3. formulas -------------------------------------------------------------------------------


def test_many_array_formulas_are_looked_up_through_an_index(tmp_path: Path) -> None:
    # one whole-column array formula in each of 16384 columns, then 100k cells inside them:
    # the first reader scanned all active arrays for every cell (1.6 billion comparisons).
    anchors = "".join(
        f'<c r="{x}1"><f t="array" ref="{x}1:{x}1048576">1</f><v>1</v></c>'
        for x in map(R.col_letter, range(1, R.MAX_COL + 1))
    )
    rows = f'<row r="1">{anchors}</row>' + _cells(range(2, 2_002), cols=50)
    path = build(tmp_path / "arr.xlsx", [("S", sheet_xml(rows))])
    t0 = time.perf_counter()
    n = 0
    for c in R.read_cells(path, sheets=["S"], ranges=False):
        if c.row > 1:
            assert c.array_ref == f"{R.col_letter(c.col)}1:{R.col_letter(c.col)}1048576"
            n += 1
    assert n == 100_000
    assert time.perf_counter() - t0 < 10  # about 2 s


def test_array_formula_count_is_capped(tmp_path: Path) -> None:
    anchors = "".join(
        f'<c r="{R.col_letter(c)}1"><f t="array" ref="{R.col_letter(c)}1:{R.col_letter(c)}2">1</f></c>'
        for c in range(1, 12)
    )
    path = build(tmp_path / "a.xlsx", [("S", sheet_xml(f'<row r="1">{anchors}</row>'))])
    with pytest.raises(R.UnsafeWorkbook) as ei:
        list(R.read_cells(path, limits=R.ReaderLimits(max_array_formulas=10)))
    assert _cause(ei) == "too_many_ranges"


def _shared(formula: str, count: int) -> str:
    master = f'<row r="1"><c r="A1"><f t="shared" ref="A1:A{count}" si="0">{formula}</f><v>0</v></c></row>'
    return master + "".join(
        f'<row r="{r}"><c r="A{r}"><f t="shared" si="0"/><v>0</v></c></row>' for r in range(2, count + 1)
    )


def test_a_shared_formula_longer_than_excel_allows_is_not_expanded(tmp_path: Path) -> None:
    # a 100k-character shared formula over 5000 cells: the first reader tokenised it and wrote
    # 500 million characters of shifted text. Past 8192 characters it is now left unparsed.
    long = "B1+" * 33_333 + "B1"
    path = build(tmp_path / "long.xlsx", [("S", sheet_xml(_shared(long, 5000)))])
    t0 = time.perf_counter()
    cells = list(R.read_cells(path))
    assert time.perf_counter() - t0 < 5
    assert cells[0].formula == "=" + long and cells[0].formula_r1c1 is None
    assert all(c.formula_kind == "shared_unparsed" and c.formula is None for c in cells[1:])
    assert len(cells) == 5000


def test_formula_text_per_sheet_has_a_budget(tmp_path: Path) -> None:
    near = "B1+" * 2_700 + "B1"  # 8102 characters, inside Excel's limit
    assert len(near) <= R.MAX_FORMULA_CHARS
    path = build(tmp_path / "budget.xlsx", [("S", sheet_xml(_shared(near, 5000)))])
    lim = R.ReaderLimits(max_formula_chars_per_sheet=1_000_000)
    t0 = time.perf_counter()
    with pytest.raises(R.UnsafeWorkbook) as ei:
        list(R.read_cells(path, limits=lim))
    assert _cause(ei) == "formula_budget"
    with pytest.raises(R.UnsafeWorkbook):
        F.content_fingerprint(path, limits=lim)
    assert time.perf_counter() - t0 < 10
    # a shorter run of the same formula reads in full under the default budget
    ok = build(tmp_path / "ok.xlsx", [("S", sheet_xml(_shared(near, 200)))])
    assert sum(1 for c in R.read_cells(ok) if c.formula_kind == "shared" and c.formula) == 200
