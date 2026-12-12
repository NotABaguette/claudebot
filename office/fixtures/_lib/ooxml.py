"""Deterministic raw OOXML (SpreadsheetML) package writer for test fixtures.

Why raw parts: the fixtures need structures that Python libraries either cannot
author or author non-deterministically (shared formulas with cached values,
structured references in table formula columns, external-link parts with cached
sheet data, x14 extended conditional formats, pivot caches, macro parts, inline
and rich-text strings, RTL sheet views). Every part is written by hand here, the
zip uses a fixed timestamp and order, so a rerun produces the same bytes.

The writer never evaluates formulas. Callers pass the cached value they computed
themselves; the fixture manifests record the same values.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from typing import Any
from xml.sax.saxutils import escape

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
NS_X14AC = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/ac"
NS_X14 = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
NS_XM = "http://schemas.microsoft.com/office/excel/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

FIXED_DATE = (2026, 1, 1, 0, 0, 0)
XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


# ---------------------------------------------------------------- references

def col_letter(c: int) -> str:
    s = ""
    while c:
        c, r = divmod(c - 1, 26)
        s = chr(65 + r) + s
    return s


def col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def ref(row: int, col: int) -> str:
    return f"{col_letter(col)}{row}"


_REF_RE = re.compile(r"^([A-Z]+)(\d+)$")


def parse_ref(a1: str) -> tuple[int, int]:
    m = _REF_RE.match(a1)
    if not m:
        raise ValueError(a1)
    return int(m.group(2)), col_index(m.group(1))


def quote_sheet(name: str) -> str:
    """Quote a sheet name for use in a formula. Non-ASCII or non-word names are quoted."""
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", name) and not re.fullmatch(r"[A-Za-z]{1,3}\d+", name):
        return name
    return "'" + name.replace("'", "''") + "'"


def x(s: Any) -> str:
    """XML-escape text content."""
    return escape(str(s))


def xa(s: Any) -> str:
    """XML-escape an attribute value (double-quoted)."""
    return escape(str(s), {'"': "&quot;"})


def preserve(s: str) -> str:
    if s != s.strip() or "\n" in s or "  " in s:
        return ' xml:space="preserve"'
    return ""


# ---------------------------------------------------------------- values

class XlError(str):
    """An Excel error value such as #N/A or #DIV/0!."""


@dataclass(frozen=True)
class Rich:
    """Rich text: a tuple of (text, font) runs; font is a dict like {"b": True, "color": "FFC00000"}.

    Fonts are frozen to sorted tuples so equal rich strings share one shared-string entry."""
    runs: tuple

    def __post_init__(self) -> None:
        frozen = tuple((t, tuple(sorted(f.items())) if isinstance(f, dict) else f) for t, f in self.runs)
        object.__setattr__(self, "runs", frozen)

    @property
    def plain(self) -> str:
        return "".join(t for t, _ in self.runs)


@dataclass
class Cell:
    value: Any = None            # cached / literal value: str, int, float, bool, XlError, Rich, None
    formula: str | None = None   # without leading '='
    style: int = 0
    inline: bool = False         # write a string as an inline string instead of a shared string
    shared_si: int | None = None  # shared formula group index
    shared_ref: str | None = None  # set on the master cell of a shared group
    array_ref: str | None = None   # array (CSE) formula range on the anchor


# ---------------------------------------------------------------- styles

