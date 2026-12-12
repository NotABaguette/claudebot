"""X2 surgical patcher: byte-identity of untouched parts, cell-level diff, appends, values, determinism."""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import random
import re
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from openpyxl.utils import get_column_letter
from x2_util import (
    FID,
    PURCHASES,
    STRUCTURE,
    T0,
    T1,
    A,
    W,
    boolean,
    cells_of,
    changed_members,
    date,
    empty,
    err,
    expected_py,
    make_xlsx,
    num,
    same_value,
    sheet,
    sheet_parts,
    txt,
)

from desk.interfaces import Patcher, PatchRefused
from desk.xlsx.patcher import SurgicalPatcher, apply_cell_ops, inject_cached_values

PERSIAN = "مقدار تازه ۱۲۳٫۵ تامین‌کننده"
ARABIC = "قيمة جديدة ١٢٣"


def blocked_cells(ws: Any) -> set[tuple[int, int]]:
    """Cells a generic test must not pick: merge interiors, table headers/totals, pivots, array ranges."""
    out: set[tuple[int, int]] = set()
    for rng in ws.merged_cells.ranges:
        for r in range(rng.min_row, rng.max_row + 1):
            for c in range(rng.min_col, rng.max_col + 1):
                out.add((c, r))
    for t in ws.tables.values():
        c1, r1, c2, r2 = openpyxl.utils.cell.range_boundaries(t.ref)
        for c in range(c1, c2 + 1):
            for r in range(r1, r1 + (t.headerRowCount or 0)):
                out.add((c, r))
            for r in range(r2 - (t.totalsRowCount or 0) + 1, r2 + 1):
                out.add((c, r))
    for p in getattr(ws, "_pivots", []):
        c1, r1, c2, r2 = openpyxl.utils.cell.range_boundaries(p.location.ref)
        for c in range(c1, c2 + 1):
            for r in range(r1, r2 + 1):
                out.add((c, r))
    return out


def is_formula(v: Any) -> bool:
    return (isinstance(v, str) and v.startswith("=")) or type(v).__name__ in (
        "ArrayFormula",
        "DataTableFormula",
    )


def pick_ops(path: Path) -> list[Any]:
    """A few writes per worksheet: an existing value cell, an empty cell in a used row, a new row."""
    wb = openpyxl.load_workbook(path)
    ops = []
    i = 0
    for ws in wb.worksheets:
        blocked = blocked_cells(ws)
        existing = None
        for row in ws.iter_rows():
            for c in row:
                if c.value is not None and not is_formula(c.value) and (c.column, c.row) not in blocked:
                    existing = c
                    if c.row > 1:
                        break
            if existing is not None and existing.row > 1:
                break
        table_cols = set()
        for t in ws.tables.values():
            c1, _r1, c2, _r2 = openpyxl.utils.cell.range_boundaries(t.ref)
            table_cols.update(range(c1, c2 + 1))
        if existing is not None:
            ops.append(W(ws.title, existing.coordinate, txt(PERSIAN if i % 2 == 0 else ARABIC), i))
            i += 1
        far_col = ws.max_column + 2
        if (far_col, ws.min_row) not in blocked:
            ops.append(W(ws.title, f"{get_column_letter(far_col)}{ws.min_row}", num("1234.5"), i))
            i += 1
        ops.append(W(ws.title, f"A{ws.max_row + 3}", boolean(True), i))
        i += 1
    return ops


def check_patch(src: Path, dst: Path, ops: list[Any], report: Any) -> None:
    parts = sheet_parts(src)
    touched_sheets = {op.sheet for op in ops}
    allowed = {parts[s] for s in touched_sheets} | {"xl/workbook.xml", "xl/sharedStrings.xml"}
    allowed |= {n for n in zipfile.ZipFile(src).namelist() if n.startswith("xl/tables/")}
    changed = changed_members(src, dst)
    assert changed <= allowed, changed - allowed
    assert set(report.parts_changed) == changed
    assert report.output_sha256 == hashlib.sha256(dst.read_bytes()).hexdigest()
    assert "xl/workbook.xml" in changed
    wb = zipfile.ZipFile(dst).read("xl/workbook.xml").decode()
    assert re.search(r'<calcPr[^>]*fullCalcOnLoad="1"', wb)
    # cell-level diff of every touched sheet
    for name in touched_sheets:
        before, after = cells_of(src, name), cells_of(dst, name)
        targets = {}
        for op in ops:
            if op.sheet == name and op.kind == "write_cell":
                targets[op.cell] = op.value.model_dump(mode="json")
        for ref, b in before.items():
            if ref not in targets:
                assert after.get(ref) == b, (name, ref, b, after.get(ref))
        for ref in set(after) - set(before) - set(targets):
            raise AssertionError(f"unexpected new cell {name}!{ref}: {after[ref]}")
        for ref, value in targets.items():
            got = after.get(ref, (None,))[0]
            assert same_value(got, expected_py(value)), (name, ref, got, value)
            if ref in before:
                assert after.get(ref, (None, None, 0))[2] == before[ref][2], f"style of {ref} changed"


