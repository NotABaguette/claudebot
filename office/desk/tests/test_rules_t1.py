"""W2 acceptance on the T1 purchases fixture: every seeded fault under the right rule and rows, in the
English, Persian (RTL, Jalali, Persian digits) and Arabic (Hijri, Arabic-Indic digits) workbooks.

Figures here are computed on synthetic fixtures (data kind: synthetic); they test code, not accuracy.
"""

from __future__ import annotations

import json
from functools import cache

import pytest
from rules_helpers import FIXTURES, MemorySource, base_source, manifest, model

from desk.model.rules import RuleEngine, RuleSourceMissing, load_rule
from desk.types import (
    FormulaUniformityRule,
    ReferentialRule,
    RuleViolation,
    TotalCoverageRule,
    WorkbookModel,
)
from desk.xlsx.reader import as_cell_source

VARIANTS = ["en", "fa", "ar"]
ROW_KINDS = {
    "row_arithmetic", "running_balance", "unique", "sequence", "referential", "date_order", "status_domain",
    "status_transition", "unit_consistency", "formula_uniformity", "total_coverage", "required",
}  # fmt: skip

# Rules whose support in the manifest cannot be reproduced from the frozen rule shape (see CHANGES.md):
KNOWN_SUPPORT_DIFFERENCES = {
    "rul_u09": "T1 defect: expected formula_r1c1 converts the whole-column refs $J:$J/$A:$A wrongly",
    "rul_r57": "T1 tests only Type=INV rows; ReferentialRule has no row filter, all 585 rows are tested",
    "rul_r85": "status transitions need the previous version (tested in test_status_transitions_history)",
    "rul_r86": "status transitions need the previous version (tested in test_status_transitions_history)",
}


@cache
def results(variant: str) -> dict[str, object]:
    m = model(variant)
    res = RuleEngine().check_all(m.rules, {m.file.file_id: base_source(variant)}, m)
    return {r.rule_id: r for r in res}


def _cell(where: str) -> tuple[str, str]:
    sheet, cell = where.rsplit("!", 1)
    return sheet.strip("'"), cell


def _cells(v: RuleViolation) -> set[tuple[str, str]]:
    return {(c.sheet, c.cell) for c in v.cells}


@pytest.mark.parametrize("variant", VARIANTS)
def test_every_seeded_fault_is_found_under_its_rule_and_rows(variant: str) -> None:
    res = results(variant)
    checked = 0
    for fault in manifest()["faults"]:
        rule_ids = [c.split()[0] for c in fault["caught_by"] if c.startswith("rul_")]
        if not rule_ids:
            continue  # F8 (INDIRECT) is a model item, not a rule: see test_indirect_is_never_guessed
        if fault["id"] == "note":
            assert res["rul_r30"].ok  # the check cell holds in the base version
            continue
        for rid in rule_ids:
            assert res[rid].violations, (fault["id"], rid)
        for where in fault["where"]:
            sheet, cell = _cell(where[variant])
            if fault["id"] == "F7" and cell.startswith("F"):
                continue  # the #N/A in GL_Account is the lookup's symptom, caught via D7
            hits = [rid for rid in rule_ids if any((sheet, cell) in _cells(v) for v in res[rid].violations)]
            assert hits, (fault["id"], sheet, cell)
            checked += 1
    assert checked >= 12


