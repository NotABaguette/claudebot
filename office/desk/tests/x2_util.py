"""Shared helpers for the X2 surgical patcher tests (independent of the patcher's own zip/XML code)."""

from __future__ import annotations

import datetime as dt
import os
import posixpath
import shutil
import struct
import subprocess
import warnings
import zipfile
from pathlib import Path
from typing import Any

import openpyxl
from lxml import etree

from desk.types import AppendRowOp, ResolvedCell, WriteCellOp

warnings.simplefilter("ignore")

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
STRUCTURE = FIXTURES / "structure"
PURCHASES = FIXTURES / "purchases"
T0 = sorted(p for p in STRUCTURE.iterdir() if p.suffix in (".xlsx", ".xlsm") and p.name != "xml_bomb.xlsx")
T1 = [PURCHASES / n for n in ("Purchases.xlsx", "خرید.xlsx", "مشتريات.xlsx", "Logistics.xlsx")] + sorted(
    (PURCHASES / "history").glob("*.xlsx")
)
FID = "fil_test"

MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


# --- values ---------------------------------------------------------------


def num(v: str) -> dict[str, Any]:
    return {"type": "number", "value": v}


def txt(v: str) -> dict[str, Any]:
    return {"type": "text", "value": v}


def boolean(v: bool) -> dict[str, Any]:
    return {"type": "bool", "value": v}


def err(v: str) -> dict[str, Any]:
    return {"type": "error", "value": v}


def empty() -> dict[str, Any]:
    return {"type": "empty"}


def date(v: str, serial: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "date", "value": v}
    if serial is not None:
        out["serial"] = serial
    return out


def W(sheet: str, cell: str, value: dict[str, Any], i: int = 0, fid: str = FID) -> WriteCellOp:
    return WriteCellOp(kind="write_cell", file_id=fid, sheet=sheet, cell=cell, value=value, op_index=i)


def A(
    sheet: str,
    row: int,
    style_from_row: int,
    cells: dict[str, dict[str, Any]],
    formula_cells: list[str] = (),  # type: ignore[assignment]
    table_object: str | None = None,
    i: int = 0,
    offset: int = 0,
    fid: str = FID,
) -> AppendRowOp:
    return AppendRowOp(
        kind="append_row",
        file_id=fid,
        sheet=sheet,
        table_id="tbl",
        table_object=table_object,
        row=row,
        style_from_row=style_from_row,
        cells=[ResolvedCell(cell=c, column_id="col", value=v) for c, v in cells.items()],
        formula_cells=list(formula_cells),
        op_index=i,
        row_offset=offset,
    )


# --- zip comparison ---------------------------------------------------------


def raw_members(path: Path) -> list[tuple[str, tuple[Any, ...], bytes, bytes]]:
    """(name, metadata, raw compressed bytes, uncompressed bytes) in archive order."""
    data = path.read_bytes()
    out = []
    with zipfile.ZipFile(path) as z:
        infos = sorted(z.infolist(), key=lambda i: i.header_offset)
        for i in infos:
            n, m = struct.unpack_from("<HH", data, i.header_offset + 26)
            start = i.header_offset + 30 + n + m
            meta = (
                i.date_time,
                i.compress_type,
                i.external_attr,
                i.internal_attr,
                i.create_system,
                i.create_version,
                i.extract_version,
                i.extra,
                i.comment,
                i.flag_bits & ~0x8,
            )
            out.append((i.filename, meta, data[start : start + i.compress_size], z.read(i.filename)))
    return out


def changed_members(src: Path, dst: Path) -> set[str]:
    a, b = raw_members(src), raw_members(dst)
    assert [x[0] for x in a] == [x[0] for x in b], "member order or set changed"
    changed = set()
    for (name, meta_a, raw_a, data_a), (_n, meta_b, raw_b, data_b) in zip(a, b, strict=True):
        if data_a != data_b:
            changed.add(name)
            assert meta_a[:7] == meta_b[:7], f"metadata of {name} changed"
        else:
            assert raw_a == raw_b, f"{name}: same content but different compressed bytes"
            assert meta_a == meta_b, f"{name}: metadata changed"
    return changed


