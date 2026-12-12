"""X2 surgical patcher: every refusal raises PatchRefused with a typed reason and writes nothing."""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from x2_util import PURCHASES, STRUCTURE, A, W, date, make_xlsx, num, sheet, txt

from desk.interfaces import PatchRefused
from desk.types import TextValue
from desk.xlsx.patcher import apply_cell_ops, inject_cached_values


def refused(src: Path, ops: list[Any], tmp_path: Path, code: str) -> PatchRefused:
    dst = tmp_path / "out.xlsx"
    with pytest.raises(PatchRefused) as exc:
        apply_cell_ops(src, ops, dst)
    assert exc.value.reason.code == code, exc.value.reason
    assert not dst.exists(), "a refused patch must write nothing"
    assert not list(tmp_path.glob(".patch-*")), "temporary file left behind"
    # a pre-existing destination is left untouched too
    dst.write_bytes(b"previous")
    with pytest.raises(PatchRefused):
        apply_cell_ops(src, ops, dst)
    assert dst.read_bytes() == b"previous"
    dst.unlink()
    return exc.value


def first_sheet(path: Path) -> str:
    return openpyxl.load_workbook(path).worksheets[0].title


# --- cell-level refusals ----------------------------------------------------------


def test_formula_cell_master_and_shared_child(tmp_path: Path) -> None:
    src = STRUCTURE / "plain_table.xlsx"
    ws = openpyxl.load_workbook(src).worksheets[0]
    formulas = [
        c.coordinate
        for row in ws.iter_rows()
        for c in row
        if isinstance(c.value, str) and c.value.startswith("=")
    ]
    assert len(formulas) > 2
    for ref in (formulas[0], formulas[1], formulas[-1]):
        r = refused(src, [W(ws.title, ref, num("1"))], tmp_path, "formula_cell")
        assert r.reason.address is not None and r.reason.address.cell == ref


def test_formula_cell_in_t1_calculated_column(tmp_path: Path) -> None:
    refused(PURCHASES / "Purchases.xlsx", [W("PO_Lines", "H100", num("1"))], tmp_path, "formula_cell")


def test_merged_non_anchor(tmp_path: Path) -> None:
    src = STRUCTURE / "merged_cells.xlsx"
    name = first_sheet(src)
    for ref in ("B1", "E1", "A3", "C2", "D3"):
        refused(src, [W(name, ref, txt("x"))], tmp_path, "merged_non_anchor")
    # the anchor itself is writable
    apply_cell_ops(src, [W(name, "A2", txt("سرستون"))], tmp_path / "ok.xlsx")


def test_missing_sheet(tmp_path: Path) -> None:
    r = refused(STRUCTURE / "plain_table.xlsx", [W("NoSuchSheet", "A1", num("1"))], tmp_path, "missing_sheet")
    assert r.reason.op_index == 0


def test_array_formula_range(tmp_path: Path) -> None:
    body = (
        '<row r="1"><c r="A1"><v>1</v></c><c r="B1"><f t="array" ref="B1:B3">A1:A3*2</f><v>2</v></c></row>'
        '<row r="2"><c r="A2"><v>2</v></c><c r="B2"><v>4</v></c></row>'
        '<row r="3"><c r="A3"><v>3</v></c><c r="B3"><v>6</v></c></row>'
    )
    src = make_xlsx(tmp_path / "arr.xlsx", sheet(body))
    for ref in ("B1", "B2", "B3"):
        refused(src, [W("S", ref, num("9"))], tmp_path, "formula_cell")
    refused(src, [A("S", 3, 2, {"A3": num("1")})], tmp_path, "op_not_allowed")  # row 3 is not empty
    apply_cell_ops(src, [W("S", "A2", num("9"))], tmp_path / "ok.xlsx")


def test_protected_sheet_locked_cells(tmp_path: Path) -> None:
    body = '<row r="1"><c r="A1"><v>1</v></c><c r="B1" s="1"><v>2</v></c></row>'
    src = make_xlsx(
        tmp_path / "p.xlsx", sheet(body, after='<sheetProtection sheet="1" objects="1" scenarios="1"/>')
    )
    refused(src, [W("S", "A1", num("5"))], tmp_path, "not_input_cell")
    refused(src, [W("S", "C5", num("5"))], tmp_path, "not_input_cell")  # new cells are locked by default
    refused(src, [A("S", 2, 1, {"A2": num("1"), "B2": num("1")})], tmp_path, "op_not_allowed")
    # a cell whose style unlocks it stays writable
    apply_cell_ops(src, [W("S", "B1", num("5"))], tmp_path / "ok.xlsx")


