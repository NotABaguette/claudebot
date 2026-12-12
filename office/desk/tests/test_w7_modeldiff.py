"""W7 model diff against the T1 fixture's expected model diffs (``expected/model_diffs.json``).

T1 ships the expected model of the current version (v6, ``expected/model_en.json``) and the expected diffs
between the six history versions, but no model per history version (discovery, W4, is not built yet). The
history models are derived here from v6 with what the manifest says about each version: row counts per
table (``history.versions[].rows``), the Incoterm column only from v5 (``incoterm_column``), and each
rule's support stepped back through the expected diffs' ``support_changes`` (checked to chain: every
diff's ``after`` must equal the support derived for the newer version). Derived history models move every
row-dependent part the way discovery would see it: table ranges, data rows and row counts, region ranges,
the ranges regions read, the Shipments total ``SUM(R[1]C[-3]:R[293]C[-3])`` and the sheets' used ranges;
without Incoterm, PO columns F-H shift left with their regions.

The diff is compared with the expected one on everything that identifies a change (entity, change, id,
table, changed fields), the classification, the affected tables and the support changes, exactly. The
fixture's ``before``/``after`` excerpts and summary texts are the generator's own choice (e.g. the values
of the new column, which the model does not hold) and are not compared.
"""

from __future__ import annotations

import copy
import json
import re
from functools import cache
from pathlib import Path
from typing import Any

import pytest

from desk.model.modeldiff import classify, diff_models, normalise_formula, normalise_range
from desk.types import ModelDiff, WorkbookModel

FIX = Path(__file__).resolve().parents[2] / "fixtures" / "purchases"
EXP = FIX / "expected"


@cache
def _fixture() -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    v6 = json.loads((EXP / "model_en.json").read_text("utf-8"))
    diffs = json.loads((EXP / "model_diffs.json").read_text("utf-8"))
    manifest = json.loads((FIX / "manifest.json").read_text("utf-8"))
    return v6, diffs, manifest


def expected_diffs() -> list[dict[str, Any]]:
    return copy.deepcopy(_fixture()[1])


