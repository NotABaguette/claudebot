"""X1 on hand-written packages: formula shifting, R1C1, and structures the fixtures do not cover."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest
from xlsx_build import REL, build, sheet_xml

from desk.types import ExcelError
from desk.xlsx import reader as R

# ---------------------------------------------------------------- formula text


@pytest.mark.parametrize(
    ("formula", "drow", "dcol", "expected"),
    [
        ("=C2*D2", 3, 0, "=C5*D5"),
        ("=$C2*D$2", 3, 1, "=$C5*E$2"),
        ("=SUM($A$1:A2)", 5, 0, "=SUM($A$1:A7)"),
        ("=SUM(A:A)+SUM($B:$B)+SUM(3:3)", 2, 1, "=SUM(B:B)+SUM($B:$B)+SUM(5:5)"),
        ("='گزارش'!E6+'It''s'!A1", 1, 0, "='گزارش'!E7+'It''s'!A2"),
        (
            "=INDEX([1]PO!$C$2:$C$309,MATCH(B2,[1]PO!$A$2:$A$309,0))",
            4,
            0,
            "=INDEX([1]PO!$C$2:$C$309,MATCH(B6,[1]PO!$A$2:$A$309,0))",
        ),
        ("=[1]PO!A2*'[1]Ship Plan'!B2", 2, 0, "=[1]PO!A4*'[1]Ship Plan'!B4"),
        ("=SUM(Sheet1:Sheet3!B2)", 1, 1, "=SUM(Sheet1:Sheet3!C3)"),
        ('=IF(A2="B2",B2,"C3")', 1, 0, '=IF(A3="B2",B3,"C3")'),
        ("=tblOrders[[#This Row],[Qty]]*B2", 1, 0, "=tblOrders[[#This Row],[Qty]]*B3"),
        ("=TaxRate*A2+LET(x,A2,x*2)", 1, 0, "=TaxRate*A3+LET(x,A3,x*2)"),
        (
            "=_xlfn.XLOOKUP(E2,FX!$A$2:$A$7,FX!$B$2:$B$7)",
            7,
            0,
            "=_xlfn.XLOOKUP(E9,FX!$A$2:$A$7,FX!$B$2:$B$7)",
        ),
        ("=A1", -1, 0, "=#REF!"),
        ("=XFD1", 0, 1, "=#REF!"),
        ("=Data!A1+1", 0, -1, "=Data!#REF!+1"),
        ("=SUM({1,2;3,4})+A1", 1, 0, "=SUM({1,2;3,4})+A2"),
    ],
)
def test_shift_formula(formula: str, drow: int, dcol: int, expected: str) -> None:
    assert R.shift_formula(formula, drow, dcol) == expected


@pytest.mark.parametrize(
    ("formula", "cell", "expected"),
    [
        ("=C2*D2", "E2", "=RC[-2]*RC[-1]"),
        ("=SUM($A$1:A2)", "B3", "=SUM(R1C1:R[-1]C[-1])"),
        ("=SUMIFS(Invoices!$J:$J,Invoices!$C:$C,$A5)", "D5", "=SUMIFS(Invoices!C10,Invoices!C3,RC1)"),
        ("=SUM(B:C)+SUM(2:2)+SUM($4:$4)", "A2", "=SUM(C[1]:C[2])+SUM(R)+SUM(R4)"),
        ("=[1]Summary!$C$35", "B2", "=[1]Summary!R35C3"),
        ("='گزارش'!E6", "A2", "='گزارش'!R[4]C[4]"),
        (
            '=INDIRECT("FX!B"&MATCH(B3,FX!$A$1:$A$10,0))',
            "C3",
            '=INDIRECT("FX!B"&MATCH(RC[-1],FX!R1C1:R10C1,0))',
        ),
    ],
)
def test_to_r1c1(formula: str, cell: str, expected: str) -> None:
    assert R.to_r1c1(formula, cell) == expected


def test_template_keeps_text_exactly_when_not_shifted() -> None:
    text = 'SUM( A1 , \'x y\'!B2 )&"a""b"'
    assert R.FormulaTemplate(text).shifted(0, 0) == text
    assert R.FormulaTemplate(text).shifted(1, 0) == 'SUM( A2 , \'x y\'!B3 )&"a""b"'


# ---------------------------------------------------------------- packages


def _rows(*rows: str) -> str:
    return "".join(rows)


def test_shared_formula_with_external_workbook_reference_is_expanded(tmp_path: Path) -> None:
    """LibreOffice reads these as #REF!; the reader must give the right formula per cell."""
    rows = _rows(
        '<row r="1"><c r="A1" t="inlineStr"><is><t>PO</t></is></c></row>',
        '<row r="2"><c r="B2" t="inlineStr"><is><t>PO-1</t></is></c>'
        '<c r="C2" t="str"><f t="shared" ref="C2:C5" si="0">'
        "INDEX([1]PO!$C$2:$C$309,MATCH(B2,[1]PO!$A$2:$A$309,0))</f><v>SUP-001</v></c>"
        '<c r="D2"><f t="shared" ref="D2:D5" si="1">[1]PO_Lines!J2*[1]FX!$B$3</f><v>10</v></c></row>',
        *(
            f'<row r="{r}"><c r="B{r}" t="inlineStr"><is><t>PO-{r}</t></is></c>'
            f'<c r="C{r}" t="str"><f t="shared" si="0"/><v>SUP-00{r}</v></c>'
            f'<c r="D{r}"><f t="shared" si="1"/><v>{r}</v></c></row>'
            for r in range(3, 6)
        ),
    )
    ext = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<externalLink xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<externalBook r:id="rId1"><sheetNames><sheetName val="PO"/><sheetName val="PO_Lines"/>'
        '<sheetName val="FX"/></sheetNames><sheetDataSet><sheetData sheetId="0"><row r="2">'
        '<cell r="C2" t="str"><v>SUP-001</v></cell><cell r="A2" t="str"><v>PO-1</v></cell></row></sheetData>'
        '<sheetData sheetId="2"><row r="3"><cell r="B3"><v>3.6725</v></cell></row></sheetData>'
        "</sheetDataSet></externalBook></externalLink>"
    )
    path = build(
        tmp_path / "ext.xlsx",
        [("Freight", sheet_xml(rows))],
        workbook_extra='<externalReferences><externalReference r:id="rIdX"/></externalReferences>',
        workbook_rels_extra=(
            f'<Relationship Id="rIdX" Type="{REL}/externalLink" Target="externalLinks/externalLink1.xml"/>'
        ),
        extra_parts={
            "xl/externalLinks/externalLink1.xml": ext,
            "xl/externalLinks/_rels/externalLink1.xml.rels": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                f'<Relationship Id="rId1" Type="{REL}/externalLinkPath" Target="../Purchases%20Q1.xlsx" '
                'TargetMode="External"/></Relationships>'
            ),
        },
    )
    got = {c.ref: c for c in R.read_cells(path)}
    for r in range(2, 6):
        assert got[f"C{r}"].formula == f"=INDEX([1]PO!$C$2:$C$309,MATCH(B{r},[1]PO!$A$2:$A$309,0))"
        assert got[f"C{r}"].formula_r1c1 == "=INDEX([1]PO!R2C3:R309C3,MATCH(RC[-1],[1]PO!R2C1:R309C1,0))"
        assert got[f"D{r}"].formula == f"=[1]PO_Lines!J{r}*[1]FX!$B$3"
        assert got[f"C{r}"].formula_kind == "shared"
    assert got["C3"].value == "SUP-003"
    st = R.read_structure(path)
    assert [(x.index, x.target, x.file_id, x.resolved) for x in st.external_links] == [
        (1, "../Purchases%20Q1.xlsx", None, False)
    ]
    cache = list(R.read_external_cache(path))
    assert [(c.sheet, c.ref, c.value) for c in cache] == [
        ("PO", "C2", "SUP-001"),
        ("PO", "A2", "PO-1"),
        ("FX", "B3", Decimal("3.6725")),
    ]


