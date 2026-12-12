"""W1: formula parser and reference resolver (desk.model.formula).

Synthetic formulas only; they test code, not accuracy on company files.
"""

from __future__ import annotations

import dataclasses
import random
from types import SimpleNamespace

import pytest

from desk.interfaces import FormulaParser, ParsedFormula, Ref, RefKind, TableObject
from desk.model.formula import (
    MAX_DEPTH,
    ExcelFormulaParser,
    FormulaSyntaxError,
    ParsedFormulaDetail,
    context,
    context_from_structure,
    format_formula,
    lookup_signature,
    names_from_defined,
    parse,
    parse_ast,
    to_r1c1,
    translate,
)
from desk.types import DefinedName

# ---------------------------------------------------------------------------
# Workbook context used by the tables below
# ---------------------------------------------------------------------------

SHEETS = [
    "Suppliers",
    "Items",
    "FX",
    "PO",
    "PO_Lines",
    "Summary",
    "فروش",
    "خرید ۱۴۰۳",
    "المبيعات",
    "O'Brien",
    "Data 2024",
    "Jan",
    "Feb",
    "Mar",
    "Sheet1",
]


def _table(name: str, sheet: str, ref: str, cols: tuple[str, ...], h: int = 1, t: int = 0) -> TableObject:
    return TableObject(name, name, sheet, ref, cols, h, t, {}, f"xl/tables/{name}.xml")


TABLES = [
    _table(
        "Lines",
        "PO_Lines",
        "A1:H101",
        ("PO", "Item", "Qty", "Unit Price", "Currency", "Amount", "Rate", "Amount AED"),
        1,
        1,
    ),
    _table("Rates", "FX", "A1:B10", ("Currency", "Rate")),
    _table("جدول_خرید", "خرید ۱۴۰۳", "$B$2:$E$50", ("کد", "مبلغ", "تاریخ", "وضعیت")),
    _table("جدول_المبيعات", "المبيعات", "A1:C20", ("الرمز", "المبلغ", "الحالة"), 1, 1),
    _table("Odd", "Summary", "J1:M20", ("Price [AED]", "Qty#", "O'Neil", "Total, net"), 1, 1),
    _table("NoHeader", "Items", "A1:B5", ("K", "V"), 0, 0),
]

NAMES = {
    "RATE_TABLE": "FX!$A$2:$B$10",
    "TAXRATE": "0.09",
    "SUMMARY!LOCALNAME": "Summary!$B$2",
    "PO_LINES!LOCALNAME": "PO_Lines!$Z$1",
    "LOCALNAME": "Suppliers!$A$1",
    "ONLYGLOBAL": "Suppliers!$B$1",
    "'خرید ۱۴۰۳'!محلی": "'خرید ۱۴۰۳'!$A$1",
    "DYN": "OFFSET(PO_Lines!$A$1,0,0,COUNTA(PO_Lines!$A:$A),1)",
    "PRINTAREA": "PO_Lines!$A$1:$C$5,PO_Lines!$E$1:$F$5",
    "NESTED": "RATE_TABLE",
    "LOOP1": "LOOP2",
    "LOOP2": "LOOP1",
    "DOUBLE": "_xlfn.LAMBDA(_xlpm.x,_xlpm.x*2)",
    "ADDTAX": "_xlfn.LAMBDA(_xlpm.v,_xlpm.v*(1+TAXRATE)+Summary!$C$1)",
    "LEFTCELL": "PO_Lines!XFD1",
    "ABOVE": "PO_Lines!A1048576",
    "EXTNAME": "[1]Rates!$B$2",
    "مالیات": "Summary!$C$3",
    "الضريبة": "Summary!$C$4",
    "BADNAME": "SUM((",
    "INDNAME": 'INDIRECT("Summary!A1")',
    "TOTALCOL": "Lines[Amount]",
    "START": "PO_Lines!$A$2",
    "END": "PO_Lines!$A$50",
    "CONSTTEXT": '"hello"',
    "VOLNAME": "NOW()",
}

LINKS = {1: "Purchases.xlsx", 2: "file:///C:/data/Logistics.xlsx"}

CTX = context(
    "PO_Lines",
    "H5",
    defined_names=NAMES,
    tables=TABLES,
    external_links=LINKS,
    sheet_order=SHEETS,
)


def at(sheet: str, cell: str):
    return dataclasses.replace(CTX, sheet=sheet, cell=cell)


def fmt(r: Ref) -> str:
    base = f"{r.sheet if r.sheet is not None else '?'}!{r.range if r.range is not None else '?'}"
    if r.kind == RefKind.external:
        sheet = "|".join(r.sheets_3d) if r.sheets_3d else (r.sheet if r.sheet is not None else "?")
        s = f"ext[{r.external_index}] {sheet}!{r.range if r.range is not None else '?'}"
        return s + (f" name={r.name}" if r.name else "")
    if r.kind == RefKind.sheet_3d:
        return f"3d {'|'.join(r.sheets_3d)}!{r.range}"
    if r.kind == RefKind.defined_name:
        return f"name={r.name} {base}" + (f" ext[{r.external_index}]" if r.external_index else "")
    if r.kind == RefKind.structured:
        return f"struct={r.name} {base}"
    return f"{r.kind.value} {base}"


def refs(formula: str, ctx=CTX) -> list[str]:
    p = parse(formula, ctx)
    assert p.error is None, p.error
    return [fmt(r) for r in p.refs]


# ---------------------------------------------------------------------------
# The table: formula -> resolved references (and optional flags)
# ---------------------------------------------------------------------------

