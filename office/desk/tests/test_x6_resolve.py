"""X6 operation resolver: PLAN acceptance, every T1 scenario, typing per column, refusals, limits."""

from __future__ import annotations

import datetime as dt
import time
from decimal import Decimal

import pytest
from x6_util import (
    BOOKS,
    OPS,
    append,
    build_ledger,
    load_model,
    ops,
    scenario,
    set_cell,
    table_of,
    update,
)

from desk.normalize.dates import to_calendar
from desk.types import AiAccess, AppendRowOp, FileVersionRef, Reason, ReasonCode, WriteCellOp
from desk.xlsx.reader import as_cell_source, read_details
from desk.xlsx.resolve import ResolveLimits, ResolveOptions, iter_written_cells, resolve, resolve_path

EN, FA, AR = (load_model(x) for x in ("en", "fa", "ar"))
FILE = {"en": EN.file.file_id, "fa": FA.file.file_id, "ar": AR.file.file_id}
MODELS = {"en": EN, "fa": FA, "ar": AR}


def run(lang: str, *items: dict, options: ResolveOptions | None = None):
    return resolve_path(ops(*items), MODELS[lang], BOOKS[lang][0], options=options)


def only_issue(res) -> Reason:
    assert not res.resolved
    assert len(res.issues) == 1, res.issues
    return res.issues[0]


def written(res) -> dict[str, object]:
    return {f"{s}!{c}": v.model_dump(mode="json") for s, c, v in iter_written_cells(res.resolved)}


# ---------------------------------------------------------------------------
# PLAN acceptance
# ---------------------------------------------------------------------------

PO_KEY_SPELLINGS = {
    "latin": "PO-2025-0240",
    "persian_digits": "PO-۲۰۲۵-۰۲۴۰",
    "arabic_digits": "PO-٢٠٢٥-٠٢٤٠",
    "mixed_and_padded": " PO-۲۰25-٠٢٤0 ",
}


@pytest.mark.parametrize("lang", ["en", "fa", "ar"])
@pytest.mark.parametrize("spelling", sorted(PO_KEY_SPELLINGS))
def test_update_row_on_po_by_po_number_resolves_in_every_variant(lang: str, spelling: str) -> None:
    po = table_of(MODELS[lang], "po")
    res = run(lang, update(FILE[lang], "po", {"po_no": PO_KEY_SPELLINGS[spelling]}, buyer="Z.Q."))
    assert not res.issues, res.issues
    [op] = res.resolved
    assert isinstance(op, WriteCellOp)
    buyer = next(c for c in po.columns if c.id == "buyer")
    assert (op.sheet, op.cell) == (po.sheet, f"{buyer.letter}241")
    assert op.value.model_dump(mode="json") == {"type": "text", "value": "Z.Q."}
    assert (op.table_id, op.column_id, op.op_index) == ("po", "buyer", 0)
    assert op.row_key == {"po_no": PO_KEY_SPELLINGS[spelling]}


def test_missing_key_is_an_issue_not_a_guess() -> None:
    issue = only_issue(run("en", update(FILE["en"], "po", {"po_no": "PO-2025-0999"}, buyer="x")))
    assert issue.code == ReasonCode.unknown_key
    assert issue.op_index == 0
    assert issue.params["table_id"] == "po"
    assert issue.params["row_key"] == "po_no=PO-2025-0999"


def test_near_miss_key_is_not_matched() -> None:
    # one digit off, and a prefix of a real key: never a nearest match
    for key in ("PO-2025-024", "PO-2025-02400", "PO 2025 0240x"):
        assert only_issue(run("en", update(FILE["en"], "po", {"po_no": key}, buyer="x"))).code == (
            ReasonCode.unknown_key
        )


