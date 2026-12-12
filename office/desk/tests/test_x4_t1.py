"""X4 acceptance on the T1 fixture: every history diff v1-v6 against the manifest, and before/after pairs
made with the X2 patcher (patched cells direct; with LibreOffice values, moved totals ripple)."""

from __future__ import annotations

import collections
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from test_x2_patcher import s01_op
from x2_util import W, num, txt
from x3_util import PURCHASES, manifest

from desk.interfaces import WorkbookRef
from desk.model.graph import FormulaDependencyGraph
from desk.types import WorkbookModel
from desk.xlsx.diff import CellDiffResult, diff
from desk.xlsx.patcher import apply_cell_ops
from desk.xlsx.recalc import LibreOfficeRecalculator, find_soffice

MANIFEST = manifest(PURCHASES)
HISTORY = MANIFEST["history"]["versions"]
TABLE_SHEETS = {
    "po": "PO",
    "po_lines": "PO_Lines",
    "shipments": "Shipments",
    "invoices": "Invoices",
    "payments": "Payments",
}
MODEL = WorkbookModel.model_validate(
    json.loads((PURCHASES / "expected" / "model_en.json").read_text(encoding="utf-8"))
)


def hist(v: int) -> Path:
    return PURCHASES / "history" / f"Purchases.v{v}.xlsx"


@pytest.fixture(scope="module")
def history_diffs() -> dict[tuple[int, bool], CellDiffResult]:
    out = {}
    for v in range(1, 6):
        out[(v, True)] = diff(hist(v), hist(v + 1), model=MODEL, file_id="fil_purchases")
        out[(v, False)] = diff(hist(v), hist(v + 1))
    return out


def rows_added(r: CellDiffResult, sheet: str) -> int:
    return next(a.rows_added for a in r.alignments if a.sheet == sheet)


@pytest.mark.parametrize("with_model", [True, False], ids=["model", "inferred"])
@pytest.mark.parametrize("v", range(1, 6))
def test_history_rows_added_match_the_manifest(history_diffs: Any, v: int, with_model: bool) -> None:
    r = history_diffs[(v, with_model)]
    before, after = HISTORY[v - 1]["rows"], HISTORY[v]["rows"]
    for table, sheet in TABLE_SHEETS.items():
        assert rows_added(r, sheet) == after[table] - before[table], (table, v)
        added_keys = {
            tuple(sorted(c.row_key.items()))
            for c in r.added
            if c.address.sheet == sheet and c.address.cell.startswith("A") and c.row_key
        }
        assert len(added_keys) == after[table] - before[table]
    assert r.removed == ()
    assert all(a.rows_removed == 0 for a in r.alignments)
    assert all(a.mode == "keyed" for a in r.alignments)
    # master data does not change between versions
    assert not [c for c in r.changes if c.sheet in ("Suppliers", "Items", "Categories", "FX")]
    # Payments rows are re-sorted by supplier and date: inserted rows move the rest, nothing is edited
    pay = next(a for a in r.alignments if a.sheet == "Payments")
    assert pay.rows_moved > 0
    assert not [c for c in r.changes if c.sheet == "Payments" and c.kind != "added"]


@pytest.mark.parametrize("with_model", [True, False], ids=["model", "inferred"])
def test_history_status_transitions_match_the_manifest(history_diffs: Any, with_model: bool) -> None:
    status_col = {"PO": "D", "Shipments": "F"}
    seen: dict[str, collections.Counter[tuple[str, str]]] = {
        "po": collections.Counter(),
        "shipments": collections.Counter(),
    }
    for v in range(1, 6):
        r = history_diffs[(v, with_model)]
        for c in r.changes:
            if c.kind == "direct" and c.sheet in status_col and c.ref.startswith(status_col[c.sheet]):
                table = "po" if c.sheet == "PO" else "shipments"
                seen[table][(c.before.value, c.after.value)] += 1
                if with_model:
                    assert c.table_id == table and c.column_id == "status"
                    assert c.row_key and next(iter(c.row_key.values())).startswith(("PO-", "SH-"))
    for table in ("po", "shipments"):
        expected = {
            (t["from"], t["to"]): t["count"] for t in MANIFEST["history"]["status_transitions"][table]
        }
        assert dict(seen[table]) == expected
    assert sum(seen["po"].values()) == 341 and sum(seen["shipments"].values()) == 156


