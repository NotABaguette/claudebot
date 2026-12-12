"""W3 formula dependency graph (desk.model.graph).

Acceptance against the T1 expected models and the precedents/dependents manifest, plus unit tests
for dynamic references, links, cycles, limits and verification. Synthetic fixtures only: these
test code, not accuracy on company files.
"""

from __future__ import annotations

import dataclasses
import json
import random
import re
from pathlib import Path

import pytest
from graph_helpers import book, region_cells, structure

from desk.interfaces import CellRecord, DependencyGraph, TableObject, WorkbookRef
from desk.model import formula as fm
from desk.model.graph import (
    MAX_ROWS,
    BookCells,
    FormulaDependencyGraph,
    GraphError,
    GraphLimitExceeded,
    GraphLimits,
    UnknownSheet,
    UnknownWorkbook,
    _Index,
    _IntervalCover,
    _RectCover,
    format_range,
    parse_range,
)
from desk.types import DependencySummary, ReasonCode
from desk.xlsx.reader import read_cells, read_structure

T1 = Path(__file__).resolve().parents[2] / "fixtures" / "purchases"
EXPECTED = T1 / "expected"
NAMES = {"Purchases.xlsx": "fil_purchases", "Logistics.xlsx": "fil_logistics"}

G = FormulaDependencyGraph


@pytest.fixture(scope="module")
def t1() -> FormulaDependencyGraph:
    return G.build(
        [
            WorkbookRef("fil_purchases", T1 / "Purchases.xlsx", "fv_purchases_v6"),
            WorkbookRef("fil_logistics", T1 / "Logistics.xlsx", "fv_logistics_v6"),
        ]
    )


@pytest.fixture(scope="module")
def manifest() -> dict:
    return json.loads((EXPECTED / "precedents_dependents.json").read_text(encoding="utf-8"))


def _expected_cells(d: dict) -> set[tuple[str, str, int, int]]:
    out = set()
    for wb, sheets in d.items():
        for sh, ranges in sheets.items():
            for rng in ranges:
                r1, c1, r2, c2 = parse_range(rng)
                out |= {(NAMES[wb], sh, r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)}
    return out


# ===========================================================================
# Acceptance: T1 manifest
# ===========================================================================


def test_implements_protocol(t1: FormulaDependencyGraph) -> None:
    assert isinstance(t1, DependencyGraph)


def test_regions_are_compressed(t1: FormulaDependencyGraph) -> None:
    # 6,262 + 1,180 formula cells; one node per filled column (plus the hole at PO_Lines!J49)
    assert t1.region_count <= 40
    assert t1.split_cells == 0


def test_precedents_equal_manifest(t1: FormulaDependencyGraph, manifest: dict) -> None:
    assert len(manifest["precedents"]) == 22
    for p in manifest["precedents"]:
        c = p["cell"]
        got = {
            (r.file_id, r.sheet, r.range, r.unresolved)
            for r in t1.precedents(c["file_id"], c["sheet"], c["cell"])
        }
        want = {(x["file_id"], x["sheet"], x["range"], x["dynamic"]) for x in p["precedents"]}
        assert got == want, c


def test_direct_dependents_equal_manifest(t1: FormulaDependencyGraph, manifest: dict) -> None:
    for p in manifest["precedents"]:
        c = p["cell"]
        got = region_cells(t1.dependents(c["file_id"], c["sheet"], c["cell"], transitive=False))
        assert got == _expected_cells(p["direct_dependents"]), c


def test_transitive_dependents_equal_manifest(t1: FormulaDependencyGraph, manifest: dict) -> None:
    for d in manifest["dependents"]:
        c = d["cell"]
        res = t1.dependents(c["file_id"], c["sheet"], c["cell"])
        cells = region_cells(res)
        assert cells == _expected_cells(d["transitive_dependents"]), c
        assert len(cells) == d["count"]
        unresolved = {(r.file_id, r.sheet, r.range) for r in res if r.unresolved}
        assert unresolved == {(u["file_id"], u["sheet"], u["cell"]) for u in d["unresolved"]}


