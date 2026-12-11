# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "reportlab==4.4.4",
#   "arabic-reshaper==3.1.0",
#   "python-bidi==0.6.12",
#   "pillow==13.0.0",
#   "matplotlib==3.11.2",
#   "hijridate==2.6.0",
# ]
# ///
"""T0 structure fixtures: small workbooks and PDFs, one structure each.

Run:  uv run office/fixtures/structure/generate.py
All content is synthetic and fictional. Output is byte-identical on rerun (fixed
zip timestamps, reportlab invariant mode, no randomness without a fixed seed).
"""

from __future__ import annotations

import datetime as dt
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "_lib"))

from manifest import (cell_listing, dump_json, json_value, part_hashes, png,  # noqa: E402
                      sha256_file, workbook_counts)
from ooxml import (Drawing, NS_X14, NS_XM, Rich, Table, TableColumn, Workbook,  # noqa: E402
                   XlError, bar_chart_xml, ref)
from locale_text import (hijri_text, jalali_text, serial, to_ar, to_fa)  # noqa: E402

OUT = HERE
MANIFEST: dict = {
    "schema": "forge-office/fixtures/structure-manifest@0 (provisional; align with office/contracts once P00 lands)",
    "generator": "office/fixtures/structure/generate.py",
    "data_kind": "synthetic",
    "notes": [
        "Cell references are written Sheet!A1 with the sheet name quoted when not a plain ASCII word.",
        "Values: numbers, strings, booleans; errors as {\"error\": \"#N/A\"}; rich text as its plain text.",
        "Dates stored as serials use the 1900 date system; 'iso' gives the intended calendar date.",
        "PDF boxes are [x0, y0, x1, y1] in points, origin bottom-left; word text is in logical order.",
    ],
    "workbooks": [],
    "pdfs": [],
}


def path(name: str) -> str:
    return os.path.join(OUT, name)


def record(wb: Workbook, name: str, features: list[str], expected: dict | None = None,
           list_cells: bool = True, opens_in_libreoffice: bool = True, extra: dict | None = None) -> None:
    p = path(name)
    entry = {
        "file": name,
        "features": features,
        "sha256": sha256_file(p),
        "parts": part_hashes(p),
        "structure": workbook_counts(wb),
        "opens_in_libreoffice": opens_in_libreoffice,
    }
    if list_cells:
        entry["cells"] = cell_listing(wb)
    if expected:
        entry["expected"] = expected
    if extra:
        entry.update(extra)
    MANIFEST["workbooks"].append(entry)


def header(ws, row: int, names: list[str], style: int) -> None:
    for i, n in enumerate(names):
        ws.set_rc(row, i + 1, n, style=style)


# --------------------------------------------------------------------------- workbooks

def plain_table() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Data")
    st = wb.styles
    h, money = st.get(bold=True, fill="FFD9E1F2"), st.get("#,##0.00")
    header(ws, 1, ["Code", "Item", "Qty", "Unit Price", "Amount"], h)
    rng = random.Random(101)
    items = ["Bolt M8", "Nut M8", "Washer 8mm", "Hinge 90", "Bracket L", "Cable tie", "Gasket 2in",
             "Valve 1/2", "Pipe PVC 1m", "Elbow 45"]
    amounts = []
    formulas = []
    for i in range(20):
        r = i + 2
        q = rng.randint(1, 50)
        p = round(rng.randint(100, 9000) / 100, 2)
        ws.set_rc(r, 1, f"IT-{1001 + i}")
        ws.set_rc(r, 2, items[i % len(items)])
        ws.set_rc(r, 3, q)
        ws.set_rc(r, 4, p, style=money)
        amounts.append(round(q * p, 2))
        formulas.append(f"C{r}*D{r}")
    ws.shared_column(5, 2, 21, formulas, amounts, style=money)
    ws.set("A22", "Total", style=h)
    total = round(sum(amounts), 2)
    ws.set("E22", total, "SUM(E2:E21)", style=money)
    ws.freeze = "A2"
    wb.save(path("plain_table.xlsx"))
    record(wb, "plain_table.xlsx", ["plain_range", "shared_formula", "sum_total", "frozen_pane"],
           {"shared_formula_group": {"range": "Data!E2:E21", "master": "=C2*D2", "row_21": "=C21*D21"},
            "total": {"cell": "Data!E22", "value": total}})


def table_object() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Orders")
    st = wb.styles
    h, money = st.get(bold=True), st.get("#,##0.00")
    cols = ["Order", "Customer", "Qty", "Price", "Amount", "VAT"]
    header(ws, 1, cols, h)
    rng = random.Random(202)
    customers = ["Kavir Trading (fictional)", "Shams Supplies (fictional)", "Darya Tools (fictional)"]
    amt, vat = [], []
    for i in range(10):
        r = i + 2
        q, p = rng.randint(1, 30), rng.randint(5, 400)
        ws.set_rc(r, 1, f"SO-{5001 + i}")
        ws.set_rc(r, 2, customers[i % 3])
        ws.set_rc(r, 3, q)
        ws.set_rc(r, 4, p, style=money)
        a = q * p
        amt.append(a)
        vat.append(round(a * 0.05, 2))
    f_amt = "tblOrders[[#This Row],[Qty]]*tblOrders[[#This Row],[Price]]"
    f_vat = "tblOrders[[#This Row],[Amount]]*0.05"
    ws.shared_column(5, 2, 11, [f_amt] * 10, amt, money)
    ws.shared_column(6, 2, 11, [f_vat] * 10, vat, money)
    ws.set("A12", "Total")
    ws.set("E12", sum(amt), "SUBTOTAL(109,tblOrders[Amount])", style=money)
    ws.set("F12", round(sum(vat), 2), "SUBTOTAL(109,tblOrders[VAT])", style=money)
    ws.add_table(Table("tblOrders", "A1:F12", [
        TableColumn("Order", totals_label="Total"), TableColumn("Customer"), TableColumn("Qty"),
        TableColumn("Price"), TableColumn("Amount", formula=f_amt, totals_function="sum"),
        TableColumn("VAT", formula=f_vat, totals_function="sum")], totals_row=True))
    ws.set("H1", "Grand total incl. VAT", style=h)
    gt = round(sum(amt) + sum(vat), 2)
    ws.set("H2", gt, "SUM(tblOrders[Amount])+SUM(tblOrders[VAT])", style=money)
    wb.save(path("table_object.xlsx"))
    record(wb, "table_object.xlsx", ["table_object", "calculated_columns", "structured_references",
                                     "totals_row"],
           {"table": {"name": "tblOrders", "ref": "A1:F12", "totals_row": True,
                      "calculated_columns": {"Amount": "=" + f_amt, "VAT": "=" + f_vat}},
            "grand_total": {"cell": "Orders!H2", "value": gt}})


