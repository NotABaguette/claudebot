"""X4 cell diff on small synthetic workbooks: kinds, exact values, alignment, lookalikes, parts, limits."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from x4_util import F, S, book, one, table, where

from desk.interfaces import Diff, Differ, RecalcResult, WorkbookRef
from desk.model.graph import FormulaDependencyGraph
from desk.types import CellDiff, NumberValue, TextValue
from desk.xlsx.diff import (
    CellDiffer,
    CellDiffResult,
    DiffLimitExceeded,
    DiffLimits,
    diff,
)

HEAD = ["Code", "Name", "Qty", "Price", "Amount"]
P = Decimal("2.5")


def rows(n: int, start: int = 1) -> list[list[object]]:
    return [
        [
            f"K-{i:04d}",
            f"Item {i}",
            i,
            Decimal("2.5"),
            F(f"C{i - start + 2}*D{i - start + 2}", Decimal(i) * Decimal("2.5")),
        ]
        for i in range(start, start + n)
    ]


def pair(tmp: Path, a: dict, b: dict, **kw: object) -> tuple[Path, Path]:
    return book(tmp / "a.xlsx", a, **kw), book(tmp / "b.xlsx", b, **kw)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# contract and protocol
# ---------------------------------------------------------------------------


def test_identical_files_have_no_differences(tmp_path: Path) -> None:
    a = book(tmp_path / "a.xlsx", {"T": table(HEAD, rows(5))})
    b = book(tmp_path / "b.xlsx", {"T": table(HEAD, rows(5))})
    r = diff(a, b)
    assert isinstance(r, Diff) and isinstance(r, CellDiffResult)
    assert r.changes == () and r.parts_changed == () and r.structure == ()
    assert r.alignments[0].mode == "keyed" and r.alignments[0].key_source == "inferred"
    assert r.alignments[0].rows_paired == 6


def test_differ_protocol_and_contract_records(tmp_path: Path) -> None:
    data = rows(3)
    a = book(tmp_path / "a.xlsx", {"T": table(HEAD, data)})
    data[1][2] = 99
    b = book(tmp_path / "b.xlsx", {"T": table(HEAD, data)})
    differ = CellDiffer(file_id="fil_x")
    assert isinstance(differ, Differ)
    r = differ.diff(a, b)
    (d,) = r.direct
    assert isinstance(d, CellDiff)
    assert d.address.file_id == "fil_x" and d.address.sheet == "T" and d.address.cell == "C3"
    assert d.before == NumberValue(type="number", value=Decimal(2)) and d.after.value == Decimal(99)
    assert d.row_key == {"col_a": "K-0002"}
    assert CellDiff.model_validate_json(d.model_dump_json()) == d


# ---------------------------------------------------------------------------
# kinds
# ---------------------------------------------------------------------------


def test_direct_ripple_and_formula_text_are_separate(tmp_path: Path) -> None:
    a_cells = {"A1": "x", "B1": "y", "A2": 10, "B2": F("A2*2", 20), "C2": F("A2+1", 11), "D2": F("A2*3", 30)}
    b_cells = {
        "A1": "x",
        "B1": "y",
        "A2": 12,  # input edited: direct
        "B2": F("A2*2", 24),  # same formula, value moved: ripple
        "C2": F("A2+1+0", 13),  # formula edited: direct (formula and value)
        "D2": 36,  # constant typed over a formula: direct
    }
    a, b = pair(tmp_path, {"S": a_cells}, {"S": b_cells})
    r = diff(a, b)
    assert where(r, "direct") == {("S", "A2"), ("S", "C2"), ("S", "D2")}
    assert where(r, "ripple") == {("S", "B2")}
    c2 = one(r, "S", "C2")
    assert c2.formula_changed and c2.value_changed
    assert (c2.formula_before, c2.formula_after) == ("=A2+1", "=A2+1+0")
    d2 = one(r, "S", "D2")
    assert d2.formula_changed and d2.formula_before == "=A2*3" and d2.formula_after is None
    b2 = one(r, "S", "B2")
    assert not b2.formula_changed and b2.origin_before == "cached" and b2.origin_after == "cached"


def test_formula_edit_with_same_value_is_direct_without_value_change(tmp_path: Path) -> None:
    a, b = pair(tmp_path, {"S": {"A1": 2, "B1": F("A1*2", 4)}}, {"S": {"A1": 2, "B1": F("A1+A1", 4)}})
    c = one(diff(a, b), "S", "B1")
    assert c.kind == "direct" and c.formula_changed and not c.value_changed


def test_values_compare_exactly(tmp_path: Path) -> None:
    a, b = pair(
        tmp_path,
        {"S": {"A1": Decimal("0.3"), "A2": Decimal("1000000000000.01"), "A3": 7}},
        {"S": {"A1": Decimal("0.30000000000000004"), "A2": Decimal("1000000000000.02"), "A3": 7.0}},
    )
    r = diff(a, b)
    assert where(r, "direct") == {("S", "A1"), ("S", "A2")}
    assert one(r, "S", "A1").after == NumberValue(type="number", value=Decimal("0.30000000000000004"))


def test_format_only_is_separated(tmp_path: Path) -> None:
    a, b = pair(
        tmp_path,
        {"S": {"A1": S(5), "A2": S(45000, "0"), "A3": S("t")}},
        {"S": {"A1": S(5, bold=True), "A2": S(45000, "yyyy-mm-dd"), "A3": S("t2", fill="FFFFFF00")}},
    )
    r = diff(a, b)
    assert where(r, "format_only") == {("S", "A1"), ("S", "A2")}  # number -> date of the same serial
    a3 = one(r, "S", "A3")
    assert a3.kind == "direct" and a3.format_changed and a3.value_changed


def test_typed_into_empty_cell_is_direct_and_cleared_cell_is_direct(tmp_path: Path) -> None:
    a, b = pair(tmp_path, {"S": {"A1": "h", "B1": "g", "A2": 1}}, {"S": {"A1": "h", "B1": "g", "B2": 5}})
    r = diff(a, b)
    assert where(r, "direct") == {("S", "A2"), ("S", "B2")}
    assert r.added == () and r.removed == ()


# ---------------------------------------------------------------------------
# keyed alignment
# ---------------------------------------------------------------------------


def test_inserted_row_does_not_shift_the_table(tmp_path: Path) -> None:
    base = rows(40)
    ins = [*base[:10], ["K-9999", "New", 1, Decimal("2.5"), F("C12*D12", 2.5)], *base[10:]]
    # formulas in the moved rows are rewritten for their new row, as Excel does
    ins = [[*r[:4], F(f"C{i + 2}*D{i + 2}", r[4].cached)] for i, r in enumerate(ins)]
    a, b = pair(tmp_path, {"T": table(HEAD, base)}, {"T": table(HEAD, ins)})
    r = diff(a, b)
    assert r.direct == () and r.ripple == () and r.removed == ()
    assert where(r, "added") == {("T", f"{c}12") for c in "ABCDE"}
    al = r.alignments[0]
    assert al.rows_added == 1 and al.rows_removed == 0 and al.rows_moved == 30
    assert all(c.row_key == {"col_a": "K-9999"} for c in r.changes)


def test_sorted_and_deleted_rows(tmp_path: Path) -> None:
    base = rows(30)
    rev = [[*r[:4], F(f"C{i + 2}*D{i + 2}", r[4].cached)] for i, r in enumerate(reversed(base))]
    a, b = pair(tmp_path, {"T": table(HEAD, base)}, {"T": table(HEAD, rev)})
    r = diff(a, b)
    assert r.changes == ()
    assert r.alignments[0].rows_moved >= 29
    dele = [[*r_[:4], F(f"C{i + 2}*D{i + 2}", r_[4].cached)] for i, r_ in enumerate(base[:5] + base[6:])]
    b2 = book(tmp_path / "c.xlsx", {"T": table(HEAD, dele)})
    r2 = diff(a, b2)
    assert where(r2, "removed") == {("T", f"{c}7") for c in "ABCDE"}
    assert r2.direct == () and r2.added == ()


def test_reverse_sort_spills_to_disk_with_same_result(tmp_path: Path) -> None:
    base = rows(300)
    rev = list(reversed(base))
    rev[100] = [rev[100][0], "Changed", *rev[100][2:]]
    a, b = pair(tmp_path, {"T": table(HEAD, base)}, {"T": table(HEAD, rev)})
    small = diff(a, b, limits=DiffLimits(memory_rows=8))
    big = diff(a, b)
    assert small.stats.rows_spilled > 0 and big.stats.rows_spilled == 0
    assert [(c.kind, c.sheet, c.ref, c.before, c.after) for c in small.changes] == [
        (c.kind, c.sheet, c.ref, c.before, c.after) for c in big.changes
    ]
    assert [(d.address.cell, d.after) for d in small.direct] == [
        ("B102", TextValue(type="text", value="Changed"))
    ]


def test_duplicate_keys_pair_in_order(tmp_path: Path) -> None:
    data = [[f"D-{i}", i] for i in range(60)]
    data.insert(30, ["D-29", 1000])  # a duplicated key (a typo) in a long table keeps the key usable
    after = [["X-0", 0]] + [list(r) for r in data]
    after[31][1] = 2000  # the second D-29
    a, b = pair(tmp_path, {"T": table(["Id", "V"], data)}, {"T": table(["Id", "V"], after)})
    r = diff(a, b)
    assert r.alignments[0].mode == "keyed"
    assert where(r, "direct") == {("T", "B33")}
    assert one(r, "T", "B33").before_ref == "B32"
    assert where(r, "added") == {("T", "A2"), ("T", "B2")}


def test_inserted_and_renamed_columns(tmp_path: Path) -> None:
    base = [[f"K{i}", i, i * 10, "z"] for i in range(1, 6)]
    a = book(tmp_path / "a.xlsx", {"T": table(["Key", "Qty", "Total", "Note"], base)})
    wider = [[r[0], r[1], f"new{i}", r[2], r[3]] for i, r in enumerate(base)]
    b = book(tmp_path / "b.xlsx", {"T": table(["Key", "Qty", "Region", "Total", "Remark"], wider)})
    r = diff(a, b)
    assert where(r, "added") == {("T", f"C{i}") for i in range(1, 7)}
    assert where(r, "direct") == {("T", "E1")}  # Note -> Remark: same column, header text changed
    assert r.alignments[0].columns_added == ("C",)


def test_header_moved_down_and_tail_rows_follow_the_table(tmp_path: Path) -> None:
    data = rows(5)
    cells_a = {"A1": "Report", **table(HEAD, data, top=2), "A9": "Total", "E9": F("SUM(E3:E7)", 37.5)}
    more = [*data, ["K-0006", "Item 6", 6, Decimal("2.5"), F("C9*D9", 15)]]
    cells_b = {
        "A1": "Report",
        "A2": "Prepared by",
        **table(HEAD, more, top=3),
        "A11": "Total",
        "E11": F("SUM(E4:E9)", 52.5),
    }
    a, b = pair(tmp_path, {"T": cells_a}, {"T": cells_b})
    r = diff(a, b)
    al = r.alignments[0]
    assert (al.header_row_before, al.header_row_after) == (2, 3)
    assert where(r, "added") == {("T", f"{c}9") for c in "ABCDE"} | {("T", "A2")}
    total = one(r, "T", "E11")
    assert total.kind == "direct" and total.before_ref == "E9"  # SUM range extended: formula edited
    assert total.before.value == Decimal("37.5") and total.after.value == Decimal("52.5")


def test_sheet_without_key_pairs_rows_by_number(tmp_path: Path) -> None:
    a, b = pair(tmp_path, {"S": {"A1": 1, "A2": 2, "A3": 3}}, {"S": {"A1": 1, "A2": 5, "A3": 3, "A4": 4}})
    r = diff(a, b)
    assert r.alignments[0].mode == "positional"
    assert where(r, "direct") == {("S", "A2")}
    assert where(r, "added") == {("S", "A4")}  # a row that exists only after


# ---------------------------------------------------------------------------
# lookalikes in three scripts
# ---------------------------------------------------------------------------


def test_lookalikes_persian(tmp_path: Path) -> None:
    head = ["کد", "نام", "مبلغ", "توضیح"]
    a_rows = [["تامین-۰۱", "شرکت علی", 1250, "می‌خواهم"], ["تامین-۰۲", "کیان", "۱۲۳", "x"]]
    b_rows = [["تامين-۰۱", "شرکت علي", "۱۲۵۰", "میخواهم"], ["تامین-۰۲", "كيان", "123", "x"]]
    a, b = pair(tmp_path, {"فروش": table(head, a_rows)}, {"فروش": table(head, b_rows)}, rtl=("فروش",))
    r = diff(a, b)
    assert r.added == () and r.removed == ()  # the key changed only by ي/ی: the row kept its place
    kinds = {c.ref: c.lookalike.kind for c in r.changes if c.lookalike}
    assert kinds == {
        "A2": "arabic_persian_letters",
        "B2": "arabic_persian_letters",
        "C2": "digits_as_text",
        "D2": "invisible_characters",
        "B3": "arabic_persian_letters",
        "C3": "mixed_digit_sets",
    }
    assert {(d.address.cell) for d in r.lookalikes} == set(kinds)
    assert all(d.kind == "direct" for d in r.lookalikes)
    assert "U+064A" in one(r, "فروش", "B2").lookalike.detail
    assert "persian" in one(r, "فروش", "C2").lookalike.detail


def test_lookalikes_arabic(tmp_path: Path) -> None:
    head = ["الرمز", "الاسم", "الكمية"]
    a_rows = [["م-١", "كتاب", 15], ["م-٢", "مكتبة", "٢٠"]]
    b_rows = [["م-1", "کتاب", "١٥"], ["م-٢", "مكتبة‏", "20"]]
    a, b = pair(tmp_path, {"المبيعات": table(head, a_rows)}, {"المبيعات": table(head, b_rows)})
    r = diff(a, b)
    assert r.added == () and r.removed == ()  # Arabic-Indic and ASCII digits fold to one key
    kinds = {c.ref: c.lookalike.kind for c in r.changes if c.lookalike}
    assert kinds == {
        "A2": "mixed_digit_sets",
        "B2": "arabic_persian_letters",
        "C2": "digits_as_text",
        "B3": "invisible_characters",
        "C3": "mixed_digit_sets",
    }


def test_lookalikes_english(tmp_path: Path) -> None:
    head = ["Code", "Supplier", "Amount", "Ref"]
    a_rows = [["S-1", "ACME", 1250, "INV 7"], ["S-2", "Total", Decimal("12.50"), "x"]]
    b_rows = [["S-1", "АCME", "1,250", "INV 7"], ["S-2", "Total​", "12.5", "y"]]
    a, b = pair(tmp_path, {"Sales": table(head, a_rows)}, {"Sales": table(head, b_rows)})
    r = diff(a, b)
    looks = {c.ref: (c.lookalike.kind, c.lookalike_categories) for c in r.changes if c.lookalike}
    assert looks["B2"] == ("arabic_persian_letters", ("homoglyph",))  # Cyrillic A (kind pending CHANGES.md)
    assert looks["C2"][0] == "digits_as_text"
    assert looks["D2"][0] == "invisible_characters"  # no-break space
    assert looks["B3"][0] == "invisible_characters"  # zero-width space
    assert looks["C3"][0] == "digits_as_text"
    assert one(r, "Sales", "D3").lookalike is None  # x -> y is a real change
    assert len(r.lookalikes) == 5 and len(r.direct) == 6


# ---------------------------------------------------------------------------
# sheets and parts
# ---------------------------------------------------------------------------


def test_sheets_added_removed_and_renamed(tmp_path: Path) -> None:
    keep = table(HEAD, rows(3))
    a = book(tmp_path / "a.xlsx", {"Main": keep, "Old": {"A1": "gone", "A2": 1}, "Data": {"A1": 5}})
    b = book(tmp_path / "b.xlsx", {"Main": keep, "داده": {"A1": 5}, "New": {"A1": "hello"}})
    r = diff(a, b)
    kinds = {(s.kind, s.target) for s in r.structure if s.kind.startswith("sheet_")}
    assert kinds == {("sheet_renamed", "داده"), ("sheet_removed", "Old"), ("sheet_added", "New")}
    assert where(r, "added") == {("New", "A1")}
    assert where(r, "removed") == {("Old", "A1"), ("Old", "A2")}
    assert not [c for c in r.changes if c.sheet == "داده"]
    modes = {a_.sheet: a_.mode for a_ in r.alignments}
    assert modes["New"] == "added" and modes["Old"] == "removed"


def test_part_level_changes(tmp_path: Path) -> None:
    cells = {"Main": {"A1": "Input", "A2": 21, "B2": F("A2*2", 42)}}
    a = book(tmp_path / "a.xlsx", cells, names={"Rate": "Main!$A$2"}, links=[("Prices.xlsx", ["P"])])
    b = book(
        tmp_path / "b.xlsm",
        {"Main": {"A1": S("Input", bold=True), "A2": 21, "B2": F("A2*2", 42)}},
        names={"Rate": "Main!$B$2", "Extra": "Main!$A$1"},
        links=[("Other.xlsx", ["P"])],
        macro="Public Sub X()\nEnd Sub\n",
        rtl=("Main",),
        protect=("Main",),
    )
    r = diff(a, b)
    kinds = {s.kind for s in r.structure}
    assert {
        "macros_added",
        "defined_name_changed",
        "defined_name_added",
        "external_link_target_changed",
        "styles_changed",
        "sheet_direction_changed",
        "sheet_protection_changed",
    } <= kinds
    assert "xl/vbaProject.bin" in r.parts_changed and "xl/styles.xml" in r.parts_changed
    assert any(s.kind == "part_added" and s.target == "xl/vbaProject.bin" for s in r.structure)
    target = next(s for s in r.structure if s.kind == "external_link_target_changed")
    assert (target.before, target.after) == ("Prices.xlsx", "Other.xlsx")
    assert where(r, "format_only") == {("Main", "A1")}
    macro_gone = diff(b, a)
    assert "macros_removed" in {s.kind for s in macro_gone.structure}


# ---------------------------------------------------------------------------
# engine values, graph, limits
# ---------------------------------------------------------------------------


def _res(values: dict[tuple[str, str, str], object], uncomputed: set | None = None) -> RecalcResult:
    return RecalcResult(
        engine="libreoffice",
        version="test",
        values={k: NumberValue(type="number", value=Decimal(str(v))) for k, v in values.items()},
        uncomputed=frozenset(uncomputed or ()),
    )


def test_engine_values_override_cache_and_uncomputed_is_not_compared(tmp_path: Path) -> None:
    cells_a = {"A1": 1, "B1": F("A1*2", 2), "C1": F("FOO(A1)", 0), "D1": F("A1/3", 0.3333333333)}
    cells_b = {"A1": 2, "B1": F("A1*2"), "C1": F("FOO(A1)", 0), "D1": F("A1/3", 0.6666666667)}
    a, b = pair(tmp_path, {"S": cells_a}, {"S": cells_b})
    rb = _res({("a.xlsx", "S", "B1"): 2}, {("a.xlsx", "S", "C1")})
    ra = _res({("b.xlsx", "S", "B1"): 4}, {("b.xlsx", "S", "C1")})
    r = diff(a, b, rb, ra)
    b1 = one(r, "S", "B1")
    assert b1.kind == "ripple" and b1.after.value == Decimal(4) and b1.origin_after == "engine"
    assert ("S", "C1") not in where(r)
    assert r.stats.values_unknown >= 2  # C1 uncomputed, D1 missing from both engine results
    # without engine values the uncached after value of B1 cannot be compared
    r2 = diff(a, b)
    assert ("S", "B1") not in where(r2) and r2.stats.values_unknown == 1
    assert where(r2, "ripple") == {("S", "D1")}


def test_cached_against_engine_uses_tolerance(tmp_path: Path) -> None:
    a, b = pair(
        tmp_path,
        {"S": {"A1": 3, "B1": F("A1/3*0.1", Decimal("0.1"))}},
        {"S": {"A1": 3, "B1": F("A1/3*0.1", Decimal("0.1"))}},
    )
    ra = _res({("b.xlsx", "S", "B1"): "0.10000000000000001"})
    r = diff(a, b, None, ra)
    assert r.changes == () and r.stats.tolerance_compared == 1


def test_graph_explains_ripple(tmp_path: Path) -> None:
    cells_a = {"A1": 1, "B1": F("A1*2", 2), "C1": F("NOW()", 45000)}
    cells_b = {"A1": 5, "B1": F("A1*2", 10), "C1": F("NOW()", 45001)}
    a, b = pair(tmp_path, {"S": cells_a}, {"S": cells_b})
    g = FormulaDependencyGraph.build([WorkbookRef(file_id="fil_b", path=b)])
    r = diff(a, b, graph=g, graph_file_id="fil_b")
    assert one(r, "S", "B1").explained is True
    assert one(r, "S", "C1").explained is False  # volatile: no changed cell reaches it


def test_limits_raise_typed_errors(tmp_path: Path) -> None:
    a, b = pair(tmp_path, {"T": table(HEAD, rows(50))}, {"T": table(HEAD, list(reversed(rows(50))))})
    with pytest.raises(DiffLimitExceeded) as e:
        diff(a, b, limits=DiffLimits(max_cells=100))
    assert e.value.reason.params["limit"] == "max_cells"
    with pytest.raises(DiffLimitExceeded) as e:
        diff(a, b, limits=DiffLimits(max_pending_rows=5))
    assert e.value.reason.params["limit"] == "max_pending_rows"
    c = book(tmp_path / "c.xlsx", {"T": table(HEAD, [[*r[:2], 0, *r[3:]] for r in rows(50)])})
    with pytest.raises(DiffLimitExceeded) as e:
        diff(a, c, limits=DiffLimits(max_differences=10))
    assert e.value.reason.params["limit"] == "max_differences"
    with pytest.raises(DiffLimitExceeded) as e:
        diff(a, c, limits=DiffLimits(max_sheets=0))
    assert e.value.reason.params["limit"] == "max_sheets"