def test_array_dynamic_and_data_table_formulas(tmp_path: Path) -> None:
    rows = _rows(
        '<row r="1"><c r="A1"><v>1</v></c><c r="B1"><f t="array" ref="B1:B3">A1:A3*2</f><v>2</v></c>'
        '<c r="C1" cm="1"><f t="array" ref="C1">SUM(A1:A3*A1:A3)</f><v>14</v></c></row>',
        '<row r="2"><c r="A2"><v>2</v></c><c r="B2"><v>4</v></c></row>',
        '<row r="3"><c r="A3"><v>3</v></c><c r="B3"><v>6</v></c></row>',
        '<row r="4"><c r="D4"><f t="dataTable" ref="D4:D5" dt2D="0" dtr="0" r1="A1"/><v>7</v></c></row>',
    )
    path = build(tmp_path / "arr.xlsx", [("S", sheet_xml(rows))])
    got = {c.ref: c for c in R.read_cells(path)}
    assert got["B1"].formula == "=A1:A3*2" and got["B1"].formula_kind == "array"
    assert got["B1"].array_ref == "B1:B3" and got["B1"].formula_r1c1 == "=RC[-1]:R[2]C[-1]*2"
    assert got["B2"].formula is None and got["B2"].array_ref == "B1:B3" and got["B2"].value == Decimal(4)
    assert got["B3"].array_ref == "B1:B3"
    assert got["A2"].array_ref is None
    assert got["C1"].array_ref == "C1" and got["C1"].formula == "=SUM(A1:A3*A1:A3)"
    assert got["D4"].formula_kind == "data_table" and got["D4"].formula == "=TABLE(A1)"
    d = R.read_details(path)
    assert d.sheets[0].array_formulas == 2 and d.sheets[0].formulas == 3