def rtl_sheet() -> None:
    wb = Workbook()
    ws = wb.add_sheet("گزارش", rtl=True)
    st = wb.styles
    h = st.get(bold=True, font="Tahoma")
    money = st.get("#,##0")
    header(ws, 1, ["کد", "شرح کالا", "تعداد", "قیمت واحد (ریال)", "مبلغ (ریال)"], h)
    rows = [("ک-۱۰۱", "پیچ فولادی", 12, 450000), ("ک-۱۰۲", "مهره شش‌گوش", 40, 120000),
            ("ک-۱۰۳", "واشر تخت", 100, 35000), ("ک-۱۰۴", "لولای در", 6, 980000)]
    amts = []
    for i, (code, name, q, p) in enumerate(rows):
        r = i + 2
        ws.set_rc(r, 1, code)
        ws.set_rc(r, 2, name)
        ws.set_rc(r, 3, q)
        ws.set_rc(r, 4, p, style=money)
        amts.append(q * p)
    ws.shared_column(5, 2, 5, [f"C{r}*D{r}" for r in range(2, 6)], amts, money)
    ws.set("D6", "جمع کل", style=h)
    ws.set("E6", sum(amts), "SUM(E2:E5)", style=money)
    notes = wb.add_sheet("Notes")
    notes.set("A1", "This sheet is left-to-right; the first sheet is right-to-left.")
    notes.set("A2", sum(amts), "'گزارش'!E6")
    wb.save(path("rtl_sheet.xlsx"))
    record(wb, "rtl_sheet.xlsx", ["rtl_sheet", "persian_sheet_name", "persian_digits_in_text",
                                  "quoted_persian_sheet_reference"],
           {"rtl_sheets": ["گزارش"], "ltr_sheets": ["Notes"], "cross_sheet": {"cell": "Notes!A2",
                                                                            "formula": "='گزارش'!E6"}})


def persian_arabic_text() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Text")
    rows = [
        ("persian_zwnj", "می‌خواهم فاکتورها را بررسی کنم", "Persian with ZWNJ (U+200C) in می‌خواهم"),
        ("arabic", "فاتورة ضريبية رقم ١٢٣", "Arabic with Arabic-Indic digits"),
        ("yeh_persian", "کیفیت", "Persian keheh U+06A9 and Farsi yeh U+06CC"),
        ("yeh_arabic", "كيفيت", "same word with Arabic kaf U+0643 and yeh U+064A (lookalike)"),
        ("mixed_bidi", "فاکتور INV-2025-0042 مورخ ۱۴۰۴/۰۲/۱۵", "RTL text with an LTR identifier"),
        ("rlm_marks", "‏مبلغ: 1,250 درهم‏", "starts and ends with RLM (U+200F)"),
        ("lrm_marks", "‎SKU-77‎ کالا", "LRM-wrapped Latin code"),
        ("tatweel", "مـــبلغ", "Arabic tatweel U+0640 used for stretching"),
        ("diacritics", "مُحَمَّد", "Arabic with harakat"),
        ("arabic_teh_marbuta", "شركة النخلة الوهمية", "fictional company name in Arabic"),
        ("persian_company", "شرکت آسمان آبی (ساختگی)", "fictional company name in Persian"),
        ("english", "Blue Sky Trading LLC (fictional)", "plain English"),
    ]
    ws.set("A1", "key")
    ws.set("B1", "text")
    ws.set("C1", "note")
    for i, (k, t, n) in enumerate(rows):
        ws.set_rc(i + 2, 1, k)
        ws.set_rc(i + 2, 2, t)
        ws.set_rc(i + 2, 3, n)
    wb.save(path("persian_arabic_text.xlsx"))
    record(wb, "persian_arabic_text.xlsx", ["persian_text", "arabic_text", "zwnj", "bidi_controls",
                                            "yeh_kaf_lookalikes", "tatweel", "diacritics"],
           {"lookalike_pairs": [["Text!B4", "Text!B5"]],
            "code_points": {"Text!B4": ["U+06A9", "U+06CC"], "Text!B5": ["U+0643", "U+064A"]}})


def digits_as_text() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Digits")
    st = wb.styles
    txt = st.get("@")
    cases = [
        ("persian_thousands", "۱۲۳٬۴۵۶", 123456, ["persian_digits"]),
        ("arabic_decimal", "٧٨٩٫٥٠", 789.5, ["arabic_indic_digits"]),
        ("latin_grouped", "1,234.50", 1234.5, []),
        ("arabic_comma_thousands", "١٢٬٣٠٠", 12300, ["arabic_indic_digits"]),
        ("persian_slash_decimal", "۱۲/۵", 12.5, ["persian_digits", "ambiguous_slash"]),
        ("parentheses_negative", "(1,200)", -1200, ["negative_parentheses"]),
        ("trailing_minus", "1200-", -1200, ["trailing_minus"]),
        ("mixed_digit_sets", "12۳4", 1234, ["mixed_digit_sets"]),
        ("toman_amount", "۲۵۰٬۰۰۰ تومان", 2500000, ["persian_digits", "toman_x10_to_rial"]),
        ("rial_amount", "۲٬۵۰۰٬۰۰۰ ریال", 2500000, ["persian_digits"]),
        ("aed_amount", "AED 4,999.00", 4999, []),
        ("arabic_aed", "٤٬٩٩٩٫٠٠ درهم", 4999, ["arabic_indic_digits"]),
        ("bidi_wrapped", "⁧۱۲۳⁩", 123, ["persian_digits", "bidi_controls"]),
        ("leading_apostrophe_number", "00123", 123, ["leading_zeros"]),
    ]
    ws.set("A1", "case")
    ws.set("B1", "stored_text")
    ws.set("C1", "intended_value")
    for i, (k, raw, val, _f) in enumerate(cases):
        ws.set_rc(i + 2, 1, k)
        ws.set_rc(i + 2, 2, raw, style=txt)
        ws.set_rc(i + 2, 3, val)
    ws.set("E1", "number_cell_persian_format")
    ws.set("E2", 98765)
    wb.save(path("digits_as_text.xlsx"))
    record(wb, "digits_as_text.xlsx", ["digits_as_text", "persian_digits", "arabic_indic_digits",
                                       "text_number_format"],
           {"cases": [{"cell": f"Digits!B{i + 2}", "case": k, "raw": raw, "intended_value": val,
                       "intended_unit": ("IRR" if "تومان" in raw or "ریال" in raw else
                                         "AED" if ("AED" in raw or "درهم" in raw) else None),
                       "expected_flags_hint": f}
                      for i, (k, raw, val, f) in enumerate(cases)],
            "note": "intended_value is the business meaning (Toman converted to Rial); "
                    "N1 owns the exact flag vocabulary."})


