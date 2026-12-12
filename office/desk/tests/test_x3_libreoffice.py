"""X3 acceptance on a real LibreOffice (marker ``container``).

Skipped when ``soffice`` is absent or cannot run here (for example inside the macOS sandbox, where it
lacks XPC services): a probe recalculation decides.
"""

from __future__ import annotations

import http.server
import random
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from typing import ClassVar

import pytest
from test_x2_patcher import s01_op
from x3_util import (
    FAKE_ASPOSE,
    PURCHASES,
    STRUCTURE,
    Workbook,
    alive,
    lo_expected,
    manifest,
    manifest_value,
    simple_book,
    t0_books,
    t1_books,
    vba_project_bin,
)

from desk.interfaces import WorkbookRef
from desk.model.graph import FormulaDependencyGraph
from desk.types import ErrorValue, ExcelError, NumberValue, ValueSource
from desk.xlsx.patcher import apply_cell_ops
from desk.xlsx.reader import read_cells
from desk.xlsx.recalc import (
    AsposeRecalculator,
    LibreOfficeRecalculator,
    LibreOfficeTracer,
    RecalcDetails,
    RecalcTimeout,
    cached_formula_values,
    compare,
    compare_values,
    find_soffice,
)

pytestmark = pytest.mark.container


@pytest.fixture(scope="module")
def lo(tmp_path_factory: pytest.TempPathFactory) -> LibreOfficeRecalculator:
    if find_soffice() is None:
        pytest.skip("LibreOffice (soffice) not installed")
    base = tmp_path_factory.mktemp("x3probe")
    probe = simple_book(base / "probe.xlsx", {"A1": (1, None), "A2": (2, "A1*2")})
    r = LibreOfficeRecalculator()
    try:
        r.recalculate([probe], probe, timeout_s=90)
    except Exception as exc:
        pytest.skip(f"LibreOffice is installed but cannot run here (sandboxed?): {exc}")
    return r


def _check(res: RecalcDetails, path: Path, overrides: dict[tuple[str, str], object] | None = None) -> int:
    """Every computed formula cell equals the file's cached value (or the manifest's LibreOffice value)."""
    cached = cached_formula_values(path)
    for (sheet, ref), v in (overrides or {}).items():
        cached[(path.name, sheet, ref)] = v  # type: ignore[assignment]
    keys = set(cached) - set(res.uncomputed)
    bad = compare_values(cached, res.values, keys=keys)
    assert not bad, f"{path.name}: {len(bad)} of {len(keys)} differ, e.g. {bad[:3]}"
    assert set(res.provenance) == set(res.values)
    assert set(res.provenance.values()) <= {ValueSource.libreoffice}
    return len(keys)


# ===========================================================================
# T0 and T1 values
# ===========================================================================


def test_every_t0_workbook_matches_its_cached_values(lo: LibreOfficeRecalculator) -> None:
    books = t0_books()
    assert len(books) == 18

    def one(entry: dict) -> tuple[str, int, int]:
        path = STRUCTURE / entry["file"]
        res = lo.recalculate([path], path, timeout_s=180)
        overrides = {}
        allowed_uncomputed = set()
        for d in entry.get("engine_disagreements", []):
            sheet, cell = d["cell"].rsplit("!", 1)
            overrides[(sheet.strip("'"), cell)] = lo_expected(d)
            allowed_uncomputed.add((path.name, sheet.strip("'"), cell))
        n = _check(res, path, overrides)
        # only an unknown function or a recorded engine disagreement may be uncomputed
        # (errors.xlsx: '=NOSUCHFUNCTION(1)', and '=#REF!+1' which LibreOffice reads as #NAME?)
        name_errors = {
            k
            for k, v in cached_formula_values(path).items()
            if v == ErrorValue(type="error", value=ExcelError.name)
        }
        allowed_uncomputed |= name_errors
        assert set(res.uncomputed) <= allowed_uncomputed, sorted(res.uncomputed)
        return entry["file"], n, len(res.uncomputed)

    with ThreadPoolExecutor(4) as ex:  # several conversions at once, each in its own profile
        results = list(ex.map(one, books))
    checked = sum(n for _, n, _ in results)
    assert checked > 50
    assert [f for f, _, u in results if u] == ["errors.xlsx"]