class Styles:
    BUILTIN_FMTS = {"General": 0, "0": 1, "0.00": 2, "#,##0": 3, "#,##0.00": 4, "0%": 9,
                    "0.00%": 10, "@": 49}

    def __init__(self) -> None:
        self.custom_fmts: list[str] = []
        self.fonts: list[tuple] = [(False, False, None, "Calibri", 11)]
        self.fills: list[str | None] = [None, "gray125"]
        self.borders: list[bool] = [False]
        self.xfs: list[tuple] = [(0, 0, 0, 0, None, False)]
        self.dxfs: list[str] = []

    def _fmt_id(self, fmt: str) -> int:
        if fmt in self.BUILTIN_FMTS:
            return self.BUILTIN_FMTS[fmt]
        if fmt not in self.custom_fmts:
            self.custom_fmts.append(fmt)
        return 164 + self.custom_fmts.index(fmt)

    def get(self, fmt: str = "General", bold: bool = False, italic: bool = False,
            color: str | None = None, fill: str | None = None, border: bool = False,
            align: str | None = None, wrap: bool = False, font: str = "Calibri") -> int:
        f = (bold, italic, color, font, 11)
        if f not in self.fonts:
            self.fonts.append(f)
        fill_key = fill
        if fill_key not in self.fills:
            self.fills.append(fill_key)
        if border not in self.borders:
            self.borders.append(border)
        xf = (self._fmt_id(fmt), self.fonts.index(f), self.fills.index(fill_key),
              self.borders.index(border), align, wrap)
        if xf not in self.xfs:
            self.xfs.append(xf)
        return self.xfs.index(xf)

    def dxf(self, font_color: str | None = None, fill: str | None = None, bold: bool = False) -> int:
        parts = []
        if font_color or bold:
            parts.append("<font>" + ("<b/>" if bold else "") +
                         (f'<color rgb="{font_color}"/>' if font_color else "") + "</font>")
        if fill:
            parts.append(f'<fill><patternFill><bgColor rgb="{fill}"/></patternFill></fill>')
        d = "<dxf>" + "".join(parts) + "</dxf>"
        if d not in self.dxfs:
            self.dxfs.append(d)
        return self.dxfs.index(d)

    def xml(self) -> str:
        o = [XML_DECL, f'<styleSheet xmlns="{NS_MAIN}">']
        if self.custom_fmts:
            o.append(f'<numFmts count="{len(self.custom_fmts)}">')
            for i, f in enumerate(self.custom_fmts):
                o.append(f'<numFmt numFmtId="{164 + i}" formatCode="{xa(f)}"/>')
            o.append("</numFmts>")
        o.append(f'<fonts count="{len(self.fonts)}">')
        for bold, italic, color, name, size in self.fonts:
            o.append("<font>" + ("<b/>" if bold else "") + ("<i/>" if italic else "") +
                     f'<sz val="{size}"/>' + (f'<color rgb="{color}"/>' if color else '<color theme="1"/>') +
                     f'<name val="{xa(name)}"/><family val="2"/></font>')
        o.append("</fonts>")
        o.append(f'<fills count="{len(self.fills)}">')
        for fl in self.fills:
            if fl is None:
                o.append('<fill><patternFill patternType="none"/></fill>')
            elif fl == "gray125":
                o.append('<fill><patternFill patternType="gray125"/></fill>')
            else:
                o.append(f'<fill><patternFill patternType="solid"><fgColor rgb="{fl}"/>'
                         '<bgColor indexed="64"/></patternFill></fill>')
        o.append("</fills>")
        o.append(f'<borders count="{len(self.borders)}">')
        for b in self.borders:
            if b:
                side = '<{0} style="thin"><color auto="1"/></{0}>'
                o.append("<border>" + "".join(side.format(s) for s in ("left", "right", "top", "bottom")) +
                         "<diagonal/></border>")
            else:
                o.append("<border><left/><right/><top/><bottom/><diagonal/></border>")
        o.append("</borders>")
        o.append('<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>')
        o.append(f'<cellXfs count="{len(self.xfs)}">')
        for fmt, fo, fi, bo, align, wrap in self.xfs:
            attrs = f'numFmtId="{fmt}" fontId="{fo}" fillId="{fi}" borderId="{bo}" xfId="0"'
            if fmt:
                attrs += ' applyNumberFormat="1"'
            if fo:
                attrs += ' applyFont="1"'
            if fi:
                attrs += ' applyFill="1"'
            if bo:
                attrs += ' applyBorder="1"'
            if align or wrap:
                al = "<alignment" + (f' horizontal="{align}"' if align else "") + \
                     (' wrapText="1"' if wrap else "") + "/>"
                o.append(f'<xf {attrs} applyAlignment="1">{al}</xf>')
            else:
                o.append(f"<xf {attrs}/>")
        o.append("</cellXfs>")
        o.append('<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>')
        o.append(f'<dxfs count="{len(self.dxfs)}">' + "".join(self.dxfs) + "</dxfs>")
        o.append('<tableStyles count="0" defaultTableStyle="TableStyleMedium2" defaultPivotStyle="PivotStyleLight16"/>')
        o.append("</styleSheet>")
        return "".join(o)


# ---------------------------------------------------------------- sheet parts

@dataclass
class TableColumn:
    name: str
    formula: str | None = None        # calculatedColumnFormula (no '=')
    totals_function: str | None = None  # e.g. "sum"
    totals_label: str | None = None


@dataclass
class Table:
    name: str
    ref: str
    columns: list[TableColumn]
    style: str = "TableStyleMedium2"
    totals_row: bool = False
    id: int = 0


@dataclass
class Drawing:
    images: list[dict] = field(default_factory=list)   # {"png": bytes, "from": (col,row), "to": (col,row), "name"}
    charts: list[dict] = field(default_factory=list)   # {"xml": str, "from":..., "to":..., "name"}