@pytest.mark.parametrize("lang", ["en", "fa", "ar"])
def test_duplicate_key_is_an_issue_not_a_guess(lang: str) -> None:
    issue = only_issue(run(lang, update(FILE[lang], "invoices", {"inv_no": "SI-25-0005"}, supplier_ref="R")))
    assert issue.code == ReasonCode.duplicate_key
    assert issue.params["table_id"] == "invoices"
    assert issue.params["rows"] == "5,224"


def test_toman_value_into_rial_row_is_flagged() -> None:
    # SI-25-0001 is an IRR invoice: its amounts are Rial
    res = run("fa", update(FILE["fa"], "invoices", {"inv_no": "SI-25-0001"}, net="۱۹۴٬۱۹۵٬۰۰۰ تومان"))
    issue = only_issue(res)
    assert issue.code == ReasonCode.unit_mismatch
    assert issue.column_id == "net"
    assert issue.params["given"] == "toman" and issue.params["expected"] == "rial"
    assert issue.address is not None and issue.address.cell == "F2"
    # the same amount written in Rial is accepted
    ok = run("fa", update(FILE["fa"], "invoices", {"inv_no": "SI-25-0001"}, net="۱٬۹۴۱٬۹۵۰٬۰۰۰ ریال"))
    assert not ok.issues
    assert ok.resolved[0].value.model_dump(mode="json") == {"type": "number", "value": "1941950000"}


def test_toman_into_rial_on_append_with_row_currency() -> None:
    row = dict(
        po_no="PO-2025-0306",
        line_no=3,
        item_code="ITM-0042",
        supplier="SUP-015",
        quantity=1,
        unit_price="۱۲۰٬۰۰۰ تومان",
        currency="IRR",
    )
    issue = only_issue(run("en", append(FILE["en"], "po_lines", row)))
    assert issue.code == ReasonCode.unit_mismatch
    assert (issue.column_id, issue.row_offset, issue.params["table_id"]) == ("unit_price", 0, "po_lines")
    # IRT rows hold Toman: Rial written into them is the same trap the other way round
    issue = only_issue(
        run("en", append(FILE["en"], "po_lines", {**row, "unit_price": "1200 ریال", "currency": "IRT"}))
    )
    assert issue.code == ReasonCode.unit_mismatch
    ok = run("en", append(FILE["en"], "po_lines", {**row, "unit_price": "120000 ریال"}))
    assert not ok.issues
    assert written(ok)["PO_Lines!F1212"] == {"type": "number", "value": "120000"}


def test_toman_into_fixed_rial_column_and_currency_mismatch(tmp_path) -> None:
    path, model = build_ledger(tmp_path)
    fid = model.file.file_id

    def go(**values):
        return resolve_path(ops(update(fid, "ledger", {"code": "A-1"}, **values)), model, path)

    assert only_issue(go(amount_irr="50 تومان")).code == ReasonCode.unit_mismatch
    assert only_issue(go(amount_toman="500 ریال")).code == ReasonCode.unit_mismatch
    assert only_issue(go(amount_irr="12 USD")).code == ReasonCode.currency_mismatch
    assert only_issue(go(amount_irr="12 ريال")).code == ReasonCode.currency_mismatch  # Arabic yeh: ambiguous
    res = go(amount_irr="۵۰۰ ریال", amount_toman="۵۰ تومان")
    assert not res.issues
    assert {o.column_id: o.value.model_dump(mode="json")["value"] for o in res.resolved} == {
        "amount_irr": "500",
        "amount_toman": "50",
    }


# ---------------------------------------------------------------------------
# Every T1 scenario
# ---------------------------------------------------------------------------

IMPACT_SCENARIOS = [1, 2, 3, 4, 5, 6, 7, 8, 10]
REFUSED_SCENARIOS = [9, 11, 12]


