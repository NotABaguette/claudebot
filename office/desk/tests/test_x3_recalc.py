"""X3 calculation engines without a real engine: comparison, reference parsing, link-cache refresh,
process control (crash, hang, failure) with stand-in binaries, input refusals, and the Aspose adapter
against a FAKE ``aspose.cells`` (tests/fake_aspose; it computes nothing, see its docstring)."""

from __future__ import annotations

import random
import time
from decimal import Decimal
from pathlib import Path

import pytest
from x3_util import FAKE_ASPOSE, PURCHASES, STRUCTURE, Workbook, alive, fake_engine, simple_book

from desk.interfaces import Disagreement, PrecedentTracer, RecalcResult, Recalculator, WorkbookRef
from desk.model.graph import FormulaDependencyGraph
from desk.types import (
    BoolValue,
    DateCellValue,
    EmptyValue,
    ErrorValue,
    ExcelError,
    NumberValue,
    TextValue,
    ValueSource,
)
from desk.xlsx import recalc as rc
from desk.xlsx.reader import UnsafeWorkbook, read_cells, read_external_cache
from desk.xlsx.recalc import (
    AsposeRecalculator,
    AsposeTracer,
    EngineUnavailable,
    LibreOfficeRecalculator,
    RecalcError,
    RecalcTimeout,
    cached_formula_values,
    compare,
    compare_values,
    same_value,
)


def N(v: str) -> NumberValue:
    return NumberValue(type="number", value=Decimal(v))


def T(v: str) -> TextValue:
    return TextValue(type="text", value=v)


# ===========================================================================
# comparison
# ===========================================================================


def test_same_value_tolerance_and_types() -> None:
    assert same_value(N("12918256.441599999"), N("12918256.4416"))
    assert not same_value(N("100"), N("100.001"))
    assert same_value(N("100"), N("100.001"), rel_tol=Decimal("1e-4"))
    assert same_value(N("0"), N("1e-12"))
    assert not same_value(N("0"), N("1e-6"))
    assert same_value(N("0"), N("1e-6"), abs_tol=Decimal("1e-5"))
    d = DateCellValue(type="date", value="2025-12-01", serial=Decimal("45992"))
    assert same_value(d, N("45992")) and same_value(N("45992"), d)
    assert not same_value(d, N("45993"))
    assert same_value(EmptyValue(type="empty"), T("")) and same_value(None, EmptyValue(type="empty"))
    assert not same_value(T("1"), N("1"))
    assert not same_value(T("ی"), T("ي"))  # Persian and Arabic yeh are different text
    assert same_value(BoolValue(type="bool", value=True), BoolValue(type="bool", value=True))
    assert not same_value(BoolValue(type="bool", value=True), N("1"))
    e1 = ErrorValue(type="error", value=ExcelError.na)
    assert same_value(e1, ErrorValue(type="error", value=ExcelError.na))
    assert not same_value(e1, ErrorValue(type="error", value=ExcelError.ref))
    assert not same_value(N("1"), None)


def _result(engine: str, values: dict, uncomputed: set = frozenset()) -> RecalcResult:  # type: ignore[assignment]
    return RecalcResult(engine=engine, version="t", values=values, uncomputed=frozenset(uncomputed))  # type: ignore[arg-type]


def test_compare_reports_per_cell_disagreements_and_uncomputed() -> None:
    k1, k2, k3, k4 = (("b", "S", f"A{i}") for i in range(1, 5))
    a = _result("libreoffice", {k1: N("1"), k2: N("2.0000000000001"), k3: N("3")}, set())
    b = _result("aspose", {k1: N("1.5"), k2: N("2"), k4: N("4")}, {k3})
    got = compare(a, b)
    assert got == [
        Disagreement(k1, N("1"), N("1.5")),
        Disagreement(k3, N("3"), None),
        Disagreement(k4, None, N("4")),
    ]
    assert compare(a, b, include_uncomputed=False) == [
        Disagreement(k1, N("1"), N("1.5")),
        Disagreement(k4, None, N("4")),
    ]
    assert compare(a, a) == []
    both = _result("aspose", {}, {k1, k2, k3})
    assert all(d.key != k1 for d in compare(_result("libreoffice", {}, {k1}), both))
    assert compare_values({k1: N("1")}, {k1: N("1.0")}) == []
    assert compare_values({k1: N("1")}, {k1: N("2")}, keys=[k2]) == []


