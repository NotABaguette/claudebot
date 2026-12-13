"""Synthetic sample documents for the example packs: realistic layouts, invented companies and numbers.

No real customer data: every party, number and address here is made up. Each builder returns the files
of one case (PDF documents and an Excel report) and can break them on purpose (``broken=``), so tests and
demos show the checks catching real kinds of mistakes.
"""

from __future__ import annotations

import io
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from desk.integrity.pdfwrite import PdfWriter, text_width


@dataclass
class Table:
    columns: Sequence[tuple[str, float, bool]]  # header, x, numeric (right-aligned)
    rows: Sequence[Sequence[str]]
    after: Sequence[tuple[str, str]] = ()  # "Total": value lines under the table


@dataclass
class DocSpec:
    title: str
    left: Sequence[tuple[str, str]] = ()
    right: Sequence[tuple[str, str]] = ()
    tables: Sequence[Table] = ()
    footer: Sequence[tuple[str, str]] = ()
    notes: Sequence[str] = field(default_factory=list)


def render(spec: DocSpec) -> bytes:
    w = PdfWriter(title=spec.title)
    w.text(50, 60, spec.title, 16, bold=True)
    w.line(50, 70, 545, 70)
    y = 95.0
    for i in range(max(len(spec.left), len(spec.right))):
        if i < len(spec.left):
            lab, val = spec.left[i]
            x = 50 + w.text(50, y, f"{lab}:", 9, bold=True) + 6
            w.text(x, y, val, 9)
        if i < len(spec.right):
            lab, val = spec.right[i]
            x = 330 + w.text(330, y, f"{lab}:", 9, bold=True) + 6
            w.text(x, y, val, 9)
        y += 15
    for t in spec.tables:
        y += 12
        for h, x, _num in t.columns:
            w.text(x, y, h, 9, bold=True)
        w.line(50, y + 4, 545, y + 4)
        y += 16
        xs = [x for _h, x, _n in t.columns] + [545.0]
        for row in t.rows:
            for k, (cell, (_h, x, num)) in enumerate(zip(row, t.columns, strict=False)):
                if num:
                    w.text_right(xs[k + 1] - 14, y, cell, 9)
                else:
                    w.text(x, y, cell, 9)
            y += 14
        w.line(50, y - 9, 545, y - 9)
        for lab, val in t.after:
            x = 330 + w.text(330, y + 2, f"{lab}:", 9, bold=True) + 4
            w.text(x, y + 2, val, 9)
            y += 15
    y += 10
    for lab, val in spec.footer:
        x = 50 + w.text(50, y, f"{lab}:", 9, bold=True) + 4
        w.text(x, y, val, 9)
        y += 15
    for n in spec.notes:
        y += 4
        w.text(50, y, n, 8)
        y += 11
    return w.to_bytes()


def money(x: float) -> str:
    return f"{x:,.2f}"


