"""The generic document-integrity engine, tested against three different example packs.

Trade import (PI, CI, PL, BL, COO), expense claim with receipts, and invoices against a contract: the
same engine, no document-specific code. All documents are synthetic (desk.integrity.samples).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io

import pytest

from desk.integrity import samples
from desk.integrity.case import CaseError, CaseStore
from desk.integrity.draft import approve_pack, draft_pack
from desk.integrity.expr import Evaluator, ExprError, fuzzy_ratio, iso6346, luhn, mod97, parse, to_number
from desk.integrity.extract import extract, lines_from_text, read_lines
from desk.integrity.pack import builtin_packs, load_pack
from desk.integrity.reconcile import annotated_copy
from desk.integrity.service import IntegrityService
from desk.ledger.ledger import Ledger

HUMAN = "dana.okafor@example.test"
PACKS = builtin_packs()


def _case(pid: str, broken: tuple[str, ...] = (), store: CaseStore | None = None) -> tuple[CaseStore, str]:
    s = store or CaseStore(":memory:", ledger=Ledger(":memory:"))
    cid = s.create(PACKS[pid], f"{pid} {broken}", "bot:Lead")
    for name, data in samples.CASES[pid](broken).items():
        s.add(cid, name, data, "bot:Lead")
    s.check(cid, "bot:Lead")
    return s, cid


@pytest.fixture(scope="module")
def trade() -> tuple[CaseStore, str]:
    return _case("trade-import")


# ---------------------------------------------------------------------------- the expression language


def test_expressions_compute_and_unknowns_stay_unknown() -> None:
    sc = {
        "A": {
            "total": "12,500.00",
            "lines": [{"q": 10, "p": 1000, "a": 10000}, {"q": 5, "p": 500, "a": 2500}],
        },
        "tol": {"money": 0.01},
    }
    e = Evaluator(sc)
    assert e.eval("sum(A.lines.a) ~= A.total") is True
    assert e.eval("every(A.lines, approx(row.q * row.p, row.a, tol.money))") is True
    assert e.eval("failing(A.lines, row.q > 6)") == [2]
    assert e.eval("B.total == A.total") is None  # a missing document is unknown, not false
    assert e.eval("not (1 > 2) and 3 >= 3") is True
    assert e.eval("ordered(['2026-01-02', '05.01.2026', '2026-02-01'])") is True
    assert e.eval("days('2026-01-01', '2026-01-31')") == 30
    assert e.eval("regex('8471.30', '\\d{4}\\.\\d{2}')") is True
    assert e.eval("lookup(t, 'meals')", {"t": {"Meals": 120}}) == 120


def test_expressions_never_reach_python() -> None:
    e = Evaluator({"A": {"x": 1}})
    for bad in ["__import__('os')", "open('/etc/passwd')", "eval('1')", "A.x.__class__.__bases__"]:
        with contextlib.suppress(ExprError):
            assert e.eval(bad) is None
    with pytest.raises(ExprError):
        parse("1 +")
    with pytest.raises(ExprError):
        parse("a" * 3000)
    with pytest.raises(ExprError):
        e.eval("regex('aaaa', '(a+)+$')")  # catastrophic backtracking pattern refused
    with pytest.raises(ExprError):
        parse("(" * 60 + "1" + ")" * 60)


def test_check_digits_and_fuzzy_names() -> None:
    assert iso6346("MSKU7563418") and not iso6346("MSKU7563419") and not iso6346("MSK7563418")
    assert luhn("4539 1488 0343 6467") and not luhn("4539 1488 0343 6468")
    assert mod97("DE89370400440532013000") and not mod97("DE89370400440532013001")
    assert fuzzy_ratio("Saffron Gate Trading LLC", "SAFFRON GATE TRADING L.L.C.") >= 0.85  # type: ignore[operator]
    assert fuzzy_ratio("Saffron Gate Trading", "Saffron Gold Traders") < 0.8  # type: ignore[operator]
    assert (
        to_number("USD 1,250.50") == 1250.5
        and to_number("6,030.00 KGS") == 6030
        and to_number("1.234,56") == 1234.56
    )
    assert to_number("R-55120") is None  # a code is not a negative number


def test_packs_are_validated_as_data() -> None:
    assert set(PACKS) >= {"trade-import", "expense-claim", "contract-invoices"}
    base = {
        "id": "p",
        "name": "P",
        "document_types": [{"id": "A", "name": "A", "fields": [{"name": "x", "labels": ["X"]}]}],
    }
    assert load_pack(base).status == "approved"
    with pytest.raises(ValueError, match="rule r"):
        load_pack({**base, "rules": [{"id": "r", "title": "t", "kind": "expr", "expr": "A.x +"}]})
    with pytest.raises(ValueError, match="needs items"):
        load_pack({**base, "rules": [{"id": "r", "title": "t", "kind": "sum", "total": "A.x"}]})
    with pytest.raises(ValueError, match="cannot be"):
        load_pack({**base, "document_types": [{"id": "row", "name": "x"}]})
    with pytest.raises(ValueError):
        load_pack({**base, "rules": [{"id": "r", "title": "t", "kind": "expr", "expr": "1", "unknown": 1}]})


# ---------------------------------------------------------------------------- extraction


def test_every_value_is_read_twice_with_a_citation(trade: tuple[CaseStore, str]) -> None:
    s, cid = trade
    ci = s.extractions(cid)["CI-2026-0412.pdf"]
    total = ci.fields["total"]
    assert total.agree and total.value == 17050.0
    assert total.a and total.b and total.a.citation and total.b.citation
    assert (
        total.a.citation.page == 1 and total.a.citation.text == "17,050.00" and len(total.a.citation.box) == 4
    )
    assert [r["hs_code"] for r in ci.values()["lines"]] == ["9405.42", "7616.99", "8536.90"]
    assert ci.fields["consignee"].value == "Saffron Gate Trading LLC"  # stops at the next label on the line
    bl = s.extractions(cid)["BL-LNHK2603118.pdf"]
    assert [r["container_no"] for r in bl.values()["containers"]] == ["MSKU7563418", "TGHU8875460"]


def test_a_disagreement_between_the_passes_is_a_check_a_human_resolves() -> None:
    pack = PACKS["expense-claim"]
    files = samples.expense_case()

    def model(dt, lines, file):  # a second pass (a model in production) that reads the total differently
        return {
            "merchant": "Falcon Taxi Co.",
            "receipt_no": "R-55121",
            "date": "2026-05-12",
            "currency": "AED",
            "total": "83.50",
        }

    lines = read_lines(files["receipt-R-55121.pdf"])
    ex = extract(lines, pack.doc_type("RCPT"), "receipt-R-55121.pdf", model)
    assert not ex.fields["total"].agree and ex.fields["total"].value is None
    assert ex.fields["receipt_no"].agree and ex.fields["receipt_no"].value == "R-55121"

    s = CaseStore(":memory:", second_pass=None)
    cid = s.create(pack, "x", "bot:Lead")
    for n, d in files.items():
        s.add(cid, n, d, "bot:Lead")
    s.second_pass = model
    s.add(
        cid, "receipt-R-55121.pdf", files["receipt-R-55121.pdf"] + b"\n%", "bot:Lead"
    )  # a new version, read by the model
    s.check(cid)
    ids = [b["id"] for b in s.blockers(cid)]
    assert "extract:receipt-R-55121.pdf:total" in ids
    with pytest.raises(CaseError, match="named human"):
        s.resolve_field(cid, "receipt-R-55121.pdf", "total", 38.5, "bot:Lead")
    s.resolve_field(cid, "receipt-R-55121.pdf", "total", 38.5, HUMAN)
    s.check(cid)
    assert s.blockers(cid) == []


def test_plain_text_reading_for_ocr_or_model_text() -> None:
    lines = lines_from_text("RECEIPT\nMerchant: Falcon Taxi Co.\nReceipt No: R-1\nAmount Paid: 12.00")
    ex = extract(lines, PACKS["expense-claim"].doc_type("RCPT"), "ocr.txt")
    assert ex.values()["total"] == 12.0 and ex.values()["receipt_no"] == "R-1"


# ---------------------------------------------------------------------------- packs end to end


@pytest.mark.parametrize("pid", ["trade-import", "expense-claim", "contract-invoices"])
def test_a_clean_case_passes_every_check(pid: str) -> None:
    s, cid = _case(pid)
    res = s.results(cid)
    assert res and all(r["status"] == "pass" for r in res), [r for r in res if r["status"] != "pass"]
    assert s.blockers(cid) == []


TRADE_BREAKS = {
    "ci_line_math": "rule:ci.line-math",
    "ci_total": "rule:ci.total",
    "pl_gross": "rule:pl-bl.gross-weight",
    "container_digit": "rule:bl.container-check-digit",
    "coo_origin": "rule:coo-ci.origin",
    "bl_date": "rule:dates.sequence",
    "consignee": "rule:parties.consignee",
    "pi_price": "rule:pi-ci.prices",
    "report_total": "report:shipment-report.xlsx:shipment-report",
    "hs_format": "rule:ci.hs-format",
}
EXPENSE_BREAKS = {
    "claim_total": "rule:claim.total",
    "receipt_amount": "rule:claim.receipt-amounts",
    "missing_receipt": "rule:claim.receipts-present",
    "out_of_period": "rule:claim.in-period",
    "over_limit": "rule:claim.category-limits",
    "sheet_amount": "report:claims-may.xlsx:finance-sheet",
}


@pytest.mark.parametrize(
    ("pid", "broken", "check"),
    [("trade-import", k, v) for k, v in TRADE_BREAKS.items()]
    + [("expense-claim", k, v) for k, v in EXPENSE_BREAKS.items()]
    + [("contract-invoices", "rate", "rule:inv.rate"), ("contract-invoices", "iban", "rule:inv.bank")],
)
def test_a_broken_document_is_caught_by_the_right_check(pid: str, broken: str, check: str) -> None:
    s, cid = _case(pid, (broken,))
    blockers = {b["id"] for b in s.blockers(cid)}
    assert check in blockers
    assert len(blockers) <= 3, blockers  # the mistake is pinned down, not a wall of red


def test_failing_lines_are_pointed_at() -> None:
    s, cid = _case("trade-import", ("ci_line_math",))
    c = next(r for r in s.results(cid) if r["id"] == "rule:ci.line-math")
    assert list(c["detail"]["values"].values()) == [[2]]


# ---------------------------------------------------------------------------- integrity chain and humans


def test_a_changed_document_makes_its_checks_stale_and_reopens_the_case() -> None:
    led = Ledger(":memory:")
    s, cid = _case("expense-claim", store=CaseStore(":memory:", ledger=led))
    assert s.approve(cid, HUMAN)["approved_by"] == HUMAN
    claim = samples.expense_case(("claim_total",))["EXP-2026-0091.pdf"]
    out = s.add(cid, "EXP-2026-0091.pdf", claim, "bot:Lead")
    assert out["version"] == 2 and out["sha256"] == hashlib.sha256(claim).hexdigest()
    res = {r["id"]: r for r in s.results(cid)}
    assert res["rule:claim.total"]["status"] == "stale" and res["rule:claim.total"]["changed"] == [
        "EXP-2026-0091.pdf"
    ]
    assert res["rule:receipts.currency"]["status"] == "stale"  # it reads the claim's currency
    assert s.summary(cid)["status"] == "open"
    with pytest.raises(CaseError, match="cannot be approved"):
        s.approve(cid, HUMAN)
    s.check(cid)
    assert {b["id"] for b in s.blockers(cid)} == {
        "rule:claim.total",
        "report:claims-may.xlsx:finance-sheet",
    }  # the sheet copied the old total
    assert [h["version"] for h in s.history(cid, "EXP-2026-0091.pdf")] == [1, 2]
    actions = [e["action"] for e in led.entries(limit=100)]
    assert "integrity.approve" in actions and actions.count("integrity.document") == 6  # five files, then v2
    assert led.verify() == (True, None)


def test_exceptions_need_a_named_human_and_a_reason_and_lapse_on_change() -> None:
    s, cid = _case("trade-import", ("coo_origin",))
    with pytest.raises(CaseError, match="named human"):
        s.accept_exception(cid, "rule:coo-ci.origin", "the chamber reissued it", "bot:Lead")
    with pytest.raises(CaseError, match="say why"):
        s.accept_exception(cid, "rule:coo-ci.origin", "ok", HUMAN)
    with pytest.raises(CaseError, match="named human"):
        s.approve(cid, "bot:Lead")
    s.accept_exception(
        cid,
        "rule:coo-ci.origin",
        "Final assembly in Vietnam; broker confirmed preferential origin does not apply.",
        HUMAN,
    )
    assert s.blockers(cid) == []
    assert s.approve(cid, HUMAN)["approved_by"] == HUMAN
    # a corrected certificate invalidates the exception and the approval
    s.add(
        cid,
        "COO-CCPIT-26-HK-03318.pdf",
        samples.trade_case()["COO-CCPIT-26-HK-03318.pdf"] + b"\n%v2",
        "bot:Lead",
    )
    c = next(r for r in s.results(cid) if r["id"] == "rule:coo-ci.origin")
    assert c["status"] == "stale" and c["exception"]["valid"] is False
    s.check(cid)
    assert s.blockers(cid) == []  # the corrected certificate passes on its own


# ---------------------------------------------------------------------------- Excel and reports


def test_reconciliation_annotates_a_copy_and_never_the_original() -> None:
    s, cid = _case("trade-import", ("report_total",))
    rec = s.reconciliations(cid)[0]
    bad = [c for c in rec["cells"] if c["status"] == "mismatch"]
    assert [(c["cell"], c["value"], c["source"]) for c in bad] == [("B6", 17075, 17050)]
    assert [c["cell"] for c in rec["cells"] if c["status"] == "unmapped"] == ["B10"]  # "checked by phone"
    original = s.data(cid, "shipment-report.xlsx")
    copy = annotated_copy(original, rec)
    assert s.data(cid, "shipment-report.xlsx") == original and copy != original
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(copy))
    assert "MISMATCH" in wb["Summary"]["B6"].comment.text and wb["Summary"]["B6"].fill.fgColor.rgb.endswith(
        "FFC7CE"
    )
    assert "Integrity" in wb.sheetnames


def test_reports_render_as_pdf_and_xlsx(trade: tuple[CaseStore, str]) -> None:
    s, cid = trade
    svc = IntegrityService(":memory:")
    svc.cases = s
    pdf = svc.report_pdf(cid)
    from desk.pdf.ingest import ingest
    from desk.pdf.textlayer import page_words

    text = page_words(ingest(pdf), 1).text
    assert "Document integrity report" in text and "Container numbers pass" in text
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(svc.report_xlsx(cid)))
    assert wb.sheetnames == ["Summary", "Checks", "Fields", "Reconciliation"]
    assert wb["Fields"].max_row > 50


def test_reconciliation_flags_rows_the_documents_do_not_have() -> None:
    from desk.integrity.reconcile import reconcile

    rep = PACKS["trade-import"].reports[0]
    files = samples.trade_case()
    s, cid = _case("trade-import")
    from desk.integrity.case import build_scope

    scope, _ = build_scope(PACKS["trade-import"], s.extractions(cid))
    wb = samples.workbook(
        {
            "Summary": [["Field", "Value"]],
            "Lines": [
                ["d", "q", "p", "a"],
                ["x", 1, 1, 1],
                ["x", 1, 1, 1],
                ["x", 1, 1, 1],
                ["extra", 1, 1, 1],
            ],
        }
    )
    rec = reconcile(wb, rep, scope, "shipment-report.xlsx")
    assert any(c["cell"] == "A5" and c["status"] == "missing_source" for c in rec["cells"])
    assert files  # synthetic data only


# ---------------------------------------------------------------------------- drafting packs


def test_a_drafted_pack_waits_for_a_human() -> None:
    files = samples.contract_case()
    p = draft_pack([(n, d) for n, d in files.items()], "my-contracts", "Drafted contracts")
    assert p.status == "draft"
    ids = {d.id for d in p.document_types}
    assert ids == {"SA", "I"}
    inv = next(d for d in p.document_types if d.id == "I")
    types = {f.name: f.type for f in inv.fields}
    assert (
        types["invoice_date"] == "date" and types["invoice_total"] == "money" and types["hours"] == "number"
    )
    with pytest.raises(CaseError, match="draft"):
        CaseStore(":memory:").create(p, "x", "bot:Lead")
    with pytest.raises(ValueError, match="named human"):
        approve_pack(p, "bot:Lead")
    ok = approve_pack(p, HUMAN)
    assert ok.status == "approved" and ok.approved_by == HUMAN


# ---------------------------------------------------------------------------- service and API


def test_the_api_keeps_human_steps_for_humans() -> None:
    from starlette.testclient import TestClient

    from desk.api.app import create_app

    tok = "t" * 40
    app = create_app(
        {"DESK_LEDGER_PATH": ":memory:", "DESK_TOKEN_SHA256": hashlib.sha256(tok.encode()).hexdigest()}
    )
    bot = {"authorization": f"Bearer {tok}", "x-forge-actor": "bot:Lead"}
    person = {**bot, "x-forge-user": HUMAN}
    with TestClient(app) as c:
        assert c.get("/api/v1/integrity/packs").status_code == 401
        packs = c.get("/api/v1/integrity/packs", headers=bot).json()
        assert {"trade-import", "expense-claim"} <= {p["id"] for p in packs}
        case = c.post(
            "/api/v1/integrity/cases", headers=bot, json={"pack": "contract-invoices", "title": "Q1"}
        ).json()
        for n, d in samples.contract_case(("rate",)).items():
            r = c.post(
                f"/api/v1/integrity/cases/{case['id']}/documents",
                headers=bot,
                json={"name": n, "data": base64.b64encode(d).decode()},
            )
            assert r.status_code == 201, r.text
        res = c.post(f"/api/v1/integrity/cases/{case['id']}/check", headers=bot).json()
        assert [b["id"] for b in res["blockers"]] == ["rule:inv.rate"]
        review = c.get(f"/api/v1/integrity/cases/{case['id']}/review", headers=bot).json()
        assert review[0]["recommended"] == 0 and len(review[0]["options"]) >= 2
        body = {
            "check": "rule:inv.rate",
            "reason": "Rate rise to 105 agreed by email on 2026-03-15 (amendment pending).",
        }
        assert (
            c.post(f"/api/v1/integrity/cases/{case['id']}/exceptions", headers=bot, json=body).status_code
            == 409
        )
        assert c.post(f"/api/v1/integrity/cases/{case['id']}/approve", headers=bot).status_code == 409
        assert (
            c.post(f"/api/v1/integrity/cases/{case['id']}/exceptions", headers=person, json=body).status_code
            == 200
        )
        ok = c.post(f"/api/v1/integrity/cases/{case['id']}/approve", headers=person).json()
        assert ok["approved_by"] == HUMAN
        assert c.get(f"/api/v1/integrity/cases/{case['id']}/report.pdf", headers=bot).content.startswith(
            b"%PDF"
        )
        # a bot's pack is a draft, whatever it claims
        y = PACKS["contract-invoices"].model_copy(update={"id": "team-contracts"})
        from desk.integrity.pack import dump_pack

        saved = c.post("/api/v1/integrity/packs", headers=bot, json={"yaml": dump_pack(y)}).json()
        assert saved["status"] == "draft"
        assert c.post("/api/v1/integrity/packs/team-contracts/approve", headers=bot).status_code == 409
        assert (
            c.post("/api/v1/integrity/packs/team-contracts/approve", headers=person).json()["status"]
            == "approved"
        )
        bad = c.post(
            "/api/v1/integrity/packs", headers=person, json={"yaml": "id: x\nname: x\ndocument_types: []"}
        )
        assert bad.status_code == 400