@pytest.mark.parametrize(
    "path", T0 + T1, ids=lambda p: p.name if p.parent.name != "history" else "history/" + p.name
)
def test_few_cells_leave_everything_else_identical(path: Path, tmp_path: Path) -> None:
    ops = pick_ops(path)
    assert ops
    dst = tmp_path / ("out" + path.suffix)
    report = apply_cell_ops(path, ops, dst)
    check_patch(path, dst, ops, report)
    assert report.cells_written == len(ops)


def test_patcher_implements_protocol() -> None:
    assert isinstance(SurgicalPatcher(), Patcher)


def test_rtl_flag_and_macro_part_untouched(tmp_path: Path) -> None:
    for name, sheet_name in (("rtl_sheet.xlsx", None), ("macro.xlsm", None)):
        src = STRUCTURE / name
        wb = openpyxl.load_workbook(src)
        ops = [
            W(ws.title, "Z9", txt("x"), i)
            for i, ws in enumerate(wb.worksheets)
            if sheet_name in (None, ws.title)
        ]
        dst = tmp_path / name
        apply_cell_ops(src, ops, dst)
        a, b = openpyxl.load_workbook(src), openpyxl.load_workbook(dst)
        for ws in a.worksheets:
            assert bool(ws.sheet_view.rightToLeft) == bool(b[ws.title].sheet_view.rightToLeft)
        if name == "macro.xlsm":
            assert "xl/vbaProject.bin" not in changed_members(src, dst)
            assert zipfile.ZipFile(src).read("xl/vbaProject.bin") == zipfile.ZipFile(dst).read(
                "xl/vbaProject.bin"
            )
        else:
            raw = zipfile.ZipFile(dst).read(sheet_parts(dst)[a.worksheets[0].title]).decode()
            assert 'rightToLeft="1"' in raw


# --- appends ----------------------------------------------------------------

S01_ROW = {
    "A1212": txt("PO-2025-0306"),
    "B1212": num("2"),
    "C1212": txt("ITM-0042"),
    "D1212": txt("SUP-015"),
    "E1212": num("10"),
    "F1212": num("125"),
    "G1212": txt("USD"),
}


def s01_op(row: int = 1212, style_from: int = 1211, offset: int = 0, qty: str = "10") -> Any:
    cells = {k.replace("1212", str(row)): v for k, v in S01_ROW.items()}
    cells[f"E{row}"] = num(qty)
    return A(
        "PO_Lines",
        row,
        style_from,
        cells,
        [f"H{row}", f"I{row}", f"J{row}"],
        table_object="tblLines",
        offset=offset,
    )


def test_append_po_lines_row_inherits_formulas_and_grows_table(tmp_path: Path) -> None:
    src = PURCHASES / "Purchases.xlsx"
    dst = tmp_path / "Purchases.xlsx"
    report = apply_cell_ops(src, [s01_op()], dst)
    assert report.rows_appended == 1
    assert report.tables_extended == ["tblLines"]
    assert set(report.parts_changed) == {
        "xl/workbook.xml",
        "xl/worksheets/sheet6.xml",
        "xl/tables/table1.xml",
    }  # all strings already exist in the shared strings table: reused, part untouched
    changed = changed_members(src, dst)
    assert changed == set(report.parts_changed)
    z = zipfile.ZipFile(dst)
    table = z.read("xl/tables/table1.xml").decode()
    assert 'ref="A1:J1212"' in table and '<autoFilter ref="A1:J1212"/>' in table
    sheet6 = z.read("xl/worksheets/sheet6.xml").decode()
    assert '<dimension ref="A1:J1212"/>' in sheet6
    row = re.search(r'<row r="1212".*?</row>', sheet6).group(0)
    assert 't="shared"' not in row and "<v>" not in row.split('<c r="H1212"')[1]
    assert '<c r="H1212" s="3"><f>E1212*F1212</f></c>' in row
    assert '<c r="J1212" s="3"><f>H1212*I1212</f></c>' in row
    assert "tblLines[[#This Row],[Currency]]" in row
    assert '<c r="F1212" s="3"><v>125</v></c>' in row
    wb = openpyxl.load_workbook(dst)
    ws = wb["PO_Lines"]
    assert ws["A1212"].value == "PO-2025-0306"
    assert ws["H1212"].value == "=E1212*F1212"
    assert ws.tables["tblLines"].ref == "A1:J1212"
    assert ws["F1212"].number_format == ws["F1211"].number_format