def workbook(sheets: dict[str, Iterable[Sequence[Any]]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------- trade import pack

SHIPPER = "Lumen Industrial Supplies Ltd."
SHIPPER_ADDR = "Unit 4, 88 Harbour Road, Kowloon Bay, Hong Kong"
CONSIGNEE = "Saffron Gate Trading LLC"
CONSIGNEE_ADDR = "Warehouse 12, Al Qusais Industrial Area 2, Dubai, UAE"
NOTIFY = "Blue Dhow Clearing Services"

TRADE_LINES = [
    ("Industrial LED panel 600x600", "9405.42", 400, "PCS", 18.50),
    ("Aluminium cable tray 3m", "7616.99", 250, "PCS", 22.40),
    ("Copper earthing rod 1.5m", "8536.90", 600, "PCS", 6.75),
]


def trade_case(broken: Sequence[str] = ()) -> dict[str, bytes]:
    """PI, CI, PL, BL and COO for one invented shipment, plus the team's Excel report.

    ``broken`` can hold: "ci_line_math", "ci_total", "pl_gross", "container_digit", "coo_origin",
    "bl_date", "consignee", "pi_price", "report_total", "hs_format"."""
    b = set(broken)
    lines = [list(x) for x in TRADE_LINES]
    amounts = [round(q * p, 2) for _d, _h, q, _u, p in lines]
    ci_amounts = list(amounts)
    if "ci_line_math" in b:
        ci_amounts[1] = amounts[1] + 100  # 250 x 22.40 is 5,600.00, written as 5,700.00
    total = round(sum(ci_amounts), 2)
    ci_total = total + (50 if "ci_total" in b else 0)
    pi_prices = [p for *_x, p in lines]
    if "pi_price" in b:
        pi_prices[2] = 6.25
    pi_amounts = [round(lines[i][2] * pi_prices[i], 2) for i in range(len(lines))]
    hs = [h for _d, h, *_x in lines]
    if "hs_format" in b:
        hs[0] = "94054"
    cols = [
        ("Description", 50, False),
        ("HS Code", 230, False),
        ("Qty", 300, True),
        ("Unit", 360, False),
        ("Unit Price", 400, True),
        ("Amount", 470, True),
    ]
    pi = DocSpec(
        "PROFORMA INVOICE",
        left=[("PI No", "PI-2026-0187"), ("Seller", SHIPPER), ("Buyer", CONSIGNEE)],
        right=[("PI Date", "2026-02-02"), ("Incoterms", "CIF Jebel Ali"), ("Currency", "USD")],
        tables=[
            Table(
                cols,
                [
                    [d, hs[i], str(q), u, money(pi_prices[i]), money(pi_amounts[i])]
                    for i, (d, _h, q, u, _p) in enumerate(lines)
                ],
                [("Total Amount", money(sum(pi_amounts)))],
            )
        ],
        footer=[("Payment Terms", "30% advance, 70% against copy B/L")],
    )
    consignee = "Saffron Gate Trading" if "consignee" not in b else "Saffron Gold Traders"
    ci = DocSpec(
        "COMMERCIAL INVOICE",
        left=[
            ("Invoice No", "CI-2026-0412"),
            ("PI Ref", "PI-2026-0187"),
            ("PO No", "SGT-PO-7781"),
            ("Shipper", SHIPPER),
            ("Consignee", CONSIGNEE),
            ("Notify Party", NOTIFY),
        ],
        right=[
            ("Invoice Date", "2026-03-01"),
            ("Incoterms", "CIF Jebel Ali"),
            ("Currency", "USD"),
            ("Port of Loading", "Hong Kong"),
            ("Port of Discharge", "Jebel Ali"),
            ("Country of Origin", "China"),
        ],
        tables=[
            Table(
                cols,
                [
                    [d, hs[i], str(q), u, money(p), money(ci_amounts[i])]
                    for i, (d, _h, q, u, p) in enumerate(lines)
                ],
                [("Total Amount", money(ci_total))],
            )
        ],
        notes=["We certify this invoice is true and correct. Invented sample document for testing."],
    )
    pkgs = [20, 25, 15]
    net = [1640.0, 2150.0, 1980.0]
    gross = [1720.0, 2260.0, 2050.0]
    pl_gross = sum(gross) + (300 if "pl_gross" in b else 0)
    pl = DocSpec(
        "PACKING LIST",
        left=[("Packing List No", "PL-2026-0412"), ("Invoice No", "CI-2026-0412"), ("Shipper", SHIPPER)],
        right=[("PL Date", "2026-03-01"), ("Total Packages", str(sum(pkgs))), ("Measurement", "54.60 CBM")],
        tables=[
            Table(
                [
                    ("Description", 50, False),
                    ("Qty", 260, True),
                    ("Packages", 330, True),
                    ("Net Weight", 400, True),
                    ("Gross Weight", 470, True),
                ],
                [
                    [d, str(q), str(pkgs[i]), money(net[i]), money(gross[i])]
                    for i, (d, _h, q, _u, _p) in enumerate(lines)
                ],
                [
                    ("Total Net Weight", f"{money(sum(net))} KGS"),
                    ("Total Gross Weight", f"{money(pl_gross)} KGS"),
                ],
            )
        ],
    )
    c1, c2 = "MSKU7563418", "TGHU8875460"
    if "container_digit" in b:
        c2 = "TGHU8875461"
    bl = DocSpec(
        "BILL OF LADING",
        left=[
            ("B/L No", "LNHK2603118"),
            ("Shipper", SHIPPER),
            ("Consignee", consignee),
            ("Notify Party", NOTIFY),
            ("Vessel", "MV Coral Meridian"),
            ("Voyage", "214W"),
        ],
        right=[
            ("Shipped on Board", "2026-02-27" if "bl_date" in b else "2026-03-04"),
            ("Port of Loading", "Hong Kong"),
            ("Port of Discharge", "Jebel Ali"),
            ("Freight", "Prepaid"),
            ("Total Packages", "60"),
            ("Gross Weight", f"{money(sum(gross))} KGS"),
        ],
        tables=[
            Table(
                [
                    ("Container No", 50, False),
                    ("Seal No", 200, False),
                    ("Packages", 330, True),
                    ("Gross Weight", 430, True),
                ],
                [[c1, "SL448812", "35", money(3980.0)], [c2, "SL448813", "25", money(2050.0)]],
            )
        ],
        footer=[("Measurement", "54.60 CBM")],
    )
    coo = DocSpec(
        "CERTIFICATE OF ORIGIN",
        left=[
            ("Certificate No", "CCPIT-26-HK-03318"),
            ("Exporter", SHIPPER),
            ("Consignee", CONSIGNEE),
            ("Invoice No", "CI-2026-0412"),
        ],
        right=[
            ("Certificate Date", "2026-03-02"),
            ("Country of Origin", "Vietnam" if "coo_origin" in b else "China"),
        ],
        tables=[
            Table(
                [("Description", 50, False), ("HS Code", 300, False), ("Qty", 420, True)],
                [[d, h, str(q)] for d, h, q, _u, _p in lines],
            )
        ],
    )
    report_total = ci_total + (25 if "report_total" in b else 0)
    report = workbook(
        {
            "Summary": [
                ["Field", "Value"],
                ["Invoice No", "CI-2026-0412"],
                ["Invoice Date", "2026-03-01"],
                ["Consignee", CONSIGNEE],
                ["Incoterms", "CIF Jebel Ali"],
                ["Invoice Total (USD)", report_total],
                ["Packages", 60],
                ["Gross Weight (kg)", sum(gross)],
                ["Vessel", "MV Coral Meridian"],
                ["Analyst note", "checked by phone"],
            ],
            "Lines": [["Description", "Qty", "Unit Price", "Amount"]]
            + [[d, q, p, amounts[i]] for i, (d, _h, q, _u, p) in enumerate(lines)],
        }
    )
    return {
        "PI-2026-0187.pdf": render(pi),
        "CI-2026-0412.pdf": render(ci),
        "PL-2026-0412.pdf": render(pl),
        "BL-LNHK2603118.pdf": render(bl),
        "COO-CCPIT-26-HK-03318.pdf": render(coo),
        "shipment-report.xlsx": report,
    }


# ---------------------------------------------------------------------------- expense claim pack

RECEIPTS = [
    ("R-55120", "Harbour View Hotel", "2026-05-11", "Lodging", 412.00),
    ("R-55121", "Falcon Taxi Co.", "2026-05-12", "Transport", 38.50),
    ("R-55122", "Olive & Thyme Bistro", "2026-05-12", "Meals", 64.20),
]


def expense_case(broken: Sequence[str] = ()) -> dict[str, bytes]:
    """An invented expense claim with three receipts and the finance team's sheet.

    ``broken``: "claim_total", "receipt_amount", "missing_receipt", "out_of_period", "over_limit", "sheet_amount"."""
    b = set(broken)
    items = [list(x) for x in RECEIPTS]
    claim_items = [list(x) for x in items]
    if "receipt_amount" in b:
        claim_items[1][4] = 48.50
    if "out_of_period" in b:
        claim_items[2][2] = "2026-06-03"
    if "over_limit" in b:
        claim_items[2][4] = 164.20
        items[2][4] = 164.20
    total = round(sum(x[4] for x in claim_items), 2) + (10 if "claim_total" in b else 0)
    claim = DocSpec(
        "EXPENSE CLAIM",
        left=[("Claim No", "EXP-2026-0091"), ("Employee", "Dana Okafor"), ("Department", "Field Sales")],
        right=[("Period Start", "2026-05-01"), ("Period End", "2026-05-31"), ("Currency", "AED")],
        tables=[
            Table(
                [
                    ("Date", 50, False),
                    ("Merchant", 120, False),
                    ("Category", 280, False),
                    ("Receipt No", 370, False),
                    ("Amount", 450, True),
                ],
                [[d, m, c, r, money(a)] for r, m, d, c, a in claim_items],
                [("Claim Total", money(total))],
            )
        ],
    )
    files: dict[str, bytes] = {"EXP-2026-0091.pdf": render(claim)}
    for k, (r, m, d, _c, a) in enumerate(items):
        if "missing_receipt" in b and k == 2:
            continue
        files[f"receipt-{r}.pdf"] = render(
            DocSpec(
                "RECEIPT",
                left=[("Merchant", m), ("Receipt No", r), ("Payment", "Card ending 4417")],
                right=[("Receipt Date", d), ("Currency", "AED"), ("Amount Paid", money(a))],
            )
        )
    sheet_total = total + (5 if "sheet_amount" in b else 0)
    files["claims-may.xlsx"] = workbook(
        {"Claims": [["Claim No", "Employee", "Total"], ["EXP-2026-0091", "Dana Okafor", sheet_total]]}
    )
    return files


# ---------------------------------------------------------------------------- contract and invoices pack


def contract_case(broken: Sequence[str] = ()) -> dict[str, bytes]:
    """An invented services contract and two invoices against it. ``broken``: "rate", "after_term", "iban", "over_cap"."""
    b = set(broken)
    contract = DocSpec(
        "SERVICES AGREEMENT",
        left=[
            ("Contract No", "SA-2026-014"),
            ("Supplier", "Northwind Data Labs GmbH"),
            ("Client", "Saffron Gate Trading LLC"),
            ("IBAN", "DE89370400440532013000"),
        ],
        right=[
            ("Start Date", "2026-01-01"),
            ("End Date", "2026-06-30"),
            ("Hourly Rate", "95.00"),
            ("Fee Cap", "40,000.00"),
            ("Currency", "EUR"),
        ],
    )
    files = {"SA-2026-014.pdf": render(contract)}
    invs = [
        ("INV-3301", "2026-02-28", 160),
        (
            "INV-3342",
            "2026-07-15" if "after_term" in b else "2026-03-31",
            230 if "over_cap" not in b else 330,
        ),
    ]
    for k, (no, d, hours) in enumerate(invs):
        rate = 105.0 if ("rate" in b and k == 1) else 95.0
        iban = "DE89370400440532013001" if ("iban" in b and k == 0) else "DE89370400440532013000"
        files[f"{no}.pdf"] = render(
            DocSpec(
                "INVOICE",
                left=[
                    ("Invoice No", no),
                    ("Supplier", "Northwind Data Labs GmbH"),
                    ("Contract Ref", "SA-2026-014"),
                    ("IBAN", iban),
                ],
                right=[
                    ("Invoice Date", d),
                    ("Hours", str(hours)),
                    ("Rate", money(rate)),
                    ("Invoice Total", money(hours * rate)),
                    ("Currency", "EUR"),
                ],
            )
        )
    return files


CASES = {"trade-import": trade_case, "expense-claim": expense_case, "contract-invoices": contract_case}

__all__ = [
    "CASES",
    "DocSpec",
    "Table",
    "contract_case",
    "expense_case",
    "render",
    "text_width",
    "trade_case",
    "workbook",
]
