"""W2 acceptance: 100,000 rows checked for ten rules within 5 seconds.

The workbook is generated in a temporary directory as raw OOXML and read once through X1 (the read is
timed and reported separately: the bound is on rule checking, which is W2's work).
"""

from __future__ import annotations

import time
from decimal import Decimal
from pathlib import Path

from rules_helpers import MemorySource, model
from xlsx_build import build, sheet_xml

from desk.model.rules import RuleEngine
from desk.types import (
    ColumnLocale,
    ColumnModel,
    ColumnType,
    KeyModel,
    SheetModel,
    TableModel,
    WorkbookModel,
)
from desk.xlsx.reader import as_cell_source

ROWS = 100_000
SHEET = "Ledger"
STATUSES = ["Open", "Paid", "Closed"]


def _istr(ref: str, text: str) -> str:
    return f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>'


def _num(ref: str, value: Decimal | int, formula: str | None = None) -> str:
    f = f"<f>{formula}</f>" if formula else ""
    return f'<c r="{ref}">{f}<v>{value}</v></c>'


def _generate(path: Path) -> None:
    head = "".join(
        _istr(f"{c}1", h)
        for c, h in zip(
            "ABCDEFGHIJ",
            ["Doc_No", "Supplier", "Status", "Qty", "Price", "Amount", "VAT", "Total", "Paid", "Balance"],
            strict=True,
        )
    )
    parts = [f'<row r="1">{head}</row>']
    balances: dict[str, Decimal] = {}
    for i in range(ROWS):
        r = i + 2
        sup = f"S{i % 50:03d}"
        qty = (i % 17) + 1
        price = Decimal(i % 1000) + Decimal("0.25")
        amount = qty * price
        vat = (amount * Decimal("0.05")).quantize(Decimal("0.01"))
        total = amount + vat
        paid = Decimal(i % 7) * 10
        bal = balances.get(sup, Decimal(0)) + total - paid
        balances[sup] = bal
        parts.append(
            f'<row r="{r}">'
            + _istr(f"A{r}", f"DOC-{i + 1:06d}")
            + _istr(f"B{r}", sup)
            + _istr(f"C{r}", STATUSES[i % 3])
            + _num(f"D{r}", qty)
            + _num(f"E{r}", price)
            + _num(f"F{r}", amount, f"D{r}*E{r}")
            + _num(f"G{r}", vat)
            + _num(f"H{r}", total)
            + _num(f"I{r}", paid)
            + _num(f"J{r}", bal)
            + "</row>"
        )
    parts.append(f'<row r="{ROWS + 2}"></row>')
    build(path, [(SHEET, sheet_xml("".join(parts), dimension=f"A1:J{ROWS + 1}"))])


def _model() -> WorkbookModel:
    def col(cid: str, letter: str, typ: ColumnType, role: str = "input") -> ColumnModel:
        return ColumnModel(
            id=cid, header=cid.title(), letter=letter, type=typ, role=role, locale=ColumnLocale()
        )

    cols = [
        col("doc_no", "A", ColumnType.identifier),
        col("supplier", "B", ColumnType.identifier),
        col("status", "C", ColumnType.status),
        col("qty", "D", ColumnType.integer),
        col("price", "E", ColumnType.amount),
        col("amount", "F", ColumnType.amount, "calculated"),
        col("vat", "G", ColumnType.amount),
        col("total", "H", ColumnType.amount),
        col("paid", "I", ColumnType.amount),
        col("balance", "J", ColumnType.amount),
    ]
    table = TableModel(
        id="ledger",
        name="Ledger",
        sheet=SHEET,
        range=f"A1:J{ROWS + 1}",
        header_rows=[1],
        first_data_row=2,
        last_data_row=ROWS + 1,
        source="inferred",
        columns=cols,
        keys=[KeyModel(id="pk", columns=["doc_no"], kind="primary", unique_ratio=1.0)],
        row_count=ROWS,
    )
    base = model("en")
    return base.model_copy(
        update={
            "tables": [table],
            "sheets": [SheetModel(name=SHEET, index=0, state="visible", rtl=False, table_ids=["ledger"])],
            "rules": [],
            "links": [],
            "defined_names": [],
        }
    )


