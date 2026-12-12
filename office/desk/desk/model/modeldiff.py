"""W7 model diff: what changed between two model versions of one workbook, and how serious it is.

``diff_models(a, b)`` compares two :class:`~desk.types.WorkbookModel` documents of the same workbook and
returns a :class:`~desk.types.ModelDiff`; ``classify(diff)`` gives ``rows_only``, ``additive`` or
``structural`` (the contract's three classes).

What counts as a change
-----------------------
Items are matched by identity: sheets by name, tables, links, regions and unresolved items by id, columns
and keys by (table, id), rules by rule id (a content hash, stable while the rule's content is unchanged),
defined names by name. Only an item's *definition* is compared, never what moves because data rows were
added or deleted. Row bounds are ignored only where the growth of a table explains them (fail closed):

- A table's own range is compared by its top-left cell and columns, not its last row (its extent is its
  data). ``A1:G249`` to ``A1:G295`` is not a change; ``A1:G295`` to ``A1:H295`` is.
- Every other row bound (area references in formulas, region ranges, the ranges regions read, unresolved
  locations and reach, link-end ranges) is compared by the *row rule*:

  - The **start row** is compared as written. Relative R1C1 rows are first resolved with the item's anchor
    row: a region's first row (a single totals cell moves down as the table grows, so its relative offset
    changes while the absolute start stays the same). A column's per-row formula has no anchor and keeps
    its relative rows as written (they are the same for every row). ``SUM(H2:H300)`` to
    ``SUM(H10:H300)`` is a change.
  - The **end row** is equal when it is the same as written, or when in *both* versions it lies in the
    data or totals rows of the same related table at the same offset from that table's last data row
    (``WorkbookModel`` holds ``first_data_row``, ``last_data_row``, ``totals_rows`` and the range per
    table). So a total over the whole column follows the table, and so does the fixture's
    ``Shipments!K1 = SUM(H2:Hn)``, which stops one row short of the table (seeded fault R32) in every
    version: offset -1 in each, the narrowest rule that keeps the T1 history ``rows_only`` (a plain "ends
    at the last row" would flag it). An end row that shrinks or moves differently from its table
    (``SUM(H2:H250)`` while the table still ends at 300, or ending past or before the table's new last
    row) is a change.
  - The related table is the one table on the referenced sheet (the sheet prefix, else the item's own
    sheet) whose columns hold the reference's columns and whose rows hold its start row; a column region
    or link end uses its own ``table_id`` only when that table holds the range's columns and start row
    (else the table found by position). No such table, more than one, another workbook, or an
    unresolvable relative column: the row is compared as written.
  - Positions: the range of a region that is not a column region, and single cells read or located,
    may track at both bounds, but only from a totals row or below the table's last data row (positive
    offset) in both versions: a totals cell below a growing table follows it. A position inside the data
    rows is a particular row and is compared as written (``=H10`` to ``=H12`` is a change even when the
    table grew by two). Single-cell references inside formulas (``R[-1]C``) stay in the formula text as
    written.
- Row counts, statistics (``non_empty``, ``distinct``, ``unique_ratio``, ``coverage``, ``cell_count``),
  confidences, model-written names and review state are ignored. Rule support goes to
  ``support_changes``, rule exceptions are ignored (they are data).

Classification (contract ``ModelDiff.classification``)
------------------------------------------------------
- ``rows_only``: no item change (support changes allowed). No new model version is saved.
- ``additive``: every change is an addition (new sheet, table, column, key, link, region, rule, unresolved
  item or defined name), plus the growth an addition implies: a table whose range only widened to the
  right with more columns, a sheet that only gained tables.
- ``structural``: anything moved, removed or changed. Inserting a column before existing ones moves them,
  so it is structural even though the column itself is an addition (fixture version 5).

``affected_tables`` lists the tables of every change (both ends of a changed link, the tables of a changed
sheet), sorted: AI writes to them are held until the drift is accepted.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Literal

from desk.types import MessageTemplate, ModelChange, ModelDiff, SupportChange, WorkbookModel

Classification = Literal["rows_only", "additive", "structural"]

__all__ = [
    "Classification",
    "classify",
    "diff_models",
    "normalise_range",
]

# Entity order of the change list (then by table and id), so diffs are deterministic.
_ENTITY_ORDER = ("sheet", "table", "column", "key", "link", "region", "rule", "unresolved", "defined_name")

# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

_CELL = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+)$")
_COL = re.compile(r"^\$?([A-Z]{1,3})$")


def _split_range(rng: str) -> tuple[str, str]:
    a, _, b = rng.partition(":")
    return a, (b or a)


def _col_of(ref: str) -> str | None:
    m = _CELL.match(ref) or _COL.match(ref)
    return m.group(1).replace("$", "") if m else None


def _col_number(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch) - 64)
    return n


def normalise_range(rng: str | None, *, keep_top_left: bool = False) -> str | None:
    """Columns of a range (``G2:G309`` -> ``G:G``); with ``keep_top_left`` the first cell stays whole
    (``A1:H309`` -> ``A1:H``). Ranges that are not cell or column ranges are returned unchanged.

    Only a table's own range is compared this way; every other row bound goes through the row rule."""
    if rng is None:
        return None
    first, last = _split_range(rng.replace("$", ""))
    c1, c2 = _col_of(first), _col_of(last)
    if c1 is None or c2 is None:
        return rng
    return f"{first if keep_top_left else c1}:{c2}"


