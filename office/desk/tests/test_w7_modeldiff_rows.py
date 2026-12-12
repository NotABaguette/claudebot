"""W7 model diff: row bounds are ignored only where table growth explains them (drift-detection bypass fix).

A definition change that silently drops rows from a total (``SUM(H2:H300)`` to ``SUM(H10:H300)``, or to
``SUM(H2:H250)`` while the table still ends at 300) must be a ``changed`` item and so ``structural``: a new
model version, a drift hold and a person asked to confirm. Growth with the data stays ``rows_only``.

Models are the T1 fixture's derived history models (``test_w7_modeldiff.history_model``), edited.
"""

from __future__ import annotations

from typing import Any

import pytest
from test_w7_modeldiff import _edit, _resize, _table, history_model, identity

from desk.model.modeldiff import _Ctx, _formula_key, diff_models
from desk.types import WorkbookModel

# v6: Shipments A1:H295 (data rows 2-295); Shipments!K1 = SUM(R[1]C[-3]:R[293]C[-3]) = SUM(H2:H294), one row
# short of the table in every version (seeded fault R32). Summary A4:G34 (data 5-34), totals row 35.
K1 = "shipments_freighttotal"


def _region(doc: dict[str, Any], rid: str) -> dict[str, Any]:
    return next(r for r in doc["dependency_summary"]["regions"] if r["id"] == rid)


def _k1(formula: str | None = None, reads: str | None = None) -> Any:
    def fn(doc: dict[str, Any]) -> None:
        r = _region(doc, K1)
        if formula is not None:
            r["formula_r1c1"] = formula
        if reads is not None:
            r["reads"][0]["range"] = reads

    return fn


def _grow_shipments(by: int) -> Any:
    def fn(doc: dict[str, Any]) -> None:
        t = _table(doc, "shipments")
        _resize(doc, "shipments", t["row_count"] + by)

    return fn


def _then(*fns: Any) -> Any:
    def fn(doc: dict[str, Any]) -> None:
        for f in fns:
            f(doc)

    return fn


def _diff(fn: Any) -> Any:
    base = history_model(6)
    return diff_models(base, _edit(base, fn))


def _assert_structural(d: Any, entity: str, item: str, field: str) -> None:
    by = {(c.entity, c.id): c for c in d.changes}
    assert (entity, item) in by, identity(d)
    assert field in by[(entity, item)].fields_changed
    assert d.classification == "structural"


# ---------------------------------------------------------------------------
# Start row: rows dropped from the top
# ---------------------------------------------------------------------------


def test_total_top_row_shift_is_structural() -> None:
    # SUM(H2:H294) -> SUM(H10:H294), table unchanged.
    _assert_structural(_diff(_k1("=SUM(R[9]C[-3]:R[293]C[-3])")), "region", K1, "formula_r1c1")


def test_total_top_row_shift_while_table_grows_is_structural() -> None:
    # The table grows by 10 and the whole window slides down with it: H12:H304 instead of H2:H304.
    d = _diff(_then(_grow_shipments(10), _k1("=SUM(R[11]C[-3]:R[303]C[-3])")))
    _assert_structural(d, "region", K1, "formula_r1c1")


def test_a1_defined_name_top_row_shift_is_structural() -> None:
    def fn(doc: dict[str, Any]) -> None:
        n = next(n for n in doc["defined_names"] if n["name"] == "SupplierCodes")
        n["refers_to"] = "=Suppliers!$A$10:$A$31"

    _assert_structural(_diff(fn), "defined_name", "SupplierCodes", "refers_to")


def test_column_formula_absolute_start_shift_is_structural() -> None:
    # Items!F (per-row formula): Categories!R2C1:R9C3 -> R3C1:R9C3 drops the first category.
    def fn(doc: dict[str, Any]) -> None:
        f = "=VLOOKUP(RC[-2],Categories!R3C1:R9C3,3,FALSE)"
        next(c for c in _table(doc, "items")["columns"] if c["id"] == "gl_account")["formula_r1c1"] = f
        _region(doc, "items_gl_account")["formula_r1c1"] = f

    d = _diff(fn)
    _assert_structural(d, "column", "gl_account", "formula_r1c1")
    _assert_structural(d, "region", "items_gl_account", "formula_r1c1")


