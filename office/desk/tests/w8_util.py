"""Helpers for the W8 impact-analysis tests: the T1 scenarios, a scripted engine and a report comparer.

``FixtureEngine`` stands in for a calculation engine where LibreOffice cannot run (the macOS sandbox,
CI without soffice). It is not a calculator: for the base set it returns the values the files cache,
for a patched set it overlays the generator-computed values of one T1 scenario (``values_moved``).
Everything else in the analysis (resolve, patch, hygiene, graph, diff, rules, integrity, report) is the
real code. Figures here are synthetic (data kind: synthetic); they test code, not accuracy.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

from desk.interfaces import CellKey
from desk.types import CellValue, EmptyValue, NumberValue, TextValue, WorkbookModel
from desk.xlsx.recalc import RecalcDetails, cached_formula_values

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "purchases"
EXPECTED = FIXTURES / "expected"
PURCHASES = FIXTURES / "Purchases.xlsx"
LOGISTICS = FIXTURES / "Logistics.xlsx"
REPORT_SCENARIOS = ["S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08", "S10"]
REFUSED_SCENARIOS = {"S09": "calculated_column", "S11": "unknown_key", "S12": "duplicate_key"}
FIXED_CLOCK = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)

# The T1 defect documented by W2/W3 in CHANGES.md: rul_u09's expected formula_r1c1 converts the
# whole-column references wrongly. With the stored text every row "violates" uniformity; the tests use
# X1's R1C1 text, exactly as the W2 tests do.
U09_R1C1 = '=IF(RC[-2]="INV",INDEX(Invoices!C10,MATCH(RC[-1],Invoices!C1,0)),0)'


def scenario(sid: str) -> dict[str, Any]:
    return json.loads((EXPECTED / f"scenario_{sid}.json").read_text(encoding="utf-8"))


@cache
def _model(name: str) -> WorkbookModel:
    return WorkbookModel.model_validate_json((EXPECTED / f"model_{name}.json").read_text(encoding="utf-8"))


def models(fix_u09: bool = True) -> dict[str, WorkbookModel]:
    m = _model("en")
    if fix_u09:
        rules = [r.model_copy(update={"formula_r1c1": U09_R1C1}) if r.id == "rul_u09" else r for r in m.rules]
        m = m.model_copy(update={"rules": rules})
    return {"fil_purchases": m, "fil_logistics": _model("logistics")}


def base_files() -> dict[str, Path]:
    return {"fil_purchases": PURCHASES, "fil_logistics": LOGISTICS}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@cache
def _base_shas() -> frozenset[str]:
    return frozenset({_sha(PURCHASES), _sha(LOGISTICS)})


def plain_value(v: Any) -> CellValue:
    if v is None:
        return EmptyValue(type="empty")
    if isinstance(v, bool):
        raise AssertionError("no booleans in the T1 moved values")
    if isinstance(v, int | float):
        return NumberValue(type="number", value=Decimal(repr(v)))
    return TextValue(type="text", value=str(v))


class FixtureEngine:
    """A scripted engine (see the module docstring). ``engine`` names the source it reports as."""

    def __init__(self, sid: str | None, engine: str = "libreoffice", calls: list[Any] | None = None):
        self.engine = engine
        self.overrides: dict[tuple[str, str, str], CellValue] = {}
        if sid is not None:
            for mv in scenario(sid).get("values_moved", []):
                if mv["formula"] is not None:
                    self.overrides[(mv["workbook"], mv["sheet"], mv["cell"])] = plain_value(mv["after"])
        self.calls = calls if calls is not None else []

    def available(self) -> bool:
        return True

    def version(self) -> str:
        return "fixture (T1 generator values)"

    def recalculate_many(
        self,
        files: Sequence[Path],
        mains: Sequence[Path],
        timeout_s: float = 120.0,
        *,
        keys: Mapping[str, str] | None = None,
    ) -> dict[str, RecalcDetails]:
        self.calls.append([Path(f).name for f in files])
        patched = any(_sha(Path(f)) not in _base_shas() for f in files)
        out: dict[str, RecalcDetails] = {}
        for m in mains:
            m = Path(m)
            key = (keys or {}).get(m.name, m.name)
            vals: dict[CellKey, CellValue] = dict(cached_formula_values(m, key))
            if patched:
                for (wb, sheet, cell), v in self.overrides.items():
                    if wb == m.name:
                        vals[(key, sheet, cell)] = v
            out[m.name] = RecalcDetails(
                engine=self.engine,  # type: ignore[arg-type]
                version=self.version(),
                values=vals,
            )
        return out


class UnavailableEngine:
    """An engine that is not installed (stands in for Aspose.Cells without its library)."""

    engine = "aspose"

    def available(self) -> bool:
        return False

    def unavailable_reason(self) -> str:
        return "Aspose.Cells library not installed"


# ---------------------------------------------------------------------------
# comparing a report with the manifest's expected report
# ---------------------------------------------------------------------------


def _addr(a: Mapping[str, Any]) -> tuple[str | None, str, str]:
    return (a.get("file_id"), a["sheet"], a["cell"])


# Differences between the manifest's reports and W8 that come from the frozen W2 rule shapes and the
# contract's warn threshold, not from W8 (CHANGES.md, W2 changes 3, 4 and 6). ``expected_report``
# applies them to the manifest's report so the comparison itself stays exact.
KNOWN_RULE_DIFFERENCES: dict[str, dict[str, set[str]]] = {
    # T1 R25 means "line currency == the supplier's currency"; UnitConsistencyRule cannot say which table
    # holds the expected currency (W2 change 4), so W2 reports R25 held.
    "S03": {"not_new": {"rul_r25"}},
    # T1 R57 tests only Type=INV ledger rows; ReferentialRule has no row filter (W2 change 3), so the
    # appended payment's reference is reported as a new violation.
    "S07": {"also_new": {"rul_r57"}},
    # rul_r10 (283/289) and rul_r23 (29/30) are below the contract's 99% warn threshold: effect "none"
    # and no warning (W2 change 6, decision pending).
    "S02": {"no_effect": {"rul_r10", "rul_r23"}},
}


def expected_report(sid: str) -> dict[str, Any]:
    """The manifest's expected report with the documented W2 differences applied."""
    exp: dict[str, Any] = json.loads(json.dumps(scenario(sid)["impact_report"]))
    known = KNOWN_RULE_DIFFERENCES.get(sid, {})
    rules = exp["rules"]
    for rid in sorted(known.get("not_new", ())):
        o = next(x for x in rules["newly_violated"] if x["rule_id"] == rid)
        rules["newly_violated"].remove(o)
        rules["held"].append({**o, "violations": [], "effect": "none"})
        exp["reasons"] = [r for r in exp["reasons"] if r["params"].get("rule_id") != rid]
    for rid in sorted(known.get("also_new", ())):
        o = next(x for x in rules["held"] if x["rule_id"] == rid)
        rules["held"].remove(o)
        rules["newly_violated"].append({**o, "violations": [{}], "effect": "warns"})
        exp["reasons"].append({"code": "unconfirmed_rule_warning", "message": "", "params": {"rule_id": rid}})
    for rid in sorted(known.get("no_effect", ())):
        for o in rules["newly_violated"]:
            if o["rule_id"] == rid:
                o["effect"] = "none"
        exp["reasons"] = [r for r in exp["reasons"] if r["params"].get("rule_id") != rid]
    exp["summary"]["newly_violated"] = len(rules["newly_violated"])
    return exp