@pytest.mark.parametrize("n", IMPACT_SCENARIOS)
def test_t1_scenario_resolves_to_the_expected_direct_cells(n: int) -> None:
    s = scenario(n)
    res = resolve_path(OPS.validate_python(s["ops"]), EN, BOOKS["en"][0])
    assert not res.issues, res.issues
    expected = {
        f"{d['address']['sheet']}!{d['address']['cell']}": d["after"] for d in s["impact_report"]["direct"]
    }
    got = written(res)
    assert got.keys() == expected.keys()
    for ref, value in expected.items():
        if value["type"] == "number" and got[ref]["type"] == "date":
            # the impact report reads the written date back as its serial (1900 system)
            serial = (dt.date.fromisoformat(got[ref]["value"]) - dt.date(1899, 12, 30)).days
            assert Decimal(serial) == Decimal(value["value"]), ref
        elif value["type"] == "number":
            assert Decimal(got[ref]["value"]) == Decimal(value["value"]), ref
        else:
            assert got[ref] == value, ref
    for d in s["impact_report"]["direct"]:
        op = next(o for o in res.resolved if o.op_index == d["op_index"])
        assert op.table_id == d["table_id"]


def test_t1_appends_go_to_the_next_row_and_fill_every_formula_column() -> None:
    res = resolve_path(OPS.validate_python(scenario(1)["ops"]), EN, BOOKS["en"][0])
    [op] = res.resolved
    assert isinstance(op, AppendRowOp)
    assert (op.row, op.style_from_row, op.table_object) == (1212, 1211, "tblLines")
    assert op.formula_cells == ["H1212", "I1212", "J1212"]
    res = resolve_path(OPS.validate_python(scenario(7)["ops"]), EN, BOOKS["en"][0])
    [op] = res.resolved
    assert (op.row, op.style_from_row, op.table_object) == (587, 586, None)
    assert op.formula_cells == ["F587", "H587"]  # debit lookup and running balance


@pytest.mark.parametrize("n", REFUSED_SCENARIOS)
def test_t1_refused_scenario_gives_the_expected_issue(n: int) -> None:
    s = scenario(n)
    res = resolve_path(OPS.validate_python(s["ops"]), EN, BOOKS["en"][0])
    assert not res.resolved
    expected = s["op_resolution"]["issues"]
    assert len(res.issues) == len(expected)
    for got, want in zip(res.issues, expected, strict=True):
        assert got.code.value == want["code"]
        assert got.op_index == want["op_index"]
        assert got.column_id == want.get("column_id")
        assert got.params["table_id"] == want["params"]["table_id"]
        if "address" in want:
            assert got.address is not None
            assert got.address.model_dump(mode="json") == want["address"]


@pytest.mark.parametrize("lang", ["fa", "ar"])
@pytest.mark.parametrize("n", [4, 5, 10, 11, 12])
def test_t1_update_scenarios_on_the_persian_and_arabic_books(lang: str, n: int) -> None:
    s = scenario(n)
    raw = [{**o, "file_id": FILE[lang]} for o in s["ops"]]
    res = resolve_path(OPS.validate_python(raw), MODELS[lang], BOOKS[lang][0])
    if s["expected_outcome"] == "refused":
        assert [i.code.value for i in res.issues] == [i["code"] for i in s["op_resolution"]["issues"]]
    else:
        assert not res.issues, res.issues
        cells = {c.split("!")[1] for c in written(res)}
        assert cells == {d["address"]["cell"] for d in s["impact_report"]["direct"]}


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------


def test_composite_key_with_a_number_written_as_text_in_persian_digits() -> None:
    res = run("en", update(FILE["en"], "po_lines", {"po_no": "PO-2025-0302", "line_no": "۱"}, quantity=7))
    assert not res.issues
    assert res.resolved[0].cell == "E1199"


def test_key_with_lookalike_letters_matches() -> None:
    # Categories stores Persian yeh and kaf; the bot writes Arabic yeh
    res = run("en", update(FILE["en"], "categories", {"category": "قطعات يدكي"}, category_en="Spares"))
    assert not res.issues, res.issues
    assert res.resolved[0].cell == "B2"