# ---------------------------------------------------------------------------
# End row: rows dropped from the bottom
# ---------------------------------------------------------------------------


def test_total_bottom_shrink_not_explained_by_data_is_structural() -> None:
    # SUM(H2:H294) -> SUM(H2:H244) while the table still ends at row 295.
    _assert_structural(_diff(_k1("=SUM(R[1]C[-3]:R[243]C[-3])")), "region", K1, "formula_r1c1")


def test_relative_totals_cell_bottom_shrink_is_structural() -> None:
    # Summary!C35 = SUM(C5:C34) -> SUM(C5:C29).
    d = _diff(lambda doc: _region(doc, "summary_total_c").update(formula_r1c1="=SUM(R[-30]C:R[-6]C)"))
    _assert_structural(d, "region", "summary_total_c", "formula_r1c1")


def test_end_row_shrinks_while_table_grows_is_structural() -> None:
    d = _diff(_then(_grow_shipments(10), _k1("=SUM(R[1]C[-3]:R[250]C[-3])")))
    _assert_structural(d, "region", K1, "formula_r1c1")


@pytest.mark.parametrize(
    ("label", "end_rel"),
    [("past the table's last row", 313), ("before the table's last row", 300)],
)
def test_end_row_not_following_the_table_is_structural(label: str, end_rel: int) -> None:
    # The table grows by 10 (last data row 295 -> 305); the total should end at 304 (R[303]) as before.
    d = _diff(_then(_grow_shipments(10), _k1(f"=SUM(R[1]C[-3]:R[{end_rel}]C[-3])")))
    _assert_structural(d, "region", K1, "formula_r1c1")


def test_growth_alone_stays_rows_only() -> None:
    # Control for the tests above: the same growth with K1 following the table (offset -1) is rows_only.
    d = _diff(_grow_shipments(10))
    assert d.changes == [] and d.classification == "rows_only"


def test_shrink_with_the_data_stays_rows_only() -> None:
    d = _diff(_grow_shipments(-50))
    assert d.changes == [] and d.classification == "rows_only"


# ---------------------------------------------------------------------------
# Relative R1C1 totals cell below a growing table
# ---------------------------------------------------------------------------


def _grow_summary(by: int, *, total_formula: str | None = None) -> Any:
    def fn(doc: dict[str, Any]) -> None:
        t = _table(doc, "summary")
        last = t["last_data_row"] + by
        t.update(
            range=f"A4:G{last}", last_data_row=last, row_count=t["row_count"] + by, totals_rows=[last + 1]
        )
        r = _region(doc, "summary_total_c")
        # Excel keeps the total under the table: C35 -> C40, SUM(R[-30]C:R[-1]C) -> SUM(R[-35]C:R[-1]C).
        r["range"] = f"C{last + 1}"
        r["formula_r1c1"] = total_formula or f"=SUM(R[-{last - 4}]C:R[-1]C)"
        r["reads"] = [dict(r["reads"][0], range=f"C5:C{last}")]

    return fn


def test_relative_totals_cell_below_growing_table_stays_rows_only() -> None:
    d = _diff(_grow_summary(5))
    assert d.changes == [] and d.classification == "rows_only"


def test_relative_totals_cell_below_growing_table_with_stale_offset_is_structural() -> None:
    # The cell moved to C40 but still sums R[-30]: C10:C39, rows 5-9 silently dropped.
    d = _diff(_grow_summary(5, total_formula="=SUM(R[-30]C:R[-1]C)"))
    _assert_structural(d, "region", "summary_total_c", "formula_r1c1")


