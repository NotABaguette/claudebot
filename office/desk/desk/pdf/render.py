"""P1 rendering: deterministic page images for the vision readers and the Desk app.

``render(doc, n, dpi=300) -> bytes`` returns an RGB PNG of page ``n`` (1-based) as displayed (CropBox,
after /Rotate), on white, annotations drawn (stamps and signatures are visible content), forms never
initialised. The same PDFium build, page and DPI give byte-identical PNGs: PDFium renders
deterministically, the PNG holds only IHDR, pHYs (the DPI), IDAT and IEND (no time or text chunks),
rows use filter 0 and zlib level 6 in one stream. The pixel size is ``round(width_pt * dpi / 72)`` by
``round(height_pt * dpi / 72)``, so a box in page points maps to pixels by ``dpi / 72``.

Memory is bounded by ``PdfLimits.max_render_pixels`` (checked before any bitmap is allocated) and,
in the isolated worker, by its address-space limit.
"""

from __future__ import annotations

import struct
import zlib
from typing import Any

from desk.pdf.ingest import (
    PDFIUM_LOCK,
    PdfDoc,
    PdfLimits,
    _limit,
    open_pdfium,
    png_chunk,
    register,
    run_doc_op,
)

__all__ = [
    "MAX_DPI",
    "MIN_DPI",
    "pixel_size",
    "remove_text_objects",
    "render",
    "render_bgra_region",
    "render_gray",
    "render_gray_region",
]

MIN_DPI = 18
MAX_DPI = 1200
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def pixel_size(width_pt: float, height_pt: float, dpi: float) -> tuple[int, int]:
    """Bitmap size of a page of the given displayed size at ``dpi``."""
    return max(1, round(width_pt * dpi / 72.0)), max(1, round(height_pt * dpi / 72.0))


def _check_dpi(dpi: float) -> float:
    if isinstance(dpi, bool) or not isinstance(dpi, (int, float)) or not MIN_DPI <= dpi <= MAX_DPI:
        raise ValueError(f"dpi must be a number in {MIN_DPI}..{MAX_DPI}, got {dpi!r}")
    return float(dpi)


def _displayed_size(page: Any) -> tuple[float, float]:
    left, bottom, right, top = page.get_cropbox()
    w0, h0 = abs(right - left), abs(top - bottom)
    return (h0, w0) if page.get_rotation() % 180 == 90 else (w0, h0)


def _render_raw(page: Any, dpi: float, gray: bool, limits: PdfLimits | None) -> tuple[bytes, int, int, int]:
    """Render to a PDFium bitmap; returns (buffer, width, height, stride)."""
    import pypdfium2.raw as raw

    wpt, hpt = _displayed_size(page)
    w, h = pixel_size(wpt, hpt, dpi)
    if limits is not None and w * h > limits.max_render_pixels:
        raise _limit(
            "max_render_pixels",
            w * h,
            limits.max_render_pixels,
            f"rendering {w}x{h} px exceeds the pixel limit",
        )
    fmt = raw.FPDFBitmap_Gray if gray else raw.FPDFBitmap_BGRx
    bitmap = raw.FPDFBitmap_CreateEx(w, h, fmt, None, 0)
    if not bitmap:
        raise MemoryError("PDFium could not allocate the bitmap")
    try:
        raw.FPDFBitmap_FillRect(bitmap, 0, 0, w, h, 0xFFFFFFFF)
        flags = raw.FPDF_ANNOT | (raw.FPDF_GRAYSCALE if gray else 0)
        raw.FPDF_RenderPageBitmap(bitmap, page, 0, 0, w, h, 0, flags)
        stride = raw.FPDFBitmap_GetStride(bitmap)
        ptr = raw.FPDFBitmap_GetBuffer(bitmap)
        import ctypes

        buf = ctypes.string_at(ptr, stride * h)
    finally:
        raw.FPDFBitmap_Destroy(bitmap)
    return buf, w, h, stride


