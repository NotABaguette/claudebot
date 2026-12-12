"""X2 surgical patcher: patched workbooks open in LibreOffice headless and recalculate.

Needs a working ``soffice`` (marker ``container``). Skipped when LibreOffice is absent or cannot run here
(for example inside the macOS sandbox, where it lacks XPC services): a probe conversion decides.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import openpyxl
import pytest
from test_x2_patcher import pick_ops, s01_op
from x2_util import PURCHASES, STRUCTURE, T0, T1, W, find_soffice, lo_convert, make_xlsx, num, sheet

from desk.xlsx.patcher import apply_cell_ops

pytestmark = pytest.mark.container


@pytest.fixture(scope="module")
def soffice(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, Path]:
    exe = find_soffice()
    if exe is None:
        pytest.skip("LibreOffice (soffice) not installed")
    base = tmp_path_factory.mktemp("lo")
    probe = make_xlsx(base / "probe.xlsx", sheet('<row r="1"><c r="A1"><v>1</v></c></row>'))
    out = lo_convert(exe, base / "profile", [probe], base / "probe_out", timeout=90)
    if out[probe] is None:
        pytest.skip("LibreOffice is installed but cannot convert here (sandboxed?)")
    return exe, base / "profile"


def test_every_patched_fixture_opens_in_libreoffice(soffice: tuple[str, Path], tmp_path: Path) -> None:
    exe, profile = soffice
    patched = []
    for i, src in enumerate(T0 + T1):
        dst = tmp_path / "in" / f"{i:02d}_{src.stem}{src.suffix}"
        dst.parent.mkdir(exist_ok=True)
        apply_cell_ops(src, pick_ops(src), dst)
        patched.append(dst)
    out = lo_convert(exe, profile, patched, tmp_path / "out")
    failed = [p.name for p, o in out.items() if o is None]
    assert not failed, f"LibreOffice could not open: {failed}"
    for o in out.values():
        openpyxl.load_workbook(o)  # the converted file is itself readable


def test_appended_po_lines_row_computes_and_totals_move(soffice: tuple[str, Path], tmp_path: Path) -> None:
    exe, profile = soffice
    work = tmp_path / "books"
    work.mkdir()
    shutil.copy(PURCHASES / "Logistics.xlsx", work / "Logistics.xlsx")
    original = work / "Original.xlsx"
    shutil.copy(PURCHASES / "Purchases.xlsx", original)
    patched = work / "Purchases.xlsx"
    apply_cell_ops(PURCHASES / "Purchases.xlsx", [s01_op(), W("FX", "B3", num("3.7"), 1)], patched)
    out = lo_convert(exe, profile, [original, patched], tmp_path / "out")
    assert out[patched] is not None and out[original] is not None
    before = openpyxl.load_workbook(out[original], data_only=True)
    after = openpyxl.load_workbook(out[patched], data_only=True)
    lines = after["PO_Lines"]
    assert lines["H1212"].value == pytest.approx(1250)
    fx = after["FX"]
    usd_rate = next(fx.cell(r, 2).value for r in range(2, 8) if fx.cell(r, 1).value == "USD")
    assert lines["I1212"].value == pytest.approx(usd_rate)
    assert lines["J1212"].value == pytest.approx(1250 * usd_rate)
    # the PO's line count and total in tblPO pick up the new row
    po_b, po_a = before["PO"], after["PO"]
    row = next(r for r in range(2, 310) if po_a.cell(r, 1).value == "PO-2025-0306")
    assert po_a.cell(row, 7).value == po_b.cell(row, 7).value + 1
    assert po_a.cell(row, 8).value > po_b.cell(row, 8).value
    # the Summary sheet moved
    sb, sa = before["Summary"], after["Summary"]
    moved = [
        c.coordinate
        for r in sa.iter_rows()
        for c in r
        if isinstance(c.value, int | float) and c.value != sb[c.coordinate].value
    ]
    assert moved


def test_plain_sum_recomputes_after_write(soffice: tuple[str, Path], tmp_path: Path) -> None:
    exe, profile = soffice
    src = STRUCTURE / "merged_cells.xlsx"
    name = openpyxl.load_workbook(src).worksheets[0].title
    dst = tmp_path / "merged.xlsx"
    apply_cell_ops(src, [W(name, "B4", num("100000"))], dst)
    out = lo_convert(exe, profile, [dst], tmp_path / "out")
    ws = openpyxl.load_workbook(out[dst], data_only=True)[name]
    assert ws["B7"].value == pytest.approx(100000 + 18362.5 + 7345)


def test_libreoffice_saved_file_can_be_patched(soffice: tuple[str, Path], tmp_path: Path) -> None:
    """A package written by another producer (LibreOffice: different zip layout) patches cleanly too."""
    exe, profile = soffice
    out = lo_convert(exe, profile, [STRUCTURE / "plain_table.xlsx"], tmp_path / "lo")
    lo_file = out[STRUCTURE / "plain_table.xlsx"]
    assert lo_file is not None
    name = openpyxl.load_workbook(lo_file).worksheets[0].title
    dst = tmp_path / "patched.xlsx"
    apply_cell_ops(lo_file, [W(name, "B2", num("42"))], dst)
    from x2_util import changed_members

    changed = changed_members(lo_file, dst)
    assert all(n.startswith("xl/") for n in changed)
    assert openpyxl.load_workbook(dst)[name]["B2"].value == 42