def test_two_stored_keys_differing_only_by_lookalikes_are_a_duplicate(tmp_path) -> None:
    path, model = build_ledger(tmp_path)
    fid = model.file.file_id
    for written_key in ("کد-2", "كد-٢", "کد-۲"):
        res = resolve_path(ops(update(fid, "ledger", {"code": written_key}, amount_irr="1")), model, path)
        issue = only_issue(res)
        assert issue.code == ReasonCode.duplicate_key
        assert issue.params["rows"] == "3,4"


def test_wrong_key_columns() -> None:
    issue = only_issue(run("en", update(FILE["en"], "po_lines", {"po_no": "PO-2025-0302"}, quantity=1)))
    assert issue.code == ReasonCode.key_columns_missing
    assert issue.params["expected"] == "po_no,line_no"


def test_changing_a_key_to_an_existing_key_is_a_duplicate() -> None:
    res = run("en", update(FILE["en"], "po", {"po_no": "PO-2025-0240"}, po_no="PO-2025-0241"))
    assert only_issue(res).code == ReasonCode.duplicate_key
    res = run("en", update(FILE["en"], "po", {"po_no": "PO-2025-0240"}, po_no="PO-2025-7777"))
    assert not res.issues


# ---------------------------------------------------------------------------
# Columns and cells
# ---------------------------------------------------------------------------


def test_calculated_and_unknown_columns_are_refused() -> None:
    res = run("en", update(FILE["en"], "po", {"po_no": "PO-2025-0240"}, total_aed="1", nonsense="x"))
    codes = {(i.code, i.column_id) for i in res.issues}
    assert codes == {(ReasonCode.calculated_column, "total_aed"), (ReasonCode.unknown_column, "nonsense")}
    assert all(
        i.params["table_id"] == "po" and i.params["row_key"] == "po_no=PO-2025-0240" for i in res.issues
    )


def test_unknown_table() -> None:
    issue = only_issue(run("en", update(FILE["en"], "nope", {"id": "1"}, x="1")))
    assert issue.code == ReasonCode.unknown_table and issue.params["table_id"] == "nope"


def test_formula_in_an_input_column_is_refused(tmp_path) -> None:
    path, model = build_ledger(tmp_path)
    issue = only_issue(
        resolve_path(ops(update(model.file.file_id, "ledger", {"code": "A-1"}, name="x")), model, path)
    )
    assert (issue.code, issue.column_id) == (ReasonCode.formula_cell, "name")
    assert issue.address is not None and issue.address.cell == "F2"


def test_formula_cell_outside_tables_is_refused(tmp_path) -> None:
    path, model = build_ledger(tmp_path)
    res = resolve_path(ops(set_cell(model.file.file_id, "Params", "B2", 5)), model, path)
    assert only_issue(res).code == ReasonCode.formula_cell
    ok = resolve_path(ops(set_cell(model.file.file_id, "Params", "B1", "43")), model, path)
    assert ok.resolved[0].value.model_dump(mode="json") == {"type": "number", "value": "43"}


def test_set_cell_rules() -> None:
    fid = FILE["en"]
    ok = run("en", set_cell(fid, "Summary", "B3", "EUR"), set_cell(fid, "Summary", "B2", "2025-12-31"))
    assert not ok.issues
    assert written(ok) == {
        "Summary!B3": {"type": "text", "value": "EUR"},
        "Summary!B2": {"type": "date", "value": "2025-12-31", "serial": None},
    }
    cases = {
        ("Summary", "C35"): ReasonCode.not_input_cell,  # totals row of the summary table
        ("Summary", "B4"): ReasonCode.not_input_cell,  # header
        ("Summary", "A10"): ReasonCode.op_not_allowed,  # input column of a table: use update_row
        ("Summary", "C3"): ReasonCode.formula_cell,  # the INDIRECT cell, outside tables
        ("PO_Lines", "H6"): ReasonCode.calculated_column,
        ("Nowhere", "A1"): ReasonCode.missing_sheet,
    }
    for (sheet, cell), code in cases.items():
        assert only_issue(run("en", set_cell(fid, sheet, cell, 1))).code == code, (sheet, cell)


