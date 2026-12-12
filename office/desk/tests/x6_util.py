"""Shared helpers for the X6 resolver and hygiene tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from pydantic import TypeAdapter
from xlsx_build import build, sheet_xml

from desk.types import ColumnLocale, ColumnModel, KeyModel, Op, SheetModel, TableModel, WorkbookModel

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
PURCHASES = FIXTURES / "purchases"
EXPECTED = PURCHASES / "expected"
BOOKS = {
    "en": (PURCHASES / "Purchases.xlsx", EXPECTED / "model_en.json"),
    "fa": (PURCHASES / "خرید.xlsx", EXPECTED / "model_fa.json"),
    "ar": (PURCHASES / "مشتريات.xlsx", EXPECTED / "model_ar.json"),
}
OPS = TypeAdapter(list[Op])
EVIDENCE = [{"kind": "instruction", "work_item_id": "itm_fixture_scenario"}]


def load_model(lang: str) -> WorkbookModel:
    return WorkbookModel.model_validate_json(BOOKS[lang][1].read_text(encoding="utf-8"))


def scenario(n: int) -> dict[str, Any]:
    return json.loads((EXPECTED / f"scenario_S{n:02d}.json").read_text(encoding="utf-8"))


def pv(value: Any) -> dict[str, Any]:
    return {"value": value, "evidence": EVIDENCE}


def update(file_id: str, table: str, key: dict[str, Any], **values: Any) -> dict[str, Any]:
    return {
        "op": "update_row",
        "file_id": file_id,
        "table": table,
        "key": key,
        "values": {k: pv(v) for k, v in values.items()},
    }


def append(file_id: str, table: str, *rows: dict[str, Any]) -> dict[str, Any]:
    return {
        "op": "append_rows",
        "file_id": file_id,
        "table": table,
        "rows": [{k: pv(v) for k, v in r.items()} for r in rows],
    }


def set_cell(file_id: str, sheet: str, cell: str, value: Any) -> dict[str, Any]:
    return {"op": "set_cell", "file_id": file_id, "sheet": sheet, "cell": cell, "value": pv(value)}


def ops(*items: dict[str, Any]) -> list[Any]:
    return OPS.validate_python(list(items))


def table_of(model: WorkbookModel, table_id: str) -> TableModel:
    return next(t for t in model.tables if t.id == table_id)


# --- a small synthetic workbook unlike the fixtures, to show nothing is fixture-specific -------------


def _c(ref: str, value: Any = None, formula: str | None = None) -> str:
    if formula is not None:
        return f'<c r="{ref}"><f>{escape(formula)}</f></c>'
    if isinstance(value, str):
        return f'<c r="{ref}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
    return f'<c r="{ref}"><v>{value}</v></c>'


def _row(r: int, cells: list[str]) -> str:
    return f'<row r="{r}">{"".join(cells)}</row>'


LEDGER_ROWS = [
    ("A-1", "۱۴۰۳/۰۱/۰۵", 1000, 10, '=UPPER("x")'),  # a formula typed into the input column name
    ("كد-۲", "۱۴۰۳/۰۲/۰۱", 2000, 20, None),  # Arabic kaf and Persian digit
    ("کد-2", "۱۴۰۳/۰۳/۰۱", 3000, 30, None),  # Persian kaf and Latin digit: same key folded
]


def build_ledger(
    tmp: Path, *, below: bool = True, last_total_constant: bool = False
) -> tuple[Path, WorkbookModel]:
    """A two-sheet workbook (an RTL-style ledger with Jalali text dates in Persian digits, a Rial and a
    Toman column and a calculated total; a parameter sheet with a formula and a merge) and its model."""
    rows = [
        _row(
            1,
            [
                _c("A1", "کد"),
                _c("B1", "تاریخ"),
                _c("C1", "مبلغ ریال"),
                _c("D1", "مبلغ تومان"),
                _c("E1", "جمع"),
                _c("F1", "نام"),
            ],
        )
    ]
    for i, (code, date, rial, toman, name_formula) in enumerate(LEDGER_ROWS, start=2):
        name = _c(f"F{i}", formula=name_formula[1:]) if name_formula else _c(f"F{i}", f"n{i}")
        rows.append(
            _row(
                i,
                [
                    _c(f"A{i}", code),
                    _c(f"B{i}", date),
                    _c(f"C{i}", rial),
                    _c(f"D{i}", toman),
                    _c(f"E{i}", 3300)
                    if last_total_constant and i == 4
                    else _c(f"E{i}", formula=f"C{i}+D{i}*10"),
                    name,
                ],
            )
        )
    if below:
        rows.append(_row(6, [_c("A6", "note below the table")]))
    ledger = sheet_xml("".join(rows), dimension="A1:F6")
    params = sheet_xml(
        _row(1, [_c("A1", "Rate"), _c("B1", 42), _c("C1", "merged")]) + _row(2, [_c("B2", formula="B1*2")]),
        after='<mergeCells count="1"><mergeCell ref="C1:D1"/></mergeCells>',
        dimension="A1:D2",
    )
    path = build(tmp / "ledger.xlsx", [("دفتر", ledger), ("Params", params)])

    base = load_model("en")
    cols = [
        ColumnModel(id="code", header="کد", letter="A", type="identifier", role="input", required=True),
        ColumnModel(
            id="date",
            header="تاریخ",
            letter="B",
            type="date",
            role="input",
            locale=ColumnLocale(digit_set="persian", calendar="jalali", date_storage="text"),
        ),
        ColumnModel(
            id="amount_irr",
            header="مبلغ ریال",
            letter="C",
            type="amount",
            role="input",
            locale=ColumnLocale(currency="IRR", unit="rial"),
        ),
        ColumnModel(
            id="amount_toman",
            header="مبلغ تومان",
            letter="D",
            type="amount",
            role="input",
            locale=ColumnLocale(currency="IRR", unit="toman"),
        ),
        ColumnModel(
            id="total",
            header="جمع",
            letter="E",
            type="amount",
            role="calculated",
            formula_r1c1="=RC[-2]+RC[-1]*10",
            locale=ColumnLocale(currency="IRR", unit="rial"),
        ),
        ColumnModel(id="name", header="نام", letter="F", type="text", role="input"),
    ]
    table = TableModel(
        id="ledger",
        name="دفتر",
        sheet="دفتر",
        range="A1:F4",
        header_rows=[1],
        first_data_row=2,
        last_data_row=4,
        source="inferred",
        columns=cols,
        keys=[KeyModel(id="pk", columns=["code"], kind="primary", unique_ratio=1.0)],
        row_count=3,
    )
    model = base.model_copy(
        update={
            "sheets": [
                SheetModel(name="دفتر", index=0, state="visible", rtl=True, table_ids=["ledger"]),
                SheetModel(name="Params", index=1, state="visible", rtl=False),
            ],
            "tables": [table],
            "links": [],
            "rules": [],
            "unresolved": [],
            "defined_names": [],
        }
    )
    return path, model
