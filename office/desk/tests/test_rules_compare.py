"""W2 compare on the T1 manifest scenarios: pre-existing faults are told apart from new ones.

The "after" workbook of each scenario is the base workbook with the scenario's moved values applied
(input cells and the generator's recalculated formula values), so these tests do not depend on W8.
Figures are synthetic (data kind: synthetic).
"""

from __future__ import annotations

from decimal import Decimal
from functools import cache
from typing import Any

import pytest
from rules_helpers import MemorySource, base_source, manifest, model, scenario, scenario_after

from desk.interfaces import RecalcResult, RuleResult
from desk.model.rules import RuleEngine, violation_identity
from desk.types import NumberValue, RuleViolation, Support, TextValue

SCENARIOS_WITH_REPORTS = ["S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08", "S10"]

# Differences from the manifest that come from the frozen rule shapes, not from evaluation (CHANGES.md):
KNOWN_NEW = {
    # R25 in T1 means "line currency == the supplier's currency"; UnitConsistencyRule cannot say which
    # table holds the expected currency (proposed: selector_lookup).
    "S03": ({"rul_r25"}, set()),
    # R57 in T1 tests only Type=INV ledger rows; ReferentialRule has no row filter (proposed: where), so
    # the appended payment's reference (not an invoice number) is reported.
    "S07": (set(), {"rul_r57"}),
}


def _fixed_rules() -> list[Any]:
    """The model's rules with the T1 R1C1 defect of rul_u09 corrected to X1's R1C1 (see test_rules_t1)."""
    out = []
    for r in model("en").rules:
        if r.id == "rul_u09":
            r = r.model_copy(
                update={"formula_r1c1": '=IF(RC[-2]="INV",INDEX(Invoices!C10,MATCH(RC[-1],Invoices!C1,0)),0)'}
            )
        out.append(r)
    return out


@cache
def before() -> list[RuleResult]:
    m = model("en")
    return RuleEngine().check_all(_fixed_rules(), {"fil_purchases": base_source()}, m)


def _compare(sid: str):
    m = model("en")
    engine = RuleEngine()
    after = engine.check_all(
        _fixed_rules(), {"fil_purchases": scenario_after(sid)}, m, previous={"fil_purchases": base_source()}
    )
    return engine.compare(_fixed_rules(), before(), after), after


@pytest.mark.parametrize("sid", SCENARIOS_WITH_REPORTS)
def test_scenarios_split_new_from_pre_existing(sid: str) -> None:
    rr, _ = _compare(sid)
    exp = scenario(sid)["impact_report"]["rules"]
    missing, extra = KNOWN_NEW.get(sid, (set(), set()))
    exp_new = {o["rule_id"] for o in exp["newly_violated"]} - missing
    assert {o.rule_id for o in rr.newly_violated} == exp_new | extra
    assert {o.rule_id for o in rr.pre_existing} == {o["rule_id"] for o in exp["pre_existing"]}
    assert not rr.newly_satisfied
    # every rule lands somewhere; held rules have no violations
    seen = (
        {o.rule_id for o in rr.held}
        | {o.rule_id for o in rr.newly_violated}
        | {o.rule_id for o in rr.pre_existing}
    )
    assert seen == {r.id for r in model("en").rules}
    assert all(not o.violations for o in rr.held)
    # pre-existing violations are exactly the base exceptions (same count per rule)
    for o in rr.pre_existing:
        exp_o = next(e for e in exp["pre_existing"] if e["rule_id"] == o.rule_id)
        assert len(o.violations) == len(exp_o["violations"]), (sid, o.rule_id)


def _new(sid: str, rule_id: str) -> list[RuleViolation]:
    rr, _ = _compare(sid)
    return next(o for o in rr.newly_violated if o.rule_id == rule_id).violations


def test_s02_total_ten_times_is_new_on_the_appended_row() -> None:
    (v,) = _new("S02", "rul_r10")
    assert v.row_key == {"inv_no": "SI-25-9001"} and v.row == 291 and v.cells[0].cell == "H291"
    (s,) = _new("S02", "rul_r23")
    assert s.table_id == "summary" and s.row_key == {"code": "SUP-013"}


def test_s03_unknown_supplier_and_check_cell() -> None:
    (r,) = _new("S03", "rul_r53")
    assert r.row == 1212 and r.actual == TextValue(type="text", value="SUP-099")
    (c,) = _new("S03", "rul_r30")
    assert c.cells[0].cell == "C37" and c.expected == NumberValue(type="number", value=Decimal(0))
    (x,) = _new("S03", "rul_r24")
    assert x.row == 1212 and len(x.cells) == 2  # the line's supplier and the PO's supplier cell


