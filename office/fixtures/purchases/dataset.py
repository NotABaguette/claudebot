"""Synthetic purchases data for T1: suppliers, items, POs with event timelines, lines,
shipments, invoices and a supplier ledger; plus per-version snapshots and seeded faults.

Everything is generated from fixed seeds. Names are invented combinations marked as demo data.
"""

from __future__ import annotations

import copy
import datetime as dt
import random
from dataclasses import dataclass, field

D = dt.date

# ------------------------------------------------------------------ reference data

CATEGORIES = [
    # key_fa, key_ar, en, gl, budget_aed
    ("قطعات یدکی", "قطع غيار", "Spare parts", 5101, 2_400_000),
    ("مواد اولیه", "مواد خام", "Raw materials", 5102, 6_000_000),
    ("ابزار", "أدوات", "Tools", 5103, 900_000),
    ("بسته‌بندی", "تغليف", "Packaging", 5104, 650_000),
    ("الکتریکی", "كهربائية", "Electrical", 5105, 1_800_000),
    ("ایمنی", "سلامة", "Safety", 5106, 400_000),
    ("اداری", "مكتبية", "Office", 5107, 150_000),
    ("حمل و نقل", "نقل", "Transport", 5108, 1_200_000),
]

ITEM_BASES = [
    # en, fa, ar, category index, unit, usd base price
    ("Steel bolt", "پیچ فولادی", "مسمار فولاذي", 0, "box", 38.0),
    ("Hex nut", "مهره شش‌گوش", "صامولة سداسية", 0, "box", 21.0),
    ("Bearing", "بلبرینگ", "محمل كروي", 0, "pcs", 14.5),
    ("Hydraulic hose", "شلنگ هیدرولیک", "خرطوم هيدروليكي", 0, "m", 9.8),
    ("Steel sheet", "ورق فولادی", "صفيحة فولاذية", 1, "kg", 1.15),
    ("Copper wire", "سیم مسی", "سلك نحاسي", 1, "kg", 9.4),
    ("PVC granules", "گرانول پی‌وی‌سی", "حبيبات بي في سي", 1, "kg", 1.6),
    ("Aluminium profile", "پروفیل آلومینیوم", "مقطع ألمنيوم", 1, "m", 4.2),
    ("Torque wrench", "آچار ترک", "مفتاح عزم", 2, "pcs", 145.0),
    ("Drill set", "ست مته", "طقم مثاقب", 2, "set", 88.0),
    ("Carton box", "کارتن", "صندوق كرتون", 3, "pcs", 0.9),
    ("Stretch film", "سلفون استرچ", "فيلم تغليف", 3, "roll", 12.0),
    ("Circuit breaker", "کلید مینیاتوری", "قاطع كهربائي", 4, "pcs", 11.5),
    ("Power cable", "کابل برق", "كابل كهرباء", 4, "m", 3.3),
    ("Safety helmet", "کلاه ایمنی", "خوذة سلامة", 5, "pcs", 7.5),
    ("Safety gloves", "دستکش ایمنی", "قفازات سلامة", 5, "pair", 2.4),
    ("Printer paper", "کاغذ چاپگر", "ورق طابعة", 6, "box", 24.0),
    ("Toner", "کارتریج تونر", "حبر طابعة", 6, "pcs", 66.0),
    ("Pallet", "پالت", "منصة نقالة", 7, "pcs", 18.0),
    ("Lashing strap", "تسمه بار", "حزام تثبيت", 7, "pcs", 6.2),
]
ITEM_VARIANTS = [("S", 0.8), ("M", 1.0), ("L", 1.35), ("XL", 1.9)]

ADJ = [("Silver", "نقره‌ای", "الفضي"), ("Golden", "طلایی", "الذهبي"), ("Northern", "شمالی", "الشمالي"),
       ("Coastal", "ساحلی", "الساحلي"), ("Desert", "کویری", "الصحراوي"), ("Cedar", "سرو", "الأرز")]
NOUN = [("Crescent", "هلال", "الهلال"), ("Falcon", "شاهین", "الصقر"), ("Harbor", "بندر", "الميناء"),
        ("Oasis", "واحه", "الواحة"), ("Bridge", "پل", "الجسر")]

# (country, currency, count)
SUPPLIER_MIX = [("AE", "AED", 14), ("US", "USD", 6), ("DE", "EUR", 4), ("CN", "USD", 3), ("IR", "IRR", 2),
                ("IR", "IRT", 1)]

