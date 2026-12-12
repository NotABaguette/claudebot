"""W2 rule expression grammar: parsing, load-time rejection, fuzzing and value semantics."""

from __future__ import annotations

import ast
import contextlib
import inspect
import string
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from rules_helpers import MemorySource, model

import desk.model.rules as rules_mod
from desk.interfaces import RuleEvaluator
from desk.model.rules import (
    MAX_DEPTH,
    RuleEngine,
    RuleLimitExceeded,
    RuleLoadError,
    compile_condition,
    compile_expression,
    fold_text,
    load_rule,
)
from desk.normalize.keys import match_key
from desk.types import (
    ColumnLocale,
    ColumnModel,
    ColumnType,
    DefinedName,
    ExcelError,
    KeyModel,
    SheetModel,
    TableModel,
    WorkbookModel,
)

COLS = ["qty", "unit_price", "amount", "net", "vat", "total", "status", "balance", "debit", "credit"]


# ---------------------------------------------------------------------------
# Accepted expressions and conditions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "qty * unit_price",
        "amount == qty * unit_price",
        "amount = qty * unit_price",
        "qty * unit_price = amount",
        "(net + vat) * 1.05 - 3",
        "-qty + +unit_price",
        "round(net * 0.05, 2)",
        "round(net, -2)",
        "abs(net - vat)",
        "min(net, vat, total)",
        "max(net, 0)",
        "coalesce(vat, 0) + net",
        "net / 3",
    ],
)
def test_expressions_compile(text: str) -> None:
    ex = compile_expression(text, COLS, target="amount")
    assert ex.kind == "expression"
    assert set(ex.columns) <= set(COLS)


def test_equation_target_is_split_off() -> None:
    ex = compile_expression("total == net + vat", COLS, target="total")
    assert ex.target == "total"
    assert ex.columns == ("net", "vat")
    same = compile_expression("net + vat", COLS, target="total")
    assert same.target is None and same.columns == ex.columns


@pytest.mark.parametrize(
    "text",
    [
        "status == 'Delivered'",
        'status = "Delivered"',
        "status != 'Closed' and present(amount)",
        "not empty(net) or qty > 0",
        "status in ['Draft', 'Approved', \"Ordered\"]",
        "status not in ['Cancelled']",
        "qty in [1, 2, -3]",
        "status == 'تحویل_شده'",
        "status = 'تم_التسليم'",
        "(qty > 0 and net >= 1) or not (vat <> 0)",
        "true",
        "net + vat <= total",
    ],
)
def test_conditions_compile(text: str) -> None:
    assert compile_condition(text, COLS).kind == "condition"


def test_prev_only_in_running_balance() -> None:
    ex = compile_expression(
        "balance = prev(balance) + debit - credit", COLS, target="balance", allow_prev=True
    )
    assert ex.prev_columns == ("balance",)
    with pytest.raises(RuleLoadError) as e:
        compile_expression("prev(balance) + debit", COLS)
    assert e.value.code == "prev_not_allowed"


def test_defined_names_resolve_and_unknown_identifiers_fail() -> None:
    ex = compile_expression("net * vatrate", COLS, names=["vatrate"])
    assert ex.names == ("vatrate",)
    with pytest.raises(RuleLoadError) as e:
        compile_expression("net * vatrate", COLS)
    assert e.value.code == "unknown_identifier"