def test_merged_non_anchor_is_refused(tmp_path) -> None:
    path, model = build_ledger(tmp_path)
    fid = model.file.file_id
    assert only_issue(resolve_path(ops(set_cell(fid, "Params", "D1", "x")), model, path)).code == (
        ReasonCode.merged_non_anchor
    )
    assert not resolve_path(ops(set_cell(fid, "Params", "C1", "x")), model, path).issues


def test_same_cell_written_twice_is_refused() -> None:
    res = run(
        "en",
        update(FILE["en"], "po", {"po_no": "PO-2025-0240"}, buyer="a"),
        update(FILE["en"], "po", {"po_no": "PO-۲۰۲۵-۰۲۴۰"}, buyer="b"),
    )
    issue = only_issue(res)
    assert issue.code == ReasonCode.op_not_allowed and issue.op_index == 1
    assert issue.params["other_op_index"] == 0


# ---------------------------------------------------------------------------
# Typing per column
# ---------------------------------------------------------------------------


def _po_update(lang: str, **values):
    return run(lang, update(FILE[lang], "po", {"po_no": "PO-2025-0240"}, **values))


def test_dates_follow_the_column_calendar_and_storage() -> None:
    iso = dt.date(2025, 3, 1)
    jalali = to_calendar(iso, "jalali")  # 1403/12/11
    persian = jalali.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
    # Persian book: Jalali text in Persian digits, from ISO or from Jalali written either way
    for given in ("2025-03-01", jalali, persian):
        res = _po_update("fa", po_date=given)
        assert not res.issues, (given, res.issues)
        assert res.resolved[0].value.model_dump(mode="json") == {"type": "text", "value": persian}
    # Arabic book: Hijri text in Arabic-Indic digits
    hijri = to_calendar(iso, "hijri").translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
    res = _po_update("ar", po_date="2025-03-01")
    assert res.resolved[0].value.model_dump(mode="json") == {"type": "text", "value": hijri}
    # English book: a serial date
    res = _po_update("en", po_date="2025-03-01")
    assert res.resolved[0].value.model_dump(mode="json") == {
        "type": "date",
        "value": "2025-03-01",
        "serial": None,
    }


def test_date_in_another_calendar_or_ambiguous_is_an_issue() -> None:
    assert only_issue(_po_update("en", po_date="1403/12/11")).code == ReasonCode.calendar_mismatch
    assert only_issue(_po_update("fa", po_date="01/03/2025")).code == ReasonCode.calendar_mismatch
    assert only_issue(_po_update("fa", po_date="1 Ramadan 1446")).code == ReasonCode.calendar_mismatch
    assert only_issue(_po_update("en", po_date="03/04/2025")).code == ReasonCode.unparseable_value
    assert only_issue(_po_update("en", po_date="not a date")).code == ReasonCode.unparseable_value
    assert only_issue(_po_update("en", po_date=20250301)).code == ReasonCode.type_mismatch


def test_text_date_keeps_the_columns_own_format(tmp_path) -> None:
    path, model = build_ledger(tmp_path)
    res = resolve_path(
        ops(update(model.file.file_id, "ledger", {"code": "A-1"}, date="2025-03-21")), model, path
    )
    assert not res.issues
    assert res.resolved[0].value.model_dump(mode="json") == {"type": "text", "value": "۱۴۰۴/۰۱/۰۱"}
    loose = (
        model.tables[0]
        .columns[1]
        .model_copy(
            update={"locale": model.tables[0].columns[1].locale.model_copy(update={"calendar": None})}
        )
    )
    cols = [loose if c.id == "date" else c for c in model.tables[0].columns]
    model2 = model.model_copy(update={"tables": [model.tables[0].model_copy(update={"columns": cols})]})
    res = resolve_path(
        ops(update(model.file.file_id, "ledger", {"code": "A-1"}, date="1404/01/01")), model2, path
    )
    assert only_issue(res).code == ReasonCode.ambiguous_calendar