def test_two_appended_rows_and_a_write_in_one_patch(tmp_path: Path) -> None:
    src = PURCHASES / "Purchases.xlsx"
    dst = tmp_path / "Purchases.xlsx"
    ops = [
        s01_op(),
        s01_op(1213, 1212, offset=1, qty="7"),
        W("FX", "B3", num("3.673"), 2),
    ]
    report = apply_cell_ops(src, ops, dst)
    assert report.rows_appended == 2
    z = zipfile.ZipFile(dst)
    assert 'ref="A1:J1213"' in z.read("xl/tables/table1.xml").decode()
    sheet6 = z.read("xl/worksheets/sheet6.xml").decode()
    assert '<c r="H1213" s="3"><f>E1213*F1213</f></c>' in sheet6
    ws = openpyxl.load_workbook(dst)["PO_Lines"]
    assert ws["E1213"].value == 7


def test_append_tblpo_with_structured_reference_columns(tmp_path: Path) -> None:
    src = PURCHASES / "Purchases.xlsx"
    dst = tmp_path / "Purchases.xlsx"
    op = A(
        "PO",
        310,
        309,
        {
            "A310": txt("PO-2025-9999"),
            "B310": date("2025-12-01"),
            "C310": txt("SUP-001"),
            "D310": txt("Draft"),
            "E310": txt("Buyer X"),
            "F310": txt("FOB"),
        },
        ["G310", "H310"],
        table_object="tblPO",
    )
    apply_cell_ops(src, [op], dst)
    ws = openpyxl.load_workbook(dst)["PO"]
    assert ws["G310"].value == "=COUNTIFS(tblLines[PO_No],tblPO[[#This Row],[PO_No]])"
    assert ws["B310"].value == dt.datetime(2025, 12, 1)
    assert ws.tables["tblPO"].ref == "A1:H310"
    raw = zipfile.ZipFile(dst).read("xl/worksheets/sheet5.xml").decode()
    assert '<c r="B310" s="2"><v>45992</v></c>' in raw


def test_append_to_plain_ledger_fills_running_balance(tmp_path: Path) -> None:
    src = PURCHASES / "Purchases.xlsx"
    dst = tmp_path / "Purchases.xlsx"
    op = A(
        "Payments",
        587,
        586,
        {
            "A587": txt("PAY-NEW"),
            "B587": date("2025-12-20"),
            "C587": txt("SUP-030"),
            "D587": txt("PAY"),
            "E587": txt("SI-25-0001"),
            "G587": num("100"),
        },
        ["F587", "H587"],
    )
    report = apply_cell_ops(src, [op], dst)
    assert report.tables_extended == []
    raw = zipfile.ZipFile(dst).read("xl/worksheets/sheet9.xml").decode()
    assert "<f>IF(D587=&quot;INV&quot;" in raw or '<f>IF(D587="INV",INDEX(Invoices!$J:$J,MATCH(E587' in raw
    assert "<f>IF(C587=C586,H586,0)+F587-G587</f>" in raw
    assert '<dimension ref="A1:H587"/>' in raw


