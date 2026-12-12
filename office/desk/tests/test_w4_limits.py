"""W4 under hostile workbooks: every bound of ``DiscoveryLimits`` holds, and what passes one fails closed.

Each workbook is built in memory (synthetic, no files). Before the bounds, a single merged area was
expanded cell by cell, side cells were found by scanning the whole sheet once per table, and a table
object's declared range was walked row by row; the first three tests ran for minutes (or exhausted
memory) on those sheets. Now each finishes in well under the time asserted, with the same results on
honest input (``test_w4_t1`` and ``test_w4_synthetic`` are unchanged).

Fail closed means: the sheet, block or table is left out of the tables, an ``UnresolvedItem`` of kind
``other`` covers its range (so any change that could reach it is not auto-classified), and a
``not_discovered`` finding names the limit.
"""

from __future__ import annotations

import time
from collections.abc import Iterator

from test_w4_synthetic import TODAY, Book, MemSource

from desk.interfaces import CellRecord, TableObject
from desk.model.discover import DEFAULT_LIMITS, DiscoveryLimits, discover

BUDGET_S = 5.0  # generous for a slow CI machine; locally each runs in well under a second


def timed(book: Book, limits: DiscoveryLimits = DEFAULT_LIMITS):  # type: ignore[no-untyped-def]
    src, structure = book.build()
    t0 = time.perf_counter()
    got = discover(src, structure, today=TODAY, limits=limits)
    elapsed = time.perf_counter() - t0
    assert elapsed < BUDGET_S, f"discovery took {elapsed:.1f}s"
    return got


def small_table(b: Book, sheet: str, row: int, col: str = "A", n: int = 3, tag: str = "S") -> None:
    nxt = chr(ord(col) + 1)
    b.row(sheet, row, col, ["Code", "Qty"])
    for i in range(n):
        b.put(sheet, f"{col}{row + 1 + i}", f"{tag}-{i + 1:03d}")
        b.put(sheet, f"{nxt}{row + 1 + i}", i + 5)


def assert_not_discovered(got, sheet: str, rng: str, limit: str) -> None:  # type: ignore[no-untyped-def]
    items = [u for u in got.unresolved if u.location.sheet == sheet and u.location.range == rng]
    assert len(items) == 1, got.unresolved
    item = items[0]
    assert item.kind == "other" and item.reach == [item.location] and limit in (item.detail or "")
    finding = next(f for f in got.findings if f.kind == "not_discovered" and f.subject.endswith(f"!{rng}"))
    assert finding.value == limit and finding.confidence == 1.0


# -- 1. merged areas ---------------------------------------------------------------------------


def test_huge_merged_area_is_clamped_to_the_filled_extent() -> None:
    b = Book()
    small_table(b, "S", 1)
    b.put("S", "A10", "Note (synthetic)", merged="A10:XFD1048576")  # 17 billion cells as declared
    got = timed(b)
    assert [(t.range, t.row_count) for t in got.tables] == [("A1:B4", 3)]
    clamp = next(f for f in got.findings if f.kind == "merge_clamped")
    assert (clamp.subject, clamp.value) == ("S!A10:XFD1048576", "A10:B10")
    assert got.unresolved == ()


def test_wide_merged_title_is_clamped_and_the_table_below_found() -> None:
    """A merged title 16,384 columns wide and 10 rows tall (163,840 cells as declared)."""
    b = Book()
    b.put("S", "A1", "Report (synthetic)", merged="A1:XFD10")
    small_table(b, "S", 11)
    got = timed(b)
    assert [(t.range, t.header_rows) for t in got.tables] == [("A11:B14", [11])]
    clamp = next(f for f in got.findings if f.kind == "merge_clamped")
    assert clamp.value == "A1:B10"
    title = next(f for f in got.findings if f.kind == "title_rows")
    assert title.value == "1"  # the merged title's anchor row; its other rows hold no cells


