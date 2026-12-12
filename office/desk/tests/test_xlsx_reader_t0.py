"""X1 against the T0 structure fixtures: every manifest feature is read correctly."""

from __future__ import annotations

import datetime as dt
import json
import math
from decimal import Decimal
from pathlib import Path

import pytest

from desk.interfaces import CellSource, WorkbookReader
from desk.types import ExcelError, FileVersionRef
from desk.xlsx import reader as R
from desk.xlsx.fingerprint import content_fingerprint, fingerprint

T0 = Path(__file__).resolve().parents[2] / "fixtures" / "structure"
MANIFEST = json.loads((T0 / "manifest.json").read_text(encoding="utf-8"))
BOOKS = {w["file"]: w for w in MANIFEST["workbooks"]}
READABLE = [f for f, w in BOOKS.items() if not w.get("must_reject")]


def _split(cell: str) -> tuple[str, str]:
    sheet, ref = cell.rsplit("!", 1)
    if sheet.startswith("'"):
        sheet = sheet[1:-1].replace("''", "'")
    return sheet, ref


def _cells(name: str) -> dict[tuple[str, str], R.ReadCell]:
    return {(c.sheet, c.ref): c for c in R.read_cells(T0 / name)}


def _same(expected: object, rec: R.ReadCell) -> bool:
    if isinstance(expected, dict) and "error" in expected:
        return rec.type == "e" and rec.value == ExcelError(expected["error"])
    if isinstance(expected, bool):
        return rec.type == "b" and rec.value is expected
    if isinstance(expected, (int, float)):
        got = rec.serial if rec.type == "d" else rec.value
        return isinstance(got, Decimal) and math.isclose(
            float(got), float(expected), rel_tol=1e-12, abs_tol=1e-12
        )
    if isinstance(expected, str):
        return rec.type == "s" and rec.value == expected
    return False


def test_manifest_lists_every_t0_workbook() -> None:
    on_disk = {p.name for p in T0.iterdir() if p.suffix in (".xlsx", ".xlsm")}
    assert on_disk == set(BOOKS)
    assert len(READABLE) == 18


@pytest.mark.parametrize("name", READABLE)
def test_fingerprint_matches_manifest(name: str) -> None:
    w = BOOKS[name]
    fp = fingerprint(T0 / name)
    assert fp.sha256 == w["sha256"]
    assert fp.parts == w["parts"]
    assert fp.has_macros == w["structure"]["has_macros"]
    assert fp.defined_names == len(w["structure"]["defined_names"])
    assert fp.external_links == len(w["structure"]["external_links"])
    assert [s.sheet for s in fp.sheets] == [s["name"] for s in w["structure"]["sheets"]]
    for got, exp in zip(fp.sheets, w["structure"]["sheets"], strict=True):
        assert (
            got.cells,
            got.formulas,
            got.errors,
            got.merges,
            got.validations,
            got.conditional_formats,
            got.tables,
            got.charts,
            got.images,
            got.pivots,
            got.comments,
        ) == (
            exp["cells"],
            exp["formulas"],
            exp["errors"],
            exp["merges"],
            exp["data_validations"],
            exp["conditional_formats"],
            len(exp["tables"]),
            exp["charts"],
            exp["images"],
            exp["pivots"],
            exp["comments"],
        ), got.sheet


@pytest.mark.parametrize("name", READABLE)
def test_structure_matches_manifest(name: str) -> None:
    w = BOOKS[name]["structure"]
    d = R.read_details(T0 / name)
    st = d.structure
    for got, exp in zip(d.sheets, w["sheets"], strict=True):
        i = got.info
        assert (i.name, i.index, i.state, i.rtl, i.used_range, i.protected) == (
            exp["name"],
            exp["index"],
            exp["state"],
            exp["rtl"],
            exp["used_range"],
            exp["protected"],
        )
        assert got.shared_formula_groups == exp["shared_formula_groups"]
        assert got.array_formulas == exp["array_formulas"]
        assert list(got.tables) == exp["tables"]
        assert i.part.startswith("xl/worksheets/")
    names = [
        {"name": n.name, "refers_to": n.refers_to, "scope": n.scope_sheet or "workbook", "hidden": n.hidden}
        for n in st.defined_names
    ]
    assert names == w["defined_names"]
    assert [(x.index, x.target) for x in st.external_links] == [
        (x["index"], x["target"]) for x in w["external_links"]
    ]
    assert st.has_macros == w["has_macros"]
    assert d.pivot_caches == w["pivot_caches"]


