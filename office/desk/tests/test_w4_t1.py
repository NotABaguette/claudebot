"""W4 acceptance on the T1 fixture: the three Purchases variants (en, fa, ar) against
``office/fixtures/purchases/expected/model_{en,fa,ar}.json``, plus Logistics.xlsx.

Synthetic data (``manifest.json`` says ``data_kind: synthetic``): these are regression results, not
accuracy on company files.

Tables are matched by sheet and header row, columns by letter. Compared: table range, header rows,
data rows, totals rows, table object, source, row count; per column header, header cells, type, role,
column formula (R1C1), required, identifier scheme, digit set, calendar, date storage, currency,
currency column, multiplier, non-empty and distinct counts; the primary key (columns and unique ratio);
sheets. Where the expected files cannot be matched by any discovery, the difference is listed below
and checked explicitly (each list fails the test when the fixture changes):

- ``T1_R1C1_DEFECT``: the generator's R1C1 converter turns whole-column references (``Invoices!$J:$J``)
  into cell offsets (``Invoices!R[8]C[-3]``). Discovery gives X1's R1C1 (``Invoices!C10``), which is
  the correct notation; the test checks it equals X1's text and that the expected text differs.
- ``T1_INTERNAL_IDS``: the expected ids are the generator's internal keys. They follow the header in
  the Latin variant except ``Name_FA`` (id ``name_local``); in the Persian and Arabic variants every
  id and every inferred table name is the English key, which no reading of Persian or Arabic headers
  can produce. Ids are therefore compared in the Latin variant only (minus ``name_local``).
- ``stable_across_versions`` needs the version history (W7/W9), not one version: not compared.
- Locale ``unit`` ("days", "AED per unit of Currency") is hand-written in the generator; and
  ``number_format`` / ``date_order``, which discovery fills, are absent from the expected files:
  not compared.
- Logistics: the expected file leaves ``identifier_scheme`` empty for every column, while the Purchases
  files mark own unique codes ``other``; discovery applies the Purchases rule to both.
"""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path

import pytest

pytest.importorskip("lxml")

from desk.model.discover import StructureDiscovery, discover, discover_structure
from desk.types import TableModel
from desk.xlsx.reader import as_cell_source, parse_range, read_structure

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "purchases"
TODAY = dt.date(2026, 1, 1)  # the fixture's timestamp
VARIANTS = {"en": "Purchases.xlsx", "fa": "خرید.xlsx", "ar": "مشتريات.xlsx"}

T1_R1C1_DEFECT = {("payments", "debit_aed"), ("summary", "invoiced_aed"), ("summary", "paid_aed")}
T1_INTERNAL_IDS = {("suppliers", "name_local"), ("items", "name_local")}

TABLE_FIELDS = (
    "range",
    "header_rows",
    "first_data_row",
    "last_data_row",
    "totals_rows",
    "table_object",
    "source",
    "row_count",
)
COLUMN_FIELDS = (
    "header",
    "header_cells",
    "type",
    "role",
    "formula_r1c1",
    "required",
    "identifier_scheme",
    "non_empty",
    "distinct",
)
LOCALE_FIELDS = ("digit_set", "calendar", "date_storage", "currency", "multiplier")

_CACHE: dict[str, tuple[StructureDiscovery, float, dict]] = {}


def _run(name: str) -> tuple[StructureDiscovery, float, dict]:
    if name not in _CACHE:
        path = FIXTURES / name
        structure = read_structure(path)
        source = as_cell_source(path)
        t0 = time.perf_counter()
        result = discover(source, structure, today=TODAY)
        elapsed = time.perf_counter() - t0
        _CACHE[name] = (result, elapsed, {"structure": structure, "source": source})
    return _CACHE[name]


def _expected(variant: str) -> dict:
    return json.loads((FIXTURES / "expected" / f"model_{variant}.json").read_text(encoding="utf-8"))


