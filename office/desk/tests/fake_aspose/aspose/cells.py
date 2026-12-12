"""FAKE ``aspose.cells`` for X3 tests. THIS IS NOT ASPOSE.CELLS AND COMPUTES NOTHING.

It implements only the slice of the Aspose.Cells for Python via .NET API that
``desk.xlsx.recalc`` calls (``License``, ``CellsHelper.get_version``, ``LoadOptions``, ``Workbook``,
``calculate_formula``, ``save``, ``worksheets.get(name).cells.get(ref).get_precedents()``), so the
adapter's process control, licence check, value read-back, provenance and engine comparison can be
tested on a machine without the library. "Recalculation" returns the workbook's own cached values;
precedents come from the W1 parser. No figure produced through this fake is an Aspose result.

Test controls (environment): ``FAKE_ASPOSE_SLEEP`` seconds to hang in ``Workbook()``;
``FAKE_ASPOSE_CRASH=1`` to die with SIGSEGV; ``FAKE_ASPOSE_PERTURB="Sheet!A1=123"`` to change one
formula cell's value in the saved output.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import signal
import time
from decimal import Decimal
from pathlib import Path


class License:
    def set_license(self, path: str) -> None:
        if not Path(path).is_file():
            raise RuntimeError("licence file not found")


class CellsHelper:
    @staticmethod
    def get_version() -> str:
        return "0.0.0-FAKE"


class LoadFormat:
    AUTO = 0
    XLSX = 6


class SaveFormat:
    XLSX = 6


class MemorySetting:
    NORMAL = 0
    MEMORY_PREFERENCE = 1


class LoadOptions:
    def __init__(self, load_format: int = LoadFormat.AUTO) -> None:
        self.load_format = load_format
        self.memory_setting = MemorySetting.NORMAL


class CalculationOptions:
    def __init__(self) -> None:
        self.ignore_error = False
        self.recursive = False


@dataclasses.dataclass
class ReferredArea:
    sheet_name: str
    start_row: int
    start_column: int
    end_row: int
    end_column: int
    is_area: bool
    is_external_link: bool = False
    external_file_name: str = ""
    is_entire_column: bool = False
    is_entire_row: bool = False


class _Cell:
    def __init__(self, wb: Workbook, sheet: str, ref: str, formula: str | None) -> None:
        self._wb, self._sheet, self._ref, self._formula = wb, sheet, ref, formula
        self.is_formula = formula is not None

    def get_precedents(self) -> list[ReferredArea]:
        from desk.model import formula as fm
        from desk.xlsx.reader import MAX_COL, MAX_ROW, parse_range, read_structure

        st = read_structure(self._wb.path)
        ctx = fm.context_from_structure(st, self._sheet, self._ref)
        links = {x.index: x.target for x in st.external_links} if hasattr(st, "external_links") else {}
        out = []
        for r in fm.parse(self._formula or "", ctx).refs:
            if r.sheet is None or r.range is None:
                continue
            r1, c1, r2, c2 = parse_range(r.range)
            out.append(
                ReferredArea(
                    sheet_name=r.sheet,
                    start_row=r1 - 1,
                    start_column=c1 - 1,
                    end_row=r2 - 1,
                    end_column=c2 - 1,
                    is_area=(r1, c1) != (r2, c2),
                    is_external_link=r.external_index is not None,
                    external_file_name=str(links.get(r.external_index, "")) if r.external_index else "",
                    is_entire_column=r1 == 1 and r2 == MAX_ROW,
                    is_entire_row=c1 == 1 and c2 == MAX_COL,
                )
            )
        return out


class _Cells:
    def __init__(self, wb: Workbook, sheet: str) -> None:
        self._wb, self._sheet = wb, sheet

    def get(self, ref: str) -> _Cell:
        return _Cell(self._wb, self._sheet, ref, self._wb.formulas.get((self._sheet, ref)))


class _Sheet:
    def __init__(self, wb: Workbook, name: str) -> None:
        self.cells = _Cells(wb, name)


class _Sheets:
    def __init__(self, wb: Workbook) -> None:
        self._wb = wb

    def get(self, name: str) -> _Sheet | None:
        from desk.xlsx.reader import sheet_names

        return _Sheet(self._wb, name) if name in sheet_names(self._wb.path) else None


class Workbook:
    def __init__(self, path: str, options: LoadOptions | None = None) -> None:
        from desk.xlsx.reader import read_cells

        if os.environ.get("FAKE_ASPOSE_CRASH"):
            os.kill(os.getpid(), signal.SIGSEGV)
        if os.environ.get("FAKE_ASPOSE_SLEEP"):
            time.sleep(float(os.environ["FAKE_ASPOSE_SLEEP"]))
        self.path = path
        self.formulas = {(c.sheet, c.ref): c.formula for c in read_cells(path) if c.formula}
        self.worksheets = _Sheets(self)

    def calculate_formula(self, options: CalculationOptions | None = None) -> None:
        return None  # FAKE: nothing is calculated

    def save(self, out: str, fmt: int = SaveFormat.XLSX) -> None:
        shutil.copyfile(self.path, out)
        spec = os.environ.get("FAKE_ASPOSE_PERTURB")
        if spec:
            from desk.types import NumberValue
            from desk.xlsx.patcher import inject_cached_values

            where, value = spec.split("=", 1)
            sheet, ref = where.rsplit("!", 1)
            inject_cached_values(out, {(sheet, ref): NumberValue(type="number", value=Decimal(value))})