L = "PO_Lines"
CASES: list[tuple] = [
    # A1 cells, ranges, whole rows and columns, absolute and mixed
    ("=A1", ["cell PO_Lines!A1"]),
    ("=$A$1", ["cell PO_Lines!A1"]),
    ("=A$1+$B2", ["cell PO_Lines!A1", "cell PO_Lines!B2"]),
    ("=a1*b2", ["cell PO_Lines!A1", "cell PO_Lines!B2"]),
    ("=SUM(A1:B10)", ["range PO_Lines!A1:B10"]),
    ("=SUM($A$1:$B$10)", ["range PO_Lines!A1:B10"]),
    ("=SUM($A1:B$10)", ["range PO_Lines!A1:B10"]),
    ("=SUM(B10:A1)", ["range PO_Lines!A1:B10"]),
    ("=SUM(A:A)", ["whole_column PO_Lines!A:A"]),
    ("=SUM($A:$C)", ["whole_column PO_Lines!A:C"]),
    ("=SUM(C:A)", ["whole_column PO_Lines!A:C"]),
    ("=SUM(1:1)", ["whole_row PO_Lines!1:1"]),
    ("=SUM($2:$5)", ["whole_row PO_Lines!2:5"]),
    ("=XFD1048576", ["cell PO_Lines!XFD1048576"]),
    ("=A1:A1", ["cell PO_Lines!A1"]),
    ("=SUM(A1:XFD1048576)", ["range PO_Lines!A1:XFD1048576"]),
    ("=ABC1+XFE1", ["cell PO_Lines!ABC1", "name=XFE1 ?!?"]),
    ("=LOG10(A1)", ["cell PO_Lines!A1"], {"functions": ("LOG10",)}),
    ("=R1C1", ["name=R1C1 ?!?"]),
    # cross-sheet, quoted, Persian and Arabic sheet names, escaped apostrophes
    ("=FX!B2", ["cell FX!B2"]),
    ("=fx!B2", ["cell FX!B2"]),
    ("='Data 2024'!C3", ["cell Data 2024!C3"]),
    ("='O''Brien'!A1", ["cell O'Brien!A1"]),
    ("='O''Brien'!A1&\"it's\"", ["cell O'Brien!A1"]),
    ("='فروش'!A1:B5", ["range فروش!A1:B5"]),
    ("=فروش!A1", ["cell فروش!A1"]),
    ("='خرید ۱۴۰۳'!$C$2*2", ["cell خرید ۱۴۰۳!C2"]),
    ("='المبيعات'!B2+'المبيعات'!B3", ["cell المبيعات!B2", "cell المبيعات!B3"]),
    ("=SUM(المبيعات!B:B)", ["whole_column المبيعات!B:B"]),
    ("=Summary!A1:Summary!B5", ["range Summary!A1:B5"]),
    ("=SUM(FX!A1:FX!B5)", ["range FX!A1:B5"]),
    ("=Nope!A1", ["cell Nope!A1"]),
    # 3-D references
    ("=SUM(Jan:Mar!B2)", ["3d Jan|Feb|Mar!B2"]),
    ("=SUM('Jan:Mar'!B2:C3)", ["3d Jan|Feb|Mar!B2:C3"]),
    ("=SUM(Mar:Jan!B2)", ["3d Jan|Feb|Mar!B2"]),
    ("=SUM('Suppliers:PO'!A1)", ["3d Suppliers|Items|FX|PO!A1"]),
    ("=SUM('Data 2024:Jan'!A1)", ["3d Data 2024|Jan!A1"]),
    ("=SUM('فروش:المبيعات'!A1)", ["3d فروش|خرید ۱۴۰۳|المبيعات!A1"]),
    # external workbooks
    ("=[1]Sheet1!$B$2", ["ext[1] Sheet1!B2"]),
    ("='[1]Data 2024'!A1:A10", ["ext[1] Data 2024!A1:A10"]),
    ("=[2]Shipments!C:C", ["ext[2] Shipments!C:C"]),
    ("='C:\\data\\[Logistics.xlsx]Ship'!A1", ["ext[2] Ship!A1"]),
    ("='[Purchases.xlsx]PO'!A1", ["ext[1] PO!A1"]),
    ("='[1]فروش'!B2", ["ext[1] فروش!B2"]),
    ("=[1]!RateName", ["ext[1] ?!? name=RateName"]),
    ("=[3]Sheet1!A1", ["ext[3] Sheet1!A1"]),
    ("=SUM([1]Jan:Mar!A1)", ["ext[1] Jan|Mar!A1"]),
    ("=SUM([1]PO!A:A)-Summary!B2", ["ext[1] PO!A:A", "cell Summary!B2"]),
    ("=[1]PO!A1:[1]PO!B3", ["ext[1] PO!A1:B3"]),
    ("=[0]!TAXRATE", []),
    # defined names: scope precedence, nesting, relative names, LAMBDA names
    ("=RATE_TABLE", ["name=RATE_TABLE FX!A2:B10"]),
    ("=VLOOKUP(E5,RATE_TABLE,2,FALSE)", ["cell PO_Lines!E5", "name=RATE_TABLE FX!A2:B10"]),
    ("=F5*TAXRATE", ["cell PO_Lines!F5"]),
    ("=LOCALNAME", ["name=LOCALNAME PO_Lines!Z1"]),
    ("=localname", ["name=localname PO_Lines!Z1"]),
    ("=Summary!LOCALNAME", ["name=LOCALNAME Summary!B2"]),
    ("=Suppliers!LOCALNAME", ["name=LOCALNAME Suppliers!A1"]),
    ("=LOCALNAME", ["name=LOCALNAME Summary!B2"], {"at": ("Summary", "A1")}),
    ("=LOCALNAME", ["name=LOCALNAME Suppliers!A1"], {"at": ("FX", "A1")}),
    ("=SUM(Summary!LOCALNAME,LOCALNAME)", ["name=LOCALNAME Summary!B2", "name=LOCALNAME PO_Lines!Z1"]),
    ("=ONLYGLOBAL", ["name=ONLYGLOBAL Suppliers!B1"]),
    ("=محلی", ["name=محلی خرید ۱۴۰۳!A1"], {"at": ("خرید ۱۴۰۳", "A1")}),
    ("=محلی", ["name=محلی ?!?"]),
    ("=SUM(DYN)", ["name=DYN PO_Lines!A1", "name=DYN PO_Lines!A:A"], {"dynamic": True, "volatile": True}),
    ("=SUM(PRINTAREA)", ["name=PRINTAREA PO_Lines!A1:C5", "name=PRINTAREA PO_Lines!E1:F5"]),
    ("=NESTED", ["name=NESTED FX!A2:B10"]),
    ("=LOOP1", ["name=LOOP1 ?!?"]),
    ("=DOUBLE(A1)", ["cell PO_Lines!A1"], {"dynamic": False, "functions": ("DOUBLE", "LAMBDA")}),
    ("=ADDTAX(F5)", ["name=ADDTAX Summary!C1", "cell PO_Lines!F5"], {"dynamic": False}),
    ("=LEFTCELL", ["name=LEFTCELL PO_Lines!G5"]),
    ("=ABOVE", ["name=ABOVE PO_Lines!H4"]),
    ("=LEFTCELL", ["name=LEFTCELL PO_Lines!A10"], {"at": ("PO_Lines", "B10")}),
    ("=EXTNAME", ["name=EXTNAME Rates!B2 ext[1]"]),
    ("=مالیات*2", ["name=مالیات Summary!C3"]),
    ("=الضريبة+مالیات", ["name=الضريبة Summary!C4", "name=مالیات Summary!C3"]),
    ("=BADNAME", ["name=BADNAME ?!?"]),
    ("=INDNAME", [], {"dynamic": True, "volatile": True}),
    ("=SUM(TOTALCOL)", ["name=TOTALCOL PO_Lines!F2:F100"]),
    ("=SUM(START:END)", ["name=START PO_Lines!A2", "name=END PO_Lines!A50", "range PO_Lines!A2:A50"]),
    ("=UNKNOWNNAME+1", ["name=UNKNOWNNAME ?!?"], {"dynamic": False}),
    ("=CONSTTEXT", []),
    ("=VOLNAME", [], {"volatile": True, "dynamic": False}),
    ("=Rates", ["struct=Rates FX!A2:B10"]),
    # structured references, every form
    ("=SUM(Lines[Amount])", ["struct=Lines[Amount] PO_Lines!F2:F100"]),
    ("=lines[amount]", ["struct=lines[amount] PO_Lines!F2:F100"]),
    (
        "=Lines[[#This Row],[Qty]]*Lines[[#This Row],[Unit Price]]",
        ["struct=Lines[[#This Row],[Qty]] PO_Lines!C5", "struct=Lines[[#This Row],[Unit Price]] PO_Lines!D5"],
    ),
    (
        "=[@Qty]*[@[Unit Price]]",
        ["struct=Lines[@Qty] PO_Lines!C5", "struct=Lines[@[Unit Price]] PO_Lines!D5"],
    ),
    ("=Lines[@Qty]", ["struct=Lines[@Qty] PO_Lines!C5"]),
    ("=Lines[@]", ["struct=Lines[@] PO_Lines!A5:H5"]),
    ("=Lines[[#This Row], [Qty]]", ["struct=Lines[[#This Row], [Qty]] PO_Lines!C5"]),
    ("=SUM(Lines[ [Qty] : [Amount] ])", ["struct=Lines[ [Qty] : [Amount] ] PO_Lines!C2:F100"]),
    ("=[0]Summary!A1+[0]!LOCALNAME", ["cell Summary!A1", "name=LOCALNAME PO_Lines!Z1"]),
    ("=Lines[[#This Row],[Amount AED]]", ["struct=Lines[[#This Row],[Amount AED]] PO_Lines!H5"]),
    ("=SUM(Lines[#Totals])", ["struct=Lines[#Totals] PO_Lines!A101:H101"]),
    ("=Lines[[#Totals],[Amount]]", ["struct=Lines[[#Totals],[Amount]] PO_Lines!F101"]),
    ("=SUM(Lines[[#Headers],[#Data],[Qty]])", ["struct=Lines[[#Headers],[#Data],[Qty]] PO_Lines!C1:C100"]),
    (
        "=SUM(Lines[[#Data],[#Totals],[Amount]])",
        ["struct=Lines[[#Data],[#Totals],[Amount]] PO_Lines!F2:F101"],
    ),
    ("=ROWS(Lines[#All])", ["struct=Lines[#All] PO_Lines!A1:H101"]),
    ("=ROWS(Lines[#all])", ["struct=Lines[#all] PO_Lines!A1:H101"]),
    ("=Lines[#Headers]", ["struct=Lines[#Headers] PO_Lines!A1:H1"]),
    ("=SUM(Lines[#Data])", ["struct=Lines[#Data] PO_Lines!A2:H100"]),
    ("=SUM(Lines[[Qty]:[Amount]])", ["struct=Lines[[Qty]:[Amount]] PO_Lines!C2:F100"]),
    ("=SUM(Lines[[Amount]:[Qty]])", ["struct=Lines[[Amount]:[Qty]] PO_Lines!C2:F100"]),
    ("=SUM(Lines[[#This Row],[Qty]:[Amount]])", ["struct=Lines[[#This Row],[Qty]:[Amount]] PO_Lines!C5:F5"]),
    ("=SUM(Lines[@[Qty]:[Amount]])", ["struct=Lines[@[Qty]:[Amount]] PO_Lines!C5:F5"]),
    ("=SUM(Lines)", ["struct=Lines PO_Lines!A2:H100"]),
    ("=SUM(Lines[])", ["struct=Lines[] PO_Lines!A2:H100"]),
    ("=SUM(Rates[Rate])", ["struct=Rates[Rate] FX!B2:B10"]),
    ("=Rates[#Totals]", ["struct=Rates[#Totals] FX!?"]),
    ("=Rates[@Rate]", ["struct=Rates[@Rate] FX!B5"]),
    ("=SUM(جدول_خرید[مبلغ])", ["struct=جدول_خرید[مبلغ] خرید ۱۴۰۳!C3:C50"]),
    ("=جدول_خرید[[#Headers],[وضعیت]]", ["struct=جدول_خرید[[#Headers],[وضعیت]] خرید ۱۴۰۳!E2"]),
    ("=SUM(جدول_خرید[[کد]:[تاریخ]])", ["struct=جدول_خرید[[کد]:[تاریخ]] خرید ۱۴۰۳!B3:D50"]),
    ("=SUM(جدول_المبيعات[المبلغ])", ["struct=جدول_المبيعات[المبلغ] المبيعات!B2:B19"]),
    ("=جدول_المبيعات[[#Totals],[المبلغ]]", ["struct=جدول_المبيعات[[#Totals],[المبلغ]] المبيعات!B20"]),
    ("=SUM(Odd[[Price '[AED']]])", ["struct=Odd[[Price '[AED']]] Summary!J2:J19"]),
    ("=SUM(Odd[Qty'#])", ["struct=Odd[Qty'#] Summary!K2:K19"]),
    ("=Odd[[#This Row],[O''Neil]]", ["struct=Odd[[#This Row],[O''Neil]] Summary!L5"]),
    ("=SUM(Odd[[Total, net]])", ["struct=Odd[[Total, net]] Summary!M2:M19"]),
    ("=Lines[Nope]", ["struct=Lines[Nope] PO_Lines!?"]),
    ("=NoTable[Col]", ["struct=NoTable[Col] ?!?"]),
    ("=NoHeader[#Headers]", ["struct=NoHeader[#Headers] Items!?"]),
    ("=SUM(NoHeader[V])", ["struct=NoHeader[V] Items!B1:B5"]),
    ("=[@Qty]", ["struct=[@Qty] ?!?"], {"at": ("Summary", "A1")}),
    ("=Lines[@Qty]", ["struct=Lines[@Qty] PO_Lines!?"], {"at": ("PO_Lines", "A1")}),
    (
        "=SUM(Lines[Amount])/COUNTA(Lines[PO])",
        ["struct=Lines[Amount] PO_Lines!F2:F100", "struct=Lines[PO] PO_Lines!A2:A100"],
    ),
    ("=Summary!$B$2-SUM(Lines[Amount])", ["cell Summary!B2", "struct=Lines[Amount] PO_Lines!F2:F100"]),
    # dynamic, volatile, unknown and external-data functions
    ('=INDIRECT("A"&B1)', ["cell PO_Lines!B1"], {"dynamic": True, "volatile": True}),
    ("=INDIRECT(A1)", ["cell PO_Lines!A1"], {"dynamic": True}),
    ("=OFFSET(A1,1,1)", ["cell PO_Lines!A1"], {"dynamic": True, "volatile": True}),
    ("=SUM(OFFSET(A1,0,0,B1,1))", ["cell PO_Lines!A1", "cell PO_Lines!B1"], {"dynamic": True}),
    ("=SUM(A1:OFFSET(A1,5,0))", ["cell PO_Lines!A1"], {"dynamic": True}),
    (
        "=SUM(A1:INDEX(A:A,10))",
        ["whole_column PO_Lines!A:A", "whole_column PO_Lines!A:A"],
        {"dynamic": False},
    ),
    ("=SUM(INDEX(A1:C10,0,2))", ["range PO_Lines!A1:C10"], {"dynamic": False}),
    (
        "=SUM(B1:CHOOSE(A1,C5,D9))",
        ["cell PO_Lines!A1", "cell PO_Lines!C5", "cell PO_Lines!D9", "range PO_Lines!B1:D9"],
        {"dynamic": False},
    ),
    (
        "=SUM(A1:IF(B1,C5,D3))",
        ["cell PO_Lines!B1", "cell PO_Lines!C5", "cell PO_Lines!D3", "range PO_Lines!A1:D5"],
    ),
    (
        "=SUM(A1:_xlfn.XLOOKUP(E5,B:B,C:C))",
        [
            "cell PO_Lines!E5",
            "whole_column PO_Lines!B:B",
            "whole_column PO_Lines!C:C",
            "whole_column PO_Lines!A:C",
        ],
    ),
    ("=SUM(IF(A1,B1:B5,C1:C5))", ["cell PO_Lines!A1", "range PO_Lines!B1:B5", "range PO_Lines!C1:C5"]),
    ("=CHOOSE(2,A1,B1)", ["cell PO_Lines!A1", "cell PO_Lines!B1"], {"dynamic": False}),
    ("=FOO(A1)", ["cell PO_Lines!A1"], {"dynamic": True}),
    ("=_xll.MYADDIN(A1)", ["cell PO_Lines!A1"], {"dynamic": True}),
    ("=_xludf.MYUDF(B2)", ["cell PO_Lines!B2"], {"dynamic": True}),
    ('=RTD("srv",,"topic")', [], {"dynamic": True}),
    ('=_xlfn.WEBSERVICE("http://x")', [], {"dynamic": True}),
    ('=CUBEVALUE("conn",A1)', ["cell PO_Lines!A1"], {"dynamic": True}),
    ('=GETPIVOTDATA("Amount",Summary!$A$3)', ["cell Summary!A3"], {"dynamic": True}),
    ("=NOW()", [], {"volatile": True, "dynamic": False}),
    ("=TODAY()-A1", ["cell PO_Lines!A1"], {"volatile": True}),
    ("=RAND()*RANDBETWEEN(1,6)", [], {"volatile": True}),
    ('=CELL("address",A1)', ["cell PO_Lines!A1"], {"volatile": True}),
    ("=SUM(A1:A10)", ["range PO_Lines!A1:A10"], {"volatile": False, "dynamic": False}),
    # _xlfn./_xlws. prefixes, dynamic arrays, LET and LAMBDA
    (
        "=_xlfn.XLOOKUP(C5,FX!A:A,FX!B:B,0)",
        ["cell PO_Lines!C5", "whole_column FX!A:A", "whole_column FX!B:B"],
        {"functions": ("XLOOKUP",)},
    ),
    ("=_xlfn._xlws.SORT(A2:A100)", ["range PO_Lines!A2:A100"], {"functions": ("SORT",)}),
    ("=_xlfn._xlws.FILTER(A2:C100,B2:B100>0)", ["range PO_Lines!A2:C100", "range PO_Lines!B2:B100"]),
    ("=_xlfn.UNIQUE(A:A)", ["whole_column PO_Lines!A:A"], {"functions": ("UNIQUE",)}),
    ("=_xlfn.SEQUENCE(10)", [], {"dynamic": False}),
    ("=SUM(_xlfn.ANCHORARRAY(B2))", ["cell PO_Lines!B2"], {"functions": ("SUM", "ANCHORARRAY")}),
    ("=SUM(B2#)", ["cell PO_Lines!B2"]),
    ("=A1#", ["cell PO_Lines!A1"]),
    ("=SUM(Summary!B2#)", ["cell Summary!B2"]),
    (
        "=_xlfn.LET(_xlpm.rate,FX!B2,_xlpm.qty,C5,_xlpm.qty*_xlpm.rate)",
        ["cell FX!B2", "cell PO_Lines!C5"],
        {"functions": ("LET",), "dynamic": False},
    ),
    ("=_xlfn.LET(_xlpm.r,A1:A10,SUM(_xlpm.r))", ["range PO_Lines!A1:A10"]),
    ("=LET(x,A1,y,x+B1,y*2)", ["cell PO_Lines!A1", "cell PO_Lines!B1"], {"dynamic": False}),
    ("=_xlfn.LAMBDA(_xlpm.x,_xlpm.x+A1)(B1)", ["cell PO_Lines!A1", "cell PO_Lines!B1"], {"dynamic": False}),
    ("=_xlfn.MAP(A1:A5,_xlfn.LAMBDA(_xlpm.v,_xlpm.v*2))", ["range PO_Lines!A1:A5"], {"dynamic": False}),
    (
        "=_xlfn.LET(_xlpm.f,_xlfn.LAMBDA(_xlpm.x,_xlpm.x*2),_xlpm.f(A1))",
        ["cell PO_Lines!A1"],
        {"dynamic": False},
    ),
    ("=_xlfn.LET(_xlpm.a,A1,_xlpm.a:B5)", ["cell PO_Lines!A1", "range PO_Lines!A1:B5"], {"dynamic": False}),
    ("=_xlfn.IFS(A1>0,B1,TRUE,C1)", ["cell PO_Lines!A1", "cell PO_Lines!B1", "cell PO_Lines!C1"]),
    ("=_xlfn.CONCAT(A1:A3)", ["range PO_Lines!A1:A3"]),
    ("=_xlfn.STDEV.S(A1:A9)", ["range PO_Lines!A1:A9"], {"functions": ("STDEV.S",)}),
    (
        "=_xlfn.FORECAST.LINEAR(A1,B1:B5,C1:C5)",
        ["cell PO_Lines!A1", "range PO_Lines!B1:B5", "range PO_Lines!C1:C5"],
    ),
    ("=_xlfn.SINGLE(A1:A10)", ["range PO_Lines!A1:A10"], {"functions": ("SINGLE",)}),
    ("=@A1:A10", ["range PO_Lines!A1:A10"]),
    ('=IFERROR(VLOOKUP(A5,Suppliers!$A:$C,3,FALSE),"")', ["cell PO_Lines!A5", "whole_column Suppliers!A:C"]),
    # lookups
    (
        '=SUMPRODUCT((Lines[Item]=A1)*(Lines[Currency]="AED")*Lines[Amount])',
        [
            "struct=Lines[Item] PO_Lines!B2:B100",
            "cell PO_Lines!A1",
            "struct=Lines[Currency] PO_Lines!E2:E100",
            "struct=Lines[Amount] PO_Lines!F2:F100",
        ],
    ),
    (
        "=SUMIFS(Lines[Amount],Lines[Item],$A5)",
        ["struct=Lines[Amount] PO_Lines!F2:F100", "struct=Lines[Item] PO_Lines!B2:B100", "cell PO_Lines!A5"],
    ),
    ("=INDEX(FX!B:B,MATCH(E5,FX!A:A,0))", ["whole_column FX!B:B", "cell PO_Lines!E5", "whole_column FX!A:A"]),
    (
        '=COUNTIFS(A:A,A5,B:B,">0")',
        ["whole_column PO_Lines!A:A", "cell PO_Lines!A5", "whole_column PO_Lines!B:B"],
    ),
    ("=HLOOKUP(A1,Items!A1:Z3,2,FALSE)", ["cell PO_Lines!A1", "range Items!A1:Z3"]),
    # operators and literals
    ("=A1:B2 B1:C3", ["range PO_Lines!A1:B2", "range PO_Lines!B1:C3"]),
    ("=SUM((A1:A3,C1:C3))", ["range PO_Lines!A1:A3", "range PO_Lines!C1:C3"]),
    ("=Sheet1!A1:Summary!B2", ["cell Sheet1!A1", "cell Summary!B2"], {"dynamic": True}),
    ("=A1:B2:C3", ["range PO_Lines!A1:C3"]),
    ("=-A1^2", ["cell PO_Lines!A1"]),
    ("=A1%", ["cell PO_Lines!A1"]),
    ('="a""b"&A1', ["cell PO_Lines!A1"]),
    ("={1,2,3}", []),
    ('={1,-2;"x",TRUE}', []),
    ("=SUM({1,2}*A1:B1)", ["range PO_Lines!A1:B1"]),
    ("=#N/A", []),
    ("=IF(ISERROR(A1),#DIV/0!,A1)", ["cell PO_Lines!A1"]),
    ("=IFERROR(A1,#GETTING_DATA)", ["cell PO_Lines!A1"]),
    ("=Sheet1!#REF!+1", []),
    ("=#REF!", []),
    ("=SUM(A1,,B1)", ["cell PO_Lines!A1", "cell PO_Lines!B1"]),
    ("=A1=B1", ["cell PO_Lines!A1", "cell PO_Lines!B1"]),
    ("=A1<>B1", ["cell PO_Lines!A1", "cell PO_Lines!B1"]),
    ("=A1<=B1", ["cell PO_Lines!A1", "cell PO_Lines!B1"]),
    ("=1.5E+3*A1", ["cell PO_Lines!A1"]),
    ("=.5*A1", ["cell PO_Lines!A1"]),
    ("=TRUE", []),
    ("=IF(A1,TRUE(),FALSE())", ["cell PO_Lines!A1"]),
    ("= SUM( A1 , B1 )", ["cell PO_Lines!A1", "cell PO_Lines!B1"]),
    ("=SUM(A1\n,B1)", ["cell PO_Lines!A1", "cell PO_Lines!B1"]),
    ("{=SUM(A1:A3*B1:B3)}", ["range PO_Lines!A1:A3", "range PO_Lines!B1:B3"]),
    ("SUM(A1:A3)", ["range PO_Lines!A1:A3"]),
    ("=--A1", ["cell PO_Lines!A1"]),
    ("=+A1", ["cell PO_Lines!A1"]),
    ("=A1+A1", ["cell PO_Lines!A1"]),
    ('="Sheet1!A1"', []),
    ('="[1]Sheet1!A1"&"Table1[Col]"', []),
]