def _compare(expected: dict, got: StructureDiscovery, *, ids: bool, schemes: bool = True) -> list[str]:
    """Differences between an expected model and a discovery, as readable lines."""
    out: list[str] = []
    exp_tables = {(t["sheet"], t["header_rows"][0]): t for t in expected["tables"]}
    got_tables = {(t.sheet, t.header_rows[0]): t for t in got.tables}
    for key in sorted(set(exp_tables) ^ set(got_tables)):
        where = "missing" if key in exp_tables else "extra"
        out.append(f"{where} table at {key}")
    for key, e in exp_tables.items():
        g = got_tables.get(key)
        if g is None:
            continue
        gd = g.model_dump(mode="json")
        tid = e["id"]
        for f in TABLE_FIELDS:
            if e[f] != gd[f]:
                out.append(f"{tid}.{f}: expected {e[f]!r}, got {gd[f]!r}")
        if ids:
            for f in ("id", "name"):
                if e[f] != gd[f]:
                    out.append(f"{tid}.{f}: expected {e[f]!r}, got {gd[f]!r}")
        elif e["table_object"] and e["name"] != gd["name"]:
            out.append(f"{tid}.name: expected {e['name']!r}, got {gd['name']!r}")
        e_letter = {c["id"]: c["letter"] for c in e["columns"]}
        g_letter = {c["id"]: c["letter"] for c in gd["columns"]}
        g_cols = {c["letter"]: c for c in gd["columns"]}
        if sorted(g_cols) != sorted(e_letter.values()):
            out.append(f"{tid} columns: expected {sorted(e_letter.values())}, got {sorted(g_cols)}")
        for ec in e["columns"]:
            gc = g_cols.get(ec["letter"])
            if gc is None:
                continue
            cid = ec["id"]
            fields = [f for f in COLUMN_FIELDS if schemes or f != "identifier_scheme"]
            for f in fields:
                if f == "formula_r1c1" and (tid, cid) in T1_R1C1_DEFECT:
                    continue
                if ec[f] != gc[f]:
                    out.append(
                        f"{tid}.{cid}.{f}: expected {ec[f]!r}, got {gc[f]!r} (confidence {gc['confidence']})"
                    )
            if ids and ec["id"] != gc["id"] and (tid, cid) not in T1_INTERNAL_IDS:
                out.append(f"{tid}.{cid}.id: got {gc['id']!r}")
            for f in LOCALE_FIELDS:
                ev, gv = ec["locale"].get(f), gc["locale"].get(f)
                if ev != gv:
                    out.append(f"{tid}.{cid}.locale.{f}: expected {ev!r}, got {gv!r}")
            ecur, gcur = ec["locale"].get("currency_column"), gc["locale"].get("currency_column")
            if (e_letter.get(ecur) if ecur else None) != (g_letter.get(gcur) if gcur else None):
                out.append(f"{tid}.{cid}.locale.currency_column: expected {ecur!r}, got {gcur!r}")
        ek = e["keys"][0]
        gk = gd["keys"][0] if gd["keys"] else None
        if gk is None:
            out.append(f"{tid}: no primary key, expected {ek['columns']}")
        else:
            if [e_letter[c] for c in ek["columns"]] != [g_letter[c] for c in gk["columns"]]:
                out.append(f"{tid}.key: expected {ek['columns']}, got {gk['columns']}")
            if ek["unique_ratio"] != gk["unique_ratio"] or gk["kind"] != "primary":
                out.append(f"{tid}.key ratio: expected {ek['unique_ratio']}, got {gk['unique_ratio']}")
        if len(gd["keys"]) != 1:
            out.append(f"{tid}: {len(gd['keys'])} keys on the table model, expected the primary only")
    for es, gs in zip(expected["sheets"], got.sheets, strict=False):
        gsd = gs.model_dump(mode="json")
        for f in ("name", "index", "state", "rtl", "used_range", "protected"):
            if es[f] != gsd[f]:
                out.append(f"sheet {es['name']}.{f}: expected {es[f]!r}, got {gsd[f]!r}")
        if ids and es["table_ids"] != gsd["table_ids"]:
            out.append(f"sheet {es['name']}.table_ids: expected {es['table_ids']}, got {gsd['table_ids']}")
    if len(expected["sheets"]) != len(got.sheets):
        out.append("sheet count differs")
    return out


@pytest.mark.parametrize("variant", ["en", "fa", "ar"])
def test_t1_variant_equals_expected_model(variant: str) -> None:
    got, elapsed, _ = _run(VARIANTS[variant])
    diffs = _compare(_expected(variant), got, ids=variant == "en")
    assert diffs == []
    assert elapsed < 10.0, f"discovery took {elapsed:.2f}s"


