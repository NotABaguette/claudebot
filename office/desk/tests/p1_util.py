"""Helpers for the P1 PDF tests (ingest, text layer, rendering). Fixtures are synthetic."""

from __future__ import annotations

import json
import re
import struct
import unicodedata
import zlib
from functools import cache
from pathlib import Path

import pytest

pytest.importorskip("pypdfium2")
pytest.importorskip("numpy")

from desk.pdf.ingest import PdfDoc, PdfLimits, ingest

HERE = Path(__file__).resolve().parent
T0 = HERE.parent.parent / "fixtures" / "structure"
P1 = HERE / "pdf_fixtures"

FAST = PdfLimits(isolate=False)  # in-process: the same operations, without the worker's start-up cost


@cache
def t0_manifest() -> dict:
    return json.loads((T0 / "manifest.json").read_text(encoding="utf-8"))


@cache
def p1_manifest() -> dict:
    return json.loads((P1 / "manifest.json").read_text(encoding="utf-8"))


def t0_entry(name: str) -> dict:
    return next(e for e in t0_manifest()["pdfs"] if e["file"] == name)


def p1_entry(name: str) -> dict:
    return next(e for e in p1_manifest()["pdfs"] if e["file"] == name)


@cache
def doc(name: str, password: str | None = None) -> PdfDoc:
    """An in-process document from T0 or P1 by file name."""
    path = T0 / name if (T0 / name).exists() else P1 / name
    return ingest(path, password=password, limits=FAST)


def fold(text: str) -> str:
    """Comparison form of a word: NFKC (presentation forms), no ZWNJ."""
    return unicodedata.normalize("NFKC", text).replace("‌", "")


_DIGIT_RUN = re.compile(r"[0-9٠-٩۰-۹]+")


def t0_key(text: str) -> str:
    """T0's generator draws digit tokens left to right and brackets naively, not with the bidirectional
    algorithm (``۱۴۰۴-۰۸۷`` after Persian letters is shown ``۰۸۷-۱۴۰۴`` by any UBA renderer, ``۱۰٪``
    as ``٪۱۰``; ``100)`` is drawn as an opening bracket). Such tokens are compared by their digit runs
    and other characters, order aside, and without brackets. Everything else compares exactly."""
    t = fold(text).translate({ord(c): None for c in "()"})
    if not _DIGIT_RUN.search(t):
        return t
    runs = sorted(_DIGIT_RUN.findall(t))
    rest = sorted(_DIGIT_RUN.sub("", t))
    return "|".join(runs) + "#" + "".join(rest)


def to_display(box: list[float], page_height: float) -> tuple[float, float, float, float]:
    """A T0/P1 manifest box (user space, bottom-left origin) on an unrotated, uncropped page."""
    x0, y0, x1, y1 = box
    return (x0, page_height - y1, x1, page_height - y0)


def match_words(expected: list[dict], got, convert, key=fold, tol: float = 2.0):
    """Greedy one-to-one match of expected words to extracted ones by key and box distance (points).

    Returns (matched, worst deviation, unmatched expected)."""
    used: set[int] = set()
    worst = 0.0
    missing = []
    for w in expected:
        ex = convert(w["box"])
        best = None
        for i, g in enumerate(got):
            if i in used or key(g.text) != key(w["text"]):
                continue
            dev = max(abs(a - b) for a, b in zip(ex, g.box_pt, strict=True))
            if best is None or dev < best[0]:
                best = (dev, i)
        if best is not None and best[0] <= tol:
            used.add(best[1])
            worst = max(worst, best[0])
        else:
            missing.append(w["text"])
    return len(expected) - len(missing), worst, missing


def decode_png(data: bytes) -> tuple[int, int, bytes, list[bytes]]:
    """(width, height, RGB bytes, chunk types) of the PNGs ``render`` writes (8-bit RGB, filter 0)."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, kinds, idat = 8, [], b""
    w = h = 0
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        kind = data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length : pos + 12 + length])
        assert crc == zlib.crc32(kind + body) & 0xFFFFFFFF
        kinds.append(kind)
        if kind == b"IHDR":
            w, h, depth, ctype, _c, _f, _i = struct.unpack(">IIBBBBB", body)
            assert (depth, ctype) == (8, 2)
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    raw = zlib.decompress(idat)
    row = w * 3
    assert len(raw) == h * (row + 1)
    assert all(raw[y * (row + 1)] == 0 for y in range(h))
    rgb = b"".join(raw[y * (row + 1) + 1 : (y + 1) * (row + 1)] for y in range(h))
    return w, h, rgb, kinds


def gray(rgb: bytes, w: int, h: int):
    import numpy as np

    return np.frombuffer(rgb, dtype=np.uint8).reshape(h, w, 3).min(axis=2)