def _cell(ref: str) -> tuple[int, int] | None:
    """(column number, row) of an A1 cell reference, ``$`` ignored."""
    m = _CELL.match(ref)
    return (_col_number(m.group(1)), int(m.group(2))) if m else None


class _TableRows:
    """Where a table sits, for deciding whether a row bound is explained by the table's growth."""

    __slots__ = ("bottom", "c1", "c2", "first", "id", "last", "sheet", "top", "totals")

    def __init__(self, t: Mapping[str, Any]) -> None:
        a, b = _split_range(str(t["range"]).replace("$", ""))
        ca, cb = _cell(a), _cell(b)
        if ca is None or cb is None:
            raise ValueError("not a cell range")
        self.id: str = t["id"]
        self.sheet: str = str(t["sheet"]).casefold()
        self.c1, self.c2 = ca[0], cb[0]
        self.first: int = t["first_data_row"]
        self.last: int = t["last_data_row"]
        self.totals: frozenset[int] = frozenset(t.get("totals_rows") or [])
        self.top: int = min([ca[1], *(t.get("header_rows") or [])])
        self.bottom: int = max([cb[1], self.last, *(t.get("totals_rows") or [])])


class _Ctx:
    """The tables of one model version, by position."""

    def __init__(self, doc: Mapping[str, Any]) -> None:
        self.file_id: str = doc["file"]["file_id"]
        self.tables: dict[str, _TableRows] = {}
        for t in doc["tables"]:
            try:
                self.tables[t["id"]] = _TableRows(t)
            except (ValueError, KeyError, TypeError):
                continue  # a table without a cell range relates to nothing: its references fail closed

    def table_at(
        self, sheet: str | None, c1: int | None, c2: int | None, row: int | None
    ) -> _TableRows | None:
        """The one table on ``sheet`` whose columns hold ``c1..c2`` (and whose rows hold ``row`` when
        known); None when there is no such table or more than one (fail closed)."""
        if sheet is None or c1 is None or c2 is None:
            return None
        sk = sheet.casefold()
        lo, hi = min(c1, c2), max(c1, c2)
        hits = [
            t
            for t in self.tables.values()
            if t.sheet == sk and t.c1 <= lo and hi <= t.c2 and (row is None or t.top <= row <= t.bottom)
        ]
        return hits[0] if len(hits) == 1 else None


def _track(table: _TableRows | None, row: Any) -> tuple[str, int] | None:
    """A row's position relative to its table's last data row, when the row lies in the table's data or
    totals rows; None otherwise. Equal tracks in two versions mean the row moved with the table."""
    if table is None or not isinstance(row, int) or not (table.first <= row <= table.bottom):
        return None
    return (table.id, row - table.last)