FX = [("AED", 1.0, "AED per 1 AED"), ("USD", 3.6725, "AED per 1 USD"), ("EUR", 4.015, "AED per 1 EUR"),
      ("GBP", 4.65, "AED per 1 GBP"), ("IRR", 0.0000087, "AED per 1 IRR"), ("IRT", 0.000087, "AED per 1 Toman")]

CARRIERS = [("CR-01", "Blue Wave Shipping (Demo)", "کشتیرانی موج آبی (نمونه)", "Sea"),
            ("CR-02", "Swift Air Cargo (Demo)", "باربری هوایی سریع (نمونه)", "Air"),
            ("CR-03", "Desert Road Freight (Demo)", "حمل جاده‌ای کویر (نمونه)", "Road"),
            ("CR-04", "Harbor Line Logistics (Demo)", "لجستیک خط بندر (نمونه)", "Sea")]

PO_STATUSES = ["Draft", "Approved", "Ordered", "Shipped", "Received", "Closed", "Cancelled"]
SHIP_STATUSES = ["Booked", "In_Transit", "Customs", "Delivered"]
INCOTERMS = ["EXW", "FOB", "CIF", "DAP"]

VERSION_DATES = [D(2025, 4, 30), D(2025, 6, 15), D(2025, 8, 1), D(2025, 9, 15), D(2025, 10, 31), D(2025, 12, 1)]
INCOTERM_FROM_VERSION = 5
LINE_TARGET = 1210


# ------------------------------------------------------------------ records

@dataclass
class Supplier:
    code: str
    name_en: str
    name_fa: str
    name_ar: str
    country: str
    currency: str
    iban: str
    phone: str
    terms: int


@dataclass
class Item:
    code: str
    name_en: str
    name_fa: str
    name_ar: str
    cat: int
    unit: str
    usd: float
    cat_text_fa: str = ""   # stored category key text (fault may alter it)
    cat_text_ar: str = ""


@dataclass
class PO:
    no: str
    date: dt.date
    supplier: str
    buyer: str
    incoterm: str
    events: list = field(default_factory=list)   # [(status, date)]


@dataclass
class Line:
    po: str
    line_no: int
    item: str
    supplier: str
    qty: int
    price: float
    currency: str
    created: dt.date
    hardcoded_aed: float | None = None


@dataclass
class Shipment:
    id: str
    po: str
    carrier: str
    booked: dt.date
    ship: dt.date
    arrival: dt.date
    delivery: dt.date
    shown_delivery: dt.date
    freight: float
    container: str
    customs: float


@dataclass
class Invoice:
    no: str
    date: dt.date
    supplier: str
    po: str
    currency: str
    net: float
    vat: float
    total: float
    ref_digits: str     # supplier's own reference number (digits only; script chosen per variant)


@dataclass
class Entry:
    no: str
    date: dt.date
    supplier: str
    type: str           # INV or PAY
    reference: str
    credit: float       # AED paid (PAY rows); 0 for INV


@dataclass
class Dataset:
    suppliers: list
    items: list
    pos: list
    lines: list
    shipments: list
    invoices: list
    entries: list
    fx: list
    faults: dict


@dataclass
class Snapshot:
    version: int
    as_of: dt.date
    suppliers: list
    items: list
    fx: list
    pos: list            # [(PO, status)]
    lines: list
    shipments: list      # [(Shipment, status, delivery_or_None)]
    invoices: list
    entries: list        # sorted ledger
    incoterm: bool

    def clone(self) -> "Snapshot":
        return copy.deepcopy(self)


# ------------------------------------------------------------------ helpers

def iban(country: str, bban: str) -> str:
    def num(s: str) -> str:
        return "".join(str(ord(c) - 55) if c.isalpha() else c for c in s)
    check = 98 - int(num(bban + country + "00")) % 97
    return f"{country}{check:02d}{bban}"


def r2(x: float) -> float:
    return round(x + 0.0, 2)


