"""X1 against the T1 purchases and logistics fixtures (expected models in fixtures/purchases/expected)."""

from __future__ import annotations

import hashlib
import json
import math
from decimal import Decimal
from functools import cache
from pathlib import Path

import pytest

from desk.types import Fingerprint
from desk.xlsx import reader as R
from desk.xlsx.fingerprint import fingerprint

T1 = Path(__file__).resolve().parents[2] / "fixtures" / "purchases"
MANIFEST = json.loads((T1 / "manifest.json").read_text(encoding="utf-8"))
MODELS = {
    "Purchases.xlsx": "model_en.json",
    "خرید.xlsx": "model_fa.json",
    "مشتريات.xlsx": "model_ar.json",
    "Logistics.xlsx": "model_logistics.json",
}

# The T1 generator's own R1C1 converter turns an absolute whole-column reference such as
# Invoices!$J:$J into "C10" and then reads that as cell C10 (giving R[5]C[-1]). The reader writes
# the correct R1C1 (C10). These regions are compared against the correct form instead; the
# fixture bug is reported to the T1 owner.
FIXTURE_R1C1_BUG = {
    "summary_invoiced_aed": "=SUMIFS(Invoices!C10,Invoices!C3,RC1)",
    "summary_paid_aed": "=SUMIFS(Payments!C7,Payments!C3,RC1)",
    "payments_debit_aed": '=IF(RC[-2]="INV",INDEX(Invoices!C10,MATCH(RC[-1],Invoices!C1,0)),0)',
}


def _bug_corrected(book: str, region: str) -> str | None:
    """The correct R1C1 of a FIXTURE_R1C1_BUG region, with the variant's sheet names."""
    text = FIXTURE_R1C1_BUG.get(region)
    if text is None:
        return None
    for key in ("fa", "ar"):
        v = MANIFEST["variants"][key]
        if v["file"] == book:
            for en, local in zip(MANIFEST["variants"]["en"]["sheets"], v["sheets"], strict=True):
                text = text.replace(f"{en}!", "'" + local.replace("'", "''") + "'!")
    return text


@cache
def model(book: str) -> dict:
    return json.loads((T1 / "expected" / MODELS[book]).read_text(encoding="utf-8"))


@cache
def cells(book: str) -> dict[tuple[str, str], R.ReadCell]:
    return {(c.sheet, c.ref): c for c in R.read_cells(T1 / book)}


def test_reads_at_least_the_planned_line_rows() -> None:
    lines = [
        c for (s, _), c in cells("Purchases.xlsx").items() if s == "PO_Lines" and c.col == 1 and c.row > 1
    ]
    assert len(lines) == 1210


@pytest.mark.parametrize("book", list(MODELS))
def test_fingerprint_equals_the_expected_model(book: str) -> None:
    expected = Fingerprint.model_validate(model(book)["fingerprint"])
    assert fingerprint(T1 / book) == expected


@pytest.mark.parametrize("entry", MANIFEST["workbooks"], ids=lambda w: w["file"])
def test_structure_of_every_manifest_workbook(entry: dict) -> None:
    path = T1 / entry["file"]
    exp = entry["structure"]
    d = R.read_details(path)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"]
    for got, e in zip(d.sheets, exp["sheets"], strict=True):
        i = got.info
        assert (i.name, i.index, i.state, i.rtl, i.used_range, i.protected) == (
            e["name"],
            e["index"],
            e["state"],
            e["rtl"],
            e["used_range"],
            e["protected"],
        )
        assert (got.cells, got.formulas, got.errors, got.shared_formula_groups, got.array_formulas) == (
            e["cells"],
            e["formulas"],
            e["errors"],
            e["shared_formula_groups"],
            e["array_formulas"],
        ), i.name
        assert (len(got.merges), len(got.data_validations), len(got.conditional_formats)) == (
            e["merges"],
            e["data_validations"],
            e["conditional_formats"],
        ), i.name
        assert list(got.tables) == e["tables"]
        assert (got.charts, got.images, got.pivots, len(got.comments)) == (
            e["charts"],
            e["images"],
            e["pivots"],
            e["comments"],
        )
    st = d.structure
    assert [
        {"name": n.name, "refers_to": n.refers_to, "scope": n.scope_sheet or "workbook", "hidden": n.hidden}
        for n in st.defined_names
    ] == exp["defined_names"]
    assert [
        {"index": x.index, "target": x.target, "sheets": list(x.sheet_names)} for x in d.external_links
    ] == exp["external_links"]
    assert st.has_macros == exp["has_macros"]
    assert d.pivot_caches == exp["pivot_caches"]