def test_every_t1_workbook_matches_its_cached_values(lo: LibreOfficeRecalculator) -> None:
    books = t1_books()
    assert len(books) == 10
    siblings = [PURCHASES / "Purchases.xlsx", PURCHASES / "خرید.xlsx", PURCHASES / "مشتريات.xlsx"]
    total = 0
    for entry in books:
        path = PURCHASES / entry["file"]
        files = [*siblings, PURCHASES / "Logistics.xlsx"] if path.parent == PURCHASES else [path]
        res = lo.recalculate(files, path, timeout_s=300)
        assert not res.uncomputed, (entry["file"], sorted(res.uncomputed)[:5])
        total += _check(res, path)
        if entry["file"] == "Logistics.xlsx":
            assert res.linked == ("Purchases.xlsx",) and res.unresolved_links == ()
    assert total > 6262 * 3


def test_manifest_check_values(lo: LibreOfficeRecalculator) -> None:
    checks = [c for c in manifest(PURCHASES)["check_values"] if c.get("formula")]
    assert checks
    by_book: dict[str, list[dict]] = {}
    for c in checks:
        by_book.setdefault(c["workbook"], []).append(c)
    files = [PURCHASES / "Purchases.xlsx", PURCHASES / "Logistics.xlsx"]
    res = lo.recalculate_many(files, [PURCHASES / b for b in by_book], timeout_s=300)
    for book, cs in by_book.items():
        for c in cs:
            sheet, cell = c["cell"].rsplit("!", 1)
            got = res[book].values[(book, sheet, cell)]
            assert compare_values({1: manifest_value(c["value"])}, {1: got}) == [], (book, c["cell"], got)  # type: ignore[dict-item]


# ===========================================================================
# a patched workbook moves the totals, also across the external link
# ===========================================================================


def test_appended_po_line_moves_summary_and_linked_logistics(
    lo: LibreOfficeRecalculator, tmp_path: Path
) -> None:
    patched = tmp_path / "Purchases.xlsx"
    apply_cell_ops(PURCHASES / "Purchases.xlsx", [s01_op(qty="1000")], patched)
    logistics = PURCHASES / "Logistics.xlsx"
    before = lo.recalculate_many(
        [PURCHASES / "Purchases.xlsx", logistics], [PURCHASES / "Purchases.xlsx", logistics], timeout_s=300
    )
    after = lo.recalculate_many([patched, logistics], [patched, logistics], timeout_s=300)
    pb, pa = before["Purchases.xlsx"], after["Purchases.xlsx"]
    lb, la = before["Logistics.xlsx"], after["Logistics.xlsx"]
    assert not pa.uncomputed and not la.uncomputed and la.linked == ("Purchases.xlsx",)
    key = ("Purchases.xlsx", "PO_Lines", "H1212")
    price = next(c.value for c in read_cells(patched, ["PO_Lines"]) if c.ref == "F1212")
    assert pa.values[key] == NumberValue(type="number", value=Decimal(1000) * price)
    total = ("Purchases.xlsx", "Summary", "C35")
    moved = Decimal(pa.values[total].value) - Decimal(pb.values[total].value)  # type: ignore[union-attr]
    amount_aed = Decimal(pa.values[("Purchases.xlsx", "PO_Lines", "J1212")].value)  # type: ignore[union-attr]
    assert moved == pytest.approx(amount_aed) and moved > 0
    dash = ("Logistics.xlsx", "Dashboard", "B2")
    assert lb.values[dash] != la.values[dash]
    assert Decimal(la.values[dash].value) == Decimal(pa.values[total].value)  # type: ignore[union-attr]
    # the engines' diff: every moved cell is reported, nothing else
    diff = {d.key for d in compare(pb, pa)}
    assert total in diff and key in diff
    assert dash in {d.key for d in compare(lb, la)}


def test_linked_workbook_missing_makes_its_readers_uncomputed(lo: LibreOfficeRecalculator) -> None:
    logistics = PURCHASES / "Logistics.xlsx"
    res = lo.recalculate([logistics], logistics, timeout_s=180)
    assert res.unresolved_links == ("Purchases.xlsx",) and res.linked == ()
    readers = set(manifest(PURCHASES)["logistics"]["cells_reading_purchases"])
    unc = {f"{s}!{r}" for _, s, r in res.uncomputed}
    assert readers <= unc
    assert ("Logistics.xlsx", "Dashboard", "B3") in res.uncomputed  # SUM over uncomputed cells


# ===========================================================================
# uncomputed, no network, no macros, timeout
# ===========================================================================