assert len(CASES) >= 150, len(CASES)


@pytest.mark.parametrize("case", CASES, ids=[f"{i:03d}" for i in range(len(CASES))])
def test_formula_table(case: tuple) -> None:
    formula, expected = case[0], case[1]
    opts = case[2] if len(case) > 2 else {}
    ctx = at(*opts["at"]) if "at" in opts else CTX
    p = parse(formula, ctx)
    assert p.error is None, p.error
    assert [fmt(r) for r in p.refs] == expected
    for key in ("dynamic", "volatile", "functions"):
        if key in opts:
            assert getattr(p, key) == opts[key], key
    assert len(p.details) == len(p.refs)
    # round trip on every table formula
    a1 = parse_ast(formula)
    printed = format_formula(a1)
    assert parse_ast(printed) == a1
    assert format_formula(parse_ast(printed)) == printed


# ---------------------------------------------------------------------------
# Details: unresolved reasons, spill, approximation, names
# ---------------------------------------------------------------------------


def _detail(formula: str, ctx=CTX):
    p = parse(formula, ctx)
    assert p.error is None, p.error
    return p


@pytest.mark.parametrize(
    ("formula", "reason"),
    [
        ("=Nope!A1", "unknown_sheet"),
        ("=UNKNOWNNAME", "unknown_name"),
        ("=NoTable[Col]", "unknown_table"),
        ("=Lines[Nope]", "unknown_column"),
        ("=Rates[#Totals]", "no_totals"),
        ("=NoHeader[#Headers]", "no_headers"),
        ("=LOOP1", "circular_name"),
        ("=BADNAME", "bad_name_formula"),
        ("=[3]Sheet1!A1", "missing_external_link"),
        ("=[1]!RateName", "external_name"),
        ("='[Other.xlsx]S'!A1", "unindexed_external"),
        ("=[1]!Tbl[Col]", "external_table"),
    ],
)
def test_unresolved_reasons(formula: str, reason: str) -> None:
    p = _detail(formula)
    assert [d.unresolved for d in p.details] == [reason]
    assert p.unresolved_refs == p.refs