def merged_cells() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Report")
    st = wb.styles
    h = st.get(bold=True, align="center")
    ws.set("A1", "Quarterly purchases by supplier (fictional)", style=h)
    ws.merges.append("A1:E1")
    ws.set("A2", "Supplier", style=h)
    ws.merges.append("A2:A3")
    ws.set("B2", "Amount", style=h)
    ws.merges.append("B2:C2")
    ws.set("B3", "AED", style=h)
    ws.set("C3", "USD", style=h)
    ws.set("D2", "Status", style=h)
    ws.merges.append("D2:D3")
    ws.set("E2", "Region", style=h)
    ws.merges.append("E2:E3")
    data = [("Alpha Parts (fictional)", 36725, 10000, "Open", "North"),
            ("Beta Metals (fictional)", 18362.5, 5000, "Open", "North"),
            ("Gamma Plastics (fictional)", 7345, 2000, "Closed", "South")]
    for i, (s, aed, usd, stt, reg) in enumerate(data):
        r = 4 + i
        ws.set_rc(r, 1, s)
        ws.set_rc(r, 2, aed)
        ws.set_rc(r, 3, usd)
        ws.set_rc(r, 4, stt)
    ws.set("E4", "North")
    ws.merges.append("E4:E5")
    ws.set("E6", "South")
    ws.set("A7", "Total", style=h)
    ws.set("B7", sum(d[1] for d in data), "SUM(B4:B6)")
    ws.set("C7", sum(d[2] for d in data), "SUM(C4:C6)")
    wb.save(path("merged_cells.xlsx"))
    record(wb, "merged_cells.xlsx", ["merged_cells", "multi_row_header", "title_block", "vertical_merge"],
           {"merges": ws.merges, "header_rows": [2, 3], "data_rows": [4, 6], "title_rows": [1],
            "non_anchor_cells_examples": ["Report!B1", "Report!E5"]})


def conditional_formatting() -> None:
    wb = Workbook()
    ws = wb.add_sheet("CF")
    st = wb.styles
    header(ws, 1, ["Item", "Qty", "Amount", "Score"], st.get(bold=True))
    vals = [(f"Row {i}", (i * 7) % 23, (i * 137) % 1000 - 200, (i * 13) % 100) for i in range(1, 11)]
    for i, (a, b, c, d) in enumerate(vals):
        ws.set_rc(i + 2, 1, a)
        ws.set_rc(i + 2, 2, b)
        ws.set_rc(i + 2, 3, c)
        ws.set_rc(i + 2, 4, d)
    red = st.dxf(font_color="FF9C0006", fill="FFFFC7CE")
    green = st.dxf(font_color="FF006100", fill="FFC6EFCE")
    ws.cond_formats.append(
        f'<conditionalFormatting sqref="B2:B11"><cfRule type="cellIs" dxfId="{red}" priority="2" '
        'operator="greaterThan"><formula>15</formula></cfRule></conditionalFormatting>')
    ws.cond_formats.append(
        f'<conditionalFormatting sqref="A2:D11"><cfRule type="expression" dxfId="{green}" priority="3">'
        '<formula>$C2&lt;0</formula></cfRule></conditionalFormatting>')
    ws.cond_formats.append(
        '<conditionalFormatting sqref="D2:D11"><cfRule type="colorScale" priority="5"><colorScale>'
        '<cfvo type="min"/><cfvo type="max"/><color rgb="FFF8696B"/><color rgb="FF63BE7B"/></colorScale>'
        '</cfRule></conditionalFormatting>')
    gid1 = "{6A1B2C3D-0000-4000-8000-000000000001}"
    gid2 = "{6A1B2C3D-0000-4000-8000-000000000002}"
    ws.cond_formats.append(
        '<conditionalFormatting sqref="C2:C11"><cfRule type="dataBar" priority="1"><dataBar>'
        '<cfvo type="min"/><cfvo type="max"/><color rgb="FF638EC6"/></dataBar><extLst>'
        f'<ext uri="{{B025F937-C7B1-47D3-B67F-A62EFF666E3E}}" xmlns:x14="{NS_X14}"><x14:id>{gid1}</x14:id></ext>'
        '</extLst></cfRule></conditionalFormatting>')
    ws.ext_cond_formats.append(
        f'<x14:conditionalFormatting xmlns:xm="{NS_XM}"><x14:cfRule type="dataBar" id="{gid1}">'
        '<x14:dataBar minLength="0" maxLength="100" gradient="0" negativeBarColorSameAsPositive="0" '
        'axisPosition="automatic"><x14:cfvo type="autoMin"/><x14:cfvo type="autoMax"/>'
        '<x14:negativeFillColor rgb="FFFF0000"/><x14:axisColor rgb="FF000000"/></x14:dataBar></x14:cfRule>'
        '<xm:sqref>C2:C11</xm:sqref></x14:conditionalFormatting>')
    ws.ext_cond_formats.append(
        f'<x14:conditionalFormatting xmlns:xm="{NS_XM}"><x14:cfRule type="iconSet" priority="4" id="{gid2}">'
        '<x14:iconSet iconSet="3Stars"><x14:cfvo type="percent"><xm:f>0</xm:f></x14:cfvo>'
        '<x14:cfvo type="percent"><xm:f>33</xm:f></x14:cfvo><x14:cfvo type="percent"><xm:f>67</xm:f></x14:cfvo>'
        '</x14:iconSet></x14:cfRule><xm:sqref>D2:D11</xm:sqref></x14:conditionalFormatting>')
    wb.save(path("conditional_formatting.xlsx"))
    record(wb, "conditional_formatting.xlsx",
           ["conditional_formatting", "cf_cell_is", "cf_expression", "cf_color_scale",
            "cf_data_bar_with_x14_extension", "cf_x14_only_icon_set_3stars"],
           {"main_rules": 4, "x14_rules": 2,
            "x14_extension_uri": "{78C0D931-6437-407d-A8EE-F0AAD7539E65}",
            "x14_only": {"type": "iconSet", "iconSet": "3Stars", "sqref": "D2:D11"}})


def data_validation() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Entry")
    lists = wb.add_sheet("Lists")
    for i, s in enumerate(["Draft", "Approved", "Ordered", "Shipped", "Received"]):
        lists.set_rc(i + 2, 1, s)
    lists.set("A1", "Status")
    lists.set("C1", "Supplier")
    for i, s in enumerate(["SUP-001", "SUP-002", "SUP-003"]):
        lists.set_rc(i + 2, 3, s)
    wb.define_name("SupplierList", "Lists!$C$2:$C$4")
    header(ws, 1, ["PO", "Status", "Supplier", "Qty", "Order date", "Code10", "Currency"], wb.styles.get(bold=True))
    ws.set("A2", "PO-1001")
    ws.set("B2", "Draft")
    ws.set("C2", "SUP-002")
    ws.set("D2", 10)
    ws.set("E2", serial(dt.date(2025, 4, 1)), style=wb.styles.get("yyyy-mm-dd"))
    ws.set("F2", "AB12345678")
    ws.set("G2", "AED")
    ws.add_validation("B2:B200", "list", "Lists!$A$2:$A$6", error="Pick a status")
    ws.add_validation("C2:C200", "list", "SupplierList", error="Unknown supplier")
    ws.add_validation("D2:D200", "whole", "1", "1000", operator="between")
    ws.add_validation("E2:E200", "date", str(serial(dt.date(2025, 1, 1))), operator="greaterThanOrEqual")
    ws.add_validation("F2:F200", "custom", "LEN(F2)=10")
    ws.add_validation("G2:G200", "list", '"AED,USD,IRR,EUR"', prompt="Currency code")
    wb.save(path("data_validation.xlsx"))
    record(wb, "data_validation.xlsx", ["data_validation", "dv_list_range", "dv_list_defined_name",
                                        "dv_list_literal", "dv_whole_between", "dv_date", "dv_custom"],
           {"validations": [{"sqref": d["sqref"], "type": d["type"], "formula1": d["formula1"],
                             "formula2": d["formula2"], "operator": d["operator"]} for d in ws.validations],
            "link_hints": [{"from": "Entry!C2:C200", "to": "Lists!C2:C4", "via": "SupplierList"}]})