# ---------------------------------------------------------------------------
# Reads, link ends, unresolved reach
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "reads"),
    [("top", "H10:H294"), ("bottom", "H2:H200")],
)
def test_reads_narrowing_is_structural(label: str, reads: str) -> None:
    _assert_structural(_diff(_k1(reads=reads)), "region", K1, "reads")


def test_column_region_reads_narrowing_is_structural() -> None:
    def fn(doc: dict[str, Any]) -> None:
        r = _region(doc, "po_total_aed")
        r["reads"] = [dict(x, range="J2:J1000") if x["range"] == "J2:J1211" else x for x in r["reads"]]

    _assert_structural(_diff(fn), "region", "po_total_aed", "reads")


def test_column_region_range_start_shift_is_structural() -> None:
    _assert_structural(
        _diff(lambda doc: _region(doc, "po_total_aed").update(range="H10:H309")),
        "region",
        "po_total_aed",
        "range",
    )


def _with_list_link(target_range: str) -> Any:
    def fn(doc: dict[str, Any]) -> None:
        doc["links"].append(
            {
                "id": "link_list",
                "kind": "validation_list",
                "source": {"file_id": "fil_purchases", "table_id": "po", "column_ids": ["supplier"]},
                "target": {
                    "file_id": "fil_purchases",
                    "range": {"file_id": "fil_purchases", "sheet": "Suppliers", "range": target_range},
                },
                "cross_workbook": False,
                "function": "data validation list",
            }
        )

    return fn


def test_link_end_range_narrowing_is_structural() -> None:
    base = _edit(history_model(6), _with_list_link("A2:A31"))
    d = diff_models(base, _edit(history_model(6), _with_list_link("A2:A20")))
    _assert_structural(d, "link", "link_list", "target")


def test_link_end_range_growing_with_its_table_stays_rows_only() -> None:
    base = _edit(history_model(6), _with_list_link("A2:A31"))

    def grown(doc: dict[str, Any]) -> None:
        _with_list_link("A2:A41")(doc)
        _resize(doc, "suppliers", 40)

    d = diff_models(base, _edit(history_model(6), grown))
    assert d.changes == [] and d.classification == "rows_only"


def test_unresolved_reach_narrowing_is_structural() -> None:
    d = _diff(lambda doc: doc["unresolved"][0]["reach"][0].update(range="B1:B5"))
    _assert_structural(d, "unresolved", "summary_c3", "reach")


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _ctx() -> _Ctx:
    return _Ctx(history_model(6).model_dump(mode="json"))


@pytest.mark.parametrize(
    ("formula", "skeleton"),
    [
        ("=SUM(R[1]C[-3]:R[293]C[-3])", "=SUM(R#C[-3]:R#C[-3])"),
        ("=XLOOKUP(RC[-4],FX!R2C1:R7C1,FX!R2C2:R7C2)", "=XLOOKUP(RC[-4],FX!R#C1:R#C1,FX!R#C2:R#C2)"),
        ("=IF(RC[-5]=R[-1]C[-5],R[-1]C,0)", "=IF(RC[-5]=R[-1]C[-5],R[-1]C,0)"),
        ("=Suppliers!$A$2:$A$31", "=Suppliers!$A#:$A#"),
        ("=ROUND(SUM(C5:C34),2)", "=ROUND(SUM(C#:C#),2)"),
        ("=Summary!$C$35", "=Summary!$C$35"),
        ("=SUM('My Sheet'!A2:A9)", "=SUM('My Sheet'!A#:A#)"),
        ("=SUM([1]Data!A2:A9)", "=SUM([1]Data!A#:A#)"),
    ],
)
def test_formula_skeleton(formula: str, skeleton: str) -> None:
    assert _formula_key(formula, _ctx(), sheet="Shipments", anchor_row=1, anchor_col=11)[0] == skeleton


