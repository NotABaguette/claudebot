"""Quality checks run after every write: what is in the library now is exactly what the Desk meant to put
there. A failed check is reported to the bot and recorded in the ledger (the previous version stays in
Nextcloud's version history)."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from typing import Any

from desk.interfaces import LibraryClient


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_round_trip(client: LibraryClient, path: str, expected: bytes) -> dict[str, Any]:
    """Re-download the file and compare its hash with the bytes that were uploaded."""
    got = client.download(path)
    ok = sha256(got) == sha256(expected)
    return {"check": "round_trip_sha256", "ok": ok, "sha256": sha256(got)}


def check_xlsx_cells(data: bytes, edits: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Re-read every edited cell from the uploaded workbook with the X1 reader and compare its value."""
    from desk.pipeline.formats import as_file, cell_value
    from desk.xlsx.reader import as_cell_source, to_cell_value

    wrong: list[str] = []
    with as_file(data, ".xlsx") as p:
        src = as_cell_source(p)
        for e in edits:
            ref = str(e["cell"]).replace("$", "").upper()
            want = cell_value(e.get("value"))
            rec = src.cell(e["sheet"], ref)
            got = to_cell_value(rec).model_dump(mode="json") if rec else {"type": "empty"}
            if want["type"] == "number" and got.get("type") == "number":
                same = float(got["value"]) == float(want["value"])
            else:
                same = got.get("type") == want["type"] and got.get("value") == want.get("value")
            if not same:
                wrong.append(f"{e['sheet']}!{ref}")
    return {"check": "xlsx_cells_reread", "ok": not wrong, "cells": len(edits), "mismatched": wrong[:50]}


def check_readable(data: bytes, kind: str) -> dict[str, Any]:
    """The written file opens with the Desk's own reader for its kind."""
    from desk.pipeline import formats

    try:
        if kind == "xlsx":
            formats.xlsx_sheets(data)
        elif kind == "docx":
            formats.docx_text(data)
        elif kind == "text":
            formats.decode_text(data)
        return {"check": "opens", "ok": True}
    except Exception as e:  # any reader failure is a failed check, reported, not raised
        return {"check": "opens", "ok": False, "error": str(e)[:300]}