def test_s05_backward_status_transition() -> None:
    (v,) = _new("S05", "rul_r85")
    assert v.row_key == {"po_no": "PO-2025-0240"}
    assert v.detail.params == {"from_state": "Received", "to_state": "Ordered"}


def test_s06_new_coverage_exception_keeps_the_old_one_pre_existing() -> None:
    rr, _ = _compare("S06")
    (new,) = next(o for o in rr.newly_violated if o.rule_id == "rul_r32").violations
    (old,) = next(o for o in rr.pre_existing if o.rule_id == "rul_r32").violations
    assert new.row == 296 and old.row == 295


def test_s07_running_balance_restart() -> None:
    (v,) = _new("S07", "rul_r20")
    assert v.row == 587 and v.cells[0].cell == "H587"
    assert v.actual.value == Decimal("-1000")


def test_s08_reused_number_is_new_for_both_rows_and_seeded_duplicate_stays() -> None:
    rr, _ = _compare("S08")
    new = next(o for o in rr.newly_violated if o.rule_id == "rul_r41").violations
    assert sorted(v.row for v in new) == [7, 291]
    old = next(o for o in rr.pre_existing if o.rule_id == "rul_r41").violations
    assert sorted(v.row for v in old) == [5, 224]


def test_effects_follow_the_contract_threshold() -> None:
    rr, _ = _compare("S03")
    effects = {o.rule_id: o.effect for o in rr.newly_violated}
    assert effects == {"rul_r24": "warns", "rul_r30": "warns", "rul_r53": "warns"}  # 100% support
    rr2, _ = _compare("S02")
    # rul_r10 (283/289) and rul_r23 (29/30) are below 99% support: no effect (T1 says warns, see CHANGES.md)
    assert {o.rule_id: o.effect for o in rr2.newly_violated} == {"rul_r10": "none", "rul_r23": "none"}
    assert all(o.effect == "none" for o in rr2.pre_existing)


def test_refused_scenarios_have_no_report() -> None:
    refused = [s["id"] for s in manifest()["scenarios"] if s["outcome"] != "impact_report"]
    assert refused == ["S09", "S11", "S12"]


def test_recalc_result_values_override_cached_values() -> None:
    """S03 through RecalcResult: inputs patched in the source, formula values from the engine result."""
    s = scenario("S03")
    inputs = {
        (d["address"]["sheet"], d["address"]["cell"]): (_plain(d["after"]), None)
        for d in s["impact_report"]["direct"]
    }
    src = base_source().with_changes(inputs)
    values = {
        ("fil_purchases", mv["sheet"], mv["cell"]): NumberValue(
            type="number", value=Decimal(repr(mv["after"]))
        )
        for mv in s["values_moved"]
        if mv["workbook"] == "Purchases.xlsx" and mv["formula"] and isinstance(mv["after"], int | float)
    }
    recalc = RecalcResult(engine="libreoffice", version="test", values=values)
    m = model("en")
    rule = next(r for r in m.rules if r.id == "rul_r30")
    engine = RuleEngine()
    assert engine.check(rule, {"fil_purchases": src}, m).ok  # cached C37 still 0
    res = engine.check(rule, {"fil_purchases": src}, m, values=recalc)
    assert not res.ok and res.violations[0].cells[0].cell == "C37"
    # an uncomputed cell is unknown: the check cell is not tested
    unk = RecalcResult(
        engine="libreoffice",
        version="t",
        values={},
        uncomputed=frozenset({("fil_purchases", "Summary", "C37")}),
    )
    res = engine.check(rule, {"fil_purchases": src}, m, values=unk)
    assert res.ok and res.support.tested == 0


def _plain(cv: dict[str, Any]) -> Any:
    if cv["type"] == "number":
        return Decimal(cv["value"])
    if cv["type"] == "empty":
        return None
    return cv["value"]


# ---------------------------------------------------------------------------
# compare on hand-made results
# ---------------------------------------------------------------------------


def _v(row: int, key: str | None, col: str = "A", value: str = "x") -> RuleViolation:
    return RuleViolation(
        table_id="t",
        row_key={"k": key} if key else None,
        row=row,
        cells=[{"sheet": "S", "cell": f"{col}{row}"}],
        actual=TextValue(type="text", value=value),
    )