def test_history_direct_changes_are_only_the_expected_columns(history_diffs: Any) -> None:
    for v in range(1, 6):
        r = history_diffs[(v, True)]
        cols = collections.Counter((c.address.sheet, c.column_id) for c in r.direct)
        assert set(cols) <= {
            ("PO", "status"),
            ("Shipments", "status"),
            ("Shipments", "delivery_date"),
            ("Shipments", None),  # K1 =SUM(H2:Hn) grows with the table: a formula edit
            ("Summary", None),  # B2 report date
        }, cols
        k1 = next(c for c in r.changes if c.sheet == "Shipments" and c.ref == "K1")
        assert k1.kind == "direct" and k1.formula_changed
        assert next(c for c in r.changes if c.sheet == "Summary" and c.ref == "B2").kind == "direct"
        # totals that moved because rows were added are ripple, with their formula unchanged
        assert r.ripple and all(c.address.sheet == "Summary" for c in r.ripple)
        assert {c.address.cell for c in r.ripple if c.address.cell[1:] in ("35", "38")} >= {"C35", "C38"}
        assert all(not c.formula_changed for c in r.changes if c.kind == "ripple")
        assert r.lookalikes == () and r.format_only == ()


def test_history_v5_column_added_by_header(history_diffs: Any) -> None:
    expected = json.loads((PURCHASES / "expected" / "model_diffs.json").read_text(encoding="utf-8"))
    v5 = next(d for d in expected if d["to_file_version"] == "fv_purchases_v5")
    added = next(ch for ch in v5["changes"] if ch["entity"] == "column" and ch["change"] == "added")
    for with_model in (True, False):
        r = history_diffs[(4, with_model)]
        po = next(a for a in r.alignments if a.sheet == "PO")
        assert po.columns_added == (added["after"]["letter"],)
        f_cells = [c for c in r.added if c.address.sheet == "PO" and c.address.cell.startswith("F")]
        assert len(f_cells) == HISTORY[4]["rows"]["po"] + 1  # header and every row, old and new
        assert {c.after.value for c in f_cells if c.address.cell != "F1"} <= set(added["after"]["values"])
        # Lines and Total_AED moved from F:G to G:H with their formulas: no direct or ripple there
        assert not [
            c for c in r.changes if c.sheet == "PO" and c.kind in ("direct", "ripple") and c.ref[0] in "GH"
        ]
    assert {s.kind for s in history_diffs[(4, True)].structure} >= {
        "table_columns_changed",
        "table_range_changed",
    }


def test_history_parts_and_contract_records(history_diffs: Any) -> None:
    r = history_diffs[(1, True)]
    assert r.parts_changed == (
        "xl/sharedStrings.xml",
        "xl/tables/table1.xml",
        "xl/tables/table2.xml",
        "xl/worksheets/sheet10.xml",
        "xl/worksheets/sheet5.xml",
        "xl/worksheets/sheet6.xml",
        "xl/worksheets/sheet7.xml",
        "xl/worksheets/sheet8.xml",
        "xl/worksheets/sheet9.xml",
    )
    assert not [
        s for s in r.structure if s.kind.startswith(("macros", "external_link", "defined_name", "styles"))
    ]
    for c in r.direct[:5] + r.added[:5] + r.ripple[:5]:
        assert c.address.file_id == "fil_purchases"


# ---------------------------------------------------------------------------
# X2-made pairs
# ---------------------------------------------------------------------------

WRITES = [
    W("PO_Lines", "E2", num("999"), 0),
    W("Payments", "G3", num("1500.25"), 1),
    W("Suppliers", "C2", txt("شركت نمونه"), 2),
    W("Invoices", "F10", num("10"), 3),
]


@pytest.fixture(scope="module")
def x2_pair(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path, Any]:
    src = PURCHASES / "Purchases.xlsx"
    dst = tmp_path_factory.mktemp("x4x2") / "Purchases.xlsx"
    report = apply_cell_ops(src, WRITES, dst)
    return src, dst, report


def test_x2_patched_cells_are_direct(x2_pair: Any) -> None:
    src, dst, report = x2_pair
    r = diff(src, dst, model=MODEL)
    assert {(c.address.sheet, c.address.cell) for c in r.direct} == {(w.sheet, w.cell) for w in WRITES}
    assert r.added == () and r.removed == () and r.format_only == ()
    assert r.ripple == ()  # the patch keeps the old cached values; only an engine can show the ripple
    assert set(r.parts_changed) == set(report.parts_changed)
    e2 = next(c for c in r.direct if c.address.cell == "E2")
    assert e2.table_id == "po_lines" and e2.column_id == "quantity"
    assert e2.row_key == {"po_no": "PO-2025-0001", "line_no": 1}
    assert e2.before.value == Decimal("200") and e2.after.value == Decimal("999")