def test_numbers_and_identifiers() -> None:
    fid = FILE["en"]
    key = {"po_no": "PO-2025-0302", "line_no": 1}
    good = run("en", update(fid, "po_lines", key, quantity="۱۲", unit_price="1,250.75"))
    assert not good.issues
    assert [o.value.model_dump(mode="json")["value"] for o in good.resolved] == ["12", "1250.75"]
    for values, code in [
        ({"quantity": "abc"}, ReasonCode.unparseable_value),
        ({"quantity": "2.5"}, ReasonCode.type_mismatch),
        ({"quantity": True}, ReasonCode.type_mismatch),
        ({"quantity": "12%"}, ReasonCode.type_mismatch),
        ({"unit_price": "12/5"}, ReasonCode.unparseable_value),
        ({"unit_price": "1,2345"}, ReasonCode.unparseable_value),
        ({"supplier": "SUP-۰۱۵"}, ReasonCode.digit_set_mismatch),
        ({"quantity": None}, ReasonCode.required_missing),
    ]:
        issue = only_issue(run("en", update(fid, "po_lines", key, **values)))
        assert issue.code == code, (values, issue)
        assert issue.column_id == next(iter(values))
        assert issue.params["row_key"] == "po_no=PO-2025-0302; line_no=1"


def test_iban_scheme_is_checked() -> None:
    fid = FILE["en"]
    bad = run("en", update(fid, "suppliers", {"code": "SUP-001"}, iban="AE070331234567890123457"))
    assert only_issue(bad).code == ReasonCode.unparseable_value
    good = run("en", update(fid, "suppliers", {"code": "SUP-001"}, iban="AE070331234567890123456"))
    assert not good.issues


# ---------------------------------------------------------------------------
# Appends
# ---------------------------------------------------------------------------

LINE = dict(
    po_no="PO-2025-0306",
    line_no=3,
    item_code="ITM-0042",
    supplier="SUP-015",
    quantity=1,
    unit_price="10",
    currency="USD",
)


def test_several_rows_and_several_appends_chain_rows_and_styles() -> None:
    fid = FILE["en"]
    res = run(
        "en",
        append(fid, "po_lines", LINE, {**LINE, "line_no": 4}),
        append(fid, "po_lines", {**LINE, "line_no": 5}),
    )
    assert not res.issues
    rows = [(o.op_index, o.row_offset, o.row, o.style_from_row) for o in res.resolved]
    assert rows == [(0, 0, 1212, 1211), (0, 1, 1213, 1212), (1, 0, 1214, 1213)]


def test_append_refusals() -> None:
    fid = FILE["en"]
    issue = only_issue(run("en", append(fid, "po_lines", {**LINE, "amount": "5"})))
    assert (issue.code, issue.column_id, issue.row_offset) == (ReasonCode.calculated_column, "amount", 0)
    missing = {k: v for k, v in LINE.items() if k != "supplier"}
    issue = only_issue(run("en", append(fid, "po_lines", missing)))
    assert (issue.code, issue.column_id) == (ReasonCode.required_missing, "supplier")
    # Summary has a totals row right under its data
    issue = only_issue(run("en", append(fid, "summary", {"code": "SUP-031"})))
    assert issue.code == ReasonCode.op_not_allowed and issue.params["table_id"] == "summary"


def test_typed_over_constant_in_the_last_row_cannot_be_filled_down(tmp_path) -> None:
    path, model = build_ledger(tmp_path, last_total_constant=True)
    res = resolve_path(ops(append(model.file.file_id, "ledger", {"code": "N-1"})), model, path)
    issue = only_issue(res)
    assert (issue.code, issue.column_id) == (ReasonCode.calculated_column, "total")
    assert issue.address is not None and issue.address.cell == "E4"


