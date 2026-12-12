"""X3 calculation engines: recalculate throwaway copies with LibreOffice or Aspose.Cells, trace precedents,
and compare engines cell by cell.

Two back-ends sit behind :class:`desk.interfaces.Recalculator` and :class:`desk.interfaces.PrecedentTracer`:

- **LibreOffice** (``soffice --headless --convert-to``). Every run gets its own temporary directory, its
  own throwaway user profile and its own process session; the whole process tree is killed at the
  deadline and the directory is removed afterwards. The profile turns macros off (very high security,
  macro execution disabled, VBA neither loaded nor executable), never updates links (so no external
  file, DDE, ``WEBSERVICE`` or other network source is ever fetched), routes any HTTP(S)/FTP through a
  dead proxy, disables OpenCL and forces a full recalculation of every formula on load.
- **Aspose.Cells** (``aspose-cells-python``). Run in a separate worker process
  (``python -I -m desk.xlsx.recalc aspose-worker``) under the same deadline and tree kill, licensed from a
  file. Aspose never runs VBA and calculates external references from the link cache, which this
  module refreshes itself (below). The library is not bundled; :meth:`AsposeRecalculator.available`
  says whether it can run here.

Linked workbooks (``Logistics.xlsx`` reads ``Purchases.xlsx``). Neither engine is allowed to follow an
external link. Instead a linked workbook given in ``files`` is recalculated first by the same engine
and its values are written into the external-link cache of the throwaway copy of the workbook that
reads it, exactly what Excel stores after "update links" (every cell the link cache held plus every
cell the formulas reference). The engine then calculates from that cache with link updates off.
A link whose target is not among ``files`` keeps its stale cache, and every formula that reads it,
directly or through other formulas, is reported ``uncomputed``.

Values are read back from the engine's own throwaway output with the X1 reader, so numbers are exact
``Decimal`` values of the stored text. ``uncomputed`` lists formula cells the engine could not compute
faithfully: an unknown, add-in or VBA function or name (the engine gives ``#NAME?``), a function
that would reach the network or another program (``WEBSERVICE``, ``RTD``, ``IMAGE``, DDE ...), a read
of an unresolved external link, a cell missing from the output, and everything depending on those.

Nothing here returns or keeps a saved workbook: outputs live only in the run's temporary directory.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal
from urllib.parse import unquote

from desk.interfaces import CellKey, DeskError, Disagreement, RecalcResult
from desk.types import (
    BoolValue,
    CellValue,
    DateCellValue,
    EmptyValue,
    ErrorValue,
    ExcelError,
    NumberValue,
    Reason,
    ReasonCode,
    TextValue,
    ValueSource,
)

__all__ = [
    "DEFAULT_REL_TOL",
    "AsposeRecalculator",
    "AsposeTracer",
    "EngineUnavailable",
    "LibreOfficeRecalculator",
    "LibreOfficeTracer",
    "RecalcDetails",
    "RecalcError",
    "RecalcLimits",
    "RecalcTimeout",
    "cached_formula_values",
    "compare",
    "compare_values",
    "find_soffice",
    "same_value",
]

EngineName = Literal["libreoffice", "aspose"]
KiB = 1024
MiB = 1024 * KiB
GiB = 1024 * MiB

DEFAULT_REL_TOL = Decimal("1e-9")
DEFAULT_ABS_TOL = Decimal("1e-9")

# ===========================================================================
# Errors and limits
# ===========================================================================


class RecalcError(DeskError):
    """An engine could not recalculate the workbook (crash, refusal, no output, bad input)."""


class RecalcTimeout(RecalcError):
    """The engine ran past its deadline; its whole process tree was killed."""


class EngineUnavailable(RecalcError):
    """The engine is not installed, not licensed or cannot start here."""


def _fail(message: str, cls: type[RecalcError] = RecalcError, **params: Any) -> RecalcError:
    return cls(Reason(code=ReasonCode.recalc_failed, message=message, params=params))


@dataclass(frozen=True, slots=True)
class RecalcLimits:
    """Bounds on one recalculation call."""

    max_files: int = 64
    max_input_bytes: int = 512 * MiB  # per workbook
    max_output_bytes: int = 2 * GiB  # per engine output file (xlsx or fods)
    max_log_bytes: int = 16 * KiB  # engine stdout/stderr kept for diagnostics
    max_link_depth: int = 8  # chain of linked workbooks
    max_link_cells: int = 5_000_000  # cells written into external-link caches per run
    max_trace_cells: int = 100_000  # cells one trace call may ask for
    max_concurrency: int = 4  # engine processes at once per recalculator


DEFAULT_LIMITS = RecalcLimits()

# ===========================================================================
# Result type
# ===========================================================================


@dataclass(frozen=True, slots=True)
class RecalcDetails(RecalcResult):
    """A :class:`~desk.interfaces.RecalcResult` with provenance and run facts.

    ``provenance`` names, for every key in ``values``, the source of the value (always the engine of
    this result: values never fall back to the file's cached values). ``linked`` lists the linked
    workbooks recalculated and fed through the external-link cache; ``unresolved_links`` the link
    targets that were not given (their readers are ``uncomputed``).
    """

    provenance: Mapping[CellKey, ValueSource] = field(default_factory=dict)
    linked: tuple[str, ...] = ()
    unresolved_links: tuple[str, ...] = ()
    duration_s: float = 0.0


# ===========================================================================
# Value comparison
# ===========================================================================


def _num(v: CellValue | None) -> Decimal | None:
    if isinstance(v, NumberValue):
        return Decimal(v.value)
    if isinstance(v, DateCellValue) and v.serial is not None:
        return Decimal(v.serial)
    return None


def _is_blank(v: CellValue | None) -> bool:
    return v is None or isinstance(v, EmptyValue) or (isinstance(v, TextValue) and v.value == "")


def same_value(
    a: CellValue | None,
    b: CellValue | None,
    *,
    rel_tol: Decimal = DEFAULT_REL_TOL,
    abs_tol: Decimal = DEFAULT_ABS_TOL,
) -> bool:
    """Equal within tolerance: numbers (and dates by serial) when ``|a-b| <= max(abs, rel*max(|a|,|b|))``;
    text exactly; booleans and errors by value; empty equals empty text."""
    if _is_blank(a) and _is_blank(b):
        return True
    if a is None or b is None:
        return False
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None:
        return abs(na - nb) <= max(abs_tol, rel_tol * max(abs(na), abs(nb)))
    if isinstance(a, DateCellValue) and isinstance(b, DateCellValue):
        return a.value == b.value
    if type(a) is not type(b):
        return False
    return a.value == b.value  # type: ignore[union-attr]


def compare_values(
    a: Mapping[CellKey, CellValue],
    b: Mapping[CellKey, CellValue],
    *,
    keys: Iterable[CellKey] | None = None,
    rel_tol: Decimal = DEFAULT_REL_TOL,
    abs_tol: Decimal = DEFAULT_ABS_TOL,
) -> list[Disagreement]:
    """Cells where two value maps differ (a key missing on one side counts as ``None``)."""
    ks = sorted(set(a) | set(b)) if keys is None else sorted(set(keys))
    out: list[Disagreement] = []
    for k in ks:
        x, y = a.get(k), b.get(k)
        if not same_value(x, y, rel_tol=rel_tol, abs_tol=abs_tol):
            out.append(Disagreement(key=k, a=x, b=y))
    return out


def compare(
    a: RecalcResult,
    b: RecalcResult,
    *,
    rel_tol: Decimal = DEFAULT_REL_TOL,
    abs_tol: Decimal = DEFAULT_ABS_TOL,
    include_uncomputed: bool = True,
) -> list[Disagreement]:
    """Per-cell disagreements between two recalculations of the same workbook(s).

    A cell computed by one engine and ``uncomputed`` by the other is a disagreement with ``None`` on
    the uncomputed side (``include_uncomputed=False`` skips those). Cells uncomputed by both are skipped.
    """
    keys = set(a.values) | set(b.values) | set(a.uncomputed) | set(b.uncomputed)
    out: list[Disagreement] = []
    for k in sorted(keys):
        ua, ub = k in a.uncomputed, k in b.uncomputed
        if ua and ub:
            continue
        if ua or ub:
            if include_uncomputed:
                out.append(
                    Disagreement(key=k, a=None if ua else a.values.get(k), b=None if ub else b.values.get(k))
                )
            continue
        x, y = a.values.get(k), b.values.get(k)
        if not same_value(x, y, rel_tol=rel_tol, abs_tol=abs_tol):
            out.append(Disagreement(key=k, a=x, b=y))
    return out


def cached_formula_values(path: Path | str, key: str | None = None) -> dict[CellKey, CellValue]:
    """The cached values the file stores for its formula cells (array ranges included)."""
    from desk.xlsx.reader import read_cells, to_cell_value

    p = Path(path)
    wk = key or p.name
    return {
        (wk, c.sheet, c.ref): to_cell_value(c)
        for c in read_cells(p, r1c1=False, ranges=False)
        if c.formula is not None or getattr(c, "array_ref", None)
    }


# ===========================================================================
# Process control
# ===========================================================================


def _tail(path: Path, cap: int) -> str:
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            if size > cap:
                f.seek(size - cap)
            return f.read(cap).decode("utf-8", "replace")
    except OSError:
        return ""


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """Kill the process group the engine runs in (it is the leader of its own session)."""
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired, OSError):
        proc.wait(timeout=10)


def _memory_limiter(limit: int | None) -> Any:
    if not limit or not sys.platform.startswith("linux"):
        return None

    def _apply() -> None:  # pragma: no cover - runs in the child on Linux
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))

    return _apply


def _run_engine(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    deadline: float,
    log_cap: int,
    memory_limit: int | None,
    engine: str,
) -> None:
    """Run one engine process under a hard deadline; raise on timeout, crash or non-zero exit."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _fail(
            f"{engine}: no time left before the deadline", RecalcTimeout, engine=engine, cause="timeout"
        )
    out_log, err_log = cwd / "engine.stdout", cwd / "engine.stderr"
    with out_log.open("wb") as fo, err_log.open("wb") as fe:
        try:
            proc = subprocess.Popen(
                list(cmd),
                cwd=cwd,
                env=dict(env),
                stdin=subprocess.DEVNULL,
                stdout=fo,
                stderr=fe,
                start_new_session=True,
                preexec_fn=_memory_limiter(memory_limit),
            )
        except OSError as exc:
            raise _fail(
                f"{engine}: cannot start ({exc.strerror})", EngineUnavailable, engine=engine, cause="start"
            ) from exc
        try:
            rc = proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            raise _fail(
                f"{engine}: timed out after {remaining:.1f} s; process tree killed",
                RecalcTimeout,
                engine=engine,
                cause="timeout",
                pid=proc.pid,
            ) from None
        finally:
            # Children that outlived the leader (or a still-running leader) never survive the run.
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                os.killpg(proc.pid, signal.SIGKILL)
    if rc != 0:
        tail = (_tail(err_log, log_cap) or _tail(out_log, log_cap)).strip()[-500:]
        if rc < 0:
            raise _fail(
                f"{engine}: crashed with signal {-rc}",
                engine=engine,
                cause="crashed",
                signal=-rc,
                log=tail,
                pid=proc.pid,
            )
        raise _fail(f"{engine}: exited with status {rc}", engine=engine, cause="exit", status=rc, log=tail)