def test_append_in_persian_and_arabic_workbooks(tmp_path: Path) -> None:
    for name in ("خرید.xlsx", "مشتريات.xlsx"):
        src = PURCHASES / name
        wb = openpyxl.load_workbook(src)
        lines = next(ws for ws in wb.worksheets if "tblLines" in ws.tables)
        end = openpyxl.utils.cell.range_boundaries(lines.tables["tblLines"].ref)[3]
        cells = {
            f"{c}{end + 1}": v
            for c, v in zip(
                "ABCDEFG",
                [txt("PO-۲۰۲۵"), num("1"), txt("کالا ي ی"), txt("SUP-001"), num("3"), num("2.5"), txt("AED")],
                strict=True,
            )
        }
        op = A(lines.title, end + 1, end, cells, [f"{c}{end + 1}" for c in "HIJ"], table_object="tblLines")
        dst = tmp_path / name
        apply_cell_ops(src, [op], dst)
        ws = openpyxl.load_workbook(dst)[lines.title]
        assert ws[f"C{end + 1}"].value == "کالا ي ی"
        assert ws[f"H{end + 1}"].value == f"=E{end + 1}*F{end + 1}"
        assert bool(ws.sheet_view.rightToLeft) == bool(lines.sheet_view.rightToLeft)


def test_append_into_preformatted_empty_row(tmp_path: Path) -> None:
    body = (
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
        '<row r="2"><c r="A2"><v>1</v></c><c r="B2"><f>A2*2</f><v>2</v></c></row>'
        '<row r="3"><c r="A3" s="1"/><c r="B3" s="1"/></row>'
    )
    src = make_xlsx(tmp_path / "s.xlsx", sheet(body), sst=["N", "D"])
    dst = tmp_path / "d.xlsx"
    apply_cell_ops(src, [A("S", 3, 2, {"A3": num("5")}, ["B3"])], dst)
    ws = openpyxl.load_workbook(dst)["S"]
    assert ws["A3"].value == 5 and ws["B3"].value == "=A3*2"


# --- values and escaping -------------------------------------------------------


def test_value_types_round_trip(tmp_path: Path) -> None:
    src = STRUCTURE / "dates.xlsx"
    dst = tmp_path / "dates.xlsx"
    ops = [
        W("Dates", "B2", date("2026-03-21"), 0),
        W("Dates", "B5", date("2025-06-30T18:30:00"), 1),
        W("Dates", "H2", num("-0.001"), 2),
        W("Dates", "H3", num("123456789012345"), 3),
        W("Dates", "H4", boolean(False), 4),
        W("Dates", "H5", err("#N/A"), 5),
        W("Dates", "C2", empty(), 6),
        W("Dates", "H6", txt("۱۲۳٬۴۵۶"), 7),
    ]
    wb = openpyxl.load_workbook(src)
    name = wb.worksheets[0].title
    ops = [o.model_copy(update={"sheet": name}) for o in ops]
    apply_cell_ops(src, ops, dst)
    ws = openpyxl.load_workbook(dst)[name]
    assert ws["B2"].value == dt.datetime(2026, 3, 21)
    assert ws["B5"].value == dt.datetime(2025, 6, 30, 18, 30)
    assert ws["H2"].value == -0.001
    assert ws["H3"].value == 123456789012345
    assert ws["H4"].value is False
    assert ws["H5"].value == "#N/A"
    assert ws["C2"].value is None
    assert ws["H6"].value == "۱۲۳٬۴۵۶"
    raw = zipfile.ZipFile(dst).read(sheet_parts(dst)[name]).decode()
    assert '<c r="B2" s="1"><v>46102</v></c>' in raw
    assert '<c r="C2"/>' in raw


def test_date_serials_match_excel(tmp_path: Path) -> None:
    body = '<row r="1"><c r="A1" s="2"><v>1</v></c><c r="B1" s="2"><v>1</v></c><c r="C1" s="2"><v>1</v></c></row>'  # noqa: E501
    src = make_xlsx(tmp_path / "s.xlsx", sheet(body))
    dst = tmp_path / "d.xlsx"
    apply_cell_ops(
        src,
        [
            W("S", "A1", date("1900-02-28"), 0),
            W("S", "B1", date("1900-03-01"), 1),
            W("S", "C1", date("2025-01-01", "45658"), 2),
        ],
        dst,
    )
    raw = zipfile.ZipFile(dst).read("xl/worksheets/sheet1.xml").decode()
    assert '<c r="A1" s="2"><v>59</v></c>' in raw
    assert '<c r="B1" s="2"><v>61</v></c>' in raw
    assert '<c r="C1" s="2"><v>45658</v></c>' in raw