def test_value_types_escapes_and_missing_references(tmp_path: Path) -> None:
    rows = _rows(
        # cells and rows without r attributes are positioned by order
        '<row><c t="b"><v>1</v></c><c t="e"><v>#N/A</v></c><c t="d"><v>2025-03-21T10:30:00</v></c></row>',
        '<row><c t="inlineStr"><is><t>a_x000D_b</t></is></c><c s="1"><v>45737</v></c><c s="3"><v>0.5</v></c>'
        '<c t="s"><v>0</v></c><c s="2"/></row>',
        '<row r="5"><c r="A5" t="str"><f>"x"&amp;"y"</f><v>xy</v></c><c r="B5"><f>NOW()</f></c>'
        '<c r="C5" t="e"><v>#SPILL!</v></c><c r="D5" t="e"><v>#WEIRD!</v></c><c r="E5"><v>1E-3</v></c></row>',
    )
    path = build(tmp_path / "types.xlsx", [("T", sheet_xml(rows))], strings=["shared_x005F_x"])
    got = {c.ref: c for c in R.read_cells(path)}
    assert got["A1"].type == "b" and got["A1"].value is True
    assert got["B1"].type == "e" and got["B1"].value is ExcelError.na
    assert got["C1"].type == "d" and got["C1"].value == dt.datetime(2025, 3, 21, 10, 30)
    assert got["A2"].value == "a\rb"
    assert got["B2"].type == "d" and got["B2"].value == dt.datetime(2025, 3, 21) and got["B2"].serial == 45737
    assert got["C2"].type == "d" and got["C2"].value == dt.datetime(1899, 12, 30, 12, 0)
    assert got["D2"].value == "shared_x"
    assert "E2" not in got  # style only
    styled = {c.ref: c for c in R.read_cells(path, include_empty=True)}
    assert styled["E2"].type == "empty" and styled["E2"].style_hash != styled["A2"].style_hash
    assert got["A5"].type == "s" and got["A5"].value == "xy" and got["A5"].formula == '="x"&"y"'
    assert got["B5"].type == "empty" and got["B5"].value is None and got["B5"].formula == "=NOW()"
    assert got["C5"].value is ExcelError.spill and got["D5"].value is ExcelError.unknown
    assert got["E5"].value == Decimal("0.001")
    assert [c.ref for c in R.read_cells(path)][:3] == ["A1", "B1", "C1"]