def test_cached_formula_values_reads_exact_decimals() -> None:
    cv = cached_formula_values(PURCHASES / "Logistics.xlsx", key="fil_logistics")
    assert cv[("fil_logistics", "Dashboard", "B2")] == N("12918256.441599999")
    assert all(k[0] == "fil_logistics" for k in cv)
    assert len(cv) == sum(1 for c in read_cells(PURCHASES / "Logistics.xlsx") if c.formula)


# ===========================================================================
# reference parsing (LibreOffice flat ODF formulas)
# ===========================================================================


def test_odf_formula_references() -> None:
    names = {
        "ORDEREDTOTAL": ("range", "$Summary.$C$35"),
        "CODES": ("range", "$Suppliers.$A$2:.$A$31"),
        "VATRATE": ("expression", "0.05"),
        "S2!LOCAL": ("range", "$S2.$B$1"),
    }
    order = ["S1", "S2", "S3", "خرید"]
    f = rc._odf_formula_refs
    assert f("of:=[.D2]+[.F2]", "S1", order, names) == ["'S1'!D2", "'S1'!F2"]
    assert f("of:=SUM([$Invoices.$J:.$J])", "S1", order, names) == ["'Invoices'!J:J"]
    assert f("of:=SUM([$Invoices.$2:.$5])", "S1", order, names) == ["'Invoices'!2:5"]
    assert f("of:=ROUND(SUM([$L.$J$2:.$J$9])-OrderedTotal;2)*VATRate", "S1", order, names) == [
        "'L'!J2:J9",
        "'Summary'!C35",
    ]
    assert f("of:=COUNTIF(Codes;[.A1])", "S1", order, names) == ["'Suppliers'!A2:A31", "'S1'!A1"]
    assert f("of:=Local+1", "S2", order, names) == ["'S2'!B1"]
    assert f("of:=Local+1", "S1", order, names) == []
    assert f("of:=SUM([$S1.A1:$S3.B2])", "S1", order, names) == ["'S1'!A1:B2", "'S2'!A1:B2", "'S3'!A1:B2"]
    assert f("of:=[$'خرید'.$A$1]&\"[.Z9]\"", "S1", order, names) == ["'خرید'!A1"]
    assert f("of:=[$'it''s'.B3]", "S1", order, names) == ["'it''s'!B3"]
    url = "of:=INDEX(['file:///tmp/x/Purchases.xlsx'#$PO.$C$2:.$C$309];1)"
    assert f(url, "S1", order, names) == ["'[Purchases.xlsx]PO'!C2:C309"]
    assert f("of:=[.#REF!]+1", "S1", order, names) == [".#REF!"]  # an engine error stays unparseable


def test_network_and_dde_detection() -> None:
    for formula in (
        '=WEBSERVICE("http://x")',
        '=_xlfn.IMAGE("https://x/a.png")',
        '=RTD("srv",,"a")',
        "=STOCKHISTORY(A1,A2)",
        "=cmd|'/c calc'!A0",
        '=A1+DDE("x","y","z")',
    ):
        assert rc._reaches_outside(formula), formula
    for formula in ("=SUM(A1:A3)", '="WEBSERVICE(x)"', '=HYPERLINK("http://x","go")', "=IMAGES(1)"):
        assert not rc._reaches_outside(formula), formula


# ===========================================================================
# external-link cache refresh
# ===========================================================================