@pytest.mark.parametrize("book", list(MODELS))
def test_sheets_and_defined_names_equal_the_model(book: str) -> None:
    m = model(book)
    st = R.read_structure(T1 / book)
    assert [
        {
            "name": s.name,
            "index": s.index,
            "state": s.state,
            "rtl": s.rtl,
            "used_range": s.used_range,
            "protected": s.protected,
        }
        for s in st.sheets
    ] == [
        {k: s[k] for k in ("name", "index", "state", "rtl", "used_range", "protected")} for s in m["sheets"]
    ]
    assert [n.model_dump(mode="json") for n in st.defined_names] == m["defined_names"]


@pytest.mark.parametrize("book", list(MODELS))
def test_table_objects_equal_the_model(book: str) -> None:
    m = model(book)
    st = R.read_structure(T1 / book)
    objects = {t.name: t for t in st.table_objects}
    expected = [t for t in m["tables"] if t["table_object"]]
    assert set(objects) == {t["table_object"] for t in expected}
    for t in expected:
        obj = objects[t["table_object"]]
        assert obj.sheet == t["sheet"] and obj.ref == t["range"]
        assert obj.header_row_count == len(t["header_rows"]) and obj.totals_row_count == len(t["totals_rows"])
        assert list(obj.columns) == [c["header"] for c in t["columns"]]
        first = t["first_data_row"]
        for c in t["columns"]:
            calc = obj.calculated_columns.get(c["header"])
            if c["role"] in ("calculated", "mixed") and c["formula_r1c1"]:
                assert calc is not None, c["header"]
                assert R.to_r1c1(calc, f"{c['letter']}{first}") == c["formula_r1c1"], c["header"]
            else:
                assert calc is None, c["header"]


@pytest.mark.parametrize("book", list(MODELS))
def test_formula_regions_expand_to_the_expected_r1c1(book: str) -> None:
    m = model(book)
    got = cells(book)
    regions = m["dependency_summary"]["regions"]
    assert regions
    total = 0
    for rg in regions:
        r1, c1, r2, c2 = R.parse_range(rg["range"])
        want = _bug_corrected(book, rg["id"]) or rg["formula_r1c1"]
        n = 0
        for row in range(r1, r2 + 1):
            for col in range(c1, c2 + 1):
                c = got.get((rg["sheet"], R.cell_ref(row, col)))
                if c is not None and c.formula is not None and c.formula_r1c1 == want:
                    n += 1
        assert n == rg["cell_count"], (rg["id"], n)
        total += n
    formula_cells = sum(1 for c in got.values() if c.formula)
    assert formula_cells == m["dependency_summary"]["formula_cells"]
    assert total == formula_cells, "every formula cell belongs to exactly one expected region"


def test_fixture_r1c1_bug_cases_are_the_whole_column_references() -> None:
    got = cells("Purchases.xlsx")
    assert got[("Summary", "D5")].formula == "=SUMIFS(Invoices!$J:$J,Invoices!$C:$C,$A5)"
    assert got[("Summary", "D5")].formula_r1c1 == FIXTURE_R1C1_BUG["summary_invoiced_aed"]
    assert got[("Summary", "D20")].formula == "=SUMIFS(Invoices!$J:$J,Invoices!$C:$C,$A20)"


def test_po_lines_shared_formulas_expand_per_row() -> None:
    got = cells("Purchases.xlsx")
    structured = "=_xlfn.XLOOKUP(tblLines[[#This Row],[Currency]],tblFX[Currency],tblFX[Rate_AED])"
    for row in range(2, 1212):
        assert got[("PO_Lines", f"H{row}")].formula == f"=E{row}*F{row}"
        assert got[("PO_Lines", f"I{row}")].formula == structured
        j = got[("PO_Lines", f"J{row}")]
        if row == 49:  # seeded fault: a constant typed over the calculated cell
            assert j.formula is None and j.value == Decimal("100.92")
        else:
            assert j.formula == f"=H{row}*I{row}" and j.formula_kind == "shared"