def test_this_row_outside_data_rows() -> None:
    p = _detail("=Lines[@Qty]", at("PO_Lines", "A101"))
    assert p.details[0].unresolved == "no_this_row"
    p = _detail("=[@Qty]", at("Summary", "B3"))
    assert p.details[0].unresolved == "not_in_table"


def test_three_d_without_sheet_order() -> None:
    ctx = dataclasses.replace(CTX, sheet_order=())
    p = _detail("=SUM(Jan:Mar!B2)", ctx)
    assert p.refs[0].sheets_3d == ("Jan", "Mar")
    assert p.details[0].unresolved == "sheet_order_missing"


def test_unindexed_external_keeps_workbook() -> None:
    p = _detail("='C:\\x\\[Other.xlsx]S'!A1")
    assert p.refs[0].external_index is None
    assert p.details[0].workbook == "C:\\x\\Other.xlsx"


def test_spill_and_approximation_flags() -> None:
    p = _detail("=SUM(B2#)+SUM(A1:INDEX(A:A,5))+SUM(FX!A1:FX!B2)")
    flags = {(fmt(r), d.spill, d.approximate) for r, d in zip(p.refs, p.details, strict=True)}
    assert ("cell PO_Lines!B2", True, False) in flags
    assert ("whole_column PO_Lines!A:A", False, True) in flags
    assert ("range FX!A1:B2", False, False) in flags