def test_rows_resolve_and_track() -> None:
    ctx = _ctx()
    ((start, end),) = _formula_key(
        "=SUM(R[1]C[-3]:R[293]C[-3])", ctx, sheet="Shipments", anchor_row=1, anchor_col=11
    )[1]
    assert (start.at, start.track) == (2, None)
    assert (end.at, end.track) == (294, ("shipments", -1))
    # A column's per-row formula keeps relative rows as written; no table is guessed for them.
    ((start, end),) = _formula_key("=SUM(R[-1]C:RC)", ctx, sheet="Payments", anchor_col=8)[1]
    assert (start.at, end.at, end.track) == (("rel", -1), ("rel", 0), None)
    # Another workbook never tracks.
    ((_, end),) = _formula_key("=SUM([1]Shipments!H2:H295)", ctx, sheet="Shipments")[1]
    assert end.track is None


def test_unrelated_end_row_is_compared_as_written() -> None:
    # FX!B1:B10 reaches past the FX table (A1:D7): no track, so 10 -> 12 is a change even as FX grows.
    def fn(doc: dict[str, Any]) -> None:
        _resize(doc, "fx", 8)
        doc["unresolved"][0]["reach"][0]["range"] = "B1:B12"

    _assert_structural(_diff(fn), "unresolved", "summary_c3", "reach")


def test_models_still_validate() -> None:
    WorkbookModel.model_validate(_edit(history_model(6), _grow_summary(5)).model_dump(mode="json"))


# ---------------------------------------------------------------------------
# Positions track only from below the data; table_id must hold the range
# ---------------------------------------------------------------------------


def test_single_cell_read_repointed_inside_data_is_structural() -> None:
    # K1 reads Shipments!H10; the table grows by 2 and the read becomes H12. Same offset from the last
    # data row (-285), but a different data row: a change, not growth.
    base = _edit(history_model(6), _k1(reads="H10"))
    d = diff_models(base, _edit(history_model(6), _then(_grow_shipments(2), _k1(reads="H12"))))
    _assert_structural(d, "region", K1, "reads")


def test_non_column_region_start_moving_inside_data_is_structural() -> None:
    # A non-column region sitting on data row 10 of Shipments moves to row 12 as the table grows by 2.
    def at(rng: str) -> Any:
        return lambda doc: _region(doc, K1).update(range=rng)

    base = _edit(history_model(6), at("H10"))
    d = diff_models(base, _edit(history_model(6), _then(_grow_shipments(2), at("H12"))))
    _assert_structural(d, "region", K1, "range")


def test_single_cell_read_of_a_totals_row_follows_the_table() -> None:
    # Summary!C38 reads the totals cell C35; the summary grows by 5 and the totals row is now 40.
    def grown(doc: dict[str, Any]) -> None:
        _grow_summary(5)(doc)
        r = _region(doc, "summary_inselected")
        r["reads"] = [dict(x, range="C40") if x["range"] == "C35" else x for x in r["reads"]]

    d = _diff(grown)
    assert d.changes == [] and d.classification == "rows_only"


def test_k1_end_still_tracks_inside_the_data() -> None:
    # The end of a range (not a position) still follows the table at any offset: K1 ends one row short.
    d = diff_models(history_model(1), history_model(2))
    assert not [c for c in d.changes if c.id == K1] and d.classification == "rows_only"


@pytest.mark.parametrize(
    ("label", "rng"),
    [("columns outside the table", "K2:K309"), ("start below the table", "H400:H309")],
)
def test_column_region_table_id_must_hold_the_range(label: str, rng: str) -> None:
    # po_total_aed claims table po (A1:H309) but its range is not inside it: its end must not track po.
    # The table grows by 10 and the region's end follows: compared as written, so a change.
    def place(doc: dict[str, Any]) -> None:
        _region(doc, "po_total_aed")["range"] = rng

    def grown(doc: dict[str, Any]) -> None:
        place(doc)
        _resize(doc, "po", 318)

    base = _edit(history_model(6), place)
    after = _edit(history_model(6), grown)
    assert {r.id: r.range for r in after.dependency_summary.regions}["po_total_aed"].endswith("319")
    _assert_structural(diff_models(base, after), "region", "po_total_aed", "range")