def test_merges_past_the_budget_fail_closed_for_their_sheet_only() -> None:
    b = Book()
    small_table(b, "Good", 1)
    b.put("Bad", "A1", "x")
    b.put("Bad", "XFD1048576", "y")  # the filled extent is the whole sheet
    b.put("Bad", "A2", "merged", merged="A2:XFD1048575")  # clamping cannot bring it under budget
    got = timed(b)
    assert [t.sheet for t in got.tables] == ["Good"]
    assert_not_discovered(got, "Bad", "1:1048576", "max_merged_cells")
    assert next(s for s in got.sheets if s.name == "Bad").table_ids == []


def test_many_small_merges_count_against_one_budget() -> None:
    b = Book()
    for i in range(40):  # 40 merged pairs: 80 cells, each merge far under max_merge_area
        b.put("S", f"A{2 * i + 1}", f"m{i}", merged=f"A{2 * i + 1}:B{2 * i + 1}")
    got = timed(b, DiscoveryLimits(max_merged_cells=50))
    assert got.tables == ()
    assert_not_discovered(got, "S", "1:1048576", "max_merged_cells")


# -- 2. blocks and side cells ------------------------------------------------------------------


def test_many_tables_beside_a_large_block_stay_linear() -> None:
    """400 tables plus a 60,000-cell block: side cells were found by scanning the sheet per table."""
    b = Book()
    for i in range(400):
        small_table(b, "S", 1 + 5 * i, tag=f"T{i}")
    for r in range(1, 1201):  # a header-less block of numbers from column E
        b.row("S", r, "E", [r * 100 + c for c in range(50)])
    got = timed(b)
    assert len(got.tables) == 400
    assert any(f.kind == "block_skipped" and f.subject == "S!E1:BB1200" for f in got.findings)


def test_too_many_blocks_fail_closed_for_the_sheet() -> None:
    b = Book()
    for i in range(30):
        b.put("S", f"A{3 * i + 1}", i)  # 30 separate one-cell blocks
    small_table(b, "Other", 1)
    got = timed(b, DiscoveryLimits(max_blocks=20))
    assert [t.sheet for t in got.tables] == ["Other"]
    assert_not_discovered(got, "S", "1:1048576", "max_blocks")


def test_a_table_past_max_table_cells_fails_closed_for_its_block() -> None:
    b = Book()
    small_table(b, "S", 1, n=40)  # 41 rows x 2 columns = 82 cells
    small_table(b, "S", 1, col="E", n=3)
    got = timed(b, DiscoveryLimits(max_table_cells=50))
    assert [t.range for t in got.tables] == ["E1:F4"]
    assert_not_discovered(got, "S", "A1:B41", "max_table_cells")


def test_tables_past_max_tables_fail_closed() -> None:
    b = Book()
    for i in range(3):
        small_table(b, "S", 1 + 5 * i, tag=f"T{i}")
    got = timed(b, DiscoveryLimits(max_tables=2))
    assert [t.range for t in got.tables] == ["A1:B4", "A6:B9"]
    item = next(u for u in got.unresolved if "max_tables" in (u.detail or ""))
    assert item.kind == "other" and "A11:B14" in (item.detail or "")


# -- 3. table objects --------------------------------------------------------------------------


def test_table_object_declaring_the_whole_sheet_is_clamped() -> None:
    b = Book()
    small_table(b, "S", 1)
    b.tables.append(TableObject("tblHuge", "tblHuge", "S", "A1:XFD1048576", ("Code", "Qty"), 1, 1, {}, "t1"))
    got = timed(b)
    (t,) = got.tables
    assert (t.table_object, t.range, t.row_count, t.totals_rows) == ("tblHuge", "A1:B4", 3, [])
    assert [c.header for c in t.columns] == ["Code", "Qty"]
    ev = next(f for f in got.findings if f.kind == "table" and f.subject == t.id).evidence
    assert any("cut back to 4" in e for e in ev) and any("cut back to 2" in e for e in ev)


def test_table_object_reaching_far_rows_is_clamped() -> None:
    """A million declared rows and 26 declared columns over a three-row table."""
    b = Book()
    small_table(b, "S", 1)
    names = ("Code", "Qty", *(f"C{i}" for i in range(24)))
    b.tables.append(TableObject("tblLong", "tblLong", "S", "A1:Z1000000", names, 1, 0, {}, "t1"))
    got = timed(b)
    assert [(t.range, t.row_count, len(t.columns)) for t in got.tables] == [("A1:B4", 3, 2)]


