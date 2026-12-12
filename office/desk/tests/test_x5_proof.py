"""X5 post-apply proof: passes on every X2 result, names each kind of violation, catches byte mutations."""

from __future__ import annotations

import random
import re
import shutil
import struct
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import openpyxl
import pytest
from openpyxl.utils import get_column_letter
from test_x2_patcher import (
    ARABIC,
    PERSIAN,
    PROPERTY_BOOKS,
    blocked_cells,
    is_formula,
    pick_ops,
    random_value,
    s01_op,
)
from x2_util import (
    PURCHASES,
    STRUCTURE,
    T0,
    T1,
    A,
    W,
    boolean,
    date,
    empty,
    err,
    make_xlsx,
    num,
    sheet,
    sheet_parts,
    txt,
)

from desk.interfaces import Prover
from desk.types import NumberValue, Proof
from desk.xlsx import patcher as patcher_mod
from desk.xlsx.patcher import apply_cell_ops, inject_cached_values
from desk.xlsx.proof import PostApplyProver, prove, self_test

ALL = T0 + T1


def _id(p: Path) -> str:
    return p.name if p.parent.name != "history" else "history/" + p.name


def kinds(p: Proof) -> set[str]:
    return {v.kind for v in p.violations}


def cells_named(p: Proof, kind: str) -> set[str]:
    return {v.address.cell for v in p.violations if v.kind == kind and v.address is not None}


def parts_named(p: Proof, kind: str | None = None) -> set[str | None]:
    return {v.part for v in p.violations if kind is None or v.kind == kind}


# --- a raw zip rewriter for building bad results (independent of the patcher and of the proof) -----


def _layout(data: bytes) -> tuple[list[dict[str, Any]], int, int]:
    """Central-directory records in directory order, cd offset, EOCD position."""
    pos = data.rfind(b"PK\x05\x06")
    n_total, _cd_size, cd_off = struct.unpack_from("<HII", data, pos + 10)
    out, p = [], cd_off
    for _ in range(n_total):
        n, m, k = struct.unpack_from("<HHH", data, p + 28)
        (off,) = struct.unpack_from("<I", data, p + 42)
        out.append(
            {
                "cd_start": p,
                "cd_end": p + 46 + n + m + k,
                "name": data[p + 46 : p + 46 + n].decode(),
                "off": off,
            }
        )
        p += 46 + n + m + k
    return out, cd_off, pos


def replace_members(src: Path, dst: Path, new: dict[str, bytes]) -> Path:
    """Copy src to dst with the named members' content replaced; all other records copied raw."""
    data = src.read_bytes()
    entries, cd_off, eocd = _layout(data)
    order = sorted(entries, key=lambda e: e["off"])
    for i, e in enumerate(order):
        e["end"] = order[i + 1]["off"] if i + 1 < len(order) else cd_off
    body = bytearray()
    new_off: dict[str, int] = {}
    sizes: dict[str, tuple[int, int, int]] = {}
    for e in order:
        new_off[e["name"]] = len(body)
        rec = data[e["off"] : e["end"]]
        if e["name"] in new:
            content = new[e["name"]]
            comp = zlib.compressobj(6, zlib.DEFLATED, -15)
            cdata = comp.compress(content) + comp.flush()
            n, m = struct.unpack_from("<HH", rec, 26)
            head = bytearray(rec[: 30 + n + m])
            flags = struct.unpack_from("<H", head, 6)[0] & ~0x8
            crc = zlib.crc32(content)
            struct.pack_into("<HH", head, 6, flags, 8)
            struct.pack_into("<III", head, 14, crc, len(cdata), len(content))
            rec = bytes(head) + cdata
            sizes[e["name"]] = (crc, len(cdata), len(content))
        body += rec
    cd = bytearray()
    for e in entries:
        r = bytearray(data[e["cd_start"] : e["cd_end"]])
        struct.pack_into("<I", r, 42, new_off[e["name"]])
        if e["name"] in sizes:
            flags = struct.unpack_from("<H", r, 8)[0] & ~0x8
            struct.pack_into("<HH", r, 8, flags, 8)
            struct.pack_into("<III", r, 16, *sizes[e["name"]])
        cd += r
    tail = bytearray(data[eocd:])
    struct.pack_into("<II", tail, 12, len(cd), len(body))
    dst.write_bytes(bytes(body) + bytes(cd) + bytes(tail))
    return dst