def test_po_lines_values_agree_with_python_calamine() -> None:
    for sheet in R.sheet_names(T1 / "Purchases.xlsx"):
        cal = R.calamine_values(T1 / "Purchases.xlsx", sheet)
        ours = {c.ref: c for c in R.read_cells(T1 / "Purchases.xlsx", [sheet], r1c1=False, ranges=False)}
        assert set(cal) <= set(ours)
        for ref, v in cal.items():
            rec = ours[ref]
            if isinstance(v, bool):
                assert rec.value is v
            elif isinstance(v, float | int):
                got = rec.serial if rec.type == "d" else rec.value
                assert math.isclose(float(got), v, rel_tol=1e-12), (sheet, ref)  # type: ignore[arg-type]
            elif isinstance(v, str) and rec.type != "e":
                assert rec.value == v, (sheet, ref)


def test_manifest_check_values() -> None:
    for chk in MANIFEST["check_values"]:
        c = cells(chk["workbook"])[tuple(chk["cell"].split("!"))]  # type: ignore[index]
        got = R.to_cell_value(c).model_dump(mode="json")
        if got["type"] == "date" and chk["value"]["type"] == "number":
            # the manifest lists date-formatted serials as numbers; the contract date value keeps the serial
            got = {"type": "number", "value": got["serial"]}
        assert got == chk["value"], chk["cell"]
        assert c.formula == chk["formula"], chk["cell"]


def test_logistics_external_link_target_and_cached_values() -> None:
    d = R.read_details(T1 / "Logistics.xlsx")
    (link,) = d.external_links
    assert link.target == "Purchases.xlsx" and link.kind == "externalBook" and link.index == 1
    assert link.sheet_names == tuple(MANIFEST["variants"]["en"]["sheets"])
    purchases = cells("Purchases.xlsx")
    cached = list(R.read_external_cache(T1 / "Logistics.xlsx"))
    assert len(cached) == link.cached_cells > 1000
    for c in cached:
        src = purchases[(c.sheet, c.ref)]
        if isinstance(c.value, Decimal):
            assert math.isclose(float(c.value), float(src.value), rel_tol=1e-12), (c.sheet, c.ref)  # type: ignore[arg-type]
        else:
            assert c.value == src.value, (c.sheet, c.ref)
    dash = cells("Logistics.xlsx")[("Dashboard", "B2")]
    assert dash.formula == "=[1]Summary!$C$35" and dash.formula_r1c1 == "=[1]Summary!R35C3"


def test_logistics_external_formulas_expand_per_row() -> None:
    got = cells("Logistics.xlsx")
    for row in (2, 3, 150, 295):
        assert got[("Freight", f"C{row}")].formula == (
            f"=INDEX([1]PO!$C$2:$C$309,MATCH(B{row},[1]PO!$A$2:$A$309,0))"
        )
        assert got[("Freight", f"D{row}")].formula_r1c1 == (
            "=SUMPRODUCT(([1]PO_Lines!R2C1:R1211C1=RC[-2])*[1]PO_Lines!R2C10:R1211C10)"
        )


@pytest.mark.parametrize("variant", ["fa", "ar"])
def test_rtl_variants_keep_local_text(variant: str) -> None:
    v = MANIFEST["variants"][variant]
    st = R.read_structure(T1 / v["file"])
    assert [s.name for s in st.sheets] == v["sheets"] and all(s.rtl for s in st.sheets)
    got = cells(v["file"])
    po_sheet = v["sheets"][4]
    dates = [c.value for (s, ref), c in got.items() if s == po_sheet and ref.startswith("B") and c.row > 1]
    assert dates and all(isinstance(x, str) for x in dates)
    digits = "۰۱۲۳۴۵۶۷۸۹" if variant == "fa" else "٠١٢٣٤٥٦٧٨٩"
    assert any(ch in digits for ch in dates[0])  # type: ignore[union-attr]


def test_history_versions_differ_only_where_the_manifest_says() -> None:
    v4 = R.read_structure(T1 / "history" / "Purchases.v4.xlsx")
    v5 = R.read_structure(T1 / "history" / "Purchases.v5.xlsx")
    po4 = next(t for t in v4.table_objects if t.name == "tblPO")
    po5 = next(t for t in v5.table_objects if t.name == "tblPO")
    assert "Incoterm" not in po4.columns and "Incoterm" in po5.columns