@pytest.mark.parametrize("variant", ["en", "fa", "ar"])
def test_t1_known_fixture_differences_hold(variant: str) -> None:
    """The listed T1 differences are what they claim to be (fails when the fixture is fixed)."""
    got, _, io = _run(VARIANTS[variant])
    expected = _expected(variant)
    exp = {t["id"]: t for t in expected["tables"]}
    by_sheet = {(t.sheet, t.header_rows[0]): t for t in got.tables}
    source = io["source"]
    for tid, cid in sorted(T1_R1C1_DEFECT):
        et = exp[tid]
        ec = next(c for c in et["columns"] if c["id"] == cid)
        gt = by_sheet[(et["sheet"], et["header_rows"][0])]
        gc = next(c for c in gt.columns if c.letter == ec["letter"])
        x1 = source.cell(et["sheet"], f"{ec['letter']}{et['first_data_row']}").formula_r1c1
        assert gc.formula_r1c1 == x1
        assert ec["formula_r1c1"] != x1
        assert "R[" in ec["formula_r1c1"] and "!C" in x1  # cell offsets where the formula reads a column
    if variant == "en":
        for tid, cid in sorted(T1_INTERNAL_IDS):
            et = exp[tid]
            ec = next(c for c in et["columns"] if c["id"] == cid)
            gt = by_sheet[(et["sheet"], et["header_rows"][0])]
            gc = next(c for c in gt.columns if c.letter == ec["letter"])
            assert ec["header"] == "Name_FA" and gc.id == "name_fa"


@pytest.mark.parametrize("variant", ["en", "fa", "ar"])
def test_t1_nothing_wrong_above_090(variant: str) -> None:
    """Nothing is reported with confidence above 0.9 that the expected model marks wrong."""
    got, _, _ = _run(VARIANTS[variant])
    exp = {(t["sheet"], t["header_rows"][0]): t for t in _expected(variant)["tables"]}
    wrong = []
    for t in got.tables:
        e = exp.get((t.sheet, t.header_rows[0]))
        if e is None:
            if t.confidence > 0.9:
                wrong.append(f"table {t.id} not in the expected model, confidence {t.confidence}")
            continue
        ecols = {c["letter"]: c for c in e["columns"]}
        for c in t.columns:
            ec = ecols.get(c.letter)
            if ec is None:
                if c.confidence > 0.9:
                    wrong.append(f"{t.id}.{c.id} not expected")
                continue
            for f in ("type", "role", "required", "identifier_scheme"):
                if getattr(c, f) != ec[f] and c.confidence > 0.9:
                    wrong.append(f"{t.id}.{c.id}.{f} {getattr(c, f)!r} at confidence {c.confidence}")
        for f in got.findings_for(t.id):
            assert 0.0 <= f.confidence <= 1.0
    assert wrong == []


def test_t1_rtl_sheets_and_persian_arabic_headers() -> None:
    fa, _, _ = _run(VARIANTS["fa"])
    ar, _, _ = _run(VARIANTS["ar"])
    assert all(s.rtl for s in fa.sheets) and all(s.rtl for s in ar.sheets)
    po_fa = next(t for t in fa.tables if t.table_object == "tblPO")
    assert [c.header for c in po_fa.columns][:2] == ["شماره_سفارش", "تاریخ_سفارش"]
    date_fa = po_fa.columns[1]
    assert (date_fa.type.value, date_fa.locale.calendar, date_fa.locale.date_storage) == (
        "date",
        "jalali",
        "text",
    )
    assert date_fa.locale.digit_set == "persian"
    po_ar = next(t for t in ar.tables if t.table_object == "tblPO")
    assert (po_ar.columns[1].locale.calendar, po_ar.columns[1].locale.digit_set) == ("hijri", "arabic_indic")
    # the calendar decision says why (here N2 decides on the whole column; a single 1403/11/05 could
    # not be told from Hijri, see test_w4_synthetic for that path)
    inv = next(t for t in fa.tables if t.sheet == "فاکتورها")
    finding = next(f for f in fa.findings_for(f"{inv.id}.{inv.columns[1].id}") if f.kind == "column_type")
    assert any("infer_column_calendar decided jalali" in e for e in finding.evidence)
    # Persian headers keep the zero-width non-joiner as written
    assert any("‌" in c.header for t in fa.tables for c in t.columns)


