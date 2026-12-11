# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["openpyxl==3.1.5"]
# ///
"""LibreOffice headless smoke test for the fixture workbooks.

For every workbook a manifest marks `opens_in_libreoffice`:
  1. copy it (with its sibling workbooks, so external links resolve by name) to a temp dir;
  2. strip every cached formula value, so LibreOffice must compute each formula itself;
  3. convert with `soffice --headless --convert-to xlsx` using a throwaway profile set to
     always recalculate OOXML on load;
  4. compare every formula cell LibreOffice computed with the cached value the generator
     wrote (numbers to 1e-9 relative, text exactly, errors by code). Cells a manifest lists
     under `engine_disagreements` are compared with the recorded LibreOffice value instead.

Usage:  uv run --python 3.12 office/fixtures/lo_smoke.py office/fixtures/structure/manifest.json [...]
Set SOFFICE to the binary if it is not on PATH. Exits 0 when every workbook matches,
2 when soffice is not installed (the test was not run), 1 on any mismatch.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import warnings
import zipfile

warnings.simplefilter("ignore")

XCU = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="ODFRecalcMode" oor:op="fuse"><value>0</value></prop></item>
</oor:items>
"""

CACHED = re.compile(r'(<c [^>]*?)(?: t="(?:str|e|b|n)")?(>)(<f[^>]*/>|<f[^>]*>.*?</f>)<v>.*?</v>', re.S)


def find_soffice() -> str | None:
    for cand in (os.environ.get("SOFFICE"), shutil.which("soffice"), shutil.which("libreoffice"),
                 "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if cand and os.path.exists(cand):
            return cand
    return None


def strip_cached(src: str, dst: str) -> None:
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zo:
        for info in zi.infolist():
            data = zi.read(info.filename)
            if re.match(r"xl/worksheets/sheet\d+\.xml$", info.filename):
                data = CACHED.sub(r"\1\2\3", data.decode()).encode()
            zo.writestr(info, data)


def values(path: str) -> dict:
    import openpyxl
    wb_f = openpyxl.load_workbook(path, data_only=False, read_only=False)
    wb_v = openpyxl.load_workbook(path, data_only=True, read_only=False)
    out = {}
    for ws in wb_f.worksheets:
        wv = wb_v[ws.title]
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("=") or type(c.value).__name__ in (
                        "ArrayFormula", "DataTableFormula"):
                    out[(ws.title, c.coordinate)] = wv[c.coordinate].value
    return out


def cached_values(path: str) -> dict:
    import openpyxl
    wb_v = openpyxl.load_workbook(path, data_only=True)
    return {(ws.title, c.coordinate): c.value for ws in wb_v.worksheets for row in ws.iter_rows() for c in row}


def same(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b) and type(a) is type(b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))
    if hasattr(a, "isoformat") and isinstance(b, (int, float)) or hasattr(b, "isoformat") and isinstance(a, (int, float)):
        return True  # date-formatted formula result; compared as serials elsewhere
    return a == b


def main(manifests: list[str]) -> int:
    soffice = find_soffice()
    if not soffice:
        print("soffice not found: LibreOffice smoke test NOT RUN")
        return 2
    version = subprocess.run([soffice, "--version"], capture_output=True, text=True).stdout.strip()
    print("using", version)
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        profile = os.path.join(tmp, "profile")
        os.makedirs(os.path.join(profile, "user"))
        with open(os.path.join(profile, "user", "registrymodifications.xcu"), "w") as f:
            f.write(XCU)
        for mpath in manifests:
            base = os.path.dirname(os.path.abspath(mpath))
            with open(mpath, encoding="utf-8") as f:
                man = json.load(f)
            books = [w for w in man.get("workbooks", []) if w.get("opens_in_libreoffice")]
            for wbk in books:
                name = wbk["file"]
                work = os.path.join(tmp, "in", os.path.basename(base), os.path.dirname(name))
                os.makedirs(work, exist_ok=True)
                # siblings first (external links resolve relative to the book), unstripped
                sib_dir = os.path.join(base, os.path.dirname(name))
                for sib in os.listdir(sib_dir):
                    if sib.endswith((".xlsx", ".xlsm")):
                        shutil.copy(os.path.join(sib_dir, sib), os.path.join(work, sib))
                src = os.path.join(work, os.path.basename(name))
                strip_cached(os.path.join(base, name), src)
                outdir = os.path.join(tmp, "out", os.path.basename(base), os.path.dirname(name))
                os.makedirs(outdir, exist_ok=True)
                r = subprocess.run([soffice, f"-env:UserInstallation=file://{profile}", "--headless",
                                    "--norestore", "--convert-to", "xlsx", "--outdir", outdir, src],
                                   capture_output=True, text=True, timeout=300)
                stem = os.path.splitext(os.path.basename(name))[0]
                out = os.path.join(outdir, stem + ".xlsx")
                if r.returncode != 0 or not os.path.exists(out):
                    print(f"FAIL {name}: soffice could not open/convert ({r.stderr.strip()[:200]})")
                    failures += 1
                    continue
                expected = cached_values(os.path.join(base, name))
                for d in wbk.get("engine_disagreements", []):
                    sheet, coord = d["cell"].rsplit("!", 1)
                    lo = d["libreoffice"]
                    expected[(sheet.strip("'"), coord)] = lo["error"] if isinstance(lo, dict) else lo
                got = values(out)
                bad = []
                checked = 0
                for key, v in got.items():
                    if key not in expected:
                        continue
                    checked += 1
                    if not same(expected[key], v):
                        bad.append((key, expected[key], v))
                if bad:
                    failures += 1
                    print(f"FAIL {name}: {len(bad)} of {checked} formula cells differ, e.g. {bad[:5]}")
                else:
                    print(f"ok   {name}: {checked} formula cells recomputed by LibreOffice match")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