def _track_position(table: _TableRows | None, row: Any) -> tuple[str, int] | None:
    """Like :func:`_track`, for a position (a single cell, a bound of a region that is not a column
    region): it may move with the table only from below the table's data, i.e. in a totals row or below
    the last data row. A position inside the data rows is a particular row and is compared as written,
    so re-pointing ``=H10`` to ``=H12`` is a change even when the offset from the last row matches."""
    t = _track(table, row)
    if t is None or table is None or not (row > table.last or row in table.totals):
        return None
    return t


def _holds(table: _TableRows, sheet: str, ca: tuple[int, int], cb: tuple[int, int]) -> bool:
    """Whether ``table`` holds a range's columns and its start row (on ``sheet``)."""
    lo, hi = min(ca[0], cb[0]), max(ca[0], cb[0])
    return (
        table.sheet == sheet.casefold()
        and table.c1 <= lo
        and hi <= table.c2
        and table.top <= ca[1] <= table.bottom
    )


class _Row:
    """One row bound as compared between versions: equal when the row is the same as written (resolved
    for relative R1C1 rows with an anchor), or when both versions have the same track (same table, same
    offset from its last data row), i.e. the table's growth or shrinkage explains the move."""

    __slots__ = ("at", "track")
    __hash__ = None  # type: ignore[assignment]

    def __init__(self, at: Any, track: tuple[str, int] | None = None) -> None:
        self.at, self.track = at, track

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, _Row):
            return NotImplemented
        return self.at == other.at or (self.track is not None and self.track == other.track)

    def __repr__(self) -> str:
        return f"_Row({self.at!r}, {self.track!r})"


# Area references, optionally sheet-qualified (Sheet!, 'Sheet name'!, [1]Sheet! for other workbooks).
_SHEET = r"(?:(?P<{0}>'(?:[^']|'')+'|[\w.\[\]]+)!)?"
_R1C1_ROW = r"R(?:\[(?P<{0}rel>-?\d+)\]|(?P<{0}abs>\d+))?"
_R1C1_COL = r"C(?P<{0}>\[-?\d+\]|\d+)?"
_NOT_AFTER = r"(?<![\w.$'\]!])"
_AREA = re.compile(
    _NOT_AFTER
    + _SHEET.format("rs")
    + _R1C1_ROW.format("ra")
    + _R1C1_COL.format("ca")
    + ":"
    + _R1C1_ROW.format("rb")
    + _R1C1_COL.format("cb")
    + r"(?!\w)"
    + "|"
    + _NOT_AFTER
    + _SHEET.format("as")
    + r"(?P<a1c1>\$?[A-Z]{1,3})\$?(?P<a1r1>\d+):(?P<a1c2>\$?[A-Z]{1,3})\$?(?P<a1r2>\d+)(?![\w(])"
)


def _sheet_of(prefix: str | None, own: str | None) -> str | None:
    """The sheet a reference points into; None for another workbook (``[1]Sheet``) or no known sheet."""
    if prefix is None:
        return own
    name = prefix[1:-1].replace("''", "'") if prefix.startswith("'") else prefix
    return None if "[" in name else name


def _r1c1_row(m: re.Match[str], g: str, anchor: int | None) -> Any:
    if m.group(g + "abs") is not None:
        return int(m.group(g + "abs"))
    rel = int(m.group(g + "rel") or 0)
    return anchor + rel if anchor is not None else ("rel", rel)


def _r1c1_col(text: str | None, anchor: int | None) -> int | None:
    if text is None:
        return anchor
    if text.startswith("["):
        return anchor + int(text[1:-1]) if anchor is not None else None
    return int(text)