class Sheet:
    def __init__(self, wb: "Workbook", name: str, rtl: bool = False, state: str = "visible") -> None:
        self.wb = wb
        self.name = name
        self.rtl = rtl
        self.state = state
        self.cells: dict[tuple[int, int], Cell] = {}
        self.col_widths: dict[int, float] = {}
        self.merges: list[str] = []
        self.tables: list[Table] = []
        self.validations: list[dict] = []
        self.cond_formats: list[str] = []      # raw <conditionalFormatting> xml
        self.ext_cond_formats: list[str] = []  # raw <x14:conditionalFormatting> xml
        self.comments: list[tuple[str, str, str]] = []  # (ref, author, text)
        self.drawing: Drawing | None = None
        self.pivots: list[dict] = []
        self.freeze: str | None = None
        self.code_name: str | None = None
        self.tab_color: str | None = None
        self.protection: bool = False
        self.extra_rels: list[tuple[str, str, str | None]] = []

    # cell setters -------------------------------------------------
    def set(self, a1: str, value: Any = None, formula: str | None = None, style: int = 0, **kw) -> Cell:
        r, c = parse_ref(a1)
        cell = Cell(value=value, formula=formula, style=style, **kw)
        self.cells[(r, c)] = cell
        return cell

    def set_rc(self, r: int, c: int, value: Any = None, formula: str | None = None, style: int = 0, **kw) -> Cell:
        cell = Cell(value=value, formula=formula, style=style, **kw)
        self.cells[(r, c)] = cell
        return cell

    def get(self, a1: str) -> Cell | None:
        return self.cells.get(parse_ref(a1))

    def shared_column(self, col: int, first_row: int, last_row: int, formulas: list[str],
                      values: list[Any], style: int = 0) -> None:
        """Write a run of one relative formula as a shared-formula group.

        `formulas[i]` is the formula as it reads in row first_row+i (used only for the master),
        `values[i]` the cached value."""
        si = self.wb.next_shared_si()
        rng = f"{ref(first_row, col)}:{ref(last_row, col)}"
        for i, r in enumerate(range(first_row, last_row + 1)):
            if i == 0:
                self.set_rc(r, col, values[i], formulas[0], style, shared_si=si, shared_ref=rng)
            else:
                self.set_rc(r, col, values[i], formulas[i], style, shared_si=si)

    def add_table(self, table: Table) -> Table:
        table.id = self.wb.next_table_id()
        self.tables.append(table)
        return table

    def add_validation(self, sqref: str, kind: str, formula1: str, formula2: str | None = None,
                       operator: str | None = None, allow_blank: bool = True,
                       error: str | None = None, prompt: str | None = None) -> None:
        self.validations.append(dict(sqref=sqref, type=kind, formula1=formula1, formula2=formula2,
                                     operator=operator, allow_blank=allow_blank, error=error, prompt=prompt))

    # serialisation -------------------------------------------------
    def used_range(self) -> str:
        if not self.cells:
            return "A1"
        rows = [r for r, _ in self.cells]
        cols = [c for _, c in self.cells]
        a, b = ref(min(rows), min(cols)), ref(max(rows), max(cols))
        return a if a == b else f"{a}:{b}"

    def _cell_xml(self, r: int, c: int, cell: Cell) -> str:
        a1 = ref(r, c)
        s = f' s="{cell.style}"' if cell.style else ""
        v = cell.value
        fx = ""
        if cell.formula is not None:
            if cell.shared_si is not None:
                if cell.shared_ref:
                    fx = f'<f t="shared" ref="{cell.shared_ref}" si="{cell.shared_si}">{x(cell.formula)}</f>'
                else:
                    fx = f'<f t="shared" si="{cell.shared_si}"/>'
            elif cell.array_ref:
                fx = f'<f t="array" ref="{cell.array_ref}">{x(cell.formula)}</f>'
            else:
                fx = f"<f>{x(cell.formula)}</f>"
            if v is None:
                return f'<c r="{a1}"{s}>{fx}</c>'
            if isinstance(v, XlError):
                return f'<c r="{a1}"{s} t="e">{fx}<v>{x(v)}</v></c>'
            if isinstance(v, bool):
                return f'<c r="{a1}"{s} t="b">{fx}<v>{int(v)}</v></c>'
            if isinstance(v, str):
                return f'<c r="{a1}"{s} t="str">{fx}<v{preserve(v)}>{x(v)}</v></c>'
            return f'<c r="{a1}"{s}>{fx}<v>{num(v)}</v></c>'
        if v is None:
            return f'<c r="{a1}"{s}/>'
        if isinstance(v, XlError):
            return f'<c r="{a1}"{s} t="e"><v>{x(v)}</v></c>'
        if isinstance(v, bool):
            return f'<c r="{a1}"{s} t="b"><v>{int(v)}</v></c>'
        if isinstance(v, Rich):
            if cell.inline:
                return f'<c r="{a1}"{s} t="inlineStr"><is>{rich_runs(v)}</is></c>'
            return f'<c r="{a1}"{s} t="s"><v>{self.wb.sst_index(v)}</v></c>'
        if isinstance(v, str):
            if cell.inline:
                return f'<c r="{a1}"{s} t="inlineStr"><is><t{preserve(v)}>{x(v)}</t></is></c>'
            return f'<c r="{a1}"{s} t="s"><v>{self.wb.sst_index(v)}</v></c>'
        return f'<c r="{a1}"{s}><v>{num(v)}</v></c>'

    def xml(self, rels: "Rels") -> str:
        o = [XML_DECL,
             f'<worksheet xmlns="{NS_MAIN}" xmlns:r="{NS_R}" xmlns:mc="{NS_MC}" '
             f'xmlns:x14ac="{NS_X14AC}" mc:Ignorable="x14ac">']
        pr = ""
        if self.code_name:
            pr += f' codeName="{xa(self.code_name)}"'
        if self.tab_color:
            o.append(f'<sheetPr{pr}><tabColor rgb="{self.tab_color}"/></sheetPr>')
        elif pr:
            o.append(f"<sheetPr{pr}/>")
        o.append(f'<dimension ref="{self.used_range()}"/>')
        sv = ' rightToLeft="1"' if self.rtl else ""
        tab_sel = ' tabSelected="1"' if self.wb.sheets[0] is self else ""
        if self.freeze:
            fr, fc = parse_ref(self.freeze)
            pane_attrs = ""
            if fc > 1:
                pane_attrs += f' xSplit="{fc - 1}"'
            if fr > 1:
                pane_attrs += f' ySplit="{fr - 1}"'
            o.append(f'<sheetViews><sheetView{sv}{tab_sel} workbookViewId="0">'
                     f'<pane{pane_attrs} topLeftCell="{self.freeze}" activePane="bottomLeft" state="frozen"/>'
                     f'<selection pane="bottomLeft" activeCell="{self.freeze}" sqref="{self.freeze}"/>'
                     "</sheetView></sheetViews>")
        else:
            o.append(f'<sheetViews><sheetView{sv}{tab_sel} workbookViewId="0"/></sheetViews>')
        o.append('<sheetFormatPr defaultRowHeight="15" x14ac:dyDescent="0.25"/>')
        if self.col_widths:
            o.append("<cols>")
            for c in sorted(self.col_widths):
                o.append(f'<col min="{c}" max="{c}" width="{self.col_widths[c]}" customWidth="1"/>')
            o.append("</cols>")
        o.append("<sheetData>")
        rows: dict[int, list[int]] = {}
        for (r, c) in self.cells:
            rows.setdefault(r, []).append(c)
        for r in sorted(rows):
            cols = sorted(rows[r])
            o.append(f'<row r="{r}" spans="{cols[0]}:{cols[-1]}" x14ac:dyDescent="0.25">')
            for c in cols:
                o.append(self._cell_xml(r, c, self.cells[(r, c)]))
            o.append("</row>")
        o.append("</sheetData>")
        if self.protection:
            o.append('<sheetProtection sheet="1" objects="1" scenarios="1"/>')
        if self.merges:
            o.append(f'<mergeCells count="{len(self.merges)}">' +
                     "".join(f'<mergeCell ref="{m}"/>' for m in self.merges) + "</mergeCells>")
        o.extend(self.cond_formats)
        if self.validations:
            o.append(f'<dataValidations count="{len(self.validations)}">')
            for dv in self.validations:
                a = f'type="{dv["type"]}"'
                if dv["operator"]:
                    a += f' operator="{dv["operator"]}"'
                if dv["allow_blank"]:
                    a += ' allowBlank="1"'
                a += ' showInputMessage="1" showErrorMessage="1"'
                if dv["error"]:
                    a += f' errorTitle="Invalid" error="{xa(dv["error"])}"'
                if dv["prompt"]:
                    a += f' prompt="{xa(dv["prompt"])}"'
                a += f' sqref="{dv["sqref"]}"'
                inner = f'<formula1>{x(dv["formula1"])}</formula1>'
                if dv["formula2"] is not None:
                    inner += f'<formula2>{x(dv["formula2"])}</formula2>'
                o.append(f"<dataValidation {a}>{inner}</dataValidation>")
            o.append("</dataValidations>")
        o.append('<pageMargins left="0.7" right="0.7" top="0.75" bottom="0.75" header="0.3" footer="0.3"/>')
        if self.drawing is not None:
            o.append(f'<drawing r:id="{rels.find("drawing")}"/>')
        if self.comments:
            o.append(f'<legacyDrawing r:id="{rels.find("vmlDrawing")}"/>')
        if self.tables:
            o.append(f'<tableParts count="{len(self.tables)}">' +
                     "".join(f'<tablePart r:id="{rels.find("table", t.id)}"/>' for t in self.tables) +
                     "</tableParts>")
        if self.ext_cond_formats:
            o.append(f'<extLst><ext uri="{{78C0D931-6437-407d-A8EE-F0AAD7539E65}}" xmlns:x14="{NS_X14}">'
                     f'<x14:conditionalFormattings>{"".join(self.ext_cond_formats)}</x14:conditionalFormattings>'
                     "</ext></extLst>")
        o.append("</worksheet>")
        return "".join(o)