def edit_member(src: Path, dst: Path, name: str, fn: Any) -> Path:
    raw = zipfile.ZipFile(src).read(name)
    out = fn(raw)
    assert out != raw, "the edit changed nothing"
    return replace_members(src, dst, {name: out})


# --- acceptance: passes on every X2 result --------------------------------------------------------


@pytest.mark.parametrize("path", ALL, ids=_id)
def test_passes_on_x2_writes_over_every_fixture(path: Path, tmp_path: Path) -> None:
    ops = pick_ops(path)
    dst = tmp_path / ("out" + path.suffix)
    report = apply_cell_ops(path, ops, dst)
    p = prove(path, dst, ops, report=report)
    assert p.ok, p.violations[:5]


@pytest.mark.parametrize("path", ALL, ids=_id)
def test_noop_patch_passes_and_identity_with_ops_fails(path: Path, tmp_path: Path) -> None:
    dst = tmp_path / ("noop" + path.suffix)
    report = apply_cell_ops(path, [], dst, file_id="fil_noop")
    assert prove(path, dst, [], file_id="fil_noop", report=report).ok
    # the copy does not contain the planned cells: a proof against a non-empty plan must fail
    ops = pick_ops(path)
    p = prove(path, dst, ops)
    assert not p.ok and kinds(p) & {"value_mismatch", "missing_cell"}