def test_quantity_reaches_summary_and_logistics(t1: FormulaDependencyGraph) -> None:
    res = t1.dependents("fil_purchases", "PO_Lines", "E2")
    by = {(r.file_id, r.sheet) for r in res}
    assert ("fil_purchases", "Summary") in by
    assert ("fil_logistics", "Dashboard") in by
    assert ("fil_logistics", "Freight") in by
    # grouped by workbook then sheet: Purchases before Logistics
    order = [r.file_id for r in res]
    assert order.index("fil_logistics") > max(i for i, f in enumerate(order) if f == "fil_purchases")
    # transitive precedents of the Logistics dashboard reach Purchases inputs
    pre = t1.precedents("fil_logistics", "Dashboard", "B2", transitive=True)
    assert any(
        r.file_id == "fil_purchases" and r.sheet == "PO_Lines" and r.range.startswith("E2") for r in pre
    )


def test_indirect_is_unresolved(t1: FormulaDependencyGraph) -> None:
    un = t1.unresolved()
    assert [(r.file_id, r.sheet, r.range) for r in un] == [("fil_purchases", "Summary", "C3")]
    assert all(r.unresolved for r in un)
    # a change in the INDIRECT's possible reach marks it "may be affected", never drops it
    res = t1.dependents("fil_purchases", "FX", "B5")
    c3 = [r for r in res if r.sheet == "Summary" and r.range == "C3"]
    assert c3 and c3[0].unresolved


def _norm_fn(xs: list[str]) -> list[str]:
    return sorted(x.lstrip(".") for x in xs)


def _whole_column_bug(r1c1: str) -> bool:
    # The fixture generator wrote whole-column references in R1C1 as R[n]C[m] (e.g. Invoices!$J:$J
    # became Invoices!R[8]C[-3]); X1 and this graph give the correct Invoices!C10.
    return bool(re.search(r"![^,()]*R\[-?\d+\]C\[-?\d+\][,)]", r1c1)) and ":" not in r1c1.split("!")[1][:12]


@pytest.mark.parametrize(
    ("model", "files", "main"),
    [
        ("model_en.json", [("fil_purchases", "Purchases.xlsx")], "fil_purchases"),
        ("model_fa.json", [("fil_purchases_fa", "خرید.xlsx")], "fil_purchases_fa"),
        ("model_ar.json", [("fil_purchases_ar", "مشتريات.xlsx")], "fil_purchases_ar"),
        (
            "model_logistics.json",
            [("fil_logistics", "Logistics.xlsx"), ("fil_purchases", "Purchases.xlsx")],
            "fil_logistics",
        ),
    ],
)
def test_summary_equals_expected_model(model: str, files: list[tuple[str, str]], main: str) -> None:
    exp = json.loads((EXPECTED / model).read_text(encoding="utf-8"))
    g = G.build([WorkbookRef(fid, T1 / name) for fid, name in files])
    s = g.to_summary(main)
    assert isinstance(s, DependencySummary)
    want = exp["dependency_summary"]
    for k in ("formula_cells", "region_count", "edges", "cross_sheet_edges", "cross_workbook_edges"):
        assert getattr(s, k) == want[k], k
    # input_ranges is 0 (not computed) in the fixture; ours counts read ranges holding no formula
    assert s.input_ranges > 0
    assert [x.model_dump(mode="json") for x in s.external_workbooks] == want["external_workbooks"]
    got = {(r.sheet, r.range): r for r in s.regions}
    assert set(got) == {(r["sheet"], r["range"]) for r in want["regions"]}
    for r in want["regions"]:
        mine = got[(r["sheet"], r["range"])]
        assert mine.cell_count == r["cell_count"], r["id"]
        if not _whole_column_bug(r["formula_r1c1"]):
            assert mine.formula_r1c1 == r["formula_r1c1"], r["id"]
        # same reads; the fixture lists them in text order, W1 in evaluation order
        assert sorted(json.dumps(x.model_dump(mode="json")) for x in mine.reads) == sorted(
            json.dumps(x) for x in r["reads"]
        ), r["id"]
        assert mine.dynamic == r["dynamic"], r["id"]
        assert mine.volatile == r["volatile"], r["id"]
        assert _norm_fn(mine.functions) == _norm_fn(r["functions"]), r["id"]
    items = g.unresolved_items(main)
    assert len(items) == len(exp["unresolved"])
    for mine, w in zip(items, exp["unresolved"], strict=True):
        assert mine.kind == w["kind"]
        assert mine.location.model_dump(mode="json") == w["location"]
        assert mine.formula == w["formula"]
        assert [x.model_dump(mode="json") for x in mine.reach] == w["reach"]
        assert mine.reaches_everything == w["reaches_everything"]