def _formula_key(
    formula: str | None,
    ctx: _Ctx,
    *,
    sheet: str | None,
    anchor_row: int | None = None,
    anchor_col: int | None = None,
) -> Any:
    """A formula as compared between versions: its text with every area reference replaced by its sheet
    and columns (kept as written), plus each area's row bounds as :class:`_Row` (start: as written or
    resolved with ``anchor_row``, never tracking; end: may track its related table). Single-cell
    references stay in the text as written."""
    if formula is None:
        return None
    parts: list[str] = []
    rows: list[tuple[_Row, _Row]] = []
    pos = 0
    for m in _AREA.finditer(formula):
        parts.append(formula[pos : m.start()])
        pos = m.end()
        r1: Any
        r2: Any
        if m.group("a1c1") is not None:
            prefix = m.group("as")
            c1: int | None = _col_number(m.group("a1c1").lstrip("$"))
            c2: int | None = _col_number(m.group("a1c2").lstrip("$"))
            r1, r2 = int(m.group("a1r1")), int(m.group("a1r2"))
            ref = f"{m.group('a1c1')}#:{m.group('a1c2')}#"
        else:
            prefix = m.group("rs")
            r1, r2 = _r1c1_row(m, "ra", anchor_row), _r1c1_row(m, "rb", anchor_row)
            c1, c2 = _r1c1_col(m.group("ca"), anchor_col), _r1c1_col(m.group("cb"), anchor_col)
            ref = f"R#C{m.group('ca') or ''}:R#C{m.group('cb') or ''}"
        parts.append(f"{prefix}!{ref}" if prefix else ref)
        probe = r1 if isinstance(r1, int) else (r2 if isinstance(r2, int) else None)
        table = ctx.table_at(_sheet_of(prefix, sheet), c1, c2, probe)
        rows.append((_Row(r1), _Row(r2, _track(table, r2))))
    parts.append(formula[pos:])
    return ("".join(parts), tuple(rows))


def _addr_key(
    addr: Mapping[str, Any] | None,
    ctx: _Ctx,
    *,
    start_tracks: bool = False,
    table_id: str | None = None,
) -> tuple[Any, ...] | None:
    """An address (``file_id``, ``sheet``, A1 ``range``) as compared between versions: file, sheet and
    columns as written, row bounds as :class:`_Row`.

    - A range's start row is compared as written; its end row may track its table (:func:`_track`).
    - A position (``start_tracks``: a region that is not a column region; or a single cell) may track at
      both bounds, but only from a totals row or below the last data row (:func:`_track_position`).
    - The table is ``table_id`` when that table holds the range's columns and start row, else the one
      found by position (:meth:`_Ctx.table_at`); none means compared as written.
    Whole columns, whole rows and anything unparsed are compared as written; addresses in another
    workbook never track."""
    if addr is None:
        return None
    file_id, sheet, rng = addr.get("file_id"), addr.get("sheet"), addr.get("range")
    if not isinstance(rng, str):
        return (file_id, sheet, rng)
    a, b = _split_range(rng.replace("$", ""))
    ca, cb = _cell(a), _cell(b)
    if ca is None or cb is None:
        return (file_id, sheet, rng.replace("$", ""))
    table: _TableRows | None = None
    if file_id in (None, ctx.file_id) and isinstance(sheet, str):
        table = ctx.tables.get(table_id) if table_id else None
        if table is None or not _holds(table, sheet, ca, cb):
            table = ctx.table_at(sheet, ca[0], cb[0], ca[1])
    if start_tracks or ca == cb:
        start = _Row(ca[1], _track_position(table, ca[1]))
        end = _Row(cb[1], _track_position(table, cb[1]))
    else:
        start = _Row(ca[1])
        end = _Row(cb[1], _track(table, cb[1]))
    return (file_id, sheet, normalise_range(rng), start, end)


def _addr_list_key(addrs: Iterable[Mapping[str, Any]] | None, ctx: _Ctx) -> list[Any]:
    """Addresses read or reached, de-duplicated and in a row-independent order (file, sheet, columns,
    start row), each compared as :func:`_addr_key`."""
    seen: dict[tuple[Any, ...], Mapping[str, Any]] = {}
    for x in addrs or []:
        rng = x.get("range")
        k = (x.get("file_id"), x.get("sheet"), rng.replace("$", "") if isinstance(rng, str) else rng)
        seen.setdefault(k, x)

    def order(k: tuple[Any, ...]) -> tuple[str, ...]:
        rng = k[2] if isinstance(k[2], str) else repr(k[2])
        c = _cell(_split_range(rng)[0])
        return (repr(k[0]), repr(k[1]), str(normalise_range(rng)), f"{c[1]:09d}" if c else rng)

    return [_addr_key(seen[k], ctx) for k in sorted(seen, key=order)]