def test_table_header_and_totals_cells(tmp_path: Path) -> None:
    src = STRUCTURE / "table_object.xlsx"
    name = first_sheet(src)
    refused(src, [W(name, "B1", txt("Renamed"))], tmp_path, "not_input_cell")
    refused(src, [W(name, "A12", txt("x"))], tmp_path, "not_input_cell")
    refused(
        src,
        [
            A(
                name,
                12,
                11,
                {"A12": txt("O"), "C12": num("1"), "D12": num("1")},
                ["E12", "F12"],
                table_object="tblOrders",
            )
        ],
        tmp_path,
        "op_not_allowed",
    )


def test_pivot_table_location(tmp_path: Path) -> None:
    src = STRUCTURE / "pivot.xlsx"
    wb = openpyxl.load_workbook(src)
    ws = next(w for w in wb.worksheets if getattr(w, "_pivots", None))
    refused(src, [W(ws.title, "B5", num("1"))], tmp_path, "not_input_cell")


def test_cell_metadata_is_refused(tmp_path: Path) -> None:
    body = '<row r="1"><c r="A1" vm="1"><v>1</v></c></row>'
    src = make_xlsx(tmp_path / "vm.xlsx", sheet(body))
    refused(src, [W("S", "A1", num("2"))], tmp_path, "patch_failed")


def test_ambiguous_ops(tmp_path: Path) -> None:
    src = STRUCTURE / "plain_table.xlsx"
    name = first_sheet(src)
    refused(src, [W(name, "A2", num("1"), 0), W(name, "A2", num("2"), 1)], tmp_path, "patch_failed")
    refused(
        src,
        [W(name, "A2", num("1"), 0), W(name, "A3", num("2"), 1, fid="fil_other")],
        tmp_path,
        "patch_failed",
    )
    with pytest.raises(PatchRefused):
        apply_cell_ops(src, [], tmp_path / "x.xlsx")  # an empty patch needs a file id


def test_value_refusals(tmp_path: Path) -> None:
    src = STRUCTURE / "dates.xlsx"
    name = first_sheet(src)
    refused(src, [W(name, "A2", date("2025-01-01"))], tmp_path, "type_mismatch")  # General format
    refused(src, [W(name, "B2", date("2025-01-01", serial="45000"))], tmp_path, "unparseable_value")
    refused(src, [W(name, "B2", date("1899-12-31"))], tmp_path, "unparseable_value")
    refused(src, [W(name, "H1", num("1234567890123456"))], tmp_path, "unparseable_value")  # 16 digits
    # pydantic already rejects unpaired surrogates; the patcher checks again for constructed models
    bad = TextValue.model_construct(type="text", value="bad \ud800 surrogate")
    op = W(name, "H1", txt("ok")).model_copy(update={"value": bad})
    refused(src, [op], tmp_path, "unparseable_value")


# --- append refusals ----------------------------------------------------------------

LINE = {
    "A1212": txt("PO-1"),
    "B1212": num("1"),
    "C1212": txt("I"),
    "D1212": txt("S"),
    "E1212": num("1"),
    "F1212": num("1"),
    "G1212": txt("AED"),
}


def test_append_not_adjacent_to_table(tmp_path: Path) -> None:
    cells = {k.replace("1212", "1214"): v for k, v in LINE.items()}
    op = A("PO_Lines", 1214, 1211, cells, ["H1214", "I1214", "J1214"], table_object="tblLines")
    refused(PURCHASES / "Purchases.xlsx", [op], tmp_path, "op_not_allowed")


def test_append_unknown_table(tmp_path: Path) -> None:
    op = A("PO_Lines", 1212, 1211, LINE, ["H1212", "I1212", "J1212"], table_object="tblNope")
    refused(PURCHASES / "Purchases.xlsx", [op], tmp_path, "unknown_table")


def test_append_constant_under_formula_column(tmp_path: Path) -> None:
    cells = {**LINE, "H1212": num("5")}
    op = A("PO_Lines", 1212, 1211, cells, ["I1212", "J1212"], table_object="tblLines")
    refused(PURCHASES / "Purchases.xlsx", [op], tmp_path, "formula_cell")