def num(v: Any) -> str:
    if isinstance(v, bool):
        return str(int(v))
    if isinstance(v, int):
        return str(v)
    f = float(v)
    if f == int(f) and abs(f) < 1e15:
        return str(int(f))
    return repr(f)


def rich_runs(r: Rich) -> str:
    out = []
    for text, font in r.runs:
        font = dict(font) if font else None
        if font:
            rpr = ""
            if font.get("b"):
                rpr += "<b/>"
            if font.get("i"):
                rpr += "<i/>"
            rpr += f'<sz val="{font.get("sz", 11)}"/>'
            if font.get("color"):
                rpr += f'<color rgb="{font["color"]}"/>'
            rpr += f'<rFont val="{xa(font.get("name", "Calibri"))}"/><family val="2"/>'
            out.append(f"<r><rPr>{rpr}</rPr><t{preserve(text)}>{x(text)}</t></r>")
        else:
            out.append(f"<r><t{preserve(text)}>{x(text)}</t></r>")
    return "".join(out)


# ---------------------------------------------------------------- relationships

class Rels:
    def __init__(self) -> None:
        self.items: list[tuple[str, str, str, str | None, Any]] = []  # (id, type, target, mode, key)

    def add(self, typ: str, target: str, mode: str | None = None, key: Any = None) -> str:
        rid = f"rId{len(self.items) + 1}"
        self.items.append((rid, typ, target, mode, key))
        return rid

    def find(self, short_type: str, key: Any = None) -> str:
        for rid, typ, _t, _m, k in self.items:
            if typ.endswith("/" + short_type) and (key is None or k == key):
                return rid
        raise KeyError(short_type)

    def xml(self) -> str:
        o = [XML_DECL, f'<Relationships xmlns="{NS_PKG_REL}">']
        for rid, typ, target, mode, _k in self.items:
            m = f' TargetMode="{mode}"' if mode else ""
            o.append(f'<Relationship Id="{rid}" Type="{typ}" Target="{xa(target)}"{m}/>')
        o.append("</Relationships>")
        return "".join(o)


# ---------------------------------------------------------------- workbook

@dataclass
class ExternalLink:
    target: str
    sheets: list[str]
    cells: dict[str, dict[str, Any]]   # sheet name -> {a1: cached value}