def _purchases_scenarios(tmp: Path) -> list[tuple[str, Path, list[Any]]]:
    out: list[tuple[str, Path, list[Any]]] = []
    p = PURCHASES / "Purchases.xlsx"
    out.append(("s01_append", p, [s01_op()]))
    out.append(
        (
            "two_rows_and_write",
            p,
            [s01_op(), s01_op(1213, 1212, offset=1, qty="7"), W("FX", "B3", num("3.673"), 2)],
        )
    )
    out.append(
        (
            "tblpo_structured_refs",
            p,
            [
                A(
                    "PO",
                    310,
                    309,
                    {
                        "A310": txt("PO-2025-9999"),
                        "B310": date("2025-12-01"),
                        "C310": txt("SUP-001"),
                        "D310": txt("Draft"),
                        "E310": txt("Buyer X"),
                        "F310": txt("FOB"),
                    },
                    ["G310", "H310"],
                    table_object="tblPO",
                )
            ],
        )
    )
    out.append(
        (
            "plain_ledger_append",
            p,
            [
                A(
                    "Payments",
                    587,
                    586,
                    {
                        "A587": txt("PAY-NEW"),
                        "B587": date("2025-12-20"),
                        "C587": txt("SUP-030"),
                        "D587": txt("PAY"),
                        "E587": txt("SI-25-0001"),
                        "G587": num("100"),
                    },
                    ["F587", "H587"],
                )
            ],
        )
    )
    out.append(
        (
            "new_strings_and_append",
            p,
            [s01_op(), W("Suppliers", "B2", txt(PERSIAN), 1), W("Suppliers", "B3", txt(ARABIC), 2)],
        )
    )
    for name in ("خرید.xlsx", "مشتريات.xlsx"):
        src = PURCHASES / name
        wb = openpyxl.load_workbook(src)
        lines = next(ws for ws in wb.worksheets if "tblLines" in ws.tables)
        end = openpyxl.utils.cell.range_boundaries(lines.tables["tblLines"].ref)[3]
        vals = [txt("PO-۲۰۲۵"), num("1"), txt("کالا ي ی"), txt("SUP-001"), num("3"), num("2.5"), txt("AED")]
        cells = {f"{c}{end + 1}": v for c, v in zip("ABCDEFG", vals, strict=True)}
        op = A(lines.title, end + 1, end, cells, [f"{c}{end + 1}" for c in "HIJ"], table_object="tblLines")
        out.append((f"append_{name}", src, [op]))
    body = (
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
        '<row r="2"><c r="A2"><v>1</v></c><c r="B2"><f>A2*2</f><v>2</v></c></row>'
        '<row r="3"><c r="A3" s="1"/><c r="B3" s="1"/></row>'
    )
    out.append(
        (
            "preformatted_row",
            make_xlsx(tmp / "pre.xlsx", sheet(body), sst=["N", "D"]),
            [A("S", 3, 2, {"A3": num("5")}, ["B3"])],
        )
    )
    dname = openpyxl.load_workbook(STRUCTURE / "dates.xlsx").worksheets[0].title
    out.append(
        (
            "value_types",
            STRUCTURE / "dates.xlsx",
            [
                W(dname, "B2", date("2026-03-21"), 0),
                W(dname, "B5", date("2025-06-30T18:30:00"), 1),
                W(dname, "H2", num("-0.001"), 2),
                W(dname, "H3", num("123456789012345"), 3),
                W(dname, "H4", boolean(False), 4),
                W(dname, "H5", err("#N/A"), 5),
                W(dname, "C2", empty(), 6),
                W(dname, "H6", txt("۱۲۳٬۴۵۶"), 7),
            ],
        )
    )
    tname = openpyxl.load_workbook(STRUCTURE / "persian_arabic_text.xlsx").worksheets[0].title
    texts = [
        "a & b < c > d \"q\" 'a'",
        "  leading and trailing  ",
        "line1\nline2",
        "literal _x0041_ stays",
        "ctl\x01char",
    ]
    out.append(
        (
            "text_escaping",
            STRUCTURE / "persian_arabic_text.xlsx",
            [W(tname, f"K{i + 1}", txt(t), i) for i, t in enumerate(texts)],
        )
    )
    chain = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<calcChain xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<c r="B1" i="1"/></calcChain>'
    )
    calc_src = make_xlsx(
        tmp / "chain.xlsx",
        sheet('<row r="1"><c r="A1"><v>1</v></c><c r="B1"><f>A1*2</f><v>2</v></c></row>'),
        extra_parts={"xl/calcChain.xml": chain},
        extra_wb_rels='<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/calcChain" Target="calcChain.xml"/>',  # noqa: E501
        extra_ct='<Override PartName="/xl/calcChain.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.calcChain+xml"/>',  # noqa: E501
        workbook_tail="",
    )
    out.append(("calc_chain", calc_src, [W("S", "A1", num("5"), 0)]))
    inline = make_xlsx(tmp / "inline.xlsx", sheet('<row r="1"><c r="A1"><v>1</v></c></row>'))
    out.append(("inline_strings", inline, [W("S", "B1", txt(" فارسی "), 0), W("S", "C5", num("2"), 1)]))
    prefixed = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<x:worksheet xmlns:x="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<x:dimension ref="A1"/><x:sheetData><x:row r="1"><x:c r="A1"><x:v>1</x:v></x:c></x:row>'
        "</x:sheetData></x:worksheet>"
    )
    out.append(
        (
            "prefixed_ns",
            make_xlsx(tmp / "px.xlsx", prefixed),
            [W("S", "A1", num("2"), 0), W("S", "C3", txt("z"), 1)],
        )
    )
    attrs = (
        '<row r="1" ht="20" customHeight="1"><c r="A1" s="1" t="s"><v>0</v></c>'
        '<c r="B1" s="2"><v>3</v></c></row>'
    )
    out.append(
        (
            "cell_attributes",
            make_xlsx(tmp / "at.xlsx", sheet(attrs), sst=["old"]),
            [W("S", "A1", num("7"), 0), W("S", "B1", txt("x"), 1)],
        )
    )
    return out


def test_passes_on_x2_append_and_value_scenarios(tmp_path: Path) -> None:
    scenarios = _purchases_scenarios(tmp_path)
    for name, src, ops in scenarios:
        dst = tmp_path / f"{name}.xlsx"
        report = apply_cell_ops(src, ops, dst)
        p = prove(src, dst, ops, report=report)
        assert p.ok, (name, p.violations[:5])
    assert len(scenarios) == 14