@pytest.mark.parametrize("name", READABLE)
def test_every_listed_cell_has_its_value_and_formula(name: str) -> None:
    listing = BOOKS[name]["cells"]
    cells = _cells(name)
    assert len(cells) == len(listing), "reader returns exactly the non-empty cells"
    for e in listing:
        rec = cells[_split(e["cell"])]
        assert _same(e["value"], rec), (e, rec)
        assert rec.formula == e.get("formula"), e["cell"]


@pytest.mark.parametrize("name", READABLE)
def test_values_agree_with_python_calamine(name: str) -> None:
    for sheet in R.sheet_names(T0 / name):
        cal = R.calamine_values(T0 / name, sheet)
        ours = {c.ref: c for c in R.read_cells(T0 / name, [sheet])}
        for ref, v in cal.items():
            rec = ours[ref]
            if isinstance(v, bool):
                assert rec.value is v
            elif isinstance(v, float | int):
                got = rec.serial if rec.type == "d" else rec.value
                assert isinstance(got, Decimal) and math.isclose(float(got), v, rel_tol=1e-12), (ref, v, rec)
            elif isinstance(v, str):
                if rec.type == "e":
                    assert v == rec.value.value  # type: ignore[union-attr]
                else:
                    assert rec.value == v, (ref, v, rec)
            elif isinstance(v, dt.datetime | dt.date):
                if rec.type == "n" and rec.value == 60:
                    continue  # 1900-02-29 does not exist; calamine invents a date, we keep the number
                assert rec.type == "d"
                want = v if isinstance(v, dt.datetime) else dt.datetime(v.year, v.month, v.day)
                assert abs(rec.value - want) < dt.timedelta(seconds=1)  # type: ignore[operator]
        # calamine skips nothing we return as a value
        valued = {r for r, c in ours.items() if c.value not in (None, "")}
        assert valued <= set(cal) | {r for r, c in ours.items() if c.type == "e"}


# ---------------------------------------------------------------- feature blocks


def test_plain_table_shared_formula_expands_per_row() -> None:
    exp = BOOKS["plain_table.xlsx"]["expected"]
    cells = _cells("plain_table.xlsx")
    for row in range(2, 22):
        c = cells[("Data", f"E{row}")]
        assert c.formula == f"=C{row}*D{row}"
        assert c.formula_r1c1 == "=RC[-2]*RC[-1]"
        assert c.formula_kind == "shared"
    assert cells[("Data", "E2")].formula == exp["shared_formula_group"]["master"]
    assert cells[("Data", "E21")].formula == exp["shared_formula_group"]["row_21"]
    assert float(cells[("Data", "E22")].value) == exp["total"]["value"]  # type: ignore[arg-type]
    d = R.read_details(T0 / "plain_table.xlsx")
    assert d.sheets[0].frozen_pane is not None


def test_table_object_with_calculated_columns_and_totals_row() -> None:
    exp = BOOKS["table_object.xlsx"]["expected"]
    st = R.read_structure(T0 / "table_object.xlsx")
    (t,) = st.table_objects
    assert t.name == exp["table"]["name"] and t.sheet == "Orders"
    assert t.ref == exp["table"]["ref"]
    assert (t.totals_row_count > 0) is exp["table"]["totals_row"]
    assert t.header_row_count == 1
    assert dict(t.calculated_columns) == exp["table"]["calculated_columns"]
    assert t.columns == ("Order", "Customer", "Qty", "Price", "Amount", "VAT")
    assert t.part == "xl/tables/table1.xml"
    cells = _cells("table_object.xlsx")
    # structured references are copied, not shifted, when a shared formula is expanded
    assert cells[("Orders", "E5")].formula == exp["table"]["calculated_columns"]["Amount"]
    assert float(cells[("Orders", "H2")].value) == exp["grand_total"]["value"]  # type: ignore[arg-type]


def test_rtl_sheet_and_quoted_persian_reference() -> None:
    exp = BOOKS["rtl_sheet.xlsx"]["expected"]
    st = R.read_structure(T0 / "rtl_sheet.xlsx")
    assert [s.name for s in st.sheets if s.rtl] == exp["rtl_sheets"]
    assert [s.name for s in st.sheets if not s.rtl] == exp["ltr_sheets"]
    sheet, ref = _split(exp["cross_sheet"]["cell"])
    c = _cells("rtl_sheet.xlsx")[(sheet, ref)]
    assert c.formula == exp["cross_sheet"]["formula"]
    assert c.formula_r1c1 == "='گزارش'!R[4]C[4]"
    info = R.inspect(T0 / "rtl_sheet.xlsx", "گزارش", "A1:E6", _file())
    assert info.rtl is True and len(info.cells) == 27


