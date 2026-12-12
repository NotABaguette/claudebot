"""Helpers for the X3 calculation-engine tests."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

from desk.types import DateCellValue, ErrorValue, ExcelError, NumberValue, TextValue

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
STRUCTURE = FIXTURES / "structure"
PURCHASES = FIXTURES / "purchases"
FAKE_ASPOSE = Path(__file__).resolve().parent / "fake_aspose"

sys.path.insert(0, str(FIXTURES / "_lib"))
from ooxml import Workbook  # noqa: E402  (the fixture generators' raw OOXML writer)
from vba import vba_project_bin  # noqa: E402

__all__ = ["FAKE_ASPOSE", "PURCHASES", "STRUCTURE", "Workbook", "vba_project_bin"]


def manifest(which: Path) -> dict[str, Any]:
    return json.loads((which / "manifest.json").read_text(encoding="utf-8"))


def t0_books() -> list[dict[str, Any]]:
    return [w for w in manifest(STRUCTURE)["workbooks"] if w.get("opens_in_libreoffice")]


def t1_books() -> list[dict[str, Any]]:
    return [w for w in manifest(PURCHASES)["workbooks"] if w.get("opens_in_libreoffice")]


def lo_expected(entry: dict[str, Any]) -> Any:
    """A manifest ``engine_disagreements`` LibreOffice value as a CellValue."""
    v = entry["libreoffice"]
    if isinstance(v, dict) and "error" in v:
        return ErrorValue(type="error", value=ExcelError(v["error"]))
    return (
        NumberValue(type="number", value=v) if isinstance(v, int | float) else TextValue(type="text", value=v)
    )


def manifest_value(v: dict[str, Any]) -> Any:
    t = v["type"]
    if t == "number":
        return NumberValue(type="number", value=v["value"])
    if t == "text":
        return TextValue(type="text", value=v["value"])
    if t == "error":
        return ErrorValue(type="error", value=ExcelError(v["value"]))
    if t == "date":
        return DateCellValue(type="date", value=v["value"], serial=v.get("serial"))
    raise AssertionError(t)


def fake_engine(path: Path, body: str) -> str:
    """A shell script standing in for soffice (crash, hang, failure); returns its path."""
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(path)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def simple_book(path: Path, cells: dict[str, tuple[Any, str | None]], *, sheet: str = "S") -> Path:
    """A one-sheet workbook: ``{"A1": (cached value, formula or None)}``."""
    wb = Workbook()
    ws = wb.add_sheet(sheet)
    for ref, (value, formula) in cells.items():
        ws.set(ref, value, formula)
    wb.save(str(path))
    return path