def test_whole_column_bug_filter_is_narrow() -> None:
    assert _whole_column_bug(
        '=IF(RC[-2]="INV",INDEX(Invoices!R[8]C[-3],MATCH(RC[-1],Invoices!R[-1]C[-3],0)),0)'
    )
    assert not _whole_column_bug("=_xlfn.XLOOKUP(RC[-4],FX!R2C1:R7C1,FX!R2C2:R7C2)")
    assert not _whole_column_bug("=RC[-2]*RC[-1]")


def test_history_versions() -> None:
    hist = json.loads((T1 / "manifest.json").read_text(encoding="utf-8"))["history"]["versions"]
    lines_r1c1 = None
    for v in hist:
        g = G.build([WorkbookRef("fil_purchases", T1 / v["file"])])
        s = g.to_summary()
        assert s.region_count == 25
        po = [r for r in s.regions if r.sheet == "PO" and "COUNTIFS(tblLines" in r.formula_r1c1]
        assert len(po) == 1
        col = "G" if v["incoterm_column"] else "F"
        assert po[0].range == f"{col}2:{col}{v['rows']['po'] + 1}"
        lines_r1c1 = lines_r1c1 or po[0].formula_r1c1
        assert po[0].formula_r1c1 == lines_r1c1  # the region moved, its formula text did not
        amount = [r for r in s.regions if r.sheet == "PO_Lines" and r.formula_r1c1 == "=RC[-3]*RC[-2]"]
        assert amount[0].range == f"H2:H{v['rows']['po_lines'] + 1}"


def test_unknown_workbook_and_sheet(t1: FormulaDependencyGraph) -> None:
    with pytest.raises(UnknownWorkbook) as e:
        t1.dependents("fil_nope", "PO", "A1")
    assert e.value.reason.code == ReasonCode.unknown_file
    with pytest.raises(UnknownSheet) as e2:
        t1.precedents("fil_purchases", "Nope", "A1")
    assert e2.value.reason.code == ReasonCode.missing_sheet
    with pytest.raises(GraphError):
        t1.dependents("fil_purchases", "PO", "not a ref")


# ===========================================================================
# verify against a tracer
# ===========================================================================


class W1Tracer:
    """A stand-in for X3's engine tracing: W1 cell by cell; INDIRECT gives its evaluated target."""

    engine = "libreoffice"

    def __init__(self, drop: tuple[str, str] | None = None) -> None:
        self.drop = drop

    def trace(self, path: Path, cells: list[tuple[str, str]]) -> dict[tuple[str, str], list[str]]:
        st = read_structure(path)
        ctx0 = fm.context_from_structure(st, st.sheets[0].name, "A1")
        want = set(cells)
        out: dict[tuple[str, str], list[str]] = {k: [] for k in cells}
        for c in read_cells(path):
            if (c.sheet, c.ref) not in want or not c.formula:
                continue
            p = fm.parse(c.formula, dataclasses.replace(ctx0, sheet=c.sheet, cell=c.ref))
            refs = []
            for r in p.refs:
                q = f"'{r.sheet}'" if not r.sheet.isascii() else r.sheet
                pre = f"[{r.external_index}]" if r.external_index else ""
                refs.append(f"{pre}{q}!{r.range}" if not pre else f"'{pre}{r.sheet}'!{r.range}")
            if "INDIRECT" in p.functions:
                refs.append("$FX.$B$3")  # LibreOffice spelling of the evaluated target
            if self.drop == (c.sheet, c.ref):
                refs = refs[1:]
            out[(c.sheet, c.ref)] = refs
        return out


def test_verify_sample_of_500_has_no_mismatch() -> None:
    g = G.build(
        [
            WorkbookRef("fil_purchases", T1 / "Purchases.xlsx"),
            WorkbookRef("fil_logistics", T1 / "Logistics.xlsx"),
        ]
    )
    formulas = [(c.sheet, c.ref) for c in read_cells(T1 / "Purchases.xlsx") if c.formula]
    rnd = random.Random(7)
    sample = rnd.sample(formulas, 500)
    if ("Summary", "C3") not in sample:
        sample[0] = ("Summary", "C3")
    assert g.verify(W1Tracer(), sample) == []
    s = g.to_summary()
    assert s.verification and s.verification[0].sampled_cells == 500 and s.verification[0].mismatches == 0
    # the linked workbook, external references included
    lformulas = [(c.sheet, c.ref) for c in read_cells(T1 / "Logistics.xlsx") if c.formula]
    assert g.verify_book("fil_logistics", W1Tracer(), lformulas[:200]) == []