def _link_end_key(end: Mapping[str, Any], ctx: _Ctx) -> tuple[Any, ...]:
    return (
        end.get("file_id"),
        end.get("table_id"),
        tuple(end.get("column_ids") or ()),
        _addr_key(end.get("range"), ctx, table_id=end.get("table_id")),
    )


def _region_anchor(r: Mapping[str, Any]) -> tuple[int | None, int | None]:
    """(row, column) of a region's first cell; the row is None for a column's per-row formula."""
    rng = r.get("range")
    c = _cell(_split_range(rng.replace("$", ""))[0]) if isinstance(rng, str) else None
    if c is None:
        return None, None
    return (None if r.get("column_id") else c[1]), c[0]


def _region_formula(r: Mapping[str, Any], ctx: _Ctx) -> Any:
    row, col = _region_anchor(r)
    return _formula_key(r.get("formula_r1c1"), ctx, sheet=r.get("sheet"), anchor_row=row, anchor_col=col)


def _region_range(r: Mapping[str, Any], ctx: _Ctx) -> Any:
    """A column region's start row is compared as written (a later start leaves rows without the
    formula) and its end may track its table; any other region is a position (a totals cell moves down as
    the table above grows), so both its bounds may track."""
    is_column = bool(r.get("column_id"))
    return _addr_key(
        {"sheet": r.get("sheet"), "range": r.get("range")},
        ctx,
        start_tracks=not is_column,
        table_id=r.get("table_id") if is_column else None,
    )


def _column_formula(c: Mapping[str, Any], ctx: _Ctx) -> Any:
    t = ctx.tables.get(c["_table"])
    letter = c.get("letter")
    col = _col_number(letter) if isinstance(letter, str) and _COL.match(letter) else None
    return _formula_key(c.get("formula_r1c1"), ctx, sheet=t.sheet if t else None, anchor_col=col)


# ---------------------------------------------------------------------------
# Item definitions (what is compared per entity)
# ---------------------------------------------------------------------------

# field -> function(item JSON, tables of its model version) -> comparable value. Field names are the
# item's own where possible.
FieldSpec = Mapping[str, Callable[[Mapping[str, Any], _Ctx], Any]]


def _f(name: str) -> Callable[[Mapping[str, Any], _Ctx], Any]:
    return lambda item, _ctx: item.get(name)


SHEET_FIELDS: FieldSpec = {
    "index": _f("index"),
    "state": _f("state"),
    "rtl": _f("rtl"),
    "protected": _f("protected"),
    "table_ids": lambda s, _c: sorted(s.get("table_ids") or []),
}
TABLE_FIELDS: FieldSpec = {
    "name": _f("name"),
    "sheet": _f("sheet"),
    "range": lambda t, _c: normalise_range(t.get("range"), keep_top_left=True),
    "header_rows": _f("header_rows"),
    "first_data_row": _f("first_data_row"),
    "totals_rows": lambda t, _c: len(t.get("totals_rows") or []),
    "table_object": _f("table_object"),
    "source": _f("source"),
    "columns": lambda t, _c: len(t.get("columns") or []),
}
COLUMN_FIELDS: FieldSpec = {
    "header": _f("header"),
    "letter": _f("letter"),
    "type": _f("type"),
    "role": _f("role"),
    "formula_r1c1": _column_formula,
    "required": _f("required"),
    "identifier_scheme": _f("identifier_scheme"),
    "locale": _f("locale"),
}
KEY_FIELDS: FieldSpec = {"columns": _f("columns"), "kind": _f("kind")}
LINK_FIELDS: FieldSpec = {
    "kind": _f("kind"),
    "source": lambda link, c: _link_end_key(link["source"], c),
    "target": lambda link, c: _link_end_key(link["target"], c),
    "cross_workbook": _f("cross_workbook"),
    "function": _f("function"),
}
REGION_FIELDS: FieldSpec = {
    "sheet": _f("sheet"),
    "range": _region_range,
    "formula_r1c1": _region_formula,
    "table_id": _f("table_id"),
    "column_id": _f("column_id"),
    "reads": lambda r, c: _addr_list_key(r.get("reads"), c),
    "functions": lambda r, _c: sorted(r.get("functions") or []),
    "volatile": _f("volatile"),
    "dynamic": _f("dynamic"),
}