def test_unknown_function_is_uncomputed_with_its_dependents(
    lo: LibreOfficeRecalculator, tmp_path: Path
) -> None:
    p = simple_book(
        tmp_path / "unknown.xlsx",
        {
            "A1": (2, None),
            "A2": (7, "_xludf.FOOBARBAZ(A1)"),
            "A3": (8, "A2+1"),
            "A4": (4, "A1*2"),
            "A5": (10, "SUM(A3:A4)"),
        },
    )
    res = lo.recalculate([p], p, timeout_s=120)
    assert res.uncomputed == {("unknown.xlsx", "S", r) for r in ("A2", "A3", "A5")}
    assert res.values == {("unknown.xlsx", "S", "A4"): NumberValue(type="number", value=Decimal(4))}


class _Hits(http.server.BaseHTTPRequestHandler):
    hits: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        _Hits.hits.append(self.path)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"42")

    def log_message(self, *args: object) -> None:
        pass


def test_no_network_for_web_functions_or_external_links(lo: LibreOfficeRecalculator, tmp_path: Path) -> None:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Hits)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        wb = Workbook()
        ws = wb.add_sheet("S")
        wb.add_external_link(f"{url}/Book.xlsx", ["Data"], {"Data": {"A1": 5}})
        ws.set("A1", 42, f'WEBSERVICE("{url}/web")')
        ws.set("A2", 5, "[1]Data!A1")
        ws.set("A3", 47, "A1+A2")
        ws.set("A4", 3, "1+2")
        p = tmp_path / "net.xlsx"
        wb.save(str(p))
        res = lo.recalculate([p], p, timeout_s=120)
        time.sleep(0.5)
    finally:
        srv.shutdown()
    assert _Hits.hits == []
    assert res.uncomputed == {("net.xlsx", "S", r) for r in ("A1", "A2", "A3")}
    assert res.unresolved_links == (f"{url}/Book.xlsx",)
    assert res.values == {("net.xlsx", "S", "A4"): NumberValue(type="number", value=Decimal(3))}


def test_local_file_links_are_never_read(lo: LibreOfficeRecalculator, tmp_path: Path) -> None:
    """A link to a file on the engine's disk, not handed to the recalculation, is never opened:
    its real value (999) must not leak into the result, by file URL or by plain path."""
    secret_dir = tmp_path / "elsewhere"
    secret_dir.mkdir()
    secret = secret_dir / "Secret.xlsx"
    sb = Workbook()
    sb.add_sheet("Data").set("A1", 999)
    sb.save(str(secret))
    for i, target in enumerate((secret.as_uri(), str(secret))):
        wb = Workbook()
        ws = wb.add_sheet("S")
        wb.add_external_link(target, ["Data"], {"Data": {"A1": 5}})
        ws.set("A1", 5, "[1]Data!A1")
        ws.set("A2", 3, "1+2")
        p = tmp_path / f"local{i}.xlsx"
        wb.save(str(p))
        res = lo.recalculate([p], p, timeout_s=120)
        got = res.values.get((p.name, "S", "A1"))
        assert got != NumberValue(type="number", value=Decimal(999)), target
        assert (p.name, "S", "A1") in res.uncomputed, target
        assert res.values[(p.name, "S", "A2")] == NumberValue(type="number", value=Decimal(3))


def test_macros_never_run(lo: LibreOfficeRecalculator, tmp_path: Path) -> None:
    marker = tmp_path / "macro_ran.txt"
    wb = Workbook(macro=True)
    wb.code_name = "ThisWorkbook"
    ws = wb.add_sheet("Main")
    ws.code_name = "Sheet1"
    ws.set("A2", 21)
    ws.set("B2", 42, "A2*2")
    ws.set("C2", 42, "DoubleIt(A2)")
    body = (
        "Sub Auto_Open()\n"
        f'    Open "{marker}" For Output As #1\n'
        '    Print #1, "ran"\n'
        "    Close #1\n"
        "End Sub\n\n"
        "Public Function DoubleIt(x As Double) As Double\n"
        f'    Open "{marker}" For Output As #1\n'
        "    Close #1\n"
        "    DoubleIt = x * 2\n"
        "End Function\n"
    )
    wb.vba_bin = vba_project_bin(["Sheet1"], "Module1", body)
    p = tmp_path / "auto.xlsm"
    wb.save(str(p))
    res = lo.recalculate([p], p, timeout_s=120)
    assert not marker.exists()
    assert res.values[("auto.xlsm", "Main", "B2")] == NumberValue(type="number", value=Decimal(42))
    assert ("auto.xlsm", "Main", "C2") in res.uncomputed  # the VBA function was not run
    # the T0 macro workbook recalculates like any other
    t0 = lo.recalculate([STRUCTURE / "macro.xlsm"], STRUCTURE / "macro.xlsm", timeout_s=120)
    assert t0.values[("macro.xlsm", "Main", "B2")] == NumberValue(type="number", value=Decimal(42))