def defined_names() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Data")
    calc = wb.add_sheet("Calc")
    ws.set("A1", "Month")
    ws.set("B1", "Sales")
    sales = [1200, 1350, 980, 1500, 1720, 1600, 1100, 1900, 2050, 1750]
    for i, v in enumerate(sales):
        ws.set_rc(i + 2, 1, f"M{i + 1:02d}")
        ws.set_rc(i + 2, 2, v)
    wb.define_name("TaxRate", "0.05")
    wb.define_name("SalesRange", "Data!$B$2:$B$11")
    wb.define_name("SalesTotal", "SUM(Data!$B$2:$B$11)")
    wb.define_name("LocalNote", "Calc!$A$1", local_sheet=1)
    wb.define_name("HiddenFactor", "1.1", hidden=True)
    wb.define_name("_xlnm.Print_Area", "Data!$A$1:$B$11", local_sheet=0)
    total = sum(sales)
    calc.set("A1", "Totals via names")
    calc.set("A2", total, "SUM(SalesRange)")
    calc.set("A3", round(total * 0.05, 2), "SalesTotal*TaxRate")
    calc.set("A4", round(total * 1.1, 2), "SalesTotal*HiddenFactor")
    calc.set("A5", "Totals via names", "LocalNote")
    wb.save(path("defined_names.xlsx"))
    record(wb, "defined_names.xlsx", ["defined_names", "name_constant", "name_range", "name_formula",
                                      "sheet_scoped_name", "hidden_name", "print_area"],
           {"resolved": {"SalesRange": "Data!$B$2:$B$11", "SalesTotal": "=SUM(Data!$B$2:$B$11)",
                         "TaxRate": 0.05, "LocalNote": {"scope": "Calc", "refers_to": "Calc!$A$1"}}})


def chart() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Sales")
    cats = ["North", "South", "East", "West"]
    vals = [12500.0, 9800.0, 15100.0, 7300.0]
    ws.set("A1", "Region")
    ws.set("B1", "Amount")
    for i, (c, v) in enumerate(zip(cats, vals)):
        ws.set_rc(i + 2, 1, c)
        ws.set_rc(i + 2, 2, v)
    ws.drawing = Drawing(charts=[{"name": "Chart 1", "from": (3, 1), "to": (10, 16),
                                  "xml": bar_chart_xml("Sales by region", "Sales", "$A$2:$A$5", "$B$2:$B$5",
                                                       cats, vals)}])
    wb.save(path("chart.xlsx"))
    record(wb, "chart.xlsx", ["chart", "drawing"],
           {"chart": {"type": "barChart", "categories": "Sales!$A$2:$A$5", "values": "Sales!$B$2:$B$5"}})


def pivot() -> None:
    wb = Workbook()
    src = wb.add_sheet("Sales")
    pv = wb.add_sheet("Pivot")
    rows = [("North", "Tools", 120), ("South", "Tools", 80), ("East", "Parts", 200), ("North", "Parts", 50),
            ("South", "Parts", 75), ("East", "Tools", 60), ("North", "Tools", 90), ("East", "Parts", 40),
            ("South", "Tools", 110), ("North", "Parts", 30), ("East", "Tools", 70), ("South", "Parts", 95)]
    header(src, 1, ["Region", "Category", "Amount"], wb.styles.get(bold=True))
    for i, (a, b, c) in enumerate(rows):
        src.set_rc(i + 2, 1, a)
        src.set_rc(i + 2, 2, b)
        src.set_rc(i + 2, 3, c)
    regions = sorted({r[0] for r in rows})
    cats = sorted({r[1] for r in rows})
    sums = {g: sum(r[2] for r in rows if r[0] == g) for g in regions}
    pv.set("A3", "Row Labels")
    pv.set("B3", "Sum of Amount")
    for i, g in enumerate(regions):
        pv.set_rc(4 + i, 1, g)
        pv.set_rc(4 + i, 2, sums[g])
    pv.set_rc(4 + len(regions), 1, "Grand Total")
    pv.set_rc(4 + len(regions), 2, sum(sums.values()))
    amounts = [r[2] for r in rows]
    defn = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<pivotCacheDefinition xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="rId1" '
        f'refreshOnLoad="0" createdVersion="8" refreshedVersion="8" minRefreshableVersion="3" recordCount="{len(rows)}">'
        f'<cacheSource type="worksheet"><worksheetSource ref="A1:C{len(rows) + 1}" sheet="Sales"/></cacheSource>'
        '<cacheFields count="3">'
        f'<cacheField name="Region" numFmtId="0"><sharedItems count="{len(regions)}">' +
        "".join(f'<s v="{g}"/>' for g in regions) + '</sharedItems></cacheField>'
        f'<cacheField name="Category" numFmtId="0"><sharedItems count="{len(cats)}">' +
        "".join(f'<s v="{c}"/>' for c in cats) + '</sharedItems></cacheField>'
        '<cacheField name="Amount" numFmtId="0"><sharedItems containsSemiMixedTypes="0" containsString="0" '
        f'containsNumber="1" containsInteger="1" minValue="{min(amounts)}" maxValue="{max(amounts)}"/></cacheField>'
        '</cacheFields></pivotCacheDefinition>')
    recs = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<pivotCacheRecords xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            f'count="{len(rows)}">' +
            "".join(f'<r><x v="{regions.index(a)}"/><x v="{cats.index(b)}"/><n v="{c}"/></r>' for a, b, c in rows) +
            "</pivotCacheRecords>")
    n = len(regions)
    table = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<pivotTableDefinition xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'name="PivotTable1" cacheId="7" applyNumberFormats="0" applyBorderFormats="0" applyFontFormats="0" '
        'applyPatternFormats="0" applyAlignmentFormats="0" applyWidthHeightFormats="1" dataCaption="Values" '
        'updatedVersion="8" minRefreshableVersion="3" useAutoFormatting="1" itemPrintTitles="1" '
        'createdVersion="8" indent="0" outline="1" outlineData="1" multipleFieldFilters="0">'
        f'<location ref="A3:B{4 + n}" firstHeaderRow="1" firstDataRow="1" firstDataCol="1"/>'
        '<pivotFields count="3">'
        f'<pivotField axis="axisRow" showAll="0"><items count="{n + 1}">' +
        "".join(f'<item x="{i}"/>' for i in range(n)) + '<item t="default"/></items></pivotField>'
        '<pivotField showAll="0"/><pivotField dataField="1" showAll="0"/></pivotFields>'
        '<rowFields count="1"><field x="0"/></rowFields>'
        f'<rowItems count="{n + 1}">' + "".join(f'<i><x v="{i}"/></i>' if i else "<i><x/></i>" for i in range(n)) +
        '<i t="grand"><x/></i></rowItems><colItems count="1"><i/></colItems>'
        '<dataFields count="1"><dataField name="Sum of Amount" fld="2" baseField="0" baseItem="0"/></dataFields>'
        '<pivotTableStyleInfo name="PivotStyleLight16" showRowHeaders="1" showColHeaders="1" '
        'showRowStripes="0" showColStripes="0" showLastColumn="1"/></pivotTableDefinition>')
    wb.pivot_caches.append({"cache_id": 7, "definition_xml": defn, "records_xml": recs})
    pv.pivots.append({"table_xml": table, "cache_index": 0})
    wb.save(path("pivot.xlsx"))
    record(wb, "pivot.xlsx", ["pivot_table", "pivot_cache_definition", "pivot_cache_records"],
           {"pivot": {"sheet": "Pivot", "location": f"A3:B{4 + n}", "source": f"Sales!A1:C{len(rows) + 1}",
                      "sums": sums, "grand_total": sum(sums.values())}})


