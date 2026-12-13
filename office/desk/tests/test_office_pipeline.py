"""Office pipeline: confinement, X1/X2-backed reads and edits, ETag guards, quality checks, the ledger."""

from __future__ import annotations

import sqlite3

import pytest
from office_util import FakeLibrary, make_xlsx

from desk.interfaces import DeskError, LibraryConflict, PathOutsideFolder
from desk.ledger.ledger import Ledger
from desk.pipeline import formats
from desk.pipeline.office import Office

ROOT = "/AI Workspace"


@pytest.fixture
def lib() -> FakeLibrary:
    lib = FakeLibrary()
    lib.mkdir(ROOT)
    lib.mkdir(ROOT + "/Finance")
    lib.upload(
        ROOT + "/Finance/budget.xlsx",
        make_xlsx([["Item", "Amount"], ["Rent", 1200], ["Food", 300], ["Total", "=SUM(B2:B3)"]]),
        None,
    )
    lib.upload("/private.txt", b"outside the desk", None)
    return lib


@pytest.fixture
def office(lib: FakeLibrary, tmp_path) -> Office:
    return Office(lib, ROOT, Ledger(tmp_path / "ledger.sqlite"), actor="run:r1 chat:c1")


def test_list_and_search_stay_inside_root(office: Office) -> None:
    top = office.list("/")
    assert [i["path"] for i in top["items"]] == ["/Finance"]
    found = office.search("budget")
    assert [r["path"] for r in found["results"]] == ["/Finance/budget.xlsx"]
    assert office.search("private")["results"] == []
    with pytest.raises(PathOutsideFolder):
        office.read("/../private.txt")


def test_read_xlsx_uses_reader(office: Office) -> None:
    out = office.read("/Finance/budget.xlsx")
    assert out["kind"] == "xlsx" and out["sheets"] == ["Budget"] and out["etag"]
    cells = {c["cell"]: c for c in out["cells"]}
    assert cells["B2"]["value"] == "1200" and cells["A2"]["value"] == "Rent"
    assert cells["B4"]["formula"] == "=SUM(B2:B3)"


def test_xlsx_edit_patches_value_keeps_formula_and_logs(office: Office, lib: FakeLibrary) -> None:
    etag = office.read("/Finance/budget.xlsx")["etag"]
    res = office.xlsx_edit("/Finance/budget.xlsx", [{"sheet": "Budget", "cell": "B2", "value": 1350}], etag)
    assert res["checks_passed"], res["checks"]
    assert {c["check"] for c in res["checks"]} == {"round_trip_sha256", "opens", "xlsx_cells_reread"}
    after = {c["cell"]: c for c in office.read("/Finance/budget.xlsx")["cells"]}
    assert after["B2"]["value"] == "1350" and after["B4"]["formula"] == "=SUM(B2:B3)"
    assert lib.uploads[-1][1] == etag  # uploaded with If-Match on the version that was read
    hist = office.history("/Finance/budget.xlsx")["entries"]
    assert hist[0]["tool"] == "office_xlsx_edit" and hist[0]["actor"] == "run:r1 chat:c1"
    assert hist[0]["before_etag"] == etag and hist[0]["before_sha256"] != hist[0]["after_sha256"]
    assert hist[0]["detail"]["cells"] == ["Budget!B2"]


def test_xlsx_edit_refuses_formula_cell_and_formula_value(office: Office) -> None:
    with pytest.raises(DeskError):
        office.xlsx_edit("/Finance/budget.xlsx", [{"sheet": "Budget", "cell": "B4", "value": 1}])
    with pytest.raises(DeskError, match="formulas cannot be written"):
        office.xlsx_edit("/Finance/budget.xlsx", [{"sheet": "Budget", "cell": "B2", "value": "=1+1"}])
    assert office.history()["entries"] == []


def test_stale_etag_is_refused(office: Office) -> None:
    with pytest.raises(DeskError, match="changed since"):
        office.xlsx_edit("/Finance/budget.xlsx", [{"sheet": "Budget", "cell": "B2", "value": 1}], "stale")


def test_create_never_overwrites_and_reads_back(office: Office) -> None:
    office.create("/Finance/new.xlsx", sheets={"Q1": [["Name", "Amount"], ["Rent", 1200]]})
    office.create("/Notes/../memo.docx" if False else "/memo.docx", text="سلام\nSecond line")
    office.create("/todo.md", text="# Todo")
    assert office.read("/memo.docx")["text"] == "سلام\nSecond line"
    assert office.read("/Finance/new.xlsx", sheet="Q1")["cells"][3]["value"] == "1200"
    with pytest.raises(LibraryConflict):
        office.create("/todo.md", text="again")


def test_write_text_create_then_replace(office: Office) -> None:
    a = office.write_text("/notes.txt", "one")
    b = office.write_text("/notes.txt", "two", expected_etag=a["etag"])
    assert office.read("/notes.txt")["text"] == "two" and b["checks_passed"]
    with pytest.raises(DeskError):
        office.write_text("/notes.txt", "three", expected_etag=a["etag"])
    with pytest.raises(DeskError):
        office.write_text("/x.xlsx", "nope")


def test_convert_xlsx_to_csv_and_docx_to_text(office: Office) -> None:
    out = office.convert("/Finance/budget.xlsx", "csv")
    assert out["content"].splitlines()[:2] == ["Item,Amount", "Rent,1200"]
    office.create("/a.docx", text="hello")
    assert office.convert("/a.docx", "text")["content"] == "hello"


def test_mkdir_logged(office: Office) -> None:
    office.mkdir("/Reports")
    assert office.list("/")["items"][1]["path"] == "/Reports"
    assert office.history()["entries"][0]["action"] == "mkdir"


def test_ledger_chain_detects_tampering(tmp_path) -> None:
    led = Ledger(tmp_path / "l.sqlite")
    for i in range(3):
        led.record(actor="a", tool="t", action="edit", path=f"/f{i}")
    assert led.verify() == (True, None)
    with pytest.raises(sqlite3.DatabaseError):
        led._db.execute("UPDATE ledger SET path = '/x' WHERE seq = 2")
    with pytest.raises(sqlite3.DatabaseError):
        led._db.execute("DELETE FROM ledger")
    led._db.execute("DROP TRIGGER ledger_no_update")
    led._db.execute("UPDATE ledger SET path = '/x' WHERE seq = 2")
    assert led.verify() == (False, 2)


def test_read_pdf_text_through_p1(office: Office, lib: FakeLibrary) -> None:
    from pathlib import Path

    pdf = Path(__file__).resolve().parents[2] / "fixtures" / "structure" / "invoice_en.pdf"
    lib.upload(ROOT + "/invoice.pdf", pdf.read_bytes(), None)
    out = office.read("/invoice.pdf")
    assert out["kind"] == "pdf" and out["page_count"] >= 1
    assert "invoice" in out["pages"][0]["text"].lower()
    assert office.convert("/invoice.pdf", "text")["content"].strip()


def test_cell_value_mapping() -> None:
    assert formats.cell_value(5) == {"type": "number", "value": "5"}
    assert formats.cell_value(1.5) == {"type": "number", "value": "1.5"}
    assert formats.cell_value(True) == {"type": "bool", "value": True}
    assert formats.cell_value(None) == {"type": "empty"}
    assert formats.cell_value("x") == {"type": "text", "value": "x"}