def _checked_output(path: Path, limits: RecalcLimits, engine: str, err_log: Path) -> Path:
    if not path.exists() or path.stat().st_size == 0:
        raise _fail(
            f"{engine}: produced no output",
            engine=engine,
            cause="no_output",
            log=_tail(err_log, limits.max_log_bytes).strip()[-500:],
        )
    size = path.stat().st_size
    if size > limits.max_output_bytes:
        raise _fail(
            f"{engine}: output too large ({size} bytes)", engine=engine, cause="output_too_large", size=size
        )
    return path


# ===========================================================================
# Workbook helpers
# ===========================================================================

_NETWORK_FN = re.compile(
    r"(?<![A-Za-z0-9_.])(?:_xlfn\.|_xludf\.)?(WEBSERVICE|RTD|IMAGE|STOCKHISTORY|CALL|REGISTER\.ID|"
    r"EXEC|DDE|DDEAUTO|HYPERLINK_FETCH)\s*\(",
    re.IGNORECASE,
)
_DDE = re.compile(r"(?:^|[=(,;+\-*/&<>^ ])'?[A-Za-z][\w.]*'?\|'?[^!|]+'?!")
_STRING = re.compile(r'"(?:[^"]|"")*"')


def _reaches_outside(formula: str) -> bool:
    """A formula whose function would reach the network or another program (never evaluated here)."""
    bare = _STRING.sub('""', formula)
    return bool(_NETWORK_FN.search(bare) or _DDE.search(bare))