def build_dataset() -> Dataset:
    rng = random.Random(20251201)
    # suppliers
    suppliers: list[Supplier] = []
    combos = [(a, n) for a in ADJ for n in NOUN]
    rng.shuffle(combos)
    k = 0
    for country, cur, count in SUPPLIER_MIX:
        for _ in range(count):
            a, n = combos[k]
            k += 1
            code = f"SUP-{k:03d}"
            if country == "AE":
                ib = iban("AE", f"{990 + k % 7:03d}{rng.randrange(10**15, 10**16):016d}")
            elif country == "DE":
                ib = iban("DE", f"{rng.randrange(10**17, 10**18):018d}")
            elif country == "IR":
                ib = iban("IR", f"0{rng.randrange(10**20, 10**21):021d}")
            else:
                ib = ""
            phone = {"AE": f"04{rng.randrange(1000000, 9999999)}", "IR": f"021{rng.randrange(10000000, 99999999)}",
                     "DE": f"040{rng.randrange(1000000, 9999999)}", "US": f"212{rng.randrange(1000000, 9999999)}",
                     "CN": f"021{rng.randrange(10000000, 99999999)}"}[country]
            suppliers.append(Supplier(code, f"{a[0]} {n[0]} Trading (Demo)", f"بازرگانی {n[1]} {a[1]} (نمونه)",
                                      f"تجارة {n[2]} {a[2]} (تجريبي)", country, cur, ib, phone,
                                      rng.choice([30, 45, 60])))
    # items
    items: list[Item] = []
    for bi, (en, fa, ar, cat, unit, usd) in enumerate(ITEM_BASES):
        for vi, (sz, mult) in enumerate(ITEM_VARIANTS):
            code = f"ITM-{bi * 4 + vi + 1:04d}"
            items.append(Item(code, f"{en} {sz}", f"{fa} {sz}", f"{ar} {sz}", cat, unit, round(usd * mult, 2),
                              CATEGORIES[cat][0], CATEGORIES[cat][1]))
    by_cat_items: dict[int, list[Item]] = {}
    for it in items:
        by_cat_items.setdefault(it.cat, []).append(it)
    rates = {c: r for c, r, _ in FX}

    def price_in(cur: str, usd: float) -> float:
        aed = usd * rates["USD"]
        if cur == "AED":
            return r2(aed)
        if cur == "USD":
            return r2(usd)
        if cur == "EUR":
            return r2(aed / rates["EUR"])
        if cur == "IRR":
            return float(round(aed / rates["IRR"], -3))
        if cur == "IRT":
            return float(round(aed / rates["IRT"], -2))
        raise ValueError(cur)

    # POs and lines
    pos: list[PO] = []
    lines: list[Line] = []
    shipments: list[Shipment] = []
    invoices: list[Invoice] = []
    payments: list[tuple] = []   # (date, supplier, invoice_no, amount_aed)
    day = D(2025, 1, 4)
    end = D(2025, 11, 25)
    po_n = 0
    sup_focus = {s.code: rng.sample(range(8), 3) for s in suppliers}
    while len(lines) < LINE_TARGET:
        day += dt.timedelta(days=rng.choice([0, 1, 1, 1, 2]))
        if day > end:
            day = end
        po_n += 1
        sup = suppliers[min(int(rng.random() ** 1.3 * len(suppliers)), len(suppliers) - 1)]
        po = PO(f"PO-2025-{po_n:04d}", day, sup.code, rng.choice(["A.K.", "M.R.", "S.H.", "N.F.", "Z.T."]),
                rng.choice(INCOTERMS))
        po.events.append(("Draft", day))
        t = day + dt.timedelta(days=rng.randint(1, 3))
        cancelled = rng.random() < 0.025
        if cancelled:
            if rng.random() < 0.5:
                po.events.append(("Approved", t))
            po.events.append(("Cancelled", t + dt.timedelta(days=rng.randint(2, 10))))
        else:
            po.events.append(("Approved", t))
            t_order = t + dt.timedelta(days=rng.randint(1, 5))
            po.events.append(("Ordered", t_order))
            booked = t_order + dt.timedelta(days=rng.randint(5, 15))
            ship = booked + dt.timedelta(days=rng.randint(3, 10))
            arrival = ship + dt.timedelta(days=rng.randint(7, 30))
            delivery = arrival + dt.timedelta(days=rng.randint(2, 8))
            po.events.append(("Shipped", ship))
            po.events.append(("Received", delivery))
            shipments.append(Shipment("", po.no, rng.choice(CARRIERS)[0], booked, ship, arrival, delivery, delivery,
                                      0.0, f"CONT{rng.randrange(1000000, 9999999)}", 0.0))
        pos.append(po)
        n_lines = rng.choice([1, 2, 3, 3, 4, 4, 5, 6, 8])
        n_lines = min(n_lines, LINE_TARGET - len(lines))
        cats = sup_focus[sup.code]
        for ln in range(1, n_lines + 1):
            it = rng.choice(by_cat_items[rng.choice(cats)])
            qty = rng.choice([1, 2, 5, 10, 12, 20, 24, 25, 40, 50, 100, 120, 200, 250, 500])
            price = price_in(sup.currency, it.usd * rng.uniform(0.95, 1.05))
            lines.append(Line(po.no, ln, it.code, sup.code, qty, price, sup.currency, day))
    # shipments: ids, freight, customs
    shipments.sort(key=lambda s: (s.booked, s.po))
    po_by_no = {p.no: p for p in pos}
    for i, s in enumerate(shipments):
        s.id = f"SH-{i + 1:04d}"
        val_aed = sum(l.qty * l.price * rates[l.currency] for l in lines if l.po == s.po)
        s.freight = r2(max(150.0, val_aed * rng.uniform(0.015, 0.04)))
        s.customs = r2(val_aed * 0.05)
    # invoices at ship date + 0..5; payments after terms
    sup_by = {s.code: s for s in suppliers}
    inv_n = 0
    for s in sorted(shipments, key=lambda s: (s.ship, s.po)):
        po = po_by_no[s.po]
        sp = sup_by[po.supplier]
        idate = s.ship + dt.timedelta(days=rng.randint(0, 5))
        inv_n += 1
        net = r2(sum(l.qty * l.price for l in lines if l.po == po.no))
        if sp.currency in ("IRR", "IRT"):
            vat = float(round(net * 0.05))
        else:
            vat = r2(net * 0.05)
        total = r2(net + vat)
        invoices.append(Invoice(f"SI-25-{inv_n:04d}", idate, po.supplier, po.no, sp.currency, net, vat, total,
                                f"{rng.randrange(10000, 99999)}"))
    invoices.sort(key=lambda v: (v.date, v.no))
    for inv in invoices:
        sp = sup_by[inv.supplier]
        aed = r2(inv.total * rates[inv.currency])
        pdate = inv.date + dt.timedelta(days=sp.terms + rng.randint(-5, 10))
        if rng.random() < 0.2:
            first = r2(aed * 0.5)
            payments.append((pdate - dt.timedelta(days=20), inv.supplier, inv.no, first))
            payments.append((pdate, inv.supplier, inv.no, r2(aed - first)))
        else:
            payments.append((pdate, inv.supplier, inv.no, aed))
    # Closed status after final payment
    last_pay: dict[str, dt.date] = {}
    inv_po = {v.no: v.po for v in invoices}
    for pdate, _s, ino, _a in payments:
        last_pay[inv_po[ino]] = max(last_pay.get(inv_po[ino], pdate), pdate)
    for po in pos:
        if po.no in last_pay and po.events[-1][0] == "Received":
            po.events.append(("Closed", max(last_pay[po.no], po.events[-1][1]) + dt.timedelta(days=2)))
    # ledger entries (numbered chronologically)
    raw = [(v.date, 0, v.supplier, "INV", v.no, 0.0) for v in invoices] + \
          [(d_, 1, s_, "PAY", ino, a) for d_, s_, ino, a in payments]
    raw.sort(key=lambda e: (e[0], e[1], e[4]))
    entries = [Entry(f"L-{i + 1:05d}", d_, s_, t_, ref, a) for i, (d_, _o, s_, t_, ref, a) in enumerate(raw)]
    ds = Dataset(suppliers, items, pos, lines, shipments, invoices, entries, [list(f) for f in FX], {})
    seed_faults(ds, rng)
    return ds