def test_verify_reports_a_mismatch() -> None:
    g = G.build([WorkbookRef("fil_purchases", T1 / "Purchases.xlsx")])
    mm = g.verify(W1Tracer(drop=("PO_Lines", "H2")), [("PO_Lines", "H2"), ("PO_Lines", "H3")])
    assert [(m.sheet, m.cell) for m in mm] == [("PO_Lines", "H2")]
    assert mm[0].ours == ("PO_Lines!E2", "PO_Lines!F2")


def test_verify_sample_limit() -> None:
    g = G.from_cells([book("fil_a", {("S", 1, 1): "=B1"}, ["S"])], limits=GraphLimits(max_verify_sample=1))
    with pytest.raises(GraphLimitExceeded):
        g.verify(W1Tracer(), [("S", "A1"), ("S", "A2")])


# ===========================================================================
# Unit: helpers
# ===========================================================================


def test_parse_and_format_range() -> None:
    assert parse_range("$B$2:A1") == (1, 1, 2, 2)
    assert parse_range("C:A") == (1, 1, MAX_ROWS, 3)
    assert parse_range("3:5") == (3, 1, 5, 16_384)
    assert format_range((1, 3, MAX_ROWS, 3)) == "C:C"
    assert format_range((2, 1, 4, 16_384)) == "2:4"
    assert format_range((1, 1, MAX_ROWS, 16_384)) == "1:1048576"
    assert format_range((5, 2, 5, 2)) == "B5"
    for bad in ("", "A0", "XFE1", "A1:B", "1048577:1"):
        with pytest.raises(ValueError):
            parse_range(bad)


def test_interval_index_matches_brute_force() -> None:
    rnd = random.Random(3)
    entries = []
    for i in range(400):
        r1, c1 = rnd.randint(1, 200), rnd.randint(1, 20)
        entries.append((r1, c1, r1 + rnd.randint(0, 50), c1 + rnd.randint(0, 5), i))
    ix = _Index(list(entries))
    for _ in range(300):
        q1, qc = rnd.randint(1, 250), rnd.randint(1, 25)
        q = (q1, qc, q1 + rnd.randint(0, 30), qc + rnd.randint(0, 4))
        want = {e[4] for e in entries if e[0] <= q[2] and e[2] >= q[0] and e[1] <= q[3] and e[3] >= q[1]}
        assert set(ix.query(*q)) == want


def test_covers() -> None:
    iv = _IntervalCover((1, 3, 100, 3))
    assert iv.take((10, 3, 20, 3)) == [(10, 3, 20, 3)]
    assert iv.take((5, 3, 25, 3)) == [(5, 3, 9, 3), (21, 3, 25, 3)]
    assert iv.take((6, 3, 7, 3)) == []
    assert iv.uncovered((1, 3, 30, 3)) == [(1, 3, 4, 3), (26, 3, 30, 3)]
    assert iv.starts == [5] and iv.ends == [25]
    rc = _RectCover((1, 1, 10, 10))
    assert rc.take((1, 1, 5, 5)) == [(1, 1, 5, 5)]
    got = rc.take((1, 1, 10, 10))
    assert sum((r[2] - r[0] + 1) * (r[3] - r[1] + 1) for r in got) == 75


# ===========================================================================
# Unit: regions and relative/absolute rules
# ===========================================================================


def _fill(sheet: str, col: int, rows: range, make) -> dict:
    return {(sheet, r, col): make(r) for r in rows}


def test_column_fill_is_one_region_and_exact() -> None:
    f = _fill("S", 3, range(2, 1002), lambda r: f"=A{r}*B{r}")
    f |= _fill("S", 4, range(2, 1002), lambda r: f"=SUM($C$2:C{r})")  # running total, mixed range
    g = G.from_cells([book("fil_a", f, ["S"])])
    assert g.region_count == 2
    assert [r.range for r in g.dependents("fil_a", "S", "A500", transitive=False)] == ["C500"]
    deps = g.dependents("fil_a", "S", "A500")
    assert {(r.range, r.depth) for r in deps} == {("C500", 1), ("D500:D1001", 2)}
    pre = g.precedents("fil_a", "S", "D10")
    # the range read lies inside the C formula region, so its formula is given
    assert [(r.range, r.formula_r1c1) for r in pre] == [("C2:C10", "=RC[-2]*RC[-1]")]
    assert g.split_cells == 0