# ---------------------------------------------------------------------------
# Rejected at load (typed errors with codes and positions)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", "empty"),
        ("   ", "empty"),
        ("qty" + " + qty" * 120, "too_long"),
        ("qty * ۲", "bad_character"),
        ("qty.real", "bad_character"),
        ("__import__('os')", "bad_character"),
        ("Qty * 2", "bad_character"),
        ("qty; net", "bad_character"),
        ("qty ** 2", "unexpected_token"),
        ("qty +", "unexpected_end"),
        ("(qty + net", "unexpected_end"),
        ("qty net", "unexpected_token"),
        ("qty[0]", "unexpected_token"),
        ("lambda", "unknown_identifier"),
        ("eval('1')", "unknown_function"),
        ("open('x')", "unknown_function"),
        ("price * qty", "unknown_identifier"),
        ("'a' + qty", "type_error"),
        ("true * 2", "type_error"),
        ("qty > 1", "type_error"),
        ("round(qty, 2.5)", "bad_round_digits"),
        ("round(qty, net)", "bad_round_digits"),
        ("round(qty, 99)", "bad_round_digits"),
        ("abs(qty, net)", "bad_arity"),
        ("min(qty)", "bad_arity"),
        ("present(qty + 1)", "bad_arity"),
        ("1.", "bad_number"),
        ("12abc", "bad_number"),
        ("1" * 31, "number_too_long"),
        ("'unterminated", "unterminated_string"),
        ("'" + "x" * 300 + "'", "string_too_long"),
        ("(" * (MAX_DEPTH + 1) + "qty" + ")" * (MAX_DEPTH + 1), "too_deep"),
        ("-" * (MAX_DEPTH + 2) + "qty", "too_deep"),
        ("net == qty", "not_an_equation_target"),
    ],
)
def test_malformed_expressions_rejected(text: str, code: str) -> None:
    with pytest.raises(RuleLoadError) as e:
        compile_expression(text, COLS, target="amount")
    assert e.value.code == code, str(e.value)
    assert isinstance(e.value, ValueError)


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("qty", "type_error"),
        ("qty + 1", "type_error"),
        ("qty < net < vat", "chained_comparison"),
        ("status in []", "bad_list"),
        ("status in [net]", "bad_list"),
        ("status in [" + ", ".join(["'a'"] * 65) + "]", "bad_list"),
        ("not qty", "type_error"),
        ("qty > 0 and net", "type_error"),
        ("status not 'x'", "unexpected_token"),
        ("present(nope)", "unknown_identifier"),
    ],
)
def test_malformed_conditions_rejected(text: str, code: str) -> None:
    with pytest.raises(RuleLoadError) as e:
        compile_condition(text, COLS)
    assert e.value.code == code, str(e.value)


def test_too_many_tokens_and_nodes() -> None:
    with pytest.raises(RuleLoadError) as e:
        compile_expression("+".join(["1"] * 220), COLS)
    assert e.value.code == "too_many_tokens"
    with pytest.raises(RuleLoadError) as e:
        compile_expression("+".join(["qty"] * 130), COLS)
    assert e.value.code in ("too_many_nodes", "too_long")


def test_error_carries_position() -> None:
    with pytest.raises(RuleLoadError) as e:
        compile_expression("qty + $", COLS)
    assert e.value.position == 6


def test_engine_validate_expression_is_the_protocol_method() -> None:
    engine = RuleEngine()
    assert isinstance(engine, RuleEvaluator)
    engine.validate_expression("qty * unit_price", COLS)
    engine.validate_expression("amount == qty * unit_price", COLS)
    engine.validate_expression("status == 'Delivered'", COLS)
    engine.validate_expression("balance == prev(balance) + debit - credit", COLS)
    with pytest.raises(ValueError):
        engine.validate_expression("qty * nope", COLS)