class Workbook:
    def __init__(self, macro: bool = False) -> None:
        self.sheets: list[Sheet] = []
        self.styles = Styles()
        self.defined_names: list[tuple[str, str, int | None, bool]] = []  # name, formula, local sheet idx, hidden
        self.external_links: list[ExternalLink] = []
        self.macro = macro
        self.vba_bin: bytes | None = None
        self.code_name: str | None = None
        self._sst: list[Any] = []
        self._sst_map: dict[Any, int] = {}
        self._sst_count = 0
        self._shared_si = 0
        self._table_id = 0
        self.pivot_caches: list[dict] = []
        self.full_calc_on_load = False
        self.title = "Synthetic fixture"
        self.extra_parts: dict[str, bytes] = {}

    def add_sheet(self, name: str, rtl: bool = False, state: str = "visible") -> Sheet:
        if len(name) > 31:
            raise ValueError(f"sheet name too long: {name}")
        s = Sheet(self, name, rtl, state)
        self.sheets.append(s)
        return s

    def sheet(self, name: str) -> Sheet:
        for s in self.sheets:
            if s.name == name:
                return s
        raise KeyError(name)

    def define_name(self, name: str, formula: str, local_sheet: int | None = None, hidden: bool = False) -> None:
        self.defined_names.append((name, formula, local_sheet, hidden))

    def add_external_link(self, target: str, sheets: list[str], cells: dict[str, dict[str, Any]]) -> int:
        self.external_links.append(ExternalLink(target, sheets, cells))
        return len(self.external_links)

    def next_shared_si(self) -> int:
        si = self._shared_si
        self._shared_si += 1
        return si

    def next_table_id(self) -> int:
        self._table_id += 1
        return self._table_id

    def sst_index(self, v: Any) -> int:
        self._sst_count += 1
        if v not in self._sst_map:
            self._sst_map[v] = len(self._sst)
            self._sst.append(v)
        return self._sst_map[v]

    # ---------------------------------------------------------- package
    def _sst_xml(self) -> str:
        o = [XML_DECL, f'<sst xmlns="{NS_MAIN}" count="{self._sst_count}" uniqueCount="{len(self._sst)}">']
        for v in self._sst:
            if isinstance(v, Rich):
                o.append(f"<si>{rich_runs(v)}</si>")
            else:
                o.append(f"<si><t{preserve(v)}>{x(v)}</t></si>")
        o.append("</sst>")
        return "".join(o)

    def _workbook_xml(self, rels: Rels) -> str:
        o = [XML_DECL, f'<workbook xmlns="{NS_MAIN}" xmlns:r="{NS_R}">',
             '<fileVersion appName="xl" lastEdited="7" lowestEdited="7" rupBuild="27328"/>']
        cn = f' codeName="{xa(self.code_name)}"' if self.code_name else ""
        o.append(f'<workbookPr{cn} defaultThemeVersion="166925"/>')
        o.append('<bookViews><workbookView xWindow="0" yWindow="0" windowWidth="28800" windowHeight="12300"/></bookViews>')
        o.append("<sheets>")
        for i, s in enumerate(self.sheets):
            st = f' state="{s.state}"' if s.state != "visible" else ""
            o.append(f'<sheet name="{xa(s.name)}" sheetId="{i + 1}"{st} r:id="{rels.find("worksheet", i)}"/>')
        o.append("</sheets>")
        if self.external_links:
            o.append("<externalReferences>" + "".join(
                f'<externalReference r:id="{rels.find("externalLink", i)}"/>'
                for i in range(len(self.external_links))) + "</externalReferences>")
        if self.defined_names:
            o.append("<definedNames>")
            for name, formula, local, hidden in sorted(self.defined_names, key=lambda d: (d[0].upper(), d[2] or -1)):
                a = f'name="{xa(name)}"'
                if local is not None:
                    a += f' localSheetId="{local}"'
                if hidden:
                    a += ' hidden="1"'
                o.append(f"<definedName {a}>{x(formula)}</definedName>")
            o.append("</definedNames>")
        calc = ' fullCalcOnLoad="1"' if self.full_calc_on_load else ""
        o.append(f'<calcPr calcId="191029"{calc}/>')
        if self.pivot_caches:
            o.append("<pivotCaches>" + "".join(
                f'<pivotCache cacheId="{pc["cache_id"]}" r:id="{rels.find("pivotCacheDefinition", i)}"/>'
                for i, pc in enumerate(self.pivot_caches)) + "</pivotCaches>")
        o.append("</workbook>")
        return "".join(o)

    def _table_xml(self, t: Table) -> str:
        o = [XML_DECL,
             f'<table xmlns="{NS_MAIN}" id="{t.id}" name="{xa(t.name)}" displayName="{xa(t.name)}" ref="{t.ref}"']
        if t.totals_row:
            o.append(' totalsRowCount="1"')
        o.append(">")
        a, b = t.ref.split(":")
        if t.totals_row:
            br, bc = parse_ref(b)
            af = f"{a}:{ref(br - 1, bc)}"
        else:
            af = t.ref
        o.append(f'<autoFilter ref="{af}"/>')
        o.append(f'<tableColumns count="{len(t.columns)}">')
        for i, c in enumerate(t.columns):
            attrs = f'id="{i + 1}" name="{xa(escape_table_col(c.name))}"'
            if c.totals_function:
                attrs += f' totalsRowFunction="{c.totals_function}"'
            if c.totals_label:
                attrs += f' totalsRowLabel="{xa(c.totals_label)}"'
            if c.formula:
                o.append(f"<tableColumn {attrs}><calculatedColumnFormula>{x(c.formula)}"
                         "</calculatedColumnFormula></tableColumn>")
            else:
                o.append(f"<tableColumn {attrs}/>")
        o.append("</tableColumns>")
        o.append(f'<tableStyleInfo name="{t.style}" showFirstColumn="0" showLastColumn="0" '
                 'showRowStripes="1" showColumnStripes="0"/>')
        o.append("</table>")
        return "".join(o)

    def _external_xml(self, link: ExternalLink, rels: Rels) -> str:
        o = [XML_DECL, f'<externalLink xmlns="{NS_MAIN}" xmlns:r="{NS_R}">',
             f'<externalBook r:id="{rels.find("externalLinkPath")}"><sheetNames>']
        for s in link.sheets:
            o.append(f'<sheetName val="{xa(s)}"/>')
        o.append("</sheetNames><sheetDataSet>")
        for i, s in enumerate(link.sheets):
            cells = link.cells.get(s, {})
            if not cells:
                o.append(f'<sheetData sheetId="{i}"/>')
                continue
            o.append(f'<sheetData sheetId="{i}">')
            by_row: dict[int, list[tuple[int, Any]]] = {}
            for a1, v in cells.items():
                r, c = parse_ref(a1)
                by_row.setdefault(r, []).append((c, v))
            for r in sorted(by_row):
                o.append(f'<row r="{r}">')
                for c, v in sorted(by_row[r], key=lambda t: t[0]):
                    a1 = ref(r, c)
                    if v is None:
                        continue
                    if isinstance(v, XlError):
                        o.append(f'<cell r="{a1}" t="e"><v>{x(v)}</v></cell>')
                    elif isinstance(v, bool):
                        o.append(f'<cell r="{a1}" t="b"><v>{int(v)}</v></cell>')
                    elif isinstance(v, str):
                        o.append(f'<cell r="{a1}" t="str"><v>{x(v)}</v></cell>')
                    else:
                        o.append(f'<cell r="{a1}"><v>{num(v)}</v></cell>')
                o.append("</row>")
            o.append("</sheetData>")
        o.append("</sheetDataSet></externalBook></externalLink>")
        return "".join(o)

    def save(self, path: str) -> None:
        parts: dict[str, bytes] = {}
        overrides: list[tuple[str, str]] = []
        defaults = {"rels": "application/vnd.openxmlformats-package.relationships+xml",
                    "xml": "application/xml"}
        CT = "application/vnd.openxmlformats-officedocument."
        wb_rels = Rels()
        # sheets
        for i, s in enumerate(self.sheets):
            wb_rels.add(f"{REL}/worksheet", f"worksheets/sheet{i + 1}.xml", key=i)
        sheet_xml: dict[int, str] = {}
        drawing_n = 0
        comment_n = 0
        chart_n = 0
        image_n = 0
        pivot_n = 0
        for i, s in enumerate(self.sheets):
            srels = Rels()
            for t in s.tables:
                srels.add(f"{REL}/table", f"../tables/table{t.id}.xml", key=t.id)
                parts[f"xl/tables/table{t.id}.xml"] = self._table_xml(t).encode()
                overrides.append((f"/xl/tables/table{t.id}.xml", CT + "spreadsheetml.table+xml"))
            for pv in s.pivots:
                pivot_n += 1
                srels.add(f"{REL}/pivotTable", f"../pivotTables/pivotTable{pivot_n}.xml")
                parts[f"xl/pivotTables/pivotTable{pivot_n}.xml"] = pv["table_xml"].encode()
                pr = Rels()
                pr.add(f"{REL}/pivotCacheDefinition", f"../pivotCache/pivotCacheDefinition{pv['cache_index'] + 1}.xml")
                parts[f"xl/pivotTables/_rels/pivotTable{pivot_n}.xml.rels"] = pr.xml().encode()
                overrides.append((f"/xl/pivotTables/pivotTable{pivot_n}.xml", CT + "spreadsheetml.pivotTable+xml"))
            if s.drawing is not None:
                drawing_n += 1
                srels.add(f"{REL}/drawing", f"../drawings/drawing{drawing_n}.xml")
                drels = Rels()
                anchors = []
                obj_id = 1
                for img in s.drawing.images:
                    image_n += 1
                    parts[f"xl/media/image{image_n}.png"] = img["png"]
                    defaults["png"] = "image/png"
                    rid = drels.add(f"{REL}/image", f"../media/image{image_n}.png")
                    obj_id += 1
                    anchors.append(_pic_anchor(img, rid, obj_id))
                for ch in s.drawing.charts:
                    chart_n += 1
                    parts[f"xl/charts/chart{chart_n}.xml"] = ch["xml"].encode()
                    overrides.append((f"/xl/charts/chart{chart_n}.xml", CT + "drawingml.chart+xml"))
                    rid = drels.add(f"{REL}/chart", f"../charts/chart{chart_n}.xml")
                    obj_id += 1
                    anchors.append(_chart_anchor(ch, rid, obj_id))
                parts[f"xl/drawings/drawing{drawing_n}.xml"] = (
                    XML_DECL + '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
                    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">' + "".join(anchors) +
                    "</xdr:wsDr>").encode()
                parts[f"xl/drawings/_rels/drawing{drawing_n}.xml.rels"] = drels.xml().encode()
                overrides.append((f"/xl/drawings/drawing{drawing_n}.xml", CT + "drawing+xml"))
            if s.comments:
                comment_n += 1
                srels.add(f"{REL}/comments", f"../comments{comment_n}.xml")
                srels.add(f"{REL}/vmlDrawing", f"../drawings/vmlDrawing{comment_n}.vml")
                parts[f"xl/comments{comment_n}.xml"] = _comments_xml(s.comments).encode()
                parts[f"xl/drawings/vmlDrawing{comment_n}.vml"] = _comments_vml(s.comments).encode()
                defaults["vml"] = "application/vnd.openxmlformats-officedocument.vmlDrawing"
                overrides.append((f"/xl/comments{comment_n}.xml", CT + "spreadsheetml.comments+xml"))
            for typ, target, mode in s.extra_rels:
                srels.add(typ, target, mode)
            sheet_xml[i] = s.xml(srels)
            if srels.items:
                parts[f"xl/worksheets/_rels/sheet{i + 1}.xml.rels"] = srels.xml().encode()
        for i, link in enumerate(self.external_links):
            n = i + 1
            wb_rels.add(f"{REL}/externalLink", f"externalLinks/externalLink{n}.xml", key=i)
            lrels = Rels()
            lrels.add(f"{REL}/externalLinkPath", link.target, mode="External")
            parts[f"xl/externalLinks/externalLink{n}.xml"] = self._external_xml(link, lrels).encode()
            parts[f"xl/externalLinks/_rels/externalLink{n}.xml.rels"] = lrels.xml().encode()
            overrides.append((f"/xl/externalLinks/externalLink{n}.xml", CT + "spreadsheetml.externalLink+xml"))
        for i, pc in enumerate(self.pivot_caches):
            n = i + 1
            wb_rels.add(f"{REL}/pivotCacheDefinition", f"pivotCache/pivotCacheDefinition{n}.xml", key=i)
            parts[f"xl/pivotCache/pivotCacheDefinition{n}.xml"] = pc["definition_xml"].encode()
            parts[f"xl/pivotCache/pivotCacheRecords{n}.xml"] = pc["records_xml"].encode()
            cr = Rels()
            cr.add(f"{REL}/pivotCacheRecords", f"pivotCacheRecords{n}.xml")
            parts[f"xl/pivotCache/_rels/pivotCacheDefinition{n}.xml.rels"] = cr.xml().encode()
            overrides.append((f"/xl/pivotCache/pivotCacheDefinition{n}.xml", CT + "spreadsheetml.pivotCacheDefinition+xml"))
            overrides.append((f"/xl/pivotCache/pivotCacheRecords{n}.xml", CT + "spreadsheetml.pivotCacheRecords+xml"))
        wb_rels.add(f"{REL}/styles", "styles.xml")
        # sheets first so shared strings are collected in a deterministic order
        for i in range(len(self.sheets)):
            parts[f"xl/worksheets/sheet{i + 1}.xml"] = sheet_xml[i].encode()
            overrides.append((f"/xl/worksheets/sheet{i + 1}.xml", CT + "spreadsheetml.worksheet+xml"))
        if self._sst:
            wb_rels.add(f"{REL}/sharedStrings", "sharedStrings.xml")
            parts["xl/sharedStrings.xml"] = self._sst_xml().encode()
            overrides.append(("/xl/sharedStrings.xml", CT + "spreadsheetml.sharedStrings+xml"))
        if self.vba_bin is not None:
            wb_rels.add("http://schemas.microsoft.com/office/2006/relationships/vbaProject", "vbaProject.bin")
            parts["xl/vbaProject.bin"] = self.vba_bin
            defaults["bin"] = "application/vnd.ms-office.vbaProject"
        parts["xl/workbook.xml"] = self._workbook_xml(wb_rels).encode()
        parts["xl/styles.xml"] = self.styles.xml().encode()
        overrides.append(("/xl/styles.xml", CT + "spreadsheetml.styles+xml"))
        parts["xl/_rels/workbook.xml.rels"] = wb_rels.xml().encode()
        main_ct = ("application/vnd.ms-excel.sheet.macroEnabled.main+xml" if self.macro
                   else CT + "spreadsheetml.sheet.main+xml")
        overrides.append(("/xl/workbook.xml", main_ct))
        parts["docProps/core.xml"] = (
            XML_DECL + '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f"<dc:title>{x(self.title)}</dc:title><dc:creator>Forge Office fixture generator</dc:creator>"
            '<dcterms:created xsi:type="dcterms:W3CDTF">2026-01-01T00:00:00Z</dcterms:created>'
            '<dcterms:modified xsi:type="dcterms:W3CDTF">2026-01-01T00:00:00Z</dcterms:modified>'
            "</cp:coreProperties>").encode()
        parts["docProps/app.xml"] = (
            XML_DECL + '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
            "<Application>Microsoft Excel</Application></Properties>").encode()
        overrides.append(("/docProps/core.xml", "application/vnd.openxmlformats-package.core-properties+xml"))
        overrides.append(("/docProps/app.xml", CT + "extended-properties+xml"))
        parts.update(self.extra_parts)
        root = Rels()
        root.add(f"{REL}/officeDocument", "xl/workbook.xml")
        root.add("http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties", "docProps/core.xml")
        root.add(f"{REL}/extended-properties", "docProps/app.xml")
        ct = [XML_DECL, '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">']
        for ext in sorted(defaults):
            ct.append(f'<Default Extension="{ext}" ContentType="{defaults[ext]}"/>')
        for pn, c in sorted(overrides):
            ct.append(f'<Override PartName="{xa(pn)}" ContentType="{c}"/>')
        ct.append("</Types>")
        ordered = [("[Content_Types].xml", "".join(ct).encode()), ("_rels/.rels", root.xml().encode())]
        for name in sorted(parts, key=_part_order):
            ordered.append((name, parts[name]))
        write_zip(path, ordered)


