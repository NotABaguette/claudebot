"""A small, dependency-free PDF writer: pages of Helvetica text, lines and boxes.

Used for the integrity desk's synthetic sample documents and its printable reports. Text is WinAnsi
(Latin-1 subset); anything else is replaced with '?', which is enough for reports and test fixtures.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass, field

A4 = (595.28, 841.89)


def _esc(s: str) -> str:
    b = s.encode("cp1252", errors="replace").decode("cp1252")
    return b.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


# Helvetica widths (1/1000 em) for ASCII 32..126, from the standard AFM.
_HW = [
    278,
    278,
    355,
    556,
    556,
    889,
    667,
    191,
    333,
    333,
    389,
    584,
    278,
    333,
    278,
    278,
    556,
    556,
    556,
    556,
    556,
    556,
    556,
    556,
    556,
    556,
    278,
    278,
    584,
    584,
    584,
    556,
    1015,
    667,
    667,
    722,
    722,
    667,
    611,
    778,
    722,
    278,
    500,
    667,
    556,
    833,
    722,
    778,
    667,
    778,
    722,
    667,
    611,
    722,
    667,
    944,
    667,
    667,
    611,
    278,
    278,
    278,
    469,
    556,
    333,
    556,
    556,
    500,
    556,
    556,
    278,
    556,
    556,
    222,
    222,
    500,
    222,
    833,
    556,
    556,
    556,
    556,
    333,
    500,
    278,
    556,
    500,
    722,
    500,
    500,
    500,
    334,
    260,
    334,
    584,
]


def text_width(s: str, size: float) -> float:
    return sum(_HW[ord(c) - 32] if 32 <= ord(c) <= 126 else 556 for c in s) * size / 1000


@dataclass
class _Page:
    ops: list[str] = field(default_factory=list)


class PdfWriter:
    """Coordinates are points from the top-left corner (y grows downwards), like the text layer reads them."""

    def __init__(self, size: tuple[float, float] = A4, title: str = "") -> None:
        self.w, self.h = size
        self.title = title
        self.pages: list[_Page] = []
        self.new_page()

    def new_page(self) -> None:
        self.pages.append(_Page())

    @property
    def _ops(self) -> list[str]:
        return self.pages[-1].ops

    def text(self, x: float, y: float, s: str, size: float = 10, bold: bool = False) -> float:
        """Draw ``s`` with its baseline at ``y`` from the top; returns the width."""
        font = "F2" if bold else "F1"
        self._ops.append(f"BT /{font} {size:.2f} Tf {x:.2f} {self.h - y:.2f} Td ({_esc(s)}) Tj ET")
        return text_width(s, size)

    def text_right(self, x_right: float, y: float, s: str, size: float = 10, bold: bool = False) -> None:
        self.text(x_right - text_width(s, size), y, s, size, bold)

    def line(self, x0: float, y0: float, x1: float, y1: float, width: float = 0.5) -> None:
        self._ops.append(f"{width:.2f} w {x0:.2f} {self.h - y0:.2f} m {x1:.2f} {self.h - y1:.2f} l S")

    def rect(
        self, x: float, y: float, w: float, h: float, fill: tuple[float, float, float] | None = None
    ) -> None:
        if fill:
            r, g, b = fill
            self._ops.append(
                f"q {r:.3f} {g:.3f} {b:.3f} rg {x:.2f} {self.h - y - h:.2f} {w:.2f} {h:.2f} re f Q"
            )
        else:
            self._ops.append(f"0.5 w {x:.2f} {self.h - y - h:.2f} {w:.2f} {h:.2f} re S")

    def to_bytes(self) -> bytes:
        objs: list[bytes] = []

        def add(b: bytes) -> int:
            objs.append(b)
            return len(objs)

        catalog = add(b"")  # filled in below
        pages_id = add(b"")
        f1 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        f2 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        kids = []
        for p in self.pages:
            data = zlib.compress("\n".join(p.ops).encode("cp1252", errors="replace"), 9)
            content = add(
                b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data) + data + b"\nendstream"
            )
            kids.append(
                add(
                    (
                        f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {self.w:.2f} {self.h:.2f}] "
                        f"/Resources << /Font << /F1 {f1} 0 R /F2 {f2} 0 R >> >> /Contents {content} 0 R >>"
                    ).encode()
                )
            )
        objs[catalog - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode()
        kid_refs = " ".join(f"{k} 0 R" for k in kids)
        objs[pages_id - 1] = f"<< /Type /Pages /Kids [{kid_refs}] /Count {len(kids)} >>".encode()
        info = add(
            f"<< /Title ({_esc(self.title)}) /Producer (Forge Desk) >>".encode("cp1252", errors="replace")
        )
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, o in enumerate(objs, 1):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        for off in offsets:
            out += b"%010d 00000 n \n" % off
        out += b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
            len(objs) + 1,
            catalog,
            info,
            xref,
        )
        return bytes(out)