def seed_faults(ds: Dataset, rng: random.Random) -> None:
    f: dict = {}
    rates = {c: r for c, r, _ in ds.fx}
    # 1. six row-arithmetic exceptions: invoice Total != Net + VAT
    last_day = VERSION_DATES[-1]
    pool = [v for v in ds.invoices if v.currency in ("AED", "USD", "EUR") and v.date <= last_day]
    picks = [pool[int(len(pool) * q)] for q in (0.02, 0.2, 0.38, 0.55, 0.72, 0.9)]
    kinds = [("vat_omitted", lambda v: r2(v.net)),
             ("digits_transposed", lambda v: _transpose(v.total)),
             ("off_by_100", lambda v: r2(v.total + 100)),
             ("off_by_half", lambda v: r2(v.total - 0.5)),
             ("vat_doubled", lambda v: r2(v.net + 2 * v.vat)),
             ("rounded_down", lambda v: float(int(v.total)) if v.total != int(v.total) else v.total - 1)]
    f["row_arithmetic"] = []
    for v, (kind, fn) in zip(picks, kinds):
        before = v.total
        v.total = fn(v)
        f["row_arithmetic"].append({"invoice": v.no, "kind": kind, "net": v.net, "vat": v.vat,
                                    "correct_total": before, "stored_total": v.total})
    # 2. duplicate invoice number (same supplier, later invoice reuses an earlier number)
    by_sup: dict[str, list[Invoice]] = {}
    for v in ds.invoices:
        if v.date <= last_day and v not in picks:
            by_sup.setdefault(v.supplier, []).append(v)
    sup_many = sorted((s for s, vs in by_sup.items() if len(vs) >= 6), key=lambda s: s)[0]
    first, later = by_sup[sup_many][1], by_sup[sup_many][-3]
    old_no = later.no
    for e in ds.entries:
        if e.reference == old_no:
            e.reference = first.no
    later.no = first.no
    f["duplicate_invoice"] = {"number": first.no, "supplier": sup_many, "first_po": first.po,
                              "second_po": later.po, "second_original_number": old_no}
    # 3. constant typed over a calculated cell: a USD line's Amount_AED, at a stale rate
    usd_lines = [l for l in ds.lines if l.currency == "USD"]
    victim = usd_lines[9]
    victim.hardcoded_aed = r2(victim.qty * victim.price * 3.67)
    f["hardcoded_cell"] = {"po": victim.po, "line_no": victim.line_no, "value": victim.hardcoded_aed,
                           "formula_value": victim.qty * victim.price * rates["USD"], "stale_rate": 3.67}
    # 4. delivery date before ship date
    early = [s for s in ds.shipments if s.delivery <= D(2025, 7, 15)]
    s = early[12]
    s.shown_delivery = s.ship - dt.timedelta(days=3)
    f["delivery_before_ship"] = {"shipment": s.id, "ship": s.ship.isoformat(),
                                 "stored_delivery": s.shown_delivery.isoformat(),
                                 "true_delivery": s.delivery.isoformat()}
    # 5. lookup key mixing Arabic ي and Persian ی (Items category)
    it = [i for i in ds.items if i.cat == 0][5]
    it.cat_text_fa = it.cat_text_fa.replace("ی", "ي", 1)     # Persian variant/English: Arabic yeh sneaks in
    it.cat_text_ar = it.cat_text_ar.replace("ي", "ی", 1)     # Arabic variant: Persian yeh sneaks in
    f["mixed_yeh_key"] = {"item": it.code, "stored_fa": it.cat_text_fa, "expected_fa": CATEGORIES[0][0],
                          "stored_ar": it.cat_text_ar, "expected_ar": CATEGORIES[0][1]}
    # 6. orphan supplier code: a draft PO for SUP-031 (not in Suppliers), no lines
    last = ds.pos[-1]
    orphan = PO(f"PO-2025-{len(ds.pos) + 1:04d}", D(2025, 11, 27), "SUP-031", "M.R.", "FOB",
                [("Draft", D(2025, 11, 27))])
    ds.pos.append(orphan)
    f["orphan_supplier"] = {"po": orphan.no, "supplier": "SUP-031", "after_po": last.no}
    ds.faults = f