def _as_number(v: Mapping[str, Any]) -> str:
    """A date cell as its serial (X1 reads a date-formatted cell as a date, T1 writes the serial)."""
    if v.get("type") == "date" and v.get("serial") is not None:
        return json.dumps({"type": "number", "value": str(v["serial"])})
    return json.dumps(dict(v), sort_keys=True)


def compare_report(report: Any, sid: str) -> dict[str, Any]:
    """Every difference between ``report`` (an ImpactReport) and the scenario's expected report (with
    the documented W2 differences applied), by aspect. An empty dict means it matches everywhere."""
    exp = expected_report(sid)
    got = json.loads(report.model_dump_json())
    out: dict[str, Any] = {}

    def diff(name: str, a: Any, b: Any) -> None:
        if a != b:
            out[name] = {"got": a, "expected": b}

    # summary
    for k, v in exp["summary"].items():
        diff(f"summary.{k}", got["summary"][k], v)
    # direct cells
    diff(
        "direct",
        sorted(
            (_addr(d["address"]), _as_number(d["after"]), d["op_index"], d["column_id"])
            for d in got["direct"]
        ),
        sorted(
            (_addr(d["address"]), _as_number(d["after"]), d["op_index"], d["column_id"])
            for d in exp["direct"]
        ),
    )
    diff(
        "direct.row_key",
        sorted(json.dumps(d["row_key"], sort_keys=True) for d in got["direct"]),
        sorted(json.dumps(d["row_key"], sort_keys=True) for d in exp["direct"]),
    )
    # dependents by workbook and sheet; moved cells
    diff(
        "dependents.groups",
        sorted((g["file_id"], g["sheet"], g["count"]) for g in got["dependents"]),
        sorted((g["file_id"], g["sheet"], g["count"]) for g in exp["dependents"]),
    )
    diff(
        "dependents.moved",
        sorted(
            (g["file_id"], g["sheet"], c["cell"]) for g in got["dependents"] for c in g["cells"] if c["moved"]
        ),
        sorted(
            (g["file_id"], g["sheet"], c["cell"]) for g in exp["dependents"] for c in g["cells"] if c["moved"]
        ),
    )
    diff(
        "dependents.formulas",
        sorted(
            (g["file_id"], g["sheet"], c["cell"], c["formula"]) for g in got["dependents"] for c in g["cells"]
        ),
        sorted(
            (g["file_id"], g["sheet"], c["cell"], c["formula"]) for g in exp["dependents"] for c in g["cells"]
        ),
    )
    # rules
    for part in ("held", "newly_violated", "newly_satisfied", "pre_existing"):
        diff(
            f"rules.{part}",
            sorted(o["rule_id"] for o in got["rules"][part]),
            sorted(o["rule_id"] for o in exp["rules"][part]),
        )
    for part in ("newly_violated", "pre_existing"):
        g_n = {o["rule_id"]: len(o["violations"]) for o in got["rules"][part]}
        e_n = {o["rule_id"]: len(o["violations"]) for o in exp["rules"][part]}
        diff(
            f"rules.{part}.violations",
            {k: g_n[k] for k in g_n if k in e_n},
            {k: e_n[k] for k in e_n if k in g_n},
        )
        g_e = {o["rule_id"]: o["effect"] for o in got["rules"][part]}
        e_e = {o["rule_id"]: o["effect"] for o in exp["rules"][part]}
        diff(
            f"rules.{part}.effect", {k: g_e[k] for k in g_e if k in e_e}, {k: e_e[k] for k in e_e if k in g_e}
        )
    # formula integrity
    g_i = {x["check"]: x for x in got["formula_integrity"]}
    for x in exp["formula_integrity"]:
        y = g_i[x["check"]]
        diff(f"integrity.{x['check']}.ok", y["ok"], x["ok"])
        diff(
            f"integrity.{x['check']}.issues",
            sorted(
                (_addr(i["address"]), i["detail"]["key"], i["detail"]["params"].get("range"))
                for i in y["issues"]
            ),
            sorted(
                (_addr(i["address"]), i["detail"]["key"], i["detail"]["params"].get("range"))
                for i in x["issues"]
            ),
        )
    # unresolved
    diff(
        "unresolved",
        sorted(
            (u["item"]["id"], u["item"]["kind"], json.dumps(u["item"]["location"], sort_keys=True))
            for u in got["unresolved"]
        ),
        sorted(
            (u["item"]["id"], u["item"]["kind"], json.dumps(u["item"]["location"], sort_keys=True))
            for u in exp["unresolved"]
        ),
    )
    diff(
        "unresolved.reached_from",
        sorted(_addr(a) for u in got["unresolved"] for a in u["reached_from"]),
        sorted(_addr(a) for u in exp["unresolved"] for a in u["reached_from"]),
    )
    # files and blocking
    diff("base_files", [f["file_id"] for f in got["base_files"]], [f["file_id"] for f in exp["base_files"]])
    diff(
        "linked_files",
        [f["file_id"] for f in got["linked_files"]],
        [f["file_id"] for f in exp["linked_files"]],
    )
    diff("blocking", got["blocking"], exp["blocking"])
    engine_warnings = {"recalc_failed"}
    diff(
        "reasons",
        sorted(
            (r["code"], r["params"].get("rule_id"))
            for r in got["reasons"]
            if r["code"] not in engine_warnings
        ),
        sorted((r["code"], r["params"].get("rule_id")) for r in exp["reasons"]),
    )
    return out


def dependent_values(report: Any) -> dict[tuple[str, str, str], Any]:
    return {(g.file_id, g.sheet, c.cell): c for g in report.dependents for c in g.cells}


def expected_values(sid: str) -> dict[tuple[str, str, str], Any]:
    exp = scenario(sid)["impact_report"]
    return {(g["file_id"], g["sheet"], c["cell"]): c for g in exp["dependents"] for c in g["cells"]}