def test_via_name_and_names_used() -> None:
    p = _detail("=NESTED+Summary!LOCALNAME+TAXRATE")
    assert [d.via_name for d in p.details] == ["NESTED", "LOCALNAME"]
    assert p.names_used == ("NESTED", "RATE_TABLE", "Summary!LOCALNAME", "TAXRATE")
    assert p.refs[0].text == "NESTED"


def test_dynamic_uses_are_classified() -> None:
    p = _detail(
        '=INDIRECT(A1)+OFFSET(A1,1,1)+FOO(1)+_xll.X(1)+RTD("a",,"b")+GETPIVOTDATA("x",A3)+SUM(A1:OFFSET(A1,1,1))'
    )
    kinds = [u.kind for u in p.dynamic_uses]
    assert kinds.count("indirect") == 1
    assert kinds.count("offset") == 2
    for k in (
        "unknown_function",
        "addin_function",
        "external_data_connection",
        "pivot_source",
        "unbounded_reference",
    ):
        assert k in kinds


def test_offset_over_approximation() -> None:
    p = _detail("=SUM(OFFSET(Summary!B2,1,-1,3,2))")
    assert [fmt(r) for r in p.over_approximation] == ["range Summary!A3:B5"]
    assert _detail("=OFFSET(A1,B1,0)").over_approximation == ()
    assert _detail("=OFFSET(A1,-1,0)").over_approximation == ()
    assert [fmt(r) for r in _detail("=OFFSET(A1:B2,1,1)").over_approximation] == ["range PO_Lines!B2:C3"]


def test_ref_errors_counted() -> None:
    assert _detail("=Sheet1!#REF!+#REF!+[1]S!#REF!").ref_errors == 3


def test_relative_name_resolves_per_cell() -> None:
    ctx = context("S", "C3", defined_names={"PREV": "S!A1"}, sheet_order=["S"])
    # a name stored relative to A1 pointing at A1 means "this cell"
    assert refs("=PREV", ctx) == ["name=PREV S!C3"]
    assert refs("=PREV", dataclasses.replace(ctx, cell="D10")) == ["name=PREV S!D10"]


def test_sheet_scoped_name_without_sheet_order() -> None:
    ctx = context("Data", "A1", defined_names={"DATA!X": "Data!$B$1", "X": "Other!$C$1"})
    assert refs("=X", ctx) == ["name=X Data!B1"]
    assert refs("=X", dataclasses.replace(ctx, sheet="Other")) == ["name=X Other!C1"]


# ---------------------------------------------------------------------------
# Lookup signatures
# ---------------------------------------------------------------------------


def _sig(formula: str, ctx=CTX):
    return lookup_signature(parse(formula, ctx))


def _f(r):
    return fmt(r) if r is not None else None


def test_vlookup_signature_derives_columns() -> None:
    s = _sig("=VLOOKUP(E5,RATE_TABLE,2,FALSE)")
    assert s.function == "VLOOKUP"
    assert _f(s.key) == "cell PO_Lines!E5"
    assert _f(s.lookup_range) == "name=RATE_TABLE FX!A2:A10"
    assert _f(s.result_range) == "name=RATE_TABLE FX!B2:B10"
    s = _sig("=VLOOKUP(A5,Suppliers!$A:$C,C1,FALSE)")
    assert _f(s.lookup_range) == "whole_column Suppliers!A:A"
    assert _f(s.result_range) == "whole_column Suppliers!A:C"


def test_hlookup_signature() -> None:
    s = _sig("=HLOOKUP(A1,Items!A1:Z3,3,FALSE)")
    assert _f(s.lookup_range) == "range Items!A1:Z1"
    assert _f(s.result_range) == "range Items!A3:Z3"