def image() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Logo")
    ws.set("A1", "Fictional company logo below")

    def px(x, y):
        inside = (x - 32) ** 2 + (y - 32) ** 2 < 24 ** 2
        return (30, 90, 160) if inside else (240, 240, 240)

    data = png(64, 64, px)
    ws.drawing = Drawing(images=[{"name": "Picture 1", "descr": "fictional logo", "png": data,
                                  "from": (0, 2), "to": (2, 8)}])
    wb.save(path("image.xlsx"))
    record(wb, "image.xlsx", ["image", "drawing"], {"image": {"part": "xl/media/image1.png", "width": 64,
                                                             "height": 64}})


def comments() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Notes")
    ws.set("A1", "Item")
    ws.set("B1", "Qty")
    ws.set("A2", "Bolt M8")
    ws.set("B2", 25)
    ws.set("A3", "پیچ")
    ws.set("B3", 40)
    ws.comments = [("B2", "Reviewer A (fictional)", "Checked against delivery note DN-17."),
                   ("A3", "بازبین (ساختگی)", "نام کالا باید با کاتالوگ یکی شود."),
                   ("B3", "مراجع (وهمي)", "الكمية مطابقة لإشعار التسليم.")]
    wb.save(path("comments.xlsx"))
    record(wb, "comments.xlsx", ["comments", "legacy_vml_drawing", "persian_comment", "arabic_comment"],
           {"comments": [{"cell": f"Notes!{r}", "author": a, "text": t} for r, a, t in ws.comments]})


def macro() -> None:
    from vba import vba_project_bin
    wb = Workbook(macro=True)
    wb.code_name = "ThisWorkbook"
    ws = wb.add_sheet("Main")
    ws.code_name = "Sheet1"
    ws.set("A1", "Input")
    ws.set("A2", 21)
    ws.set("B1", "Doubled (plain formula)")
    ws.set("B2", 42, "A2*2")
    body = ("Public Function DoubleIt(x As Double) As Double\n"
            "    DoubleIt = x * 2\n"
            "End Function\n\n"
            "Public Sub StampNote()\n"
            "    ThisWorkbook.Sheets(\"Main\").Range(\"C1\").Value = \"stamped\"\n"
            "End Sub\n")
    wb.vba_bin = vba_project_bin(["Sheet1"], "Module1", body)
    wb.save(path("macro.xlsm"))
    record(wb, "macro.xlsm", ["xlsm", "vba_project_part", "code_names"],
           {"vba": {"part": "xl/vbaProject.bin", "modules": ["ThisWorkbook", "Sheet1", "Module1"],
                    "module1_source_contains": ["Public Function DoubleIt", "Public Sub StampNote"]},
            "content_type": "application/vnd.ms-excel.sheet.macroEnabled.main+xml"})


def rich_text() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Rich")
    ws.set("A1", Rich((("Status: ", {"b": True}), ("OVERDUE", {"b": True, "color": "FFC00000"}))))
    ws.set("A2", Rich((("مبلغ ", {"name": "Tahoma"}), ("۱۲٬۰۰۰", {"b": True, "name": "Tahoma"}),
                       (" ریال", {"name": "Tahoma"}))))
    ws.set("A3", Rich((("Plain then ", None), ("italic", {"i": True}))))
    ws.set("A4", "Status: OVERDUE")
    wb.save(path("rich_text.xlsx"))
    record(wb, "rich_text.xlsx", ["rich_text_shared_strings"],
           {"rich_cells": ["Rich!A1", "Rich!A2", "Rich!A3"],
            "plain_equal": [["Rich!A1", "Rich!A4"]]})


def inline_strings() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Inline")
    ws.set("A1", "Code", inline=True)
    ws.set("B1", "Name", inline=True)
    ws.set("A2", "SUP-001", inline=True)
    ws.set("B2", "تامین‌کننده نمونه (ساختگی)", inline=True)
    ws.set("A3", "SUP-002", inline=True)
    ws.set("B3", "مورد الاختبار (وهمي)", inline=True)
    ws.set("A4", Rich((("rich ", None), ("inline", {"b": True}))), inline=True)
    ws.set("A5", "  leading and trailing spaces  ", inline=True)
    ws.set("A6", "shared string for contrast")
    wb.save(path("inline_strings.xlsx"))
    record(wb, "inline_strings.xlsx", ["inline_strings", "inline_rich_text", "preserved_whitespace"],
           {"inline_cells": ["Inline!A1", "Inline!B1", "Inline!A2", "Inline!B2", "Inline!A3", "Inline!B3",
                             "Inline!A4", "Inline!A5"], "shared_cells": ["Inline!A6"]})


