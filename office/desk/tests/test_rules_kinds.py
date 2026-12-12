"""W2 rule kinds on small generated sheets (Persian and Arabic text, both digit sets, three calendars)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from rules_helpers import MemorySource
from test_rules_grammar import _mini_model, _rule

from desk.model.rules import RuleEngine, load_rule
from desk.types import ColumnLocale, ColumnType, DigitSet

ENGINE = RuleEngine()


def _run(cols: list[tuple[str, str, ColumnType]], rows: list[list[Any]], rule: dict[str, Any], locales=None):
    m = _mini_model(cols)
    if locales:
        t = m.tables[0]
        new_cols = [
            c.model_copy(update={"locale": locales[c.id]}) if c.id in locales else c for c in t.columns
        ]
        m = m.model_copy(update={"tables": [t.model_copy(update={"columns": new_cols})]})
    src = MemorySource.from_rows("S", [[c[0] for c in cols], *rows])
    return ENGINE.check(load_rule(rule, m).rule, {"fil_purchases": src}, m)


DATE_COLS = [
    ("k", "A", ColumnType.identifier),
    ("ordered", "B", ColumnType.date),
    ("shipped", "C", ColumnType.date),
]


def test_date_order_across_calendars_and_digit_sets() -> None:
    rows = [
        ["r1", dt.date(2025, 3, 1), "۱۴۰۳/۱۲/۱۵"],  # Jalali 1403-12-15 = 2025-03-05: in order
        ["r2", dt.date(2025, 3, 10), "1403/12/15"],  # after the Jalali date: reversed
        ["r3", Decimal(45721), "۱۴۰۳/۱۲/۱۵"],  # serial 45721 = 2025-03-05: equal dates are allowed
        ["r4", "not a date", "1403/12/16"],
        ["r5", dt.date(2025, 1, 1), None],  # skipped (skip_empty)
    ]
    locales = {"shipped": ColumnLocale(calendar="jalali", date_storage="text", digit_set=DigitSet.persian)}
    rule = _rule(kind="date_order", table_id="t", columns=["ordered", "shipped"], allow_equal=True)
    res = _run(DATE_COLS, rows, rule, locales)
    assert res.support.tested == 4
    by_row = {v.row: v for v in res.violations}
    assert set(by_row) == {3, 5}
    assert by_row[3].detail.key == "rule.date_order.reversed"
    assert by_row[3].expected.value == "2025-03-05" and by_row[3].actual.value == "2025-03-10"
    assert by_row[5].detail.key == "rule.date_order.unparseable"
    strict = _run(
        DATE_COLS,
        [rows[0], ["r9", dt.date(2025, 3, 5), "1403/12/15"]],
        {**rule, "allow_equal": False},
        locales,
    )
    assert [v.row for v in strict.violations] == [3]


def test_date_order_not_skipping_empty() -> None:
    rule = _rule(kind="date_order", table_id="t", columns=["ordered", "shipped"], skip_empty=False)
    res = _run(DATE_COLS, [["r1", dt.date(2025, 1, 1), None]], rule)
    assert res.violations[0].detail.key == "rule.date_order.empty"


UNIT_COLS = [
    ("k", "A", ColumnType.identifier),
    ("cur", "B", ColumnType.text),
    ("amount", "C", ColumnType.amount),
]


def test_unit_consistency_selector_and_written_units() -> None:
    rows = [
        ["r1", "AED", 100],
        ["r2", "USD", "250 AED"],  # amount says AED, row says USD
        ["r3", "دلار", "۱۲ $"],  # Persian currency word, both USD
        ["r4", "??", 5],  # unknown selector
        ["r5", "IRR", "۱۲۰ تومان"],
    ]
    rule = _rule(kind="unit_consistency", table_id="t", column_ids=["amount"], selector_column="cur")
    res = _run(UNIT_COLS, rows, rule)
    assert res.support.tested == 5
    assert {v.row: v.detail.key for v in res.violations} == {
        3: "rule.unit_consistency.currency",
        5: "rule.unit_consistency.selector",
    }
    rial = _rule(kind="unit_consistency", table_id="t", column_ids=["amount"], unit="rial")
    res = _run(UNIT_COLS, rows, rial)
    assert {v.row: v.detail.key for v in res.violations} == {6: "rule.unit_consistency.unit"}


def test_toman_column_is_compared_in_rial() -> None:
    cols = [("k", "A", ColumnType.identifier), ("a", "B", ColumnType.amount), ("b", "C", ColumnType.amount),
            ("total", "D", ColumnType.amount)]  # fmt: skip
    locales = {"b": ColumnLocale(unit="toman")}
    rule = _rule(kind="row_arithmetic", table_id="t", target_column="total", expression="a + b")
    res = _run(cols, [["r1", 1000, 100, 2000], ["r2", 1000, "۱۰۰ ریال", 1100]], rule, locales)
    assert res.ok, res.violations  # 100 toman = 1000 rial; an explicit 'ریال' is not converted again


STATUS_COLS = [("k", "A", ColumnType.identifier), ("status", "B", ColumnType.status)]


def test_status_domain_exact_and_folded() -> None:
    rows = [["r1", "پیش‌نویس"], ["r2", "پيش‌نويس"], ["r3", "Closed"], ["r4", None]]  # r2: Arabic yeh
    values = ["پیش‌نویس", "Open"]
    folded = _run(
        STATUS_COLS, rows, _rule(kind="status_domain", table_id="t", column_id="status", values=values)
    )
    assert folded.support.tested == 3 and [v.row for v in folded.violations] == [4]
    exact = _run(
        STATUS_COLS,
        rows,
        _rule(kind="status_domain", table_id="t", column_id="status", values=values, match="exact"),
    )
    assert [v.row for v in exact.violations] == [3, 4]


def test_status_transition_against_previous_version() -> None:
    m = _mini_model(STATUS_COLS)
    rule = load_rule(
        _rule(
            kind="status_transition",
            table_id="t",
            column_id="status",
            key_columns=["k"],
            states=["Draft", "Open", "Closed"],
            allowed=[
                {"from_state": "Draft", "to_state": "Open"},
                {"from_state": "Open", "to_state": "Closed"},
            ],
        ),
        m,
    ).rule
    prev = MemorySource.from_rows(
        "S", [["k", "status"], ["A", "Draft"], ["B", "Open"], ["C", "Closed"], ["D", "Open"]]
    )
    cur = MemorySource.from_rows(
        "S", [["k", "status"], ["B", "Draft"], ["A", "Open"], ["C", "Closed"], ["D", "Gone"], ["E", "Draft"]]
    )
    res = ENGINE.check(rule, {"fil_purchases": cur}, m, previous={"fil_purchases": prev})
    assert res.support.tested == 4  # E is new
    assert {v.row_key["k"]: v.detail.key for v in res.violations} == {
        "B": "rule.status_transition.not_allowed",
        "D": "rule.status_transition.unknown_state",
    }


BAL_COLS = [
    ("k", "A", ColumnType.identifier),
    ("party", "B", ColumnType.identifier),
    ("day", "C", ColumnType.integer),
    ("debit", "D", ColumnType.amount),
    ("credit", "E", ColumnType.amount),
    ("balance", "F", ColumnType.amount),
]


def test_running_balance_partitions_order_and_opening() -> None:
    rows = [
        ["e1", "P", 2, 50, 0, 150],
        ["e2", "Q", 1, 10, 0, 110],
        ["e3", "P", 1, 0, 0, 100],  # first by day for P: opening 100
        ["e4", "P", 3, 0, 30, 125],  # should be 120
        ["e5", "Q", 2, 0, 5, 105],
    ]
    rule = _rule(
        kind="running_balance",
        table_id="t",
        balance_column="balance",
        expression="prev(balance) + debit - credit",
        partition_by=["party"],
        order_by=["day"],
        opening_balance="100",
        tolerance={"absolute": "0.005"},
    )
    res = _run(BAL_COLS, rows, rule)
    assert res.support.tested == 5
    (v,) = res.violations
    assert v.row_key == {"k": "e4"} and v.expected.value == Decimal(120)
    # the next row of P compares with the stored (wrong) balance: no cascade
    rows.append(["e6", "P", 4, 5, 0, 130])
    assert len(_run(BAL_COLS, rows, rule).violations) == 1


CROSS_COLS = [
    ("k", "A", ColumnType.identifier),
    ("grp", "B", ColumnType.identifier),
    ("v", "C", ColumnType.amount),
]


def test_cross_equality_grouped_scalar_and_cell() -> None:
    m = _mini_model(CROSS_COLS)
    src = MemorySource.from_rows(
        "S",
        [
            ["k", "grp", "v"],
            ["r1", "G1", 10, None, 30],
            ["r2", "G1", 5],
            ["r3", "G2", 7],
            ["r4", "G2", 8],
        ],
    )
    agg = {
        "kind": "aggregate",
        "file_id": "fil_purchases",
        "table_id": "t",
        "column_id": "v",
        "function": "sum",
    }
    # grouped vs grouped, the right side filtered: G1 is 15 on the left and 10 on the right
    rule = load_rule(
        _rule(
            kind="cross_equality",
            left={**agg, "group_by": "grp"},
            right={**agg, "group_by": "grp", "where": "v > 6"},
        ),
        m,
    ).rule
    res = ENGINE.check(rule, {"fil_purchases": src}, m)
    assert res.support.tested == 2
    (v,) = res.violations
    assert (
        v.detail.params["group"] == "G1" and v.expected.value == Decimal(10) and v.actual.value == Decimal(15)
    )
    # scalar vs cell: the sum of v equals the total typed in E2 (outside the table columns)
    cell = {"kind": "cell", "address": {"sheet": "S", "cell": "E2"}}
    ok = load_rule(_rule(kind="cross_equality", left=agg, right=cell), m).rule
    assert ENGINE.check(ok, {"fil_purchases": src}, m).ok


def test_unique_composite_key_with_digit_sets() -> None:
    cols = [("k", "A", ColumnType.identifier), ("line", "B", ColumnType.integer)]
    rows = [["PO-1", 1], ["PO-1", 2], ["PO-۱", 1], [None, None], ["PO-2", 1]]
    folded = _run(cols, rows, _rule(kind="unique", table_id="t", columns=["k", "line"]))
    assert folded.support.tested == 4 and sorted(v.row for v in folded.violations) == [2, 4]
    exact = _run(cols, rows, _rule(kind="unique", table_id="t", columns=["k", "line"], match="exact"))
    assert exact.ok
