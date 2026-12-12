"""W7 model diff: what changed between two model versions of one workbook, and how serious it is.

``diff_models(a, b)`` compares two :class:`~desk.types.WorkbookModel` documents of the same workbook and
returns a :class:`~desk.types.ModelDiff`; ``classify(diff)`` gives ``rows_only``, ``additive`` or
``structural`` (the contract's three classes).

What counts as a change
-----------------------
Items are matched by identity: sheets by name, tables, links, regions and unresolved items by id, columns
and keys by (table, id), rules by rule id (a content hash, stable while the rule's content is unchanged),
defined names by name. Only an item's *definition* is compared, never what moves when rows are added:

- Ranges are compared by their columns (and, for tables, the top-left cell), not their last row. A table
  growing from ``A1:G249`` to ``A1:G295`` is not a change; ``A1:G295`` to ``A1:H295`` is.
- Formulas are compared with the rows of area references abstracted (``R[1]C[-3]:R[293]C[-3]`` and
  ``$A$2:$A$31`` keep their columns, lose their rows), so a total extended over new rows is not a change,
  while a single-cell reference to another row (``R[-1]C``) still is.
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
    "normalise_formula",
    "normalise_range",
]

# Entity order of the change list (then by table and id), so diffs are deterministic.
_ENTITY_ORDER = ("sheet", "table", "column", "key", "link", "region", "rule", "unresolved", "defined_name")

# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

_R1C1_PART = r"(?:\[-?\d+\]|\d+)?"
_R1C1_AREA = re.compile(rf"(?<![A-Za-z0-9_\]])R{_R1C1_PART}C({_R1C1_PART}):R{_R1C1_PART}C({_R1C1_PART})")
_A1_AREA = re.compile(r"(?<![A-Za-z0-9_$])(\$?[A-Z]{1,3})\$?\d+:(\$?[A-Z]{1,3})\$?\d+(?![0-9])")
_CELL = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+)$")
_COL = re.compile(r"^\$?([A-Z]{1,3})$")


def normalise_formula(formula: str | None) -> str | None:
    """A formula with the rows of its area references abstracted (R1C1 and A1 forms)."""
    if formula is None:
        return None
    out = _R1C1_AREA.sub(lambda m: f"R#C{m.group(1)}:R#C{m.group(2)}", formula)
    return _A1_AREA.sub(lambda m: f"{m.group(1)}#:{m.group(2)}#", out)


def _split_range(rng: str) -> tuple[str, str]:
    a, _, b = rng.partition(":")
    return a, (b or a)


def _col_of(ref: str) -> str | None:
    m = _CELL.match(ref) or _COL.match(ref)
    return m.group(1).replace("$", "") if m else None


def normalise_range(rng: str | None, *, keep_top_left: bool = False) -> str | None:
    """Columns of a range (``G2:G309`` -> ``G:G``); with ``keep_top_left`` the first cell stays whole
    (``A1:H309`` -> ``A1:H``). Ranges that are not cell or column ranges are returned unchanged."""
    if rng is None:
        return None
    first, last = _split_range(rng.replace("$", ""))
    c1, c2 = _col_of(first), _col_of(last)
    if c1 is None or c2 is None:
        return rng
    return f"{first if keep_top_left else c1}:{c2}"


def _norm_address(addr: Mapping[str, Any] | None) -> tuple[Any, ...] | None:
    if addr is None:
        return None
    return (addr.get("file_id"), addr.get("sheet"), normalise_range(addr.get("range")))


def _norm_addresses(addrs: Iterable[Mapping[str, Any]] | None) -> list[tuple[Any, ...]]:
    return sorted({_norm_address(a) for a in (addrs or [])}, key=repr)  # type: ignore[arg-type]


def _norm_link_end(end: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        end.get("file_id"),
        end.get("table_id"),
        tuple(end.get("column_ids") or ()),
        _norm_address(end.get("range")),
    )


# ---------------------------------------------------------------------------
# Item definitions (what is compared per entity)
# ---------------------------------------------------------------------------

# field -> function(item JSON) -> comparable value. Field names are the item's own where possible.
FieldSpec = Mapping[str, Callable[[Mapping[str, Any]], Any]]


def _f(name: str) -> Callable[[Mapping[str, Any]], Any]:
    return lambda item: item.get(name)


SHEET_FIELDS: FieldSpec = {
    "index": _f("index"),
    "state": _f("state"),
    "rtl": _f("rtl"),
    "protected": _f("protected"),
    "table_ids": lambda s: sorted(s.get("table_ids") or []),
}
TABLE_FIELDS: FieldSpec = {
    "name": _f("name"),
    "sheet": _f("sheet"),
    "range": lambda t: normalise_range(t.get("range"), keep_top_left=True),
    "header_rows": _f("header_rows"),
    "first_data_row": _f("first_data_row"),
    "totals_rows": lambda t: len(t.get("totals_rows") or []),
    "table_object": _f("table_object"),
    "source": _f("source"),
    "columns": lambda t: len(t.get("columns") or []),
}
COLUMN_FIELDS: FieldSpec = {
    "header": _f("header"),
    "letter": _f("letter"),
    "type": _f("type"),
    "role": _f("role"),
    "formula_r1c1": lambda c: normalise_formula(c.get("formula_r1c1")),
    "required": _f("required"),
    "identifier_scheme": _f("identifier_scheme"),
    "locale": _f("locale"),
}
KEY_FIELDS: FieldSpec = {"columns": _f("columns"), "kind": _f("kind")}
LINK_FIELDS: FieldSpec = {
    "kind": _f("kind"),
    "source": lambda link: _norm_link_end(link["source"]),
    "target": lambda link: _norm_link_end(link["target"]),
    "cross_workbook": _f("cross_workbook"),
    "function": _f("function"),
}
REGION_FIELDS: FieldSpec = {
    "sheet": _f("sheet"),
    "range": lambda r: normalise_range(r.get("range")),
    "formula_r1c1": lambda r: normalise_formula(r.get("formula_r1c1")),
    "table_id": _f("table_id"),
    "column_id": _f("column_id"),
    "reads": lambda r: _norm_addresses(r.get("reads")),
    "functions": lambda r: sorted(r.get("functions") or []),
    "volatile": _f("volatile"),
    "dynamic": _f("dynamic"),
}
UNRESOLVED_FIELDS: FieldSpec = {
    "kind": _f("kind"),
    "location": lambda u: _norm_address(u.get("location")),
    "formula": lambda u: normalise_formula(u.get("formula")),
    "reach": lambda u: _norm_addresses(u.get("reach")),
    "reaches_everything": _f("reaches_everything"),
}
DEFINED_NAME_FIELDS: FieldSpec = {
    "refers_to": lambda n: normalise_formula(n.get("refers_to")),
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
) -> None:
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
                changed = [f for f, get in spec.items() if get(a) != get(b)]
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
    )
    _compare(
        "table",
        _index(da["tables"], lambda t: t["id"], "table"),
        _index(db["tables"], lambda t: t["id"], "table"),
        TABLE_FIELDS,
        lambda t: t["id"],
        ident,
        changes,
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
        _compare(entity, before, after, spec, lambda it: it["_table"], ident, changes)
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
    )
    _compare(
        "region",
        _index(da["dependency_summary"]["regions"], lambda r: r["id"], "region"),
        _index(db["dependency_summary"]["regions"], lambda r: r["id"], "region"),
        REGION_FIELDS,
        lambda r: r.get("table_id"),
        ident,
        changes,
    )
    rules_a = _index(da["rules"], lambda r: r["id"], "rule")
    rules_b = _index(db["rules"], lambda r: r["id"], "rule")
    _compare("rule", rules_a, rules_b, None, rule_table_id, ident, changes)
    _compare(
        "unresolved",
        _index(da["unresolved"], lambda u: u["id"], "unresolved item"),
        _index(db["unresolved"], lambda u: u["id"], "unresolved item"),
        UNRESOLVED_FIELDS,
        none,
        ident,
        changes,
    )
    _compare(
        "defined_name",
        _index(da["defined_names"], lambda n: (n.get("scope_sheet") or "", n["name"]), "defined name"),
        _index(db["defined_names"], lambda n: (n.get("scope_sheet") or "", n["name"]), "defined name"),
        DEFINED_NAME_FIELDS,
        none,
        ident,
        changes,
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


def _col_number(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch) - 64)
    return n


def classify(diff: ModelDiff) -> Classification:
    """``rows_only`` without item changes; ``additive`` when every change is an addition or the growth an
    addition implies; ``structural`` otherwise."""
    if not diff.changes:
        return "rows_only"
    if all(c.change == "added" or (c.change == "changed" and _is_growth(c)) for c in diff.changes):
        return "additive"
    return "structural"