def test_t1_summary_title_block_totals_and_side_cells() -> None:
    got, _, _ = _run(VARIANTS["en"])
    summary = got.table("summary")
    assert (summary.range, summary.header_rows, summary.totals_rows) == ("A4:G34", [4], [35])
    kinds = {(f.kind, f.subject): f for f in got.findings}
    assert kinds[("title_rows", "summary")].value == "1,2,3"
    totals = kinds[("totals_rows", "summary")]
    assert totals.confidence >= 0.9 and any("SUM(C5:C34)" in e for e in totals.evidence)
    # the freight total beside Shipments and the check cells under Summary are not tables
    skipped = {f.subject for f in got.findings if f.kind == "block_skipped"}
    assert {"Shipments!J1:K1", "Summary!B37:C38"} <= skipped
    assert got.table("shipments").range == "A1:H295"


def test_t1_formula_columns_references_and_unresolved() -> None:
    got, _, _ = _run(VARIANTS["en"])
    by_col = {(r.table_id, r.column_id): r for r in got.formula_regions if r.table_id}
    amount_aed = by_col[("po_lines", "amount_aed")]
    assert amount_aed.formula_r1c1 == "=RC[-2]*RC[-1]" and amount_aed.cell_count == 1209
    mixed = next(c for c in got.table("po_lines").columns if c.id == "amount_aed")
    assert mixed.role == "mixed"
    role = next(f for f in got.findings_for("po_lines.amount_aed") if f.kind == "column_role")
    assert any("typed over" in e for e in role.evidence)
    cross = {(r.table_id, r.column_id, r.target_sheet) for r in got.references if r.kind == "cross_sheet"}
    assert ("summary", "ordered_aed", "PO_Lines") in cross
    assert ("payments", "debit_aed", "Invoices") in cross
    assert ("items", "gl_account", "Categories") in cross
    assert [u.location.range for u in got.unresolved] == ["C3"] and got.unresolved[0].kind == "indirect"
    assert len(got.formula_regions) == 25  # the expected dependency summary's region count


def test_t1_foreign_keys_orphan_and_lookalike() -> None:
    got, _, _ = _run(VARIANTS["en"])
    fks = {(k.table_id, k.column_id): k for k in got.foreign_keys}
    po_sup = fks[("po", "supplier")]
    assert (po_sup.target_table_id, po_sup.target_column_id) == ("suppliers", "code")
    assert po_sup.orphans == ("SUP-031",) and po_sup.confidence >= 0.9  # backed by the list validation
    cat = fks[("items", "category")]
    assert cat.lookalikes == 1 and cat.coverage == 1.0  # ي/ی spelling found through N3 match keys
    assert ("po_lines", "po_no") in fks and ("shipments", "po_no") in fks
    assert ("po", "po_no") not in fks  # the key side of a mutual inclusion is not a reference


def test_logistics_cross_workbook_references() -> None:
    got, _, _ = _run("Logistics.xlsx")
    expected = json.loads((FIXTURES / "expected" / "model_logistics.json").read_text(encoding="utf-8"))
    assert _compare(expected, got, ids=True, schemes=False) == []
    manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
    reading = manifest["logistics"]["cells_reading_purchases"]
    xrefs = [r for r in got.references if r.kind == "cross_workbook"]
    assert {r.target_workbook for r in xrefs} == {"Purchases.xlsx"}
    for cell in reading:
        sheet, ref = cell.split("!")
        row, col = parse_range_cell(ref)
        assert any(r.sheet == sheet and _inside(row, col, r.range) for r in xrefs), (
            f"{cell} reads Purchases.xlsx but no cross-workbook reference covers it"
        )
    assert {u.kind for u in got.unresolved} == {"missing_linked_file"}


def parse_range_cell(ref: str) -> tuple[int, int]:
    r1, c1, _, _ = parse_range(ref)
    return r1, c1


def _inside(row: int, col: int, rng: str) -> bool:
    r1, c1, r2, c2 = parse_range(rng)
    return r1 <= row <= r2 and c1 <= col <= c2


def test_discover_structure_returns_table_models_deterministically() -> None:
    path = FIXTURES / VARIANTS["fa"]
    structure = read_structure(path)
    a = discover_structure(as_cell_source(path), structure, today=TODAY)
    b = discover_structure(as_cell_source(path), structure, today=TODAY)
    assert all(isinstance(t, TableModel) for t in a)
    assert [t.model_dump_json() for t in a] == [t.model_dump_json() for t in b]
    full_a = discover(as_cell_source(path), structure, today=TODAY)
    full_b = discover(as_cell_source(path), structure, today=TODAY)
    assert full_a == full_b
    for t in a:
        TableModel.model_validate(t.model_dump(mode="json"))