def test_xlookup_signature() -> None:
    s = _sig("=_xlfn.XLOOKUP(E5,Rates[Currency],Rates[Rate])")
    assert s.function == "XLOOKUP"
    assert _f(s.key) == "cell PO_Lines!E5"
    assert _f(s.lookup_range) == "struct=Rates[Currency] FX!A2:A10"
    assert _f(s.result_range) == "struct=Rates[Rate] FX!B2:B10"


def test_index_match_signature() -> None:
    p = parse("=INDEX(FX!B:B,MATCH(E5,FX!A:A,0))", CTX)
    s = lookup_signature(p)
    assert s.function == "INDEX/MATCH"
    assert (_f(s.key), _f(s.lookup_range), _f(s.result_range)) == (
        "cell PO_Lines!E5",
        "whole_column FX!A:A",
        "whole_column FX!B:B",
    )
    assert len(p.lookups) == 1  # the inner MATCH is folded into INDEX/MATCH
    s = _sig("=INDEX(Rates[Rate],_xlfn.XMATCH([@Currency],Rates[Currency]))")
    assert s.function == "INDEX/MATCH"
    assert _f(s.key) == "struct=Lines[@Currency] PO_Lines!E5"


def test_sumifs_signature_with_criteria() -> None:
    s = _sig('=SUMIFS(Lines[Amount],Lines[Item],$A5,Lines[Currency],"AED")')
    assert s.function == "SUMIFS"
    assert _f(s.result_range) == "struct=Lines[Amount] PO_Lines!F2:F100"
    assert [(_f(a), _f(b)) for a, b in s.criteria] == [
        ("struct=Lines[Item] PO_Lines!B2:B100", "cell PO_Lines!A5"),
        ("struct=Lines[Currency] PO_Lines!E2:E100", None),
    ]
    assert _f(s.key) == "cell PO_Lines!A5"


def test_countifs_and_sumif_signatures() -> None:
    s = _sig('=COUNTIFS(A:A,A5,B:B,">0")')
    assert s.function == "COUNTIFS" and s.result_range is None
    assert len(s.criteria) == 2
    s = _sig("=SUMIF(Suppliers!A:A,A5,Suppliers!C:C)")
    assert (_f(s.lookup_range), _f(s.result_range)) == (
        "whole_column Suppliers!A:A",
        "whole_column Suppliers!C:C",
    )


def test_sumproduct_signature() -> None:
    s = _sig('=SUMPRODUCT((Lines[Item]=A1)*(Lines[Currency]="AED")*Lines[Amount])')
    assert s.function == "SUMPRODUCT"
    assert [(_f(a), _f(b)) for a, b in s.criteria] == [
        ("struct=Lines[Item] PO_Lines!B2:B100", "cell PO_Lines!A1"),
        ("struct=Lines[Currency] PO_Lines!E2:E100", None),
    ]
    assert _f(s.result_range) == "struct=Lines[Amount] PO_Lines!F2:F100"
    assert _sig("=SUMPRODUCT(A1:A5,B1:B5)") is None


def test_nested_and_absent_signatures() -> None:
    assert _sig('=IFERROR(VLOOKUP(A5,Suppliers!$A:$C,3,FALSE),"")').function == "VLOOKUP"
    assert _sig("=SUM(A1:A5)") is None
    assert _sig("=MATCH(A1,B:B,0)").function == "MATCH"
    assert _sig("=1+") is None


def test_lookup_signature_on_plain_value() -> None:
    p = parse("=VLOOKUP(E5,RATE_TABLE,2,FALSE)", CTX)
    with pytest.raises(ValueError):
        lookup_signature(p.plain())
    assert lookup_signature(parse("=SUM(A1)", CTX).plain()) is None


# ---------------------------------------------------------------------------
# R1C1 and translation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("formula", "cell", "expected"),
    [
        ("=A1", "B2", "=R[-1]C[-1]"),
        ("=$A$1", "B2", "=R1C1"),
        ("=A$1+$B2", "C3", "=R1C[-2]+R[-1]C2"),
        ("=SUM(A:A)", "C3", "=SUM(C[-2])"),
        ("=SUM($A:$B)", "C3", "=SUM(C1:C2)"),
        ("=SUM(1:3)", "C3", "=SUM(R[-2]:R)"),
        ("=SUM(A1:B2)", "A1", "=SUM(RC:R[1]C[1])"),
        ("=Lines[@Qty]*2", "H5", "=Lines[@Qty]*2"),
        ("='فروش'!C5", "C5", "='فروش'!RC"),
        ("=[1]Sheet1!$B$2", "A1", "=[1]Sheet1!R2C2"),
        ("SUM(A1)", "A2", "=SUM(R[-1]C)"),
    ],
)
def test_r1c1(formula: str, cell: str, expected: str) -> None:
    assert to_r1c1(formula, cell) == expected
    assert parse(formula, at("PO_Lines", cell)).r1c1 == expected


def test_r1c1_equal_for_copies_of_one_formula() -> None:
    a = parse("=C2*D2", at("PO_Lines", "F2")).r1c1
    b = parse("=C77*D77", at("PO_Lines", "F77")).r1c1
    c = parse("=C77*D76", at("PO_Lines", "F77")).r1c1
    assert a == b != c


@pytest.mark.parametrize(
    ("formula", "origin", "target", "expected"),
    [
        ("=A1+$B$2", "C3", "D5", "=B3+$B$2"),
        ("=A1", "B2", "A1", "=#REF!"),
        ("=SUM(A:A)", "B1", "C1", "=SUM(B:B)"),
        ("=SUM(1:1)", "A1", "A3", "=SUM(3:3)"),
        ("=Sheet1!A1*'فروش'!$A1", "A1", "B2", "=Sheet1!B2*'فروش'!$A2"),
        ("C2*D2", "F2", "F3", "C3*D3"),
        ("=Lines[@Qty]+A1", "H5", "H6", "=Lines[@Qty]+A2"),
    ],
)
def test_translate(formula: str, origin: str, target: str, expected: str) -> None:
    assert translate(formula, origin, target) == expected


def test_translate_preserves_r1c1() -> None:
    rng = random.Random(7)
    for f in [c[0] for c in CASES]:
        for _ in range(3):
            o = f"{'ABCDEFGH'[rng.randrange(8)]}{rng.randrange(1, 50)}"
            t = f"{'IJKLMNOP'[rng.randrange(8)]}{rng.randrange(50, 99)}"
            moved = translate(f, o, t)
            if "#REF!" in moved and "#REF!" not in f:
                continue
            assert to_r1c1(moved, t) == to_r1c1(f, o), (f, o, t, moved)


# ---------------------------------------------------------------------------
# Malformed input: typed errors, never a crash
# ---------------------------------------------------------------------------