def test_link_cache_refresh_writes_every_value_kind(tmp_path: Path) -> None:
    wb = Workbook()
    ws = wb.add_sheet("Main")
    wb.add_external_link("Other.xlsx", ["Data", "Empty"], {"Data": {"A1": 1, "B2": "old"}})
    ws.set("A1", 1, "[1]Data!A1")
    path = tmp_path / "Main.xlsx"
    wb.save(str(path))
    cells = {
        "Data": {
            (1, 1): N("2.5"),
            (2, 2): T("نو & <new>"),
            (3, 1): BoolValue(type="bool", value=True),
            (3, 2): ErrorValue(type="error", value=ExcelError.na),
            (4, 1): DateCellValue(type="date", value="2025-12-01", serial=Decimal("45992")),
        }
    }
    assert rc._refresh_link_cache(path, "xl/externalLinks/externalLink1.xml", ["Data", "Empty"], cells) == 5
    got = {(c.sheet, c.ref): c.value for c in read_external_cache(path)}
    assert got == {
        ("Data", "A1"): Decimal("2.5"),
        ("Data", "B2"): "نو & <new>",
        ("Data", "A3"): True,
        ("Data", "B3"): ExcelError.na,
        ("Data", "A4"): Decimal("45992"),
    }
    assert [c.formula for c in read_cells(path)] == ["=[1]Data!A1"]


# ===========================================================================
# process control with stand-in binaries
# ===========================================================================


@pytest.fixture
def book(tmp_path: Path) -> Path:
    return simple_book(tmp_path / "b.xlsx", {"A1": (2, None), "A2": (4, "A1*2")})


def test_engine_crash_is_a_typed_error_and_cleans_up(tmp_path: Path, book: Path) -> None:
    exe = fake_engine(tmp_path / "soffice", "kill -SEGV $$")
    work = tmp_path / "work"
    with pytest.raises(RecalcError) as ei:
        LibreOfficeRecalculator(exe, work_root=work).recalculate([book], book, timeout_s=30)
    assert ei.value.reason.code == "recalc_failed"
    assert ei.value.reason.params["cause"] == "crashed" and ei.value.reason.params["signal"] == 11
    assert list(work.iterdir()) == []


def test_engine_failure_and_missing_output(tmp_path: Path, book: Path) -> None:
    exe = fake_engine(tmp_path / "soffice", "echo 'cannot open' >&2; exit 3")
    with pytest.raises(RecalcError) as ei:
        LibreOfficeRecalculator(exe).recalculate([book], book, timeout_s=30)
    assert ei.value.reason.params["cause"] == "exit" and ei.value.reason.params["status"] == 3
    assert "cannot open" in ei.value.reason.params["log"]
    exe = fake_engine(tmp_path / "soffice2", "exit 0")
    with pytest.raises(RecalcError) as ei:
        LibreOfficeRecalculator(exe).recalculate([book], book, timeout_s=30)
    assert ei.value.reason.params["cause"] == "no_output"


def test_hung_engine_is_killed_with_its_children(tmp_path: Path, book: Path) -> None:
    pids = tmp_path / "pids"
    exe = fake_engine(tmp_path / "soffice", f"sleep 300 & echo $! > {pids}; echo $$ >> {pids}; wait")
    work = tmp_path / "work"
    t0 = time.monotonic()
    with pytest.raises(RecalcTimeout) as ei:
        LibreOfficeRecalculator(exe, work_root=work).recalculate([book], book, timeout_s=2)
    assert time.monotonic() - t0 < 15
    assert ei.value.reason.params["cause"] == "timeout"
    for pid in map(int, pids.read_text().split()):
        for _ in range(50):
            if not alive(pid):
                break
            time.sleep(0.1)
        assert not alive(pid), f"process {pid} survived the timeout"
    assert list(work.iterdir()) == []