def _col_letter(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _col_num(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + ord(ch) - 64
    return n


_RANGE = re.compile(r"^([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?$")


def _end_row(rng: str, old: int, new: int) -> str:
    m = _RANGE.match(rng)
    if m and m.group(3) and int(m.group(4)) == old:
        return f"{m.group(1)}{m.group(2)}:{m.group(3)}{new}"
    return rng


def _shift_cols(rng: str, from_col: int, by: int) -> str:
    def one(ref: str) -> str:
        m = re.match(r"^([A-Z]+)(\d*)$", ref)
        if not m:
            return ref
        c = _col_num(m.group(1))
        return (_col_letter(c + by) if c >= from_col else m.group(1)) + m.group(2)

    return ":".join(one(p) for p in rng.split(":"))


def _resize(doc: dict[str, Any], table_id: str, rows: int) -> None:
    t = next(t for t in doc["tables"] if t["id"] == table_id)
    old, new = t["last_data_row"], t["first_data_row"] + rows - 1
    t["last_data_row"], t["row_count"] = new, rows
    t["range"] = _end_row(t["range"], old, new)
    sheet = t["sheet"]
    for s in doc["sheets"]:
        if s["name"] == sheet and s["used_range"]:
            s["used_range"] = _end_row(s["used_range"], old, new)
    for r in doc["dependency_summary"]["regions"]:
        if r["sheet"] == sheet and r.get("table_id") == table_id:
            r["range"] = _end_row(r["range"], old, new)
            r["cell_count"] += new - old
        # The one fixed-range total outside a table, Shipments!K1 = SUM(R[1]C[-3]:R[n]C[-3]), stops one
        # row short of the table (seeded fault R32) in every version.
        if r["id"] == "shipments_freighttotal" and sheet == "Shipments":
            r["formula_r1c1"] = r["formula_r1c1"].replace(f"R[{old - 2}]", f"R[{new - 2}]")
            for rd in r["reads"]:
                rd["range"] = _end_row(rd["range"], old - 1, new - 1)
            continue
        for rd in r["reads"]:
            if rd["sheet"] == sheet:
                rd["range"] = _end_row(rd["range"], old, new)


def _drop_incoterm(doc: dict[str, Any]) -> None:
    po = next(t for t in doc["tables"] if t["id"] == "po")
    idx = next(i for i, c in enumerate(po["columns"]) if c["id"] == "incoterm")
    col = _col_num(po["columns"][idx]["letter"])
    del po["columns"][idx]
    for c in po["columns"][idx:]:
        c["letter"] = _col_letter(_col_num(c["letter"]) - 1)
        c["header_cells"] = [_shift_cols(h, col, -1) for h in c["header_cells"]]
    po["range"] = _shift_cols(po["range"], col, -1)
    for s in doc["sheets"]:
        if s["name"] == po["sheet"] and s["used_range"]:
            s["used_range"] = _shift_cols(s["used_range"], col, -1)
    for r in doc["dependency_summary"]["regions"]:
        if r["sheet"] == po["sheet"]:
            r["range"] = _shift_cols(r["range"], col, -1)
        for rd in r["reads"]:
            if rd["sheet"] == po["sheet"]:
                rd["range"] = _shift_cols(rd["range"], col, -1)
    assert not any("incoterm" in json.dumps(link) for link in doc["links"])


@cache
def _history_docs() -> dict[int, str]:
    v6, diffs, manifest = _fixture()
    versions = {v["version"]: v for v in manifest["history"]["versions"]}
    support: dict[int, dict[str, Any]] = {6: {r["id"]: r["support"] for r in v6["rules"]}}
    for v in range(5, 0, -1):
        d = diffs[v - 1]
        assert (d["from_file_version"], d["to_file_version"]) == (
            f"fv_purchases_v{v}",
            f"fv_purchases_v{v + 1}",
        )
        s = dict(support[v + 1])
        for ch in d["changes"]:
            if ch["entity"] == "rule" and ch["change"] == "added":
                s.pop(ch["id"])
        for sc in d["support_changes"]:
            assert s[sc["rule_id"]] == sc["after"], f"support of {sc['rule_id']} does not chain at v{v + 1}"
            s[sc["rule_id"]] = sc["before"]
        support[v] = s
    out: dict[int, str] = {}
    for v in range(1, 7):
        doc = copy.deepcopy(v6)
        doc["id"] = f"mv_purchases_v{v}"
        doc["file"]["version_id"] = f"fv_purchases_v{v}"
        doc["rules"] = [dict(r, support=support[v][r["id"]]) for r in doc["rules"] if r["id"] in support[v]]
        for table_id, n in versions[v]["rows"].items():
            _resize(doc, table_id, n)
        if not versions[v]["incoterm_column"]:
            _drop_incoterm(doc)
        out[v] = json.dumps(doc, ensure_ascii=False)
    return out


def history_model(
    v: int, *, file_id: str = "fil_purchases", desk_id: str | None = None, version_id: str | None = None
) -> WorkbookModel:
    """The derived model of history version ``v`` (1-6), optionally re-addressed to another file/desk."""
    raw = _history_docs()[v].replace('"fil_purchases"', json.dumps(file_id))
    doc = json.loads(raw)
    if desk_id is not None:
        doc["desk_id"] = desk_id
    if version_id is not None:
        doc["file"]["version_id"] = version_id
    return WorkbookModel.model_validate(doc)


def identity(diff: ModelDiff | dict[str, Any]) -> list[tuple[Any, ...]]:
    d = diff.model_dump(mode="json") if isinstance(diff, ModelDiff) else diff
    return sorted(
        (c["entity"], c["change"], c["id"], c.get("table_id"), tuple(sorted(c.get("fields_changed") or ())))
        for c in d["changes"]
    )


# ---------------------------------------------------------------------------
# The fixture's history
# ---------------------------------------------------------------------------


def test_v6_derivation_is_the_fixture_model() -> None:
    v6 = json.loads((EXP / "model_en.json").read_text("utf-8"))
    assert history_model(6).model_dump(mode="json") == WorkbookModel.model_validate(
        dict(v6, id="mv_purchases_v6")
    ).model_dump(mode="json")


@pytest.mark.parametrize("v", [1, 2, 3, 4, 5])
def test_history_diffs_equal_the_manifest(v: int) -> None:
    exp = expected_diffs()[v - 1]
    got = diff_models(history_model(v), history_model(v + 1))
    assert got.classification == exp["classification"]
    assert classify(got) == exp["classification"]
    assert identity(got) == identity(exp)
    assert got.affected_tables == exp["affected_tables"]
    assert [s.model_dump(mode="json") for s in got.support_changes] == exp["support_changes"]
    assert (got.from_file_version, got.to_file_version) == (exp["from_file_version"], exp["to_file_version"])
    assert got.file_id == exp["file_id"]
    ModelDiff.model_validate(got.model_dump(mode="json"))  # contract-valid


def test_version_5_is_structural_with_the_manifest_changes() -> None:
    got = diff_models(history_model(4), history_model(5))
    assert got.classification == "structural"
    by = {(c.entity, c.id): c for c in got.changes}
    added = by[("column", "incoterm")]
    assert added.change == "added" and added.after is not None and added.after["letter"] == "F"
    assert by[("column", "lines")].before == {"letter": "F"} and by[("column", "lines")].after == {
        "letter": "G"
    }
    assert by[("region", "po_lines")].summary is not None
    assert by[("region", "po_lines")].summary.key == "model_diff.region_moved"
    assert by[("region", "po_total_aed")].fields_changed == ["range"]
    assert by[("table", "po")].before == {"range": "A1:G249", "columns": 7}
    assert by[("table", "po")].after == {"range": "A1:H295", "columns": 8}
    assert by[("rule", "rul_r82")].change == "added"


def test_rows_only_ignores_extended_totals_and_moved_rows() -> None:
    a, b = history_model(1), history_model(2)
    ra = {r.id: r for r in a.dependency_summary.regions}
    rb = {r.id: r for r in b.dependency_summary.regions}
    assert ra["shipments_freighttotal"].formula_r1c1 != rb["shipments_freighttotal"].formula_r1c1
    assert ra["po_lines"].range != rb["po_lines"].range
    assert diff_models(a, b).classification == "rows_only"


def test_identical_models_have_no_changes() -> None:
    d = diff_models(history_model(6), history_model(6))
    assert d.changes == [] and d.support_changes == [] and d.classification == "rows_only"


# ---------------------------------------------------------------------------
# Classification beyond the fixture
# ---------------------------------------------------------------------------


def _edit(m: WorkbookModel, fn: Any) -> WorkbookModel:
    doc = m.model_dump(mode="json")
    fn(doc)
    return WorkbookModel.model_validate(doc)


def _table(doc: dict[str, Any], tid: str) -> dict[str, Any]:
    return next(t for t in doc["tables"] if t["id"] == tid)


def test_column_appended_at_the_end_is_additive() -> None:
    base = history_model(6)

    def add(doc: dict[str, Any]) -> None:
        t = _table(doc, "suppliers")
        t["columns"].append(dict(t["columns"][-1], id="notes", header="Notes", letter="I", type="text"))
        t["range"] = "A1:I31"

    d = diff_models(base, _edit(base, add))
    assert identity(d) == [
        ("column", "added", "notes", "suppliers", ()),
        ("table", "changed", "suppliers", "suppliers", ("columns", "range")),
    ]
    assert d.classification == "additive"
    assert d.affected_tables == ["suppliers"]


def test_new_rule_link_sheet_and_unresolved_are_additive() -> None:
    base = history_model(6)

    def add(doc: dict[str, Any]) -> None:
        doc["rules"].append(
            dict(next(r for r in doc["rules"] if r["id"] == "rul_r40"), id="rul_new1", columns=["supplier"])
        )
        doc["links"].append(dict(doc["links"][0], id="link_99"))
        doc["sheets"].append(dict(doc["sheets"][0], name="Notes", index=10, table_ids=[]))
        doc["unresolved"].append(dict(doc["unresolved"][0], id="extra_indirect"))

    d = diff_models(base, _edit(base, add))
    assert {(c.entity, c.change) for c in d.changes} == {
        ("rule", "added"),
        ("link", "added"),
        ("sheet", "added"),
        ("unresolved", "added"),
    }
    assert d.classification == "additive"


@pytest.mark.parametrize(
    ("label", "fn"),
    [
        ("rule removed", lambda doc: doc["rules"].pop(0)),
        ("column renamed", lambda doc: _table(doc, "po")["columns"][1].update(header="Order date")),
        ("column type", lambda doc: _table(doc, "po")["columns"][1].update(type="text")),
        ("key changed", lambda doc: _table(doc, "po")["keys"][0].update(columns=["po_no", "supplier"])),
        ("table removed", lambda doc: doc["tables"].pop(0)),
        (
            "region formula",
            lambda doc: doc["dependency_summary"]["regions"][1].update(formula_r1c1="=RC[-2]+RC[-1]"),
        ),
        ("link target", lambda doc: doc["links"][0]["target"].update(column_ids=["rate_aed"])),
        ("sheet moved", lambda doc: doc["sheets"][0].update(index=12)),
        (
            "rule content",
            lambda doc: doc["rules"][0].update(expression="amount == quantity * unit_price * 2"),
        ),
        ("defined name", lambda doc: doc["defined_names"][0].update(refers_to="Summary!$D$35")),
    ],
)
def test_structural_changes(label: str, fn: Any) -> None:
    base = history_model(6)
    d = diff_models(base, _edit(base, fn))
    assert d.changes, label
    assert d.classification == "structural", label


def test_support_change_alone_is_rows_only() -> None:
    base = history_model(6)
    d = diff_models(base, _edit(base, lambda doc: doc["rules"][0].update(support={"held": 1, "tested": 2})))
    assert d.changes == [] and len(d.support_changes) == 1 and d.classification == "rows_only"


def test_review_and_statistics_are_not_changes() -> None:
    base = history_model(6)

    def touch(doc: dict[str, Any]) -> None:
        t = _table(doc, "po")
        t["review"] = {"status": "confirmed", "by": {"kind": "person", "id": "u1"}, "edited": False}
        t["columns"][0]["non_empty"] = 1
        t["keys"][0]["unique_ratio"] = 0.5
        doc["rules"][0]["status"] = "confirmed"
        doc["rules"][0]["exceptions"] = []
        doc["links"][0]["coverage"] = 0.1

    assert diff_models(base, _edit(base, touch)).changes == []


def test_different_workbooks_are_refused() -> None:
    with pytest.raises(ValueError, match="different workbooks"):
        diff_models(history_model(6), history_model(6, file_id="fil_other"))


def test_to_model_none_for_candidates() -> None:
    assert diff_models(history_model(5), history_model(6), to_model=None).to_model is None
    assert diff_models(history_model(5), history_model(6)).to_model == "mv_purchases_v6"


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("=SUM(R[1]C[-3]:R[293]C[-3])", "=SUM(R#C[-3]:R#C[-3])"),
        ("=XLOOKUP(RC[-4],FX!R2C1:R7C1,FX!R2C2:R7C2)", "=XLOOKUP(RC[-4],FX!R#C1:R#C1,FX!R#C2:R#C2)"),
        ("=IF(RC[-5]=R[-1]C[-5],R[-1]C,0)", "=IF(RC[-5]=R[-1]C[-5],R[-1]C,0)"),
        ("=Suppliers!$A$2:$A$31", "=Suppliers!$A#:$A#"),
        ("=ROUND(SUM(C5:C34),2)", "=ROUND(SUM(C#:C#),2)"),
        ("=Summary!$C$35", "=Summary!$C$35"),
    ],
)
def test_normalise_formula(formula: str, expected: str) -> None:
    assert normalise_formula(formula) == expected


def test_normalise_range() -> None:
    assert normalise_range("G2:G309") == "G:G"
    assert normalise_range("K1") == "K:K"
    assert normalise_range("A1:H309", keep_top_left=True) == "A1:H"
    assert normalise_range("J:J") == "J:J"
    assert normalise_range("1:3") == "1:3"