def _part_order(name: str) -> tuple:
    # workbook first, then sheets in number order, then everything else alphabetically
    m = re.match(r"xl/worksheets/sheet(\d+)\.xml$", name)
    if name == "xl/workbook.xml":
        return (0, 0, name)
    if m:
        return (1, int(m.group(1)), name)
    return (2, 0, name)


def write_zip(path: str, members: list[tuple[str, bytes]]) -> None:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members:
            zi = zipfile.ZipInfo(name, date_time=FIXED_DATE)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.create_system = 0
            zi.external_attr = 0
            z.writestr(zi, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)


def escape_table_col(name: str) -> str:
    return name


# ---------------------------------------------------------------- drawings, comments

def _anchor_from_to(spec: dict) -> str:
    (c1, r1), (c2, r2) = spec["from"], spec["to"]
    return (f"<xdr:from><xdr:col>{c1}</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{r1}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>"
            f"<xdr:to><xdr:col>{c2}</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{r2}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>")


def _pic_anchor(img: dict, rid: str, obj_id: int) -> str:
    return ('<xdr:twoCellAnchor editAs="oneCell">' + _anchor_from_to(img) +
            '<xdr:pic><xdr:nvPicPr>'
            f'<xdr:cNvPr id="{obj_id}" name="{xa(img["name"])}" descr="{xa(img.get("descr", img["name"]))}"/>'
            '<xdr:cNvPicPr><a:picLocks noChangeAspect="1"/></xdr:cNvPicPr></xdr:nvPicPr>'
            f'<xdr:blipFill><a:blip xmlns:r="{NS_R}" r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill>'
            '<xdr:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="1905000" cy="952500"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></xdr:spPr></xdr:pic><xdr:clientData/></xdr:twoCellAnchor>')


