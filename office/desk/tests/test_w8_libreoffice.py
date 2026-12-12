"""W8 acceptance on a real LibreOffice (marker ``container``): every T1 scenario recalculated for real,
and the 50-row append on the 1,200-row workbook within 30 seconds.

Skipped when ``soffice`` is absent or cannot run here (for example inside the macOS sandbox): a probe
recalculation decides. Aspose.Cells is not installed on this machine, so the second engine is recorded
as unavailable. Figures are synthetic (data kind: synthetic).
"""

from __future__ import annotations

import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter
from w8_util import (
    FIXED_CLOCK,
    REPORT_SCENARIOS,
    base_files,
    compare_report,
    dependent_values,
    expected_values,
    models,
    scenario,
)
from x3_util import simple_book

from desk.model.impact import ChangeImpactAnalyzer
from desk.types import NumberValue, Op, ReasonCode
from desk.xlsx.recalc import AsposeRecalculator, LibreOfficeRecalculator, find_soffice, same_value

pytestmark = pytest.mark.container
OPS = TypeAdapter(list[Op])
EVIDENCE = [{"kind": "instruction", "work_item_id": "itm_fixture_scenario"}]


@pytest.fixture(scope="module")
def lo(tmp_path_factory: pytest.TempPathFactory) -> LibreOfficeRecalculator:
    if find_soffice() is None:
        pytest.skip("LibreOffice (soffice) not installed")
    base = tmp_path_factory.mktemp("w8probe")
    probe = simple_book(base / "probe.xlsx", {"A1": (1, None), "A2": (2, "A1*2")})
    r = LibreOfficeRecalculator()
    try:
        r.recalculate([probe], probe, timeout_s=90)
    except Exception as exc:
        pytest.skip(f"LibreOffice is installed but cannot run here (sandboxed?): {exc}")
    return r


def _analyzer(lo: LibreOfficeRecalculator, **kw: Any) -> ChangeImpactAnalyzer:
    return ChangeImpactAnalyzer([lo, AsposeRecalculator(licence=None)], clock=lambda: FIXED_CLOCK, **kw)


@pytest.mark.parametrize("sid", REPORT_SCENARIOS)
def test_scenario_report_matches_the_manifest_on_libreoffice(lo: LibreOfficeRecalculator, sid: str) -> None:
    ops = OPS.validate_python(scenario(sid)["ops"])
    res = _analyzer(lo).analyze_detailed(ops, base_files(), models(), "dsk_fixture", f"cs_{sid.lower()}")
    assert compare_report(res.report, sid) == {}
    assert list(res.report.engines) == ["libreoffice"] and res.engines_unavailable.keys() == {"aspose"}
    # LibreOffice's before and after values equal the generator's (within X3's tolerance)
    got, exp = dependent_values(res.report), expected_values(sid)
    for k, e in exp.items():
        (v,) = got[k].values
        for side in ("before", "after"):
            want = e["values"][0][side]
            if want["type"] == "number":
                assert same_value(
                    getattr(v, side), NumberValue(type="number", value=Decimal(want["value"]))
                ), (
                    k,
                    side,
                )


def _fifty_rows() -> list[Any]:
    rows = []
    for i in range(50):
        rows.append(
            {
                "po_no": {"value": "PO-2025-0306", "evidence": EVIDENCE},
                "line_no": {"value": 2 + i, "evidence": EVIDENCE},
                "item_code": {"value": "ITM-0042", "evidence": EVIDENCE},
                "supplier": {"value": "SUP-015", "evidence": EVIDENCE},
                "quantity": {"value": 1 + i, "evidence": EVIDENCE},
                "unit_price": {"value": "125", "evidence": EVIDENCE},
                "currency": {"value": "USD", "evidence": EVIDENCE},
            }
        )
    return OPS.validate_python(
        [{"op": "append_rows", "file_id": "fil_purchases", "table": "po_lines", "rows": rows}]
    )


def test_fifty_row_append_on_the_1200_row_workbook_within_30_seconds(
    lo: LibreOfficeRecalculator, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    an = _analyzer(lo, work_root=tmp_path)
    started = time.monotonic()
    res = an.analyze_detailed(_fifty_rows(), base_files(), models(), "dsk_fixture", "cs_perf")
    elapsed = time.monotonic() - started
    with capsys.disabled():
        print(f"\nW8 50-row append: {elapsed:.2f} s (one LibreOffice engine); steps {res.timings}")
    assert elapsed < 30.0
    r = res.report
    assert r.summary.direct_cells == 350  # 50 rows x 7 input columns
    lines = next(g for g in r.dependents if g.sheet == "PO_Lines")
    assert lines.count == 150  # Amount, FX rate and Amount_AED filled down into 50 rows
    moved = {(g.sheet, c.cell) for g in r.dependents for c in g.cells if c.moved}
    assert ("Summary", "C35") in moved and ("Dashboard", "B2") in moved
    cov = next(x for x in r.formula_integrity if x.check == "aggregation_covers_rows")
    assert not cov.ok and res.integrity_counts["aggregation_covers_rows"] == 294  # Logistics SUMPRODUCTs
    assert {x.check: x.ok for x in r.formula_integrity}["no_new_error_value"]
    assert any(x.code == ReasonCode.aggregation_not_covering for x in r.reasons)
    assert list(tmp_path.iterdir()) == []  # temporary copies removed