def test_persian_and_arabic_text_code_points_are_untouched() -> None:
    exp = BOOKS["persian_arabic_text.xlsx"]["expected"]
    cells = _cells("persian_arabic_text.xlsx")
    for cell, points in exp["code_points"].items():
        text = cells[_split(cell)].value
        assert isinstance(text, str)
        for p in points:
            assert chr(int(p[2:], 16)) in text
    a, b = (cells[_split(x)].value for x in exp["lookalike_pairs"][0])
    assert a != b


def test_digits_as_text_stay_text() -> None:
    cells = _cells("digits_as_text.xlsx")
    for case in BOOKS["digits_as_text.xlsx"]["expected"]["cases"]:
        c = cells[_split(case["cell"])]
        assert c.type == "s" and c.value == case["raw"], case["case"]


def test_merged_cells() -> None:
    exp = BOOKS["merged_cells.xlsx"]["expected"]
    d = R.read_details(T0 / "merged_cells.xlsx")
    assert sorted(d.sheets[0].merges) == sorted(exp["merges"])
    cells = {(c.sheet, c.ref): c for c in R.read_cells(T0 / "merged_cells.xlsx", include_empty=True)}
    assert cells[("Report", "A1")].merged_in == "A1:E1"
    for cell in exp["non_anchor_cells_examples"]:
        sheet, ref = _split(cell)
        rec = cells.get((sheet, ref))
        assert rec is None or rec.merged_in is not None
    assert cells[("Report", "E4")].merged_in == "E4:E5"


def test_conditional_formats_main_and_x14() -> None:
    exp = BOOKS["conditional_formatting.xlsx"]["expected"]
    st = R.read_structure(T0 / "conditional_formatting.xlsx")
    main = [c for c in st.conditional_formats if not c.extended]
    ext = [c for c in st.conditional_formats if c.extended]
    assert len(main) == exp["main_rules"] and len(ext) == exp["x14_rules"]
    assert {c.type for c in main} == {"cellIs", "expression", "colorScale", "dataBar"}
    only = exp["x14_only"]
    assert any(c.type == only["type"] and c.sqref == only["sqref"] for c in ext)


def test_data_validations() -> None:
    exp = BOOKS["data_validation.xlsx"]["expected"]["validations"]
    st = R.read_structure(T0 / "data_validation.xlsx")
    got = [(v.sqref, v.type, v.formula1, v.formula2) for v in st.data_validations]
    assert got == [(v["sqref"], v["type"], v["formula1"], v["formula2"]) for v in exp]
    assert all(v.sheet == "Entry" for v in st.data_validations)


def test_defined_names_with_scopes() -> None:
    st = R.read_structure(T0 / "defined_names.xlsx")
    by = {(n.name, n.scope_sheet): n for n in st.defined_names}
    assert by[("LocalNote", "Calc")].refers_to == "=Calc!$A$1"
    assert by[("HiddenFactor", None)].hidden is True
    assert by[("_xlnm.Print_Area", "Data")].refers_to == "=Data!$A$1:$B$11"
    assert by[("SalesTotal", None)].refers_to == "=SUM(Data!$B$2:$B$11)"


def test_chart_image_pivot_counts() -> None:
    assert R.read_details(T0 / "chart.xlsx").sheets[0].charts == 1
    assert R.read_details(T0 / "image.xlsx").sheets[0].images == 1
    d = R.read_details(T0 / "pivot.xlsx")
    assert [s.pivots for s in d.sheets] == [0, 1] and d.pivot_caches == 1


def test_comments_presence() -> None:
    exp = BOOKS["comments.xlsx"]["expected"]["comments"]
    cells = _cells("comments.xlsx")
    flagged = {(c.sheet, c.ref) for c in cells.values() if c.has_comment}
    assert flagged == {_split(e["cell"]) for e in exp}
    assert sorted(R.read_details(T0 / "comments.xlsx").sheets[0].comments) == sorted(
        _split(e["cell"])[1] for e in exp
    )


def test_macro_presence() -> None:
    d = R.read_details(T0 / "macro.xlsm")
    assert d.structure.has_macros is True
    assert d.vba_part == BOOKS["macro.xlsm"]["expected"]["vba"]["part"]
    assert R.read_structure(T0 / "plain_table.xlsx").has_macros is False


def test_rich_text_shared_strings_read_as_plain_text() -> None:
    exp = BOOKS["rich_text.xlsx"]["expected"]
    cells = _cells("rich_text.xlsx")
    a, b = exp["plain_equal"][0]
    assert cells[_split(a)].value == cells[_split(b)].value == "Status: OVERDUE"
    assert cells[("Rich", "A2")].value == "مبلغ ۱۲٬۰۰۰ ریال"