def dates() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Dates")
    st = wb.styles
    iso, dmy, sys14, dtm = st.get("yyyy-mm-dd"), st.get("dd/mm/yyyy"), st.get("General"), st.get("yyyy-mm-dd hh:mm")
    sys14 = 0
    st.xfs.append((14, 0, 0, 0, None, False))
    sys14 = len(st.xfs) - 1
    d1 = dt.date(2025, 3, 21)  # 1404/01/01
    d2 = dt.date(2025, 3, 20)  # 1403/12/30 (1403 is leap)
    d3 = dt.date(2026, 3, 20)  # 1404/12/29 (1404 is not leap)
    d4 = dt.date(2025, 6, 26)  # 1447/01/01 AH (Umm al-Qura)
    header(ws, 1, ["case", "stored", "intended_iso", "calendar", "storage"], st.get(bold=True))
    rows = [
        ("serial_iso_format", serial(d1), d1, "gregorian", "serial", iso),
        ("serial_dmy_format", serial(d2), d2, "gregorian", "serial", dmy),
        ("serial_builtin_14", serial(d3), d3, "gregorian", "serial", sys14),
        ("serial_with_time", serial(d4) + 0.5, d4, "gregorian", "serial", dtm),
        ("text_iso", d1.isoformat(), d1, "gregorian", "text", 0),
        ("text_dmy", d2.strftime("%d/%m/%Y"), d2, "gregorian", "text", 0),
        ("text_month_name", "21 March 2025", d1, "gregorian", "text", 0),
        ("jalali_text_persian_digits", jalali_text(d1, "fa"), d1, "jalali", "text", 0),
        ("jalali_text_latin_digits", jalali_text(d2, "latin"), d2, "jalali", "text", 0),
        ("jalali_leap_day_1403", jalali_text(d2, "fa"), d2, "jalali", "text", 0),
        ("jalali_last_day_1404", jalali_text(d3, "fa"), d3, "jalali", "text", 0),
        ("jalali_month_name", "۱ فروردین ۱۴۰۴", d1, "jalali", "text", 0),
        ("hijri_text_arabic_digits", hijri_text(d4, "ar"), d4, "hijri_umm_al_qura", "text", 0),
        ("hijri_text_latin_digits", hijri_text(d1, "latin"), d1, "hijri_umm_al_qura", "text", 0),
        ("hijri_month_name", "١ محرم ١٤٤٧", d4, "hijri_umm_al_qura", "text", 0),
        ("ambiguous_year_no_signal", "1404/01/01", d1, "jalali", "text", 0),
    ]
    exp = []
    for i, (case, stored, d, cal, storage, style) in enumerate(rows):
        r = i + 2
        ws.set_rc(r, 1, case)
        ws.set_rc(r, 2, stored, style=style)
        ws.set_rc(r, 3, d.isoformat())
        ws.set_rc(r, 4, cal)
        ws.set_rc(r, 5, storage)
        exp.append({"cell": f"Dates!B{r}", "case": case, "stored": json_value(stored), "iso": d.isoformat(),
                    "calendar": cal, "storage": storage})
    ws.set("G1", "excel_1900_leap_bug")
    ws.set("G2", 60, style=iso)
    ws.set("G3", "serial 60 displays as 1900-02-29, a date that does not exist")
    wb.save(path("dates.xlsx"))
    record(wb, "dates.xlsx", ["dates_as_serials", "dates_as_text", "jalali_text", "hijri_text",
                              "builtin_date_format_14", "1900_leap_bug"],
           {"dates": exp, "note": "ambiguous_year_no_signal is 1404/01/01 written with Latin digits and no "
                                  "calendar word; N2 should return calendar 'unknown' with ambiguous_calendar; "
                                  "iso shows the Jalali reading."})


def errors() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Errors")
    ws.set("A1", "a")
    ws.set("B1", 1)
    ws.set("A2", "b")
    ws.set("B2", 2)
    cases = [
        ("div0", "1/0", XlError("#DIV/0!")),
        ("na", "NA()", XlError("#N/A")),
        ("lookup_miss", 'VLOOKUP("zz",A1:B2,2,FALSE)', XlError("#N/A")),
        ("value", '"a"+1', XlError("#VALUE!")),
        ("num", "SQRT(-1)", XlError("#NUM!")),
        ("name", "NOSUCHFUNCTION(1)", XlError("#NAME?")),
        ("ref", "#REF!+1", XlError("#REF!")),
        ("null", "SUM(A1:A2 B3:B4)", XlError("#NULL!")),
        ("iferror_masks", "IFERROR(1/0,0)", 0),
    ]
    ws.set("D1", "case")
    ws.set("E1", "result")
    for i, (k, f, v) in enumerate(cases):
        ws.set_rc(i + 2, 4, k)
        ws.set_rc(i + 2, 5, v, f)
    ws.set("G1", "literal errors")
    ws.set("G2", XlError("#N/A"))
    ws.set("G3", XlError("#DIV/0!"))
    wb.save(path("errors.xlsx"))
    record(wb, "errors.xlsx", ["error_cells", "formula_errors", "literal_errors"],
           {"errors": {f"Errors!E{i + 2}": json_value(v) for i, (_k, _f, v) in enumerate(cases)}
            | {"Errors!G2": {"error": "#N/A"}, "Errors!G3": {"error": "#DIV/0!"}}},
           extra={"engine_disagreements": [
               {"cell": "Errors!E6", "formula": "=SQRT(-1)", "excel": {"error": "#NUM!"},
                "libreoffice": {"error": "#VALUE!"}, "observed_with": "LibreOffice 26.2.5.2"},
               {"cell": "Errors!E8", "formula": "=#REF!+1", "excel": {"error": "#REF!"},
                "libreoffice": {"error": "#NAME?"}, "observed_with": "LibreOffice 26.2.5.2"}]})


def xml_bomb() -> None:
    wb = Workbook()
    ws = wb.add_sheet("Bomb")
    ws.set("A1", "placeholder")
    ents = ['<!ENTITY lol0 "lol">']
    for i in range(1, 10):
        ents.append(f'<!ENTITY lol{i} "' + f"&lol{i - 1};" * 10 + '">')
    bomb = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<!DOCTYPE sst [' + "".join(ents) + ']>\n'
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="1" uniqueCount="1">'
            '<si><t>&lol9;</t></si></sst>')
    wb.extra_parts["xl/sharedStrings.xml"] = bomb.encode()
    wb.save(path("xml_bomb.xlsx"))
    record(wb, "xml_bomb.xlsx", ["xml_bomb", "entity_expansion_in_shared_strings"], list_cells=False,
           opens_in_libreoffice=False,
           extra={"must_reject": True,
                  "expected": {"reason": "DOCTYPE with nested entities in xl/sharedStrings.xml "
                                         "(10^9 'lol' expansions); a defusedxml parse must refuse it",
                               "part": "xl/sharedStrings.xml"}})


# --------------------------------------------------------------------------- PDFs

def _invoice_lines():
    return [("Steel bolts M8 (box of 100)", "پیچ فولادی M8 (جعبه ۱۰۰ عددی)", "مسامير فولاذية M8 (علبة 100)", 4, 85.00),
            ("Hex nuts M8 (box of 100)", "مهره شش‌گوش M8 (جعبه ۱۰۰ عددی)", "صواميل سداسية M8 (علبة 100)", 4, 42.50),
            ("Hinge 90 degrees", "لولای ۹۰ درجه", "مفصلة 90 درجة", 12, 18.75)]


def _record_pdf(name: str, doc, features: list[str], text_layer: str, expected: dict) -> None:
    p = path(name)
    MANIFEST["pdfs"].append({
        "file": name, "features": features, "sha256": sha256_file(p), "pages": len(doc.pages),
        "text_layer": text_layer,
        "expected_gate": {"trust": text_layer == "clean"},
        "expected": expected,
        "words": [[w.as_json() for w in pg.words] for pg in doc.pages] if text_layer != "none" else [],
    })