def test_missing_engine_and_bad_inputs(tmp_path: Path, book: Path) -> None:
    with pytest.raises(EngineUnavailable):
        LibreOfficeRecalculator(str(tmp_path / "nope")).recalculate([book], book)
    never = fake_engine(tmp_path / "soffice", "touch " + str(tmp_path / "called") + "; exit 1")
    lo = LibreOfficeRecalculator(never)
    with pytest.raises(UnsafeWorkbook):
        lo.recalculate([STRUCTURE / "xml_bomb.xlsx"], STRUCTURE / "xml_bomb.xlsx")
    other = tmp_path / "x" / "b.xlsx"
    other.parent.mkdir()
    other.write_bytes(book.read_bytes())
    with pytest.raises(RecalcError) as ei:
        lo.recalculate([book, other], book)
    assert ei.value.reason.params["cause"] == "duplicate_name"
    with pytest.raises(RecalcError) as ei:
        lo.recalculate([tmp_path / "missing.xlsx"], tmp_path / "missing.xlsx")
    assert ei.value.reason.params["cause"] == "missing_input"
    with pytest.raises(RecalcError) as ei:
        LibreOfficeRecalculator(never, limits=rc.RecalcLimits(max_files=1)).recalculate([book, other], book)
    assert ei.value.reason.params["cause"] == "too_many_files"
    assert not (tmp_path / "called").exists()  # refused before any engine ran


def test_profile_disables_macros_links_and_network() -> None:
    xcu = rc._profile_xcu()
    for needle in (
        '"Link" oor:op="fuse"><value>2<',
        '"MacroSecurityLevel" oor:op="fuse"><value>3<',
        '"DisableMacrosExecution" oor:op="fuse"><value>true<',
        'Import/VBA"><prop oor:name="Executable" oor:op="fuse"><value>false<',
        '"OOXMLRecalcMode" oor:op="fuse"><value>0<',
        '"ooInetHTTPSProxyName" oor:op="fuse"><value>127.0.0.1<',
    ):
        assert needle in xcu, needle


def test_protocols() -> None:
    assert isinstance(LibreOfficeRecalculator(), Recalculator)
    assert isinstance(AsposeRecalculator(), Recalculator)
    assert isinstance(rc.LibreOfficeTracer(), PrecedentTracer)


# ===========================================================================
# Aspose adapter (FAKE library)
# ===========================================================================


@pytest.fixture
def licence(tmp_path: Path) -> Path:
    p = tmp_path / "Aspose.Cells.lic"
    p.write_text("<License>FAKE test licence, not an Aspose licence</License>")
    return p


@pytest.fixture
def fake(licence: Path) -> AsposeRecalculator:
    return AsposeRecalculator(licence=licence, module_path=FAKE_ASPOSE)


def test_aspose_unavailable_without_licence_or_library(tmp_path: Path, licence: Path, monkeypatch) -> None:
    monkeypatch.delenv(rc.ASPOSE_LICENCE_ENV, raising=False)
    a = AsposeRecalculator(module_path=FAKE_ASPOSE)
    assert not a.available() and "licence" in (a.unavailable_reason() or "")
    with pytest.raises(EngineUnavailable):
        a.recalculate([PURCHASES / "Purchases.xlsx"], PURCHASES / "Purchases.xlsx")
    assert not AsposeRecalculator(licence=tmp_path / "none.lic", module_path=FAKE_ASPOSE).available()
    empty = tmp_path / "empty"
    empty.mkdir()
    no_lib = AsposeRecalculator(licence=licence, module_path=empty)
    try:
        import aspose.cells  # noqa: F401  # pragma: no cover - only where the real library is installed
    except ImportError:
        assert not no_lib.available() and "aspose" in (no_lib.unavailable_reason() or "").lower()


def test_aspose_adapter_reads_values_with_aspose_provenance(fake: AsposeRecalculator) -> None:
    assert fake.available() and fake.version() == "Aspose.Cells 0.0.0-FAKE"
    files = [PURCHASES / "Purchases.xlsx", PURCHASES / "Logistics.xlsx"]
    res = fake.recalculate(files, PURCHASES / "Logistics.xlsx", key="fil_logistics")
    assert res.engine == "aspose" and res.linked == ("Purchases.xlsx",) and not res.uncomputed
    cached = cached_formula_values(PURCHASES / "Logistics.xlsx", key="fil_logistics")
    assert res.values.keys() == cached.keys()
    assert set(res.provenance.values()) == {ValueSource.aspose}
    # the fake returns the link cache, which the adapter refreshed from Purchases.xlsx's own values
    assert compare_values(cached, res.values) == []


