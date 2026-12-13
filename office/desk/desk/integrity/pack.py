"""Template packs: a team's document types, schemas, cross-document rules and report mappings, as data.

A pack is YAML or JSON. Nothing in the engine knows about any particular kind of document: the trade
import pack (PI, CI, PL, BL, COO) is one example among the packs shipped in ``packs/``. A pack drafted by a
bot from sample documents has ``status: draft`` and is not used for checks until a named human approves it.

Rule kinds (all compile to the safe expression language in ``expr.py``):

- ``expr``: ``expr`` must be true.
- ``equal``: ``left`` equals ``right`` within ``tolerance`` (absolute) or ``tolerance_pct``; text compares normalised.
- ``sum``: the sum of ``items`` equals ``total`` within ``tolerance``.
- ``math``: alias of ``expr`` for arithmetic checks.
- ``date_order``: the ``dates`` never go backwards.
- ``fuzzy``: ``left`` and ``right`` are at least ``min`` similar (0..1) after normalising names and addresses.
- ``regex``: ``value`` (or every item of it) fully matches ``pattern``.
- ``check_digit``: ``value`` passes ``algorithm`` (iso6346, luhn, mod97).
- ``lookup``: ``value`` is in the pack's lookup table ``table``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from desk.integrity import expr as X

FieldType = Literal["string", "number", "money", "date", "code", "text"]
PACK_DIR = Path(__file__).parent / "packs"


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FieldDef(_M):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    type: FieldType = "string"
    labels: list[str] = Field(min_length=1)
    unit: str | None = None
    required: bool = False
    pattern: str | None = Field(default=None, max_length=X.MAX_PATTERN)
    description: str = ""


class ColumnDef(_M):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    type: FieldType = "string"
    labels: list[str] = Field(min_length=1)
    unit: str | None = None


class TableDef(_M):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    columns: list[ColumnDef] = Field(min_length=1)
    stop: list[str] = Field(default_factory=lambda: ["Total"])


class DocTypeDef(_M):
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    name: str
    detect: list[str] = Field(default_factory=list)
    fields: list[FieldDef] = Field(default_factory=list)
    tables: list[TableDef] = Field(default_factory=list)


class RuleDef(_M):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]*$")
    title: str
    kind: Literal["expr", "math", "equal", "sum", "date_order", "fuzzy", "regex", "check_digit", "lookup"]
    severity: Literal["error", "warning"] = "error"
    expr: str | None = None
    left: str | None = None
    right: str | None = None
    items: str | None = None
    total: str | None = None
    dates: list[str] | None = None
    value: str | None = None
    pattern: str | None = Field(default=None, max_length=X.MAX_PATTERN)
    algorithm: Literal["iso6346", "luhn", "mod97"] | None = None
    table: str | None = None
    tolerance: float | None = None
    tolerance_pct: float | None = None
    min: float | None = None
    explain: list[str] = Field(default_factory=list)
    hint: str = ""

    def compiled(self) -> str:
        """The rule as one expression in the safe language."""
        k = self.kind

        def need(*names: str) -> None:
            missing = [n for n in names if getattr(self, n) in (None, [], "")]
            if missing:
                raise ValueError(f"rule {self.id}: kind {k} needs {', '.join(missing)}")

        if k in ("expr", "math"):
            need("expr")
            return str(self.expr)
        if k == "equal":
            need("left", "right")
            if self.tolerance is None and self.tolerance_pct is None:
                return f"({self.left}) == ({self.right})"
            return f"approx({self.left}, {self.right}, {self.tolerance or 0}, {self.tolerance_pct or 0})"
        if k == "sum":
            need("items", "total")
            return f"approx(sum({self.items}), {self.total}, {self.tolerance if self.tolerance is not None else 0.01}, {self.tolerance_pct or 0})"
        if k == "date_order":
            need("dates")
            return f"ordered([{', '.join(self.dates or [])}])"
        if k == "fuzzy":
            need("left", "right")
            return f"fuzzy({self.left}, {self.right}) >= {self.min if self.min is not None else 0.85}"
        if k == "regex":
            need("value", "pattern")
            return f"regex({self.value}, {json.dumps(self.pattern)})"
        if k == "check_digit":
            need("value", "algorithm")
            return f"check_digit({self.value}, {json.dumps(self.algorithm)})"
        if k == "lookup":
            need("value", "table")
            return f"every({self.value}, present(lookup(lookups.{self.table}, row)))"
        raise ValueError(f"unknown rule kind {k}")


class CellMap(_M):
    cell: str = Field(pattern=r"^[A-Z]{1,3}[1-9][0-9]*$")
    expr: str
    sheet: str | None = None
    tolerance: float | None = None
    label: str = ""


class TableMap(_M):
    sheet: str | None = None
    start_row: int = Field(ge=1)
    source: str
    columns: dict[str, str]
    tolerance: float | None = None

    @field_validator("columns")
    @classmethod
    def _cols(cls, v: dict[str, str]) -> dict[str, str]:
        for k in v:
            if not k.isalpha() or not k.isupper() or len(k) > 3:
                raise ValueError(f"column {k!r} must be a column letter like B")
        return v


class ReportDef(_M):
    name: str
    match: str = "*.xlsx"
    sheet: str | None = None
    cells: list[CellMap] = Field(default_factory=list)
    tables: list[TableMap] = Field(default_factory=list)
    flag_unmapped: bool = True


class Pack(_M):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    name: str
    version: int = 1
    status: Literal["draft", "approved"] = "approved"
    approved_by: str | None = None
    description: str = ""
    tolerances: dict[str, float] = Field(default_factory=lambda: {"default": 0.01})
    lookups: dict[str, Any] = Field(default_factory=dict)
    document_types: list[DocTypeDef] = Field(min_length=1)
    rules: list[RuleDef] = Field(default_factory=list)
    reports: list[ReportDef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> Pack:
        ids = [d.id for d in self.document_types]
        if len(set(ids)) != len(ids):
            raise ValueError("document type ids must be unique")
        rids = [r.id for r in self.rules]
        if len(set(rids)) != len(rids):
            raise ValueError("rule ids must be unique")
        reserved = {"row", "i", "tol", "lookups", "true", "false", "null", "and", "or", "not"}
        if reserved & set(ids):
            raise ValueError(f"document type ids cannot be {sorted(reserved & set(ids))}")
        for r in self.rules:
            src = r.compiled()
            try:
                X.parse(src)
                for e in r.explain:
                    X.parse(e)
            except X.ExprError as e:
                raise ValueError(f"rule {r.id}: {e}") from None
        for rep in self.reports:
            for c in rep.cells:
                try:
                    X.parse(c.expr)
                except X.ExprError as e:
                    raise ValueError(f"report {rep.name} cell {c.cell}: {e}") from None
            for t in rep.tables:
                for src in [t.source, *t.columns.values()]:
                    try:
                        X.parse(src)
                    except X.ExprError as e:
                        raise ValueError(f"report {rep.name} table: {e}") from None
        return self

    def doc_type(self, id_: str) -> DocTypeDef:
        for d in self.document_types:
            if d.id == id_:
                return d
        raise KeyError(id_)

    def rule_needs(self, rule: RuleDef) -> set[str]:
        """The document types a rule reads: it is not applicable to a case without them."""
        ids = {d.id for d in self.document_types}
        return X.names(X.parse(rule.compiled())) & ids


def load_pack(src: str | Path | dict[str, Any]) -> Pack:
    """A pack from a dict, YAML/JSON text, or a file path."""
    if isinstance(src, dict):
        return Pack.model_validate(src)
    if isinstance(src, Path) or (
        isinstance(src, str) and "\n" not in src and src.endswith((".yaml", ".yml", ".json"))
    ):
        text = Path(src).read_text(encoding="utf-8")
    else:
        text = str(src)
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise ValueError("a pack is a mapping")
    return Pack.model_validate(data)


def builtin_packs() -> dict[str, Pack]:
    return {p.id: p for p in (load_pack(f) for f in sorted(PACK_DIR.glob("*.yaml")))}


def dump_pack(p: Pack) -> str:
    return yaml.safe_dump(
        p.model_dump(exclude_none=True, exclude_defaults=False), sort_keys=False, allow_unicode=True
    )