@pytest.mark.parametrize("seed", range(24))
def test_passes_on_x2_random_writes(seed: int, tmp_path: Path) -> None:
    rng = random.Random(seed)
    src = PROPERTY_BOOKS[seed % len(PROPERTY_BOOKS)]
    ws = rng.choice(openpyxl.load_workbook(src).worksheets)
    blocked = blocked_cells(ws)
    candidates = [
        f"{get_column_letter(c)}{r}"
        for r in range(1, ws.max_row + 4)
        for c in range(1, ws.max_column + 4)
        if (c, r) not in blocked and not is_formula(ws.cell(r, c).value)
    ]
    targets = rng.sample(candidates, min(len(candidates), rng.randint(1, 10)))
    ops = [W(ws.title, ref, random_value(rng), i) for i, ref in enumerate(targets)]
    dst = tmp_path / ("out" + src.suffix)
    report = apply_cell_ops(src, ops, dst)
    p = prove(src, dst, ops, report=report)
    assert p.ok, p.violations[:5]


def test_prover_implements_protocol() -> None:
    assert isinstance(PostApplyProver(), Prover)


# --- acceptance: each violation is named ----------------------------------------------------------


@pytest.fixture
def s01(tmp_path: Path) -> tuple[Path, Path, list[Any]]:
    src = PURCHASES / "Purchases.xlsx"
    ops = [s01_op(), W("FX", "B3", num("3.673"), 1)]
    dst = tmp_path / "good.xlsx"
    apply_cell_ops(src, ops, dst)
    assert prove(src, dst, ops).ok
    return src, dst, ops


def test_names_an_extra_cell(s01: tuple[Path, Path, list[Any]], tmp_path: Path) -> None:
    src, _good, ops = s01
    bad = tmp_path / "bad.xlsx"
    apply_cell_ops(src, [*ops, W("FX", "D9", num("1"), 2), W("Suppliers", "B2", txt("x"), 3)], bad)
    p = prove(src, bad, ops)
    assert not p.ok
    assert {
        (v.address.sheet, v.address.cell) for v in p.violations if v.kind == "extra_cell" and v.address
    } == {
        ("FX", "D9"),
        ("Suppliers", "B2"),
    }
    # the extra Suppliers write rewrote a part the plan does not touch
    assert sheet_parts(src)["Suppliers"] in parts_named(p, "part_changed")


def test_names_a_changed_formula(s01: tuple[Path, Path, list[Any]], tmp_path: Path) -> None:
    src, good, ops = s01
    part = "xl/worksheets/sheet6.xml"  # PO_Lines, touched by the append
    raw = zipfile.ZipFile(good).read(part)
    # H2 is the master of the shared formula H2:H1211: every cell of the group changes meaning
    m = re.search(rb'<c r="H2"[^>]*><f t="shared" ref="H2:H1211" si="5">([^<]+)</f>', raw)
    assert m
    bad = replace_members(good, tmp_path / "bad.xlsx", {part: raw[: m.start(1)] + b"E2+F2" + raw[m.end(1) :]})
    p = prove(src, bad, ops)
    assert kinds(p) == {"formula_changed"}
    named = cells_named(p, "formula_changed")
    assert {"H2", "H3", "H500"} <= named and all(c.startswith("H") for c in named)
    assert len(p.violations) == 500  # listed up to MAX_VIOLATIONS
    v = p.violations[0]
    assert v.address.cell == "H2" and v.expected == "=E2*F2" and v.actual == "=E2+F2"
    # a single cell's own formula
    small = STRUCTURE / "plain_table.xlsx"
    name = openpyxl.load_workbook(small).worksheets[0].title
    sops = [W(name, "Z1", num("1"), 0)]
    sgood = tmp_path / "s.xlsx"
    apply_cell_ops(small, sops, sgood)
    spart = sheet_parts(small)[name]
    sraw = zipfile.ZipFile(sgood).read(spart)
    fm = re.search(rb'<c r="([A-Z]+[0-9]+)"[^>]*><f>([^<]+)</f>', sraw)
    assert fm
    sbad = replace_members(
        sgood, tmp_path / "sb.xlsx", {spart: sraw[: fm.start(2)] + b"1+" + sraw[fm.start(2) :]}
    )
    sp = prove(small, sbad, sops)
    assert cells_named(sp, "formula_changed") == {fm.group(1).decode()} and kinds(sp) == {"formula_changed"}