def test_append_with_formula_column_not_listed(tmp_path: Path) -> None:
    op = A("PO_Lines", 1212, 1211, LINE, ["H1212", "I1212"], table_object="tblLines")
    refused(PURCHASES / "Purchases.xlsx", [op], tmp_path, "patch_failed")


def test_append_without_naming_the_adjacent_table(tmp_path: Path) -> None:
    op = A("PO_Lines", 1212, 1211, LINE, ["H1212", "I1212", "J1212"])
    refused(PURCHASES / "Purchases.xlsx", [op], tmp_path, "op_not_allowed")


def test_append_into_non_empty_row(tmp_path: Path) -> None:
    src = STRUCTURE / "plain_table.xlsx"
    name = first_sheet(src)
    refused(src, [A(name, 5, 4, {"A5": txt("x")})], tmp_path, "op_not_allowed")


def test_append_where_formula_and_calculated_column_disagree(tmp_path: Path) -> None:
    table = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<table xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" id="1" name="T" displayName="T" ref="A1:B2">'  # noqa: E501
        '<autoFilter ref="A1:B2"/><tableColumns count="2"><tableColumn id="1" name="Q"/>'
        '<tableColumn id="2" name="D"><calculatedColumnFormula>A2*3</calculatedColumnFormula></tableColumn>'
        "</tableColumns></table>"
    )
    body = (
        '<row r="1"><c r="A1" t="inlineStr"><is><t>Q</t></is></c><c r="B1" t="inlineStr"><is><t>D</t></is></c></row>'  # noqa: E501
        '<row r="2"><c r="A2"><v>1</v></c><c r="B2"><f>A2*2</f><v>2</v></c></row>'
    )
    src = make_xlsx(
        tmp_path / "t.xlsx",
        sheet(body, after='<tableParts count="1"><tablePart r:id="rId1"/></tableParts>'),
        sheet_rels=(
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/table" Target="../tables/table1.xml"/>'  # noqa: E501
            "</Relationships>"
        ),
        extra_parts={"xl/tables/table1.xml": table},
        extra_ct='<Override PartName="/xl/tables/table1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.table+xml"/>',  # noqa: E501
    )
    refused(src, [A("S", 3, 2, {"A3": num("4")}, ["B3"], table_object="T")], tmp_path, "patch_failed")


def test_append_meeting_a_merged_range(tmp_path: Path) -> None:
    body = '<row r="1"><c r="A1"><v>1</v></c><c r="B1"><v>2</v></c></row>'
    src = make_xlsx(
        tmp_path / "m.xlsx", sheet(body, after='<mergeCells count="1"><mergeCell ref="A2:B3"/></mergeCells>')
    )
    refused(src, [A("S", 2, 1, {"A2": num("1")})], tmp_path, "merged_non_anchor")


# --- package refusals -----------------------------------------------------------------


def test_xml_bomb_fixture_is_refused(tmp_path: Path) -> None:
    src = STRUCTURE / "xml_bomb.xlsx"
    r = refused(src, [W("Sheet1", "A1", num("1"))], tmp_path, "patch_failed")
    assert "DOCTYPE" in r.reason.message


def test_doctype_in_untouched_part_is_refused(tmp_path: Path) -> None:
    body = '<row r="1"><c r="A1"><v>1</v></c></row>'
    src = make_xlsx(
        tmp_path / "d.xlsx",
        sheet(body),
        extra_parts={"docProps/custom.xml": '<!DOCTYPE x [<!ENTITY a "b">]><x/>'},
    )
    refused(src, [W("S", "A1", num("2"))], tmp_path, "patch_failed")


def _zip_with(tmp_path: Path, names: list[str], name: str = "z.xlsx") -> Path:
    base = make_xlsx(tmp_path / "base.xlsx", sheet('<row r="1"><c r="A1"><v>1</v></c></row>'))
    out = tmp_path / name
    with zipfile.ZipFile(base) as zi, zipfile.ZipFile(out, "w") as zo:
        for i in zi.infolist():
            zo.writestr(i, zi.read(i.filename))
        for n in names:
            zo.writestr(n, b"x")
    return out