def test_two_dimensional_block() -> None:
    f = {("S", r, c): f"={fm.index_to_col(c - 1)}{r}*2" for r in range(1, 51) for c in range(2, 7)}
    g = G.from_cells([book("fil_a", f, ["S"])])
    assert g.region_count == 1
    deps = g.dependents("fil_a", "S", "A7")
    assert [r.range for r in deps] == ["B7:F7"]
    s = g.to_summary()
    assert s.region_count == 5 and {r.range for r in s.regions} == {f"{c}1:{c}50" for c in "BCDEF"}


def test_hole_splits_nodes_but_not_summary_region() -> None:
    f = _fill("S", 2, range(1, 11), lambda r: f"=A{r}+1")
    del f[("S", 5, 2)]
    g = G.from_cells([book("fil_a", f, ["S"])])
    assert g.region_count == 2
    s = g.to_summary()
    assert [(r.range, r.cell_count) for r in s.regions] == [("B1:B10", 9)]
    assert [r.range for r in g.dependents("fil_a", "S", "A1:A10")] == ["B1:B4", "B6:B10"]


def test_structured_this_row_is_relative_and_table_column_absolute() -> None:
    tbl = TableObject(
        name="T",
        display_name="T",
        sheet="S",
        ref="A1:C11",
        columns=("Qty", "Price", "Amount"),
        header_row_count=1,
        totals_row_count=0,
        calculated_columns={},
        part="",
    )
    f = _fill("S", 3, range(2, 12), lambda r: "=T[[#This Row],[Qty]]*T[[#This Row],[Price]]")
    f[("S", 1, 5)] = "=SUM(T[Amount])"
    g = G.from_cells([book("fil_a", f, ["S"], tables=[tbl])])
    assert g.region_count == 2 and g.split_cells == 0
    assert [r.range for r in g.dependents("fil_a", "S", "B7")] == ["C7", "E1"]
    assert [r.range for r in g.precedents("fil_a", "S", "C4")] == ["A4", "B4"]


def test_relative_defined_name() -> None:
    # a relative name is stored relative to A1: "S!A2" means "one row below the using cell"
    f = _fill("S", 2, range(2, 20), lambda r: "=NEXT+1")
    g = G.from_cells([book("fil_a", f, ["S"], names={"NEXT": "S!A2"})])
    assert g.split_cells == 0 and g.region_count == 1
    assert [r.range for r in g.precedents("fil_a", "S", "B7")] == ["B8"]
    assert [r.range for r in g.dependents("fil_a", "S", "B5")] == ["B2:B4"]


def test_non_linear_region_is_split_exactly() -> None:
    # The same R1C1 text, but a name resolved per cell that X1's R1C1 cannot show: the probes see
    # the inconsistency (a table's #This Row outside the table) and the region is split.
    tbl = TableObject(
        name="T", display_name="T", sheet="S", ref="A1:B5", columns=("X", "Y"),
        header_row_count=1, totals_row_count=0, calculated_columns={}, part="",
    )  # fmt: skip
    f = _fill("S", 4, range(2, 9), lambda r: "=T[@X]")
    g = G.from_cells([book("fil_a", f, ["S"], tables=[tbl])])
    assert g.split_cells == 7
    assert [r.range for r in g.dependents("fil_a", "S", "A3")] == ["D3"]
    assert {r.sheet for r in g.unresolved()} == {"S"}  # D6:D8 refer outside the table


def test_array_formula_region() -> None:
    cells = [
        CellRecord("S", "C1", 1, 3, "n", None, "=A1:A3*B1:B3", None),
    ]
    rc = []
    for c in cells:
        rc.append(_ReadLike(c, "array", "C1:C3"))
    g = G.from_cells([BookCells("fil_a", structure(["S"]), rc)])
    deps = g.dependents("fil_a", "S", "A2")
    assert [r.range for r in deps] == ["C1:C3"]
    assert [r.range for r in g.precedents("fil_a", "S", "C2")] == ["A1:A3", "B1:B3"]


@dataclasses.dataclass(frozen=True)
class _ReadLike:
    """A CellRecord with X1's extra fields."""

    base: CellRecord
    formula_kind: str | None
    array_ref: str | None

    def __getattr__(self, name: str):
        return getattr(self.base, name)


