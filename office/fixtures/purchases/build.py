"""Builds the T1 workbooks from a snapshot, computing every formula value in Python and
recording each formula cell's precedents, so manifests, rules and impact reports derive from
the same source as the files.

A `Book` holds cell records keyed by (sheet key, row, col). Sheet keys are the English
sheet names; each variant maps them to display names, headers and status words.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any

from ooxml import Table, TableColumn, Workbook, XlError, col_letter, quote_sheet, ref
from locale_text import hijri_text, jalali_text, serial, to_ar, to_fa
from dataset import CATEGORIES, CARRIERS, INCOTERMS, PO_STATUSES, SHIP_STATUSES, Snapshot

MAXROW = 1048576
NA = XlError("#N/A")

SHEETS = ["Suppliers", "Items", "Categories", "FX", "PO", "PO_Lines", "Shipments", "Invoices", "Payments", "Summary"]

COLS = {
    "Suppliers": ["Code", "Name_EN", "Name_Local", "Country", "Currency", "IBAN", "Phone", "Terms_Days"],
    "Items": ["Item_Code", "Name_EN", "Name_Local", "Category", "Unit", "GL_Account"],
    "Categories": ["Category", "Category_EN", "GL_Account", "Budget_AED"],
    "FX": ["Currency", "Rate_AED", "Unit", "Source"],
    "PO": ["PO_No", "PO_Date", "Supplier", "Status", "Buyer", "Incoterm", "Lines", "Total_AED"],
    "PO_Lines": ["PO_No", "Line_No", "Item_Code", "Supplier", "Quantity", "Unit_Price", "Currency", "Amount", "Rate",
                 "Amount_AED"],
    "Shipments": ["Ship_ID", "PO_No", "Carrier", "Ship_Date", "Delivery_Date", "Status", "Container", "Freight_AED"],
    "Invoices": ["Inv_No", "Inv_Date", "Supplier", "PO_No", "Currency", "Net", "VAT", "Total", "Rate", "Total_AED",
                 "Supplier_Ref"],
    "Payments": ["Entry_No", "Date", "Supplier", "Type", "Reference", "Debit_AED", "Credit_AED", "Balance_AED"],
    "Summary": ["Code", "Name", "Ordered_AED", "Invoiced_AED", "Paid_AED", "Open_Commitment_AED", "Payable_AED"],
}

VARIANTS: dict[str, dict] = {
    "en": {
        "file": "Purchases.xlsx", "rtl": False,
        "sheets": {k: k for k in SHEETS},
        "headers": {k: {c: (c if c != "Name_Local" else "Name_FA") for c in v} for k, v in COLS.items()},
        "po_status": {s: s for s in PO_STATUSES},
        "ship_status": {s: s for s in SHIP_STATUSES},
        "labels": {"title": "Purchases summary by supplier (AED) - demo data", "report_date": "Report date",
                   "selected_currency": "Selected currency", "rate": "Rate (AED)", "total": "Total",
                   "check": "Check: lines total minus summary total (must be 0)",
                   "in_selected": "Ordered total in selected currency", "freight_total": "Total freight (AED)"},
        "po_date": "serial", "inv_date": "serial", "digits": "latin",
    },
    "fa": {
        "file": "خرید.xlsx", "rtl": True,
        "sheets": {"Suppliers": "تامین‌کنندگان", "Items": "کالاها", "Categories": "دسته‌ها", "FX": "نرخ_ارز",
                   "PO": "سفارش‌ها", "PO_Lines": "اقلام_سفارش", "Shipments": "محموله‌ها", "Invoices": "فاکتورها",
                   "Payments": "پرداخت‌ها", "Summary": "خلاصه"},
        "headers": {
            "Suppliers": dict(zip(COLS["Suppliers"], ["کد", "نام_انگلیسی", "نام_فارسی", "کشور", "ارز", "شبا", "تلفن",
                                                      "مهلت_پرداخت"])),
            "Items": dict(zip(COLS["Items"], ["کد_کالا", "نام_انگلیسی", "نام_فارسی", "دسته", "واحد", "حساب_معین"])),
            "Categories": dict(zip(COLS["Categories"], ["دسته", "دسته_انگلیسی", "حساب_معین", "بودجه_درهم"])),
            "FX": dict(zip(COLS["FX"], ["ارز", "نرخ_درهم", "واحد", "منبع"])),
            "PO": dict(zip(COLS["PO"], ["شماره_سفارش", "تاریخ_سفارش", "تامین‌کننده", "وضعیت", "خریدار", "اینکوترم",
                                        "تعداد_اقلام", "جمع_درهم"])),
            "PO_Lines": dict(zip(COLS["PO_Lines"], ["شماره_سفارش", "ردیف", "کد_کالا", "تامین‌کننده", "تعداد",
                                                    "قیمت_واحد", "ارز", "مبلغ", "نرخ", "مبلغ_درهم"])),
            "Shipments": dict(zip(COLS["Shipments"], ["شناسه_محموله", "شماره_سفارش", "حمل‌کننده", "تاریخ_ارسال",
                                                      "تاریخ_تحویل", "وضعیت", "کانتینر", "کرایه_درهم"])),
            "Invoices": dict(zip(COLS["Invoices"], ["شماره_فاکتور", "تاریخ_فاکتور", "تامین‌کننده", "شماره_سفارش",
                                                    "ارز", "خالص", "مالیات", "جمع", "نرخ", "جمع_درهم",
                                                    "مرجع_فروشنده"])),
            "Payments": dict(zip(COLS["Payments"], ["شماره_سند", "تاریخ", "تامین‌کننده", "نوع", "مرجع",
                                                    "بدهکار_درهم", "بستانکار_درهم", "مانده_درهم"])),
            "Summary": dict(zip(COLS["Summary"], ["کد", "نام", "سفارش_درهم", "فاکتور_درهم", "پرداخت_درهم",
                                                  "تعهد_باز_درهم", "بدهی_درهم"])),
        },
        "po_status": dict(zip(PO_STATUSES, ["پیش‌نویس", "تأیید_شده", "سفارش_داده_شده", "ارسال_شده", "دریافت_شده",
                                            "بسته_شده", "لغو_شده"])),
        "ship_status": dict(zip(SHIP_STATUSES, ["رزرو", "در_راه", "گمرک", "تحویل_شده"])),
        "labels": {"title": "خلاصه خرید به تفکیک تامین‌کننده (درهم) - داده نمونه", "report_date": "تاریخ گزارش",
                   "selected_currency": "ارز انتخابی", "rate": "نرخ (درهم)", "total": "جمع کل",
                   "check": "کنترل: جمع اقلام منهای جمع خلاصه (باید صفر باشد)",
                   "in_selected": "جمع سفارش به ارز انتخابی", "freight_total": "جمع کرایه (درهم)"},
        "po_date": "jalali_fa_digits", "inv_date": "jalali_latin_digits", "digits": "fa",
    },
    "ar": {
        "file": "مشتريات.xlsx", "rtl": True,
        "sheets": {"Suppliers": "الموردون", "Items": "الأصناف", "Categories": "الفئات", "FX": "أسعار_الصرف",
                   "PO": "أوامر_الشراء", "PO_Lines": "بنود_الأوامر", "Shipments": "الشحنات", "Invoices": "الفواتير",
                   "Payments": "المدفوعات", "Summary": "الملخص"},
        "headers": {
            "Suppliers": dict(zip(COLS["Suppliers"], ["الرمز", "الاسم_الإنجليزي", "الاسم_العربي", "البلد", "العملة",
                                                      "الآيبان", "الهاتف", "مدة_السداد"])),
            "Items": dict(zip(COLS["Items"], ["رمز_الصنف", "الاسم_الإنجليزي", "الاسم_العربي", "الفئة", "الوحدة",
                                              "الحساب"])),
            "Categories": dict(zip(COLS["Categories"], ["الفئة", "الفئة_بالإنجليزية", "الحساب", "الميزانية_درهم"])),
            "FX": dict(zip(COLS["FX"], ["العملة", "السعر_درهم", "الوحدة", "المصدر"])),
            "PO": dict(zip(COLS["PO"], ["رقم_الأمر", "تاريخ_الأمر", "المورد", "الحالة", "المشتري", "شروط_التسليم",
                                        "عدد_البنود", "الإجمالي_درهم"])),
            "PO_Lines": dict(zip(COLS["PO_Lines"], ["رقم_الأمر", "البند", "رمز_الصنف", "المورد", "الكمية",
                                                    "سعر_الوحدة", "العملة", "المبلغ", "السعر", "المبلغ_درهم"])),
            "Shipments": dict(zip(COLS["Shipments"], ["رقم_الشحنة", "رقم_الأمر", "الناقل", "تاريخ_الشحن",
                                                      "تاريخ_التسليم", "الحالة", "الحاوية", "الشحن_درهم"])),
            "Invoices": dict(zip(COLS["Invoices"], ["رقم_الفاتورة", "تاريخ_الفاتورة", "المورد", "رقم_الأمر", "العملة",
                                                    "الصافي", "الضريبة", "الإجمالي", "السعر", "الإجمالي_درهم",
                                                    "مرجع_المورد"])),
            "Payments": dict(zip(COLS["Payments"], ["رقم_القيد", "التاريخ", "المورد", "النوع", "المرجع", "مدين_درهم",
                                                    "دائن_درهم", "الرصيد_درهم"])),
            "Summary": dict(zip(COLS["Summary"], ["الرمز", "الاسم", "الطلبات_درهم", "الفواتير_درهم",
                                                  "المدفوع_درهم", "الالتزام_المفتوح_درهم", "المستحق_درهم"])),
        },
        "po_status": dict(zip(PO_STATUSES, ["مسودة", "معتمد", "مطلوب", "مشحون", "مستلم", "مغلق", "ملغى"])),
        "ship_status": dict(zip(SHIP_STATUSES, ["محجوز", "في_الطريق", "في_الجمارك", "تم_التسليم"])),
        "labels": {"title": "ملخص المشتريات حسب المورد (درهم) - بيانات تجريبية", "report_date": "تاريخ التقرير",
                   "selected_currency": "العملة المختارة", "rate": "السعر (درهم)", "total": "الإجمالي",
                   "check": "تدقيق: إجمالي البنود ناقص إجمالي الملخص (يجب أن يكون صفرا)",
                   "in_selected": "إجمالي الطلبات بالعملة المختارة", "freight_total": "إجمالي الشحن (درهم)"},
        "po_date": "hijri_ar_digits", "inv_date": "hijri_latin_digits", "digits": "ar",
    },
}


# ------------------------------------------------------------------ cell records

@dataclass(frozen=True)
class Ref:
    wb: str          # file name
    sheet: str       # sheet key (canonical); for external workbooks the canonical key too
    r1: int
    c1: int
    r2: int
    c2: int
    via: str = ""    # the reference as written in the formula
    dynamic: bool = False

    def contains(self, wb: str, sheet: str, r: int, c: int) -> bool:
        return wb == self.wb and sheet == self.sheet and self.r1 <= r <= self.r2 and self.c1 <= c <= self.c2

    def a1(self) -> str:
        if self.r1 == 1 and self.r2 == MAXROW:
            a, b = col_letter(self.c1), col_letter(self.c2)
            return f"{a}:{b}"
        a, b = ref(self.r1, self.c1), ref(self.r2, self.c2)
        return a if a == b else f"{a}:{b}"


@dataclass
class CellRec:
    value: Any
    formula: str | None = None
    prec: list = field(default_factory=list)
    region: str | None = None
    style: int = 0
    inline: bool = False


@dataclass
class TableInfo:
    name: str            # table object name or region id
    sheet: str
    first_row: int       # header row
    last_row: int        # last data row
    columns: list        # canonical column keys
    object: bool         # Excel table object
    key: list            # canonical key columns


class Book:
    def __init__(self, file: str, variant: str) -> None:
        self.file = file
        self.variant = variant
        self.v = VARIANTS[variant] if variant in VARIANTS else None
        self.cells: dict[tuple[str, int, int], CellRec] = {}
        self.tables: dict[str, TableInfo] = {}
        self.regions: dict[str, dict] = {}
        self.wb = Workbook()
        self.wb.title = file
        self.sheet_order: list[str] = []
        self.display: dict[str, str] = {}
        self.rtl: dict[str, bool] = {}
        self.extra: dict[str, Any] = {}

    # writing
    def put(self, sk: str, r: int, c: int, value: Any, style: int = 0, formula: str | None = None,
            prec: list | None = None, region: str | None = None) -> None:
        self.cells[(sk, r, c)] = CellRec(value, formula, prec or [], region, style)

    def get(self, sk: str, r: int, c: int) -> Any:
        rec = self.cells.get((sk, r, c))
        return None if rec is None else rec.value

    def R(self, sk: str, a1: str, via: str | None = None, wb: str | None = None, dynamic: bool = False) -> Ref:
        """Ref from A1 text such as 'B2', 'B2:B9' or 'J:J' on sheet key sk."""
        from ooxml import parse_ref, col_index
        parts = a1.replace("$", "").split(":")
        if len(parts) == 2 and parts[0].isalpha():
            c1, c2 = col_index(parts[0]), col_index(parts[1])
            r1, r2 = 1, MAXROW
        else:
            r1, c1 = parse_ref(parts[0])
            r2, c2 = parse_ref(parts[-1])
        return Ref(wb or self.file, sk, r1, c1, r2, c2, via if via is not None else a1, dynamic)

    def region(self, rid: str, sk: str, col: int, kind: str, description: str, shared: bool = True) -> None:
        self.regions[rid] = {"sheet": sk, "col": col, "kind": kind, "description": description, "shared": shared}

    # emission
    def emit(self) -> Workbook:
        for sk in self.sheet_order:
            ws = self.wb.add_sheet(self.display[sk], rtl=self.rtl.get(sk, False))
            ws.cells.clear()
            self.extra.setdefault("ws", {})[sk] = ws
        si_counter = 0
        by_region: dict[str, list[tuple[int, int]]] = {}
        for (sk, r, c), rec in self.cells.items():
            # Formulas with external-workbook references ([1]Sheet!A1) are written one per cell, as Excel
            # does: LibreOffice 26.2 cannot read a shared formula holding an external reference (#REF!).
            if (rec.region and rec.formula is not None and self.regions[rec.region]["shared"]
                    and not re.search(r"\[\d+\]", rec.formula)):
                by_region.setdefault(rec.region, []).append((r, c))
        shared_info: dict[tuple[str, int, int], tuple[int, str | None]] = {}
        for rid in sorted(by_region):
            sk = self.regions[rid]["sheet"]
            rows = sorted(by_region[rid])
            runs: list[list[tuple[int, int]]] = []
            for rc in rows:
                if runs and rc[1] == runs[-1][-1][1] and rc[0] == runs[-1][-1][0] + 1:
                    runs[-1].append(rc)
                else:
                    runs.append([rc])
            for run in runs:
                if len(run) == 1:
                    continue
                si = self.wb.next_shared_si()
                si_counter += 1
                rng = f"{ref(*run[0])}:{ref(*run[-1])}"
                for i, rc in enumerate(run):
                    shared_info[(sk, rc[0], rc[1])] = (si, rng if i == 0 else None)
        for (sk, r, c) in sorted(self.cells, key=lambda k: (self.sheet_order.index(k[0]), k[1], k[2])):
            rec = self.cells[(sk, r, c)]
            ws = self.extra["ws"][sk]
            si = shared_info.get((sk, r, c))
            if si:
                ws.set_rc(r, c, rec.value, rec.formula, rec.style, shared_si=si[0], shared_ref=si[1])
            else:
                ws.set_rc(r, c, rec.value, rec.formula, rec.style, inline=rec.inline)
        return self.wb

    def ws(self, sk: str):
        return self.extra["ws"][sk]


def fmt_date(d: dt.date, mode: str):
    """Value as stored for a date column in a given mode."""
    if mode == "serial":
        return serial(d)
    if mode == "jalali_fa_digits":
        return jalali_text(d, "fa")
    if mode == "jalali_latin_digits":
        return jalali_text(d, "latin")
    if mode == "hijri_ar_digits":
        return hijri_text(d, "ar")
    if mode == "hijri_latin_digits":
        return hijri_text(d, "latin")
    raise ValueError(mode)


def digits(s: str, mode: str) -> str:
    return to_fa(s) if mode == "fa" else to_ar(s) if mode == "ar" else s


# ------------------------------------------------------------------ Purchases workbook

def build_purchases(snap: Snapshot, variant: str = "en") -> Book:
    V = VARIANTS[variant]
    book = Book(V["file"], variant)
    wb = book.wb
    st = wb.styles
    H = st.get(bold=True, fill="FFD9E1F2", font="Tahoma" if V["rtl"] else "Calibri")
    DATE = st.get("yyyy-mm-dd")
    MONEY = st.get("#,##0.00")
    INT = st.get("#,##0")
    RATE = st.get("0.0000000")
    TXT = st.get("@")
    TITLE = st.get(bold=True)
    sheets_present = SHEETS
    book.sheet_order = list(sheets_present)
    book.display = dict(V["sheets"])
    book.rtl = {sk: V["rtl"] for sk in SHEETS}
    q = {sk: quote_sheet(V["sheets"][sk]) for sk in SHEETS}   # quoted names for formulas
    hd = V["headers"]
    cols = {k: list(v) for k, v in COLS.items()}
    if not snap.incoterm:
        cols["PO"].remove("Incoterm")
    CI = {sk: {c: i + 1 for i, c in enumerate(cs)} for sk, cs in cols.items()}
    L = {sk: {c: col_letter(i) for c, i in m.items()} for sk, m in CI.items()}
    book.extra["cols"] = cols
    book.extra["ci"] = CI
    book.extra["q"] = q

    def headers(sk: str) -> None:
        for c, name in enumerate(cols[sk]):
            book.put(sk, 1, c + 1, hd[sk][name], H)

    def tname(sk: str, col: str) -> str:
        return hd[sk][col]

    rates = {c: r for c, r, _ in snap.fx}

    # Suppliers ---------------------------------------------------------
    sk = "Suppliers"
    headers(sk)
    for i, s in enumerate(snap.suppliers):
        r = i + 2
        local = s.name_fa if variant in ("en", "fa") else s.name_ar
        row = [s.code, s.name_en, local, s.country, s.currency, s.iban, digits(s.phone, V["digits"]), s.terms]
        for c, v in enumerate(row):
            book.put(sk, r, c + 1, v, TXT if cols[sk][c] in ("IBAN", "Phone") else 0)
    n_sup = len(snap.suppliers)
    book.tables["Suppliers"] = TableInfo("Suppliers", sk, 1, n_sup + 1, cols[sk], False, ["Code"])
    wb.define_name("SupplierCodes", f"{q[sk]}!$A$2:$A${n_sup + 1}")

    # Categories --------------------------------------------------------
    sk = "Categories"
    headers(sk)
    for i, (kfa, kar, en, gl, budget) in enumerate(CATEGORIES):
        r = i + 2
        key = kar if variant == "ar" else kfa
        for c, v in enumerate([key, en, gl, budget]):
            book.put(sk, r, c + 1, v, MONEY if c == 3 else 0)
    n_cat = len(CATEGORIES)
    book.tables["Categories"] = TableInfo("Categories", sk, 1, n_cat + 1, cols[sk], False, ["Category"])
    cat_gl = {(CATEGORIES[i][1] if variant == "ar" else CATEGORIES[i][0]): CATEGORIES[i][3] for i in range(n_cat)}

    # Items -------------------------------------------------------------
    sk = "Items"
    headers(sk)
    book.region("Items.GL_Account", sk, CI[sk]["GL_Account"], "lookup", "VLOOKUP of Category into Categories")
    for i, it in enumerate(snap.items):
        r = i + 2
        local = it.name_fa if variant in ("en", "fa") else it.name_ar
        cat_text = it.cat_text_ar if variant == "ar" else it.cat_text_fa
        for c, v in enumerate([it.code, it.name_en, local, cat_text, it.unit]):
            book.put(sk, r, c + 1, v)
        gl = cat_gl.get(cat_text, NA)
        f = f"VLOOKUP(D{r},{q['Categories']}!$A$2:$C${n_cat + 1},3,FALSE)"
        book.put(sk, r, 6, gl, 0, f, [book.R(sk, f"D{r}"), book.R("Categories", f"A2:C{n_cat + 1}",
                                                                   f"{q['Categories']}!$A$2:$C${n_cat + 1}")],
                 "Items.GL_Account")
    n_items = len(snap.items)
    book.tables["Items"] = TableInfo("Items", sk, 1, n_items + 1, cols[sk], False, ["Item_Code"])

    # FX (table object tblFX) ---------------------------------------------
    sk = "FX"
    headers(sk)
    for i, (cur, rate, unit) in enumerate(snap.fx):
        r = i + 2
        book.put(sk, r, 1, cur)
        book.put(sk, r, 2, rate, RATE)
        book.put(sk, r, 3, unit)
        book.put(sk, r, 4, "Treasury desk (demo)" if variant == "en" else
                 ("میز خزانه (نمونه)" if variant == "fa" else "مكتب الخزينة (تجريبي)"))
    n_fx = len(snap.fx)
    book.tables["tblFX"] = TableInfo("tblFX", sk, 1, n_fx + 1, cols[sk], True, ["Currency"])

    # PO_Lines (table object tblLines) ------------------------------------
    sk = "PO_Lines"
    headers(sk)
    ci = CI[sk]
    lines = snap.lines
    n_lines = len(lines)
    last_line_row = n_lines + 1
    fx_cur_rng = book.R("FX", f"A2:A{n_fx + 1}", f"tblFX[{tname('FX', 'Currency')}]")
    fx_rate_rng = book.R("FX", f"B2:B{n_fx + 1}", f"tblFX[{tname('FX', 'Rate_AED')}]")
    lc = L[sk]
    f_rate = (f"_xlfn.XLOOKUP(tblLines[[#This Row],[{tname(sk, 'Currency')}]],"
              f"tblFX[{tname('FX', 'Currency')}],tblFX[{tname('FX', 'Rate_AED')}])")
    book.region("PO_Lines.Amount", sk, ci["Amount"], "arithmetic", "Quantity x Unit_Price")
    book.region("PO_Lines.Rate", sk, ci["Rate"], "lookup", "XLOOKUP of Currency into tblFX")
    book.region("PO_Lines.Amount_AED", sk, ci["Amount_AED"], "arithmetic", "Amount x Rate")
    line_vals = []
    for i, l in enumerate(lines):
        r = i + 2
        vals = [l.po, l.line_no, l.item, l.supplier, l.qty, l.price, l.currency]
        for c, v in enumerate(vals):
            style = MONEY if c == 5 and l.currency not in ("IRR", "IRT") else INT if c == 5 else 0
            book.put(sk, r, c + 1, v, style)
        amount = l.qty * l.price
        book.put(sk, r, ci["Amount"], amount, MONEY, f"{lc['Quantity']}{r}*{lc['Unit_Price']}{r}",
                 [book.R(sk, f"{lc['Quantity']}{r}"), book.R(sk, f"{lc['Unit_Price']}{r}")], "PO_Lines.Amount")
        rate = rates.get(l.currency, NA)
        book.put(sk, r, ci["Rate"], rate, RATE, f_rate,
                 [book.R(sk, f"{lc['Currency']}{r}", f"tblLines[[#This Row],[{tname(sk, 'Currency')}]]"),
                  fx_cur_rng, fx_rate_rng], "PO_Lines.Rate")
        if l.hardcoded_aed is not None:
            aed = l.hardcoded_aed
            book.put(sk, r, ci["Amount_AED"], aed, MONEY)
        else:
            aed = amount * rate if not isinstance(rate, XlError) else NA
            book.put(sk, r, ci["Amount_AED"], aed, MONEY, f"{lc['Amount']}{r}*{lc['Rate']}{r}",
                     [book.R(sk, f"{lc['Amount']}{r}"), book.R(sk, f"{lc['Rate']}{r}")], "PO_Lines.Amount_AED")
        line_vals.append((l, amount, rate, aed))
    book.tables["tblLines"] = TableInfo("tblLines", sk, 1, last_line_row, cols[sk], True, ["PO_No", "Line_No"])
    book.extra["line_vals"] = line_vals

    def lines_col(col: str) -> Ref:
        return book.R("PO_Lines", f"{lc[col]}2:{lc[col]}{last_line_row}", f"tblLines[{tname('PO_Lines', col)}]")

    # PO (table object tblPO) ---------------------------------------------
    sk = "PO"
    headers(sk)
    ci = CI[sk]
    pc = L[sk]
    f_lines = (f"COUNTIFS(tblLines[{tname('PO_Lines', 'PO_No')}],tblPO[[#This Row],[{tname(sk, 'PO_No')}]])")
    f_total = (f"SUMIFS(tblLines[{tname('PO_Lines', 'Amount_AED')}],tblLines[{tname('PO_Lines', 'PO_No')}],"
               f"tblPO[[#This Row],[{tname(sk, 'PO_No')}]])")
    book.region("PO.Lines", sk, ci["Lines"], "aggregate", "COUNTIFS of the PO's lines")
    book.region("PO.Total_AED", sk, ci["Total_AED"], "aggregate", "SUMIFS of the PO's line amounts in AED")
    lines_by_po: dict[str, list] = {}
    for l, amount, rate, aed in line_vals:
        lines_by_po.setdefault(l.po, []).append((l, amount, aed))
    for i, (po, status) in enumerate(snap.pos):
        r = i + 2
        book.put(sk, r, ci["PO_No"], po.no)
        dv = fmt_date(po.date, V["po_date"] if variant != "en" else "serial")
        book.put(sk, r, ci["PO_Date"], dv, DATE if isinstance(dv, int) else TXT)
        book.put(sk, r, ci["Supplier"], po.supplier)
        book.put(sk, r, ci["Status"], V["po_status"][status])
        book.put(sk, r, ci["Buyer"], po.buyer)
        if snap.incoterm:
            book.put(sk, r, ci["Incoterm"], po.incoterm)
        ls = lines_by_po.get(po.no, [])
        book.put(sk, r, ci["Lines"], len(ls), 0, f_lines,
                 [lines_col("PO_No"), book.R(sk, f"{pc['PO_No']}{r}", f"tblPO[[#This Row],[{tname(sk, 'PO_No')}]]")],
                 "PO.Lines")
        tot = _sum(a for _l, _a, a in ls)
        book.put(sk, r, ci["Total_AED"], tot, MONEY, f_total,
                 [lines_col("Amount_AED"), lines_col("PO_No"),
                  book.R(sk, f"{pc['PO_No']}{r}", f"tblPO[[#This Row],[{tname(sk, 'PO_No')}]]")], "PO.Total_AED")
    n_po = len(snap.pos)
    book.tables["tblPO"] = TableInfo("tblPO", sk, 1, n_po + 1, cols[sk], True, ["PO_No"])

    # Shipments -----------------------------------------------------------
    sk = "Shipments"
    headers(sk)
    ci = CI[sk]
    sc = L[sk]
    for i, (s, status, deliv) in enumerate(snap.shipments):
        r = i + 2
        book.put(sk, r, 1, s.id)
        book.put(sk, r, 2, s.po)
        book.put(sk, r, 3, s.carrier)
        book.put(sk, r, 4, serial(s.ship), DATE)
        if deliv is not None:
            book.put(sk, r, 5, serial(deliv), DATE)
        book.put(sk, r, 6, V["ship_status"][status])
        book.put(sk, r, 7, s.container)
        book.put(sk, r, 8, s.freight, MONEY)
    n_sh = len(snap.shipments)
    last_sh = n_sh + 1
    book.tables["Shipments"] = TableInfo("Shipments", sk, 1, last_sh, cols[sk], False, ["Ship_ID"])
    # the seeded short range: misses the last shipment row
    book.put(sk, 1, 10, V["labels"]["freight_total"], H)
    short_end = getattr(snap, "freight_sum_end", None) or last_sh - 1   # formula text is fixed once written
    book.extra["freight_sum_end"] = short_end
    book.put(sk, 1, 11, _sum(s.freight for s, _st, _d in snap.shipments[:short_end - 1]), MONEY,
             f"SUM(H2:H{short_end})", [book.R(sk, f"H2:H{short_end}")], "Shipments.FreightTotal")
    book.region("Shipments.FreightTotal", sk, 11, "aggregate", "SUM of Freight_AED (seeded: misses last row)", False)

    # Invoices ------------------------------------------------------------
    sk = "Invoices"
    headers(sk)
    ci = CI[sk]
    ic = L[sk]
    book.region("Invoices.Rate", sk, ci["Rate"], "lookup", "XLOOKUP of Currency into FX (A1 ranges)")
    book.region("Invoices.Total_AED", sk, ci["Total_AED"], "arithmetic", "Total x Rate")
    inv_rows = []
    for i, v in enumerate(snap.invoices):
        r = i + 2
        book.put(sk, r, 1, v.no)
        dv = fmt_date(v.date, V["inv_date"]) if variant != "en" else serial(v.date)
        book.put(sk, r, 2, dv, DATE if isinstance(dv, int) else TXT)
        book.put(sk, r, 3, v.supplier)
        book.put(sk, r, 4, v.po)
        book.put(sk, r, 5, v.currency)
        mstyle = INT if v.currency in ("IRR", "IRT") else MONEY
        book.put(sk, r, 6, v.net, mstyle)
        book.put(sk, r, 7, v.vat, mstyle)
        book.put(sk, r, 8, v.total, mstyle)
        rate = rates.get(v.currency, NA)
        f = f"_xlfn.XLOOKUP(E{r},{q['FX']}!$A$2:$A${n_fx + 1},{q['FX']}!$B$2:$B${n_fx + 1})"
        book.put(sk, r, 9, rate, RATE, f, [book.R(sk, f"E{r}"),
                                           book.R("FX", f"A2:A{n_fx + 1}", f"{q['FX']}!$A$2:$A${n_fx + 1}"),
                                           book.R("FX", f"B2:B{n_fx + 1}", f"{q['FX']}!$B$2:$B${n_fx + 1}")],
                 "Invoices.Rate")
        tot_aed = v.total * rate if not isinstance(rate, XlError) else NA
        book.put(sk, r, 10, tot_aed, MONEY, f"H{r}*I{r}", [book.R(sk, f"H{r}"), book.R(sk, f"I{r}")],
                 "Invoices.Total_AED")
        sup_script = "fa" if v.supplier in _iranian(snap) else "ar"
        if variant == "en":
            ref_txt = f"REF-{v.ref_digits}"
        elif variant == "fa":
            ref_txt = "مرجع-" + (to_fa(v.ref_digits) if sup_script == "fa" else to_ar(v.ref_digits))
        else:
            ref_txt = "مرجع-" + (to_ar(v.ref_digits) if sup_script == "ar" else to_fa(v.ref_digits))
        book.put(sk, r, 11, ref_txt, TXT)
        inv_rows.append((v, tot_aed))
    n_inv = len(snap.invoices)
    book.tables["Invoices"] = TableInfo("Invoices", sk, 1, n_inv + 1, cols[sk], False, ["Inv_No"])

    # Payments (supplier ledger) -----------------------------------------
    sk = "Payments"
    headers(sk)
    book.region("Payments.Debit_AED", sk, 6, "lookup", "INDEX/MATCH of the invoice's Total_AED for INV rows")
    book.region("Payments.Balance_AED", sk, 8, "running_balance", "previous balance of same supplier + debit - credit")
    first_total = {}
    for v, aed in inv_rows:
        first_total.setdefault(v.no, aed)
    prev_sup, prev_bal = None, 0.0
    qi = q["Invoices"]
    for i, e in enumerate(snap.entries):
        r = i + 2
        book.put(sk, r, 1, e.no)
        book.put(sk, r, 2, serial(e.date), DATE)
        book.put(sk, r, 3, e.supplier)
        book.put(sk, r, 4, e.type)
        book.put(sk, r, 5, e.reference)
        debit = first_total.get(e.reference, NA) if e.type == "INV" else 0
        f = f'IF(D{r}="INV",INDEX({qi}!$J:$J,MATCH(E{r},{qi}!$A:$A,0)),0)'
        book.put(sk, r, 6, debit, MONEY, f, [book.R(sk, f"D{r}"), book.R(sk, f"E{r}"),
                                             book.R("Invoices", "J:J", f"{qi}!$J:$J"),
                                             book.R("Invoices", "A:A", f"{qi}!$A:$A")], "Payments.Debit_AED")
        book.put(sk, r, 7, e.credit, MONEY)
        same = prev_sup == e.supplier
        bal = (prev_bal if same else 0.0) + (debit if not isinstance(debit, XlError) else 0) - e.credit
        book.put(sk, r, 8, bal, MONEY, f"IF(C{r}=C{r - 1},H{r - 1},0)+F{r}-G{r}",
                 [book.R(sk, f"C{r}"), book.R(sk, f"C{r - 1}"), book.R(sk, f"H{r - 1}"), book.R(sk, f"F{r}"),
                  book.R(sk, f"G{r}")], "Payments.Balance_AED")
        prev_sup, prev_bal = e.supplier, bal
    n_ent = len(snap.entries)
    book.tables["Payments"] = TableInfo("Payments", sk, 1, n_ent + 1, cols[sk], False, ["Entry_No"])

    # Summary -------------------------------------------------------------
    sk = "Summary"
    lab = V["labels"]
    book.put(sk, 1, 1, lab["title"], TITLE)
    book.put(sk, 2, 1, lab["report_date"])
    book.put(sk, 2, 2, serial(snap.as_of), DATE)
    book.put(sk, 3, 1, lab["selected_currency"])
    book.put(sk, 3, 2, "USD")
    fx_q = q["FX"]
    sel_rate = rates["USD"]
    book.put(sk, 3, 3, sel_rate, RATE, f'INDIRECT("{fx_q}!B"&MATCH(B3,{fx_q}!$A$1:$A$10,0))',
             [book.R(sk, "B3"), book.R("FX", "A1:A10", f"{fx_q}!$A$1:$A$10"),
              book.R("FX", "B1:B10", "INDIRECT target (possible reach)", dynamic=True)], "Summary.SelectedRate")
    book.region("Summary.SelectedRate", sk, 3, "dynamic", "INDIRECT into FX column B", False)
    book.put(sk, 3, 4, lab["rate"])
    for c, name in enumerate(cols["Summary"]):
        book.put(sk, 4, c + 1, hd["Summary"][name], H)
    first, last = 5, 4 + n_sup
    q_sup = q["Suppliers"]
    name_col = "B" if variant == "en" else "C"
    for name, desc in (("Name", "INDEX/MATCH of supplier name"), ("Ordered_AED", "SUMIFS over tblLines"),
                       ("Invoiced_AED", "SUMIFS over Invoices (whole columns)"),
                       ("Paid_AED", "SUMIFS over Payments (whole columns)"),
                       ("Open_Commitment_AED", "Ordered - Paid"), ("Payable_AED", "Invoiced - Paid")):
        book.region(f"Summary.{name}", sk, CI["Summary"][name], "aggregate", desc)
    sums = {"C": 0.0, "D": 0.0, "E": 0.0, "F": 0.0, "G": 0.0}
    qp = q["Payments"]
    sup_name = {s.code: (s.name_en if variant == "en" else s.name_fa if variant == "fa" else s.name_ar)
                for s in snap.suppliers}
    per_sup = {}
    for i, s in enumerate(snap.suppliers):
        r = first + i
        book.put(sk, r, 1, s.code)
        book.put(sk, r, 2, sup_name[s.code], 0,
                 f"INDEX({q_sup}!${name_col}$2:${name_col}${n_sup + 1},MATCH($A{r},{q_sup}!$A$2:$A${n_sup + 1},0))",
                 [book.R("Suppliers", f"{name_col}2:{name_col}{n_sup + 1}",
                         f"{q_sup}!${name_col}$2:${name_col}${n_sup + 1}"),
                  book.R(sk, f"A{r}", f"$A{r}"),
                  book.R("Suppliers", f"A2:A{n_sup + 1}", f"{q_sup}!$A$2:$A${n_sup + 1}")], "Summary.Name")
        ordered = _sum(aed for l, _a, _r, aed in line_vals if l.supplier == s.code)
        invoiced = _sum(aed for v, aed in inv_rows if v.supplier == s.code)
        paid = _sum(e.credit for e in snap.entries if e.supplier == s.code)
        open_c = ordered - paid
        payable = invoiced - paid
        per_sup[s.code] = (ordered, invoiced, paid, open_c, payable)
        book.put(sk, r, 3, ordered, MONEY,
                 f"SUMIFS(tblLines[{tname('PO_Lines', 'Amount_AED')}],tblLines[{tname('PO_Lines', 'Supplier')}],$A{r})",
                 [lines_col("Amount_AED"), lines_col("Supplier"), book.R(sk, f"A{r}", f"$A{r}")], "Summary.Ordered_AED")
        book.put(sk, r, 4, invoiced, MONEY, f"SUMIFS({qi}!$J:$J,{qi}!$C:$C,$A{r})",
                 [book.R("Invoices", "J:J", f"{qi}!$J:$J"), book.R("Invoices", "C:C", f"{qi}!$C:$C"),
                  book.R(sk, f"A{r}", f"$A{r}")], "Summary.Invoiced_AED")
        book.put(sk, r, 5, paid, MONEY, f"SUMIFS({qp}!$G:$G,{qp}!$C:$C,$A{r})",
                 [book.R("Payments", "G:G", f"{qp}!$G:$G"), book.R("Payments", "C:C", f"{qp}!$C:$C"),
                  book.R(sk, f"A{r}", f"$A{r}")], "Summary.Paid_AED")
        book.put(sk, r, 6, open_c, MONEY, f"C{r}-E{r}", [book.R(sk, f"C{r}"), book.R(sk, f"E{r}")],
                 "Summary.Open_Commitment_AED")
        book.put(sk, r, 7, payable, MONEY, f"D{r}-E{r}", [book.R(sk, f"D{r}"), book.R(sk, f"E{r}")],
                 "Summary.Payable_AED")
        for k, v in zip("CDEFG", (ordered, invoiced, paid, open_c, payable)):
            sums[k] += 0.0  # placeholder; totals computed below in row order
    tot_row = last + 1
    book.put(sk, tot_row, 1, lab["total"], H)
    totals = {}
    for k in "CDEFG":
        col = " CDEFG".index(k) + 2
        tv = _sum(book.get(sk, r, col) for r in range(first, last + 1))
        totals[k] = tv
        book.put(sk, tot_row, col, tv, MONEY, f"SUM({k}{first}:{k}{last})", [book.R(sk, f"{k}{first}:{k}{last}")],
                 f"Summary.Total_{k}")
        book.region(f"Summary.Total_{k}", sk, col, "aggregate", f"SUM of column {k}", False)
    wb.define_name("OrderedTotal", f"{q[sk]}!$C${tot_row}")
    wb.define_name("ReportDate", f"{q[sk]}!$B$2")
    wb.define_name("SelectedCurrency", f"{q[sk]}!$B$3")
    wb.define_name("VATRate", "0.05")
    chk_row = tot_row + 2
    book.put(sk, chk_row, 2, lab["check"])
    all_lines = _sum(aed for _l, _a, _r, aed in line_vals)
    chk = round(all_lines - totals["C"], 2)
    book.put(sk, chk_row, 3, chk, MONEY, f"ROUND(SUM(tblLines[{tname('PO_Lines', 'Amount_AED')}])-OrderedTotal,2)",
             [lines_col("Amount_AED"), book.R(sk, f"C{tot_row}", "OrderedTotal")], "Summary.Check")
    book.region("Summary.Check", sk, 3, "check_cell", "lines total minus summary total", False)
    sel_row = chk_row + 1
    book.put(sk, sel_row, 2, lab["in_selected"])
    book.put(sk, sel_row, 3, totals["C"] / sel_rate, MONEY, f"C{tot_row}/C3",
             [book.R(sk, f"C{tot_row}"), book.R(sk, "C3")], "Summary.InSelected")
    book.region("Summary.InSelected", sk, 3, "arithmetic", "ordered total / selected rate", False)
    book.tables["Summary"] = TableInfo("Summary", sk, 4, last, cols["Summary"], False, ["Code"])
    book.extra.update(dict(per_sup=per_sup, totals=totals, tot_row=tot_row, chk_row=chk_row, sel_row=sel_row,
                           inv_rows=inv_rows, n_fx=n_fx, last_line_row=last_line_row, n_po=n_po, n_sh=n_sh,
                           n_inv=n_inv, n_ent=n_ent))

    # emit the package --------------------------------------------------
    book.emit()
    ws_lines = book.ws("PO_Lines")
    ws_lines.add_table(Table("tblLines", f"A1:J{last_line_row}", [
        TableColumn(hd["PO_Lines"][c], formula=(
            f"{lc['Quantity']}2*{lc['Unit_Price']}2" if c == "Amount" else f_rate if c == "Rate" else
            f"{lc['Amount']}2*{lc['Rate']}2" if c == "Amount_AED" else None)) for c in cols["PO_Lines"]]))
    ws_po = book.ws("PO")
    ws_po.add_table(Table("tblPO", f"A1:{col_letter(len(cols['PO']))}{n_po + 1}", [
        TableColumn(hd["PO"][c], formula=(f_lines if c == "Lines" else f_total if c == "Total_AED" else None))
        for c in cols["PO"]], style="TableStyleMedium9"))
    book.ws("FX").add_table(Table("tblFX", f"A1:D{n_fx + 1}", [TableColumn(hd["FX"][c]) for c in cols["FX"]],
                                  style="TableStyleLight9"))
    # validations, formats, views
    ws_po.add_validation(f"{pc['Supplier']}2:{pc['Supplier']}{n_po + 200}", "list", "SupplierCodes",
                         error="Unknown supplier code")
    ws_po.add_validation(f"{pc['Status']}2:{pc['Status']}{n_po + 200}", "list",
                         '"' + ",".join(V["po_status"][s] for s in PO_STATUSES) + '"')
    if snap.incoterm:
        ws_po.add_validation(f"{pc['Incoterm']}2:{pc['Incoterm']}{n_po + 200}", "list",
                             '"' + ",".join(INCOTERMS) + '"')
    ws_lines.add_validation(f"G2:G{last_line_row + 500}", "list", '"' + ",".join(c for c, _r, _u in snap.fx) + '"')
    book.ws("Shipments").add_validation(f"F2:F{last_sh + 200}", "list",
                                        '"' + ",".join(V["ship_status"][s] for s in SHIP_STATUSES) + '"')
    red = wb.styles.dxf(font_color="FF9C0006", fill="FFFFC7CE")
    book.ws("Summary").cond_formats.append(
        f'<conditionalFormatting sqref="C{chk_row}"><cfRule type="cellIs" dxfId="{red}" priority="1" '
        'operator="notEqual"><formula>0</formula></cfRule></conditionalFormatting>')
    for skk in ("PO", "PO_Lines", "Shipments", "Invoices", "Payments", "Items", "Suppliers"):
        book.ws(skk).freeze = "A2"
    for skk, widths in (("Suppliers", {2: 34, 3: 34, 6: 30}), ("Items", {2: 22, 3: 26, 4: 16}),
                        ("Summary", {1: 12, 2: 34, 3: 16, 4: 16, 5: 16, 6: 20, 7: 16})):
        book.ws(skk).col_widths.update(widths)
    return book


def _sum(it) -> float:
    total = 0.0
    for v in it:
        if isinstance(v, XlError) or v is None:
            continue
        total += v
    return total


def _iranian(snap: Snapshot) -> set:
    return {s.code for s in snap.suppliers if s.country == "IR"}


# ------------------------------------------------------------------ Logistics workbook

LOG_SHEETS = ["Carriers", "Freight", "Dashboard"]


def build_logistics(purch: Book, snap: Snapshot, bounds: dict | None = None) -> Book:
    """Logistics.xlsx reads Purchases.xlsx through one external link ([1]).

    `bounds` fixes the external range ends (from the base version) when Purchases changes but
    Logistics itself is not edited: its formulas keep their ranges, only values move."""
    P = "Purchases.xlsx"
    book = Book("Logistics.xlsx", "en")
    wb = book.wb
    st = wb.styles
    H = st.get(bold=True, fill="FFE2EFDA")
    MONEY = st.get("#,##0.00")
    book.sheet_order = list(LOG_SHEETS)
    book.display = {k: k for k in LOG_SHEETS}
    bd = bounds or {}
    sk = "Carriers"
    for c, h in enumerate(["Code", "Name_EN", "Name_FA", "Mode"]):
        book.put(sk, 1, c + 1, h, H)
    for i, row in enumerate(CARRIERS):
        for c, v in enumerate(row):
            book.put(sk, i + 2, c + 1, v)
    book.tables["Carriers"] = TableInfo("Carriers", sk, 1, len(CARRIERS) + 1, ["Code", "Name_EN", "Name_FA", "Mode"],
                                        False, ["Code"])
    n_po = bd.get("n_po", purch.extra["n_po"])
    last_line = bd.get("last_line_row", purch.extra["last_line_row"])
    n_sh = bd.get("n_sh", purch.extra["n_sh"])
    tot_row = purch.extra["tot_row"]
    book.extra["bounds"] = {"n_po": n_po, "last_line_row": last_line, "n_sh": n_sh}
    ext_cells: dict[str, dict[str, Any]] = {"PO": {}, "PO_Lines": {}, "Shipments": {}, "Summary": {}}
    for r in range(2, n_po + 2):
        ext_cells["PO"][f"A{r}"] = purch.get("PO", r, 1)
        ext_cells["PO"][f"C{r}"] = purch.get("PO", r, 3)
    for r in range(2, last_line + 1):
        ext_cells["PO_Lines"][f"A{r}"] = purch.get("PO_Lines", r, 1)
        ext_cells["PO_Lines"][f"J{r}"] = purch.get("PO_Lines", r, 10)
    for r in range(2, n_sh + 2):
        ext_cells["Shipments"][f"A{r}"] = purch.get("Shipments", r, 1)
        ext_cells["Shipments"][f"H{r}"] = purch.get("Shipments", r, 8)
    ext_cells["Summary"][f"C{tot_row}"] = purch.get("Summary", tot_row, 3)
    wb.add_external_link("Purchases.xlsx", list(SHEETS), ext_cells)
    sk = "Freight"
    heads = ["Ship_ID", "PO_No", "Supplier", "PO_Value_AED", "Carrier", "Freight_AED", "Customs_AED",
             "Landed_Cost_AED"]
    for c, h in enumerate(heads):
        book.put(sk, 1, c + 1, h, H)
    for rid, col, kind, desc in (("Freight.Supplier", 3, "lookup", "INDEX/MATCH into [1]PO (external)"),
                                 ("Freight.PO_Value_AED", 4, "aggregate", "SUMPRODUCT over [1]PO_Lines (external)"),
                                 ("Freight.Freight_AED", 6, "lookup", "INDEX/MATCH into [1]Shipments (external)"),
                                 ("Freight.Landed_Cost_AED", 8, "arithmetic", "PO value + freight + customs")):
        book.region(rid, sk, col, kind, desc)
    po_sup = {purch.get("PO", r, 1): purch.get("PO", r, 3) for r in range(2, n_po + 2)}
    line_aed: dict[str, float] = {}
    for r in range(2, last_line + 1):
        v = purch.get("PO_Lines", r, 10)
        po = purch.get("PO_Lines", r, 1)
        line_aed[po] = line_aed.get(po, 0.0) + (0.0 if isinstance(v, XlError) else v)
    ship_freight = {purch.get("Shipments", r, 1): purch.get("Shipments", r, 8) for r in range(2, n_sh + 2)}
    ships = [s for s, _st, _d in snap.shipments][:n_sh]
    pe, le, se = n_po + 1, last_line, n_sh + 1
    tots = {"F": 0.0, "G": 0.0, "H": 0.0}
    for i, s in enumerate(ships):
        r = i + 2
        book.put(sk, r, 1, s.id)
        book.put(sk, r, 2, s.po)
        book.put(sk, r, 3, po_sup.get(s.po, NA), 0, f"INDEX([1]PO!$C$2:$C${pe},MATCH(B{r},[1]PO!$A$2:$A${pe},0))",
                 [book.R("PO", f"C2:C{pe}", f"[1]PO!$C$2:$C${pe}", wb=P), book.R(sk, f"B{r}"),
                  book.R("PO", f"A2:A{pe}", f"[1]PO!$A$2:$A${pe}", wb=P)], "Freight.Supplier")
        pv = line_aed.get(s.po, 0.0)
        book.put(sk, r, 4, pv, MONEY, f"SUMPRODUCT(([1]PO_Lines!$A$2:$A${le}=B{r})*[1]PO_Lines!$J$2:$J${le})",
                 [book.R("PO_Lines", f"A2:A{le}", f"[1]PO_Lines!$A$2:$A${le}", wb=P), book.R(sk, f"B{r}"),
                  book.R("PO_Lines", f"J2:J{le}", f"[1]PO_Lines!$J$2:$J${le}", wb=P)], "Freight.PO_Value_AED")
        book.put(sk, r, 5, s.carrier)
        fr = ship_freight.get(s.id, NA)
        book.put(sk, r, 6, fr, MONEY, f"INDEX([1]Shipments!$H$2:$H${se},MATCH(A{r},[1]Shipments!$A$2:$A${se},0))",
                 [book.R("Shipments", f"H2:H{se}", f"[1]Shipments!$H$2:$H${se}", wb=P), book.R(sk, f"A{r}"),
                  book.R("Shipments", f"A2:A{se}", f"[1]Shipments!$A$2:$A${se}", wb=P)], "Freight.Freight_AED")
        book.put(sk, r, 7, s.customs, MONEY)
        landed = pv + fr + s.customs
        book.put(sk, r, 8, landed, MONEY, f"D{r}+F{r}+G{r}",
                 [book.R(sk, f"D{r}"), book.R(sk, f"F{r}"), book.R(sk, f"G{r}")], "Freight.Landed_Cost_AED")
    n = len(ships) + 1
    book.tables["Freight"] = TableInfo("Freight", sk, 1, n, heads, False, ["Ship_ID"])
    sk = "Dashboard"
    book.put(sk, 1, 1, "Logistics dashboard (demo data)", H)
    total_purch = purch.get("Summary", tot_row, 3)
    book.put(sk, 2, 1, "Total purchases (AED)")
    book.put(sk, 2, 2, total_purch, MONEY, f"[1]Summary!$C${tot_row}",
             [book.R("Summary", f"C{tot_row}", f"[1]Summary!$C${tot_row}", wb=P)], "Dashboard.Purchases")
    labels = (("Total freight (AED)", "F"), ("Total customs (AED)", "G"), ("Total landed cost (AED)", "H"))
    for i, (lab, col) in enumerate(labels):
        r = 3 + i
        ci = " ABCDEFGH".index(col)
        v = _sum(book.get("Freight", rr, ci) for rr in range(2, n + 1))
        book.put(sk, r, 1, lab)
        book.put(sk, r, 2, v, MONEY, f"SUM(Freight!{col}2:{col}{n})", [book.R("Freight", f"{col}2:{col}{n}")],
                 f"Dashboard.{col}")
        book.region(f"Dashboard.{col}", sk, 2, "aggregate", f"SUM of Freight column {col}", False)
    book.region("Dashboard.Purchases", sk, 2, "external", "Purchases total from [1]Summary", False)
    book.emit()
    book.ws("Freight").freeze = "A2"
    book.ws("Dashboard").col_widths.update({1: 28, 2: 18})
    book.extra["ext_cells"] = ext_cells
    return book