def render_gray(page: Any, dpi: float, limits: PdfLimits | None = None) -> Any:
    """An 8-bit grayscale numpy array of an open PDFium page (used by the gate).

    With ``limits``, ``max_render_pixels`` is checked before the bitmap is allocated."""
    import numpy as np

    buf, w, h, stride = _render_raw(page, dpi, True, limits)
    arr = np.frombuffer(buf, dtype=np.uint8).reshape(h, stride)[:, :w]
    return arr.copy()


def render_gray_region(page: Any, dpi: float, c0: int, r0: int, c1: int, r1: int) -> Any:
    """Pixels ``[r0:r1, c0:c1]`` of ``render_gray(page, dpi)``, rendering only that window.

    The page is laid out exactly as for the full rendering (same size, integer offset), so unchanged
    content gives identical pixels; the bitmap is only the window's size."""
    import ctypes

    import numpy as np
    import pypdfium2.raw as raw

    wpt, hpt = _displayed_size(page)
    w, h = pixel_size(wpt, hpt, dpi)
    bw, bh = c1 - c0, r1 - r0
    if bw <= 0 or bh <= 0 or c0 < 0 or r0 < 0 or c1 > w or r1 > h:
        raise ValueError(f"window {(c0, r0, c1, r1)} outside the {w}x{h} page")
    bitmap = raw.FPDFBitmap_CreateEx(bw, bh, raw.FPDFBitmap_Gray, None, 0)
    if not bitmap:
        raise MemoryError("PDFium could not allocate the bitmap")
    try:
        raw.FPDFBitmap_FillRect(bitmap, 0, 0, bw, bh, 0xFFFFFFFF)
        raw.FPDF_RenderPageBitmap(bitmap, page, -c0, -r0, w, h, 0, raw.FPDF_ANNOT | raw.FPDF_GRAYSCALE)
        stride = raw.FPDFBitmap_GetStride(bitmap)
        buf = ctypes.string_at(raw.FPDFBitmap_GetBuffer(bitmap), stride * bh)
    finally:
        raw.FPDFBitmap_Destroy(bitmap)
    return np.frombuffer(buf, dtype=np.uint8).reshape(bh, stride)[:, :bw].copy()


def render_bgra_region(page: Any, dpi: float, c0: int, r0: int, c1: int, r1: int) -> Any:
    """Pixels ``[r0:r1, c0:c1]`` of the page at ``dpi`` on a *transparent* background, as an
    (h, w, 4) BGRA array: alpha shows what the active objects cover. No annotations."""
    import ctypes

    import numpy as np
    import pypdfium2.raw as raw

    wpt, hpt = _displayed_size(page)
    w, h = pixel_size(wpt, hpt, dpi)
    bw, bh = c1 - c0, r1 - r0
    if bw <= 0 or bh <= 0 or c0 < 0 or r0 < 0 or c1 > w or r1 > h:
        raise ValueError(f"window {(c0, r0, c1, r1)} outside the {w}x{h} page")
    bitmap = raw.FPDFBitmap_CreateEx(bw, bh, raw.FPDFBitmap_BGRA, None, 0)
    if not bitmap:
        raise MemoryError("PDFium could not allocate the bitmap")
    try:
        raw.FPDFBitmap_FillRect(bitmap, 0, 0, bw, bh, 0x00000000)
        raw.FPDF_RenderPageBitmap(bitmap, page, -c0, -r0, w, h, 0, 0)
        stride = raw.FPDFBitmap_GetStride(bitmap)
        buf = ctypes.string_at(raw.FPDFBitmap_GetBuffer(bitmap), stride * bh)
    finally:
        raw.FPDFBitmap_Destroy(bitmap)
    return np.frombuffer(buf, dtype=np.uint8).reshape(bh, stride)[:, : bw * 4].reshape(bh, bw, 4).copy()