MALFORMED = [
    ("=", "empty_formula"),
    ("", "empty_formula"),
    ("   ", "empty_formula"),
    ("=1+", "unexpected_end"),
    ("=SUM(", "unexpected_end"),
    ("=SUM(A1", "unbalanced_parentheses"),
    ("=SUM(A1))", "unexpected_token"),
    ("=(A1", "unbalanced_parentheses"),
    ("=A1)", "unexpected_token"),
    ('="abc', "unterminated_string"),
    ("='Sheet1!A1", "unterminated_sheet_name"),
    ("='Sheet1'A1", "bad_sheet_name"),
    ("=''!A1", "bad_sheet_name"),
    ("=Lines[[Qty]", "unterminated_bracket"),
    ("=Lines[#Bogus]", "bad_structured_reference"),
    ("=Lines[[Qty],[Amount]]", "bad_structured_reference"),
    ("=Lines[[Qty]:[#Totals]]", "bad_structured_reference"),
    ("=#FOO!", "bad_error_literal"),
    ("=1 2", "unexpected_token"),
    ("={1,2;3}", "bad_array"),
    ("={A1}", "bad_array"),
    ("={}", "bad_array"),
    ("=A1:", "unexpected_end"),
    ("=$", "bad_reference"),
    ("=$A", "bad_reference"),
    ("=SUM(A1;B1)", "unexpected_token"),
    ("=XFD1:XFE2", "bad_reference"),
    ("=A1 +", "unexpected_end"),
    ("=@", "unexpected_end"),
    ("=(", "unexpected_end"),
    ("=)", "unexpected_token"),
    ("=,", "unexpected_token"),
    ("=IF(,", "unexpected_end"),
    ("=Sheet1!", "bad_reference"),
    ("=Sheet1!(", "bad_reference"),
    ("=[1]!", "bad_reference"),
    ("=[", "unterminated_bracket"),
    ("=]", "unexpected_character"),
    ("=A1~B1", "unexpected_character"),
    ("=Jan:Mar!Name", "bad_reference"),
    ("=Sheet1!SUM(A1)", "unsupported"),
    ("=" + "(" * 150 + "1" + ")" * 150, "too_deep"),
    ("=" + "-" * 150 + "1", "too_deep"),
    ("=" + "+".join(["A1"] * (MAX_DEPTH + 10)), "too_deep"),
    ("=" + "1" * 40_000, "too_long"),
]


@pytest.mark.parametrize(("formula", "code"), MALFORMED, ids=[f"m{i:02d}" for i in range(len(MALFORMED))])
def test_malformed_returns_typed_error(formula: str, code: str) -> None:
    p = parse(formula, CTX)
    assert p.error is not None
    assert p.error_code == code, p.error
    assert p.refs == () and p.dynamic is True
    with pytest.raises(FormulaSyntaxError) as exc:
        parse_ast(formula)
    assert exc.value.code == code


def test_bad_inputs_never_raise() -> None:
    assert parse(None, CTX).error_code == "not_text"  # type: ignore[arg-type]
    assert parse("=A1", at("PO_Lines", "ZZZZ1")).error_code == "bad_context_cell"
    with pytest.raises(FormulaSyntaxError):
        to_r1c1("=A1", "nope")
    with pytest.raises(FormulaSyntaxError):
        translate("=A1", "A1", "A0")


def test_long_but_legal_chain_parses() -> None:
    f = "=" + "+".join(f"A{i}" for i in range(1, 400))
    p = parse(f, CTX)
    assert p.error is None and len(p.refs) == 399
    assert parse_ast(format_formula(parse_ast(f))) == parse_ast(f)


_ALPHABET = [
    *"ABCDEFGHXYZabc0123456789$:!'\"[]#@(){},;+-*/^&=<>% .\n_",
    "فروش",
    "المبيعات",
    "Lines",
    "SUM",
    "_xlfn.",
]


def test_fuzz_random_text_never_crashes() -> None:
    rng = random.Random(1234)
    for _ in range(3000):
        n = rng.randrange(0, 30)
        f = "=" + "".join(rng.choice(_ALPHABET) for _ in range(n))
        p = parse(f, CTX)
        assert p.error_code != "internal_error", (f, p.error)


def test_fuzz_mutated_corpus_never_crashes() -> None:
    rng = random.Random(99)
    corpus = [c[0] for c in CASES]
    for _ in range(4000):
        f = list(rng.choice(corpus))
        for _ in range(rng.randrange(1, 4)):
            op = rng.randrange(3)
            pos = rng.randrange(len(f) + 1)
            if op == 0 and f:
                del f[min(pos, len(f) - 1)]
            elif op == 1:
                f.insert(pos, rng.choice(_ALPHABET))
            elif f:
                f[min(pos, len(f) - 1)] = rng.choice(_ALPHABET)
        text = "".join(f)
        p = parse(text, CTX)
        assert p.error_code != "internal_error", (text, p.error)
        if p.error is None:
            a = parse_ast(text)
            assert parse_ast(format_formula(a)) == a, text


# ---------------------------------------------------------------------------
# Round trip property on generated formulas
# ---------------------------------------------------------------------------

_SHEET_NAMES = ["Sheet1", "Data 2024", "O'Brien", "فروش", "خرید ۱۴۰۳", "المبيعات", "R1C1", "A1", "TRUE", "1Q"]
_FUNCS = ["SUM", "IF", "_xlfn.XLOOKUP", "_xlfn._xlws.SORT", "INDEX", "MATCH", "LET", "FOO", "_xlfn.LAMBDA"]


def _gen_ref(rng: random.Random) -> str:
    def cell() -> str:
        d1 = "$" if rng.random() < 0.3 else ""
        d2 = "$" if rng.random() < 0.3 else ""
        return f"{d1}{rng.choice(['A', 'B', 'AA', 'XFD'])}{d2}{rng.randrange(1, 2000)}"

    k = rng.randrange(6)
    if k == 0:
        area = cell()
    elif k == 1:
        area = f"{cell()}:{cell()}"
    elif k == 2:
        area = f"{rng.choice(['A', '$B'])}:{rng.choice(['C', '$XFD'])}"
    elif k == 3:
        area = f"{rng.randrange(1, 9)}:${rng.randrange(1, 9)}"
    elif k == 4:
        area = cell() + "#"
    else:
        area = "#REF!"
    p = rng.randrange(5)
    if p == 0:
        return area
    sheet = rng.choice(_SHEET_NAMES).replace("'", "''")
    if p == 1:
        return f"'{sheet}'!{area}"
    if p == 2:
        return f"'{sheet}:Sheet1'!{area}"
    if p == 3:
        return f"[{rng.randrange(1, 4)}]Sheet1!{area}"
    return f"'[2]{sheet}'!{area}"


def _gen_struct(rng: random.Random) -> str:
    col = rng.choice(["Qty", "Unit Price", "Price '[AED']", "O''Neil", "مبلغ", "Total, net", "Qty'#"])
    forms = [
        f"Lines[[{col}]]",
        f"Lines[[#This Row],[{col}]]",
        f"[@[{col}]]",
        f"Lines[[#Headers],[#Data],[{col}]:[Amount]]",
        "Lines[#Totals]",
        "Lines[]",
        "Lines[@]",
        "جدول_خرید[[#All]]",
    ]
    return rng.choice(forms)


def _gen_expr(rng: random.Random, depth: int = 0) -> str:
    if depth > 4 or rng.random() < 0.3:
        k = rng.randrange(8)
        if k == 0:
            return _gen_ref(rng)
        if k == 1:
            return _gen_struct(rng)
        if k == 2:
            return rng.choice(["1", "2.5", "1E+3", ".5", "0"])
        if k == 3:
            return '"' + rng.choice(["", "a", 'say ""hi""', "فروش"]) + '"'
        if k == 4:
            return rng.choice(["TRUE", "FALSE", "#N/A", "#DIV/0!", "#SPILL!"])
        if k == 5:
            return rng.choice(["RATE_TABLE", "مالیات", "Summary!LOCALNAME", "[1]!Rate", "_xlpm.x"])
        if k == 6:
            return rng.choice(["{1,2;3,4}", '{-1,"a",TRUE}', "{#N/A}"])
        return _gen_ref(rng)
    k = rng.randrange(7)
    if k == 0:
        op = rng.choice(["+", "-", "*", "/", "^", "&", "=", "<>", "<=", ">=", "<", ">"])
        return _gen_expr(rng, depth + 1) + op + _gen_expr(rng, depth + 1)
    if k == 1:
        return rng.choice(["-", "+", "@"]) + _gen_expr(rng, depth + 1)
    if k == 2:
        return "(" + _gen_expr(rng, depth + 1) + ")"
    if k == 3:
        n = rng.randrange(0, 4)
        args = [_gen_expr(rng, depth + 1) if rng.random() < 0.85 else "" for _ in range(n)]
        if n == 1 and args[0] == "":
            args = ["1"]
        return rng.choice(_FUNCS) + "(" + ",".join(args) + ")"
    if k == 4:
        return _gen_ref(rng) + rng.choice([":", " "]) + _gen_ref(rng)
    if k == 5:
        return "(" + _gen_ref(rng) + "," + _gen_ref(rng) + ")"
    return _gen_expr(rng, depth + 1) + "%"


