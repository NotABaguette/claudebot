"""Tiny raw-OOXML builder and zip helpers for the X1 reader tests (no library re-serialises parts)."""

from __future__ import annotations

import zipfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from xml.sax.saxutils import escape

NS = (
    'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
)
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
FIXED = (2026, 1, 1, 0, 0, 0)

STYLES = (
    DECL + f"<styleSheet {NS}>"
    '<numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/></numFmts>'
    '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
    '<fills count="2"><fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill></fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
    '<xf numFmtId="14" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
    "</styleSheet>"
)


def sheet_xml(rows: str, *, before: str = "", after: str = "", dimension: str | None = None) -> str:
    dim = f'<dimension ref="{dimension}"/>' if dimension else ""
    return DECL + f"<worksheet {NS}>{dim}{before}<sheetData>{rows}</sheetData>{after}</worksheet>"


def sst_xml(strings: Sequence[str]) -> str:
    items = "".join(f'<si><t xml:space="preserve">{escape(s)}</t></si>' for s in strings)
    main = NS[: NS.index(" xmlns:r")]
    return DECL + f'<sst {main} count="{len(strings)}" uniqueCount="{len(strings)}">{items}</sst>'


def build(
    path: Path,
    sheets: Sequence[tuple[str, str]],
    *,
    strings: Sequence[str] | None = None,
    workbook_extra: str = "",
    workbook_pr: str = "",
    sheet_attrs: Mapping[int, str] | None = None,
    extra_parts: Mapping[str, str | bytes] | None = None,
    sheet_rels: Mapping[int, str] | None = None,
    workbook_rels_extra: str = "",
    content_types_extra: str = "",
) -> Path:
    """Write a workbook from raw sheet XML. ``sheets`` is [(name, sheet part xml)]."""
    sheet_attrs = sheet_attrs or {}
    parts: dict[str, str | bytes] = {}
    overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for i in range(1, len(sheets) + 1)
    )
    parts["[Content_Types].xml"] = (
        DECL + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        f"{overrides}{content_types_extra}</Types>"
    )
    parts["_rels/.rels"] = (
        DECL + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    )
    sheet_tags = "".join(
        f'<sheet name="{escape(n)}" sheetId="{i}" r:id="rId{i}"{sheet_attrs.get(i, "")}/>'
        for i, (n, _) in enumerate(sheets, start=1)
    )
    parts["xl/workbook.xml"] = (
        DECL + f"<workbook {NS}>{workbook_pr}<sheets>{sheet_tags}</sheets>{workbook_extra}</workbook>"
    )
    rels = "".join(
        f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, len(sheets) + 1)
    )
    rels += f'<Relationship Id="rIdS" Type="{REL}/styles" Target="styles.xml"/>'
    if strings is not None:
        rels += f'<Relationship Id="rIdT" Type="{REL}/sharedStrings" Target="sharedStrings.xml"/>'
        parts["xl/sharedStrings.xml"] = sst_xml(strings)
    parts["xl/_rels/workbook.xml.rels"] = (
        DECL + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{rels}{workbook_rels_extra}</Relationships>"
    )
    parts["xl/styles.xml"] = STYLES
    for i, (_, xml) in enumerate(sheets, start=1):
        parts[f"xl/worksheets/sheet{i}.xml"] = xml
    for i, body in (sheet_rels or {}).items():
        parts[f"xl/worksheets/_rels/sheet{i}.xml.rels"] = (
            DECL + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{body}</Relationships>"
        )
    parts.update(extra_parts or {})
    write_parts(path, parts)
    return path


def write_parts(
    path: Path,
    parts: Mapping[str, str | bytes],
    *,
    order: Sequence[str] | None = None,
    date_time: tuple[int, int, int, int, int, int] = FIXED,
    compresslevel: int | None = None,
) -> Path:
    names = list(order) if order is not None else list(parts)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=compresslevel) as z:
        for n in names:
            data = parts[n]
            info = zipfile.ZipInfo(n, date_time=date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(
                info, data.encode("utf-8") if isinstance(data, str) else data, compresslevel=compresslevel
            )
    return path


def read_parts(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n) for n in z.namelist()}


def rezip(src: Path, dst: Path, **kw: object) -> Path:
    parts = read_parts(src)
    order = kw.pop("order", None)
    if order == "reverse":
        kw["order"] = list(reversed(list(parts)))
    elif order is not None:
        kw["order"] = order
    return write_parts(dst, parts, **kw)  # type: ignore[arg-type]


def edit(src: Path, dst: Path, part: str, fn: Callable[[str], str]) -> Path:
    parts = read_parts(src)
    before = parts[part].decode("utf-8")
    after = fn(before)
    assert after != before, f"edit of {part} changed nothing"
    parts[part] = after.encode("utf-8")
    return write_parts(dst, parts, order=list(parts))