def sheet_parts(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as z:
        rels = etree.fromstring(z.read("_rels/.rels"))
        wb_part = next(r.get("Target") for r in rels if r.get("Type", "").endswith("/officeDocument")).lstrip(
            "/"
        )
        wb = etree.fromstring(z.read(wb_part))
        wrels_path = posixpath.join(
            posixpath.dirname(wb_part), "_rels", posixpath.basename(wb_part) + ".rels"
        )
        wrels = {r.get("Id"): r.get("Target") for r in etree.fromstring(z.read(wrels_path))}
        out = {}
        for sh in wb.find(MAIN + "sheets"):
            target = wrels[sh.get(REL + "id")]
            out[sh.get("name")] = posixpath.normpath(posixpath.join(posixpath.dirname(wb_part), target))
        return out


def part_of(path: Path, kind: str) -> set[str]:
    with zipfile.ZipFile(path) as z:
        return {n for n in z.namelist() if kind in n}


# --- cell re-read (openpyxl, independent of the patcher) ------------------


def cells_of(path: Path, sheet: str) -> dict[str, tuple[Any, str, int]]:
    wb = openpyxl.load_workbook(path, data_only=False)
    ws = wb[sheet]
    out = {}
    for row in ws.iter_rows():
        for c in row:
            v = c.value
            if v is None and not c.has_style:
                continue
            if not isinstance(v, str | int | float | bool | dt.datetime | dt.date | dt.time | type(None)):
                v = repr(v)
            out[c.coordinate] = (v, c.number_format, c.style_id)
    return out


def expected_py(value: dict[str, Any]) -> Any:
    t = value["type"]
    if t == "empty":
        return None
    if t == "number":
        f = float(value["value"])
        return f
    if t == "text":
        return value["value"]
    if t == "bool":
        return value["value"]
    if t == "error":
        return value["value"]
    if t == "date":
        s = value["value"]
        return (
            dt.datetime.fromisoformat(s)
            if "T" in s
            else dt.datetime.combine(dt.date.fromisoformat(s), dt.time())
        )
    raise AssertionError(t)


def same_value(got: Any, want: Any) -> bool:
    if isinstance(want, float) and isinstance(got, int | float) and not isinstance(got, bool):
        return abs(got - want) <= 1e-12 * max(1.0, abs(want))
    return got == want and type(got) is type(want)


# --- synthetic workbooks ----------------------------------------------------

CT_MAIN = "application/vnd.openxmlformats-officedocument.spreadsheetml"
STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/></numFmts>'
    '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
    '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'  # noqa: E501
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyProtection="1"><protection locked="0"/></xf>'  # noqa: E501
    '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'
)


def make_xlsx(
    path: Path,
    sheet_xml: str,
    *,
    sst: list[str] | None = None,
    sheet_rels: str | None = None,
    extra_parts: dict[str, str | bytes] | None = None,
    extra_wb_rels: str = "",
    extra_ct: str = "",
    workbook_tail: str = '<calcPr calcId="191029"/>',
    prefix_ns: bool = False,
) -> Path:
    """Write a minimal workbook with one sheet named 'S'; sheet_xml is the full worksheet part."""
    ct = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/xl/workbook.xml" ContentType="{CT_MAIN}.sheet.main+xml"/>'
        f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{CT_MAIN}.worksheet+xml"/>'
        f'<Override PartName="/xl/styles.xml" ContentType="{CT_MAIN}.styles+xml"/>'
        + (
            f'<Override PartName="/xl/sharedStrings.xml" ContentType="{CT_MAIN}.sharedStrings+xml"/>'
            if sst
            else ""
        )
        + extra_ct
        + "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'  # noqa: E501
        "</Relationships>"
    )
    wb = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets>{workbook_tail}</workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'  # noqa: E501
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'  # noqa: E501
        + (
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'  # noqa: E501
            if sst
            else ""
        )
        + extra_wb_rels
        + "</Relationships>"
    )
    parts: dict[str, str | bytes] = {
        "[Content_Types].xml": ct,
        "_rels/.rels": rels,
        "xl/workbook.xml": wb,
        "xl/_rels/workbook.xml.rels": wb_rels,
        "xl/worksheets/sheet1.xml": sheet_xml,
        "xl/styles.xml": STYLES,
    }
    if sst:
        items = "".join(f"<si><t>{s}</t></si>" for s in sst)
        parts["xl/sharedStrings.xml"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(sst)}" '
            f'uniqueCount="{len(sst)}">{items}</sst>'
        )
    if sheet_rels:
        parts["xl/worksheets/_rels/sheet1.xml.rels"] = sheet_rels
    parts.update(extra_parts or {})
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            zi = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, data)
    return path


def sheet(body: str, before: str = "", after: str = "") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<dimension ref="A1:C3"/>{before}<sheetData>{body}</sheetData>{after}</worksheet>'
    )


# --- LibreOffice ------------------------------------------------------------

_ITEM = (
    '<item oor:path="/org.openoffice.Office.Calc/Formula/Load">'
    '<prop oor:name="{}" oor:op="fuse"><value>0</value></prop></item>\n'
)
XCU = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
    'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
    + _ITEM.format("OOXMLRecalcMode")
    + _ITEM.format("ODFRecalcMode")
    + "</oor:items>\n"
)


def find_soffice() -> str | None:
    for cand in (
        os.environ.get("SOFFICE"),
        shutil.which("soffice"),
        shutil.which("libreoffice"),
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ):
        if cand and os.path.exists(cand):
            return cand
    return None


def lo_convert(
    soffice: str, profile: Path, files: list[Path], outdir: Path, timeout: int = 600
) -> dict[Path, Path | None]:
    """Convert files to xlsx with always-recalculate; returns input -> output (None on failure)."""
    user = profile / "user"
    user.mkdir(parents=True, exist_ok=True)
    (user / "registrymodifications.xcu").write_text(XCU)
    outdir.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(
            [
                soffice,
                f"-env:UserInstallation=file://{profile}",
                "--headless",
                "--norestore",
                "--convert-to",
                "xlsx",
                "--outdir",
                str(outdir),
                *map(str, files),
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return dict.fromkeys(files)
    out: dict[Path, Path | None] = {}
    for f in files:
        o = outdir / (f.stem + ".xlsx")
        out[f] = o if o.exists() and o.stat().st_size > 0 else None
    return out