def test_round_trip_generated() -> None:
    rng = random.Random(2026)
    parsed = 0
    for _ in range(3000):
        f = "=" + _gen_expr(rng)
        try:
            a = parse_ast(f)
        except FormulaSyntaxError as e:  # the generator can make e.g. A1#:B2#; those must be typed errors
            assert e.code != "internal_error"
            continue
        parsed += 1
        s = format_formula(a)
        b = parse_ast(s)
        assert b == a, (f, s)
        assert format_formula(b) == s
        assert parse(f, CTX).error_code != "internal_error"
    assert parsed > 2500


def test_canonical_printing_examples() -> None:
    assert format_formula(parse_ast("=sum( a1 , 'Sheet1'!b2 )")) == "sum(A1,Sheet1!B2)"
    assert format_formula(parse_ast("=[@Qty]")) == "[[#This Row],[Qty]]"
    assert format_formula(parse_ast("=Odd[Qty'#]")) == "Odd[[Qty'#]]"
    assert format_formula(parse_ast("='Data 2024'!A1")) == "'Data 2024'!A1"
    assert format_formula(parse_ast("=فروش!A1")) == "'فروش'!A1"
    assert format_formula(parse_ast("='[1]Sheet1'!A1")) == "[1]Sheet1!A1"
    assert format_formula(parse_ast("='C:\\x\\[B.xlsx]S 1'!A1")) == "'C:\\x\\[B.xlsx]S 1'!A1"
    assert format_formula(parse_ast("=A1 B1"), leading_equals=True) == "=A1 B1"


@pytest.mark.parametrize(
    "formula",
    [
        "=A1 : B2",
        "=B\n:B",
        "=1 :3",
        "=B : B:C",
        "=X:Y",
        "=-A1 : B2",
        "=A1#:B2",
        # found by the high-volume fuzz run
        "=Ja\n:Mar!NA7#",
        "=[0]!TAX8",
        "=s['@]",
        "='C:\\data[[Logistics.xlsx]Ship'!A1",
        "='C:\\da[a\\[Book.xlsx]Ship'!A1",
    ],
)
def test_range_operator_between_plain_operands_round_trips(formula: str) -> None:
    # found by the mutation fuzzer: 'B\n:B' printed as 'B:B' re-lexed as one whole-column token
    a = parse_ast(formula)
    assert isinstance(a, type(parse_ast(format_formula(a))))
    assert parse_ast(format_formula(a)) == a


def test_bracket_digits_without_bang_is_a_bare_structured_reference() -> None:
    p = parse("=[1]", CTX)
    assert p.error is None
    assert [fmt(r) for r in p.refs] == ["struct=Lines[1] PO_Lines!?"]
    assert p.details[0].unresolved == "unknown_column"


# ---------------------------------------------------------------------------
# Contract behaviour
# ---------------------------------------------------------------------------


def test_implements_protocol_and_equals_plain_value() -> None:
    parser = ExcelFormulaParser()
    assert isinstance(parser, FormulaParser)
    p = parser.parse("=SUM(Lines[Amount])*RATE_TABLE", CTX)
    assert isinstance(p, ParsedFormula) and isinstance(p, ParsedFormulaDetail)
    plain = p.plain()
    assert type(plain) is ParsedFormula
    assert p == plain and plain == p
    assert hash(p) == hash(plain)
    assert {p, plain} == {plain}
    assert parser.lookup_signature(p) is None


def test_functions_are_normalised_and_unique() -> None:
    p = parse("=_xlfn.XLOOKUP(A1,B:B,C:C)+xlookup(A2,B:B,C:C)+_xlfn._xlws.SORT(A1:A2)+sum(1)", CTX)
    assert p.functions == ("XLOOKUP", "SORT", "SUM")


def test_context_helpers() -> None:
    defined = [
        DefinedName(name="Rate", refers_to="FX!$B$2"),
        DefinedName(name="Local", refers_to="Summary!$A$1", scope_sheet="Summary"),
    ]
    names = names_from_defined(defined)
    assert names == {"RATE": "FX!$B$2", "Summary!LOCAL": "Summary!$A$1"}
    structure = SimpleNamespace(
        defined_names=defined,
        table_objects=TABLES[:1],
        external_links=[SimpleNamespace(index=1, target="Purchases.xlsx")],
        sheets=[SimpleNamespace(name=s) for s in SHEETS],
    )
    ctx = context_from_structure(structure, "Summary", "B2")
    assert refs("=Local+Rate+SUM(Lines[Qty])+[1]PO!A1", ctx) == [
        "name=Local Summary!A1",
        "name=Rate FX!B2",
        "struct=Lines[Qty] PO_Lines!C2:C100",
        "ext[1] PO!A1",
    ]


def test_parse_is_fast_enough_for_large_workbooks() -> None:
    import time

    formulas = [
        f"=SUMIFS(Lines[Amount],Lines[Item],$A{i})+VLOOKUP(E{i},RATE_TABLE,2,FALSE)*C{i}"
        for i in range(2, 2002)
    ]
    t0 = time.perf_counter()
    for i, f in enumerate(formulas):
        parse(f, at("PO_Lines", f"H{i + 2}"))
    assert time.perf_counter() - t0 < 5.0


def test_mutually_doubling_names_are_bounded() -> None:
    """Lvl_0 = Lvl_1+Lvl_1, Lvl_1 = Lvl_2+Lvl_2, ... would expand 2^30 times without a work bound."""
    import time

    from desk.model import formula as F

    names = {f"Lvl_{i}": f"Lvl_{i + 1}+Lvl_{i + 1}" for i in range(30)}
    names["Lvl_30"] = "Sheet1!$A$1"
    ctx = F.context("Sheet1", "B1", defined_names=names, sheet_order=("Sheet1",))
    start = time.monotonic()
    r = F.parse("Lvl_0", ctx)
    assert time.monotonic() - start < 5
    assert r.dynamic  # the reference list is incomplete, so the formula must not count as static
    assert any(d.kind == "analysis_too_large" for d in r.dynamic_uses)


def test_wide_names_are_bounded_by_nodes_walked() -> None:
    """Few expansions, but each name is a wide formula: the cap must count work, not expansions."""
    import time

    from desk.model import formula as F

    wide = "+".join(["1"] * 400)
    names = {f"Wd_{i}": "+".join([f"Wd_{i + 1}"] * 3) + "+" + wide for i in range(12)}
    names["Wd_12"] = "Sheet1!$A$1"
    ctx = F.context("Sheet1", "B1", defined_names=names, sheet_order=("Sheet1",))
    start = time.monotonic()
    r = F.parse("Wd_0", ctx)
    assert time.monotonic() - start < 5
    assert r.dynamic
    assert any(d.kind == "analysis_too_large" for d in r.dynamic_uses)