def _rules() -> list:
    from pydantic import TypeAdapter

    from desk.types import Rule

    common = {
        "file_ids": ["fil_purchases"],
        "status": "inferred",
        "support": {"held": 0, "tested": 0},
        "source": {"kind": "data_fit"},
        "template": {"key": "rule.test"},
    }
    raw = [
        {
            "kind": "row_arithmetic",
            "id": "rul_p1",
            "table_id": "ledger",
            "target_column": "amount",
            "expression": "qty * price",
        },
        {
            "kind": "row_arithmetic",
            "id": "rul_p2",
            "table_id": "ledger",
            "target_column": "total",
            "expression": "total == amount + vat",
            "tolerance": {"absolute": "0.005"},
        },
        {
            "kind": "row_arithmetic",
            "id": "rul_p3",
            "table_id": "ledger",
            "target_column": "vat",
            "expression": "round(amount * 0.05, 2)",
            "tolerance": {"absolute": "0.01"},
        },
        {
            "kind": "running_balance",
            "id": "rul_p4",
            "table_id": "ledger",
            "balance_column": "balance",
            "expression": "prev(balance) + total - paid",
            "partition_by": ["supplier"],
        },
        {"kind": "unique", "id": "rul_p5", "table_id": "ledger", "columns": ["doc_no"], "match": "exact"},
        {
            "kind": "sequence",
            "id": "rul_p6",
            "table_id": "ledger",
            "column_id": "doc_no",
            "order": "strictly_increasing",
            "gaps_allowed": False,
            "pattern": "DOC-{n}",
        },
        {
            "kind": "status_domain",
            "id": "rul_p7",
            "table_id": "ledger",
            "column_id": "status",
            "values": STATUSES,
        },
        {
            "kind": "required",
            "id": "rul_p8",
            "table_id": "ledger",
            "columns": ["doc_no", "supplier", "qty"],
            "when": "status in ['Open', 'Paid'] or present(paid)",
        },
        {
            "kind": "formula_uniformity",
            "id": "rul_p9",
            "table_id": "ledger",
            "column_id": "amount",
            "formula_r1c1": "=RC[-2]*RC[-1]",
        },
        {
            "kind": "cross_equality",
            "id": "rul_p10",
            "left": {
                "kind": "column",
                "file_id": "fil_purchases",
                "table_id": "ledger",
                "column_id": "total",
                "key_column": "doc_no",
            },
            "right": {
                "kind": "aggregate",
                "file_id": "fil_purchases",
                "table_id": "ledger",
                "column_id": "total",
                "function": "sum",
                "group_by": "doc_no",
                "where": "qty > 0",
            },
        },
    ]
    adapter = TypeAdapter(Rule)
    return [adapter.validate_python({**common, **r}) for r in raw]


def test_hundred_thousand_rows_ten_rules_within_five_seconds(tmp_path: Path) -> None:
    path = tmp_path / "ledger.xlsx"
    t0 = time.perf_counter()
    _generate(path)
    t1 = time.perf_counter()
    source = MemorySource.load(as_cell_source(path))
    t2 = time.perf_counter()
    m = _model()
    rules = _rules()
    engine = RuleEngine()
    results = engine.check_all(rules, {"fil_purchases": source}, m)
    t3 = time.perf_counter()
    elapsed = t3 - t2
    print(f"\n100k rows: generate {t1 - t0:.2f}s, X1 read {t2 - t1:.2f}s, check 10 rules {elapsed:.2f}s")
    assert len(results) == 10
    for r in results:
        assert r.ok, (r.rule_id, r.violations[:2])
        assert r.support.tested == ROWS, r.rule_id
    assert source.reads[SHEET] == 1, "the sheet is read once for all rules"
    assert elapsed < 5.0, f"checking took {elapsed:.2f}s"