def _norm_name(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _basename(target: str) -> str:
    t = unquote(target).replace("\\", "/").split("?", 1)[0].split("#", 1)[0].rstrip("/")
    return _norm_name(t.rsplit("/", 1)[-1])


def _xml_text(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _xml_attr(s: str) -> str:
    return _xml_text(s).replace('"', "&quot;")


def _a1(row: int, col: int) -> str:
    from desk.xlsx.reader import cell_ref

    return cell_ref(row, col)


def _cache_cell_xml(ref: str, v: CellValue) -> str | None:
    if isinstance(v, NumberValue):
        return f'<cell r="{ref}"><v>{Decimal(v.value)}</v></cell>'
    if isinstance(v, DateCellValue):
        if v.serial is None:
            return None
        return f'<cell r="{ref}"><v>{Decimal(v.serial)}</v></cell>'
    if isinstance(v, TextValue):
        return f'<cell r="{ref}" t="str"><v>{_xml_text(v.value)}</v></cell>'
    if isinstance(v, BoolValue):
        return f'<cell r="{ref}" t="b"><v>{1 if v.value else 0}</v></cell>'
    if isinstance(v, ErrorValue):
        return f'<cell r="{ref}" t="e"><v>{_xml_text(str(v.value))}</v></cell>'
    return None


def _rewrite_member(src: Path, dst: Path, member: str, data: bytes) -> None:
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zo:
        for info in zi.infolist():
            if info.filename == member:
                zo.writestr(info, data)
            else:
                with zi.open(info) as fi, zo.open(info, "w") as fo:
                    shutil.copyfileobj(fi, fo, 1 * MiB)


def _refresh_link_cache(
    path: Path,
    part: str,
    sheet_names: Sequence[str],
    cells: Mapping[str, Mapping[tuple[int, int], CellValue]],
) -> int:
    """Replace the cached sheet data of one external link with ``cells`` (linked sheet -> (row, col) ->
    value), in place on a throwaway copy. Returns the number of cells written."""
    from lxml import etree

    from desk.xlsx.reader import open_package

    with open_package(path) as pkg:
        raw = pkg.read(part)
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    root = etree.fromstring(raw, parser)
    ns = root.nsmap.get(None) or "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    book = root.find(f"{{{ns}}}externalBook")
    if book is None:
        return 0
    old = book.find(f"{{{ns}}}sheetDataSet")
    by_norm = {_norm_name(k): v for k, v in cells.items()}
    written = 0
    chunks: list[str] = [f'<sheetDataSet xmlns="{ns}">']
    for sid, name in enumerate(sheet_names):
        data = cells.get(name)
        if data is None:
            data = by_norm.get(_norm_name(name), {})
        chunks.append(f'<sheetData sheetId="{sid}">')
        row_open: int | None = None
        for r, c in sorted(data):
            xml = _cache_cell_xml(_a1(r, c), data[(r, c)])
            if xml is None:
                continue
            if row_open != r:
                if row_open is not None:
                    chunks.append("</row>")
                chunks.append(f'<row r="{r}">')
                row_open = r
            chunks.append(xml)
            written += 1
        if row_open is not None:
            chunks.append("</row>")
        chunks.append("</sheetData>")
    chunks.append("</sheetDataSet>")
    new = etree.fromstring("".join(chunks).encode("utf-8"), parser)
    if old is not None:
        old.addprevious(new)
        book.remove(old)
    else:
        names = book.find(f"{{{ns}}}sheetNames")
        if names is not None:
            names.addnext(new)
        else:
            book.insert(0, new)
    data_out = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    tmp = path.with_name(path.name + ".tmp")
    _rewrite_member(path, tmp, part, data_out)
    tmp.replace(path)
    return written


# ===========================================================================
# The shared pipeline
# ===========================================================================


@dataclass
class _Book:
    """One workbook of a run (after its recalculation)."""

    name: str
    result: RecalcDetails
    cells: dict[str, dict[tuple[int, int], CellValue]]  # every cell of the output, by sheet


@dataclass
class _Run:
    ws: Path
    deadline: float
    sources: dict[str, Path]  # normalised basename -> original path
    names: dict[str, str]  # normalised basename -> basename as given
    keys: dict[str, str]  # normalised basename -> workbook key
    done: dict[str, _Book] = field(default_factory=dict)
    link_cells: int = 0
    seq: int = 0


class _EngineBase:
    """Recalculation pipeline shared by both engines; subclasses provide ``_convert`` and ``version``."""

    engine: ClassVar[EngineName]
    source: ClassVar[ValueSource]

    def __init__(
        self,
        *,
        limits: RecalcLimits | None = None,
        work_root: Path | str | None = None,
        memory_limit: int | None = None,
    ) -> None:
        self.limits = limits or DEFAULT_LIMITS
        self.work_root = Path(work_root) if work_root is not None else None
        self.memory_limit = memory_limit
        self._slots = threading.BoundedSemaphore(self.limits.max_concurrency)

    # -- to implement -------------------------------------------------------

    def version(self) -> str:  # pragma: no cover - abstract
        raise NotImplementedError

    def _convert(self, src: Path, outdir: Path, run: _Run) -> Path:  # pragma: no cover - abstract
        raise NotImplementedError

    # -- public -------------------------------------------------------------

    def recalculate(
        self,
        files: Sequence[Path],
        main: Path,
        timeout_s: float = 120.0,
        *,
        key: str | None = None,
        keys: Mapping[str, str] | None = None,
    ) -> RecalcDetails:
        """Recalculate ``main`` (with the linked workbooks among ``files``) on throwaway copies.

        ``key`` is the workbook key of ``main`` in the result's cell keys (default: its file name);
        ``keys`` maps other file names to keys. Raises :class:`RecalcTimeout`, :class:`RecalcError`
        or :class:`EngineUnavailable`; the reader's ``WorkbookUnreadable`` for a refused input.
        """
        mains = {Path(main).name: key} if key else None
        return self.recalculate_many(files, [main], timeout_s, keys={**(keys or {}), **(mains or {})})[
            Path(main).name
        ]

    def recalculate_many(
        self,
        files: Sequence[Path],
        mains: Sequence[Path],
        timeout_s: float = 120.0,
        *,
        keys: Mapping[str, str] | None = None,
    ) -> dict[str, RecalcDetails]:
        """Recalculate several workbooks of one set in one run (a linked workbook is computed once).
        Returns file name -> result."""
        started = time.monotonic()
        deadline = started + float(timeout_s)
        all_files = [Path(f) for f in files]
        for m in mains:
            if all(Path(m).resolve() != f.resolve() for f in all_files):
                all_files.append(Path(m))
        if not all_files:
            raise _fail("no workbook given", cause="no_input")
        if len(all_files) > self.limits.max_files:
            raise _fail(
                f"too many workbooks ({len(all_files)})", cause="too_many_files", count=len(all_files)
            )
        sources: dict[str, Path] = {}
        names: dict[str, str] = {}
        for f in all_files:
            n = _norm_name(f.name)
            if n in sources and sources[n].resolve() != f.resolve():
                raise _fail(f"two workbooks share the name {f.name}", cause="duplicate_name", name=f.name)
            if not f.is_file():
                raise _fail(f"not a file: {f.name}", cause="missing_input", name=f.name)
            size = f.stat().st_size
            if size > self.limits.max_input_bytes:
                raise _fail(f"{f.name} is too large ({size} bytes)", cause="input_too_large", name=f.name)
            sources[n] = f
            names[n] = f.name
        kmap = {_norm_name(k): v for k, v in (keys or {}).items()}
        wkeys = {n: kmap.get(n, names[n]) for n in sources}
        root = self.work_root
        if root is not None:
            root.mkdir(parents=True, exist_ok=True)
        ws = Path(tempfile.mkdtemp(prefix=f"desk-recalc-{self.engine}-", dir=root))
        try:
            run = _Run(ws=ws, deadline=deadline, sources=sources, names=names, keys=wkeys)
            out: dict[str, RecalcDetails] = {}
            for m in mains:
                book = self._book(run, _norm_name(Path(m).name), ())
                out[Path(m).name] = dataclasses.replace(book.result, duration_s=time.monotonic() - started)
            return out
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    # -- pipeline -----------------------------------------------------------

    def _book(self, run: _Run, n: str, stack: tuple[str, ...]) -> _Book:
        if n in run.done:
            return run.done[n]
        from desk.xlsx.reader import (
            parse_cell,
            read_cells,
            read_details,
            read_external_cache,
            read_structure,
            to_cell_value,
            validate,
        )

        src = run.sources[n]
        name = run.names[n]
        wkey = run.keys[n]
        validate(src)  # X1 safety checks (zip bomb, DTD, sizes) before any engine sees the file
        run.seq += 1
        step = run.ws / f"b{run.seq:03d}"
        (step / "in").mkdir(parents=True)
        copy = step / "in" / name
        shutil.copyfile(src, copy)

        # 1. external links: feed linked workbooks of this set through the link cache
        details = read_details(copy)
        linked: list[str] = []
        unresolved: dict[int, str] = {}
        uncomputed_links: set[int] = set()
        refs_by_link: dict[int, dict[str, list[tuple[int, int, int, int]]]] = {}
        formulas: dict[tuple[str, str], str] = {}
        array_cells: set[tuple[str, str]] = set()
        for c in read_cells(copy, r1c1=False, ranges=False):
            if c.formula is not None:
                formulas[(c.sheet, c.ref)] = c.formula
            elif getattr(c, "array_ref", None):
                array_cells.add((c.sheet, c.ref))
        ext_links = list(details.external_links)
        if ext_links:
            refs_by_link = _external_reads(read_structure(copy), formulas)
        for link in ext_links:
            target_n = _basename(link.target) if link.kind == "externalBook" else ""
            if (
                link.kind != "externalBook"
                or target_n not in run.sources
                or target_n == n
                or target_n in stack
                or len(stack) >= self.limits.max_link_depth
            ):
                unresolved[link.index] = link.target
                continue
            sub = self._book(run, target_n, (*stack, n))
            linked.append(sub.name)
            sub_unc = {(_norm_name(s), parse_cell(r)) for _, s, r in sub.result.uncomputed}
            want: dict[str, dict[tuple[int, int], CellValue]] = {}

            def put(sheet: str, rc_: tuple[int, int], v: CellValue, want: dict = want) -> None:
                want.setdefault(sheet, {})[rc_] = v

            for cc in read_external_cache(copy):
                if cc.link_index != link.index:
                    continue
                try:
                    rc_ = parse_cell(cc.ref)
                except ValueError:
                    continue
                data = _sheet_data(sub.cells, cc.sheet)
                if (_norm_name(cc.sheet), rc_) in sub_unc:
                    uncomputed_links.add(link.index)
                if rc_ in data:
                    put(cc.sheet, rc_, data[rc_])
            for sheet, rects in refs_by_link.get(link.index, {}).items():
                data = _sheet_data(sub.cells, sheet)
                for rc_, v in data.items():
                    if any(r1 <= rc_[0] <= r2 and c1 <= rc_[1] <= c2 for r1, c1, r2, c2 in rects):
                        put(sheet, rc_, v)
                for s_n, rc_ in sub_unc:
                    if s_n == _norm_name(sheet) and any(
                        r1 <= rc_[0] <= r2 and c1 <= rc_[1] <= c2 for r1, c1, r2, c2 in rects
                    ):
                        uncomputed_links.add(link.index)
            count = sum(len(v) for v in want.values())
            run.link_cells += count
            if run.link_cells > self.limits.max_link_cells:
                raise _fail("external-link cache too large", cause="link_cells", cells=run.link_cells)
            _refresh_link_cache(copy, link.part, link.sheet_names, want)

        # 2. the engine
        outdir = step / "out"
        outdir.mkdir()
        with self._slots:
            out = self._convert(copy, outdir, run)

        # 3. read values back
        values: dict[CellKey, CellValue] = {}
        errors: dict[CellKey, str] = {}
        provenance: dict[CellKey, ValueSource] = {}
        uncomputed: set[tuple[str, str]] = set()
        all_cells: dict[str, dict[tuple[int, int], CellValue]] = {}
        got: dict[tuple[str, str], tuple[CellValue, bool]] = {}
        wanted = set(formulas) | array_cells
        for c in read_cells(out, r1c1=False, ranges=False):
            v = to_cell_value(c)
            all_cells.setdefault(c.sheet, {})[(c.row, c.col)] = v
            if (c.sheet, c.ref) in wanted:
                got[(c.sheet, c.ref)] = (v, c.formula is not None or bool(getattr(c, "array_ref", None)))
        seeds: set[tuple[str, str]] = set()
        for cell in wanted:
            f = formulas.get(cell)
            if f is not None and _reaches_outside(f):
                seeds.add(cell)
                continue
            if f is not None and any(f"[{i}]" in f for i in (*unresolved, *uncomputed_links)):
                seeds.add(cell)
                continue
            if cell not in got:
                if f is not None:
                    seeds.add(cell)
                continue
            v, still_formula = got[cell]
            if f is not None and not still_formula:
                seeds.add(cell)
                continue
            if isinstance(v, ErrorValue) and v.value == ExcelError.name:
                # the engine could not resolve a function or a name (unknown, add-in or VBA function)
                seeds.add(cell)
        if seeds:
            uncomputed = seeds | _dependents_of(copy, wkey, seeds, wanted)
        for cell in wanted:
            k: CellKey = (wkey, cell[0], cell[1])
            if cell in uncomputed:
                continue
            v = got[cell][0] if cell in got else EmptyValue(type="empty")
            values[k] = v
            provenance[k] = self.source
            if isinstance(v, ErrorValue):
                errors[k] = str(v.value)
        result = RecalcDetails(
            engine=self.engine,
            version=self.version(),
            values=values,
            errors=errors,
            uncomputed=frozenset((wkey, s, r) for s, r in uncomputed),
            provenance=provenance,
            linked=tuple(linked),
            unresolved_links=tuple(sorted(set(unresolved.values()))),
        )
        book = _Book(name=name, result=result, cells=all_cells)
        run.done[n] = book
        return book


def _sheet_data(
    cells: Mapping[str, dict[tuple[int, int], CellValue]], sheet: str
) -> Mapping[tuple[int, int], CellValue]:
    """A linked workbook's cells of one sheet, the name matched exactly or else case-insensitively."""
    if sheet in cells:
        return cells[sheet]
    want = _norm_name(sheet)
    return next((d for s, d in cells.items() if _norm_name(s) == want), {})


def _external_reads(
    structure: Any, formulas: Mapping[tuple[str, str], str]
) -> dict[int, dict[str, list[Any]]]:
    """External link index -> linked sheet -> rectangles the formulas read (W1 resolution)."""
    from desk.model import formula as fm
    from desk.xlsx.reader import parse_range

    out: dict[int, dict[str, set[tuple[int, int, int, int]]]] = {}
    if not formulas:
        return {}
    first = next(iter(formulas))
    ctx0 = fm.context_from_structure(structure, first[0], first[1])
    for (sheet, ref), f in formulas.items():
        if "[" not in f:
            continue
        p = fm.parse(f, dataclasses.replace(ctx0, sheet=sheet, cell=ref))
        for r in p.refs:
            if r.external_index is None or r.sheet is None or r.range is None:
                continue
            try:
                rect = parse_range(r.range)
            except ValueError:
                continue
            out.setdefault(r.external_index, {}).setdefault(r.sheet, set()).add(rect)
    return {i: {s: sorted(v) for s, v in d.items()} for i, d in out.items()}


def _dependents_of(
    path: Path, wkey: str, seeds: set[tuple[str, str]], wanted: set[tuple[str, str]]
) -> set[tuple[str, str]]:
    """Formula cells of ``path`` that depend (transitively) on ``seeds`` (W3 graph)."""
    from desk.interfaces import WorkbookRef
    from desk.model.graph import FormulaDependencyGraph
    from desk.xlsx.reader import parse_range

    g = FormulaDependencyGraph.build([WorkbookRef(wkey, path)])
    regions = g.dependents_of([(wkey, s, r) for s, r in sorted(seeds)], transitive=True)
    by_sheet: dict[str, list[tuple[int, int, int, int]]] = {}
    for reg in regions:
        if reg.file_id != wkey:
            continue
        with contextlib.suppress(ValueError):
            by_sheet.setdefault(reg.sheet, []).append(parse_range(reg.range))
    out: set[tuple[str, str]] = set()
    from desk.xlsx.reader import parse_cell

    for s, ref in wanted:
        rects = by_sheet.get(s)
        if not rects:
            continue
        r, c = parse_cell(ref)
        if any(r1 <= r <= r2 and c1 <= c <= c2 for r1, c1, r2, c2 in rects):
            out.add((s, ref))
    return out


# ===========================================================================
# LibreOffice
# ===========================================================================

_SOFFICE_CANDIDATES = (
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    "/usr/lib/libreoffice/program/soffice",
    "/opt/libreoffice/program/soffice",
)


def find_soffice() -> str | None:
    """The LibreOffice binary: ``$SOFFICE``, ``soffice``/``libreoffice`` on PATH, or a known location."""
    for cand in (
        os.environ.get("SOFFICE"),
        shutil.which("soffice"),
        shutil.which("libreoffice"),
        *_SOFFICE_CANDIDATES,
    ):
        if cand and os.path.exists(cand):
            return cand
    return None


_XCU_ITEMS = [
    # recalculate every formula on load, never trust cached values
    ("/org.openoffice.Office.Calc/Formula/Load", "OOXMLRecalcMode", "0"),
    ("/org.openoffice.Office.Calc/Formula/Load", "ODFRecalcMode", "0"),
    # never update links: no external file, DDE, WEBSERVICE or web query is fetched.
    # Calc's link update mode is 0 = always, 1 = never, 2 = on request; only 1 is safe headless.
    ("/org.openoffice.Office.Calc/Content/Update", "Link", "1"),
    # macros: very high security, execution disabled, VBA neither loaded nor executable
    ("/org.openoffice.Office.Common/Security/Scripting", "MacroSecurityLevel", "3"),
    ("/org.openoffice.Office.Common/Security/Scripting", "DisableMacrosExecution", "true"),
    ("/org.openoffice.Office.Common/Security/Scripting", "BlockUntrustedRefererLinks", "true"),
    ("/org.openoffice.Office.Calc/Filter/Import/VBA", "Load", "false"),
    ("/org.openoffice.Office.Calc/Filter/Import/VBA", "Executable", "false"),
    ("/org.openoffice.Office.Calc/Filter/Import/VBA", "Save", "false"),
    # any network access goes to a dead local proxy
    ("/org.openoffice.Inet/Settings", "ooInetProxyType", "1"),
    ("/org.openoffice.Inet/Settings", "ooInetHTTPProxyName", "127.0.0.1"),
    ("/org.openoffice.Inet/Settings", "ooInetHTTPProxyPort", "9"),
    ("/org.openoffice.Inet/Settings", "ooInetHTTPSProxyName", "127.0.0.1"),
    ("/org.openoffice.Inet/Settings", "ooInetHTTPSProxyPort", "9"),
    ("/org.openoffice.Inet/Settings", "ooInetFTPProxyName", "127.0.0.1"),
    ("/org.openoffice.Inet/Settings", "ooInetFTPProxyPort", "9"),
    ("/org.openoffice.Inet/Settings", "ooInetNoProxy", ""),
    # deterministic CPU calculation, no first-start work
    ("/org.openoffice.Office.Common/Misc", "UseOpenCL", "false"),
    ("/org.openoffice.Office.Common/Misc", "FirstRun", "false"),
    ("/org.openoffice.Setup/Office", "ooSetupInstCompleted", "true"),
]


def _profile_xcu() -> str:
    items = "".join(
        f'<item oor:path="{p}"><prop oor:name="{n}" oor:op="fuse">'
        f"<value>{_xml_text(v)}</value></prop></item>\n"
        for p, n, v in _XCU_ITEMS
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
        'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
        f"{items}</oor:items>\n"
    )


def _make_profile(where: Path) -> Path:
    user = where / "user"
    user.mkdir(parents=True)
    (user / "registrymodifications.xcu").write_text(_profile_xcu(), encoding="utf-8")
    return where


def _engine_env(ws: Path) -> dict[str, str]:
    home = ws / "home"
    tmp = ws / "tmp"
    home.mkdir(exist_ok=True)
    tmp.mkdir(exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "TMP": str(tmp),
        "TEMP": str(tmp),
        "LANG": "en_US.UTF-8",
        "LC_ALL": "en_US.UTF-8",
        "SAL_USE_VCLPLUGIN": "svp",
        "SAL_NO_NWF": "1",
        "no_proxy": "",
        "http_proxy": "http://127.0.0.1:9",
        "https_proxy": "http://127.0.0.1:9",
    }
    return env


class _LibreOfficeProcess:
    """Runs ``soffice --headless --convert-to`` in an isolated profile."""

    def __init__(self, soffice: str | None, limits: RecalcLimits, memory_limit: int | None) -> None:
        self.soffice = soffice or find_soffice()
        self.limits = limits
        self.memory_limit = memory_limit
        self._version: str | None = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        return self.soffice is not None and os.path.exists(self.soffice)

    def require(self) -> str:
        if not self.available():
            raise _fail(
                "LibreOffice (soffice) is not installed",
                EngineUnavailable,
                engine="libreoffice",
                cause="not_installed",
            )
        return self.soffice  # type: ignore[return-value]

    def version(self) -> str:
        with self._lock:
            if self._version is None:
                exe = self.require()
                ws = Path(tempfile.mkdtemp(prefix="desk-lo-version-"))
                try:
                    prof = _make_profile(ws / "profile")
                    r = subprocess.run(
                        [exe, f"-env:UserInstallation={prof.as_uri()}", "--headless", "--version"],
                        capture_output=True,
                        timeout=60,
                        env=_engine_env(ws),
                        start_new_session=True,
                        stdin=subprocess.DEVNULL,
                    )
                    text = r.stdout.decode("utf-8", "replace")[:4096]
                    m = re.search(r"LibreOffice\s+([0-9][0-9.]*)", text)
                    self._version = f"LibreOffice {m.group(1)}" if m else "LibreOffice (unknown version)"
                except (OSError, subprocess.TimeoutExpired):
                    self._version = "LibreOffice (unknown version)"
                finally:
                    shutil.rmtree(ws, ignore_errors=True)
            return self._version

    def convert(self, src: Path, outdir: Path, fmt: str, deadline: float) -> Path:
        exe = self.require()
        ws = outdir.parent / f"lo-{outdir.name}"
        ws.mkdir()
        prof = _make_profile(ws / "profile")
        cmd = [
            exe,
            f"-env:UserInstallation={prof.as_uri()}",
            "--headless",
            "--invisible",
            "--nocrashreport",
            "--nodefault",
            "--nofirststartwizard",
            "--nolockcheck",
            "--nologo",
            "--norestore",
            "--convert-to",
            fmt,
            "--outdir",
            str(outdir),
            str(src),
        ]
        _run_engine(
            cmd,
            cwd=ws,
            env=_engine_env(ws),
            deadline=deadline,
            log_cap=self.limits.max_log_bytes,
            memory_limit=self.memory_limit,
            engine="libreoffice",
        )
        ext = fmt.split(":", 1)[0]
        return _checked_output(outdir / f"{src.stem}.{ext}", self.limits, "libreoffice", ws / "engine.stderr")


class LibreOfficeRecalculator(_EngineBase):
    """X3 LibreOffice back-end of :class:`desk.interfaces.Recalculator`."""

    engine: ClassVar[EngineName] = "libreoffice"
    source: ClassVar[ValueSource] = ValueSource.libreoffice

    def __init__(
        self,
        soffice: str | None = None,
        *,
        limits: RecalcLimits | None = None,
        work_root: Path | str | None = None,
        memory_limit: int | None = None,
    ) -> None:
        super().__init__(limits=limits, work_root=work_root, memory_limit=memory_limit)
        self._lo = _LibreOfficeProcess(soffice, self.limits, memory_limit)

    @property
    def soffice(self) -> str | None:
        return self._lo.soffice

    def available(self) -> bool:
        """``soffice`` exists (whether it can run here is only known by running it)."""
        return self._lo.available()

    def version(self) -> str:
        return self._lo.version()

    def _convert(self, src: Path, outdir: Path, run: _Run) -> Path:
        return self._lo.convert(src, outdir, "xlsx:Calc Office Open XML", run.deadline)


# ---------------------------------------------------------------------------
# LibreOffice precedent tracing (from LibreOffice's own compiled references)
# ---------------------------------------------------------------------------

_T = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
_ODF_PART = re.compile(
    r"^(?:'(?P<url>(?:[^']|'')*)'#)?"
    r"(?:\$?(?P<sheet>'(?:[^']|'')+'|[^.'$][^.]*))?"
    r"\.(?P<addr>\$?[A-Za-z]{0,3}\$?[0-9]{0,7})$"
)
_ADDR = re.compile(r"^\$?(?P<col>[A-Za-z]{0,3})\$?(?P<row>[0-9]{0,7})$")


def _quote(sheet: str) -> str:
    return "'" + sheet.replace("'", "''") + "'"


def _split_top(text: str, sep: str) -> list[str]:
    parts, buf, q = [], [], False
    for ch in text:
        if ch == "'":
            q = not q
        if ch == sep and not q:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def _odf_ref(content: str, sheet: str, order: Sequence[str]) -> list[str]:
    """One ODF reference (inside ``[...]``) to Excel-style sheet-qualified references."""
    parts = _split_top(content.strip(), ":")
    if len(parts) > 2 or not parts[0]:
        return [content]
    parsed = []
    for p in parts:
        m = _ODF_PART.match(p.strip())
        if not m:
            return [content]
        url = m.group("url")
        s = m.group("sheet")
        if s is not None:
            s = s[1:-1].replace("''", "'") if s.startswith("'") else s
        a = _ADDR.match(m.group("addr"))
        if not a or not (a.group("col") or a.group("row")):
            return [content]
        parsed.append((url.replace("''", "'") if url else None, s, a.group("col").upper(), a.group("row")))
    url, s1, c1, r1 = parsed[0]
    s1 = s1 or sheet
    if len(parsed) == 2:
        _u2, s2, c2, r2 = parsed[1]
        s2 = s2 or s1
    else:
        s2, c2, r2 = s1, c1, r1
    single = len(parsed) == 1 or ((c1, r1) == (c2, r2) and bool(c1) and bool(r1))
    rng = f"{c1}{r1}" if single else f"{c1}{r1}:{c2}{r2}"
    if url:
        book = unquote(url).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        return [f"{_quote(f'[{book}]{s1}')}!{rng}"]
    sheets = [s1]
    if s2 != s1:
        if s1 in order and s2 in order:
            i, j = sorted((order.index(s1), order.index(s2)))
            sheets = list(order[i : j + 1])
        else:
            sheets = [s1, s2]
    return [f"{_quote(x)}!{rng}" for x in sheets]


def _odf_formula_refs(
    formula: str,
    sheet: str,
    order: Sequence[str],
    names: Mapping[str, tuple[str, str]],
    depth: int = 0,
) -> list[str]:
    """References in an ODF formula (``of:=...``), defined names resolved through ``names``
    (upper-case name -> (kind, text); kind ``range`` or ``expression``)."""
    s = formula
    if s.startswith("of:"):
        s = s[3:]
    out: list[str] = []
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if ch == '"':
            i += 1
            while i < n:
                if s[i] == '"':
                    if i + 1 < n and s[i + 1] == '"':
                        i += 2
                        continue
                    break
                i += 1
            i += 1
        elif ch == "[":
            j, q = i + 1, False
            while j < n and (q or s[j] != "]"):
                if s[j] == "'":
                    q = not q
                j += 1
            out.extend(_odf_ref(s[i + 1 : j], sheet, order))
            i = j + 1
        elif ch.isalpha() or ch == "_" or ch == "\\":
            j = i
            while j < n and (s[j].isalnum() or s[j] in "_.\\"):
                j += 1
            word = s[i:j]
            k = j
            while k < n and s[k] == " ":
                k += 1
            if (k >= n or s[k] != "(") and depth < 10:
                hit = names.get(f"{sheet}!{word}".upper()) or names.get(word.upper())
                if hit is not None:
                    kind, text = hit
                    if kind == "range":
                        for part in _split_top(text, ";") if ";" in text else [text]:
                            out.extend(_odf_ref(part.strip(), sheet, order))
                    else:
                        out.extend(_odf_formula_refs(text, sheet, order, names, depth + 1))
            i = j
        else:
            i += 1
    return out


def _parse_fods(path: Path, wanted: set[tuple[str, str]]) -> dict[tuple[str, str], list[str]]:
    """Stream a flat ODF spreadsheet and return the references of the wanted formula cells."""
    from lxml import etree

    cell_tags = {f"{{{_T}}}table-cell", f"{{{_T}}}covered-table-cell"}
    formulas: dict[tuple[str, str], str] = {}
    names: dict[str, tuple[str, str]] = {}
    order: list[str] = []
    sheet: str | None = None
    row = 0
    col = 0
    in_row = False
    ctx = etree.iterparse(
        str(path),
        events=("start", "end"),
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        huge_tree=True,
    )
    for ev, el in ctx:
        tag = el.tag
        if ev == "start":
            if tag == f"{{{_T}}}table":
                sheet = el.get(f"{{{_T}}}name") or ""
                order.append(sheet)
                row = 0
            elif tag == f"{{{_T}}}table-row":
                in_row = True
                col = 0
            continue
        if tag in cell_tags:
            reps = int(el.get(f"{{{_T}}}number-columns-repeated") or "1")
            f = el.get(f"{{{_T}}}formula")
            if f is not None and sheet is not None and in_row:
                key = (sheet, _a1(row + 1, col + 1))
                if key in wanted:
                    formulas[key] = f
            col += reps
            el.clear()
        elif tag == f"{{{_T}}}table-row":
            row += int(el.get(f"{{{_T}}}number-rows-repeated") or "1")
            in_row = False
            el.clear()
            while el.getprevious() is not None:
                del el.getparent()[0]
        elif tag in (f"{{{_T}}}named-range", f"{{{_T}}}named-expression"):
            nm = el.get(f"{{{_T}}}name") or ""
            scope = None
            parent = el.getparent()
            grand = parent.getparent() if parent is not None else None
            if grand is not None and grand.tag == f"{{{_T}}}table":
                scope = grand.get(f"{{{_T}}}name")
            if tag.endswith("named-range"):
                val = ("range", el.get(f"{{{_T}}}cell-range-address") or "")
            else:
                val = ("expression", el.get(f"{{{_T}}}expression") or "")
            names[f"{scope}!{nm}".upper() if scope else nm.upper()] = val
        elif tag == f"{{{_T}}}table":
            sheet = None
    out: dict[tuple[str, str], list[str]] = {}
    for key, f in formulas.items():
        refs = _odf_formula_refs(f, key[0], order, names)
        seen: dict[str, None] = {}
        for r in refs:
            seen.setdefault(r, None)
        out[key] = list(seen)
    return out


class LibreOfficeTracer:
    """X3 :class:`desk.interfaces.PrecedentTracer` from LibreOffice's own reference resolution.

    LibreOffice compiles every formula (shared formulas expanded, structured references and table
    columns resolved to ranges) and writes it to a throwaway flat ODF copy; the references are read
    from there and defined names resolved through LibreOffice's own name table. Results are
    sheet-qualified Excel-style references (``'Sheet'!A1:B2``, ``'[Book.xlsx]Sheet'!A1``). Direct,
    static precedents only: ``INDIRECT``/``OFFSET`` targets are not evaluated.
    """

    engine = "libreoffice"

    def __init__(
        self,
        soffice: str | None = None,
        *,
        limits: RecalcLimits | None = None,
        timeout_s: float = 300.0,
        memory_limit: int | None = None,
    ) -> None:
        self.limits = limits or DEFAULT_LIMITS
        self.timeout_s = timeout_s
        self._lo = _LibreOfficeProcess(soffice, self.limits, memory_limit)

    def available(self) -> bool:
        return self._lo.available()

    def trace(self, path: Path, cells: Sequence[tuple[str, str]]) -> dict[tuple[str, str], list[str]]:
        from desk.xlsx.reader import validate

        if len(cells) > self.limits.max_trace_cells:
            raise _fail("too many cells to trace", cause="too_many_cells", count=len(cells))
        path = Path(path)
        validate(path)
        wanted = {(s, r.replace("$", "").upper()) for s, r in cells}
        ws = Path(tempfile.mkdtemp(prefix="desk-trace-libreoffice-"))
        try:
            (ws / "in").mkdir()
            copy = ws / "in" / path.name
            shutil.copyfile(path, copy)
            out = ws / "out"
            out.mkdir()
            fods = self._lo.convert(copy, out, "fods", time.monotonic() + self.timeout_s)
            found = _parse_fods(fods, wanted)
        finally:
            shutil.rmtree(ws, ignore_errors=True)
        return {(s, r): found.get((s, r.replace("$", "").upper()), []) for s, r in cells}


# ===========================================================================
# Aspose.Cells
# ===========================================================================

ASPOSE_LICENCE_ENV = "DESK_ASPOSE_LICENSE"


class AsposeRecalculator(_EngineBase):
    """X3 Aspose.Cells back-end of :class:`desk.interfaces.Recalculator` (``aspose-cells-python``).

    Runs ``python -I -m desk.xlsx.recalc aspose-worker`` in its own session under the deadline. The
    licence file comes from ``licence`` or ``$DESK_ASPOSE_LICENSE``; without one the engine is
    unavailable unless ``allow_evaluation`` (evaluation mode adds a warning sheet and must never be
    used for real decisions). ``module_path`` prepends a directory to the worker's ``sys.path``: it
    exists for the test fake and for a vendored library, nothing else.
    """

    engine: ClassVar[EngineName] = "aspose"
    source: ClassVar[ValueSource] = ValueSource.aspose

    def __init__(
        self,
        *,
        python: str | None = None,
        licence: Path | str | None = None,
        allow_evaluation: bool = False,
        module_path: Path | str | None = None,
        limits: RecalcLimits | None = None,
        work_root: Path | str | None = None,
        memory_limit: int | None = None,
    ) -> None:
        super().__init__(limits=limits, work_root=work_root, memory_limit=memory_limit)
        self.python = python or sys.executable
        lic = licence if licence is not None else os.environ.get(ASPOSE_LICENCE_ENV)
        self.licence = Path(lic) if lic else None
        self.allow_evaluation = allow_evaluation
        self.module_path = Path(module_path) if module_path is not None else None
        self._version: str | None = None
        self._why: str | None = None
        self._lock = threading.Lock()

    def _worker(self, *args: str) -> list[str]:
        cmd = [self.python, "-I", "-m", "desk.xlsx.recalc", "aspose-worker"]
        if self.module_path is not None:
            cmd += ["--module-path", str(self.module_path)]
        if self.licence is not None:
            cmd += ["--licence", str(self.licence)]
        return [*cmd, *args]

    def _probe(self) -> None:
        with self._lock:
            if self._version is not None or self._why is not None:
                return
            if self.licence is None and not self.allow_evaluation:
                self._why = f"no Aspose.Cells licence (set {ASPOSE_LICENCE_ENV})"
                return
            if self.licence is not None and not self.licence.is_file():
                self._why = "the Aspose.Cells licence file does not exist"
                return
            ws = Path(tempfile.mkdtemp(prefix="desk-aspose-probe-"))
            try:
                r = subprocess.run(
                    self._worker("version"),
                    capture_output=True,
                    timeout=120,
                    env=_worker_env(ws),
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                    cwd=ws,
                )
                text = r.stdout.decode("utf-8", "replace")[:4096].strip()
                if r.returncode == 0 and text:
                    self._version = text.splitlines()[-1]
                else:
                    self._why = (r.stderr.decode("utf-8", "replace")[-500:] or "worker failed").strip()
            except (OSError, subprocess.TimeoutExpired) as exc:
                self._why = f"worker could not start: {exc}"
            finally:
                shutil.rmtree(ws, ignore_errors=True)

    def available(self) -> bool:
        """The library imports in the worker interpreter and a licence is configured."""
        self._probe()
        return self._version is not None

    def unavailable_reason(self) -> str | None:
        self._probe()
        return self._why

    def version(self) -> str:
        self._probe()
        if self._version is None:
            raise _fail(
                f"Aspose.Cells unavailable: {self._why}",
                EngineUnavailable,
                engine="aspose",
                cause="unavailable",
            )
        return self._version

    def _convert(self, src: Path, outdir: Path, run: _Run) -> Path:
        self.version()
        out = outdir / f"{src.stem}.xlsx"
        ws = outdir.parent / f"aspose-{outdir.name}"
        ws.mkdir()
        _run_engine(
            self._worker("recalc", str(src), str(out)),
            cwd=ws,
            env=_worker_env(ws),
            deadline=run.deadline,
            log_cap=self.limits.max_log_bytes,
            memory_limit=self.memory_limit,
            engine="aspose",
        )
        return _checked_output(out, self.limits, "aspose", ws / "engine.stderr")


def _worker_env(ws: Path) -> dict[str, str]:
    env = _engine_env(ws)
    for k in ("SYSTEMROOT", "DOTNET_ROOT", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        if k in os.environ:
            env[k] = os.environ[k]
    env["DOTNET_CLI_TELEMETRY_OPTOUT"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for k in [k for k in os.environ if k.startswith("FAKE_ASPOSE_")]:  # test fake controls only
        env[k] = os.environ[k]
    return env


class AsposeTracer:
    """X3 :class:`desk.interfaces.PrecedentTracer` from Aspose.Cells ``Cell.get_precedents()``."""

    engine = "aspose"

    def __init__(self, recalculator: AsposeRecalculator, *, timeout_s: float = 300.0) -> None:
        self.recalc = recalculator
        self.timeout_s = timeout_s

    def available(self) -> bool:
        return self.recalc.available()

    def trace(self, path: Path, cells: Sequence[tuple[str, str]]) -> dict[tuple[str, str], list[str]]:
        from desk.xlsx.reader import validate

        lim = self.recalc.limits
        if len(cells) > lim.max_trace_cells:
            raise _fail("too many cells to trace", cause="too_many_cells", count=len(cells))
        self.recalc.version()
        path = Path(path)
        validate(path)
        ws = Path(tempfile.mkdtemp(prefix="desk-trace-aspose-"))
        try:
            copy = ws / path.name
            shutil.copyfile(path, copy)
            req = ws / "cells.json"
            req.write_text(json.dumps([[s, r] for s, r in cells], ensure_ascii=False), encoding="utf-8")
            res = ws / "trace.json"
            run_dir = ws / "run"
            run_dir.mkdir()
            _run_engine(
                self.recalc._worker("trace", str(copy), str(req), str(res)),
                cwd=run_dir,
                env=_worker_env(run_dir),
                deadline=time.monotonic() + self.timeout_s,
                log_cap=lim.max_log_bytes,
                memory_limit=self.recalc.memory_limit,
                engine="aspose",
            )
            _checked_output(res, lim, "aspose", run_dir / "engine.stderr")
            data = json.loads(res.read_text(encoding="utf-8"))
        finally:
            shutil.rmtree(ws, ignore_errors=True)
        got = {(s, r): list(v) for s, r, v in data}
        return {(s, r): got.get((s, r), []) for s, r in cells}


# ---------------------------------------------------------------------------
# The Aspose worker (runs in its own process: python -I -m desk.xlsx.recalc aspose-worker ...)
# ---------------------------------------------------------------------------


def _area_text(area: Any) -> str:
    """An Aspose ``ReferredArea`` as an Excel-style sheet-qualified reference."""
    from desk.xlsx.reader import col_letter

    sheet = str(area.sheet_name or "")
    if getattr(area, "is_external_link", False):
        book = str(area.external_file_name or "").replace("\\", "/").rsplit("/", 1)[-1]
        sheet = f"[{book}]{sheet}"
    r1, c1 = int(area.start_row) + 1, int(area.start_column) + 1
    r2, c2 = int(area.end_row) + 1, int(area.end_column) + 1
    if getattr(area, "is_entire_column", False):
        rng = f"{col_letter(c1)}:{col_letter(c2)}"
    elif getattr(area, "is_entire_row", False):
        rng = f"{r1}:{r2}"
    elif not getattr(area, "is_area", False) or (r1, c1) == (r2, c2):
        rng = f"{col_letter(c1)}{r1}"
    else:
        rng = f"{col_letter(c1)}{r1}:{col_letter(c2)}{r2}"
    return f"{_quote(sheet)}!{rng}"


def _aspose_worker(argv: list[str]) -> int:  # pragma: no cover - exercised through a subprocess
    import argparse

    ap = argparse.ArgumentParser(prog="aspose-worker")
    ap.add_argument("--module-path")
    ap.add_argument("--licence")
    ap.add_argument("command", choices=["version", "recalc", "trace"])
    ap.add_argument("args", nargs="*")
    ns = ap.parse_args(argv)
    if ns.module_path:
        sys.path.insert(0, ns.module_path)
    import aspose.cells as ac  # the Aspose.Cells for Python via .NET API

    if ns.licence:
        ac.License().set_license(ns.licence)
    if ns.command == "version":
        print(f"Aspose.Cells {ac.CellsHelper.get_version()}")
        return 0
    src = ns.args[0]
    opts = ac.LoadOptions(ac.LoadFormat.AUTO)
    opts.memory_setting = ac.MemorySetting.MEMORY_PREFERENCE
    wb = ac.Workbook(src, opts)
    if ns.command == "recalc":
        copts = ac.CalculationOptions()
        copts.ignore_error = True
        copts.recursive = True
        wb.calculate_formula(copts)
        wb.save(ns.args[1], ac.SaveFormat.XLSX)
        return 0
    cells = json.loads(Path(ns.args[1]).read_text(encoding="utf-8"))
    out = []
    for sheet, ref in cells:
        ws = wb.worksheets.get(sheet)
        refs: list[str] = []
        if ws is not None:
            cell = ws.cells.get(ref)
            areas = cell.get_precedents() if cell is not None and cell.is_formula else None
            if areas is not None:
                for i in range(len(areas)):
                    refs.append(_area_text(areas[i]))
        out.append([sheet, ref, refs])
    Path(ns.args[2]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return 0


def _main(argv: list[str]) -> int:  # pragma: no cover - process entry point
    if argv and argv[0] == "aspose-worker":
        return _aspose_worker(argv[1:])
    print("usage: python -m desk.xlsx.recalc aspose-worker {version|recalc|trace} ...", file=sys.stderr)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_main(sys.argv[1:]))