def _chart_anchor(ch: dict, rid: str, obj_id: int) -> str:
    return ('<xdr:twoCellAnchor>' + _anchor_from_to(ch) +
            f'<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="{obj_id}" name="{xa(ch["name"])}"/>'
            '<xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr>'
            '<xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
            f'<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" xmlns:r="{NS_R}" r:id="{rid}"/>'
            '</a:graphicData></a:graphic></xdr:graphicFrame><xdr:clientData/></xdr:twoCellAnchor>')


def _comments_xml(comments: list[tuple[str, str, str]]) -> str:
    authors: list[str] = []
    for _r, a, _t in comments:
        if a not in authors:
            authors.append(a)
    o = [XML_DECL, f'<comments xmlns="{NS_MAIN}"><authors>']
    o.extend(f"<author>{x(a)}</author>" for a in authors)
    o.append("</authors><commentList>")
    for r, a, t in comments:
        o.append(f'<comment ref="{r}" authorId="{authors.index(a)}"><text>'
                 f'<r><rPr><b/><sz val="9"/><rFont val="Tahoma"/><family val="2"/></rPr><t xml:space="preserve">{x(a)}:</t></r>'
                 f'<r><rPr><sz val="9"/><rFont val="Tahoma"/><family val="2"/></rPr><t xml:space="preserve">\n{x(t)}</t></r>'
                 "</text></comment>")
    o.append("</commentList></comments>")
    return "".join(o)