def test_names_a_changed_formula_of_an_appended_row(
    s01: tuple[Path, Path, list[Any]], tmp_path: Path
) -> None:
    src, good, ops = s01
    part = "xl/worksheets/sheet6.xml"
    bad = edit_member(
        good, tmp_path / "bad.xlsx", part, lambda r: r.replace(b"<f>E1212*F1212</f>", b"<f>E1212*F1211</f>")
    )
    p = prove(src, bad, ops)
    assert cells_named(p, "formula_changed") == {"H1212"}


def test_names_a_changed_style_index(s01: tuple[Path, Path, list[Any]], tmp_path: Path) -> None:
    src, good, ops = s01
    part = "xl/worksheets/sheet6.xml"

    def restyle(raw: bytes) -> bytes:
        out = re.sub(
            rb'<c r="F5" s="(\d+)"', lambda m: b'<c r="F5" s="%d"' % (int(m.group(1)) + 1), raw, count=1
        )
        # and the style of a planned cell of the appended row
        return out.replace(b'<c r="F1212" s="3">', b'<c r="F1212" s="4">', 1)

    bad = edit_member(good, tmp_path / "bad.xlsx", part, restyle)
    p = prove(src, bad, ops)
    assert kinds(p) == {"style_changed"}
    assert cells_named(p, "style_changed") == {"F5", "F1212"}


def test_names_an_untouched_part(s01: tuple[Path, Path, list[Any]], tmp_path: Path) -> None:
    src, good, ops = s01
    bad = edit_member(
        good, tmp_path / "bad.xlsx", "xl/styles.xml", lambda r: r.replace(b"<fonts", b"<fonts ", 1)
    )
    p = prove(src, bad, ops)
    assert parts_named(p) == {"xl/styles.xml"} and kinds(p) == {"part_changed"}
    # same content, another time stamp in the local header only: the raw record differs
    data = bytearray(good.read_bytes())
    off = zipfile.ZipFile(good).getinfo("docProps/app.xml").header_offset
    data[off + 10] ^= 0x01
    bad2 = tmp_path / "bad2.xlsx"
    bad2.write_bytes(bytes(data))
    assert zipfile.ZipFile(bad2).read("docProps/app.xml") == zipfile.ZipFile(good).read("docProps/app.xml")
    p2 = prove(src, bad2, ops)
    assert parts_named(p2) == {"docProps/app.xml"}


def test_names_a_count(s01: tuple[Path, Path, list[Any]], tmp_path: Path) -> None:
    src, good, ops = s01
    # an added part
    extra = tmp_path / "extra.xlsx"
    extra.write_bytes(good.read_bytes())
    with zipfile.ZipFile(extra, "a") as z:
        z.writestr("xl/extra.xml", "<x/>")
    p = prove(src, extra, ops)
    assert "count_changed" in kinds(p) and "xl/extra.xml" in parts_named(p, "part_changed")
    # a merge removed from a touched sheet
    msrc = STRUCTURE / "merged_cells.xlsx"
    mname = openpyxl.load_workbook(msrc).worksheets[0].title
    mops = [W(mname, "Z40", num("1"), 0)]
    mgood = tmp_path / "m.xlsx"
    apply_cell_ops(msrc, mops, mgood)
    mpart = sheet_parts(msrc)[mname]
    raw = zipfile.ZipFile(mgood).read(mpart)
    m = re.search(rb'<mergeCell ref="[^"]+"/>', raw)
    assert m
    no_merge = raw[: m.start()] + raw[m.end() :]
    no_merge = re.sub(
        rb'<mergeCells count="(\d+)"', lambda x: b'<mergeCells count="%d"' % (int(x.group(1)) - 1), no_merge
    )
    bad = replace_members(mgood, tmp_path / "bad.xlsx", {mpart: no_merge})
    p = prove(msrc, bad, mops)
    counts = [v for v in p.violations if v.kind == "count_changed"]
    assert counts and counts[0].expected.endswith(
        "merges=" + str(len(openpyxl.load_workbook(msrc)[mname].merged_cells.ranges))
    )
    assert "part_changed" in kinds(p)  # the worksheet changed outside its cells


def test_names_a_value_mismatch_and_a_missing_cell(s01: tuple[Path, Path, list[Any]]) -> None:
    src, good, ops = s01
    wrong = [ops[0], W("FX", "B3", num("3.674"), 1)]
    p = prove(src, good, wrong)
    assert kinds(p) == {"value_mismatch"} and cells_named(p, "value_mismatch") == {"B3"}
    assert p.violations[0].expected == "number:3.674" and p.violations[0].actual == "number:3.673"
    p = prove(src, good, [*ops, W("FX", "Q77", num("1"), 2)])
    assert cells_named(p, "missing_cell") == {"Q77"}