def _transpose(x: float) -> float:
    s = f"{x:.2f}"
    i = s.index(".") - 2
    if i < 0:
        return r2(x + 9)
    t = s[:i] + s[i + 1] + s[i] + s[i + 2:]
    v = float(t)
    return v if v != x else r2(x + 90)


def status_at(events: list, t: dt.date) -> str | None:
    st = None
    for s, d in events:
        if d <= t:
            st = s
    return st


def ship_status(s: Shipment, t: dt.date) -> str:
    if t >= s.delivery:
        return "Delivered"
    if t >= s.arrival:
        return "Customs"
    if t >= s.ship:
        return "In_Transit"
    return "Booked"


def snapshot(ds: Dataset, version: int) -> Snapshot:
    t = VERSION_DATES[version - 1]
    pos = [(p, status_at(p.events, t)) for p in ds.pos if p.date <= t]
    po_set = {p.no for p, _ in pos}
    lines = [l for l in ds.lines if l.po in po_set]
    ships = [(s, ship_status(s, t), s.shown_delivery if t >= s.delivery else None)
             for s in ds.shipments if s.booked <= t]
    invoices = [v for v in ds.invoices if v.date <= t]
    entries = sorted((e for e in ds.entries if e.date <= t), key=lambda e: (e.supplier, e.date, e.no))
    return Snapshot(version, t, ds.suppliers, ds.items, ds.fx, pos, lines, ships, invoices, entries,
                    version >= INCOTERM_FROM_VERSION)