@pytest.mark.parametrize("variant", VARIANTS)
def test_seeded_fault_details(variant: str) -> None:
    res = results(variant)
    faults = {f["id"]: f for f in manifest()["faults"]}
    # F1: six invoices whose Total is not Net + VAT, keyed by invoice number, with expected and actual.
    r10 = res["rul_r10"].violations
    assert sorted(v.row_key["inv_no"] for v in r10) == sorted(d["invoice"] for d in faults["F1"]["details"])
    for v, d in zip(
        sorted(r10, key=lambda v: v.row),
        sorted(faults["F1"]["details"], key=lambda d: d["invoice"]),
        strict=True,
    ):
        assert v.table_id == "invoices" and v.cells[0].cell.startswith("H")
        assert str(v.actual.value).rstrip("0").rstrip(".") == str(d["stored_total"]).rstrip("0").rstrip(".")
        assert abs(float(v.expected.value) - d["correct_total"]) < 0.006
    # F2: orphan supplier on a PO
    (v,) = res["rul_r50"].violations
    assert v.row_key == {"po_no": "PO-2025-0308"} and v.actual.value == "SUP-031"
    assert v.detail.key == "rule.referential.orphan"
    # F3: delivery before ship, both dates named
    (v,) = res["rul_r70"].violations
    assert v.row_key == {"ship_id": "SH-0013"} and [c.cell for c in v.cells] == ["D14", "E14"]
    assert v.actual.value == "2025-02-08" and v.expected.value == "2025-02-05"
    # F4: duplicate invoice number, both rows
    assert sorted(v.row for v in res["rul_r41"].violations) == [5, 224]
    assert {v.detail.params["count"] for v in res["rul_r41"].violations} == {2}
    (d,) = res["rul_r23"].violations  # its consequence: the supplier's ledger differs from Summary
    assert d.row_key == {"code": faults["F4"]["details"]["supplier"]}
    # F5: a constant typed over a calculated cell
    (u,) = res["rul_u03"].violations
    assert u.cells[0].cell == "J49" and u.detail.key == "rule.formula_uniformity.constant"
    (a,) = res["rul_r02"].violations
    assert a.row_key == {"po_no": "PO-2025-0012", "line_no": 3}
    # F6: the SUM misses the last row; the total cell is named too
    (s,) = res["rul_r32"].violations
    assert [c.cell for c in s.cells] == ["H295", "K1"] and s.detail.key == "rule.total_coverage.not_covered"
    # F7: lookalike yeh in the category key is an orphan with a lookalike note (match: exact)
    (k,) = res["rul_r58"].violations
    assert k.cells[0].cell == "D7" and k.detail.key == "rule.referential.lookalike"
    assert k.detail.params["target_value"] != k.detail.params["value"]


@pytest.mark.parametrize("variant", VARIANTS)
def test_support_and_exceptions_match_the_manifest(variant: str) -> None:
    res = results(variant)
    m = model(variant)
    for rule in m.rules:
        if rule.id in KNOWN_SUPPORT_DIFFERENCES:
            continue
        got = res[rule.id]
        assert (got.support.held, got.support.tested) == (rule.support.held, rule.support.tested), rule.id
        assert len(got.violations) == rule.exception_count, rule.id
        for exp in rule.exceptions:
            match = [v for v in got.violations if v.row == exp.row and v.table_id == exp.table_id]
            assert match, (rule.id, exp.row)
            assert {(c.sheet, c.cell) for c in exp.cells} <= _cells(match[0]), rule.id
            if exp.row_key:
                assert match[0].row_key == exp.row_key, rule.id


@pytest.mark.parametrize("variant", VARIANTS)
def test_violations_carry_table_key_row_and_cells(variant: str) -> None:
    m = model(variant)
    kinds = {r.id: r.kind for r in m.rules}
    for rid, r in results(variant).items():
        for v in r.violations:
            assert v.cells, rid
            assert all(c.file_id == m.file.file_id for c in v.cells), rid
            if kinds[rid] in ROW_KINDS:
                assert v.table_id and v.row and v.row_key, rid


def test_fixture_defect_u09_formula_r1c1() -> None:
    """The column is uniform; only the manifest's R1C1 text is wrong. With X1's R1C1 it holds."""
    m = model("en")
    rule = next(r for r in m.rules if r.id == "rul_u09")
    assert isinstance(rule, FormulaUniformityRule)
    r1c1 = {rec.formula_r1c1 for rec in base_source().cells("Payments") if rec.col == 6 and rec.row > 1}
    assert r1c1 == {'=IF(RC[-2]="INV",INDEX(Invoices!C10,MATCH(RC[-1],Invoices!C1,0)),0)'}
    fixed = rule.model_copy(update={"formula_r1c1": r1c1.pop()})
    res = RuleEngine().check(fixed, {"fil_purchases": base_source()}, m)
    assert res.ok and res.support.tested == 585