def test_names_an_edited_shared_string(tmp_path: Path) -> None:
    src = STRUCTURE / "rich_text.xlsx"
    name = openpyxl.load_workbook(src).worksheets[0].title
    ops = [W(name, "J1", txt("new one"), 0)]
    good = tmp_path / "g.xlsx"
    apply_cell_ops(src, ops, good)
    assert prove(src, good, ops).ok

    def renumber(raw: bytes) -> bytes:
        first = re.search(rb"<si>.*?</si>", raw, re.S)
        assert first
        return raw[: first.start()] + raw[first.end() :].replace(b"</sst>", first.group(0) + b"</sst>")

    bad = edit_member(good, tmp_path / "b.xlsx", "xl/sharedStrings.xml", renumber)
    p = prove(src, bad, ops)
    assert "xl/sharedStrings.xml" in parts_named(p, "part_changed")
    # an unplanned new entry
    bad2 = edit_member(
        good,
        tmp_path / "b2.xlsx",
        "xl/sharedStrings.xml",
        lambda r: r.replace(b"</sst>", b"<si><t>sneaky</t></si></sst>"),
    )
    p2 = prove(src, bad2, ops)
    assert any(v.actual and "sneaky" in v.actual for v in p2.violations)


def test_names_a_wrong_table_ref_and_workbook_change(
    s01: tuple[Path, Path, list[Any]], tmp_path: Path
) -> None:
    src, good, ops = s01
    bad = edit_member(
        good,
        tmp_path / "t.xlsx",
        "xl/tables/table1.xml",
        lambda r: r.replace(b'ref="A1:J1212"', b'ref="A1:J1213"', 1),
    )
    p = prove(src, bad, ops)
    assert parts_named(p, "part_changed") == {"xl/tables/table1.xml"}
    assert any(v.expected == "table ref A1:J1212" and v.actual == "A1:J1213" for v in p.violations)
    bad2 = edit_member(
        good,
        tmp_path / "w.xlsx",
        "xl/workbook.xml",
        lambda r: (
            r.replace(b"<sheets>", b"<sheets><!-- x -->", 1)
            if b"<sheets>" in r
            else r.replace(b"<workbookPr", b'<workbookPr filterPrivacy="1"', 1)
        ),
    )
    p2 = prove(src, bad2, ops)
    assert parts_named(p2, "part_changed") == {"xl/workbook.xml"}
    # a plan with appends but no calcPr change
    bad3 = replace_members(
        good, tmp_path / "c.xlsx", {"xl/workbook.xml": zipfile.ZipFile(src).read("xl/workbook.xml")}
    )
    p3 = prove(src, bad3, ops)
    assert any(v.expected == 'calcPr fullCalcOnLoad="1"' for v in p3.violations)


def test_calc_chain_untouched_and_entries_checked(tmp_path: Path) -> None:
    scen = {n: (s, o) for n, s, o in _purchases_scenarios(tmp_path)}
    src, ops = scen["calc_chain"]
    good = tmp_path / "g.xlsx"
    apply_cell_ops(src, ops, good)
    assert prove(src, good, ops).ok
    bad = edit_member(
        good, tmp_path / "b.xlsx", "xl/calcChain.xml", lambda r: r.replace(b'r="B1"', b'r="A1"')
    )
    p = prove(src, bad, ops)
    assert parts_named(p, "part_changed") == {"xl/calcChain.xml"}
    assert cells_named(p, "formula_changed") == {"A1"}  # the chain now names a value cell


