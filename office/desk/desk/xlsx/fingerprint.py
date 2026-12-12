"""X1: workbook fingerprints.

Two fingerprints, for two questions:

- :func:`fingerprint` returns the contract :class:`~desk.types.Fingerprint`: the hash of the file's
  bytes, the hash of every package part (decompressed bytes, so independent of zip order,
  timestamps and compression level) and per-sheet counts (DESIGN section 4, rule 4). X5 uses it to
  prove that untouched parts are byte-identical.
- :func:`content_fingerprint` answers "did the workbook's content change?". It hashes what a person
  reading the workbook sees as content: every non-empty cell (type, exact value, formula text with
  shared formulas expanded, array range), merges, data validations, conditional formats (presence
  and type), table objects, hyperlink and comment positions, per sheet; and at workbook level the
  sheet list (name, state, direction), defined names, external-link targets, protection and the VBA
  project bytes. It does not change when the zip is re-ordered or re-compressed, when timestamps or
  document properties change, when a shared string becomes an inline string, when a shared formula
  is written out per cell, or when only fonts, fills or borders change. It does change when any of
  the listed content changes. Cached values of external links are a cache and are left out.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from desk.types import ExcelError, Fingerprint, SheetCounts
from desk.xlsx.reader import (
    ReaderLimits,
    _iter_sheet_cells,
    _Package,
    _read_details,
    _Workbook,
)


@dataclass(frozen=True, slots=True)
class ContentFingerprint:
    """Stable content hashes (hex SHA-256)."""

    workbook: str  # everything below together
    sheets: Mapping[str, str]  # worksheet name -> content hash of that sheet
    structure: str  # workbook-level structure only (sheets list, names, links, protection, macros)


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint(path: Path | str, *, limits: ReaderLimits | None = None) -> Fingerprint:
    """Contract fingerprint: file hash, part hashes and per-sheet counts."""
    path = Path(path)
    with _Package(path, limits) as pkg:
        parts: dict[str, str] = {}
        for name in pkg.names():
            h = hashlib.sha256()
            for chunk in pkg.iter_bytes(name):
                h.update(chunk)
            parts[name] = h.hexdigest()
        details = _read_details(pkg)
    sheets = [
        SheetCounts(
            sheet=d.info.name,
            cells=d.cells,
            formulas=d.formulas,
            errors=d.errors,
            merges=len(d.merges),
            validations=len(d.data_validations),
            conditional_formats=len(d.conditional_formats),
            tables=len(d.tables),
            charts=d.charts,
            pivots=d.pivots,
            images=d.images,
            comments=len(d.comments),
            hyperlinks=len(d.hyperlinks),
        )
        for d in details.sheets
        if d.kind == "worksheet"
    ]
    st = details.structure
    return Fingerprint(
        sha256=_file_sha256(path),
        parts=parts,
        sheets=sheets,
        defined_names=len(st.defined_names),
        external_links=len(st.external_links),
        has_macros=st.has_macros,
        workbook_protected=st.protection.workbook_structure,
    )


# ---------------------------------------------------------------------------
# content fingerprint
# ---------------------------------------------------------------------------


def _norm_number(d: Decimal) -> str:
    if d == 0:
        return "0"
    s = format(d.normalize(), "f")
    return s


def _norm_value(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "b:1" if v else "b:0"
    if isinstance(v, Decimal):
        return "n:" + _norm_number(v)
    if isinstance(v, ExcelError):
        return "e:" + v.value
    if isinstance(v, dt.datetime):
        return "d:" + v.isoformat()
    return "s:" + str(v)


def _encode(fields: Iterable[object]) -> bytes:
    """An injective encoding of a record: a field count, then each field's UTF-8 bytes length-
    prefixed, with ``-`` marking None. No cell text can make two different records collide."""
    parts = [b""]
    n = 0
    for f in fields:
        n += 1
        if f is None:
            parts.append(b"-")
        else:
            b = str(f).encode("utf-8", "surrogatepass")
            parts.append(b"%d:" % len(b) + b)
    parts[0] = b"%d|" % n
    return b"".join(parts)


def _record(h: hashlib._Hash, fields: Iterable[object]) -> None:
    h.update(_encode(fields))


def content_fingerprint(path: Path | str, *, limits: ReaderLimits | None = None) -> ContentFingerprint:
    """Hashes that change exactly when cell content, formulas or structure change."""
    with _Package(path, limits) as pkg:
        details = _read_details(pkg)
        wb = _Workbook(pkg)
        st = details.structure
        tables_by_sheet: dict[str, list[str]] = {}
        for t in st.table_objects:
            tables_by_sheet.setdefault(t.sheet, []).append(
                _encode(
                    [
                        t.name,
                        t.display_name,
                        t.ref,
                        _encode(t.columns),
                        t.header_row_count,
                        t.totals_row_count,
                        _encode(x for kv in sorted(t.calculated_columns.items()) for x in kv),
                    ]
                ).hex()
            )
        sheet_hashes: dict[str, str] = {}
        for entry, d in zip(wb.sheets, details.sheets, strict=True):
            if d.kind != "worksheet" or not entry.part:
                continue
            h = hashlib.sha256()
            _record(h, ["sheet-v2"])
            for c in _iter_sheet_cells(wb, entry, r1c1=False, include_empty=False, ranges=False):
                serial = c.serial if c.serial is not None else None
                value = "n:" + _norm_number(serial) if serial is not None else _norm_value(c.value)
                _record(h, ["c", c.ref, c.type, value, c.formula, c.array_ref])
            for m in sorted(d.merges):
                _record(h, ["merge", m])
            for v in sorted(
                (x.sqref, x.type, x.formula1 or "", x.formula2 or "") for x in d.data_validations
            ):
                _record(h, ["dv", *v])
            for cf in sorted((x.sqref, x.type, str(x.extended)) for x in d.conditional_formats):
                _record(h, ["cf", *cf])
            for t in sorted(tables_by_sheet.get(entry.name, [])):
                _record(h, ["table", t])
            for link in sorted(d.hyperlinks):
                _record(h, ["link", link])
            for ref in sorted(d.comments):
                _record(h, ["comment", ref])
            sheet_hashes[entry.name] = h.hexdigest()

        s = hashlib.sha256()
        _record(s, ["structure-v2"])
        for d in details.sheets:
            _record(s, ["sheet", d.info.name, d.kind, d.info.state, d.info.rtl, d.info.protected])
        for n in st.defined_names:
            _record(s, ["name", n.name, n.scope_sheet, n.refers_to, n.hidden])
        for link in details.external_links:
            _record(s, ["xlink", link.index, link.kind, link.target, _encode(link.sheet_names).hex()])
        _record(s, ["protect", st.protection.workbook_structure])
        vba = ""
        if details.vba_part and pkg.has(details.vba_part):
            vh = hashlib.sha256()
            for chunk in pkg.iter_bytes(details.vba_part):
                vh.update(chunk)
            vba = vh.hexdigest()
        _record(s, ["macros", st.has_macros, vba])
        structure = s.hexdigest()

    w = hashlib.sha256()
    _record(w, ["workbook-v2", structure])
    for name in sorted(sheet_hashes):
        _record(w, [name, sheet_hashes[name]])
    return ContentFingerprint(workbook=w.hexdigest(), sheets=sheet_hashes, structure=structure)


__all__ = ["ContentFingerprint", "content_fingerprint", "fingerprint"]