def test_pathological_workbook_times_out_cleanly(lo: LibreOfficeRecalculator, tmp_path: Path) -> None:
    cells = {f"A{i}": (0, f"SUMPRODUCT((ROW($B$1:$B$1048576)>{i})*1)") for i in range(1, 3001)}
    p = simple_book(tmp_path / "slow.xlsx", cells)
    work = tmp_path / "work"
    r = LibreOfficeRecalculator(work_root=work)
    t0 = time.monotonic()
    with pytest.raises(RecalcTimeout) as ei:
        r.recalculate([p], p, timeout_s=4)
    assert time.monotonic() - t0 < 20
    pid = ei.value.reason.params["pid"]
    assert not alive(pid)
    assert list(work.iterdir()) == []


# ===========================================================================
# precedent tracing and the second engine
# ===========================================================================


def test_libreoffice_tracer_verifies_the_dependency_graph(lo: LibreOfficeRecalculator) -> None:
    tracer = LibreOfficeTracer()
    g = FormulaDependencyGraph.build(
        [
            WorkbookRef("fil_purchases", PURCHASES / "Purchases.xlsx"),
            WorkbookRef("fil_logistics", PURCHASES / "Logistics.xlsx"),
        ]
    )
    formulas = [(c.sheet, c.ref) for c in read_cells(PURCHASES / "Purchases.xlsx") if c.formula]
    sample = random.Random(7).sample(formulas, 500)
    sample[0] = ("Summary", "C3")  # the INDIRECT cell
    assert g.verify(tracer, sample) == []
    v = g.to_summary().verification[-1]
    assert v.engine == "libreoffice" and v.sampled_cells == 500 and v.mismatches == 0
    lformulas = [(c.sheet, c.ref) for c in read_cells(PURCHASES / "Logistics.xlsx") if c.formula]
    assert g.verify_book("fil_logistics", tracer, lformulas[:300]) == []
    got = tracer.trace(PURCHASES / "Logistics.xlsx", [("Freight", "C2"), ("Dashboard", "B2")])
    assert got[("Dashboard", "B2")] == ["'[Purchases.xlsx]Summary'!C35"]
    for name in ("خرید.xlsx", "مشتريات.xlsx"):
        gp = FormulaDependencyGraph.build([WorkbookRef("x", PURCHASES / name)])
        fs = [(c.sheet, c.ref) for c in read_cells(PURCHASES / name) if c.formula]
        assert gp.verify(tracer, random.Random(3).sample(fs, 300)) == [], name


def test_two_engine_comparison_with_fake_aspose(lo: LibreOfficeRecalculator, tmp_path: Path) -> None:
    """The W8 flow on two engines; the second one is the FAKE Aspose (cached values, nothing computed)."""
    lic = tmp_path / "fake.lic"
    lic.write_text("FAKE")
    asp = AsposeRecalculator(licence=lic, module_path=FAKE_ASPOSE)
    p = PURCHASES / "Purchases.xlsx"
    a, b = lo.recalculate([p], p, timeout_s=300), asp.recalculate([p], p, timeout_s=300)
    assert compare(a, b) == []  # within the default tolerance (LibreOffice's sums differ in the last digits)
    exact = compare(a, b, rel_tol=Decimal(0), abs_tol=Decimal(0))
    assert exact and all(isinstance(d.a, NumberValue) for d in exact)


def test_error_values_are_reported(lo: LibreOfficeRecalculator) -> None:
    p = STRUCTURE / "errors.xlsx"
    res = lo.recalculate([p], p, timeout_s=120)
    assert res.errors and all(
        res.values[k] == ErrorValue(type="error", value=ExcelError(v)) for k, v in res.errors.items()
    )


def test_temp_profiles_are_removed(lo: LibreOfficeRecalculator, tmp_path: Path) -> None:
    work = tmp_path / "work"
    r = LibreOfficeRecalculator(work_root=work)
    p = STRUCTURE / "plain_table.xlsx"
    r.recalculate([p], p, timeout_s=120)
    assert list(work.iterdir()) == []
    shutil.rmtree(work)