def test_spill_reference_resolves_to_array_range() -> None:
    anchor = _ReadLike(CellRecord("S", "A1", 1, 1, "n", None, "=_xlfn.SEQUENCE(4)", None), "array", "A1:A4")
    user = CellRecord("S", "C1", 1, 3, "n", None, "=SUM(A1#)", None)
    g = G.from_cells([BookCells("fil_a", structure(["S"]), [anchor, user])])
    assert [(r.range, r.unresolved) for r in g.precedents("fil_a", "S", "C1")] == [("A1:A4", False)]
    lone = CellRecord("S", "C1", 1, 3, "n", None, "=SUM(B1#)", None)
    g2 = G.from_cells([BookCells("fil_a", structure(["S"]), [lone])])
    assert [r.unresolved for r in g2.precedents("fil_a", "S", "C1")] == [True]
    assert [r.unresolved for r in g2.dependents("fil_a", "S", "B9")] == [True]


def test_three_d_reference() -> None:
    f = {("Sum", 1, 1): "=SUM(Jan:Mar!B2)"}
    g = G.from_cells([book("fil_a", f, ["Jan", "Feb", "Mar", "Sum"])])
    assert {r.sheet for r in g.precedents("fil_a", "Sum", "A1")} == {"Jan", "Feb", "Mar"}
    assert [r.range for r in g.dependents("fil_a", "Feb", "B2")] == ["A1"]


def test_persian_sheet_names() -> None:
    f = {("خلاصه", 1, 1): "=SUM('فاکتورها'!B2:B9)", ("فاکتورها", 2, 3): "=B2*2"}
    g = G.from_cells([book("fil_fa", f, ["فاکتورها", "خلاصه"])])
    deps = g.dependents("fil_fa", "فاکتورها", "B2")
    assert {(r.sheet, r.range) for r in deps} == {("فاکتورها", "C2"), ("خلاصه", "A1")}


# ===========================================================================
# Unit: dynamic and approximate references are carried
# ===========================================================================


def _one(formula: str, sheets=("S", "T"), at=("S", 1, 1), **kw) -> FormulaDependencyGraph:
    return G.from_cells([book("fil_a", {at: formula}, list(sheets), **kw)])


def test_indirect_literal_is_exact_but_flagged() -> None:
    g = _one('=INDIRECT("T!B2:B4")')
    assert [(r.sheet, r.range, r.unresolved) for r in g.precedents("fil_a", "S", "A1")] == [
        ("T", "B2:B4", True)
    ]
    assert [r.unresolved for r in g.dependents("fil_a", "T", "B3")] == [True]
    assert g.dependents("fil_a", "T", "B5") == []
    (item,) = g.unresolved_items()
    assert item.kind == "indirect" and not item.reaches_everything


def test_indirect_computed_reaches_everything_in_its_workbook() -> None:
    g = G.from_cells(
        [
            book("fil_a", {("S", 1, 1): "=INDIRECT(B1)"}, ["S", "T"]),
            book("fil_b", {("X", 1, 1): "=Y1"}, ["X"]),
        ]
    )
    for sheet, cell in (("T", "Z99"), ("S", "C7")):
        res = g.dependents("fil_a", sheet, cell)
        assert [(r.range, r.unresolved) for r in res] == [("A1", True)], (sheet, cell)
    # B1 is a certain read of INDIRECT(B1)
    assert [(r.range, r.unresolved) for r in g.dependents("fil_a", "S", "B1")] == [("A1", False)]
    assert g.dependents("fil_b", "X", "Y1")[0].range == "A1"
    assert not any(r.file_id == "fil_a" for r in g.dependents("fil_b", "X", "Y1"))
    pre = g.precedents("fil_a", "S", "A1")
    assert ("S", "B1", False) in {(r.sheet, r.range, r.unresolved) for r in pre}
    assert {(r.sheet, r.range) for r in pre if r.unresolved} == {("S", "1:1048576"), ("T", "1:1048576")}
    (item,) = g.unresolved_items()
    assert item.reaches_everything


def test_indirect_bounded_column() -> None:
    g = _one('=INDIRECT("T!C"&(B1+1))')
    pre = {(r.sheet, r.range, r.unresolved) for r in g.precedents("fil_a", "S", "A1")}
    assert ("T", "C:C", True) in pre
    assert g.dependents("fil_a", "T", "D1") == []