def pdf_invoice_en() -> None:
    from pdfdoc import Doc
    doc = Doc(path("invoice_en.pdf"), "Tax invoice INV-2025-0042 (fictional)")
    y = 790
    doc.ltr(50, y, "TAX INVOICE", 16, bold=True)
    doc.ltr(50, y - 24, "Seller: Blue Heron Trading LLC (fictional), Dubai")
    doc.ltr(50, y - 38, "TRN: 100000000000003 (format sample)")
    doc.ltr(50, y - 52, "Buyer: Saffron Logistics FZE (fictional)")
    doc.ltr(380, y - 24, "Invoice No: INV-2025-0042")
    doc.ltr(380, y - 38, "Date: 2025-04-14")
    doc.ltr(380, y - 52, "Currency: AED")
    ty = y - 100
    for x, t in ((50, "Description"), (330, "Qty"), (400, "Unit price"), (480, "Amount")):
        doc.ltr(x, ty, t, bold=True)
    doc.hline(50, 545, ty - 5)
    sub = 0.0
    lines = []
    for i, (en, _fa, _ar, q, p) in enumerate(_invoice_lines()):
        yy = ty - 22 - i * 18
        amt = round(q * p, 2)
        sub += amt
        doc.ltr(50, yy, en)
        doc.ltr_right(350, yy, f"{q}")
        doc.ltr_right(460, yy, f"{p:,.2f}")
        doc.ltr_right(545, yy, f"{amt:,.2f}")
        lines.append({"description": en, "qty": q, "unit_price": p, "amount": amt})
    sub = round(sub, 2)
    vat = round(sub * 0.05, 2)
    tot = round(sub + vat, 2)
    yy = ty - 22 - 3 * 18 - 20
    doc.hline(330, 545, yy + 12)
    for lbl, v in (("Subtotal", sub), ("VAT 5%", vat), ("Total", tot)):
        doc.ltr(400, yy, lbl, bold=(lbl == "Total"))
        doc.ltr_right(545, yy, f"{v:,.2f}", bold=(lbl == "Total"))
        yy -= 16
    doc.save()
    _record_pdf("invoice_en.pdf", doc, ["born_digital", "english", "invoice", "vat"], "clean",
                {"invoice_no": "INV-2025-0042", "date_iso": "2025-04-14", "currency": "AED",
                 "seller": "Blue Heron Trading LLC (fictional)", "lines": lines, "subtotal": sub, "vat": vat,
                 "total": tot, "arithmetic_holds": True})


def _invoice_rtl(name: str, lang: str, mode: str) -> None:
    from pdfdoc import Doc
    doc = Doc(path(name), f"Invoice ({lang}) fictional")
    R = 545
    d = dt.date(2025, 5, 5)
    if lang == "fa":
        dig, date_txt = to_fa, jalali_text(d, "fa")
        t_title, t_seller, t_buyer = "صورتحساب فروش", "فروشنده: شرکت آسمان آبی (ساختگی)", "خریدار: شرکت کاروان نمونه (ساختگی)"
        t_no, t_date, t_cur = "شماره: ", "تاریخ: ", "ارز: ریال"
        heads = ["شرح کالا", "تعداد", "قیمت واحد", "مبلغ"]
        t_sub, t_vat, t_tot = "جمع", "مالیات بر ارزش افزوده ۱۰٪", "مبلغ کل"
        sep, cur_rate, vat_rate = "٬", 600000, 0.10
        inv_no = "۱۴۰۴-۰۸۷"
    else:
        dig, date_txt = to_ar, hijri_text(d, "ar")
        t_title, t_seller, t_buyer = "فاتورة ضريبية", "البائع: شركة النخلة الوهمية", "المشتري: مؤسسة الواحة (وهمية)"
        t_no, t_date, t_cur = "رقم الفاتورة: ", "التاريخ: ", "العملة: درهم"
        heads = ["الوصف", "الكمية", "سعر الوحدة", "المبلغ"]
        t_sub, t_vat, t_tot = "المجموع", "ضريبة القيمة المضافة ٥٪", "الإجمالي"
        sep, cur_rate, vat_rate = "٬", 1, 0.05
        inv_no = "٢٠٢٥-٠٤٣"
    y = 790
    doc.rtl(R, y, t_title, 16, bold=True, mode=mode)
    doc.rtl(R, y - 24, t_seller, mode=mode)
    doc.rtl(R, y - 38, t_buyer, mode=mode)
    doc.rtl(250, y - 24, t_no + inv_no, mode=mode)
    doc.rtl(250, y - 38, t_date + date_txt, mode=mode)
    doc.rtl(250, y - 52, t_cur, mode=mode)
    ty = y - 100
    xs = [R, 260, 190, 110]
    for x, t in zip(xs, heads):
        doc.rtl(x, ty, t, bold=True, mode=mode)
    doc.hline(50, R, ty - 5)

    def fmt(v: float) -> str:
        if lang == "fa":
            return dig(f"{int(round(v)):,}".replace(",", sep))
        return dig(f"{v:,.2f}".replace(",", sep).replace(".", "٫"))

    sub = 0.0
    lines = []
    for i, (_en, fa, ar, q, p) in enumerate(_invoice_lines()):
        yy = ty - 22 - i * 18
        price = p * cur_rate
        amt = round(q * price, 2)
        sub += amt
        doc.rtl(xs[0], yy, fa if lang == "fa" else ar, mode=mode)
        doc.rtl(xs[1], yy, dig(str(q)), mode=mode)
        doc.rtl(xs[2], yy, fmt(price), mode=mode)
        doc.rtl(xs[3], yy, fmt(amt), mode=mode)
        lines.append({"description": fa if lang == "fa" else ar, "qty": q, "unit_price": price, "amount": amt})
    sub = round(sub, 2)
    vat = round(sub * vat_rate, 2)
    tot = round(sub + vat, 2)
    yy = ty - 22 - 3 * 18 - 20
    for lbl, v in ((t_sub, sub), (t_vat, vat), (t_tot, tot)):
        doc.rtl(260, yy, lbl, bold=(lbl == t_tot), mode=mode)
        doc.rtl(110, yy, fmt(v), bold=(lbl == t_tot), mode=mode)
        yy -= 16
    doc.save(strip_tounicode=(mode == "visual"))
    feats = ["born_digital", "persian" if lang == "fa" else "arabic", "invoice", "rtl",
             "persian_digits" if lang == "fa" else "arabic_indic_digits",
             "jalali_date" if lang == "fa" else "hijri_date", "presentation_forms_in_text_layer"]
    if mode == "visual":
        feats += ["broken_text_layer_visual_order", "no_tounicode_map"]
    _record_pdf(name, doc, feats, "clean" if mode == "logical" else "visual_order",
                {"invoice_no": inv_no, "date_text": date_txt, "date_iso": d.isoformat(),
                 "calendar": "jalali" if lang == "fa" else "hijri_umm_al_qura",
                 "currency": "IRR" if lang == "fa" else "AED", "lines": lines, "subtotal": sub,
                 "vat_rate": vat_rate, "vat": vat, "total": tot, "arithmetic_holds": True,
                 "text_layer_note": ("glyphs drawn one by one in logical order; extracted text uses Arabic "
                                     "presentation forms, NFKC gives base letters" if mode == "logical" else
                                     "each line drawn as one bidi-reordered (visual order) string with the "
                                     "ToUnicode maps removed, as legacy Persian generators do: the page renders "
                                     "correctly but extraction returns Latin-1 mojibake (and reversed runs in "
                                     "extractors without bidi); the gate must not trust it")})