def test_report_cross_checks(s01: tuple[Path, Path, list[Any]], tmp_path: Path) -> None:
    src, _good, ops = s01
    dst = tmp_path / "r.xlsx"
    report = apply_cell_ops(src, ops, dst)
    assert prove(src, dst, ops, report=report).ok
    wrong = report.model_copy(update={"parts_changed": [*report.parts_changed, "xl/styles.xml"]})
    assert parts_named(prove(src, dst, ops, report=wrong)) == {"xl/styles.xml"}
    # PatchReport.cells_styled (X2 proposal): honoured when present, compared with the proof's own set
    ns = SimpleNamespace(
        output_sha256=report.output_sha256, parts_changed=report.parts_changed, cells_styled=[]
    )
    p = prove(src, dst, ops, report=ns)  # type: ignore[arg-type]
    assert p.ok  # the S01 style row has no styled empty cells inside the table
    body = (
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" s="1"/></row>'
        '<row r="2"><c r="A2"><v>1</v></c><c r="B2"><f>A2*2</f><v>2</v></c><c r="C2" s="1"/></row>'
    )
    s2 = make_xlsx(tmp_path / "st.xlsx", sheet(body), sst=["N", "D"])
    aops = [A("S", 3, 2, {"A3": num("5")}, ["B3"])]
    d2 = tmp_path / "st_out.xlsx"
    rep2 = apply_cell_ops(s2, aops, d2)
    ok = SimpleNamespace(
        output_sha256=rep2.output_sha256, parts_changed=rep2.parts_changed, cells_styled=[("S", "C3")]
    )
    assert prove(s2, d2, aops, report=ok).ok  # type: ignore[arg-type]
    bad = SimpleNamespace(
        output_sha256=rep2.output_sha256, parts_changed=rep2.parts_changed, cells_styled=[("S", "A3")]
    )
    pb = prove(s2, d2, aops, report=bad)  # type: ignore[arg-type]
    assert cells_named(pb, "extra_cell") == {"A3"} and cells_named(pb, "missing_cell") == {"C3"}
    # the styled cell itself: a value there is an extra cell; another style a style violation
    bad_out = edit_member(
        d2,
        tmp_path / "st_bad.xlsx",
        "xl/worksheets/sheet1.xml",
        lambda r: r.replace(b'<c r="C3" s="1"/>', b'<c r="C3" s="2"/>'),
    )
    assert cells_named(prove(s2, bad_out, aops), "style_changed") == {"C3"}


def test_cached_values_declared_and_undeclared(tmp_path: Path) -> None:
    src = PURCHASES / "Purchases.xlsx"
    ops = [s01_op()]
    dst = tmp_path / "p.xlsx"
    apply_cell_ops(src, ops, dst)
    values = {
        ("PO_Lines", "H1212"): {"type": "number", "value": "1250"},
        ("PO_Lines", "I1212"): {"type": "number", "value": "3.6725"},
        ("PO_Lines", "J1212"): {"type": "text", "value": "متن"},
        ("PO_Lines", "H3"): None,
    }
    inject_cached_values(dst, values)
    assert prove(src, dst, ops, cached_values=values).ok
    # undeclared injection: the formula cells changed beyond the plan
    p = prove(src, dst, ops)
    assert cells_named(p, "value_mismatch") == {"H1212", "I1212", "J1212"}
    assert cells_named(p, "extra_cell") == {"H3"}
    # declared value differs from what is in the file
    wrong = {**values, ("PO_Lines", "H1212"): {"type": "number", "value": "1251"}}
    assert cells_named(prove(src, dst, ops, cached_values=wrong), "value_mismatch") == {"H1212"}


def test_unreadable_result_is_a_violation_not_an_error(
    s01: tuple[Path, Path, list[Any]], tmp_path: Path
) -> None:
    src, good, ops = s01
    cut = tmp_path / "cut.xlsx"
    cut.write_bytes(good.read_bytes()[:-30])
    p = prove(src, cut, ops)
    assert not p.ok and p.violations[0].part is None and "unreadable" in (p.violations[0].actual or "")
    junk = tmp_path / "junk.xlsx"
    junk.write_bytes(b"not a zip")
    assert not prove(src, junk, ops).ok


# --- acceptance: 200 random single-byte mutations of untouched parts ------------------------------


def _untouched_spans(src: Path, dst: Path) -> list[tuple[str, int, int]]:
    """(member, start, end) byte spans in dst of the records and directory entries of unchanged members."""
    with zipfile.ZipFile(src) as za, zipfile.ZipFile(dst) as zb:
        same = {n for n in zb.namelist() if za.read(n) == zb.read(n)}
    data = dst.read_bytes()
    entries, cd_off, _eocd = _layout(data)
    order = sorted(entries, key=lambda e: e["off"])
    spans = []
    for i, e in enumerate(order):
        end = order[i + 1]["off"] if i + 1 < len(order) else cd_off
        if e["name"] in same:
            spans.append((e["name"], e["off"], end))
            spans.append((e["name"], e["cd_start"], e["cd_end"]))
    return spans