def test_aspose_disagreement_is_reported_per_cell(licence: Path, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_ASPOSE_PERTURB", "Summary!C35=1")
    a = AsposeRecalculator(licence=licence, module_path=FAKE_ASPOSE)
    p = PURCHASES / "Purchases.xlsx"
    res = a.recalculate([p], p)
    cached = RecalcResult(engine="libreoffice", version="cached", values=cached_formula_values(p))
    got = compare(cached, res)
    assert [d.key for d in got] == [("Purchases.xlsx", "Summary", "C35")]
    assert got[0].b == N("1")


def test_aspose_worker_crash_and_timeout(licence: Path, monkeypatch, tmp_path: Path) -> None:
    p = STRUCTURE / "plain_table.xlsx"
    a = AsposeRecalculator(licence=licence, module_path=FAKE_ASPOSE, work_root=tmp_path / "w")
    assert a.available()
    monkeypatch.setenv("FAKE_ASPOSE_CRASH", "1")
    with pytest.raises(RecalcError) as ei:
        a.recalculate([p], p, timeout_s=60)
    assert ei.value.reason.params["cause"] == "crashed"
    monkeypatch.delenv("FAKE_ASPOSE_CRASH")
    monkeypatch.setenv("FAKE_ASPOSE_SLEEP", "120")
    t0 = time.monotonic()
    with pytest.raises(RecalcTimeout):
        a.recalculate([p], p, timeout_s=3)
    assert time.monotonic() - t0 < 20
    assert list((tmp_path / "w").iterdir()) == []


def test_aspose_tracer_feeds_graph_verify(fake: AsposeRecalculator) -> None:
    p = PURCHASES / "Purchases.xlsx"
    g = FormulaDependencyGraph.build([WorkbookRef("fil_purchases", p)])
    formulas = [(c.sheet, c.ref) for c in read_cells(p) if c.formula]
    sample = random.Random(11).sample(formulas, 60)
    tracer = AsposeTracer(fake)
    assert isinstance(tracer, PrecedentTracer)
    assert g.verify(tracer, sample) == []
    v = g.to_summary().verification
    assert v and v[-1].engine == "aspose" and v[-1].sampled_cells == 60


def test_area_text() -> None:
    from types import SimpleNamespace as A

    base = {
        "is_external_link": False,
        "external_file_name": "",
        "is_entire_column": False,
        "is_entire_row": False,
    }
    one = A(sheet_name="PO", start_row=1, start_column=2, end_row=1, end_column=2, is_area=False, **base)
    assert rc._area_text(one) == "'PO'!C2"
    rng = A(sheet_name="خرید", start_row=1, start_column=0, end_row=9, end_column=1, is_area=True, **base)
    assert rc._area_text(rng) == "'خرید'!A2:B10"
    col = A(
        sheet_name="I",
        start_row=0,
        start_column=9,
        end_row=1048575,
        end_column=9,
        is_area=True,
        **{**base, "is_entire_column": True},
    )
    assert rc._area_text(col) == "'I'!J:J"
    ext = A(
        sheet_name="PO",
        start_row=1,
        start_column=0,
        end_row=308,
        end_column=0,
        is_area=True,
        **{**base, "is_external_link": True, "external_file_name": "C:\\x\\Purchases.xlsx"},
    )
    assert rc._area_text(ext) == "'[Purchases.xlsx]PO'!A2:A309"


@pytest.mark.aspose
def test_real_aspose_recalculates_t1() -> None:
    """Needs aspose-cells-python and a licence ($DESK_ASPOSE_LICENSE); skipped otherwise."""
    a = AsposeRecalculator()
    if not a.available():
        pytest.skip(f"Aspose.Cells unavailable: {a.unavailable_reason()}")
    files = [PURCHASES / "Purchases.xlsx", PURCHASES / "Logistics.xlsx"]
    for main in files:
        res = a.recalculate(files, main)
        cached = cached_formula_values(main)
        assert compare_values(cached, res.values, keys=set(cached) - set(res.uncomputed)) == []