def test_offset_literal_and_computed() -> None:
    g = _one("=SUM(OFFSET(T!A1,1,1,2,2))")
    assert ("T", "B2:C3", True) in {
        (r.sheet, r.range, r.unresolved) for r in g.precedents("fil_a", "S", "A1")
    }
    assert [r.unresolved for r in g.dependents("fil_a", "T", "C3")] == [True]
    assert g.dependents("fil_a", "T", "D4") == []
    g2 = _one("=SUM(OFFSET(T!A1,B1,0))")
    assert [r.unresolved for r in g2.dependents("fil_a", "T", "Q50")] == [True]


def test_unknown_function_and_parse_error_reach_everything() -> None:
    for f in ("=MYUDF(B1)", "=1+", '=GETPIVOTDATA("x",T!A1)'):
        g = _one(f)
        assert [r.unresolved for r in g.dependents("fil_a", "T", "K9")] == [True], f
        assert g.unresolved_items()[0].reaches_everything, f


def test_range_operator_over_index_is_approximate() -> None:
    # W1 gives the INDEX array argument as a reference and the range's bounding box as an
    # approximation; the box is carried as a possible read and listed as unresolved
    g = _one("=SUM(T!A1:INDEX(T!B1:B9,B1))")
    pre = {(r.sheet, r.range, r.unresolved) for r in g.precedents("fil_a", "S", "A1")}
    assert ("T", "A1:B9", True) in pre and ("S", "B1", False) in pre
    assert [r.unresolved for r in g.dependents("fil_a", "T", "A5")] == [True]
    assert [r.unresolved for r in g.dependents("fil_a", "T", "B5")] == [False]
    assert [r.range for r in g.unresolved()] == ["A1"]
    assert g.unresolved_items()[0].reach


def test_certain_path_wins_over_uncertain() -> None:
    f = {("S", 1, 1): '=INDIRECT("T!B1")', ("S", 2, 1): "=T!B1", ("S", 3, 1): "=A1+A2"}
    g = G.from_cells([book("fil_a", f, ["S", "T"])])
    res = {(r.range, r.unresolved) for r in g.dependents("fil_a", "T", "B1")}
    assert res == {("A1", True), ("A2", False), ("A3", False)}


def test_external_workbook_links() -> None:
    a = book(
        "fil_a",
        {("S", 1, 1): "=[1]Data!B2*2", ("S", 2, 1): "=[Other.xlsx]Data!B3"},
        ["S"],
        links={1: "file:///x/y/B%20Book.xlsx"},
    )
    b = book("fil_b", {("Data", 2, 3): "=B2+1"}, ["Data"], name="B Book.xlsx")
    g = G.from_cells([a, b])
    s = g.to_summary("fil_a")
    assert s.external_workbooks[0].file_id == "fil_b" and s.external_workbooks[0].resolved
    assert s.cross_workbook_edges == 2
    deps = {(r.file_id, r.range) for r in g.dependents("fil_b", "Data", "B2")}
    assert deps == {("fil_b", "C2"), ("fil_a", "A1")}
    # [Other.xlsx] is not in the graph: kept as missing_linked_file, its precedent flagged
    kinds = {i.kind for i in g.unresolved_items("fil_a")}
    assert kinds == {"missing_linked_file"}
    pre = g.precedents("fil_a", "S", "A2")
    assert [(r.file_id, r.sheet, r.range, r.unresolved) for r in pre] == [
        ("external:other.xlsx", "Data", "B3", False)
    ]
    # explicit link mapping overrides file-name matching
    g2 = G.from_cells(
        [
            book("fil_a", {("S", 1, 1): "=[1]Data!B2"}, ["S"], links={1: "zzz.xlsx"}),
            book("fil_b", {}, ["Data"]),
        ],
        links={"fil_a": {1: "fil_b"}},
    )
    assert g2.dependents("fil_b", "Data", "B2")[0].file_id == "fil_a"


def test_unresolved_reference_is_reported() -> None:
    g = _one("=NoSuchName+1")
    (item,) = g.unresolved_items()
    assert item.kind == "other" and "unknown_name" in (item.detail or "")
    assert [r.range for r in g.unresolved()] == ["A1"]


# ===========================================================================
# Unit: cycles
# ===========================================================================


def test_running_balance_is_not_a_cycle() -> None:
    f = _fill("S", 3, range(2, 5000), lambda r: f"=IF(A{r}=A{r - 1},C{r - 1},0)+B{r}")
    g = G.from_cells([book("fil_a", f, ["S"])])
    assert g.cycles() == []
    res = g.dependents("fil_a", "S", "B10")
    assert [r.range for r in res] == ["C10:C4999"]