def test_1904_date_system(tmp_path: Path) -> None:
    path = build(
        tmp_path / "d1904.xlsx",
        [("T", sheet_xml('<row r="1"><c r="A1" s="1"><v>0</v></c><c r="B1" s="1"><v>44275</v></c></row>'))],
        workbook_pr='<workbookPr date1904="1"/>',
    )
    got = {c.ref: c for c in R.read_cells(path)}
    assert got["A1"].value == dt.datetime(1904, 1, 1)
    assert got["B1"].value == dt.datetime(2025, 3, 21)
    assert R.read_details(path).date1904 is True


def test_sheet_states_protection_hyperlinks_x14_validation(tmp_path: Path) -> None:
    main = sheet_xml(
        '<row r="1"><c r="A1" t="inlineStr"><is><t>link</t></is></c><c r="B1"><v>1</v></c></row>',
        before='<sheetViews><sheetView workbookViewId="0" rightToLeft="1"><pane xSplit="1" ySplit="1" '
        'topLeftCell="B2" state="frozen"/></sheetView></sheetViews>',
        after='<sheetProtection sheet="1" objects="1"/>'
        '<hyperlinks><hyperlink ref="A1:A2" r:id="rIdH"/></hyperlinks>'
        '<extLst><ext uri="{CCE6A557-97BC-4b89-ADB6-D9C93CAAB3DF}" '
        'xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main">'
        '<x14:dataValidations count="1" xmlns:xm="http://schemas.microsoft.com/office/excel/2006/main">'
        '<x14:dataValidation type="list" allowBlank="1">'
        "<x14:formula1><xm:f>Lists!$A$1:$A$3</xm:f></x14:formula1>"
        "<xm:sqref>B1:B9</xm:sqref></x14:dataValidation></x14:dataValidations></ext></extLst>",
        dimension="A1:B1",
    )
    path = build(
        tmp_path / "states.xlsx",
        [("Main", main), ("Hidden", sheet_xml("")), ("Secret", sheet_xml(""))],
        sheet_attrs={2: ' state="hidden"', 3: ' state="veryHidden"'},
        workbook_extra='<definedNames><definedName name="Local" localSheetId="2">Secret!$A$1</definedName>'
        "</definedNames>",
        workbook_pr='<workbookPr/><workbookProtection lockStructure="1"/>',
        sheet_rels={
            1: f'<Relationship Id="rIdH" Type="{REL}/hyperlink" Target="https://example.invalid/" '
            'TargetMode="External"/>'
        },
    )
    d = R.read_details(path)
    st = d.structure
    assert [(s.name, s.state, s.rtl, s.protected) for s in st.sheets] == [
        ("Main", "visible", True, True),
        ("Hidden", "hidden", False, False),
        ("Secret", "very_hidden", False, False),
    ]
    assert st.protection.workbook_structure is True and st.protection.sheets["Main"] is True
    assert d.sheets[0].frozen_pane == "B2" and d.sheets[0].hyperlinks == ("A1:A2",)
    assert st.defined_names[0].scope_sheet == "Secret"
    (dv,) = st.data_validations
    assert (dv.sqref, dv.type, dv.formula1) == ("B1:B9", "list", "Lists!$A$1:$A$3")
    got = {c.ref: c for c in R.read_cells(path)}
    assert got["A1"].has_link is True and got["B1"].has_link is False
    assert R.sheet_names(path) == ["Main", "Hidden", "Secret"]


def test_unknown_sheet_is_a_typed_error(tmp_path: Path) -> None:
    path = build(tmp_path / "one.xlsx", [("Only", sheet_xml('<row r="1"><c r="A1"><v>1</v></c></row>'))])
    with pytest.raises(R.SheetNotFound) as ei:
        list(R.read_cells(path, ["Missing"]))
    assert ei.value.reason.code == "missing_sheet"
