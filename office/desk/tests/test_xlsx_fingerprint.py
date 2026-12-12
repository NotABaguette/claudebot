"""X1 fingerprint stability: same content -> same hash; any content change -> a different hash."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from xlsx_build import edit, read_parts, rezip, write_parts

from desk.xlsx.fingerprint import content_fingerprint, fingerprint

FIX = Path(__file__).resolve().parents[2] / "fixtures"
PURCHASES = FIX / "purchases" / "Purchases.xlsx"
TABLE = FIX / "structure" / "table_object.xlsx"


@pytest.mark.parametrize(
    "src", [PURCHASES, TABLE, FIX / "structure" / "macro.xlsm", FIX / "purchases" / "Logistics.xlsx"]
)
def test_rezip_in_another_order_with_other_timestamps_keeps_both_fingerprints(
    src: Path, tmp_path: Path
) -> None:
    out = rezip(src, tmp_path / src.name, order="reverse", date_time=(2031, 7, 4, 13, 37, 0), compresslevel=1)
    assert out.read_bytes() != src.read_bytes()
    a, b = fingerprint(src), fingerprint(out)
    assert a.sha256 != b.sha256  # the file bytes differ ...
    assert a.parts == b.parts and a.sheets == b.sheets  # ... the parts and counts do not
    assert content_fingerprint(src) == content_fingerprint(out)


def test_editing_one_cell_changes_only_that_sheet(tmp_path: Path) -> None:
    base = content_fingerprint(PURCHASES)
    # PO_Lines!E2 (quantity 200 -> 201) lives in sheet6.xml
    out = edit(
        PURCHASES,
        tmp_path / "e.xlsx",
        "xl/worksheets/sheet6.xml",
        lambda s: s.replace('<c r="E2"><v>200</v></c>', '<c r="E2"><v>201</v></c>', 1),
    )
    new = content_fingerprint(out)
    assert new.workbook != base.workbook
    changed = {k for k in base.sheets if base.sheets[k] != new.sheets[k]}
    assert changed == {"PO_Lines"}
    assert new.structure == base.structure
    fa, fb = fingerprint(PURCHASES), fingerprint(out)
    assert {k for k in fa.parts if fa.parts[k] != fb.parts[k]} == {"xl/worksheets/sheet6.xml"}


def test_editing_a_formula_or_a_shared_string_changes_the_content(tmp_path: Path) -> None:
    base = content_fingerprint(TABLE)
    f = edit(
        TABLE,
        tmp_path / "f.xlsx",
        "xl/worksheets/sheet1.xml",
        lambda s: s.replace("SUM(tblOrders[Amount])+SUM(tblOrders[VAT])", "SUM(tblOrders[Amount])", 1),
    )
    assert content_fingerprint(f).sheets["Orders"] != base.sheets["Orders"]
    s = edit(TABLE, tmp_path / "s.xlsx", "xl/sharedStrings.xml", lambda x: x.replace("<t>", "<t>X", 1))
    assert content_fingerprint(s).workbook != base.workbook


def test_reserialisation_that_keeps_content_keeps_the_content_fingerprint(tmp_path: Path) -> None:
    """Shared string -> inline string, shared formula -> per-cell formulas, docProps and styles edits."""
    base = content_fingerprint(TABLE)
    parts = read_parts(TABLE)
    sheet = parts["xl/worksheets/sheet1.xml"].decode()
    sst = re.findall(r"<si><t[^>]*>(.*?)</t></si>", parts["xl/sharedStrings.xml"].decode())
    # A2 is a shared string: write it inline instead
    a2 = re.search(r'<c r="A2" t="s"><v>(\d+)</v></c>', sheet)
    assert a2
    sheet = sheet.replace(a2.group(0), f'<c r="A2" t="inlineStr"><is><t>{sst[int(a2.group(1))]}</t></is></c>')
    # write the VAT shared formula out per cell
    sheet = sheet.replace(
        '<f t="shared" ref="F2:F11" si="1">tblOrders[[#This Row],[Amount]]*0.05</f>',
        "<f>tblOrders[[#This Row],[Amount]]*0.05</f>",
    )
    sheet = sheet.replace('<f t="shared" si="1"/>', "<f>tblOrders[[#This Row],[Amount]]*0.05</f>")
    parts["xl/worksheets/sheet1.xml"] = sheet.encode()
    parts["docProps/core.xml"] = parts["docProps/core.xml"].replace(b"2026", b"2030")
    parts["xl/styles.xml"] = parts["xl/styles.xml"].replace(b'<sz val="11"/>', b'<sz val="12"/>', 1)
    out = write_parts(tmp_path / "re.xlsx", parts, order=sorted(parts))
    assert fingerprint(out).parts != fingerprint(TABLE).parts
    assert content_fingerprint(out) == base


@pytest.mark.parametrize(
    ("part", "old", "new", "what"),
    [
        ("xl/workbook.xml", 'name="Data"', 'name="Data2"', "sheet renamed"),
        ("xl/workbook.xml", '<definedName name="TaxRate">0.05', '<definedName name="TaxRate">0.06', "name"),
    ],
)
def test_structure_changes_change_the_structure_hash(
    part: str, old: str, new: str, what: str, tmp_path: Path
) -> None:
    src = FIX / "structure" / "defined_names.xlsx"
    base = content_fingerprint(src)
    out = edit(src, tmp_path / "x.xlsx", part, lambda s: s.replace(old, new, 1))
    got = content_fingerprint(out)
    assert got.structure != base.structure and got.workbook != base.workbook, what


def test_merge_validation_and_conditional_format_changes_are_content(tmp_path: Path) -> None:
    merged = FIX / "structure" / "merged_cells.xlsx"
    out = edit(
        merged,
        tmp_path / "m.xlsx",
        "xl/worksheets/sheet1.xml",
        lambda s: s.replace('<mergeCell ref="E4:E5"/>', "", 1).replace('count="6"', 'count="5"', 1),
    )
    assert content_fingerprint(out).sheets["Report"] != content_fingerprint(merged).sheets["Report"]
    dv = FIX / "structure" / "data_validation.xlsx"
    out = edit(dv, tmp_path / "d.xlsx", "xl/worksheets/sheet1.xml", lambda s: s.replace("1000", "999", 1))
    assert content_fingerprint(out).sheets["Entry"] != content_fingerprint(dv).sheets["Entry"]
    cf = FIX / "structure" / "conditional_formatting.xlsx"
    out = edit(
        cf,
        tmp_path / "c.xlsx",
        "xl/worksheets/sheet1.xml",
        lambda s: s.replace('sqref="B2:B11"', 'sqref="B2:B12"', 1),
    )
    assert content_fingerprint(out).sheets["CF"] != content_fingerprint(cf).sheets["CF"]


def test_macro_code_change_is_a_structure_change(tmp_path: Path) -> None:
    src = FIX / "structure" / "macro.xlsm"
    parts = read_parts(src)
    vba = bytearray(parts["xl/vbaProject.bin"])
    vba[-1] ^= 0xFF
    parts["xl/vbaProject.bin"] = bytes(vba)
    out = write_parts(tmp_path / "m.xlsm", parts, order=list(parts))
    assert content_fingerprint(out).structure != content_fingerprint(src).structure