def test_append_into_a_non_empty_row_is_refused(tmp_path) -> None:
    path, model = build_ledger(tmp_path)
    fid = model.file.file_id
    row = {"code": "N-1", "amount_irr": "5"}
    assert not resolve_path(ops(append(fid, "ledger", row)), model, path).issues  # row 5 is free
    issue = only_issue(resolve_path(ops(append(fid, "ledger", row, {**row, "code": "N-2"})), model, path))
    assert issue.code == ReasonCode.op_not_allowed  # row 6 holds a note
    assert issue.address is not None and issue.address.cell == "A6"


def test_append_on_a_protected_sheet_is_refused() -> None:
    sheets = [s.model_copy(update={"protected": s.name == "PO_Lines"}) for s in EN.sheets]
    model = EN.model_copy(update={"sheets": sheets})
    res = resolve(ops(append(FILE["en"], "po_lines", LINE)), model, as_cell_source(BOOKS["en"][0]))
    assert only_issue(res).code == ReasonCode.op_not_allowed


# ---------------------------------------------------------------------------
# Workbook gates, scope and limits
# ---------------------------------------------------------------------------


def test_read_only_model_held_table_and_unconfirmed_model() -> None:
    ro = EN.model_copy(update={"ai_access": AiAccess(level="read_only")})
    res = resolve(
        ops(update(FILE["en"], "po", {"po_no": "PO-2025-0240"}, buyer="x")),
        ro,
        as_cell_source(BOOKS["en"][0]),
    )
    assert only_issue(res).code == ReasonCode.workbook_read_only_for_ai
    res = run(
        "en",
        update(FILE["en"], "po", {"po_no": "PO-2025-0240"}, buyer="x"),
        options=ResolveOptions(held_tables=frozenset({"po"})),
    )
    assert only_issue(res).code == ReasonCode.table_held_for_drift
    res = run(
        "en",
        update(FILE["en"], "po", {"po_no": "PO-2025-0240"}, buyer="x"),
        options=ResolveOptions(require_confirmed_model=True),
    )
    assert only_issue(res).code == ReasonCode.model_not_confirmed


def test_source_of_another_version_is_refused() -> None:
    other = FileVersionRef(file_id=EN.file.file_id, version_id="fv_other", sha256="0" * 64)
    src = as_cell_source(BOOKS["en"][0], other)
    res = resolve(ops(update(FILE["en"], "po", {"po_no": "PO-2025-0240"}, buyer="x")), EN, src)
    assert only_issue(res).code == ReasonCode.base_version_mismatch
    same = as_cell_source(BOOKS["en"][0], EN.file)
    assert not resolve(ops(update(FILE["en"], "po", {"po_no": "PO-2025-0240"}, buyer="x")), EN, same).issues


def test_other_files_and_file_ops_are_skipped_with_indexes_kept() -> None:
    items = [
        {"op": "rename", "file_id": "fil_other", "new_name": "x.xlsx"},
        update("fil_other", "po", {"po_no": "PO-2025-0240"}, buyer="x"),
        update(FILE["en"], "po", {"po_no": "PO-2025-0240"}, buyer="y"),
    ]
    res = resolve_path(ops(*items), EN, BOOKS["en"][0])
    assert [o.op_index for o in res.resolved] == [2]
    bad = resolve_path(
        ops(*items[:2], update(FILE["en"], "po", {"po_no": "x"}, buyer="y")), EN, BOOKS["en"][0]
    )
    assert only_issue(bad).op_index == 2