def test_text_escaping_and_preserved_space(tmp_path: Path) -> None:
    src = STRUCTURE / "persian_arabic_text.xlsx"
    dst = tmp_path / "t.xlsx"
    name = openpyxl.load_workbook(src).worksheets[0].title
    texts = {
        "K1": "a & b < c > d \"q\" 'a'",
        "K2": "  leading and trailing  ",
        "K3": "line1\nline2",
        "K4": "literal _x0041_ stays",
        "K5": "ctl\x01char and cr\r",
        "K6": "تامین‌کننده ‏RLM‎ ـــ كيك ي",
    }
    ops = [W(name, ref, txt(t), i) for i, (ref, t) in enumerate(texts.items())]
    apply_cell_ops(src, ops, dst)
    sst = zipfile.ZipFile(dst).read("xl/sharedStrings.xml").decode()
    assert "<t>a &amp; b &lt; c &gt; d \"q\" 'a'</t>" in sst
    assert '<t xml:space="preserve">  leading and trailing  </t>' in sst
    assert '<t xml:space="preserve">line1\nline2</t>' in sst
    assert "<t>literal _x005F_x0041_ stays</t>" in sst
    assert '<t xml:space="preserve">ctl_x0001_char and cr_x000D_</t>' in sst
    assert "تامین‌کننده ‏RLM‎ ـــ كيك ي" in sst
    ws = openpyxl.load_workbook(dst)[name]
    for ref in ("K1", "K2", "K3", "K6"):
        assert ws[ref].value == texts[ref]


def test_shared_strings_are_appended_never_renumbered(tmp_path: Path) -> None:
    src = STRUCTURE / "rich_text.xlsx"
    dst = tmp_path / "r.xlsx"
    name = openpyxl.load_workbook(src).worksheets[0].title
    before = zipfile.ZipFile(src).read("xl/sharedStrings.xml")
    apply_cell_ops(src, [W(name, "J1", txt("new one"), 0), W(name, "J2", txt("new two"), 1)], dst)
    after = zipfile.ZipFile(dst).read("xl/sharedStrings.xml")
    head_end = before.index(b">", before.index(b"<sst")) + 1
    close = before.rindex(b"</sst>")
    # everything between the root tag and the end tag is kept byte for byte, new entries follow
    assert after[: before.index(b"<sst")] == before[: before.index(b"<sst")]
    body_start = after.index(b">", after.index(b"<sst")) + 1
    assert after[body_start : body_start + (close - head_end)] == before[head_end:close]
    assert after.endswith(b"<si><t>new one</t></si><si><t>new two</t></si></sst>")


def test_inline_strings_when_there_is_no_shared_strings_part(tmp_path: Path) -> None:
    body = '<row r="1"><c r="A1"><v>1</v></c></row>'
    src = make_xlsx(tmp_path / "s.xlsx", sheet(body))
    dst = tmp_path / "d.xlsx"
    report = apply_cell_ops(src, [W("S", "B1", txt(" فارسی "), 0)], dst)
    assert set(report.parts_changed) == {"xl/worksheets/sheet1.xml", "xl/workbook.xml"}
    raw = zipfile.ZipFile(dst).read("xl/worksheets/sheet1.xml").decode()
    assert '<c r="B1" t="inlineStr"><is><t xml:space="preserve"> فارسی </t></is></c>' in raw
    assert openpyxl.load_workbook(dst)["S"]["B1"].value == " فارسی "


def test_prefixed_namespace_sheet(tmp_path: Path) -> None:
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<x:worksheet xmlns:x="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<x:dimension ref="A1"/><x:sheetData><x:row r="1"><x:c r="A1"><x:v>1</x:v></x:c></x:row>'
        "</x:sheetData></x:worksheet>"
    )
    src = make_xlsx(tmp_path / "s.xlsx", xml)
    dst = tmp_path / "d.xlsx"
    apply_cell_ops(src, [W("S", "A1", num("2"), 0), W("S", "C3", txt("z"), 1)], dst)
    raw = zipfile.ZipFile(dst).read("xl/worksheets/sheet1.xml").decode()
    assert '<x:c r="A1"><x:v>2</x:v></x:c>' in raw
    assert '<x:row r="3" spans="3:3"><x:c r="C3" t="inlineStr"><x:is><x:t>z</x:t></x:is></x:c></x:row>' in raw
    assert '<x:dimension ref="A1:C3"/>' in raw


