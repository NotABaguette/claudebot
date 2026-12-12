"""W8 impact analysis on the T1 manifest scenarios, without a real calculation engine.

The engine here is ``FixtureEngine`` (tests/w8_util.py): cached values for the base set, the T1
generator's values for the patched set. Resolve, patch, hygiene, graph, diff, rules, integrity and the
report are the real code. The same acceptance runs on real LibreOffice in test_w8_libreoffice.py.
Figures are synthetic (data kind: synthetic); they test code, not accuracy.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter
from w8_util import (
    FIXED_CLOCK,
    REFUSED_SCENARIOS,
    REPORT_SCENARIOS,
    FixtureEngine,
    UnavailableEngine,
    base_files,
    compare_report,
    dependent_values,
    expected_values,
    models,
    scenario,
)
from xlsx_build import edit

from desk.interfaces import ImpactAnalyzer
from desk.model import impact as impact_mod
from desk.model.impact import (
    ChangeImpactAnalyzer,
    ImpactError,
    ImpactLimitExceeded,
    ImpactLimits,
    ImpactRefused,
)
from desk.types import (
    ErrorValue,
    ExcelError,
    HygieneResult,
    ImpactReport,
    NumberValue,
    Op,
    Reason,
    ReasonCode,
    TextValue,
)
from desk.xlsx.recalc import AsposeRecalculator, RecalcError, same_value

OPS = TypeAdapter(list[Op])


def ops_of(sid: str) -> list[Any]:
    return OPS.validate_python(scenario(sid)["ops"])


def analyzer(sid: str | None, *extra: Any, **kw: Any) -> ChangeImpactAnalyzer:
    engines = [FixtureEngine(sid), *extra] if extra else [FixtureEngine(sid), UnavailableEngine()]
    return ChangeImpactAnalyzer(engines, clock=lambda: FIXED_CLOCK, **kw)


def run(sid: str, *extra: Any, **kw: Any) -> Any:
    an = analyzer(sid, *extra, **kw)
    return an.analyze_detailed(ops_of(sid), base_files(), models(), "dsk_fixture", f"cs_{sid.lower()}")


_CACHE: dict[str, Any] = {}


def cached_run(sid: str) -> Any:
    if sid not in _CACHE:
        _CACHE[sid] = run(sid)
    return _CACHE[sid]


# ---------------------------------------------------------------------------
# acceptance: every T1 scenario
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("sid", REPORT_SCENARIOS)
def test_scenario_report_matches_the_manifest(sid: str) -> None:
    res = cached_run(sid)
    assert compare_report(res.report, sid) == {}
    ImpactReport.model_validate_json(res.report.model_dump_json())  # contract round trip


@pytest.mark.parametrize("sid", ["S01", "S04", "S10"])
def test_dependent_before_values_are_the_base_values(sid: str) -> None:
    got, exp = dependent_values(cached_run(sid).report), expected_values(sid)
    assert set(got) == set(exp)
    for k, e in exp.items():
        (v,) = got[k].values
        assert v.source == "libreoffice"
        before = e["values"][0]["before"]
        if before["type"] == "number":
            assert same_value(v.before, NumberValue(type="number", value=Decimal(before["value"]))), k
        assert got[k].moved == e["moved"], k
        assert got[k].engines_agree


def test_s01_appended_line_moves_summary_balance_and_logistics() -> None:
    r = cached_run("S01").report
    moved = {(g.file_id, g.sheet, c.cell) for g in r.dependents for c in g.cells if c.moved}
    assert ("fil_purchases", "Summary", "C35") in moved  # Summary total
    assert ("fil_purchases", "Summary", "F19") in moved  # the supplier's open commitment (balance)
    assert ("fil_logistics", "Dashboard", "B2") in moved  # the linked workbook's cell
    dash = next(g for g in r.dependents if g.file_id == "fil_logistics")
    assert dash.workbook_name == "Logistics.xlsx" and dash.cells[0].formula == "=[1]Summary!$C$35"
    assert r.linked_files[0].file_id == "fil_logistics" and r.summary.files_affected == 2


def test_s02_factor_of_ten_is_a_new_row_arithmetic_violation() -> None:
    r = cached_run("S02").report
    o = next(o for o in r.rules.newly_violated if o.rule_id == "rul_r10")
    assert [v.row_key for v in o.violations] == [{"inv_no": "SI-25-9001"}]
    assert any(p.rule_id == "rul_r10" for p in r.rules.pre_existing)  # the seeded faults stay pre-existing


def test_s03_unknown_supplier_is_a_new_referential_violation() -> None:
    r = cached_run("S03").report
    o = next(o for o in r.rules.newly_violated if o.rule_id == "rul_r53")
    assert o.kind == "referential" and o.effect == "warns" and len(o.violations) == 1


def test_pre_existing_faults_are_not_new() -> None:
    r = cached_run("S01").report
    pre = {o.rule_id for o in r.rules.pre_existing}
    assert pre == {
        "rul_r02",
        "rul_r10",
        "rul_r23",
        "rul_r32",
        "rul_r41",
        "rul_r50",
        "rul_r58",
        "rul_r70",
        "rul_u03",
    }
    assert not r.rules.newly_violated and not r.blocking


def test_s06_short_sum_range_is_flagged_for_coverage() -> None:
    r = cached_run("S06").report
    cov = next(x for x in r.formula_integrity if x.check == "aggregation_covers_rows")
    assert not cov.ok
    k1 = next(i for i in cov.issues if (i.address.sheet, i.address.cell) == ("Shipments", "K1"))
    assert k1.detail.params == {"range": "Shipments!H2:H294", "appended_row": 296, "formula": "=SUM(H2:H294)"}
    assert any(x.code == ReasonCode.aggregation_not_covering for x in r.reasons)
    assert any(o.rule_id == "rul_r32" for o in r.rules.newly_violated)  # and the coverage rule sees it too


def test_s04_change_reaching_indirect_is_unresolved() -> None:
    r = cached_run("S04").report
    (u,) = r.unresolved
    assert u.item.id == "summary_c3" and u.item.kind == "indirect"
    assert [(a.sheet, a.cell) for a in u.reached_from] == [("FX", "B3")]
    assert any(x.code == ReasonCode.unresolved_reached for x in r.reasons)
    assert r.summary.unresolved == 1


def test_s01_does_not_reach_the_indirect_cell() -> None:
    assert cached_run("S01").report.unresolved == []


@pytest.mark.parametrize(("sid", "code"), sorted(REFUSED_SCENARIOS.items()))
def test_refused_scenarios_raise_with_the_resolver_issues(sid: str, code: str) -> None:
    with pytest.raises(ImpactRefused) as ei:
        run(sid)
    assert [i.code for i in ei.value.issues] == [code]
    expected = scenario(sid)["op_resolution"]["issues"]
    assert [i.code for i in ei.value.issues] == [i["code"] for i in expected]


def test_report_groups_dependents_by_workbook_and_sheet_with_moved_first() -> None:
    r = cached_run("S04").report
    keys = [(g.workbook_name, g.sheet) for g in r.dependents]
    assert keys == sorted(set(keys), key=keys.index)  # one group per sheet
    for g in r.dependents:
        assert g.count == len(g.cells) and not g.truncated
        flags = [c.moved for c in g.cells]
        assert flags == sorted(flags, reverse=True)  # moved cells first
    lines = next(g for g in r.dependents if g.sheet == "PO_Lines")
    c = next(c for c in lines.cells if c.cell.startswith("J"))
    assert c.table_id == "po_lines" and c.column_id == "amount_aed" and c.row_key


# ---------------------------------------------------------------------------
# engines
# ---------------------------------------------------------------------------


def test_second_engine_unavailable_is_recorded_never_pretended() -> None:
    aspose = AsposeRecalculator(licence=None)  # no licence and no library here: unavailable
    res = run("S01", aspose)
    r = res.report
    assert set(r.engines) == {"libreoffice"}
    assert res.engines_run == ("libreoffice",) and "aspose" in res.engines_unavailable
    warn = [x for x in r.reasons if x.code == ReasonCode.recalc_failed]
    assert [(x.params["engine"], x.params["cause"]) for x in warn] == [("aspose", "unavailable")]
    for g in r.dependents:
        for c in g.cells:
            assert [v.source for v in c.values] == ["libreoffice"] and c.engines_agree
    assert not r.blocking


def test_no_engine_at_all_raises() -> None:
    an = ChangeImpactAnalyzer([UnavailableEngine()], clock=lambda: FIXED_CLOCK)
    with pytest.raises(ImpactError) as ei:
        an.analyze(ops_of("S01"), base_files(), models(), "dsk_fixture")
    assert ei.value.reason.params["cause"] == "no_engine"


def test_two_engines_disagreeing_send_cells_to_a_person() -> None:
    # the second "engine" returns the files' cached values only: stale wherever the change moves a value
    res = run("S01", FixtureEngine(None, engine="aspose"))
    r = res.report
    assert set(r.engines) == {"libreoffice", "aspose"}
    moved = {(g.file_id, g.sheet, c.cell) for g in r.dependents for c in g.cells if c.moved}
    dis = {(d.address.file_id, d.address.sheet, d.address.cell) for d in r.engine_disagreements}
    assert dis == moved and r.summary.engine_disagreements == len(moved) == 11
    for g in r.dependents:
        for c in g.cells:
            assert [v.source for v in c.values] == ["libreoffice", "aspose"]
            assert c.engines_agree == ((g.file_id, g.sheet, c.cell) not in moved)
    d = r.engine_disagreements[0]
    assert [v.source for v in d.values] == ["libreoffice", "aspose"]
    assert any(x.code == ReasonCode.engine_disagreement for x in r.reasons)


class _FailingEngine(FixtureEngine):
    def recalculate_many(self, *a: Any, **k: Any) -> Any:
        raise RecalcError(
            Reason(code=ReasonCode.recalc_failed, message="crashed", params={"cause": "crashed"})
        )


def test_a_failed_second_engine_is_a_warning() -> None:
    res = run("S01", _FailingEngine(None, engine="aspose"))
    assert set(res.report.engines) == {"libreoffice"}
    causes = sorted(x.params["cause"] for x in res.report.reasons if x.code == ReasonCode.recalc_failed)
    assert causes == ["failed", "failed"]  # its before and after runs
    assert set(res.engine_failures) == {"aspose:before", "aspose:after"}


def test_base_recalculation_is_cached_across_runs() -> None:
    calls: list[Any] = []
    eng = FixtureEngine("S01", calls=calls)
    an = ChangeImpactAnalyzer([eng], clock=lambda: FIXED_CLOCK)
    an.analyze(ops_of("S01"), base_files(), models(), "dsk_fixture")
    assert len(calls) == 2  # base set and patched set
    eng.overrides = FixtureEngine("S10").overrides
    r = an.analyze(ops_of("S10"), base_files(), models(), "dsk_fixture")
    assert len(calls) == 3  # only the patched set again
    assert compare_report(r, "S10") == {}


def test_base_cache_is_not_shared_between_file_ids() -> None:
    # the same bytes under the same name but another file id (a copy in another desk) must not reuse
    # the cached base values, which are keyed by the first file ids
    calls: list[Any] = []
    eng = FixtureEngine("S01", calls=calls)
    an = ChangeImpactAnalyzer([eng], clock=lambda: FIXED_CLOCK)
    an.analyze(ops_of("S01"), base_files(), models(), "dsk_fixture")
    assert len(calls) == 2
    ms = models()
    lg = ms.pop("fil_logistics")
    ms["fil_logistics2"] = lg.model_copy(
        update={"file": lg.file.model_copy(update={"file_id": "fil_logistics2"})}
    )
    files = {"fil_purchases": base_files()["fil_purchases"], "fil_logistics2": base_files()["fil_logistics"]}
    r = an.analyze(ops_of("S01"), files, ms, "dsk_fixture")
    assert len(calls) == 4  # base recalculated again, not taken from the other ids' cache
    seen = {g.file_id for g in r.dependents}
    assert "fil_logistics2" in seen and "fil_logistics" not in seen


# ---------------------------------------------------------------------------
# integrity checks beyond the manifest
# ---------------------------------------------------------------------------


def test_new_error_value_blocks() -> None:
    eng = FixtureEngine("S10")
    eng.overrides[("Purchases.xlsx", "Summary", "C35")] = ErrorValue(type="error", value=ExcelError.div0)
    an = ChangeImpactAnalyzer([eng], clock=lambda: FIXED_CLOCK)
    r = an.analyze(ops_of("S10"), base_files(), models(), "dsk_fixture")
    err = next(x for x in r.formula_integrity if x.check == "no_new_error_value")
    assert not err.ok and [(i.address.sheet, i.address.cell) for i in err.issues] == [("Summary", "C35")]
    assert err.issues[0].detail.params["error"] == "#DIV/0!"
    assert r.blocking and any(x.code == ReasonCode.new_error_value for x in r.reasons)


def test_pre_existing_error_is_not_new() -> None:
    # the seeded #N/A in Payments (GL_Account) is an error before and after
    r = cached_run("S07").report
    assert next(x for x in r.formula_integrity if x.check == "no_new_error_value").ok


def test_removed_reference_is_reported() -> None:
    eng = FixtureEngine("S10")
    eng.overrides[("Purchases.xlsx", "Summary", "C19")] = ErrorValue(type="error", value=ExcelError.ref)
    an = ChangeImpactAnalyzer([eng], clock=lambda: FIXED_CLOCK)
    r = an.analyze(ops_of("S10"), base_files(), models(), "dsk_fixture")
    ref = next(x for x in r.formula_integrity if x.check == "no_reference_to_empty")
    assert not ref.ok and ref.issues[0].detail.key == "integrity.reference_removed"


def test_emptied_input_is_a_reference_to_an_empty_cell() -> None:
    op = {
        "op": "update_row",
        "file_id": "fil_purchases",
        "table": "po_lines",
        "key": {"po_no": "PO-2025-0001", "line_no": 1},
        "values": {
            "quantity": {"value": None, "evidence": [{"kind": "instruction", "work_item_id": "itm_x"}]}
        },
    }
    an = ChangeImpactAnalyzer([FixtureEngine(None)], clock=lambda: FIXED_CLOCK)
    try:
        r = an.analyze(OPS.validate_python([op]), base_files(), models(), "dsk_fixture")
    except ImpactRefused as exc:  # the resolver may refuse emptying a required column
        assert exc.issues[0].code in {ReasonCode.required_missing, ReasonCode.type_mismatch}
        return
    empty = next(x for x in r.formula_integrity if x.check == "no_reference_to_empty")
    assert not empty.ok
    assert all(i.detail.key == "integrity.reference_to_empty" for i in empty.issues)
    assert {i.address.sheet for i in empty.issues} == {"PO_Lines"}


def test_appended_row_without_its_formulas_breaks_uniformity(monkeypatch: pytest.MonkeyPatch) -> None:
    """X2 refuses to leave a formula out, so a faulty patch is simulated: I1212 and J1212 become constants."""
    real = impact_mod.apply_cell_ops

    def faulty(src: Path, ops: Any, dst: Path, **k: Any) -> Any:
        report = real(src, ops, dst, **k)
        tmp = Path(dst).with_suffix(".tmp.xlsx")
        Path(dst).rename(tmp)

        def drop(xml: str) -> str:
            return re.sub(
                r'<c r="([IJ]1212)"([^>]*)><f>[^<]*</f>(<v>[^<]*</v>)?</c>', r'<c r="\1"\2><v>1</v></c>', xml
            )

        edit(tmp, Path(dst), "xl/worksheets/sheet6.xml", drop)
        tmp.unlink()
        return report

    monkeypatch.setattr(impact_mod, "apply_cell_ops", faulty)
    r = analyzer("S01").analyze(ops_of("S01"), base_files(), models(), "dsk_fixture")
    uni = next(x for x in r.formula_integrity if x.check == "uniformity_kept")
    assert not uni.ok
    assert {i.address.cell for i in uni.issues} == {"I1212", "J1212"}
    assert any(x.code == ReasonCode.uniformity_broken for x in r.reasons)


def test_failed_hygiene_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    real = impact_mod.check_hygiene

    def bad(*a: Any, **k: Any) -> list[HygieneResult]:
        out = real(*a, **k)
        return [
            h.model_copy(update={"ok": False, "detail": "test"}) if h.rule == "no_new_macros" else h
            for h in out
        ]

    monkeypatch.setattr(impact_mod, "check_hygiene", bad)
    res = run("S05")
    assert res.report.blocking
    assert [x.code for x in res.report.reasons if x.code == ReasonCode.new_macro] == [ReasonCode.new_macro]
    assert not next(h for h in res.hygiene["fil_purchases"] if h.rule == "no_new_macros").ok


def test_hygiene_passes_on_every_scenario() -> None:
    for sid in REPORT_SCENARIOS:
        assert all(h.ok for h in cached_run(sid).hygiene["fil_purchases"]), sid


# ---------------------------------------------------------------------------
# bounds, clean-up, determinism, contract
# ---------------------------------------------------------------------------


def test_report_is_deterministic() -> None:
    a = run("S06").report.model_dump_json()
    b = run("S06").report.model_dump_json()
    assert a == b
    assert json.loads(a)["id"].startswith("imp_")


def test_temporary_copies_are_removed(tmp_path: Path) -> None:
    run("S01", UnavailableEngine(), work_root=tmp_path)
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(ImpactLimitExceeded):
        run("S01", UnavailableEngine(), work_root=tmp_path, limits=ImpactLimits(max_dependent_cells=10))
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(ImpactRefused):
        run("S09", UnavailableEngine(), work_root=tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_time_budget_is_enforced(tmp_path: Path) -> None:
    with pytest.raises(ImpactLimitExceeded) as ei:
        run("S01", UnavailableEngine(), work_root=tmp_path, limits=ImpactLimits(time_budget_s=0.0))
    assert ei.value.reason.params["limit"] == "time_budget_s"
    assert ei.value.reason.code == ReasonCode.file_too_large  # until impact_limit_exceeded is accepted
    assert list(tmp_path.iterdir()) == []


def test_dependent_cell_limit_raises() -> None:
    with pytest.raises(ImpactLimitExceeded) as ei:
        run("S04", UnavailableEngine(), limits=ImpactLimits(max_dependent_cells=1000))
    assert ei.value.reason.params["limit"] == "max_dependent_cells"


def test_listing_limits_truncate_but_keep_counts() -> None:
    r = run(
        "S04", UnavailableEngine(), limits=ImpactLimits(max_listed_per_group=5, max_listed_cells=12)
    ).report
    assert r.summary.dependent_cells == 5192 and r.summary.moved_cells == 1292
    assert sum(len(g.cells) for g in r.dependents) == 12
    assert all(len(g.cells) <= 5 for g in r.dependents)
    assert sum(g.count for g in r.dependents) == 5192
    assert all(g.truncated for g in r.dependents if g.count > len(g.cells))


def test_integrity_issue_listing_is_bounded() -> None:
    res = run("S01", UnavailableEngine(), limits=ImpactLimits(max_integrity_issues=3))
    cov = next(x for x in res.report.formula_integrity if x.check == "aggregation_covers_rows")
    assert len(cov.issues) == 3 and res.integrity_counts["aggregation_covers_rows"] == 294
    reason = next(x for x in res.report.reasons if x.code == ReasonCode.aggregation_not_covering)
    assert reason.params == {"check": "aggregation_covers_rows", "issues": 294, "listed": 3}


def test_ops_and_files_limits() -> None:
    with pytest.raises(ImpactLimitExceeded):
        run("S01", UnavailableEngine(), limits=ImpactLimits(max_ops=0))
    with pytest.raises(ImpactLimitExceeded):
        run("S01", UnavailableEngine(), limits=ImpactLimits(max_files=1))
    with pytest.raises(ImpactLimitExceeded):
        run("S01", UnavailableEngine(), limits=ImpactLimits(max_direct_cells=3))


def test_wrong_base_version_is_refused() -> None:
    files = {"fil_purchases": base_files()["fil_logistics"], "fil_logistics": base_files()["fil_logistics"]}
    with pytest.raises(ImpactRefused) as ei:
        analyzer("S01").analyze(ops_of("S01"), files, models(), "dsk_fixture")
    assert ei.value.issues[0].code == ReasonCode.base_version_mismatch


def test_unknown_workbook_and_file_only_change_sets_are_refused() -> None:
    op = scenario("S01")["ops"][0] | {"file_id": "fil_unknown"}
    with pytest.raises(ImpactRefused) as ei:
        analyzer("S01").analyze(OPS.validate_python([op]), base_files(), models(), "dsk_fixture")
    assert ei.value.issues[0].code == ReasonCode.unknown_file
    tag_ops = OPS.validate_python([{"op": "tag", "file_id": "fil_purchases", "add": ["checked"]}])
    with pytest.raises(ImpactRefused) as ei:
        analyzer("S01").analyze(tag_ops, base_files(), models(), "dsk_fixture")
    assert ei.value.issues[0].code == ReasonCode.op_not_allowed


def test_linked_workbook_left_out_is_reported() -> None:
    files = {"fil_purchases": base_files()["fil_purchases"]}
    ms = {"fil_purchases": models()["fil_purchases"]}
    r = analyzer("S01").analyze(ops_of("S01"), files, ms, "dsk_fixture")
    assert r.linked_files == []
    assert any(x.code == ReasonCode.linked_file_missing for x in r.reasons)
    assert all(g.file_id == "fil_purchases" for g in r.dependents)


def test_dict_ops_are_accepted_and_protocol_is_met() -> None:
    an = analyzer("S05")
    assert isinstance(an, ImpactAnalyzer)
    r = an.analyze(scenario("S05")["ops"], base_files(), models(), "dsk_fixture")  # type: ignore[arg-type]
    assert r.direct[0].after == TextValue(type="text", value="Ordered")
    assert r.created_at == FIXED_CLOCK and r.change_set_id is None