@pytest.mark.parametrize("bad", ["../evil.xml", "/abs.xml", "xl\\win.xml", "xl/./a.xml", "C:/x.xml"])
def test_unsafe_member_names(bad: str, tmp_path: Path) -> None:
    src = _zip_with(tmp_path, [bad])
    refused(src, [W("S", "A1", num("2"))], tmp_path, "patch_failed")


def test_duplicate_member_names(tmp_path: Path) -> None:
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        src = _zip_with(tmp_path, ["xl/styles.xml"])
    refused(src, [W("S", "A1", num("2"))], tmp_path, "patch_failed")


def test_encrypted_member_flag(tmp_path: Path) -> None:
    src = make_xlsx(tmp_path / "e.xlsx", sheet('<row r="1"><c r="A1"><v>1</v></c></row>'))
    data = bytearray(src.read_bytes())
    pos = data.find(b"PK\x01\x02")
    flags = struct.unpack_from("<H", data, pos + 8)[0]
    struct.pack_into("<H", data, pos + 8, flags | 1)
    lpos = struct.unpack_from("<L", data, pos + 42)[0]
    struct.pack_into("<H", data, lpos + 6, flags | 1)
    src.write_bytes(bytes(data))
    refused(src, [W("S", "A1", num("2"))], tmp_path, "patch_failed")


def test_trailing_garbage_and_not_a_zip(tmp_path: Path) -> None:
    src = make_xlsx(tmp_path / "g.xlsx", sheet('<row r="1"><c r="A1"><v>1</v></c></row>'))
    src.write_bytes(src.read_bytes() + b"junk")
    refused(src, [W("S", "A1", num("2"))], tmp_path, "patch_failed")
    other = tmp_path / "n.xlsx"
    other.write_bytes(b"this is not a zip file at all")
    refused(other, [W("S", "A1", num("2"))], tmp_path, "patch_failed")


def test_size_mismatch_is_caught(tmp_path: Path) -> None:
    src = make_xlsx(tmp_path / "s.xlsx", sheet('<row r="1"><c r="A1"><v>1</v></c></row>'))
    data = bytearray(src.read_bytes())
    # corrupt one compressed byte of the sheet part: CRC or deflate check must fail
    with zipfile.ZipFile(src) as z:
        info = z.getinfo("xl/worksheets/sheet1.xml")
    n, m = struct.unpack_from("<HH", data, info.header_offset + 26)
    start = info.header_offset + 30 + n + m
    data[start + info.compress_size // 2] ^= 0xFF
    src.write_bytes(bytes(data))
    refused(src, [W("S", "A1", num("2"))], tmp_path, "patch_failed")


def test_rows_without_numbers_are_ambiguous(tmp_path: Path) -> None:
    src = make_xlsx(tmp_path / "r.xlsx", sheet('<row><c r="A1"><v>1</v></c></row>'))
    refused(src, [W("S", "A1", num("2"))], tmp_path, "patch_failed")
    src2 = make_xlsx(tmp_path / "c.xlsx", sheet('<row r="1"><c><v>1</v></c></row>'))
    refused(src2, [W("S", "A1", num("2"))], tmp_path, "patch_failed")


def test_comment_inside_sheet_data_is_refused(tmp_path: Path) -> None:
    src = make_xlsx(tmp_path / "c.xlsx", sheet('<!-- note --><row r="1"><c r="A1"><v>1</v></c></row>'))
    refused(src, [W("S", "A1", num("2"))], tmp_path, "patch_failed")


def test_never_writes_over_the_source(tmp_path: Path) -> None:
    src = make_xlsx(tmp_path / "s.xlsx", sheet('<row r="1"><c r="A1"><v>1</v></c></row>'))
    before = src.read_bytes()
    with pytest.raises(PatchRefused):
        apply_cell_ops(src, [W("S", "A1", num("2"))], src)
    assert src.read_bytes() == before


def test_inject_refusals_leave_file_untouched(tmp_path: Path) -> None:
    src = make_xlsx(
        tmp_path / "s.xlsx", sheet('<row r="1"><c r="A1"><v>1</v></c><c r="B1"><f>A1</f><v>1</v></c></row>')
    )
    before = src.read_bytes()
    for values in (
        {("S", "A1"): {"type": "number", "value": "2"}},
        {("S", "Z9"): {"type": "number", "value": "2"}},
        {("Nope", "B1"): {"type": "number", "value": "2"}},
    ):
        with pytest.raises(PatchRefused):
            inject_cached_values(src, values)
        assert src.read_bytes() == before
