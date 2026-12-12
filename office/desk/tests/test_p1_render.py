"""P1 rendering: deterministic 300 DPI PNGs (synthetic fixtures)."""

from __future__ import annotations

import hashlib
import struct
import subprocess
import sys

import pytest
from p1_util import FAST, T0, decode_png, doc, gray

from desk.pdf import render as rnd
from desk.pdf import textlayer as tl
from desk.pdf.ingest import ingest, with_limits


def test_300_dpi_is_byte_identical_across_runs_and_processes() -> None:
    d = ingest(T0 / "invoice_fa.pdf")  # isolated: each render is a fresh worker process
    a = rnd.render(d, 1, 300)
    b = rnd.render(d, 1, 300)
    c = rnd.render(with_limits(d, isolate=False), 1, 300)
    assert a == b == c
    # A separate interpreter (fresh PDFium state, other hash seed) gives the same bytes.
    code = (
        "import sys, hashlib; from desk.pdf.ingest import ingest, PdfLimits;"
        "from desk.pdf.render import render;"
        "d = ingest(sys.argv[1], limits=PdfLimits(isolate=False));"
        "print(hashlib.sha256(render(d, 1, 300)).hexdigest())"
    )
    out = subprocess.run(
        [sys.executable, "-c", code, str(T0 / "invoice_fa.pdf")],
        capture_output=True,
        text=True,
        check=True,
        env={"PYTHONHASHSEED": "12345", "PATH": "/usr/bin:/bin"},
    )
    assert out.stdout.strip() == hashlib.sha256(a).hexdigest()


def test_png_structure_size_and_dpi() -> None:
    d = doc("invoice_en.pdf")
    png = rnd.render(d, 1)  # default 300 DPI
    w, h, rgb, kinds = decode_png(png)
    assert kinds == [b"IHDR", b"pHYs", b"IDAT", b"IEND"]  # no time or text chunks
    assert (w, h) == rnd.pixel_size(595.2756, 841.8898, 300) == (2480, 3508)
    phys = png[png.index(b"pHYs") + 4 : png.index(b"pHYs") + 13]
    assert struct.unpack(">IIB", phys) == (11811, 11811, 1)  # 300 DPI in pixels per metre
    assert len(rgb) == w * h * 3


def test_rendering_is_rgb_on_white_with_ink_where_words_are() -> None:
    """The coordinate contract for PageRegion: a word's box in points times dpi/72 is where it shows."""
    d = doc("invoice_ar.pdf")
    dpi = 150
    w, h, rgb, _ = decode_png(rnd.render(d, 1, dpi))
    g = gray(rgb, w, h)
    assert g[0:20, 0:20].min() == 255  # white margin
    k = dpi / 72
    for word in tl.page_words(d, 1).words:
        x0, y0, x1, y1 = (round(v * k) for v in word.box_pt)
        assert g[y0:y1, x0:x1].min() < 100, word.text


@pytest.mark.parametrize("n, size", [(1, (490, 300)), (2, (595, 842)), (3, (842, 595))])
def test_rotated_pages_render_as_displayed(n: int, size: tuple[int, int]) -> None:
    w, h, _, _ = decode_png(rnd.render(doc("rotated_cropped.pdf"), n, 72))
    assert (w, h) == size


@pytest.mark.parametrize("dpi", [0, 5, 5000, True, "300", None])
def test_dpi_is_validated(dpi) -> None:
    with pytest.raises(ValueError):
        rnd.render(doc("invoice_en.pdf"), 1, dpi)


def test_fractional_dpi_and_scan_page() -> None:
    w, h, rgb, _ = decode_png(rnd.render(doc("invoice_scan.pdf"), 1, 72.5))
    assert (w, h) == rnd.pixel_size(595.2756, 841.8898, 72.5)
    assert gray(rgb, w, h).min() < 100  # the scanned image is drawn


def test_render_in_process_limits_are_checked_in_worker_too() -> None:
    d = with_limits(doc("invoice_en.pdf"), max_render_pixels=10_000)
    from desk.pdf.ingest import PdfLimitExceeded, run_doc_op

    with pytest.raises(PdfLimitExceeded):
        rnd.render(d, 1, 72)
    with pytest.raises(PdfLimitExceeded):  # the operation itself re-checks (defence in depth)
        run_doc_op(d, "render", {"page": 1, "dpi": 72})
    assert FAST.max_render_pixels > 2480 * 3508
