"""X1 reads a large generated sheet in bounded memory (the file is generated in tmp, never committed)."""

from __future__ import annotations

import time
import tracemalloc
import zipfile
from pathlib import Path

from xlsx_build import DECL, NS, REL, STYLES

from desk.xlsx import reader as R
from desk.xlsx.fingerprint import content_fingerprint

COLS = 10


def _generate(path: Path, rows: int) -> Path:
    """rows x 10 cells: shared strings, numbers, a date, a shared formula, a plain formula, inline text."""
    strings = [f"Supplier {i:03d} تامین‌کننده" for i in range(200)]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            DECL + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/></Types>',
        )
        z.writestr(
            "_rels/.rels",
            DECL + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        )
        z.writestr(
            "xl/workbook.xml",
            DECL + f'<workbook {NS}><sheets><sheet name="Big" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            DECL + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{REL}/worksheet" Target="worksheets/sheet1.xml"/>'
            f'<Relationship Id="rId2" Type="{REL}/styles" Target="styles.xml"/>'
            f'<Relationship Id="rId3" Type="{REL}/sharedStrings" Target="sharedStrings.xml"/>'
            "</Relationships>",
        )
        z.writestr("xl/styles.xml", STYLES)
        z.writestr(
            "xl/sharedStrings.xml",
            DECL
            + '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            + "".join(f"<si><t>{s}</t></si>" for s in strings)
            + "</sst>",
        )
        with z.open("xl/worksheets/sheet1.xml", "w") as f:
            f.write((DECL + f'<worksheet {NS}><dimension ref="A1:J{rows}"/><sheetData>').encode())
            for r in range(1, rows + 1):
                h = (
                    f'<f t="shared" ref="H1:H{rows}" si="0">C1*D1+E1</f>'
                    if r == 1
                    else '<f t="shared" si="0"/>'
                )
                f.write(
                    (
                        f'<row r="{r}"><c r="A{r}" t="s"><v>{r % 200}</v></c><c r="B{r}"><v>{r}</v></c>'
                        f'<c r="C{r}"><v>{r * 1.5}</v></c><c r="D{r}"><v>{r % 97}</v></c>'
                        f'<c r="E{r}"><v>-{r}.25</v></c><c r="F{r}" s="1"><v>{45000 + r % 3000}</v></c>'
                        f'<c r="G{r}" t="b"><v>{r % 2}</v></c><c r="H{r}">{h}<v>{r}</v></c>'
                        f'<c r="I{r}"><f>SUM($B$1:B{r})</f><v>{r}</v></c>'
                        f'<c r="J{r}" t="inlineStr"><is><t>row {r}</t></is></c></row>'
                    ).encode()
                )
            f.write(b"</sheetData></worksheet>")
    return path


def _peak(path: Path) -> tuple[int, int, float]:
    tracemalloc.start()
    t0 = time.perf_counter()
    n = 0
    formulas = 0
    for c in R.read_cells(path):
        n += 1
        formulas += c.formula is not None
    elapsed = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert formulas == 2 * n // COLS
    return n, peak, elapsed


def test_200k_cells_read_in_bounded_memory(tmp_path: Path) -> None:
    small = _generate(tmp_path / "small.xlsx", 5_000)
    big = _generate(tmp_path / "big.xlsx", 20_000)
    n_small, peak_small, _ = _peak(small)
    n_big, peak_big, elapsed = _peak(big)
    assert n_small == 50_000 and n_big == 200_000
    # Four times the cells must not mean four times the memory: rows are freed as they are read.
    assert peak_big < 1.5 * peak_small + 2 * R.MiB, (peak_small, peak_big)
    assert peak_big < 32 * R.MiB, peak_big
    print(f"200k cells: peak {peak_big / R.MiB:.1f} MiB (50k: {peak_small / R.MiB:.1f} MiB), {elapsed:.1f}s")
    cells = {c.ref: c for c in R.read_cells(big, ranges=False) if c.row in (1, 20_000)}
    assert cells["H20000"].formula == "=C20000*D20000+E20000"
    assert cells["I20000"].formula_r1c1 == "=SUM(R1C2:RC[-7])"
    assert cells["A20000"].value == "Supplier 000 تامین‌کننده"
    fp = R.read_details(big).sheets[0]
    assert (fp.cells, fp.formulas, fp.shared_formula_groups) == (200_000, 40_000, 1)
    assert content_fingerprint(big).workbook != content_fingerprint(small).workbook