def test_x2_lookalike_write_on_the_persian_variant(tmp_path: Path) -> None:
    src = PURCHASES / "خرید.xlsx"
    from desk.xlsx.reader import as_cell_source

    cs = as_cell_source(src)
    sheet = cs.sheet_names()[0]
    name = next(c for c in cs.cells(sheet, "C2:C40") if "ی" in str(c.value) or "ک" in str(c.value))
    swapped = str(name.value).replace("ی", "ي").replace("ک", "ك")
    dst = tmp_path / "خرید.xlsx"
    apply_cell_ops(src, [W(sheet, name.ref, txt(swapped))], dst)
    r = diff(src, dst)
    (c,) = r.direct
    assert c.address.sheet == sheet and c.address.cell == name.ref
    assert c.lookalike is not None and c.lookalike.kind == "arabic_persian_letters"
    assert r.lookalikes == (c,)


def test_x2_appended_row_is_added_with_its_formulas(tmp_path: Path) -> None:
    src = PURCHASES / "Purchases.xlsx"
    dst = tmp_path / "Purchases.xlsx"
    apply_cell_ops(src, [s01_op()], dst)
    r = diff(src, dst, model=MODEL)
    assert {c.address.cell for c in r.added} == {f"{c}1212" for c in "ABCDEFGHIJ"}
    assert all(c.row_key == {"po_no": "PO-2025-0306", "line_no": 2} for c in r.added)
    formulas = {c.ref: c.formula_after for c in r.changes if c.formula_after}
    assert formulas["H1212"] == "=E1212*F1212"
    assert r.direct == () and r.ripple == ()
    assert any(s.kind == "table_range_changed" and s.target == "tblLines" for s in r.structure)


# ---------------------------------------------------------------------------
# with LibreOffice values: totals ripple (marker ``container``)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def lo() -> LibreOfficeRecalculator:
    if find_soffice() is None:
        pytest.skip("LibreOffice (soffice) not installed")
    r = LibreOfficeRecalculator()
    try:
        r.version()
        r.recalculate([PURCHASES / "Purchases.xlsx"], PURCHASES / "Purchases.xlsx", timeout_s=120)
    except Exception as exc:
        pytest.skip(f"LibreOffice is installed but cannot run here (sandboxed?): {exc}")
    return r


@pytest.mark.container
def test_x2_append_with_engine_values_moves_the_manifest_totals(
    lo: LibreOfficeRecalculator, tmp_path: Path
) -> None:
    src = PURCHASES / "Purchases.xlsx"
    dst = tmp_path / "Purchases.xlsx"
    apply_cell_ops(src, [s01_op()], dst)
    rb = lo.recalculate([src], src)
    ra = lo.recalculate([dst], dst)
    graph = FormulaDependencyGraph.build([WorkbookRef(file_id="fil_purchases", path=dst)])
    r = diff(src, dst, rb, ra, MODEL, file_id="fil_purchases", graph=graph)
    s01 = json.loads((PURCHASES / "expected" / "scenario_S01.json").read_text(encoding="utf-8"))
    moved = {
        (m["sheet"], m["cell"])
        for m in s01["values_moved"]
        if m["workbook"] == "Purchases.xlsx" and m["formula"] and m["before"] is not None
    }
    assert {(c.address.sheet, c.address.cell) for c in r.ripple} == moved
    assert all(c.explained for c in r.changes if c.kind == "ripple")
    for m in s01["values_moved"]:
        if (m["sheet"], m["cell"]) in moved:
            c = next(x for x in r.ripple if (x.address.sheet, x.address.cell) == (m["sheet"], m["cell"]))
            assert float(c.after.value) == pytest.approx(m["after"]) and float(
                c.before.value
            ) == pytest.approx(m["before"])
    assert {c.address.cell for c in r.added} == {f"{c}1212" for c in "ABCDEFGHIJ"}
    j = next(c for c in r.added if c.address.cell == "J1212")
    assert float(j.after.value) == pytest.approx(4590.625)  # engine value of the appended formula
    assert r.direct == ()


@pytest.mark.container
def test_x2_writes_with_engine_values(lo: LibreOfficeRecalculator, x2_pair: Any) -> None:
    src, dst, _report = x2_pair
    r = diff(src, dst, lo.recalculate([src], src), lo.recalculate([dst], dst), MODEL)
    assert {(c.address.sheet, c.address.cell) for c in r.direct} == {(w.sheet, w.cell) for w in WRITES}
    ripple = {(c.address.sheet, c.address.cell) for c in r.ripple}
    # quantity of PO-2025-0001 line 1: its amounts, the PO total, the supplier's ordered total, totals
    assert {
        ("PO_Lines", "H2"),
        ("PO_Lines", "J2"),
        ("PO", "H2"),
        ("Summary", "C35"),
        ("Summary", "C38"),
    } <= ripple
    # the credit on Payments row 3 moves the running balance of that supplier's later rows
    assert ("Payments", "H3") in ripple and ("Payments", "H4") in ripple
    assert all(c.address.sheet in ("PO_Lines", "PO", "Summary", "Payments", "Invoices") for c in r.ripple)
    assert all(not c.formula_changed for c in r.changes if c.kind == "ripple")