def _res(rid: str, *vs: RuleViolation, tested: int = 10) -> RuleResult:
    return RuleResult(
        rule_id=rid, ok=not vs, support=Support(held=tested - len(vs), tested=tested), violations=vs
    )


def _rule(rid: str, status: str = "inferred", held: int = 100, tested: int = 100) -> Any:
    base = next(r for r in model("en").rules if r.kind == "unique")
    return base.model_copy(update={"id": rid, "status": status, "support": Support(held=held, tested=tested)})


def test_identity_ignores_values_and_row_shift_of_keyed_rows() -> None:
    a, b = _v(5, "K1", value="old"), _v(9, "K1", value="new")
    assert violation_identity(a) == violation_identity(b)
    assert violation_identity(_v(5, None)) != violation_identity(_v(6, None))
    assert violation_identity(_v(5, "كد")) == violation_identity(_v(5, "کد"))  # folded key


def test_compare_categories_and_multiset() -> None:
    engine = RuleEngine()
    rules = [_rule("rul_a"), _rule("rul_b"), _rule("rul_c"), _rule("rul_d"), _rule("rul_e")]
    before = [
        _res("rul_a"),
        _res("rul_b", _v(5, "K")),
        _res("rul_c", _v(5, "D"), _v(6, "D")),
        _res("rul_d", _v(5, "X"), _v(6, "Y")),
        _res("rul_e", _v(5, "Z")),
    ]
    after = [
        _res("rul_a"),
        _res("rul_b"),  # repaired
        _res("rul_c", _v(5, "D"), _v(6, "D"), _v(9, "D")),  # third duplicate is new
        _res("rul_d", _v(6, "Y")),  # partly repaired
        _res("rul_e", _v(5, "Z"), _v(7, "W")),  # old stays, new added
    ]
    rr = engine.compare(rules, before, after)
    assert [o.rule_id for o in rr.held] == ["rul_a"]
    assert [o.rule_id for o in rr.newly_satisfied] == ["rul_b"]
    assert sorted(o.rule_id for o in rr.newly_violated) == ["rul_c", "rul_e"]
    assert sorted(o.rule_id for o in rr.pre_existing) == ["rul_c", "rul_d", "rul_e"]
    c_new = next(o for o in rr.newly_violated if o.rule_id == "rul_c")
    assert [v.row for v in c_new.violations] == [9]
    assert c_new.support_before.tested == 10


def test_effects() -> None:
    engine = RuleEngine()
    rules = [
        _rule("rul_c", "confirmed", 50, 100),
        _rule("rul_i", "inferred", 99, 100),
        _rule("rul_l", "inferred", 98, 100),
        _rule("rul_w", "waived"),
        _rule("rul_r", "rejected"),
    ]
    before = [_res(r.id) for r in rules]
    after = [_res(r.id, _v(3, "N")) for r in rules]
    eff = {o.rule_id: o.effect for o in engine.compare(rules, before, after).newly_violated}
    assert eff == {"rul_c": "blocks", "rul_i": "warns", "rul_l": "none", "rul_w": "none", "rul_r": "none"}


def test_rule_new_in_after_has_all_violations_new() -> None:
    rr = RuleEngine().compare([_rule("rul_n")], [], [_res("rul_n", _v(3, "N"))])
    (o,) = rr.newly_violated
    assert o.support_before is None and len(o.violations) == 1


def test_compare_on_a_small_append() -> None:
    """End to end on a tiny sheet: a duplicate appended next to an existing duplicate."""
    from test_rules_grammar import _mini_model
    from test_rules_grammar import _rule as mk

    from desk.model.rules import load_rule
    from desk.types import ColumnType

    cols = [("k", "A", ColumnType.identifier), ("a", "B", ColumnType.amount)]
    m = _mini_model(cols)
    rule = load_rule(mk(kind="unique", table_id="t", columns=["k"], match="match_key"), m).rule
    base = MemorySource.from_rows("S", [["k", "a"], ["A-1", 1], ["A-1", 2], ["B-1", 3]])
    after = base.with_changes({("S", "A5"): ("B-١", None), ("S", "B5"): (4, None)})  # Arabic-Indic digit
    engine = RuleEngine()
    rr = engine.compare(
        [rule],
        engine.check_all([rule], {"fil_purchases": base}, m),
        engine.check_all([rule], {"fil_purchases": after}, m),
    )
    (new,) = rr.newly_violated
    assert sorted(v.row for v in new.violations) == [4, 5]
    (old,) = rr.pre_existing
    assert sorted(v.row for v in old.violations) == [2, 3]