def test_limits_are_typed_and_enforced() -> None:
    lim = ResolveLimits(max_ops=2)
    items = [update(FILE["en"], "po", {"po_no": f"PO-2025-02{i:02d}"}, buyer="x") for i in range(40, 43)]
    issue = only_issue(run("en", *items, options=ResolveOptions(limits=lim)))
    assert issue.code == ReasonCode.op_not_allowed and issue.params["limit"] == "max_ops"
    lim = ResolveLimits(max_rows_per_op=1)
    issue = only_issue(
        run("en", append(FILE["en"], "po_lines", LINE, LINE), options=ResolveOptions(limits=lim))
    )
    assert issue.params["limit"] == "max_rows_per_op"
    lim = ResolveLimits(max_issues=3)
    items = [update(FILE["en"], "po", {"po_no": f"PO-2025-9{i:03d}"}, buyer="x") for i in range(10)]
    res = run("en", *items, options=ResolveOptions(limits=lim))
    assert len(res.issues) == 4 and res.issues[-1].params["limit"] == "max_issues"
    lim = ResolveLimits(max_table_rows=100)
    issue = only_issue(
        run(
            "en",
            update(FILE["en"], "po", {"po_no": "PO-2025-0240"}, buyer="x"),
            options=ResolveOptions(limits=lim),
        )
    )
    assert issue.params["limit"] == "max_table_rows"


def test_without_details_resolve_still_works_from_cells_alone() -> None:
    src = as_cell_source(BOOKS["en"][0])
    res = resolve(OPS.validate_python(scenario(1)["ops"]), EN, src)
    assert not res.issues
    with_details = resolve(
        OPS.validate_python(scenario(1)["ops"]), EN, src, details=read_details(BOOKS["en"][0])
    )
    assert res == with_details


def test_model_table_object_out_of_step_with_the_file_is_refused() -> None:
    t = table_of(EN, "po_lines").model_copy(update={"last_data_row": 1200})
    model = EN.model_copy(update={"tables": [t if x.id == "po_lines" else x for x in EN.tables]})
    res = resolve_path(ops(append(FILE["en"], "po_lines", LINE)), model, BOOKS["en"][0])
    assert only_issue(res).code == ReasonCode.base_version_mismatch


def test_issue_always_names_op_table_key_and_column() -> None:
    res = run(
        "en",
        update(FILE["en"], "po", {"po_no": "PO-2025-0240"}, buyer=True),
        append(FILE["en"], "po_lines", {**LINE, "quantity": "x"}),
    )
    assert len(res.issues) == 2
    a, b = res.issues
    assert (a.op_index, a.column_id, a.params["table_id"], a.params["row_key"]) == (
        0,
        "buyer",
        "po",
        "po_no=PO-2025-0240",
    )
    assert (b.op_index, b.row_offset, b.column_id, b.params["table_id"]) == (1, 0, "quantity", "po_lines")
    assert a.address is not None and b.address is not None


class _CountingSource:
    def __init__(self, inner) -> None:
        self.inner = inner
        self.scans: list[tuple[str, str | None]] = []

    @property
    def file(self):
        return self.inner.file

    def sheet_names(self):
        return self.inner.sheet_names()

    def cells(self, sheet, range=None):
        self.scans.append((sheet, range))
        return self.inner.cells(sheet, range)

    def cell(self, sheet, ref):
        return self.inner.cell(sheet, ref)


def test_each_table_is_scanned_once_whatever_the_number_of_ops() -> None:
    fid = FILE["en"]
    items = [update(fid, "po", {"po_no": f"PO-2025-{i:04d}"}, buyer=f"B{i}") for i in range(1, 201)]
    items.append(append(fid, "po_lines", *({**LINE, "line_no": 10 + i} for i in range(50))))
    src = _CountingSource(as_cell_source(BOOKS["en"][0]))
    t0 = time.perf_counter()
    res = resolve(ops(*items), EN, src)
    elapsed = time.perf_counter() - t0
    assert not res.issues
    assert len(res.resolved) == 250
    assert sorted(s for s, _ in src.scans) == ["PO", "PO_Lines"]
    assert elapsed < 10, elapsed