def test_module_never_calls_eval_exec_or_getattr() -> None:
    tree = ast.parse(inspect.getsource(rules_mod))
    banned = {"eval", "exec", "compile", "getattr", "setattr", "__import__", "globals", "locals", "vars"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in banned, f"{node.func.id} at line {node.lineno}"


# ---------------------------------------------------------------------------
# Fuzzing: the parser never raises anything but RuleLoadError
# ---------------------------------------------------------------------------

_TOKENS = [
    "qty", "net", "vat", "status", "nope", "1", "2.5", "0", "'a'", '"ب"', "+", "-", "*", "/", "(", ")", ",",
    "[", "]", "=", "==", "!=", "<>", "<", "<=", ">", ">=", "and", "or", "not", "in", "true", "false",
    "round", "abs", "min", "max", "coalesce", "prev", "present", "empty", " ", ".", "$", "۳", "__", "lambda",
]  # fmt: skip


def _check_fuzz(text: str) -> None:
    for fn in (
        lambda: compile_expression(text, COLS, target="amount", allow_prev=True),
        lambda: compile_condition(text, COLS),
    ):
        with contextlib.suppress(RuleLoadError):
            fn()


@settings(max_examples=1500, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(st.sampled_from(_TOKENS), max_size=40).map(" ".join))
def test_fuzz_token_soup(text: str) -> None:
    _check_fuzz(text)


@settings(max_examples=1500, deadline=None)
@given(st.text(alphabet=string.printable + "۰۱۲يیكک‌", max_size=120))
def test_fuzz_arbitrary_text(text: str) -> None:
    _check_fuzz(text)


@settings(max_examples=500, deadline=None)
@given(st.integers(min_value=0, max_value=200))
def test_fuzz_nesting(depth: int) -> None:
    _check_fuzz("(" * depth + "qty" + ")" * depth)
    _check_fuzz("not " * depth + "qty > 0")
    _check_fuzz("abs(" * depth + "qty" + ")" * depth)


@settings(max_examples=2000, deadline=None)
@given(st.text(alphabet="".join(chr(c) for c in range(128)), max_size=16))
def test_ascii_fold_fast_path_equals_match_key(text: str) -> None:
    assert fold_text(text) == match_key(text)


# ---------------------------------------------------------------------------
# Value semantics on a small generated table
# ---------------------------------------------------------------------------


def _mini_model(
    columns: list[tuple[str, str, ColumnType]], names: list[DefinedName] | None = None
) -> WorkbookModel:
    cols = [
        ColumnModel(id=cid, header=cid, letter=letter, type=typ, role="input", locale=ColumnLocale())
        for cid, letter, typ in columns
    ]
    table = TableModel(
        id="t",
        name="T",
        sheet="S",
        range="A1:H50",
        header_rows=[1],
        first_data_row=2,
        last_data_row=50,
        source="inferred",
        columns=cols,
        keys=[KeyModel(id="pk", columns=[cols[0].id], kind="primary", unique_ratio=1.0)],
        row_count=49,
    )
    return model("en").model_copy(
        update={
            "tables": [table],
            "sheets": [SheetModel(name="S", index=0, state="visible", rtl=False)],
            "rules": [],
            "defined_names": names or [],
        }
    )


def _rule(**kw: Any) -> dict[str, Any]:
    return {
        "id": "rul_t",
        "file_ids": ["fil_purchases"],
        "status": "inferred",
        "support": {"held": 0, "tested": 0},
        "source": {"kind": "data_fit"},
        "template": {"key": "rule.test"},
        **kw,
    }


ARITH_COLS = [("k", "A", ColumnType.identifier), ("a", "B", ColumnType.amount), ("b", "C", ColumnType.amount),
              ("total", "D", ColumnType.amount)]  # fmt: skip


def _check(rows: list[list[Any]], rule: dict[str, Any], columns=ARITH_COLS, names=None, **kw):
    m = _mini_model(columns, names)
    src = MemorySource.from_rows("S", [["k", "a", "b", "total"], *rows])
    return RuleEngine(**kw).check(load_rule(rule, m).rule, {"fil_purchases": src}, m)


def _arith(rows: list[list[Any]], expr: str = "a + b", **tol: str):
    rule = _rule(kind="row_arithmetic", table_id="t", target_column="total", expression=expr)
    if tol:
        rule["tolerance"] = tol
    return _check(rows, rule)


def test_exact_decimal_arithmetic() -> None:
    res = _arith([["r1", Decimal("0.1"), Decimal("0.2"), Decimal("0.3")]])
    assert res.ok and res.support.tested == 1


def test_float_noise_below_excel_precision_is_equal() -> None:
    # 200 * 18.35 is stored by Excel as 3670.0000000000005
    res = _arith([["r1", 200, Decimal("18.35"), Decimal("3670.0000000000005")]], "a * b")
    assert res.ok


def test_tolerance_absolute_and_relative() -> None:
    rows = [["r1", 10, 5, Decimal("15.004")], ["r2", 10, 5, Decimal("15.02")]]
    assert len(_arith(rows).violations) == 2
    assert [v.row for v in _arith(rows, absolute="0.005").violations] == [3]
    assert _arith(rows, relative="0.002").ok


def test_empty_is_zero_in_arithmetic_and_blank_rows_are_skipped() -> None:
    res = _arith([["r1", 10, None, 10], ["r2", None, None, None], ["r3", 1, 2, None]])
    assert res.support.tested == 2  # r2 has target and inputs empty: not tested
    assert [v.row_key for v in res.violations] == [{"k": "r3"}]
    assert res.violations[0].expected.value == Decimal(3)
    assert res.violations[0].actual.type == "empty"


def test_error_values_are_violations_with_detail() -> None:
    res = _arith([["r1", ExcelError.na, 1, 5], ["r2", 1, 1, ExcelError.div0], ["r3", "abc", 1, 1]])
    assert [v.detail.key for v in res.violations] == ["rule.error_value"] * 3
    assert [v.detail.params["error"] for v in res.violations] == ["#N/A", "#DIV/0!", "unparseable"]


def test_numbers_beyond_double_range_are_errors() -> None:
    res = _arith([["r1", Decimal("1E+400"), 1, 1], ["r2", "1" * 400, 1, 1]])
    assert [v.detail.params["error"] for v in res.violations] == ["#NUM!", "unparseable"]


def test_division_by_zero_is_an_error_not_an_exception() -> None:
    res = _arith([["r1", 1, 0, 5]], "a / b")
    assert res.violations[0].detail.params["error"] == "#DIV/0!"


def test_persian_digits_and_separators_in_amount_column() -> None:
    res = _arith([["r1", "۱۲٬۰۰۰", "٣٠٠", 12300], ["r2", "1,500", "500", 2000]])
    assert res.ok, res.violations


def test_round_is_half_away_from_zero() -> None:
    assert _arith([["r1", Decimal("2.345"), 0, Decimal("2.35")]], "round(a, 2)").ok
    assert _arith([["r1", Decimal("-2.5"), 0, -3]], "round(a)").ok


def test_functions_min_max_abs_coalesce() -> None:
    assert _arith([["r1", -4, 3, 4]], "abs(a)").ok
    assert _arith([["r1", -4, 3, 3]], "max(a, b)").ok
    assert _arith([["r1", -4, 3, -4]], "min(a, b, 0)").ok
    assert _arith([["r1", None, 3, 3]], "coalesce(a, b)").ok


def test_defined_name_constant_and_cell() -> None:
    names = [DefinedName(name="VATRate", refers_to="=0.05"), DefinedName(name="Fee", refers_to="=S!$B$2")]
    rule = _rule(kind="row_arithmetic", table_id="t", target_column="total", expression="a * vatrate + fee")
    # Fee is the cell S!B2, which is column a of the first row (7).
    res = _check([["r1", 7, 100, Decimal("7.35")], ["r2", 20, 0, Decimal("8")]], rule, names=names)
    assert res.ok, res.violations


def test_work_bound_raises_typed_error() -> None:
    with pytest.raises(RuleLimitExceeded) as e:
        _check(
            [["r1", 1, 1, 2]] * 10,
            _rule(kind="row_arithmetic", table_id="t", target_column="total", expression="a + b"),
            max_work=5,
        )
    assert e.value.code == "work_limit" and e.value.rule_id == "rul_t"


COND_COLS = [("k", "A", ColumnType.identifier), ("status", "B", ColumnType.status),
             ("amount", "C", ColumnType.amount), ("note", "D", ColumnType.text)]  # fmt: skip


def _required(rows: list[list[Any]], when: str | None, columns: list[str]):
    rule = _rule(kind="required", table_id="t", columns=columns, when=when)
    return _check(rows, rule, columns=COND_COLS)


def test_required_with_condition_and_lookalike_folding() -> None:
    rows = [
        ["r1", "تحویل_شده", 5, "x"],
        ["r2", "تحويل_شده", None, None],  # Arabic yeh: same status after folding
        ["r3", "Open", None, None],
        ["r4", "تحویل_شده", ExcelError.na, "y"],
    ]
    res = _required(rows, "status == 'تحویل_شده'", ["amount"])
    assert res.support.tested == 3
    assert [v.row for v in res.violations] == [3, 5]
    assert res.violations[0].detail.key == "rule.required.missing"


def test_condition_with_error_operand_is_false() -> None:
    rows = [["r1", ExcelError.na, None, None], ["r2", "Open", None, None]]
    res = _required(rows, "status != 'Closed'", ["amount"])
    assert res.support.tested == 1  # the error row does not satisfy the condition


def test_empty_compares_as_zero_and_as_empty_text() -> None:
    rows = [["r1", None, None, None], ["r2", "", 0, None]]
    assert _required(rows, "amount = 0 and status = ''", ["note"]).support.tested == 2
    assert _required(rows, "present(status)", ["note"]).support.tested == 0
    assert _required(rows, "empty(amount)", ["note"]).support.tested == 1


def test_malformed_rule_json_rejected_at_load() -> None:
    m = _mini_model(ARITH_COLS)
    bad = [
        (
            _rule(kind="row_arithmetic", table_id="t", target_column="total", expression="a +"),
            "unexpected_end",
        ),
        (
            _rule(kind="row_arithmetic", table_id="nope", target_column="total", expression="a"),
            "unknown_table",
        ),
        (_rule(kind="row_arithmetic", table_id="t", target_column="zzz", expression="a"), "unknown_column"),
        (_rule(kind="required", table_id="t", columns=["a"], when="a +"), "unexpected_end"),
        (
            _rule(kind="sequence", table_id="t", column_id="k", order="increasing", pattern="(a|b)+"),
            "bad_pattern",
        ),
        (
            _rule(kind="sequence", table_id="t", column_id="k", order="increasing", pattern="a**"),
            "bad_pattern",
        ),
        (_rule(kind="frobnicate", table_id="t"), "invalid_rule"),
        (
            _rule(kind="row_arithmetic", table_id="t", target_column="total", expression="x" * 501),
            "invalid_rule",
        ),
    ]
    for data, code in bad:
        with pytest.raises(RuleLoadError) as e:
            load_rule(data, m)
        assert e.value.code == code, (data, str(e.value))


def test_sequence_patterns_template_and_restricted_regex() -> None:
    cols = [("k", "A", ColumnType.identifier), ("a", "B", ColumnType.amount)]
    rows = [["PO-0001"], ["PO-0002"], ["PO-0004"], ["PO-0003"], ["XX-0005"], ["PO-۰۰۰۶"]]

    def run(**kw: Any):
        rule = _rule(kind="sequence", table_id="t", column_id="k", order="strictly_increasing", **kw)
        return _check([[r[0], None] for r in rows], rule, columns=cols)

    res = run(pattern="PO-{n}", gaps_allowed=True)
    assert [v.detail.key for v in res.violations] == ["rule.sequence.order", "rule.sequence.pattern"]
    assert [v.row for v in res.violations] == [5, 6]
    res = run(pattern=r"^PO-\d{4}$", gaps_allowed=False)
    assert [v.row for v in res.violations] == [4, 6, 7]
    # a catastrophic-backtracking pattern for re is linear here
    res = run(pattern=r"^\d*\d*\d*\d*\d*\d*\d*\d*x$", gaps_allowed=True)
    assert len(res.violations) == 6


def test_check_cell_empty_is_a_violation() -> None:
    m = _mini_model(ARITH_COLS)
    src = MemorySource.from_rows("S", [["k"], ["r1", 0]])
    rule = load_rule(
        _rule(
            kind="check_cell", cell={"sheet": "S", "cell": "B2"}, expected={"type": "number", "value": "0"}
        ),
        m,
    ).rule
    assert RuleEngine().check(rule, {"fil_purchases": src}, m).ok
    rule2 = rule.model_copy(update={"cell": rule.cell.model_copy(update={"cell": "C9"})})
    res = RuleEngine().check(rule2, {"fil_purchases": src}, m)
    assert not res.ok and res.violations[0].cells[0].cell == "C9"


def test_sequence_pattern_matching_is_linear_and_budgeted() -> None:
    """Many wide items over long values: each value costs items x length, never x repeat bounds, and a
    table whose total cost passes the work bound is refused rather than run."""
    import time

    from desk.model.rules import RuleLimitExceeded, _compile_pattern

    pat = _compile_pattern("^" + r"\d{0,64}" * 12 + "x$")
    value = "1" * 256
    start = time.monotonic()
    for _ in range(200):
        assert pat.number(value) is None
    assert time.monotonic() - start < 3
    assert pat.number("12x") == 12  # still matches what it should

    cols = [("k", "A", ColumnType.identifier), ("a", "B", ColumnType.amount)]
    rows = [["1" * 200 + str(i), None] for i in range(400)]
    rule = _rule(
        kind="sequence",
        table_id="t",
        column_id="k",
        order="strictly_increasing",
        pattern=r"^\d{0,64}\d{0,64}\d{0,64}\d{0,64}$",
        gaps_allowed=True,
    )
    m = _mini_model(cols)
    src = MemorySource.from_rows("S", [["k", "a"], *rows])
    loaded = load_rule(rule, m).rule
    with pytest.raises(RuleLimitExceeded):
        RuleEngine(max_work=10_000).check(loaded, {"fil_purchases": src}, m)


def test_huge_digit_runs_are_not_sequence_numbers() -> None:
    """A cell of 5,000 digits must not crash the check (int() refuses past ~4,300 digits)."""
    cols = [("k", "A", ColumnType.identifier), ("a", "B", ColumnType.amount)]
    rule = _rule(kind="sequence", table_id="t", column_id="k", order="strictly_increasing", gaps_allowed=True)
    res = _check([["A-1", None], ["A-" + "9" * 5000, None], ["A-3", None]], rule, columns=cols)
    assert [v.detail.key for v in res.violations] == ["rule.sequence.pattern"]
    assert [v.row for v in res.violations] == [3]