def test_calc_chain_left_untouched_and_calcpr_inserted(tmp_path: Path) -> None:
    body = '<row r="1"><c r="A1"><v>1</v></c><c r="B1"><f>A1*2</f><v>2</v></c></row>'
    chain = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<calcChain xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><c r="B1" i="1"/></calcChain>'  # noqa: E501
    )
    src = make_xlsx(
        tmp_path / "s.xlsx",
        sheet(body),
        extra_parts={"xl/calcChain.xml": chain},
        extra_wb_rels='<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/calcChain" Target="calcChain.xml"/>',  # noqa: E501
        extra_ct='<Override PartName="/xl/calcChain.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.calcChain+xml"/>',  # noqa: E501
        workbook_tail="",
    )
    dst = tmp_path / "d.xlsx"
    apply_cell_ops(src, [W("S", "A1", num("5"), 0)], dst)
    assert changed_members(src, dst) == {"xl/worksheets/sheet1.xml", "xl/workbook.xml"}
    wb = zipfile.ZipFile(dst).read("xl/workbook.xml").decode()
    assert wb.endswith('</sheets><calcPr fullCalcOnLoad="1"/></workbook>')


def test_existing_cell_attributes_kept(tmp_path: Path) -> None:
    body = '<row r="1" ht="20" customHeight="1"><c r="A1" s="1" t="s"><v>0</v></c><c r="B1" s="2"><v>3</v></c></row>'  # noqa: E501
    src = make_xlsx(tmp_path / "s.xlsx", sheet(body), sst=["old"])
    dst = tmp_path / "d.xlsx"
    apply_cell_ops(src, [W("S", "A1", num("7"), 0), W("S", "B1", txt("x"), 1)], dst)
    raw = zipfile.ZipFile(dst).read("xl/worksheets/sheet1.xml").decode()
    assert (
        '<row r="1" ht="20" customHeight="1"><c r="A1" s="1"><v>7</v></c><c r="B1" s="2" t="s"><v>1</v></c></row>'  # noqa: E501
        in raw
    )
    sst = zipfile.ZipFile(dst).read("xl/sharedStrings.xml").decode()
    assert 'count="1" uniqueCount="2"' in sst  # one reference removed, one added; one entry appended


# --- determinism, no-op, inject ------------------------------------------------


def test_deterministic_output(tmp_path: Path) -> None:
    src = PURCHASES / "Purchases.xlsx"
    ops = [s01_op(), W("Suppliers", "B2", txt(PERSIAN), 1)]
    a, b = tmp_path / "a.xlsx", tmp_path / "b.xlsx"
    ra = apply_cell_ops(src, ops, a)
    rb = apply_cell_ops(src, ops, b)
    assert a.read_bytes() == b.read_bytes()
    assert ra == rb


def test_noop_patch_is_a_byte_copy(tmp_path: Path) -> None:
    src = PURCHASES / "Logistics.xlsx"
    dst = tmp_path / "l.xlsx"
    report = apply_cell_ops(src, [], dst, file_id="fil_logistics")
    assert dst.read_bytes() == src.read_bytes()
    assert report.parts_changed == [] and report.cells_written == 0


def test_inject_cached_values(tmp_path: Path) -> None:
    src = PURCHASES / "Purchases.xlsx"
    dst = tmp_path / "p.xlsx"
    apply_cell_ops(src, [s01_op()], dst)
    before = dst.read_bytes()
    inject_cached_values(
        dst,
        {
            ("PO_Lines", "H1212"): {"type": "number", "value": "1250"},
            ("PO_Lines", "I1212"): {"type": "number", "value": "3.6725"},
            ("PO_Lines", "J1212"): {"type": "text", "value": "متن"},
            ("PO_Lines", "H3"): None,
        },
    )
    raw = zipfile.ZipFile(dst).read("xl/worksheets/sheet6.xml").decode()
    assert '<c r="H1212" s="3"><f>E1212*F1212</f><v>1250</v></c>' in raw
    assert '<c r="J1212" s="3" t="str"><f>H1212*I1212</f><v>متن</v></c>' in raw
    assert '<c r="H3" s="3"><f t="shared" si="5"/></c>' in raw
    ws = openpyxl.load_workbook(dst, data_only=True)["PO_Lines"]
    assert ws["H1212"].value == 1250
    ws = openpyxl.load_workbook(dst)["PO_Lines"]
    assert ws["H1212"].value == "=E1212*F1212"
    # only the sheet part differs from before the injection
    prev = tmp_path / "prev.xlsx"
    prev.write_bytes(before)
    assert changed_members(prev, dst) == {"xl/worksheets/sheet6.xml"}
    injected = dst.read_bytes()
    with pytest.raises(PatchRefused) as exc:
        inject_cached_values(dst, {("PO_Lines", "E1212"): {"type": "number", "value": "1"}})
    assert exc.value.reason.code == "patch_failed"
    assert dst.read_bytes() == injected