def _mutation_cases(tmp: Path) -> list[tuple[Path, Path, list[Any]]]:
    cases = []
    for path in [*T0, PURCHASES / "Logistics.xlsx"]:
        ops = pick_ops(path)
        dst = tmp / f"m_{path.stem}{path.suffix}"
        apply_cell_ops(path, ops, dst)
        cases.append((path, dst, ops))
    src = PURCHASES / "Purchases.xlsx"
    ops = [s01_op(), W("FX", "B3", num("3.673"), 1)]
    dst = tmp / "m_purchases.xlsx"
    apply_cell_ops(src, ops, dst)
    cases.append((src, dst, ops))
    return cases


def test_200_random_single_byte_mutations_of_untouched_parts_are_caught(tmp_path: Path) -> None:
    rng = random.Random(5)
    cases = _mutation_cases(tmp_path)
    spans = {dst: _untouched_spans(src, dst) for src, dst, _ in cases}
    caught = 0
    for k in range(200):
        # mostly the small fixtures (fast), every 10th on Purchases.xlsx
        src, dst, ops = cases[-1] if k % 10 == 9 else cases[k % (len(cases) - 1)]
        member, start, end = rng.choice(spans[dst])
        pos = rng.randrange(start, end)
        data = bytearray(dst.read_bytes())
        data[pos] ^= rng.randint(1, 255)
        bad = tmp_path / f"mut{dst.suffix}"
        bad.write_bytes(bytes(data))
        p = prove(src, bad, ops)
        assert not p.ok, (dst.name, member, pos)
        named = parts_named(p)
        assert member in named or None in named or "count_changed" in kinds(p), (
            member,
            pos,
            p.violations[:3],
        )
        caught += 1
    assert caught == 200


# --- acceptance: self_test on every fixture -------------------------------------------------------


@pytest.mark.parametrize("path", ALL, ids=_id)
def test_self_test_passes_on_every_fixture(path: Path) -> None:
    st = self_test(path)
    assert st.noop.ok, st.noop.detail
    assert st.reversible.ok, st.reversible.detail


def test_self_test_fails_with_a_patcher_that_touches_more(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real = patcher_mod.apply_cell_ops

    def sloppy(src: Any, ops: Any, dst: Any, *, file_id: str | None = None) -> Any:
        ops = list(ops)
        if ops:  # also writes one cell nobody asked for
            first = ops[0]
            ops.append(
                first.model_copy(update={"cell": "AZ999", "value": NumberValue(type="number", value="9")})
            )
        return real(src, ops, dst, file_id=file_id)

    monkeypatch.setattr(patcher_mod, "apply_cell_ops", sloppy)
    st = self_test(STRUCTURE / "plain_table.xlsx")
    assert st.noop.ok
    assert not st.reversible.ok and "extra_cell" in (st.reversible.detail or "")

    def corrupting(src: Any, ops: Any, dst: Any, *, file_id: str | None = None) -> Any:
        rep = real(src, ops, dst, file_id=file_id)
        data = bytearray(Path(dst).read_bytes())
        data[40] ^= 0xFF  # inside the first member's record
        Path(dst).write_bytes(bytes(data))
        return rep

    monkeypatch.setattr(patcher_mod, "apply_cell_ops", corrupting)
    st = self_test(STRUCTURE / "plain_table.xlsx")
    assert not st.noop.ok and not st.reversible.ok


def test_self_test_on_a_workbook_without_input_cells(tmp_path: Path) -> None:
    src = make_xlsx(tmp_path / "f.xlsx", sheet('<row r="1"><c r="A1"><f>1+1</f><v>2</v></c></row>'))
    st = self_test(src)
    assert st.noop.ok and st.reversible.ok
    copy = tmp_path / "copy.xlsx"
    shutil.copy(src, copy)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["copy.xlsx", "f.xlsx"]  # nothing written beside it
