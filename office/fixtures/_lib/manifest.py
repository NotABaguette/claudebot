"""Helpers that describe generated files for the fixture manifests."""

from __future__ import annotations

import hashlib
import json
import struct
import zipfile
import zlib
from typing import Any

from ooxml import Rich, Workbook, XlError, quote_sheet


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(path: str) -> str:
    with open(path, "rb") as f:
        return sha256_bytes(f.read())


def part_hashes(path: str) -> dict[str, str]:
    with zipfile.ZipFile(path) as z:
        return {n: sha256_bytes(z.read(n)) for n in z.namelist()}


def json_value(v: Any) -> Any:
    if isinstance(v, XlError):
        return {"error": str(v)}
    if isinstance(v, Rich):
        return v.plain
    if isinstance(v, float) and v == int(v) and abs(v) < 1e15:
        return int(v)
    return v


def workbook_counts(wb: Workbook) -> dict:
    """Per-sheet and workbook counts used by the fingerprint (DESIGN 4, rule 4)."""
    sheets = []
    for i, s in enumerate(wb.sheets):
        cells = [c for c in s.cells.values() if c.value is not None or c.formula is not None]
        sheets.append({
            "name": s.name,
            "index": i,
            "state": s.state,
            "rtl": s.rtl,
            "used_range": s.used_range(),
            "cells": len(cells),
            "formulas": sum(1 for c in cells if c.formula is not None),
            "shared_formula_groups": sum(1 for c in cells if c.shared_ref),
            "array_formulas": sum(1 for c in cells if c.array_ref),
            "errors": sum(1 for c in cells if isinstance(c.value, XlError)),
            "merges": len(s.merges),
            "data_validations": len(s.validations),
            "conditional_formats": len(s.cond_formats) + len(s.ext_cond_formats),
            "tables": [t.name for t in s.tables],
            "charts": len(s.drawing.charts) if s.drawing else 0,
            "images": len(s.drawing.images) if s.drawing else 0,
            "pivots": len(s.pivots),
            "comments": len(s.comments),
            "protected": s.protection,
        })
    return {
        "sheets": sheets,
        "defined_names": [
            {"name": n, "refers_to": "=" + f, "scope": (wb.sheets[loc].name if loc is not None else "workbook"),
             "hidden": h}
            for n, f, loc, h in sorted(wb.defined_names, key=lambda d: (d[0].upper(), d[2] or -1))],
        "external_links": [{"index": i + 1, "target": l.target, "sheets": l.sheets}
                           for i, l in enumerate(wb.external_links)],
        "has_macros": wb.vba_bin is not None,
        "pivot_caches": len(wb.pivot_caches),
    }


def cell_listing(wb: Workbook, sheets: list[str] | None = None) -> list[dict]:
    out = []
    for s in wb.sheets:
        if sheets is not None and s.name not in sheets:
            continue
        for (r, c) in sorted(s.cells):
            cell = s.cells[(r, c)]
            if cell.value is None and cell.formula is None:
                continue
            from ooxml import ref as a1
            e: dict[str, Any] = {"cell": f"{quote_sheet(s.name)}!{a1(r, c)}", "value": json_value(cell.value)}
            if cell.formula is not None:
                e["formula"] = "=" + cell.formula
            out.append(e)
    return out


def dump_json(path: str, obj: Any) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=False)
        f.write("\n")


def png(width: int, height: int, pixel) -> bytes:
    """Deterministic RGB PNG; pixel(x, y) -> (r, g, b)."""
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for xx in range(width):
            raw += bytes(pixel(xx, y))

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))
