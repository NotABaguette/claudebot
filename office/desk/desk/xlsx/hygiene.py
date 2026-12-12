"""X6 hygiene rules: compare a workbook package before and after a change and refuse anything a cell
write should never bring with it (DESIGN.md rule 3 and rule 8: "data-leaking formulas are blocked").

``check_hygiene(before, after, diff=None)`` returns one ``HygieneResult`` per rule, always all six, in
this order:

- ``protection_unchanged``: workbook structure protection and each sheet's protection flag are equal,
  and so are the raw ``workbookProtection``, ``fileSharing``, ``sheetProtection`` and
  ``protectedRanges`` elements (a changed password hash or option counts). Until the contract has its
  own rule for it (proposed in ``office/contracts/CHANGES.md``), a sheet that is new and hidden, or a
  sheet whose visibility changed, is also reported here.
- ``no_new_external_links``: no external-link part or target that the base did not have, no new
  external relationship anywhere in the package (hyperlinks, OLE links, attached templates, ...), no new
  data-connection or query-table part.
- ``no_new_macros``: no VBA project, macro sheet, ActiveX control or ribbon customisation that the base
  did not have, and no change to the bytes of an existing one.
- ``no_new_volatile_functions``: no new or changed formula using NOW, TODAY, RAND, RANDBETWEEN,
  RANDARRAY, OFFSET, INDIRECT, CELL or INFO (W1's catalogue).
- ``no_data_leaking_functions``: no new or changed formula using a function that can send data out or
  pull it in from outside: IMAGE, WEBSERVICE, FILTERXML, RTD, CALL, REGISTER.ID, DDE and the other
  external-data functions of W1 (STOCKHISTORY, CUBE*, PY, TRANSLATE, DETECTLANGUAGE ...), HYPERLINK to
  a URL or a computed target, a DDE link (``app|topic!item``), or a reference into another workbook. A
  formula W1 cannot parse is reported too (fail closed).
- ``defined_names_intact``: the defined names (name, scope, formula, hidden flag) are exactly equal.

Positive allowlist of parts. A cell write (X2) changes only worksheet parts (cells, rows and the
dimension), shared strings, ``calcPr`` in the workbook part and the range of extended table parts.
Every other new, changed or removed part fails, with the part named: connection, query-table and
external-link parts (new or changed, with the connection, command, URL and DDE targets that appeared)
and relationship parts under ``no_new_external_links``; embeddings, OLE objects, ActiveX, binary parts
and any other part under ``no_new_macros``. A worksheet whose content outside ``sheetData`` changed
(conditional formats and their x14 extensions, data validations, hyperlinks, objects) and a table part
changed beyond its range fail ``no_data_leaking_functions``; new or changed data-validation formulas
also go through the same function checks as cell formulas. A dedicated rule for the allowlist is
proposed in ``office/contracts/CHANGES.md``.

"New or changed formula" means a formula cell of the after package whose text differs from the same
cell's text before, and whose relative (R1C1) form does not already occur in the same column of the
same sheet before; a calculated column filled down into an appended row is therefore not new, while a
formula typed into a new place is. Only sheets whose part bytes changed are read cell by cell.

Work is bounded by ``HygieneLimits``. When a limit is reached, the affected rules fail with the reason in
``detail``: a check that could not run never passes.

``diff`` (an X4 ``Diff`` or an X2 ``PatchReport``) is optional and only widens the set of sheets read;
the package comparison always runs in full, so a wrong or missing diff cannot hide anything.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from desk.model.formula import (
    EXTERNAL_DATA_FUNCTIONS,
    VOLATILE_FUNCTIONS,
    Binary,
    Func,
    Node,
    Paren,
    Str,
    context_from_structure,
    normalize_function_name,
    parse,
)
from desk.types import CellAddress, HygieneResult
from desk.xlsx.fingerprint import fingerprint
from desk.xlsx.reader import WorkbookDetails, open_package, read_cells, read_details

__all__ = [
    "DATA_LEAKING_FUNCTIONS",
    "HIDDEN_SHEET_RULE",
    "HYGIENE_RULES",
    "HygieneLimits",
    "check_hygiene",
    "hygiene_ok",
]

HYGIENE_RULES: tuple[str, ...] = (
    "protection_unchanged",
    "no_new_external_links",
    "no_new_macros",
    "no_new_volatile_functions",
    "no_data_leaking_functions",
    "defined_names_intact",
)

# Interim home of the "no new hidden sheets" check until a rule of its own is accepted (CHANGES.md).
HIDDEN_SHEET_RULE = "protection_unchanged"

DATA_LEAKING_FUNCTIONS: frozenset[str] = frozenset(
    {"IMAGE", "WEBSERVICE", "FILTERXML", "RTD", "CALL", "REGISTER.ID", "REGISTER", "DDE", "DDEAUTO"}
    | EXTERNAL_DATA_FUNCTIONS
)

_URL = re.compile(r"^\s*(?:[a-z][a-z0-9+.\-]*:|\\\\|//)", re.IGNORECASE)
_DDE = re.compile(r"^=?\s*'?[A-Za-z0-9_.\-]+'?\|")
_MACRO_PART = re.compile(
    r"(?:^|/)(?:vbaProject[^/]*\.bin|vbaData\.xml|vbaProjectSignature[^/]*\.bin)$"
    r"|(?:^|/)activeX/|(?:^|/)macrosheets/|^customUI/|(?:^|/)customUI[^/]*\.xml$"
    r"|(?:^|/)dialogsheets/",
    re.IGNORECASE,
)
_CONNECTION_PART = re.compile(r"(?:^|/)connections\.xml$|(?:^|/)queryTables/|(?:^|/)externalLinks/", re.I)
_PROTECTION_TAGS = (b"sheetProtection", b"protectedRanges", b"protectedRange")
_WORKBOOK_PROTECTION_TAGS = (b"workbookProtection", b"fileSharing")

# Parts the surgical patcher (X2) can change, and what it can change in them. Anything else that is new
# or changed after a change set fails hygiene with the part named.
_WORKSHEET_PART = re.compile(r"^xl/worksheets/[^/]+\.xml$", re.I)
_SHARED_STRINGS_PART = re.compile(r"^xl/sharedStrings\d*\.xml$", re.I)
_WORKBOOK_PART = re.compile(r"^xl/workbook\d*\.xml$", re.I)
_TABLE_PART = re.compile(r"^xl/tables/[^/]+\.xml$", re.I)
_EMBEDDED_PART = re.compile(
    r"(?:^|/)embeddings/|(?:^|/)oleObject|(?:^|/)activeX/|\.bin$|(?:^|/)ctrlProps/", re.IGNORECASE
)
_P = rb"(?:[A-Za-z_][\w.\-]*:)?"
_SHEETDATA_EL = re.compile(rb"<" + _P + rb"sheetData\b(?:[^>]*/>|.*?</" + _P + rb"sheetData\s*>)", re.S)
_DIMENSION_EL = re.compile(rb"<" + _P + rb"dimension\b[^>]*/>")
_SHEET_PROTECTION_EL = re.compile(
    rb"<" + _P + rb"(?:sheetProtection\b[^>]*/>|protectedRanges\b.*?</" + _P + rb"protectedRanges\s*>)", re.S
)
_CALCPR_EL = re.compile(rb"<" + _P + rb"calcPr\b(?:[^>]*/>|[^>]*>.*?</" + _P + rb"calcPr\s*>)", re.S)
_WORKBOOK_SKIP_EL = re.compile(
    rb"<" + _P + rb"(?:workbookProtection|fileSharing)\b[^>]*/>"
    rb"|<" + _P + rb"definedNames\b.*?</" + _P + rb"definedNames\s*>",
    re.S,
)
_SHEET_STATE_ATTR = re.compile(rb"(<" + _P + rb"sheet\b[^>]*?)\s+state=\"[^\"]*\"")
_REF_ATTR = re.compile(rb"\s+ref=\"[^\"]*\"")
_TARGET_ATTR = re.compile(
    rb"\b(connection|command|commandType|url|sourceFile|odcFile|ddeService|ddeTopic|serverCommand|"
    rb"credentials|singleSignOnId|r:id|id|name|target|Target)=\"([^\"]*)\""
)


@dataclass(frozen=True, slots=True)
class HygieneLimits:
    """Bounds on one ``check_hygiene`` call."""

    max_formula_cells: int = 5_000_000  # formula cells read from the changed sheets of each package
    max_new_formulas: int = 200_000  # new or changed formulas parsed
    max_addresses: int = 200  # offending cells listed per rule
    max_rels_parts: int = 10_000  # relationship parts read per package
    max_part_bytes: int = 512 * 1024 * 1024  # a changed part read whole to compare what lies outside cells


DEFAULT_LIMITS = HygieneLimits()


class _LimitReached(Exception):
    pass


# ---------------------------------------------------------------------------
# Package-level facts
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _PackageFacts:
    details: WorkbookDetails
    parts: dict[str, str]  # part name -> sha256
    external_rels: set[tuple[str, str]]
    workbook_protection: tuple[bytes, ...]
    sheet_protection: dict[str, tuple[bytes, ...]]  # sheet part -> protection elements (changed parts only)


def _elements(data: bytes, tags: Iterable[bytes]) -> tuple[bytes, ...]:
    out: list[bytes] = []
    for tag in tags:
        rx = re.compile(rb"<(?:[A-Za-z_][\w.\-]*:)?" + tag + rb"\b[^>]*?(?:/>|>)")
        out += [re.sub(rb"\s+", b" ", m.group(0)) for m in rx.finditer(data)]
    return tuple(sorted(out))


def _stream_elements(chunks: Iterator[bytes], tags: Iterable[bytes]) -> tuple[bytes, ...]:
    """Protection elements of a (large) sheet part, scanned in chunks with an overlap."""
    tags = tuple(tags)
    found: set[bytes] = set()
    tail = b""
    for chunk in chunks:
        buf = tail + chunk
        found.update(_elements(buf, tags))
        tail = buf[-8192:]
    found.update(_elements(tail, tags))
    return tuple(sorted(found))


def _external_rels(pkg: Any, limits: HygieneLimits) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    names = [n for n in pkg.names() if n.endswith(".rels")]
    if len(names) > limits.max_rels_parts:
        raise _LimitReached(f"{len(names)} relationship parts; the check reads {limits.max_rels_parts}")
    for name in names:
        root = pkg.xml(name)
        for el in root:
            tag = el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""
            if tag != "Relationship":
                continue
            if (el.get("TargetMode") or "").lower() == "external":
                rtype = (el.get("Type") or "").rstrip("/").rsplit("/", 1)[-1]
                out.add((rtype, el.get("Target") or ""))
    return out


def _facts(path: Path, changed_parts: set[str], limits: HygieneLimits) -> _PackageFacts:
    details = read_details(path)
    fp = fingerprint(path)
    with open_package(path) as pkg:
        ext = _external_rels(pkg, limits)
        wb_part = next((n for n in pkg.names() if re.fullmatch(r"xl/workbook\d*\.xml", n)), None)
        wb_prot = _elements(pkg.read(wb_part), _WORKBOOK_PROTECTION_TAGS) if wb_part else ()
        sheet_prot: dict[str, tuple[bytes, ...]] = {}
        for sd in details.sheets:
            part = sd.info.part
            if part and part in changed_parts and pkg.has(part):
                sheet_prot[part] = _stream_elements(pkg.iter_bytes(part), _PROTECTION_TAGS)
    return _PackageFacts(details, dict(fp.parts), ext, wb_prot, sheet_prot)


# ---------------------------------------------------------------------------
# Formula scan
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _FormulaFindings:
    volatile: list[tuple[str, str, str]] = dataclasses.field(default_factory=list)  # sheet, ref, why
    leaking: list[tuple[str, str, str]] = dataclasses.field(default_factory=list)
    limit: str | None = None


def _walk(node: Node | None) -> Iterator[Node]:
    if node is None:
        return
    stack: list[Any] = [node]
    seen = 0
    while stack:
        n = stack.pop()
        seen += 1
        if seen > 200_000:
            return
        yield n
        for name in getattr(n, "__slots__", ()):
            v = getattr(n, name, None)
            if isinstance(v, tuple):
                for x in v:
                    if isinstance(x, tuple):
                        stack.extend(y for y in x if hasattr(y, "__slots__"))
                    elif hasattr(x, "__slots__"):
                        stack.append(x)
            elif hasattr(v, "__slots__") and not isinstance(v, str | int | float | bool):
                stack.append(v)


def _leading_literal(node: Any) -> str | None:
    """The literal text a link target starts with (``"https://x/?q="&A1`` gives ``https://x/?q=``)."""
    while True:
        if isinstance(node, Str):
            return node.value
        if isinstance(node, Paren):
            node = node.expr
        elif isinstance(node, Binary) and node.op == "&":
            node = node.left
        else:
            return None


def _hyperlink_targets(ast: Node | None) -> list[tuple[str | None, bool]]:
    """(leading literal text, fully literal) of the target of every HYPERLINK call."""
    out: list[tuple[str | None, bool]] = []
    for n in _walk(ast):
        if isinstance(n, Func) and normalize_function_name(n.name) == "HYPERLINK":
            first = n.args[0] if n.args else None
            out.append((_leading_literal(first), isinstance(first, Str)))
    return out


def _classify(formula: str, ctx: Any) -> tuple[list[str], list[str]]:
    """(volatile reasons, data-leaking reasons) of one formula."""
    p = parse(formula, ctx)
    volatile: list[str] = []
    leaking: list[str] = []
    if p.error is not None:
        if _DDE.match(formula):
            leaking.append("DDE link")
        else:
            leaking.append(f"formula could not be checked ({p.error_code or 'parse error'})")
        return volatile, leaking
    funcs = {normalize_function_name(f) for f in p.functions}
    volatile += sorted(funcs & VOLATILE_FUNCTIONS)
    if p.volatile and not volatile:
        volatile.append("volatile")
    leaking += sorted(funcs & DATA_LEAKING_FUNCTIONS)
    if "HYPERLINK" in funcs:
        for target, literal in _hyperlink_targets(p.ast):
            if target is not None and _URL.match(target):
                leaking.append(f"HYPERLINK to {target[:80]}")
            elif not literal:
                leaking.append("HYPERLINK with a computed target")
    for ref, det in zip(p.refs, p.details, strict=False):
        if ref.kind.value == "external" or det.workbook is not None:
            leaking.append(f"reference to another workbook: {ref.text[:80]}")
            break
    return volatile, leaking


def _scan_formulas(
    before: Path,
    after: Path,
    sheets: list[str],
    before_sheets: set[str],
    after_details: WorkbookDetails,
    limits: HygieneLimits,
) -> _FormulaFindings:
    found = _FormulaFindings()
    base_ctx = context_from_structure(after_details.structure, sheets[0] if sheets else "Sheet1", "A1")
    budget_before = limits.max_formula_cells
    budget_after = limits.max_formula_cells
    parsed = 0
    for sheet in sheets:
        old: dict[str, str] = {}
        old_r1c1: dict[int, set[str]] = {}
        if sheet in before_sheets:
            for rec in read_cells(before, [sheet], include_empty=False, ranges=False):
                if rec.formula is None:
                    continue
                budget_before -= 1
                if budget_before < 0:
                    found.limit = f"more than {limits.max_formula_cells} formula cells in the base"
                    return found
                old[rec.ref] = rec.formula
                if rec.formula_r1c1:
                    old_r1c1.setdefault(rec.col, set()).add(rec.formula_r1c1)
        for rec in read_cells(after, [sheet], include_empty=False, ranges=False):
            if rec.formula is None:
                continue
            budget_after -= 1
            if budget_after < 0:
                found.limit = f"more than {limits.max_formula_cells} formula cells in the result"
                return found
            if old.get(rec.ref) == rec.formula:
                continue
            if rec.formula_r1c1 and rec.formula_r1c1 in old_r1c1.get(rec.col, ()):
                continue
            parsed += 1
            if parsed > limits.max_new_formulas:
                found.limit = f"more than {limits.max_new_formulas} new or changed formulas"
                return found
            ctx = dataclasses.replace(base_ctx, sheet=sheet, cell=rec.ref)
            vol, leak = _classify(rec.formula, ctx)
            if vol:
                found.volatile.append((sheet, rec.ref, ", ".join(vol)))
            if leak:
                found.leaking.append((sheet, rec.ref, ", ".join(leak)))
    return found


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


def _result(
    rule: str, problems: list[str], cells: list[tuple[str, str]] | None, limits: HygieneLimits
) -> HygieneResult:
    addresses: list[CellAddress] = []
    for sheet, ref in (cells or [])[: limits.max_addresses]:
        try:
            addresses.append(CellAddress(sheet=sheet, cell=ref))
        except ValueError:
            continue
    detail = None
    if problems:
        shown = problems[:20]
        detail = "; ".join(shown) + (f"; and {len(problems) - 20} more" if len(problems) > 20 else "")
        detail = detail[:4000]
    return HygieneResult(rule=rule, ok=not problems, addresses=addresses, detail=detail)  # type: ignore[arg-type]


def _diff_sheets(diff: Any, details: WorkbookDetails) -> set[str]:
    """Sheets named by an optional X4 Diff or X2 PatchReport (scope widening only)."""
    out: set[str] = set()
    if diff is None:
        return out
    parts = {sd.info.part: sd.info.name for sd in details.sheets}
    for p in getattr(diff, "parts_changed", ()) or ():
        if p in parts:
            out.add(parts[p])
    for group in ("direct", "ripple", "format_only", "added", "removed", "lookalikes"):
        for cd in getattr(diff, group, ()) or ():
            addr = getattr(cd, "address", None)
            if addr is not None:
                out.add(addr.sheet)
    return out


class _PartTooLarge(Exception):
    pass


@dataclass(slots=True)
class _PartFindings:
    external: list[str] = dataclasses.field(default_factory=list)
    active: list[str] = dataclasses.field(default_factory=list)
    outside_cells: list[str] = dataclasses.field(default_factory=list)


def _residual_worksheet(data: bytes) -> bytes:
    """A worksheet part without what X2 may change (cells, rows, dimension) or protection (its own rule)."""
    d = _SHEETDATA_EL.sub(b"", data, count=1)
    d = _DIMENSION_EL.sub(b"", d)
    return _SHEET_PROTECTION_EL.sub(b"", d)


def _residual_workbook(data: bytes) -> bytes:
    """The workbook part without calcPr (X2 sets fullCalcOnLoad) and what other rules compare."""
    d = _CALCPR_EL.sub(b"", data)
    d = _WORKBOOK_SKIP_EL.sub(b"", d)
    return _SHEET_STATE_ATTR.sub(rb"\1", d)


def _residual_table(data: bytes) -> bytes:
    """A table part without its range references (X2 extends ``ref`` and the autoFilter ``ref``)."""
    return _REF_ATTR.sub(b"", data)


def _read_part(pkg: Any, name: str, limits: HygieneLimits) -> bytes:
    if pkg.info(name).file_size > limits.max_part_bytes:
        raise _PartTooLarge(f"{name} is larger than {limits.max_part_bytes} bytes")
    return pkg.read(name, cap=limits.max_part_bytes)


def _targets(data: bytes) -> set[tuple[str, str]]:
    return {(m.group(1).decode(), m.group(2).decode("utf-8", "replace")) for m in _TARGET_ATTR.finditer(data)}


def _check_parts(
    before: Path, after: Path, fp_b: dict[str, str], fp_a: dict[str, str], limits: HygieneLimits
) -> _PartFindings:
    """Positive allowlist: every new, changed or removed part must be one a cell write (X2) can change,
    changed only where X2 changes it."""
    out = _PartFindings()
    with open_package(before) as pb, open_package(after) as pa:
        for p in sorted(fp_a):
            if fp_b.get(p) == fp_a[p]:
                continue
            new = p not in fp_b
            what = "new part" if new else "changed part"
            try:
                if _CONNECTION_PART.search(p):
                    after_t = _targets(_read_part(pa, p, limits))
                    before_t = set() if new else _targets(_read_part(pb, p, limits))
                    shown = ", ".join(f"{k}={v[:120]}" for k, v in sorted(after_t - before_t)[:10])
                    out.external.append(f"{what} {p}" + (f" ({shown})" if shown else ""))
                elif p.endswith(".rels"):
                    out.external.append(f"{what} {p}: relationships cannot change in a cell write")
                elif _EMBEDDED_PART.search(p) or _MACRO_PART.search(p):
                    out.active.append(f"{what} {p} (embedded object or active content)")
                elif new:
                    out.active.append(f"new part {p} is not one a cell write can add")
                elif _WORKSHEET_PART.match(p):
                    if _residual_worksheet(_read_part(pb, p, limits)) != _residual_worksheet(
                        _read_part(pa, p, limits)
                    ):
                        out.outside_cells.append(
                            f"{p}: content outside the cells changed (conditional formats, validations, "
                            "hyperlinks, objects or extensions)"
                        )
                elif _SHARED_STRINGS_PART.match(p):
                    continue
                elif _WORKBOOK_PART.match(p):
                    if _residual_workbook(_read_part(pb, p, limits)) != _residual_workbook(
                        _read_part(pa, p, limits)
                    ):
                        out.active.append(f"{p}: changed beyond the recalculation flag")
                elif _TABLE_PART.match(p):
                    if _residual_table(_read_part(pb, p, limits)) != _residual_table(
                        _read_part(pa, p, limits)
                    ):
                        out.outside_cells.append(f"{p}: table definition changed beyond its range")
                else:
                    out.active.append(f"changed part {p} is not one a cell write can change")
            except _PartTooLarge as exc:
                out.active.append(f"not checked: {exc}")
                out.outside_cells.append(f"not checked: {exc}")
        for p in sorted(set(fp_b) - set(fp_a)):
            out.active.append(f"part {p} was removed")
    return out


def _validation_formulas(sb: Any, sa: Any, details: WorkbookDetails) -> tuple[list, list]:
    """Volatile and data-leaking findings in new or changed data-validation formulas."""
    old = {(v.sheet, v.sqref, v.type, v.formula1, v.formula2) for v in sb.data_validations}
    base_ctx = context_from_structure(details.structure, "Sheet1", "A1")
    vol: list[tuple[str, str, str]] = []
    leak: list[tuple[str, str, str]] = []
    for v in sa.data_validations:
        if (v.sheet, v.sqref, v.type, v.formula1, v.formula2) in old:
            continue
        first = (v.sqref.split() or ["A1"])[0].split(":")[0].replace("$", "")
        ctx = dataclasses.replace(
            base_ctx, sheet=v.sheet, cell=first if re.fullmatch(r"[A-Z]{1,3}\d+", first) else "A1"
        )
        for f in (v.formula1, v.formula2):
            if not f:
                continue
            text = f if f.startswith("=") else "=" + f
            vo, le = _classify(text, ctx)
            where = (v.sheet, ctx.cell, f"data validation {v.sqref}: ")
            if vo:
                vol.append((where[0], where[1], where[2] + ", ".join(vo)))
            if le:
                leak.append((where[0], where[1], where[2] + ", ".join(le)))
    return vol, leak


def check_hygiene(
    before: Path | str, after: Path | str, diff: Any = None, *, limits: HygieneLimits | None = None
) -> list[HygieneResult]:
    """Compare two versions of one workbook package; one result per hygiene rule (all six, in order)."""
    limits = limits or DEFAULT_LIMITS
    before, after = Path(before), Path(after)
    fp_b = fingerprint(before).parts
    fp_a = fingerprint(after).parts
    changed = {p for p, h in fp_a.items() if fp_b.get(p) != h}
    try:
        fb = _facts(before, changed, limits)
        fa = _facts(after, changed, limits)
    except _LimitReached as exc:
        return [_result(rule, [f"not checked: {exc}"], None, limits) for rule in HYGIENE_RULES]
    sb, sa = fb.details.structure, fa.details.structure

    # protection (and, for now, hidden sheets)
    prot: list[str] = []
    if sb.protection.workbook_structure != sa.protection.workbook_structure:
        prot.append(
            f"workbook structure protection {'added' if sa.protection.workbook_structure else 'removed'}"
        )
    for name, flag in sa.protection.sheets.items():
        if name in sb.protection.sheets and sb.protection.sheets[name] != flag:
            prot.append(f"sheet {name} protection {'added' if flag else 'removed'}")
        elif name not in sb.protection.sheets and flag:
            prot.append(f"new sheet {name} is protected")
    if fb.workbook_protection != fa.workbook_protection:
        prot.append("workbook protection settings changed")
    for part, elems in fa.sheet_protection.items():
        if fb.sheet_protection.get(part, ()) != elems:
            name = next((s.info.name for s in fa.details.sheets if s.info.part == part), part)
            prot.append(f"sheet {name} protection settings changed")
    before_state = {s.name: s.state for s in sb.sheets}
    for s in sa.sheets:
        old = before_state.get(s.name)
        if old is None and s.state != "visible":
            prot.append(f"new {s.state.replace('_', ' ')} sheet {s.name}")
        elif old is not None and old != s.state:
            prot.append(f"sheet {s.name} visibility changed from {old} to {s.state}")

    # external links
    ext: list[str] = []
    before_targets = {(x.index, x.target) for x in sb.external_links}
    for x in sa.external_links:
        if (x.index, x.target) not in before_targets:
            ext.append(f"external link [{x.index}] to {x.target[:200]}")
    for rtype, target in sorted(fa.external_rels - fb.external_rels):
        ext.append(f"new external {rtype} relationship to {target[:200]}")
    parts = _check_parts(before, after, fp_b, fp_a, limits)
    ext += parts.external

    # macros, embedded objects and any part a cell write cannot change
    mac: list[str] = []
    if sa.has_macros and not sb.has_macros:
        mac.append("the workbook now carries macros")
    mac += parts.active

    # formulas
    after_sheets = [s.name for s in sa.sheets]
    before_sheet_names = {s.name for s in sb.sheets}
    scope = {sd.info.name for sd in fa.details.sheets if sd.info.part in changed}
    scope |= {n for n in after_sheets if n not in before_sheet_names}
    scope |= _diff_sheets(diff, fa.details) & set(after_sheets)
    kinds = {sd.info.name: sd.kind for sd in fa.details.sheets}
    sheets = [n for n in after_sheets if n in scope and kinds.get(n) in ("worksheet", "macrosheet")]
    findings = _scan_formulas(before, after, sheets, before_sheet_names, fa.details, limits)
    dv_vol, dv_leak = _validation_formulas(sb, sa, fa.details)
    findings.volatile += dv_vol
    findings.leaking += dv_leak
    if findings.limit is not None:
        vol_problems = [f"not checked: {findings.limit}"]
        leak_problems = [f"not checked: {findings.limit}"]
    else:
        vol_problems = [f"{s}!{r}: {why}" for s, r, why in findings.volatile]
        leak_problems = [f"{s}!{r}: {why}" for s, r, why in findings.leaking]
    leak_problems += parts.outside_cells

    # defined names
    def names(st: Any) -> set[tuple[str, str | None, str, bool]]:
        return {(d.name, d.scope_sheet, d.refers_to, d.hidden) for d in st.defined_names}

    nb, na = names(sb), names(sa)
    dn: list[str] = []
    for n in sorted(nb - na, key=str):
        dn.append(f"defined name {n[0]} removed or changed (was {n[2][:200]})")
    for n in sorted(na - nb, key=str):
        dn.append(f"defined name {n[0]} added or changed (now {n[2][:200]})")

    return [
        _result("protection_unchanged", prot, None, limits),
        _result("no_new_external_links", ext, None, limits),
        _result("no_new_macros", mac, None, limits),
        _result("no_new_volatile_functions", vol_problems, [(s, r) for s, r, _ in findings.volatile], limits),
        _result("no_data_leaking_functions", leak_problems, [(s, r) for s, r, _ in findings.leaking], limits),
        _result("defined_names_intact", dn, None, limits),
    ]


def hygiene_ok(results: Iterable[HygieneResult]) -> bool:
    """True when every hygiene rule passed."""
    return all(r.ok for r in results)
