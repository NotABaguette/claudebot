"""X1 safety: XML bombs, external entities, zip bombs, limits and malformed packages are refused."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from xlsx_build import DECL, NS, build, read_parts, sheet_xml, write_parts

from desk.xlsx import reader as R
from desk.xlsx.fingerprint import content_fingerprint, fingerprint

FIX = Path(__file__).resolve().parents[2] / "fixtures"
PLAIN = FIX / "structure" / "plain_table.xlsx"


def _with(tmp_path: Path, part: str, data: bytes | str, name: str = "x.xlsx") -> Path:
    parts = read_parts(PLAIN)
    parts[part] = data.encode() if isinstance(data, str) else data
    return write_parts(tmp_path / name, parts, order=list(parts))


@pytest.mark.parametrize(
    ("part", "payload"),
    [
        # external entity in the workbook part (would read a local file or fetch a URL)
        (
            "xl/workbook.xml",
            DECL + '<!DOCTYPE w [<!ENTITY x SYSTEM "file:///etc/passwd">]>' + f"<workbook {NS}/>",
        ),
        # parameter entity pointing at the network
        (
            "xl/styles.xml",
            DECL + '<!DOCTYPE s [<!ENTITY % p SYSTEM "http://example.invalid/x.dtd"> %p;]><styleSheet/>',
        ),
        # billion laughs inside a worksheet (the streamed path)
        (
            "xl/worksheets/sheet1.xml",
            DECL + '<!DOCTYPE w [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
            f'<worksheet {NS}><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>&b;</t></is></c></row>'
            "</sheetData></worksheet>",
        ),
        # a DTD without entities is refused too
        ("_rels/.rels", '<?xml version="1.0"?><!DOCTYPE Relationships SYSTEM "x.dtd"><Relationships/>'),
        # UTF-16 encoded part with a DOCTYPE
        (
            "xl/sharedStrings.xml",
            ('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE sst [<!ENTITY z "z">]><sst/>').encode(
                "utf-16"
            ),
        ),
    ],
)
def test_dtd_and_entities_are_refused_at_the_door(tmp_path: Path, part: str, payload: str | bytes) -> None:
    path = _with(tmp_path, part, payload)
    for call in (lambda: list(R.read_cells(path)), lambda: R.read_structure(path), lambda: fingerprint(path)):
        with pytest.raises(R.UnsafeWorkbook) as ei:
            call()
        assert ei.value.reason.params["cause"] == "xml_dtd"
        assert ei.value.reason.params["part"] == part


def test_t0_xml_bomb_never_reaches_a_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    real = R.etree.iterparse

    def spy(*a: object, **k: object) -> object:
        calls.append("lxml")
        return real(*a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(R.etree, "iterparse", spy)
    with pytest.raises(R.UnsafeWorkbook):
        R.validate(FIX / "structure" / "xml_bomb.xlsx")
    assert calls == []


def test_defusedxml_path_refuses_a_dtd_even_past_the_prolog_check(tmp_path: Path) -> None:
    pkg = R.open_package(PLAIN)
    try:
        pkg.read = lambda name, cap=None: DECL.encode() + b'<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'  # type: ignore[method-assign]
        with pytest.raises(R.UnsafeWorkbook):
            pkg.xml("xl/workbook.xml")
    finally:
        pkg.close()


def test_zip_bomb_by_ratio_is_refused(tmp_path: Path) -> None:
    rows = '<row r="1"><c r="A1"><v>1</v></c></row>' + "<!-- padding -->" * 400_000  # ~6 MB, deflates ~1000:1
    path = build(tmp_path / "bomb.xlsx", [("S", sheet_xml(rows))])
    limits = R.ReaderLimits(ratio_floor_bytes=1 * R.MiB, max_ratio=100)
    with pytest.raises(R.UnsafeWorkbook) as ei:
        R.read_structure(path, limits=limits)
    assert ei.value.reason.params["cause"] == "zip_bomb"
    assert R.read_structure(path).sheets[0].name == "S"  # default limits admit it


def test_streaming_limit_holds_even_when_the_header_lies() -> None:
    raw = io.BytesIO(b"x" * 10_000)
    lim = R._Limited(raw, 4096, "xl/worksheets/sheet1.xml")
    with pytest.raises(R.UnsafeWorkbook) as ei:
        while lim.read(1000):
            pass
    assert ei.value.reason.params["cause"] == "zip_bomb"


def test_size_count_and_part_limits(tmp_path: Path) -> None:
    with pytest.raises(R.WorkbookUnreadable) as ei:
        R.read_structure(PLAIN, limits=R.ReaderLimits(max_file_bytes=1000))
    assert ei.value.reason.code == "file_too_large"
    with pytest.raises(R.UnsafeWorkbook):
        R.read_structure(PLAIN, limits=R.ReaderLimits(max_parts=3))
    with pytest.raises(R.UnsafeWorkbook):
        R.read_structure(PLAIN, limits=R.ReaderLimits(max_part_bytes=1000))
    with pytest.raises(R.UnsafeWorkbook):
        R.read_structure(PLAIN, limits=R.ReaderLimits(max_total_bytes=5000))
    with pytest.raises(R.UnsafeWorkbook):
        list(R.read_cells(PLAIN, limits=R.ReaderLimits(max_shared_strings=3)))


@pytest.mark.parametrize("name", ["../evil.xml", "/abs.xml", "xl\\back.xml"])
def test_unsafe_part_names_are_refused(tmp_path: Path, name: str) -> None:
    path = tmp_path / "n.xlsx"
    with zipfile.ZipFile(path, "w") as z:
        for k, v in read_parts(PLAIN).items():
            z.writestr(k, v)
        z.writestr(name, b"<x/>")
    with pytest.raises(R.UnsafeWorkbook):
        R.validate(path)


def test_duplicate_part_names_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "dup.xlsx"
    parts = read_parts(PLAIN)
    with zipfile.ZipFile(path, "w") as z:  # OPC part names are case-insensitive
        for k, v in parts.items():
            z.writestr(k, v)
        z.writestr("XL/Workbook.xml", parts["xl/workbook.xml"])
    with pytest.raises(R.UnsafeWorkbook) as ei:
        R.validate(path)
    assert ei.value.reason.params["cause"] == "duplicate_part"


def test_not_a_zip_and_ole_container_are_typed_errors(tmp_path: Path) -> None:
    junk = tmp_path / "junk.xlsx"
    junk.write_bytes(b"this is not a workbook")
    with pytest.raises(R.WorkbookUnreadable) as ei:
        R.read_structure(junk)
    assert ei.value.reason.params["cause"] == "not_zip"
    ole = tmp_path / "enc.xlsx"
    ole.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 504)
    with pytest.raises(R.WorkbookUnreadable) as ei:
        content_fingerprint(ole)
    assert ei.value.reason.params["cause"] == "ole_container"
    with pytest.raises(R.WorkbookUnreadable):
        R.read_structure(tmp_path / "missing.xlsx")


def test_malformed_xml_is_unreadable_not_a_crash(tmp_path: Path) -> None:
    path = _with(
        tmp_path, "xl/worksheets/sheet1.xml", DECL + f'<worksheet {NS}><sheetData><row r="1"><c r="A1">'
    )
    with pytest.raises(R.WorkbookUnreadable) as ei:
        list(R.read_cells(path))
    assert not isinstance(ei.value, R.UnsafeWorkbook)


def test_relationship_targets_cannot_escape_the_package(tmp_path: Path) -> None:
    parts = read_parts(PLAIN)
    rels = (
        parts["xl/_rels/workbook.xml.rels"].decode().replace("worksheets/sheet1.xml", "../../../etc/passwd")
    )
    parts["xl/_rels/workbook.xml.rels"] = rels.encode()
    path = write_parts(tmp_path / "esc.xlsx", parts, order=list(parts))
    with pytest.raises(R.WorkbookUnreadable):
        list(R.read_cells(path))