def _unresolved_formula(u: Mapping[str, Any], ctx: _Ctx) -> Any:
    loc = u.get("location") or {}
    return _formula_key(u.get("formula"), ctx, sheet=loc.get("sheet"))


UNRESOLVED_FIELDS: FieldSpec = {
    "kind": _f("kind"),
    "location": lambda u, c: _addr_key(u.get("location"), c),
    "formula": _unresolved_formula,
    "reach": lambda u, c: _addr_list_key(u.get("reach"), c),
    "reaches_everything": _f("reaches_everything"),
}
DEFINED_NAME_FIELDS: FieldSpec = {
    # No own sheet: an unqualified area in a name relates to no table and is compared as written.
    "refers_to": lambda n, c: _formula_key(n.get("refers_to"), c, sheet=None),
    "scope_sheet": _f("scope_sheet"),
    "hidden": _f("hidden"),
}

#: Rule fields that are evidence or review state, not the rule's definition.
RULE_VOLATILE_FIELDS = frozenset(
    {
        "status",
        "support",
        "exceptions",
        "exception_count",
        "source",
        "template",
        "text",
        "confidence",
        "review",
    }
)


def _rule_fields(rule: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in rule.items() if k not in RULE_VOLATILE_FIELDS}


def rule_table_id(rule: Mapping[str, Any]) -> str | None:
    """The table a rule belongs to (its own ``table_id``, else the left side of a cross equality)."""
    tid = rule.get("table_id")
    if tid is None and isinstance(rule.get("left"), Mapping):
        tid = rule["left"].get("table_id")
    return tid


# ---------------------------------------------------------------------------
# Diff
# ---------------------------------------------------------------------------


def _index(
    items: Iterable[Mapping[str, Any]], key: Callable[[Mapping[str, Any]], Any], what: str
) -> dict[Any, Any]:
    out: dict[Any, Any] = {}
    for it in items:
        k = key(it)
        if k in out:
            raise ValueError(f"duplicate {what} {k!r} in the model")
        out[k] = it
    return out


def _summary(entity: str, change: str, item_id: str, table_id: str | None, **params: Any) -> MessageTemplate:
    p: dict[str, Any] = {entity: item_id}
    if table_id is not None and entity != "table":
        p["table"] = table_id
    p.update(params)
    return MessageTemplate(key=f"model_diff.{entity}_{change}", params=p)


def _compare(
    entity: str,
    before: Mapping[Any, Mapping[str, Any]],
    after: Mapping[Any, Mapping[str, Any]],
    spec: FieldSpec | None,
    table_of: Callable[[Mapping[str, Any]], str | None],
    id_of: Callable[[Any], str],
    out: list[ModelChange],
    ctx: tuple[_Ctx, _Ctx],
) -> None:
    ca, cb = ctx
    for k in sorted(set(before) | set(after), key=repr):
        a, b = before.get(k), after.get(k)
        if a is None and b is not None:
            out.append(
                ModelChange(
                    entity=entity,  # type: ignore[arg-type]
                    change="added",
                    id=id_of(k),
                    table_id=table_of(b),
                    after=dict(b),
                    summary=_summary(entity, "added", id_of(k), table_of(b)),
                )
            )
        elif b is None and a is not None:
            out.append(
                ModelChange(
                    entity=entity,  # type: ignore[arg-type]
                    change="removed",
                    id=id_of(k),
                    table_id=table_of(a),
                    before=dict(a),
                    summary=_summary(entity, "removed", id_of(k), table_of(a)),
                )
            )
        elif a is not None and b is not None:
            if spec is None:  # rules: every definition field
                fa, fb = _rule_fields(a), _rule_fields(b)
                changed = sorted(f for f in set(fa) | set(fb) if fa.get(f) != fb.get(f))
            else:
                changed = [f for f, get in spec.items() if get(a, ca) != get(b, cb)]
            if not changed:
                continue
            key = "changed"
            params: dict[str, Any] = {}
            if entity == "region" and changed == ["range"]:
                key, params = "moved", {"formula_text_unchanged": True}
            elif entity == "column" and changed == ["letter"]:
                key = "moved"
            out.append(
                ModelChange(
                    entity=entity,  # type: ignore[arg-type]
                    change="changed",
                    id=id_of(k),
                    table_id=table_of(b),
                    fields_changed=changed,
                    before={f: _shown(entity, f, a) for f in changed},
                    after={f: _shown(entity, f, b) for f in changed},
                    summary=_summary(entity, key, id_of(k), table_of(b), **params),
                )
            )


