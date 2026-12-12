"""X4 diffs a 200,000-row pair in flat memory (files generated in tmp, never committed).

Each diff runs in a fresh interpreter and reports its peak resident memory (``ru_maxrss``), so the
measurement is the whole process and not slowed down by tracemalloc; flatness is shown by comparing a
20,000-row pair with a 200,000-row pair of the same shape."""

from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path

from xlsx_build import DECL, NS, REL, STYLES

ROWS = 200_000
HEADER = ["Code", "Supplier", "Qty", "Price", "Amount"]


def _write(path: Path, keys: list[int], edit: Callable[[int, list[str]], list[str]] | None = None) -> Path:
    """Header plus one row per key: code, supplier, qty, price, a formula; ``edit`` may alter a row."""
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
            f'<Relationship Id="rId2" Type="{REL}/styles" Target="styles.xml"/></Relationships>',
        )
        z.writestr("xl/styles.xml", STYLES)
        n = len(keys) + 1
        with z.open("xl/worksheets/sheet1.xml", "w") as f:
            f.write((DECL + f'<worksheet {NS}><dimension ref="A1:E{n}"/><sheetData><row r="1">').encode())
            f.write(
                "".join(
                    f'<c r="{c}1" t="inlineStr"><is><t>{h}</t></is></c>'
                    for c, h in zip("ABCDE", HEADER, strict=True)
                ).encode()
            )
            f.write(b"</row>")
            for i, k in enumerate(keys):
                r = i + 2
                vals = [f"K-{k:06d}", f"تامین‌کننده {k % 300}", str(k % 97), f"{k % 13}.25"]
                if edit is not None:
                    vals = edit(k, vals)
                amount = int(vals[2]) * float(vals[3])
                f.write(
                    (
                        f'<row r="{r}"><c r="A{r}" t="inlineStr"><is><t>{vals[0]}</t></is></c>'
                        f'<c r="B{r}" t="inlineStr"><is><t>{vals[1]}</t></is></c>'
                        f'<c r="C{r}"><v>{vals[2]}</v></c><c r="D{r}"><v>{vals[3]}</v></c>'
                        f'<c r="E{r}"><f>C{r}*D{r}</f><v>{amount}</v></c></row>'
                    ).encode()
                )
            f.write(b"</sheetData></worksheet>")
    return path


_CHILD = r"""
import json, resource, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_x4_memory import scenario
from desk.xlsx.diff import DiffLimits, diff
n, kind, tmp = int(sys.argv[2]), sys.argv[3], Path(sys.argv[4])
before, after = scenario(n, kind, tmp)
t = time.perf_counter()
r = diff(before, after, limits=DiffLimits(memory_rows=2_000))
secs = time.perf_counter() - t
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
rss = rss if sys.platform == "darwin" else rss * 1024
al = r.alignments[0]
print(json.dumps({
    "rss": rss, "secs": secs, "mode": al.mode, "added": al.rows_added, "removed": al.rows_removed,
    "moved": al.rows_moved, "spilled": r.stats.rows_spilled, "cells_read": r.stats.cells_read,
    "direct": sorted([c.row_key["col_a"], c.address.cell[0]] for c in r.direct),
    "ripple": sorted({c.row_key["col_a"] for c in r.ripple}),
    "added_cells": len(r.added), "removed_cells": len(r.removed), "changes": len(r.changes),
    "looks": [c.lookalike.kind for c in r.changes if c.lookalike],
}))
"""

EDITS = {50_000: 2, 150_000: 1, 199_999: 3}


def scenario(n: int, kind: str, tmp: Path) -> tuple[Path, Path]:
    keys = list(range(1, n + 1))
    before = _write(tmp / f"before{n}{kind}.xlsx", keys)
    if kind == "resort":
        return before, _write(tmp / f"after{n}{kind}.xlsx", list(reversed(keys)))
    # one row inserted near the top (every later row moves down), edits, one appended row
    edits = {k * n // ROWS: col for k, col in EDITS.items()}

    def edit(k: int, vals: list[str]) -> list[str]:
        if k in edits:
            vals = list(vals)
            vals[edits[k]] = {2: "7", 1: vals[1].replace("ی", "ي"), 3: "99.5"}[edits[k]]
        return vals

    return before, _write(tmp / f"after{n}{kind}.xlsx", [*keys[:10], 900_001, *keys[10:], 900_002], edit)


def _run(n: int, kind: str, tmp: Path) -> dict:
    here = str(Path(__file__).resolve().parent)
    out = subprocess.run(
        [sys.executable, "-c", _CHILD, here, str(n), kind, str(tmp)],
        capture_output=True,
        text=True,
        timeout=600,
        check=True,
    )
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_200k_row_pair_with_insert_edits_and_append_in_flat_memory(tmp_path: Path) -> None:
    small = _run(ROWS // 10, "insert", tmp_path)
    big = _run(ROWS, "insert", tmp_path)
    assert big["mode"] == "keyed" and big["cells_read"] == 2 * 5 * (ROWS + 1) + 10
    assert (big["added"], big["removed"], big["moved"]) == (2, 0, ROWS - 10)
    assert big["direct"] == [["K-050000", "C"], ["K-150000", "B"], ["K-199999", "D"]]
    assert big["ripple"] == ["K-050000", "K-199999"]  # their Amount cached values moved
    assert (big["added_cells"], big["removed_cells"]) == (10, 0)
    assert big["looks"] == ["arabic_persian_letters"]  # ی -> ي in K-150000
    assert big["spilled"] == 0
    # flat in rows: ten times the rows, (almost) the same peak; and small in absolute terms
    MiB = 1024 * 1024
    assert big["rss"] < small["rss"] + 24 * MiB, (small["rss"] / MiB, big["rss"] / MiB)
    assert big["rss"] < 300 * MiB
    print(
        f"200k rows: {big['secs']:.1f}s, peak RSS {big['rss'] / MiB:.0f} MiB (20k: {small['rss'] / MiB:.0f})"
    )


def test_full_resort_spills_to_disk_and_memory_stays_flat(tmp_path: Path) -> None:
    n = 40_000
    small = _run(n // 10, "resort", tmp_path)
    big = _run(n, "resort", tmp_path)
    assert big["changes"] == 0 and big["moved"] >= n - 1
    assert big["spilled"] > n // 2
    MiB = 1024 * 1024
    assert big["rss"] < small["rss"] + 24 * MiB, (small["rss"] / MiB, big["rss"] / MiB)