def test_honest_table_object_with_an_empty_totals_row_keeps_it() -> None:
    b = Book()
    small_table(b, "S", 1)  # rows 1-4; the declared totals row 5 is empty
    b.tables.append(TableObject("tblT", "tblT", "S", "A1:B5", ("Code", "Qty"), 1, 1, {}, "t1"))
    got = timed(b)
    assert [(t.range, t.totals_rows) for t in got.tables] == [("A1:B4", [5])]


def test_table_object_past_max_table_cells_fails_closed() -> None:
    b = Book()
    small_table(b, "S", 1)
    b.put("S", "XFD1048576", "far")  # makes the filled extent the whole sheet: clamping cannot help
    b.tables.append(TableObject("tblHuge", "tblHuge", "S", "A1:XFD1048576", ("Code", "Qty"), 1, 0, {}, "t1"))
    got = timed(b)
    assert got.tables == ()
    assert_not_discovered(got, "S", "A1:XFD1048576", "max_table_cells")


def test_table_object_with_huge_declared_row_counts_is_bounded() -> None:
    """Header and totals counts are untrusted: they are clamped to the declared rows, never expanded."""
    b = Book()
    small_table(b, "S", 1)
    b.tables.append(
        TableObject("tblCounts", "tblCounts", "S", "A1:B4", ("Code", "Qty"), 10**9, 10**9, {}, "t1")
    )
    got = timed(b)
    for t in got.tables:
        assert t.header_rows and len(t.header_rows) <= 4
        assert len(t.totals_rows or []) <= 4


def test_tables_dropped_on_several_sheets_are_each_reported() -> None:
    b = Book()
    small_table(b, "S", 1, tag="A")
    small_table(b, "S", 6, tag="B")
    small_table(b, "T", 1, tag="C")
    small_table(b, "U", 1, tag="D")
    got = timed(b, DiscoveryLimits(max_tables=2))
    assert len(got.tables) == 2
    reported = {u.location.sheet for u in got.unresolved if "max_tables" in (u.detail or "")}
    assert reported == {"T", "U"}


# -- reading -----------------------------------------------------------------------------------


class CountingSource(MemSource):
    def __init__(self, sheets: dict[str, list[CellRecord]]) -> None:
        super().__init__(sheets)
        self.yielded = 0

    def cells(self, sheet: str, range: str | None = None) -> Iterator[CellRecord]:
        for c in super().cells(sheet, range):
            self.yielded += 1
            yield c


def test_reading_stops_at_max_sheet_cells_and_the_sheet_is_left_out() -> None:
    b = Book()
    for r in range(1, 101):
        b.row("Big", r, "A", [f"v{r}", r, r * 2])  # 300 cells
    small_table(b, "Small", 1)
    _, structure = b.build()
    src = CountingSource(b.sheets)
    got = discover(src, structure, today=TODAY, limits=DiscoveryLimits(max_sheet_cells=100))
    assert src.yielded <= 101 + 8  # stopped at the limit (the small sheet has 8 cells)
    assert [t.sheet for t in got.tables] == ["Small"]
    assert_not_discovered(got, "Big", "1:1048576", "max_sheet_cells")
    assert got.formula_regions == ()


def test_workbook_cell_budget_spans_sheets() -> None:
    b = Book()
    small_table(b, "A", 1)  # 8 cells
    small_table(b, "B", 1)  # 8 more: past 12
    got = timed(b, DiscoveryLimits(max_workbook_cells=12))
    assert [t.sheet for t in got.tables] == ["A"]
    assert_not_discovered(got, "B", "1:1048576", "max_workbook_cells")


def test_limits_are_typed_and_defaults_admit_ordinary_sheets() -> None:
    assert DiscoveryLimits() == DEFAULT_LIMITS
    assert DEFAULT_LIMITS.max_table_cells >= 1_000_000 and DEFAULT_LIMITS.max_sheet_cells >= 1_000_000
