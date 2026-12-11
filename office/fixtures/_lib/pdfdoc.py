"""Deterministic PDF fixtures with Persian, Arabic and English text (reportlab, invariant mode).

Two ways of writing right-to-left text:

* ``logical`` (a clean text layer): text is shaped with arabic-reshaper into presentation
  forms, then every glyph is drawn on its own at its visual position, in *logical* order.
  A text extractor that follows content-stream order returns the text in reading order
  (as presentation forms; NFKC folds them to base letters).
* ``visual`` (a broken text layer): the shaped line is reordered for display with the
  bidi algorithm and drawn as one string, left to right. It looks right on screen, but
  extraction returns the characters reversed. This is what many legacy generators emit.

Every placed word is recorded (text in logical order, NFKC-normalised, and its box in
PDF points with origin at the bottom-left), so the manifest can state the expected words.
"""

from __future__ import annotations

import importlib.util
import io
import os
import unicodedata
from dataclasses import dataclass, field

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas

FONT = "DejaVuSans"
FONT_BOLD = "DejaVuSans-Bold"


def font_dir() -> str:
    spec = importlib.util.find_spec("matplotlib")
    if spec is None or not spec.submodule_search_locations:
        raise RuntimeError("matplotlib (pinned) is needed only for its bundled DejaVu fonts")
    return os.path.join(spec.submodule_search_locations[0], "mpl-data", "fonts", "ttf")


def register_fonts() -> None:
    if FONT in pdfmetrics.getRegisteredFontNames():
        return
    d = font_dir()
    pdfmetrics.registerFont(TTFont(FONT, os.path.join(d, "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont(FONT_BOLD, os.path.join(d, "DejaVuSans-Bold.ttf")))


def is_rtl_char(ch: str) -> bool:
    return unicodedata.bidirectional(ch) in ("R", "AL")


def is_rtl_word(w: str) -> bool:
    return any(is_rtl_char(c) for c in w)


MIRROR = {"(": ")", ")": "(", "[": "]", "]": "[", "{": "}", "}": "{", "<": ">", ">": "<",
          "\u00ab": "\u00bb", "\u00bb": "\u00ab"}


def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


@dataclass
class Word:
    text: str          # logical order, as written in the source string
    box: tuple         # (x0, y0, x1, y1) in points, origin bottom-left

    def as_json(self) -> dict:
        return {"text": self.text, "box": [round(v, 2) for v in self.box]}


@dataclass
class Page:
    words: list[Word] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)   # logical text of each line


class Doc:
    def __init__(self, path: str, title: str) -> None:
        register_fonts()
        self.buf = io.BytesIO()
        self.path = path
        self.c = rl_canvas.Canvas(self.buf, pagesize=A4, invariant=1, pageCompression=1)
        self.c.setTitle(title)
        self.c.setAuthor("Forge Office fixture generator")
        self.c.setCreator("Forge Office fixture generator")
        self.c.setProducer("reportlab (invariant)")
        self.pages: list[Page] = [Page()]
        self.width, self.height = A4

    @property
    def page(self) -> Page:
        return self.pages[-1]

    def new_page(self) -> None:
        self.c.showPage()
        self.pages.append(Page())

    def _w(self, s: str, font: str, size: float) -> float:
        return pdfmetrics.stringWidth(s, font, size)

    # -- left-to-right text ------------------------------------------------
    def ltr(self, x: float, y: float, text: str, size: float = 10, bold: bool = False) -> float:
        font = FONT_BOLD if bold else FONT
        self.c.setFont(font, size)
        self.c.drawString(x, y, text)
        cx = x
        for w in text.split(" "):
            if w:
                ww = self._w(w, font, size)
                self.page.words.append(Word(w, (cx, y - size * 0.25, cx + ww, y + size * 0.8)))
                cx += ww
            cx += self._w(" ", font, size)
        self.page.lines.append(text)
        return self._w(text, font, size)

    def ltr_right(self, x_right: float, y: float, text: str, size: float = 10, bold: bool = False) -> None:
        font = FONT_BOLD if bold else FONT
        self.ltr(x_right - self._w(text, font, size), y, text, size, bold)

    # -- right-to-left text -------------------------------------------------
    def rtl(self, x_right: float, y: float, text: str, size: float = 10, bold: bool = False,
            mode: str = "logical") -> None:
        """Draw an RTL paragraph line whose right edge is x_right."""
        font = FONT_BOLD if bold else FONT
        self.c.setFont(font, size)
        words = text.split(" ")
        shaped = [arabic_reshaper.reshape(w) if is_rtl_word(w) else w for w in words]
        space = self._w(" ", font, size)
        if mode == "visual":
            line = get_display(arabic_reshaper.reshape(text))
            total = self._w(line, font, size)
            self.c.drawString(x_right - total, y, line)
        cx = x_right
        for w, sw in zip(words, shaped):
            if not w:
                cx -= space
                continue
            ww = self._w(sw, font, size)
            x0 = cx - ww
            if mode == "logical":
                if is_rtl_word(w):
                    gx = cx
                    for ch in sw:          # logical order, placed right to left
                        ch = MIRROR.get(ch, ch)  # bidi mirroring of paired brackets
                        cw = self._w(ch, font, size)
                        gx -= cw
                        self.c.drawString(gx, y, ch)
                else:
                    gx = x0
                    for ch in sw:          # numbers and Latin read left to right
                        self.c.drawString(gx, y, ch)
                        gx += self._w(ch, font, size)
            self.page.words.append(Word(w, (x0, y - size * 0.25, cx, y + size * 0.8)))
            cx = x0 - space
        self.page.lines.append(text)

    def rect(self, x: float, y: float, w: float, h: float) -> None:
        self.c.setLineWidth(0.5)
        self.c.rect(x, y, w, h)

    def hline(self, x0: float, x1: float, y: float) -> None:
        self.c.setLineWidth(0.5)
        self.c.line(x0, y, x1, y)

    def image(self, pil_image, x: float, y: float, w: float, h: float) -> None:
        from reportlab.lib.utils import ImageReader
        self.c.drawImage(ImageReader(pil_image), x, y, w, h)

    def save(self, strip_tounicode: bool = False) -> bytes:
        self.c.save()
        data = self.buf.getvalue()
        if strip_tounicode:
            data = strip_to_unicode(data)
        with open(self.path, "wb") as f:
            f.write(data)
        return data


def strip_to_unicode(pdf: bytes) -> bytes:
    """Blank every /ToUnicode reference with spaces of equal length (xref offsets stay valid).

    Without the map, extractors fall back to the subset's byte codes and return Latin-1
    mojibake, as with legacy Persian fonts. The rendering is unchanged."""
    import re
    out, n = re.subn(rb"/ToUnicode \d+ 0 R", lambda m: b" " * len(m.group(0)), pdf)
    if n == 0:
        raise RuntimeError("no /ToUnicode entry found")
    return out