# --- property test --------------------------------------------------------------

ALPHABET = "abcXYZ 019&<>\"'_x-" + "سلامیيكکـ‌۰۱۲٠١٢" + "‏‎" + "😀"
ERRORS = ["#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A"]
PROPERTY_BOOKS = [
    STRUCTURE / "plain_table.xlsx",
    STRUCTURE / "rtl_sheet.xlsx",
    STRUCTURE / "persian_arabic_text.xlsx",
    STRUCTURE / "inline_strings.xlsx",
    STRUCTURE / "digits_as_text.xlsx",
    STRUCTURE / "comments.xlsx",
    STRUCTURE / "conditional_formatting.xlsx",
    PURCHASES / "Logistics.xlsx",
]


def random_value(rng: random.Random) -> dict[str, Any]:
    kind = rng.choice(["text", "text", "number", "number", "bool", "error", "empty"])
    if kind == "text":
        s = "".join(rng.choice(ALPHABET) for _ in range(rng.randint(1, 12)))
        if rng.random() < 0.2:
            s = " " + s + " "
        return txt(s)
    if kind == "number":
        digits = rng.randint(1, 15)
        n = rng.randint(0, 10**digits - 1)
        scale = rng.randint(0, min(digits, 8))
        d = Decimal(n).scaleb(-scale) * rng.choice([1, -1])
        return num(format(d, "f"))
    if kind == "bool":
        return boolean(rng.random() < 0.5)
    if kind == "error":
        return err(rng.choice(ERRORS))
    return empty()


@pytest.mark.parametrize("seed", range(24))
def test_property_random_writes_read_back(seed: int, tmp_path: Path) -> None:
    rng = random.Random(seed)
    src = PROPERTY_BOOKS[seed % len(PROPERTY_BOOKS)]
    wb = openpyxl.load_workbook(src)
    ws = rng.choice(wb.worksheets)
    blocked = blocked_cells(ws)
    candidates = []
    for r in range(1, ws.max_row + 4):
        for c in range(1, ws.max_column + 4):
            if (c, r) in blocked:
                continue
            v = ws.cell(r, c).value
            if is_formula(v):
                continue
            candidates.append(f"{get_column_letter(c)}{r}")
    targets = rng.sample(candidates, min(len(candidates), rng.randint(1, 10)))
    ops = [W(ws.title, ref, random_value(rng), i) for i, ref in enumerate(targets)]
    dst = tmp_path / ("out" + src.suffix)
    report = apply_cell_ops(src, ops, dst)
    check_patch(src, dst, ops, report)


def test_report_counts_for_fixture_ops(tmp_path: Path) -> None:
    src = T1[0]
    report = apply_cell_ops(src, [s01_op(), W("FX", "B3", num("3.7"), 1)], tmp_path / "x.xlsx")
    assert report.file_id == FID
    assert report.cells_written == 7 + 3 + 1


class _Unseekable(io.RawIOBase):
    def __init__(self, fh: Any) -> None:
        self.fh = fh

    def writable(self) -> bool:
        return True

    def write(self, b: Any) -> int:
        return self.fh.write(b)


def test_zip_with_data_descriptors_keeps_raw_records(tmp_path: Path) -> None:
    base = make_xlsx(tmp_path / "b.xlsx", sheet('<row r="1"><c r="A1"><v>1</v></c></row>'), sst=["x"])
    src = tmp_path / "dd.xlsx"
    with zipfile.ZipFile(base) as zi, open(src, "wb") as fh, zipfile.ZipFile(_Unseekable(fh), "w") as zo:
        for info in zi.infolist():
            zo.writestr(info, zi.read(info.filename))
    assert all(i.flag_bits & 0x8 for i in zipfile.ZipFile(src).infolist())
    dst = tmp_path / "out.xlsx"
    apply_cell_ops(src, [W("S", "B1", txt("y"))], dst)
    expected = {"xl/worksheets/sheet1.xml", "xl/sharedStrings.xml", "xl/workbook.xml"}
    assert changed_members(src, dst) == expected
    assert openpyxl.load_workbook(dst)["S"]["B1"].value == "y"