def remove_text_objects(page: Any) -> int:
    """Remove every text object from an open page, inside form XObjects too; returns how many.

    Only ever applied to a private copy of the document opened for the gate; nothing is saved."""
    import pypdfium2.raw as raw

    removed = 0

    def walk_form(form: Any) -> None:
        nonlocal removed
        i = raw.FPDFFormObj_CountObjects(form) - 1
        while i >= 0:
            obj = raw.FPDFFormObj_GetObject(form, i)
            kind = raw.FPDFPageObj_GetType(obj)
            if kind == raw.FPDF_PAGEOBJ_TEXT:
                if raw.FPDFFormObj_RemoveObject(form, obj):
                    raw.FPDFPageObj_Destroy(obj)
                    removed += 1
            elif kind == raw.FPDF_PAGEOBJ_FORM:
                walk_form(obj)
            i -= 1

    i = raw.FPDFPage_CountObjects(page) - 1
    while i >= 0:
        obj = raw.FPDFPage_GetObject(page, i)
        kind = raw.FPDFPageObj_GetType(obj)
        if kind == raw.FPDF_PAGEOBJ_TEXT:
            if raw.FPDFPage_RemoveObject(page, obj):
                raw.FPDFPageObj_Destroy(obj)
                removed += 1
        elif kind == raw.FPDF_PAGEOBJ_FORM:
            walk_form(obj)
        i -= 1
    return removed


def encode_png(rgb: bytes, w: int, h: int, dpi: float) -> bytes:
    """Deterministic RGB PNG: IHDR, pHYs, one zlib stream (level 6, filter 0 rows), IEND."""
    row = w * 3
    raw_rows = bytearray((row + 1) * h)
    mv = memoryview(rgb)
    for y in range(h):
        start = y * (row + 1)
        raw_rows[start + 1 : start + 1 + row] = mv[y * row : (y + 1) * row]
    ppm = round(dpi / 0.0254)
    return (
        _PNG_SIGNATURE
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + png_chunk(b"pHYs", struct.pack(">IIB", ppm, ppm, 1))
        + png_chunk(b"IDAT", zlib.compress(bytes(raw_rows), 6))
        + png_chunk(b"IEND", b"")
    )


@register("render")
def _op_render(
    data: bytes, password: str | None, limits: PdfLimits, args: dict[str, Any]
) -> tuple[Any, bytes]:
    n = int(args["page"])
    dpi = _check_dpi(args["dpi"])
    with PDFIUM_LOCK:
        pdf = open_pdfium(data, password)
        try:
            page = pdf[n - 1]
            try:
                buf, w, h, stride = _render_raw(page, dpi, False, limits)
            finally:
                page.close()
        finally:
            pdf.close()
    # BGRx rows to packed RGB.
    rgb = bytearray(w * h * 3)
    if stride == w * 4:
        rgb[0::3] = buf[2::4]
        rgb[1::3] = buf[1::4]
        rgb[2::3] = buf[0::4]
    else:  # pragma: no cover - PDFium pads only odd formats
        for y in range(h):
            r = buf[y * stride : y * stride + w * 4]
            o = y * w * 3
            rgb[o : o + w * 3 : 3] = r[2::4]
            rgb[o + 1 : o + w * 3 : 3] = r[1::4]
            rgb[o + 2 : o + w * 3 : 3] = r[0::4]
    return {"width": w, "height": h, "dpi": dpi}, encode_png(bytes(rgb), w, h, dpi)


def render(doc: PdfDoc, n: int, dpi: float = 300) -> bytes:
    """PLAN interface: page ``n`` (1-based) as an RGB PNG at ``dpi`` (default 300), deterministic."""
    page = doc.page(n)
    dpi = _check_dpi(dpi)
    w, h = pixel_size(page.width_pt, page.height_pt, dpi)
    if w * h > doc.limits.max_render_pixels:
        raise _limit(
            "max_render_pixels",
            w * h,
            doc.limits.max_render_pixels,
            f"rendering {w}x{h} px exceeds the pixel limit",
        )
    _, png = run_doc_op(doc, "render", {"page": n, "dpi": dpi})
    return png