def test_two_column_balance_is_not_a_cycle() -> None:
    f = _fill("S", 3, range(2, 300), lambda r: f"=D{r - 1}+B{r}")
    f |= _fill("S", 4, range(2, 300), lambda r: f"=C{r}-A{r}")
    g = G.from_cells([book("fil_a", f, ["S"])])
    assert g.cycles() == []


def test_cycles_are_found() -> None:
    g = _one("=A1+1")
    (cyc,) = g.cycles()
    assert cyc.verified and cyc.cells == (("fil_a", "S", "A1"),)
    f = {("S", 1, 1): "=B1", ("S", 1, 2): "=T!C3", ("T", 3, 3): "=S!A1*2", ("S", 9, 9): "=A1"}
    g2 = G.from_cells([book("fil_a", f, ["S", "T"])])
    (cyc2,) = g2.cycles()
    assert set(cyc2.cells) == {("fil_a", "S", "A1"), ("fil_a", "S", "B1"), ("fil_a", "T", "C3")}
    assert any("circular_reference" in (i.detail or "") for i in g2.unresolved_items())
    # opposite directions inside one region: B2 reads B3 and B3 reads B2
    f3 = _fill("S", 2, range(2, 6), lambda r: f"=B{r - 1}+B{r + 1}")
    assert G.from_cells([book("fil_a", f3, ["S"])]).cycles()


def test_cycle_too_large_is_reported_unverified() -> None:
    f = _fill("S", 2, range(2, 400), lambda r: f"=B{r - 1}+B{r + 1}")
    g = G.from_cells([book("fil_a", f, ["S"])], limits=GraphLimits(max_cycle_cells=100))
    (cyc,) = g.cycles()
    assert not cyc.verified and cyc.cells == ()


# ===========================================================================
# Unit: limits
# ===========================================================================


@pytest.mark.parametrize(
    ("limits", "name"),
    [
        (GraphLimits(max_formula_cells=10), "max_formula_cells"),
        (GraphLimits(max_regions=1), "max_regions"),
        (GraphLimits(max_workbooks=0), "max_workbooks"),
        (GraphLimits(max_sheets=1), "max_sheets"),
        (GraphLimits(max_reads=1), "max_reads"),
        (GraphLimits(max_reads_per_formula=1), "max_reads_per_formula"),
    ],
)
def test_build_limits(limits: GraphLimits, name: str) -> None:
    f = _fill("S", 3, range(1, 21), lambda r: f"=A{r}+B{r}")
    f[("S", 1, 5)] = "=1"
    with pytest.raises(GraphLimitExceeded) as e:
        G.from_cells([book("fil_a", f, ["S", "T"])], limits=limits)
    assert e.value.reason.params["limit"] == name


def test_split_limit() -> None:
    tbl = TableObject(
        name="T", display_name="T", sheet="S", ref="A1:B5", columns=("X", "Y"),
        header_row_count=1, totals_row_count=0, calculated_columns={}, part="",
    )  # fmt: skip
    f = _fill("S", 4, range(2, 9), lambda r: "=T[@X]")
    with pytest.raises(GraphLimitExceeded):
        G.from_cells([book("fil_a", f, ["S"], tables=[tbl])], limits=GraphLimits(max_split_cells=3))


def test_query_limits() -> None:
    f = {("S", r, 2): f"=A{r}" for r in range(1, 50, 2)}  # 25 separate regions (gaps)
    g = G.from_cells([book("fil_a", f, ["S"])], limits=GraphLimits(max_query_steps=5))
    with pytest.raises(GraphLimitExceeded) as e:
        g.dependents("fil_a", "S", "A1:A50")
    assert e.value.reason.params["limit"] == "max_query_steps"
    g2 = G.from_cells([book("fil_a", f, ["S"])], limits=GraphLimits(max_query_results=3))
    with pytest.raises(GraphLimitExceeded):
        g2.dependents("fil_a", "S", "A1:A50")


def test_cells_out_of_order_and_duplicate_workbook() -> None:
    cells = [
        CellRecord("S", "A2", 2, 1, "n", None, "=B2", None),
        CellRecord("S", "A1", 1, 1, "n", None, "=B1", None),
    ]
    with pytest.raises(ValueError):
        G.from_cells([BookCells("fil_a", structure(["S"]), cells)])
    with pytest.raises(GraphError):
        G.from_cells([book("fil_a", {}, ["S"]), book("fil_a", {}, ["S"])])
