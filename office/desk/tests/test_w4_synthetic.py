"""W4 on synthetic sheets built in memory (no files): layouts the T1 workbooks do not have.

Every sheet here is made up for the test (codes like ``SYN-001``, names marked synthetic). Covered:
two tables side by side, a title block above a header, stacked tables, a merged two-row header on an
RTL Persian sheet with Jalali text dates in Persian digits and Rial amounts, a bilingual header, totals
rows by formula and by label, status columns from a list validation and from a formula comparison,
references to keys with an orphan and a ي/ی lookalike, free-form references that look like codes,
a unique quantity that is not a key, a two-column key, an Excel table object, blocks that are not
tables, the calendar decided from the workbook's serial dates or (with lower confidence) from the
headers' script, and determinism.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal

from desk.interfaces import (
    CellRecord,
    CellSource,
    DataValidation,
    Protection,
    SheetInfo,
    TableObject,
    WorkbookStructure,
)
from desk.model import formula as fm
from desk.model.discover import discover, discover_structure, slug
from desk.model.discover_layout import parse_range
from desk.types import Calendar, ColumnType, DigitSet, FileVersionRef

TODAY = dt.date(2026, 1, 1)


def _col(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n


def cell(
    sheet: str,
    ref: str,
    value: object,
    *,
    formula: str | None = None,
    fmt: str | None = None,
    merged: str | None = None,
) -> CellRecord:
    letters = "".join(ch for ch in ref if ch.isalpha())
    row = int(ref[len(letters) :])
    if isinstance(value, bool):
        kind, v = "b", value
    elif isinstance(value, int | float | Decimal):
        kind, v = "n", Decimal(str(value))
    elif isinstance(value, dt.datetime):
        kind, v = "d", value
    elif value is None:
        kind, v = "empty", None
    else:
        kind, v = "s", str(value)
    return CellRecord(
        sheet=sheet,
        ref=ref,
        row=row,
        col=_col(letters),
        type=kind,  # type: ignore[arg-type]
        value=v,
        formula=formula,
        formula_r1c1=fm.to_r1c1(formula, ref) if formula else None,
        number_format=fmt or ("yyyy-mm-dd" if kind == "d" else "General"),
        merged_in=merged,
    )


@dataclass
class MemSource:
    """An in-memory CellSource."""

    sheets: dict[str, list[CellRecord]]
    file: FileVersionRef | None = None

    def sheet_names(self) -> list[str]:
        return list(self.sheets)

    def cells(self, sheet: str, range: str | None = None) -> Iterator[CellRecord]:
        rect = parse_range(range) if range else None
        for c in sorted(self.sheets[sheet], key=lambda c: (c.row, c.col)):
            if rect is None or (rect[0] <= c.row <= rect[2] and rect[1] <= c.col <= rect[3]):
                yield c

    def cell(self, sheet: str, ref: str) -> CellRecord | None:
        return next((c for c in self.sheets[sheet] if c.ref == ref), None)


@dataclass
class Book:
    """Builder for a synthetic workbook."""

    sheets: dict[str, list[CellRecord]] = field(default_factory=dict)
    rtl: set[str] = field(default_factory=set)
    validations: list[DataValidation] = field(default_factory=list)
    tables: list[TableObject] = field(default_factory=list)

    def put(self, sheet: str, ref: str, value: object, **kw: object) -> None:
        self.sheets.setdefault(sheet, []).append(cell(sheet, ref, value, **kw))  # type: ignore[arg-type]

    def row(self, sheet: str, row: int, start: str, values: list[object], **kw: object) -> None:
        c0 = _col(start)
        for i, v in enumerate(values):
            if v is None:
                continue
            col, letters = c0 + i, ""
            while col:
                col, rem = divmod(col - 1, 26)
                letters = chr(65 + rem) + letters
            self.put(sheet, f"{letters}{row}", v, **kw)

    def build(self) -> tuple[CellSource, WorkbookStructure]:
        infos = tuple(
            SheetInfo(name, i, "visible", name in self.rtl, None, False, f"xl/worksheets/sheet{i + 1}.xml")
            for i, name in enumerate(self.sheets)
        )
        structure = WorkbookStructure(
            sheets=infos,
            table_objects=tuple(self.tables),
            defined_names=(),
            data_validations=tuple(self.validations),
            conditional_formats=(),
            external_links=(),
            protection=Protection(False, {}),
            has_macros=False,
        )
        return MemSource(self.sheets), structure


def run(book: Book):  # type: ignore[no-untyped-def]
    src, structure = book.build()
    return discover(src, structure, today=TODAY)


def col(table, header: str):  # type: ignore[no-untyped-def]
    return next(c for c in table.columns if c.header == header)


# ---------------------------------------------------------------------------


def test_side_by_side_tables_with_title_block() -> None:
    b = Book()
    s = "Report"
    b.put(s, "A1", "Stock report (synthetic)")
    b.row(s, 2, "A", ["Prepared", dt.datetime(2025, 6, 1)])
    b.row(s, 3, "A", ["Code", "Item", "Qty"])
    b.row(s, 3, "E", ["Region", "Target"])
    for i in range(6):
        b.row(s, 4 + i, "A", [f"SYN-{i + 1:03d}", f"Synthetic item {i}", 10 + i * 3])
    for i, region in enumerate(["North", "South", "East", "West"]):
        b.row(s, 4 + i, "E", [region, 1000 * (i + 1)], fmt="#,##0")
    got = run(b)
    assert [(t.id, t.range, t.header_rows) for t in got.tables] == [
        ("report_1", "A3:C9", [3]),
        ("report_2", "E3:F7", [3]),
    ]
    left, right = got.tables
    assert [c.header for c in left.columns] == ["Code", "Item", "Qty"]
    assert [c.id for c in right.columns] == ["region", "target"]
    assert col(right, "Target").type == ColumnType.amount
    assert left.keys[0].columns == ["code"]
    title = next(f for f in got.findings if f.kind == "title_rows" and f.subject == "report_1")
    assert title.value == "1,2"
    assert got.sheets[0].table_ids == ["report_1", "report_2"]


def test_stacked_tables_and_blocks_that_are_not_tables() -> None:
    b = Book()
    s = "Data"
    b.row(s, 1, "A", ["Entry", "Amount"])
    for i in range(4):
        b.row(s, 2 + i, "A", [f"E-{i + 1:02d}", 100 + i], fmt="#,##0.00")
    # blank row 6, second table
    b.row(s, 7, "A", ["Bank", "Account"])
    for i in range(3):
        b.row(s, 8 + i, "A", [f"Synthetic bank {i}", f"ACC-{i + 7:04d}"])
    # a key-value block and a header-less number block
    b.row(s, 1, "E", ["Report date", dt.datetime(2025, 3, 1)])
    b.row(s, 2, "E", ["Total", 410])
    for i in range(4):
        b.row(s, 20 + i, "A", [i, i * 2, i * 3])
    got = run(b)
    assert [t.range for t in got.tables] == ["A1:B5", "A7:B10"]
    skipped = {f.subject for f in got.findings if f.kind == "block_skipped"}
    assert {"Data!E1:F2", "Data!A20:C23"} <= skipped


def test_merged_two_row_header_rtl_persian_sheet() -> None:
    b = Book()
    s = "گزارش_خرید"
    b.rtl.add(s)
    b.put(s, "A1", "کد", merged="A1:A2")
    b.put(s, "B1", "مبلغ", merged="B1:C1")
    b.put(s, "B2", "ریال")
    b.put(s, "C2", "درهم")
    b.put(s, "D1", "تاریخ", merged="D1:D2")
    b.put(s, "E1", "وضعیت", merged="E1:E2")
    statuses = ["باز", "بسته", "باز", "لغو", "باز", "بسته", "باز", "بسته", "باز", "باز"]
    jalali = [
        f"۱۴۰۴/۰{1 + i % 6}/{10 + i:02d}".translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
        for i in range(10)
    ]
    for i in range(10):
        r = 3 + i
        b.put(s, f"A{r}", f"KH-{i + 1:03d}")
        b.put(s, f"B{r}", 1_250_000 * (i + 1), fmt="#,##0")
        b.put(s, f"C{r}", Decimal("125.5") * (i + 1), fmt="#,##0.00")
        b.put(s, f"D{r}", jalali[i])
        b.put(s, f"E{r}", statuses[i])
    b.put(s, "A13", "جمع")
    b.put(s, "B13", 68_750_000, formula="=SUM(B3:B12)", fmt="#,##0")
    b.validations.append(DataValidation(s, "E3:E200", "list", '"باز,بسته,لغو"'))
    # serial dates elsewhere in the workbook put the Jalali reading in range
    b.row("Log", 1, "A", ["Ref", "Date"])
    for i in range(3):
        b.row("Log", 2 + i, "A", [f"LG-{i + 1:02d}", dt.datetime(2025, 5, 1 + i)])
    got = run(b)
    t = next(t for t in got.tables if t.sheet == s)
    assert t.header_rows == [1, 2] and t.totals_rows == [13] and t.range == "A1:E12"
    assert [c.header for c in t.columns] == ["کد", "مبلغ / ریال", "مبلغ / درهم", "تاریخ", "وضعیت"]
    assert col(t, "مبلغ / ریال").header_cells == ["B1", "B2"]
    assert col(t, "کد").header_cells == ["A1"]
    assert [c.id for c in t.columns] == ["col_a", "col_b", "col_c", "col_d", "col_e"]
    assert t.id == "sheet1"  # no ASCII name to slug
    rial, dirham = col(t, "مبلغ / ریال"), col(t, "مبلغ / درهم")
    assert (rial.type, rial.locale.currency) == (ColumnType.amount, "IRR")
    assert (dirham.type, dirham.locale.currency) == (ColumnType.amount, "AED")
    date = col(t, "تاریخ")
    assert (date.type, date.locale.calendar, date.locale.date_storage) == (
        ColumnType.date,
        Calendar.jalali,
        "text",
    )
    assert date.locale.digit_set == DigitSet.persian and date.locale.date_order == "ymd"
    ev = next(f for f in got.findings_for(f"{t.id}.col_d") if f.kind == "column_type").evidence
    assert any("serial dates" in e for e in ev)  # N2 alone cannot tell 1404/0m/dd Jalali from Hijri
    assert col(t, "وضعیت").type == ColumnType.status
    assert t.keys[0].columns == ["col_a"]
    assert got.sheets[0].rtl is True


def test_calendar_from_header_script_without_serial_dates() -> None:
    b = Book()
    s = "سفارش"
    b.row(s, 1, "A", ["شماره", "تاریخ"])
    for i in range(5):
        b.row(s, 2 + i, "A", [f"SO-{i + 1:03d}", f"1404/02/{10 + i}"])
    got = run(b)
    date = got.tables[0].columns[1]
    assert date.locale.calendar == Calendar.jalali
    assert date.confidence <= 0.6  # a guess from the script, said so


def test_bilingual_header_and_label_totals() -> None:
    b = Book()
    s = "Lines"
    b.row(s, 1, "A", ["Code", "Name", "Qty"])
    b.row(s, 2, "A", ["کد", "نام", "تعداد"])
    for i in range(5):
        b.row(s, 3 + i, "A", [f"SYN-{i:02d}", f"Synthetic {i}", i + 1])
    b.row(s, 8, "A", ["Total", None, 15])  # labelled, typed total: lower confidence
    got = run(b)
    t = got.tables[0]
    assert t.header_rows == [1, 2] and t.totals_rows == [8]
    assert [c.header for c in t.columns] == ["Code / کد", "Name / نام", "Qty / تعداد"]
    assert [c.id for c in t.columns] == ["code", "name", "qty"]
    totals = next(f for f in got.findings if f.kind == "totals_rows")
    assert totals.confidence == 0.7


def test_data_row_in_two_scripts_is_not_a_header() -> None:
    b = Book()
    s = "Inline"
    b.row(s, 1, "A", ["Code", "Name"])
    b.row(s, 2, "A", ["SUP-001", "تامین‌کننده نمونه (ساختگی)"])
    b.row(s, 3, "A", ["SUP-002", "تامین‌کننده دوم (ساختگی)"])
    got = run(b)
    assert got.tables[0].header_rows == [1]


def test_status_keys_references_and_free_form_codes() -> None:
    b = Book()
    b.row("Vendors", 1, "A", ["Vendor", "Name"])
    names = ["شرکت الف", "شرکت بی", "شرکت جی", "شرکت دی"] + [f"شرکت نمونه {n}" for n in "ABCDEF"]
    for i in range(10):
        b.row("Vendors", 2 + i, "A", [f"V-{i + 1:02d}", names[i]])
    b.row("Bills", 1, "A", ["Bill", "Line", "Vendor", "Kind", "Note_Ref", "Units", "Amount", "Debit"])
    kinds = ["INV", "PAY", "INV", "INV", "PAY", "INV", "INV", "PAY", "INV", "INV", "PAY", "INV"]
    for i in range(12):
        r = 2 + i
        vendor = "V-99" if i == 5 else f"V-{i % 10 + 1:02d}"
        b.put("Bills", f"A{r}", f"B-{i // 2 + 1:03d}")
        b.put("Bills", f"B{r}", i % 2 + 1)
        b.put("Bills", f"C{r}", vendor)
        b.put("Bills", f"D{r}", kinds[i])
        b.put("Bills", f"E{r}", f"REF-{50000 + i * 7}", fmt="@")
        b.put("Bills", f"F{r}", [7, 3, 11, 5, 2, 13, 17, 19, 23, 29, 31, 37][i])
        b.put("Bills", f"G{r}", 100 + i, fmt="#,##0.00")
        b.put("Bills", f"H{r}", 0, formula=f'=IF(D{r}="INV",G{r},0)', fmt="#,##0.00")
    # a column of names with one Arabic yeh where the key has the Persian one
    b.row("Notes", 1, "A", ["Note", "Vendor name"])
    for i, n in enumerate(["شرکت الف", "شركت بی", "شرکت جی"]):
        b.row("Notes", 2 + i, "A", [f"N-{i + 1}", n])
    got = run(b)
    bills = got.table("bills")
    assert col(bills, "Kind").type == ColumnType.status  # compared with "INV" in column H
    assert col(bills, "Note_Ref").type == ColumnType.text  # code-like but text-formatted (@)
    assert col(bills, "Units").type == ColumnType.integer
    assert bills.keys[0].columns == ["bill", "line"]  # no single unique column; Units is not a key
    assert col(bills, "Vendor").identifier_scheme is None and col(bills, "Debit").role == "calculated"
    vendors = got.table("vendors")
    assert col(vendors, "Vendor").identifier_scheme == "other"
    fks = {(k.table_id, k.column_id): k for k in got.foreign_keys}
    vfk = fks[("bills", "vendor")]
    assert (vfk.target_table_id, vfk.target_column_id) == ("vendors", "vendor")
    assert vfk.orphans == ("V-99",) and vfk.coverage == 0.9  # 9 of 10 distinct values
    names_fk = fks[("notes", "vendor_name")]
    assert names_fk.lookalikes == 1 and names_fk.coverage == 1.0


def test_mixed_digit_codes_are_text_and_numbers_as_text_are_numbers() -> None:
    b = Book()
    s = "Refs"
    b.row(s, 1, "A", ["Ref", "Qty", "Phone"])
    refs = ["مرجع-۱۲۳۴۵", "مرجع-٢٣٤٥٦", "مرجع-۳۴۵۶۷", "مرجع-٤٥٦٧٨"]
    qty = ["۱۲", "۷", "۱٬۲۰۰", "۳۵"]
    phones = ["۰۲۱۲۲۳۳۴۴۵۵", "۰۲۱۶۶۷۷۸۸۹۹", "۰۹۱۲۰۰۰۰۰۰۱", "۰۴۴۱۲۳۴۵۶۷"]
    for i in range(4):
        b.row(s, 2 + i, "A", [refs[i], qty[i], phones[i]])
    got = run(b)
    t = got.tables[0]
    assert (col(t, "Ref").type, col(t, "Ref").locale.digit_set) == (ColumnType.text, DigitSet.mixed)
    assert (col(t, "Qty").type, col(t, "Qty").locale.digit_set) == (ColumnType.integer, DigitSet.persian)
    assert (col(t, "Phone").type, col(t, "Phone").locale.digit_set) == (ColumnType.text, DigitSet.persian)


def test_table_object_is_taken_as_declared() -> None:
    b = Book()
    s = "Orders"
    b.put(s, "A1", "Orders (synthetic)")
    b.row(s, 3, "A", ["Order", "Qty", "Price", "Amount"])
    for i in range(4):
        r = 4 + i
        b.row(s, r, "A", [f"O-{i + 1:03d}", i + 2, Decimal("9.5")], fmt="General")
        b.put(s, f"D{r}", Decimal("9.5") * (i + 2), formula=f"=B{r}*C{r}", fmt="#,##0.00")
    b.row(s, 8, "A", ["Total"])
    b.put(s, "D8", 133, formula="=SUBTOTAL(109,D4:D7)", fmt="#,##0.00")
    b.tables.append(
        TableObject("tblOrders", "tblOrders", s, "A3:D8", ("Order", "Qty", "Price", "Amount"), 1, 1, {}, "t1")
    )
    got = run(b)
    assert len(got.tables) == 1
    t = got.tables[0]
    assert (t.source, t.table_object, t.name, t.range, t.totals_rows) == (
        "table_object",
        "tblOrders",
        "tblOrders",
        "A3:D7",
        [8],
    )
    assert col(t, "Amount").role == "calculated" and col(t, "Price").type == ColumnType.decimal
    assert {f.kind for f in got.findings_for("orders")} >= {"table", "header_rows", "totals_rows", "key"}


def test_every_finding_has_confidence_and_evidence_and_output_is_deterministic() -> None:
    b = Book()
    b.row("S", 1, "A", ["Code", "Value"])
    for i in range(6):
        b.row("S", 2 + i, "A", [f"C-{i}", i * 1.5])
    src, structure = b.build()
    a = discover(src, structure, today=TODAY)
    c = discover(src, structure, today=TODAY)
    assert a == c
    assert discover_structure(src, structure, today=TODAY) == list(a.tables)
    for f in a.findings:
        assert 0.0 <= f.confidence <= 1.0 and f.evidence, f
    assert list(a.findings) == sorted(a.findings, key=lambda f: (f.kind, f.subject, f.value))


def test_empty_workbook_and_slugs() -> None:
    got = run(Book(sheets={"Empty": []}))
    assert got.tables == () and got.sheets[0].table_ids == []
    assert slug("Unit_Price") == "unit_price"
    assert slug("Total (AED)") == "total_aed"
    assert slug("مبلغ") is None
    assert slug("2025 plan") is None