def test_status_transitions_history() -> None:
    """Six versions: no backward transition anywhere (T1 history only moves statuses forward)."""
    m = model("en")
    rules = [r for r in m.rules if r.kind == "status_transition"]
    engine = RuleEngine()
    tested = 0
    for v in range(1, 6):
        prev = as_cell_source(FIXTURES / "history" / f"Purchases.v{v}.xlsx")
        cur = as_cell_source(FIXTURES / "history" / f"Purchases.v{v + 1}.xlsx")
        for r in engine.check_all(rules, {"fil_purchases": cur}, m, previous={"fil_purchases": prev}):
            assert r.ok, (v, r.rule_id, r.violations[:2])
            tested += r.support.tested
    assert tested > 1000
    # Without a previous version nothing is tested (not a pass by default of a fake comparison).
    alone = engine.check(rules[0], {"fil_purchases": base_source()}, m)
    assert alone.ok and alone.support.tested == 0


def test_indirect_is_never_guessed() -> None:
    """F8: a total over an INDIRECT formula is reported unresolved, not assumed to cover."""
    m = model("en")
    rule = TotalCoverageRule(
        kind="total_coverage",
        id="rul_ind",
        file_ids=["fil_purchases"],
        status="inferred",
        support={"held": 0, "tested": 0},
        source={"kind": "formula"},
        template={"key": "rule.total_coverage"},
        total={"sheet": "Summary", "cell": "C3"},
        table_id="fx",
        column_id="rate_aed",
        function="sum",
    )
    res = RuleEngine().check(rule, {"fil_purchases": base_source()}, m)
    (v,) = res.violations
    assert v.detail.key == "rule.total_coverage.unresolved" and v.cells[0].cell == "C3"


@cache
def logistics_model() -> WorkbookModel:
    data = json.loads((FIXTURES / "expected" / "model_logistics.json").read_text(encoding="utf-8"))
    return WorkbookModel.model_validate(data)


def _cross_rule() -> ReferentialRule:
    return ReferentialRule(
        kind="referential",
        id="rul_x1",
        file_ids=["fil_logistics", "fil_purchases"],
        status="inferred",
        support={"held": 0, "tested": 0},
        source={"kind": "link"},
        template={"key": "rule.referential"},
        table_id="freight",
        columns=["ship_id"],
        target={"file_id": "fil_purchases", "table_id": "shipments", "column_ids": ["ship_id"]},
        match="match_key",
    )


def test_cross_workbook_referential_rule() -> None:
    lm = logistics_model()
    logistics = MemorySource.load(as_cell_source(FIXTURES / "Logistics.xlsx"))
    rule = load_rule(_cross_rule(), lm, {"fil_purchases": model("en")}).rule
    engine = RuleEngine()
    sources = {"fil_logistics": logistics, "fil_purchases": base_source()}
    res = engine.check(rule, sources, lm, models={"fil_purchases": model("en")})
    assert res.ok and res.support.tested == 294
    broken = logistics.with_changes({("Freight", "A2"): ("SH-9999", None)})
    res = engine.check(rule, {**sources, "fil_logistics": broken}, lm, models={"fil_purchases": model("en")})
    (v,) = res.violations
    assert v.row_key == {"ship_id": "SH-9999"} and v.cells[0].file_id == "fil_logistics"
    assert v.cells[0].sheet == "Freight" and v.cells[0].cell == "A2"
    # Persian digits in the referencing key still match under match_key
    fa_digits = logistics.with_changes({("Freight", "A2"): ("SH-۰۰۰۱", None)})
    res = engine.check(
        rule, {**sources, "fil_logistics": fa_digits}, lm, models={"fil_purchases": model("en")}
    )
    assert res.ok


def test_cross_workbook_needs_the_linked_model_and_source() -> None:
    lm = logistics_model()
    with pytest.raises(RuleSourceMissing):
        load_rule(_cross_rule(), lm)
    logistics = MemorySource.load(as_cell_source(FIXTURES / "Logistics.xlsx"))
    with pytest.raises(RuleSourceMissing) as e:
        RuleEngine().check(
            _cross_rule(), {"fil_logistics": logistics}, lm, models={"fil_purchases": model("en")}
        )
    assert e.value.code == "missing_source" and e.value.rule_id == "rul_x1"


def test_reads_each_sheet_once_for_all_rules() -> None:
    m = model("en")
    src = MemorySource.load(as_cell_source(FIXTURES / "Purchases.xlsx"))
    RuleEngine().check_all(m.rules, {"fil_purchases": src}, m)
    assert src.reads and max(src.reads.values()) == 1