def test_inline_strings_keep_whitespace() -> None:
    cells = _cells("inline_strings.xlsx")
    assert cells[("Inline", "A4")].value == "rich inline"
    assert cells[("Inline", "A5")].value == "  leading and trailing spaces  "
    assert cells[("Inline", "B2")].value == "تامین‌کننده نمونه (ساختگی)"


def test_dates_serials_and_text() -> None:
    cells = _cells("dates.xlsx")
    for case in BOOKS["dates.xlsx"]["expected"]["dates"]:
        c = cells[_split(case["cell"])]
        if case["storage"] == "serial":
            assert c.type == "d", case
            assert c.value.date().isoformat() == case["iso"]  # type: ignore[union-attr]
            assert c.serial == Decimal(str(case["stored"]))
        else:
            assert c.type == "s" and c.value == case["stored"]
    with_time = cells[("Dates", "B5")]
    assert with_time.value == dt.datetime(2025, 6, 26, 12, 0)
    assert R.to_cell_value(with_time).model_dump(mode="json") == {
        "type": "date",
        "value": "2025-06-26T12:00:00",
        "serial": "45834.5",
    }
    # serial 60 is the 1900 leap-year bug (1900-02-29 does not exist): kept as a number
    bug = cells[("Dates", "G2")]
    assert bug.type == "n" and bug.value == Decimal(60) and bug.number_format == "yyyy-mm-dd"


def test_error_values() -> None:
    exp = BOOKS["errors.xlsx"]["expected"]["errors"]
    cells = _cells("errors.xlsx")
    for cell, v in exp.items():
        assert _same(v, cells[_split(cell)]), cell


def test_xml_bomb_is_rejected_by_every_entry_point() -> None:
    bomb = T0 / "xml_bomb.xlsx"
    exp = BOOKS["xml_bomb.xlsx"]["expected"]
    calls = [
        lambda: list(R.read_cells(bomb)),
        lambda: R.read_structure(bomb),
        lambda: fingerprint(bomb),
        lambda: content_fingerprint(bomb),
        lambda: R.inspect(bomb, "Bomb", "A1", _file()),
        lambda: R.as_cell_source(bomb),
        lambda: R.calamine_values(bomb, "Bomb"),
    ]
    for call in calls:
        with pytest.raises(R.UnsafeWorkbook) as ei:
            call()
        assert ei.value.reason.params["part"] == exp["part"]
        assert ei.value.reason.params["cause"] == "xml_dtd"


# ---------------------------------------------------------------- protocol surface


def _file() -> FileVersionRef:
    return FileVersionRef(file_id="fil_fixture", version_id="fv_fixture", sha256="0" * 64)


def test_reader_and_cell_source_satisfy_the_protocols() -> None:
    rd = R.XlsxReader()
    assert isinstance(rd, WorkbookReader)
    src = rd.as_cell_source(T0 / "plain_table.xlsx", _file())
    assert isinstance(src, CellSource)
    assert src.sheet_names() == ["Data"]
    assert src.file == _file()
    assert src.cell("Data", "$E$3").formula == "=C3*D3"  # type: ignore[union-attr]
    assert src.cell("Data", "Z99") is None
    window = list(src.cells("Data", "B2:C4"))
    assert [c.ref for c in window] == ["B2", "C2", "B3", "C3", "B4", "C4"]
    # a window below a shared-formula master still expands the formula
    assert [c.formula for c in src.cells("Data", "E20:E21")] == ["=C20*D20", "=C21*D21"]
    with pytest.raises(R.SheetNotFound):
        list(src.cells("Nope"))


def test_inspect_returns_contract_cells_and_truncates() -> None:
    res = R.inspect(T0 / "plain_table.xlsx", "Data", "A1:E3", _file(), max_cells=7)
    assert res.truncated is True and len(res.cells) == 7
    assert res.cells[0].value.model_dump(mode="json") == {"type": "text", "value": "Code"}
    full = R.inspect(T0 / "plain_table.xlsx", "Data", "$E$2:$E$3", _file())
    assert full.range == "E2:E3" and not full.truncated
    assert full.cells[0].formula == "=C2*D2"
    assert full.cells[0].value.model_dump(mode="json") == {"type": "number", "value": "1250.2"}


def test_module_cannot_save_a_workbook() -> None:
    for mod in ("reader.py", "fingerprint.py"):
        src = (Path(R.__file__).parent / mod).read_text(encoding="utf-8")
        assert '"w"' not in src and "'w'" not in src and '"a"' not in src
        assert ".save(" not in src and ".write(" not in src and "writestr" not in src
    assert not any("save" in n.lower() or "write" in n.lower() for n in dir(R) if not n.startswith("_"))