def _comments_vml(comments: list[tuple[str, str, str]]) -> str:
    o = ['<xml xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office" '
         'xmlns:x="urn:schemas-microsoft-com:office:excel">'
         '<o:shapelayout v:ext="edit"><o:idmap v:ext="edit" data="1"/></o:shapelayout>'
         '<v:shapetype id="_x0000_t202" coordsize="21600,21600" o:spt="202" path="m,l,21600r21600,l21600,xe">'
         '<v:stroke joinstyle="miter"/><v:path gradientshapeok="t" o:connecttype="rect"/></v:shapetype>']
    for i, (r, _a, _t) in enumerate(comments):
        row, col = parse_ref(r)
        o.append(f'<v:shape id="_x0000_s{1025 + i}" type="#_x0000_t202" '
                 'style="position:absolute;margin-left:59.25pt;margin-top:1.5pt;width:108pt;height:59.25pt;z-index:1;visibility:hidden" '
                 'fillcolor="#ffffe1" o:insetmode="auto"><v:fill color2="#ffffe1"/>'
                 '<v:shadow on="t" color="black" obscured="t"/><v:path o:connecttype="none"/>'
                 '<v:textbox style="mso-direction-alt:auto"><div style="text-align:left"/></v:textbox>'
                 '<x:ClientData ObjectType="Note"><x:MoveWithCells/><x:SizeWithCells/>'
                 f'<x:Anchor>{col}, 15, {row - 1}, 2, {col + 2}, 15, {row + 3}, 16</x:Anchor>'
                 f'<x:AutoFill>False</x:AutoFill><x:Row>{row - 1}</x:Row><x:Column>{col - 1}</x:Column></x:ClientData></v:shape>')
    o.append("</xml>")
    return "".join(o)


def bar_chart_xml(title: str, sheet: str, cat_ref: str, val_ref: str, cats: list[str], vals: list[float]) -> str:
    """A minimal clustered bar chart with cached category and value data."""
    qs = quote_sheet(sheet)
    cat_pts = "".join(f'<c:pt idx="{i}"><c:v>{x(c)}</c:v></c:pt>' for i, c in enumerate(cats))
    val_pts = "".join(f'<c:pt idx="{i}"><c:v>{num(v)}</c:v></c:pt>' for i, v in enumerate(vals))
    return (XML_DECL +
            '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            f'xmlns:r="{NS_R}"><c:roundedCorners val="0"/><c:chart>'
            f'<c:title><c:tx><c:rich><a:bodyPr/><a:p><a:r><a:t>{x(title)}</a:t></a:r></a:p></c:rich></c:tx>'
            '<c:overlay val="0"/></c:title><c:autoTitleDeleted val="0"/><c:plotArea><c:layout/>'
            '<c:barChart><c:barDir val="col"/><c:grouping val="clustered"/><c:varyColors val="0"/>'
            '<c:ser><c:idx val="0"/><c:order val="0"/>'
            f'<c:cat><c:strRef><c:f>{x(qs)}!{cat_ref}</c:f><c:strCache><c:ptCount val="{len(cats)}"/>{cat_pts}</c:strCache></c:strRef></c:cat>'
            f'<c:val><c:numRef><c:f>{x(qs)}!{val_ref}</c:f><c:numCache><c:formatCode>General</c:formatCode>'
            f'<c:ptCount val="{len(vals)}"/>{val_pts}</c:numCache></c:numRef></c:val></c:ser>'
            '<c:gapWidth val="150"/><c:axId val="111111111"/><c:axId val="222222222"/></c:barChart>'
            '<c:catAx><c:axId val="111111111"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/>'
            '<c:axPos val="b"/><c:numFmt formatCode="General" sourceLinked="1"/><c:tickLblPos val="nextTo"/>'
            '<c:crossAx val="222222222"/><c:crosses val="autoZero"/><c:auto val="1"/><c:lblAlgn val="ctr"/>'
            '<c:lblOffset val="100"/><c:noMultiLvlLbl val="0"/></c:catAx>'
            '<c:valAx><c:axId val="222222222"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/>'
            '<c:axPos val="l"/><c:majorGridlines/><c:numFmt formatCode="General" sourceLinked="1"/>'
            '<c:tickLblPos val="nextTo"/><c:crossAx val="111111111"/><c:crosses val="autoZero"/>'
            '<c:crossBetween val="between"/></c:valAx></c:plotArea><c:legend><c:legendPos val="r"/>'
            '<c:overlay val="0"/></c:legend><c:plotVisOnly val="1"/></c:chart></c:chartSpace>')