def _shown(entity: str, field: str, item: Mapping[str, Any]) -> Any:
    """The value shown in a change's before/after: the item's own value (counts for table columns and
    totals rows)."""
    if entity == "table" and field in ("columns", "totals_rows"):
        return len(item.get(field) or [])
    return item.get(field)


def diff_models(
    a: WorkbookModel, b: WorkbookModel, *, to_model: str | Literal["auto"] | None = "auto"
) -> ModelDiff:
    """Diff of model ``a`` (older) and ``b`` (newer) of one workbook, classified.

    ``to_model`` is ``b.id`` by default; pass ``None`` for a candidate that is not (or will not be) saved.
    """
    if a.file.file_id != b.file.file_id:
        raise ValueError(f"models describe different workbooks: {a.file.file_id} and {b.file.file_id}")
    da, db = a.model_dump(mode="json"), b.model_dump(mode="json")
    ctx = (_Ctx(da), _Ctx(db))
    changes: list[ModelChange] = []

    def ident(k: Any) -> str:
        return k if isinstance(k, str) else k[-1]

    def none(_item: Mapping[str, Any]) -> None:
        return None

    _compare(
        "sheet",
        _index(da["sheets"], lambda s: s["name"], "sheet"),
        _index(db["sheets"], lambda s: s["name"], "sheet"),
        SHEET_FIELDS,
        none,
        ident,
        changes,
        ctx,
    )
    _compare(
        "table",
        _index(da["tables"], lambda t: t["id"], "table"),
        _index(db["tables"], lambda t: t["id"], "table"),
        TABLE_FIELDS,
        lambda t: t["id"],
        ident,
        changes,
        ctx,
    )
    for entity, attr, spec in (("column", "columns", COLUMN_FIELDS), ("key", "keys", KEY_FIELDS)):
        before: dict[Any, Any] = {}
        after: dict[Any, Any] = {}
        for doc, target in ((da, before), (db, after)):
            for t in doc["tables"]:
                for it in t[attr]:
                    k = (t["id"], it["id"])
                    if k in target:
                        raise ValueError(f"duplicate {entity} {k!r} in the model")
                    target[k] = {**it, "_table": t["id"]}
        _compare(entity, before, after, spec, lambda it: it["_table"], ident, changes, ctx)
    file_id = a.file.file_id

    def link_table(link: Mapping[str, Any]) -> str | None:
        for end in (link["source"], link["target"]):
            if end.get("file_id") == file_id and end.get("table_id"):
                return end["table_id"]
        return None

    _compare(
        "link",
        _index(da["links"], lambda x: x["id"], "link"),
        _index(db["links"], lambda x: x["id"], "link"),
        LINK_FIELDS,
        link_table,
        ident,
        changes,
        ctx,
    )
    _compare(
        "region",
        _index(da["dependency_summary"]["regions"], lambda r: r["id"], "region"),
        _index(db["dependency_summary"]["regions"], lambda r: r["id"], "region"),
        REGION_FIELDS,
        lambda r: r.get("table_id"),
        ident,
        changes,
        ctx,
    )
    rules_a = _index(da["rules"], lambda r: r["id"], "rule")
    rules_b = _index(db["rules"], lambda r: r["id"], "rule")
    _compare("rule", rules_a, rules_b, None, rule_table_id, ident, changes, ctx)
    _compare(
        "unresolved",
        _index(da["unresolved"], lambda u: u["id"], "unresolved item"),
        _index(db["unresolved"], lambda u: u["id"], "unresolved item"),
        UNRESOLVED_FIELDS,
        none,
        ident,
        changes,
        ctx,
    )
    _compare(
        "defined_name",
        _index(da["defined_names"], lambda n: (n.get("scope_sheet") or "", n["name"]), "defined name"),
        _index(db["defined_names"], lambda n: (n.get("scope_sheet") or "", n["name"]), "defined name"),
        DEFINED_NAME_FIELDS,
        none,
        ident,
        changes,
        ctx,
    )
    # Strip the helper key from column/key JSON.
    changes = [_strip_helper(c) for c in changes]
    changes.sort(key=lambda c: (_ENTITY_ORDER.index(c.entity), c.table_id or "", c.id, c.change))

    support = [
        SupportChange(rule_id=rid, before=rules_a[rid]["support"], after=rules_b[rid]["support"])
        for rid in sorted(set(rules_a) & set(rules_b))
        if rules_a[rid]["support"] != rules_b[rid]["support"]
    ]
    affected: set[str] = set()
    for c in changes:
        if c.table_id:
            affected.add(c.table_id)
        if c.entity == "link":
            for side in (c.before, c.after):
                for end in ("source", "target"):
                    e = (side or {}).get(end)
                    if isinstance(e, Mapping) and e.get("file_id") == file_id and e.get("table_id"):
                        affected.add(e["table_id"])
        if c.entity == "sheet":
            for side in (c.before, c.after):
                affected.update((side or {}).get("table_ids") or [])
    diff = ModelDiff(
        file_id=file_id,
        from_model=a.id,
        to_model=b.id if to_model == "auto" else to_model,
        from_file_version=a.file.version_id,
        to_file_version=b.file.version_id,
        classification="rows_only",
        changes=changes,
        support_changes=support,
        affected_tables=sorted(affected),
    )
    return diff.model_copy(update={"classification": classify(diff)})