def pdf_scan() -> None:
    from PIL import Image, ImageDraw, ImageFont, ImageFilter
    import arabic_reshaper
    from bidi.algorithm import get_display
    from pdfdoc import Doc, font_dir
    W, H = 1240, 1754  # A4 at 150 DPI
    img = Image.new("L", (W, H), 255)
    dr = ImageDraw.Draw(img)
    font = ImageFont.truetype(os.path.join(font_dir(), "DejaVuSans.ttf"), 30)
    bold = ImageFont.truetype(os.path.join(font_dir(), "DejaVuSans-Bold.ttf"), 40)

    def rtl(text, xr, y, f=font):
        vis = get_display(arabic_reshaper.reshape(text))
        w = dr.textlength(vis, font=f)
        dr.text((xr - w, y), vis, fill=0, font=f)

    d = dt.date(2025, 6, 2)
    rtl("صورتحساب خرید", 1140, 80, bold)
    rtl("فروشنده: فروشگاه ابزار ستاره (ساختگی)", 1140, 160)
    rtl("شماره: " + to_fa("1404-112"), 1140, 210)
    rtl("تاریخ: " + jalali_text(d, "fa"), 1140, 260)
    rows = [("آچار تخت", 3, 1250000), ("پیچ‌گوشتی", 5, 480000), ("انبردست", 2, 960000)]
    y = 360
    for name_, q, p in rows:
        rtl(name_, 1140, y)
        rtl(to_fa(str(q)), 700, y)
        rtl(to_fa(f"{q * p:,}".replace(",", "٬")), 400, y)
        y += 60
    total = sum(q * p for _n, q, p in rows)
    rtl("جمع کل: " + to_fa(f"{total:,}".replace(",", "٬")) + " ریال", 1140, y + 40, bold)
    dr.text((100, 1650), "Scanned copy - fictional", fill=90, font=font)
    rng = random.Random(4242)
    pxs = img.load()
    for _ in range(6000):
        x, yy = rng.randrange(W), rng.randrange(H)
        pxs[x, yy] = rng.choice((0, 60, 200))
    img = img.rotate(0.8, resample=Image.BICUBIC, fillcolor=255).filter(ImageFilter.GaussianBlur(0.6))
    doc = Doc(path("invoice_scan.pdf"), "Scanned invoice (fictional)")
    doc.image(img.convert("RGB"), 0, 0, doc.width, doc.height)
    doc.save()
    _record_pdf("invoice_scan.pdf", doc, ["image_only", "scan", "persian", "noise", "skew_0.8deg"], "none",
                {"invoice_no": to_fa("1404-112"), "date_text": jalali_text(d, "fa"), "date_iso": d.isoformat(),
                 "lines": [{"description": n, "qty": q, "unit_price": p, "amount": q * p} for n, q, p in rows],
                 "total": total, "currency": "IRR", "image_dpi": 150})


def pdf_bank_statement() -> None:
    from pdfdoc import Doc
    doc = Doc(path("bank_statement.pdf"), "Bank statement (fictional)")
    doc.ltr(50, 790, "STATEMENT OF ACCOUNT", 14, bold=True)
    doc.ltr(50, 770, "Bank: Fictional Gulf Bank PJSC (not a real bank)")
    doc.ltr(50, 756, "Account holder: Saffron Logistics FZE (fictional)")
    doc.ltr(50, 742, "IBAN: AE070331234567890123456  Currency: AED")
    doc.ltr(50, 728, "Period: 2025-04-01 to 2025-04-30")
    doc.rtl(545, 770, "صورت حساب بانکی (ساختگی)")
    hdr_y = 690
    for x, t in ((50, "Date"), (120, "Description"), (330, "Debit"), (410, "Credit"), (490, "Balance")):
        doc.ltr(x, hdr_y, t, bold=True)
    doc.hline(50, 545, hdr_y - 5)
    opening = 25000.00
    txns = [("2025-04-02", "Transfer to Blue Heron (fictional)", 4000.00, 0),
            ("2025-04-05", "Customer receipt REF 7781", 0, 12500.00),
            ("2025-04-09", "Bank charges", 26.25, 0),
            ("2025-04-15", "Payment INV-2025-0042", 588.00, 0),
            ("2025-04-21", "Customer receipt REF 7795", 0, 3300.50),
            ("2025-04-28", "Salary batch (fictional)", 15000.00, 0)]
    bal = opening
    y = hdr_y - 22
    doc.ltr(120, y, "Opening balance")
    doc.ltr_right(545, y, f"{opening:,.2f}")
    rows = []
    for d, desc, dbt, crd in txns:
        y -= 18
        bal = round(bal - dbt + crd, 2)
        doc.ltr(50, y, d)
        doc.ltr(120, y, desc)
        if dbt:
            doc.ltr_right(380, y, f"{dbt:,.2f}")
        if crd:
            doc.ltr_right(460, y, f"{crd:,.2f}")
        doc.ltr_right(545, y, f"{bal:,.2f}")
        rows.append({"date": d, "description": desc, "debit": dbt, "credit": crd, "balance": bal})
    y -= 24
    doc.ltr(120, y, "Closing balance", bold=True)
    doc.ltr_right(545, y, f"{bal:,.2f}", bold=True)
    doc.save()
    _record_pdf("bank_statement.pdf", doc, ["born_digital", "bank_statement", "running_balance", "iban",
                                            "bilingual_heading"], "clean",
                {"iban": "AE070331234567890123456", "currency": "AED", "opening_balance": opening,
                 "closing_balance": bal, "transactions": rows,
                 "rule": "balance[i] = balance[i-1] - debit[i] + credit[i]; holds on every row"})


def main() -> None:
    for fn in (plain_table, table_object, rtl_sheet, persian_arabic_text, digits_as_text, merged_cells,
               conditional_formatting, data_validation, defined_names, chart, pivot, image, comments, macro,
               rich_text, inline_strings, dates, errors, xml_bomb):
        fn()
    pdf_invoice_en()
    _invoice_rtl("invoice_fa.pdf", "fa", "logical")
    _invoice_rtl("invoice_ar.pdf", "ar", "logical")
    _invoice_rtl("invoice_fa_broken_textlayer.pdf", "fa", "visual")
    pdf_scan()
    pdf_bank_statement()
    dump_json(path("manifest.json"), MANIFEST)
    print(f"wrote {len(MANIFEST['workbooks'])} workbooks and {len(MANIFEST['pdfs'])} PDFs to {OUT}")


if __name__ == "__main__":
    main()