def _strip_helper(c: ModelChange) -> ModelChange:
    if c.entity not in ("column", "key"):
        return c
    upd: dict[str, Any] = {}
    for side in ("before", "after"):
        val = getattr(c, side)
        if val is not None and "_table" in val:
            upd[side] = {k: v for k, v in val.items() if k != "_table"}
    return c.model_copy(update=upd) if upd else c


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def _is_growth(c: ModelChange) -> bool:
    """A 'changed' entry that is only the consequence of additions."""
    before, after = c.before or {}, c.after or {}
    if (
        c.entity == "table"
        and set(c.fields_changed) <= {"range", "columns"}
        and "columns" in c.fields_changed
    ):
        if after.get("columns", 0) <= before.get("columns", 0):
            return False
        if "range" in c.fields_changed:
            ra, rb = before.get("range"), after.get("range")
            if not ra or not rb or _split_range(ra)[0] != _split_range(rb)[0]:
                return False
            ea, eb = _col_of(_split_range(ra)[1]), _col_of(_split_range(rb)[1])
            if ea is None or eb is None or _col_number(eb) <= _col_number(ea):
                return False
        return True
    if c.entity == "sheet" and c.fields_changed == ["table_ids"]:
        return set(before.get("table_ids") or []) < set(after.get("table_ids") or [])
    return False


def classify(diff: ModelDiff) -> Classification:
    """``rows_only`` without item changes; ``additive`` when every change is an addition or the growth an
    addition implies; ``structural`` otherwise."""
    if not diff.changes:
        return "rows_only"
    if all(c.change == "added" or (c.change == "changed" and _is_growth(c)) for c in diff.changes):
        return "additive"
    return "structural"
