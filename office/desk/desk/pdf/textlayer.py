"""P1 text layer: words with boxes, and the gate that decides whether a page's text layer is trusted.

Coordinate systems (what ``PageRegion`` in the Desk app and every citation use):

* **Page points** (``PdfWord.box_pt``): PDF points (1/72 inch) on the page *as displayed*: the
  CropBox, after the page's /Rotate, origin at the top-left corner, x to the right, y downwards.
  ``PageInfo.width_pt`` and ``height_pt`` are the same page's size. A PNG rendered by
  ``render.render(doc, n, dpi)`` shows exactly this area, so a box in pixels is
  ``box_pt * dpi / 72``.
* **Normalised** (``Word.box``, the contract ``Box``): page points divided by the displayed width and
  height, so 0..1 with the origin at the top-left. Independent of DPI and zoom.
* ``user_to_display`` / ``display_to_user`` convert to and from PDF user space (origin bottom-left of
  the unrotated page, as in the content stream and in the T0 manifest).

Word extraction (PDFium text API, ``pypdfium2``): characters are taken with their *loose* boxes
(advance width by font ascent and descent, stable per line), PDFium's generated characters are
dropped, combining marks are attached to their base character, fake-bold duplicates are removed,
then characters are grouped into lines by vertical overlap, into segments at wide gaps (columns) and
into words at spaces or gaps. Order is rebuilt from the geometry, not from the content stream: each
line is put into logical order with a compact form of the Unicode bidirectional algorithm (strong
types, numbers as their own runs, neutrals resolved by neighbours, reversal by levels, mirroring of
paired brackets in right-to-left runs). That makes visual-order text layers, which legacy Persian and
Arabic generators emit, read back in logical order. PDFium already folds Arabic presentation forms to
base letters; any that reach us are folded with NFKC (and counted).

The gate (``gate``) checks the extracted characters and words and a low-resolution rendering, and
refuses the text layer for any blocking reason in ``GATE_REASONS``.
"""

from __future__ import annotations

import ctypes
import math
import re
import statistics
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from desk.interfaces import GateResult, Script, Word
from desk.normalize.keys import detect_script as _detect_script_text
from desk.normalize.numbers import to_ascii_digits
from desk.pdf.ingest import (
    PDFIUM_LOCK,
    TEXT_LAYER_GATED,
    PdfDoc,
    PdfLimits,
    _limit,
    open_pdfium,
    register,
    run_doc_op,
)
from desk.types import Box

__all__ = [
    "GATE_REASONS",
    "CharStats",
    "GateFinding",
    "GateReport",
    "PageText",
    "PdfWord",
    "detect_script",
    "display_to_user",
    "gate",
    "gate_report",
    "page_text",
    "page_words",
    "user_to_display",
]

# ===========================================================================
# Value types
# ===========================================================================

BoxPt = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class PdfWord:
    """A word in logical order with its box in displayed page points and normalised."""

    text: str
    box_pt: BoxPt  # (x0, y0, x1, y1), points, displayed page, origin top-left
    box: Box  # normalised 0..1, origin top-left
    direction: str  # "ltr" or "rtl"
    line: int  # index of the line on the page (reading order, top to bottom)
    flags: tuple[str, ...] = ()  # "invisible", "rotated", "unmapped", "off_page", "tiny"
    # The PDFium text objects the word's characters come from, each with the box (displayed points)
    # of the characters it contributes here. The handles are valid only while the page that produced
    # them is open (the visibility test); never serialised.
    # One entry per character (and per extra object of a character, such as a combining mark from
    # another object): the objects to switch off to test it and its box. Usually one object; a
    # fake-bold character lists its object then the copies' objects (they mask each other).
    object_boxes: tuple[tuple[tuple[int, ...], BoxPt], ...] = field(default=(), compare=False, repr=False)

    @property
    def objects(self) -> tuple[int, ...]:
        return tuple(sorted({k for objs, _ in self.object_boxes for k in objs}))

    def to_word(self) -> Word:
        return Word(text=self.text, box=self.box)


@dataclass(frozen=True, slots=True)
class CharStats:
    """Counts over the page's real (non-generated) characters, for the gate."""

    chars: int = 0  # every non-generated character, spaces included
    printable: int = 0  # not whitespace, not control
    letters: int = 0
    arabic_letters: int = 0
    latin_letters: int = 0
    latin1_letters: int = 0  # U+00C0..U+024F letters: the mark of legacy 8-bit Persian encodings
    digits: int = 0
    controls: int = 0  # C0/C1 control characters that PDFium did not generate
    private_use: int = 0
    replacement: int = 0  # U+FFFD or code point 0
    unicode_map_errors: int = 0  # PDFium: no usable ToUnicode entry for the glyph
    presentation_forms: int = 0  # Arabic presentation forms that reached us (folded with NFKC)
    invisible: int = 0  # text render mode 3 or 7 (OCR layers, hidden text)
    rotated: int = 0  # not horizontal on the displayed page
    off_page: int = 0
    tiny: int = 0  # box under 1.5 pt high
    duplicates: int = 0  # fake-bold overprints removed


@dataclass(frozen=True, slots=True)
class PageText:
    """``page_words`` result: the page's words in reading order and the character statistics."""

    page: int
    width_pt: float
    height_pt: float
    rotation: int
    words: tuple[PdfWord, ...]
    lines: tuple[str, ...]  # logical text of each line
    stats: CharStats
    # Words removed because they do not show on the rendered page (or could not be shown to): see
    # ``page_words``. 0 on the gate's own, unstripped extraction.
    hidden_stripped: int = 0

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


# ===========================================================================
# Coordinates
# ===========================================================================


def user_to_display(x: float, y: float, crop_box: Sequence[float], rotation: int) -> tuple[float, float]:
    """PDF user space (bottom-left origin, unrotated) to displayed page points (top-left origin)."""
    left, bottom, right, top = crop_box
    w0, h0 = right - left, top - bottom
    a, b = x - left, top - y  # unrotated, top-left origin
    r = rotation % 360
    if r == 0:
        return a, b
    if r == 90:
        return h0 - b, a
    if r == 180:
        return w0 - a, h0 - b
    if r == 270:
        return b, w0 - a
    raise ValueError(f"rotation {rotation} is not a multiple of 90")


def display_to_user(x: float, y: float, crop_box: Sequence[float], rotation: int) -> tuple[float, float]:
    """Inverse of ``user_to_display``."""
    left, bottom, right, top = crop_box
    w0, h0 = right - left, top - bottom
    r = rotation % 360
    if r == 0:
        a, b = x, y
    elif r == 90:
        a, b = y, h0 - x
    elif r == 180:
        a, b = w0 - x, h0 - y
    elif r == 270:
        a, b = w0 - y, x
    else:
        raise ValueError(f"rotation {rotation} is not a multiple of 90")
    return a + left, top - b


def _box_to_display(
    left: float, bottom: float, right: float, top: float, crop: Sequence[float], rot: int
) -> BoxPt:
    x0, y0 = user_to_display(left, top, crop, rot)
    x1, y1 = user_to_display(right, bottom, crop, rot)
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def normalise_box(box_pt: BoxPt, width: float, height: float) -> Box:
    """Displayed page points to the normalised contract ``Box`` (clamped to the page, never empty)."""

    def clamp(v: float) -> float:
        return min(1.0, max(0.0, v))

    x0, y0 = clamp(box_pt[0] / width), clamp(box_pt[1] / height)
    x1, y1 = clamp(box_pt[2] / width), clamp(box_pt[3] / height)
    eps = 1e-6
    if x1 <= x0:
        x0, x1 = (x0 - eps, x0) if x0 >= 1.0 else (x0, x0 + eps)
    if y1 <= y0:
        y0, y1 = (y0 - eps, y0) if y0 >= 1.0 else (y0, y0 + eps)
    return Box(x0=round(x0, 6), y0=round(y0, 6), x1=round(x1, 6), y1=round(y1, 6))


# ===========================================================================
# Character classes
# ===========================================================================

# Paired brackets: (opening, closing). Which glyph code a PDF stores for a bracket in right-to-left
# text depends on the producer and PDFium mirrors some of them itself, so the code is not evidence of
# orientation. In logical order a bracket that starts a word opens and one that ends a word closes.
_PAIRS = {
    "(": ("(", ")"),
    ")": ("(", ")"),
    "[": ("[", "]"),
    "]": ("[", "]"),
    "{": ("{", "}"),
    "}": ("{", "}"),
    "«": ("«", "»"),
    "»": ("«", "»"),
    "‹": ("‹", "›"),
    "›": ("‹", "›"),
}


def _orient_brackets(text: str) -> str:
    if len(text) < 2:
        return text
    first, last = text[0], text[-1]
    if first in _PAIRS:
        text = _PAIRS[first][0] + text[1:]
    if last in _PAIRS:
        text = text[:-1] + _PAIRS[last][1]
    return text


def _is_presentation_form(cp: int) -> bool:
    return 0xFB50 <= cp <= 0xFDFF or (0xFE70 <= cp <= 0xFEFF and cp != 0xFEFF)


def _is_private_use(cp: int) -> bool:
    return 0xE000 <= cp <= 0xF8FF or cp >= 0xF0000


def _is_arabic_letter(ch: str) -> bool:
    cp = ord(ch)
    return (0x0600 <= cp <= 0x06FF or 0x0750 <= cp <= 0x077F or 0x08A0 <= cp <= 0x08FF) and ch.isalpha()


def _bidi_class(ch: str) -> str:
    """R (strong right-to-left), L (strong left-to-right) or O (anything else): for directions."""
    c = unicodedata.bidirectional(ch)
    if c in ("R", "AL"):
        return "R"
    return "L" if c == "L" else "O"


# ===========================================================================
# Extraction
# ===========================================================================


@dataclass(slots=True)
class _Char:
    text: str  # base character plus attached combining marks
    box: BoxPt  # displayed points
    idx: int  # content order
    size: float  # loose box height
    flags: set[str] = field(default_factory=set)
    # Text objects contributing to it (a combining mark may come from another one), with the box of
    # what each contributes. The first is the base character's object.
    objs: dict[int, BoxPt] = field(default_factory=dict)
    # Objects of dropped fake-bold copies of this character: they add no character and mask the base
    # glyph, so they are switched off with it, for this character's box only.
    copies: set[int] = field(default_factory=set)

    @property
    def cx(self) -> float:
        return (self.box[0] + self.box[2]) / 2

    @property
    def cy(self) -> float:
        return (self.box[1] + self.box[3]) / 2


_SPACE = " "  # virtual separator inserted at word gaps
WORD_GAP_EM = 0.12  # gap (fraction of line height) that separates words without a space character
SEGMENT_GAP_EM = 1.5  # gap that separates segments (columns) of one line
LINE_OVERLAP = 0.55  # vertical overlap ratio for two characters to share a line
ANGLE_TOLERANCE = math.radians(8)


def _extract(pdf: Any, n: int, limits: PdfLimits) -> PageText:
    page = pdf[n - 1]
    try:
        return _extract_page(page, n, limits)
    finally:
        page.close()


def _extract_page(page: Any, n: int, limits: PdfLimits) -> PageText:
    """Words of an open page; their ``objects`` stay valid while ``page`` is open."""
    import pypdfium2.raw as raw

    cl, cb, cr, ct = page.get_cropbox()
    crop = (min(cl, cr), min(cb, ct), max(cl, cr), max(cb, ct))
    rot = page.get_rotation() % 360
    w0, h0 = crop[2] - crop[0], crop[3] - crop[1]
    width, height = (h0, w0) if rot in (90, 270) else (w0, h0)
    tp = page.get_textpage()
    try:
        count = tp.count_chars()
        if count > limits.max_chars_per_page:
            raise _limit("max_chars_per_page", count, limits.max_chars_per_page, page=n)
        chars, rotated, stats = _read_chars(raw, tp, count, crop, rot, width, height)
    finally:
        tp.close()
    lines = _group_lines(chars)
    words: list[PdfWord] = []
    line_texts: list[str] = []
    for line in lines:
        text, line_words = _line_words(line, len(line_texts), width, height)
        if line_words:
            line_texts.append(text)
            words.extend(line_words)
    # Characters that are not horizontal on the displayed page: content order, split at spaces.
    if rotated:
        li = len(lines)
        for group in _split_runs(rotated):
            box = _union([c.box for c in group])
            txt = "".join(c.text for c in group)
            flags = {"rotated"} | set().union(*(c.flags for c in group))
            words.append(
                PdfWord(
                    txt,
                    _round_box(box),
                    normalise_box(box, width, height),
                    "ltr",
                    li,
                    tuple(sorted(flags)),
                    _merge_objs(group),
                )
            )
        line_texts.append(" ".join("".join(c.text for c in g) for g in _split_runs(rotated)))
    return PageText(
        page=n,
        width_pt=round(width, 4),
        height_pt=round(height, 4),
        rotation=rot,
        words=tuple(words),
        lines=tuple(line_texts),
        stats=stats,
    )


def _merge_objs(chars: Iterable[_Char]) -> tuple[tuple[tuple[int, ...], BoxPt], ...]:
    """Per-character visibility entries of a word (``PdfWord.object_boxes``)."""
    out: list[tuple[tuple[int, ...], BoxPt]] = []
    for c in chars:
        base = next(iter(c.objs), None)
        for k, b in c.objs.items():
            if k == base and c.copies:
                out.append(((k, *sorted(c.copies - {k})), b))
            else:
                out.append(((k,), b))
    return tuple(out)


def _read_chars(
    raw: Any, tp: Any, count: int, crop: BoxPt, rot: int, width: float, height: float
) -> tuple[list[_Char], list[_Char], CharStats]:
    s = {k: 0 for k in asdict(CharStats())}
    rect = raw.FS_RECTF()
    render_modes: dict[int, int] = {}
    chars: list[_Char] = []
    rotated: list[_Char] = []
    rot_rad = math.radians(rot)
    prev: _Char | None = None
    for i in range(count):
        if raw.FPDFText_IsGenerated(tp, i) == 1:
            prev = None
            continue
        cp = raw.FPDFText_GetUnicode(tp, i)
        s["chars"] += 1
        unmapped = raw.FPDFText_HasUnicodeMapError(tp, i) == 1
        if unmapped:
            s["unicode_map_errors"] += 1
        if cp == 0 or cp == 0xFFFD:
            s["replacement"] += 1
        ch = chr(cp) if 0 <= cp <= 0x10FFFF and not 0xD800 <= cp <= 0xDFFF else "�"
        if _is_presentation_form(cp):
            s["presentation_forms"] += 1
            ch = unicodedata.normalize("NFKC", ch) or ch
        cat = unicodedata.category(ch[0])
        is_space = cat == "Zs"
        if cat == "Cc":
            s["controls"] += 1
        elif not is_space and cat != "Cf":
            s["printable"] += 1
        if _is_private_use(cp):
            s["private_use"] += 1
        for c in ch:
            if c.isalpha():
                s["letters"] += 1
                if _is_arabic_letter(c):
                    s["arabic_letters"] += 1
                elif "a" <= c.lower() <= "z":
                    s["latin_letters"] += 1
                elif 0x00C0 <= ord(c) <= 0x024F:
                    s["latin1_letters"] += 1
                    s["latin_letters"] += 1
            elif c.isdigit():
                s["digits"] += 1
        raw.FPDFText_GetLooseCharBox(tp, i, rect)
        box = _box_to_display(rect.left, rect.bottom, rect.right, rect.top, crop, rot)
        flags: set[str] = set()
        obj = raw.FPDFText_GetTextObject(tp, i)
        key = ctypes.cast(obj, ctypes.c_void_p).value or 0
        mode = render_modes.get(key)
        if mode is None:
            mode = raw.FPDFTextObj_GetTextRenderMode(obj) if key else 0
            render_modes[key] = mode
        if mode in (3, 7):  # invisible, clip only
            flags.add("invisible")
            s["invisible"] += 1
        if unmapped:
            flags.add("unmapped")
        if box[2] < 0 or box[0] > width or box[3] < 0 or box[1] > height:
            flags.add("off_page")
            s["off_page"] += 1
        size = box[3] - box[1]
        if not is_space and size < 1.5:
            flags.add("tiny")
            s["tiny"] += 1
        angle = raw.FPDFText_GetCharAngle(tp, i)
        c = _Char(ch, box, i, size, flags, {key: box} if key else {})
        if angle >= 0 and not is_space:  # PDFium gives spaces angle 0 on rotated text
            disp = (angle + rot_rad) % (2 * math.pi)  # PDFium measures clockwise
            if min(disp, 2 * math.pi - disp) > ANGLE_TOLERANCE:
                s["rotated"] += 1
                c.flags.add("rotated")
                rotated.append(c)
                prev = None
                continue
        # Combining marks (harakat, ...) attach to their base character; the characters PDFium makes
        # from one ligature glyph (lam-alef) share its box and keep their order.
        if prev is not None and (
            (unicodedata.category(ch[0]) in ("Mn", "Me") and _overlap_x(prev.box, box))
            or (prev.idx == i - 1 and prev.box == box and not is_space)
        ):
            prev.text += ch
            prev.idx = i
            for k, b in c.objs.items():
                prev.objs[k] = _union([prev.objs[k], b]) if k in prev.objs else b
            continue
        # Fake bold: the same glyph drawn again a fraction of a point away. The copy adds no
        # character; its object is tested together with the kept one's (they mask each other).
        if prev is not None and prev.text == ch and not is_space and _near_duplicate(prev.box, box):
            s["duplicates"] += 1
            if key:
                prev.copies.add(key)
            continue
        chars.append(c)
        prev = c
    return chars, rotated, CharStats(**s)


def _overlap_x(a: BoxPt, b: BoxPt) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > -0.5


def _near_duplicate(a: BoxPt, b: BoxPt) -> bool:
    w = max(a[2] - a[0], 0.1)
    h = max(a[3] - a[1], 0.1)
    return abs(a[0] - b[0]) < 0.25 * w and abs(a[1] - b[1]) < 0.25 * h and abs(a[2] - b[2]) < 0.25 * w


def _group_lines(chars: list[_Char]) -> list[list[_Char]]:
    """Cluster characters into lines by vertical overlap; lines top to bottom, chars left to right."""
    lines: list[dict[str, Any]] = []
    for c in sorted(chars, key=lambda c: (round(c.cy, 1), c.cx)):
        y0, y1 = c.box[1], c.box[3]
        h = max(y1 - y0, 0.01)
        best, best_ov = None, 0.0
        for line in reversed(lines[-8:]):
            ly0, ly1 = line["y0"], line["y1"]
            ov = min(y1, ly1) - max(y0, ly0)
            ratio = ov / max(min(h, ly1 - ly0), 0.01)
            if ratio > best_ov:
                best, best_ov = line, ratio
        if best is not None and best_ov >= LINE_OVERLAP:
            best["chars"].append(c)
            k = len(best["chars"])
            best["y0"] += (y0 - best["y0"]) / k
            best["y1"] += (y1 - best["y1"]) / k
        else:
            lines.append({"y0": y0, "y1": y1, "chars": [c]})
    lines.sort(key=lambda ln: (ln["y0"] + ln["y1"]) / 2)
    return [sorted(ln["chars"], key=lambda c: (c.cx, c.idx)) for ln in lines]


def _split_runs(chars: list[_Char]) -> list[list[_Char]]:
    groups: list[list[_Char]] = []
    cur: list[_Char] = []
    for c in sorted(chars, key=lambda c: c.idx):
        if unicodedata.category(c.text[0]) == "Zs":
            if cur:
                groups.append(cur)
            cur = []
        else:
            cur.append(c)
    if cur:
        groups.append(cur)
    return groups


def _line_words(line: list[_Char], li: int, width: float, height: float) -> tuple[str, list[PdfWord]]:
    """Put one line (characters left to right) into logical order and cut it into words."""
    em = statistics.median(c.size for c in line) or 1.0
    # Visual sequence with separators: real spaces, word gaps and segment gaps.
    segments: list[list[_Char | str]] = [[]]
    prev: _Char | None = None
    for c in line:
        if prev is not None:
            gap = c.box[0] - prev.box[2]
            if gap > SEGMENT_GAP_EM * em:
                segments.append([])
            elif gap > WORD_GAP_EM * em and not _is_sep(segments[-1][-1] if segments[-1] else _SPACE):
                segments[-1].append(_SPACE)
        if unicodedata.category(c.text[0]) == "Zs":
            if segments[-1] and not _is_sep(segments[-1][-1]):
                segments[-1].append(_SPACE)
        else:
            segments[-1].append(c)
        prev = c
    rtl = _is_rtl([c for c in line])
    # Each segment (column) is its own paragraph; one without strong letters takes the line's direction.
    ordered_segments = []
    for seg in segments:
        chars = [x for x in seg if not _is_sep(x)]
        if chars:
            seg_rtl = _is_rtl(chars)  # type: ignore[arg-type]
            if seg_rtl is None:
                seg_rtl = bool(rtl)
            ordered_segments.append(_logical(seg, seg_rtl))
    if rtl:
        ordered_segments.reverse()  # segments of a right-to-left line read right to left
    words: list[PdfWord] = []
    texts: list[str] = []
    for seg in ordered_segments:
        for group in seg:
            txt = _orient_brackets("".join(t for t, _ in group))
            box = _union([c.box for _, c in group])
            dirn = "rtl" if any(_bidi_class(ch) == "R" for ch in txt) else "ltr"
            flags: set[str] = set()
            for _, c in group:
                flags |= c.flags
            words.append(
                PdfWord(
                    txt,
                    _round_box(box),
                    normalise_box(box, width, height),
                    dirn,
                    li,
                    tuple(sorted(flags)),
                    _merge_objs(c for _, c in group),
                )
            )
            texts.append(txt)
    return " ".join(texts), words


def _is_rtl(chars: Sequence[_Char]) -> bool | None:
    """Direction of a run of characters by strong letters (None: no strong letter)."""
    strong_r = sum(1 for c in chars for ch in c.text if _bidi_class(ch) == "R")
    strong_l = sum(1 for c in chars for ch in c.text if _bidi_class(ch) == "L")
    if not strong_r and not strong_l:
        return None
    return strong_r >= strong_l


def _is_sep(x: _Char | str) -> bool:
    return isinstance(x, str)


def _logical(seg: list[_Char | str], rtl: bool) -> list[list[tuple[str, _Char]]]:
    """Visual-order units (characters and separators) of one segment to words in logical order.

    A compact Unicode bidirectional algorithm (UAX #9) for one paragraph without explicit embeddings,
    run on the visual sequence: rules W2 (a European number after Arabic letters is an Arabic
    number), W4 (one separator between two numbers of a kind joins them: ``1,234``, ``1404/02/15``;
    a hyphen joins only European numbers, which is why ``۱۴۰۴-۲۱۵`` after Persian letters shows as
    ``۲۱۵-۱۴۰۴``), W5 (percent and currency signs join a European number), W7 (a European number
    after left-to-right letters is left-to-right), N1/N2 (neutrals take the direction of their
    neighbours when both agree, numbers counting as right-to-left, else the paragraph's), I1/I2
    (levels) and L2 (reverse every run at or above each level, highest first). "Before" in W2 and W7
    means logically before: to the right in a right-to-left paragraph. L2 is its own inverse, so
    applied to the visual order it yields the logical order. Bracket orientation is fixed per word
    afterwards (``_orient_brackets``)."""
    units: list[tuple[str, _Char | None]] = []
    for x in seg:
        if isinstance(x, str):
            units.append((x, None))
        else:
            units.append((x.text, x))  # a base with its combining marks or a ligature stays one unit
    n = len(units)
    cls = [unicodedata.bidirectional(t[0]) if c is not None else "WS" for t, c in units]
    sos = "R" if rtl else "L"

    def strong_before(i: int) -> str:
        step = 1 if rtl else -1
        j = i + step
        while 0 <= j < n:
            if cls[j] in ("L", "R", "AL"):
                return cls[j]
            j += step
        return sos

    for i in range(n):  # W2
        if cls[i] == "EN" and strong_before(i) == "AL":
            cls[i] = "AN"
    cls = ["R" if c == "AL" else c for c in cls]  # W3
    for i in range(1, n - 1):  # W4
        if cls[i - 1] == cls[i + 1] == "EN" and cls[i] in ("ES", "CS"):
            cls[i] = "EN"
        elif cls[i - 1] == cls[i + 1] == "AN" and cls[i] == "CS":
            cls[i] = "AN"
    for i in range(n):  # W5: percent and currency signs on either side of a European number
        if cls[i] == "ET":
            j = i
            while j < n and cls[j] == "ET":
                j += 1
            k = i
            while k >= 0 and cls[k] == "ET":
                k -= 1
            if (j < n and cls[j] == "EN") or (k >= 0 and cls[k] == "EN"):
                for m in range(k + 1, j):
                    cls[m] = "EN"
    for i in range(n):  # W6, W7
        if cls[i] in ("ES", "ET", "CS"):
            cls[i] = "ON"
        elif cls[i] == "EN" and strong_before(i) == "L":
            cls[i] = "L"
    kinds = []
    for c in cls:
        kinds.append("L" if c == "L" else "R" if c == "R" else "N" if c in ("EN", "AN") else "O")
    # N1/N2: neutrals between two of the same direction (numbers count as R) take it.
    i = 0
    while i < n:
        if kinds[i] != "O":
            i += 1
            continue
        j = i
        while j < n and kinds[j] == "O":
            j += 1
        before = kinds[i - 1] if i > 0 else sos
        after = kinds[j] if j < n else sos
        b = "R" if before in ("R", "N") else "L"
        a = "R" if after in ("R", "N") else "L"
        res = b if a == b else sos
        for k in range(i, j):
            kinds[k] = res
        i = j
    levels = []
    for k in kinds:  # I1, I2
        if rtl:
            levels.append(1 if k == "R" else 2)
        else:
            levels.append(1 if k == "R" else (2 if k == "N" else 0))
    order = list(range(n))
    top = max(levels, default=0)
    for k in range(top, 0, -1):
        i = 0
        while i < n:
            if levels[order[i]] >= k:
                j = i
                while j < n and levels[order[j]] >= k:
                    j += 1
                order[i:j] = order[i:j][::-1]
                i = j
            else:
                i += 1
    words: list[list[tuple[str, _Char]]] = []
    cur: list[tuple[str, _Char]] = []
    for idx in order:
        t, c = units[idx]
        if c is None:
            if cur:
                words.append(cur)
            cur = []
            continue
        cur.append((t, c))
    if cur:
        words.append(cur)
    return words


def _union(boxes: Iterable[BoxPt]) -> BoxPt:
    bs = list(boxes)
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


def _round_box(b: BoxPt) -> BoxPt:
    return (round(b[0], 3), round(b[1], 3), round(b[2], 3), round(b[3], 3))


def _page_text_json(pt: PageText) -> dict[str, Any]:
    return {
        "page": pt.page,
        "width_pt": pt.width_pt,
        "height_pt": pt.height_pt,
        "rotation": pt.rotation,
        "lines": list(pt.lines),
        "stats": asdict(pt.stats),
        "words": [[w.text, list(w.box_pt), w.direction, w.line, list(w.flags)] for w in pt.words],
        "hidden_stripped": pt.hidden_stripped,
    }


def _page_text_from_json(d: dict[str, Any]) -> PageText:
    w, h = d["width_pt"], d["height_pt"]
    words = tuple(
        PdfWord(t, tuple(b), normalise_box(tuple(b), w, h), dr, ln, tuple(fl))  # type: ignore[arg-type]
        for t, b, dr, ln, fl in d["words"]
    )
    return PageText(
        page=d["page"],
        width_pt=w,
        height_pt=h,
        rotation=d["rotation"],
        words=words,
        lines=tuple(d["lines"]),
        stats=CharStats(**d["stats"]),
        hidden_stripped=int(d.get("hidden_stripped", 0)),
    )


def _strip(pt: PageText, drop: set[int]) -> PageText:
    """``pt`` without the words at indices ``drop``; line texts are rebuilt from the kept words."""
    if not drop:
        return pt
    kept = tuple(w for i, w in enumerate(pt.words) if i not in drop)
    lines: dict[int, list[str]] = {}
    for w in kept:
        lines.setdefault(w.line, []).append(w.text)
    return replace(
        pt,
        words=kept,
        lines=tuple(" ".join(lines[k]) for k in sorted(lines)),
        hidden_stripped=len(drop),
    )


@register("page_text")
def _op_page_text(
    data: bytes, password: str | None, limits: PdfLimits, args: dict[str, Any]
) -> tuple[Any, bytes]:
    n = int(args["page"])
    with PDFIUM_LOCK:
        pdf = open_pdfium(data, password)
        try:
            page = pdf[n - 1]
            try:
                pt = _extract_page(page, n, limits)
                vis = _visibility(page, pt, limits)
            finally:
                page.close()
        finally:
            pdf.close()
    return _page_text_json(_strip(pt, vis.hidden | vis.unverified)), b""


def page_words(doc: PdfDoc, n: int) -> PageText:
    """Words of page ``n`` (1-based) with boxes in page points and normalised, plus statistics.

    Words that do not show on the rendered page (the gate's ``hidden_text``) or whose visibility
    could not be established (``visibility_unverified``) are removed, so text a reader cannot see
    never reaches a model even when a caller skips the gate; ``PageText.hidden_stripped`` counts
    them. Rendering is bounded like the gate's (``max_render_pixels``)."""
    doc.page(n)  # IndexError outside 1..page_count
    result, _ = run_doc_op(doc, "page_text", {"page": n})
    return _page_text_from_json(result)


def page_text(doc: PdfDoc, n: int) -> list[Word]:
    """PLAN interface: the words of page ``n`` (1-based) in reading order with normalised boxes."""
    return [w.to_word() for w in page_words(doc, n).words]


def detect_script(page: PageText | PdfDoc, n: int | None = None) -> Script:
    """Dominant script of a page's text layer (``desk.normalize.keys.detect_script`` on its words).

    Pass a ``PageText`` or a document and page number. An untrusted text layer gives an unreliable
    answer: check ``gate`` first, or use a reader's text."""
    if isinstance(page, PdfDoc):
        if n is None:
            raise TypeError("detect_script(doc, n) needs the page number")
        page = page_words(page, n)
    return _detect_script_text(" ".join(w.text for w in page.words))


# ===========================================================================
# The gate
# ===========================================================================

# code -> (blocking, description). Blocking reasons make trust false.
GATE_REASONS: dict[str, tuple[bool, str]] = {
    "no_text_layer": (True, "the page has no text characters (image-only or vector-outlined text)"),
    "unmapped_glyphs": (True, "glyphs without a usable Unicode mapping (missing or broken ToUnicode)"),
    "control_characters": (True, "control characters in the text: glyph codes leaking through"),
    "private_use_characters": (True, "Unicode private-use code points: font-specific glyph codes"),
    "legacy_encoding_mojibake": (
        True,
        "Latin-1 letters where Persian or Arabic is drawn (8-bit legacy fonts)",
    ),
    "reversed_rtl_order": (
        True,
        "Persian or Arabic words read reversed (visual order that geometry cannot fix)",
    ),
    "digits_reversed": (True, "numbers whose digit order is reversed (dates, grouped amounts)"),
    "missing_spaces": (True, "words run together: no spaces or gaps between them"),
    "invisible_text": (True, "most text is drawn invisible (an OCR layer of unknown quality)"),
    "hidden_text": (
        True,
        "words that add no pixels to the rendered page (white, transparent, clipped, covered, off-page or"
        " tiny text, or one hidden object inside a word) or invisible text without a scan of text under it",
    ),
    "visibility_unverified": (
        True,
        "words whose visibility could not be established within the rendering budget (fail closed)",
    ),
    "low_text_coverage": (True, "much of the visible ink is not covered by the text layer (text in images)"),
    "presentation_forms_folded": (
        False,
        "Arabic presentation forms in the text layer were folded to letters",
    ),
    "zwnj_missing_suspected": (False, "Persian affixes stand as separate words: zero-width non-joiners lost"),
    "rotated_text": (False, "some text is not horizontal; it is kept in content order"),
}


@dataclass(frozen=True, slots=True)
class GateFinding:
    code: str
    blocking: bool
    detail: str
    value: float | None = None


@dataclass(frozen=True, slots=True)
class GateReport:
    """Full gate result: verdict, every finding (blocking and informational) and the metrics."""

    page: int
    trust: bool
    findings: tuple[GateFinding, ...]
    metrics: dict[str, float]
    script: Script

    def result(self) -> GateResult:
        """The frozen ``GateResult``: reasons are the blocking codes when not trusted, else the notes."""
        blocking = tuple(f.code for f in self.findings if f.blocking)
        if blocking:
            return GateResult(trust=False, reasons=blocking, basis=TEXT_LAYER_GATED)
        return GateResult(trust=True, reasons=tuple(f.code for f in self.findings), basis=TEXT_LAYER_GATED)


# Thresholds (fractions of the page's printable characters unless stated).
T_UNMAPPED = 0.02
T_CONTROL = 0.01
T_PRIVATE = 0.01
T_LATIN1 = 0.25  # of letters
T_INVISIBLE = 0.05
T_COVERAGE = 0.70  # text ink / (text ink + other glyph-like ink)
T_RESIDUAL_MIN = 0.0015  # other ink as a fraction of page pixels before coverage counts
T_LONG_ARABIC = 14  # letters in one token
T_LONG_LATIN = 25
T_LONG_SHARE = 0.30
GATE_DPI = 100
GATE_MIN_DPI = 36  # the gate lowers its DPI to fit max_render_pixels, not below this
T_CHANGED_DIFF = 16  # grey levels: a pixel changed by switching objects off (outside-bounds check)
T_VISIBLE_DIFF = 48  # grey levels a word must change somewhere in its box to count as shown
T_OCR_GLYPH_INK = 0.15  # image ink in glyph-sized shapes, share of an OCR word's box core
T_OCR_MAX_INK = 0.60  # more ink than this in the core is a fill, not a scan of text
OCR_GLYPH_MIN_HEIGHT = 0.25  # a glyph-sized shape is at least this share of the core's height
T_OCR_SURVIVE = 0.8  # share of the scan's glyph pixels still ink on the page as drawn
MAX_VISIBILITY_RENDERS = 400  # batch renderings per page for the per-object visibility test


def _finding(code: str, detail: str, value: float | None = None) -> GateFinding:
    return GateFinding(code, GATE_REASONS[code][0], detail, None if value is None else round(value, 4))


def assess_text(pt: PageText) -> tuple[list[GateFinding], dict[str, float]]:
    """Checks on the extracted characters and words alone (no rendering)."""
    s = pt.stats
    out: list[GateFinding] = []
    m: dict[str, float] = {}
    printable = max(s.printable, 1)
    m["printable_chars"] = s.printable
    m["words"] = len(pt.words)
    if s.printable == 0:
        out.append(_finding("no_text_layer", "no printable characters in the text layer", 0))
        return out, m
    frac = (s.unicode_map_errors + s.replacement) / printable
    m["unmapped_share"] = frac
    if frac > T_UNMAPPED:
        out.append(
            _finding("unmapped_glyphs", f"{s.unicode_map_errors + s.replacement} glyphs unmapped", frac)
        )
    frac = s.controls / max(s.chars, 1)
    m["control_share"] = frac
    if frac > T_CONTROL:
        out.append(_finding("control_characters", f"{s.controls} control characters", frac))
    frac = s.private_use / printable
    m["private_use_share"] = frac
    if frac > T_PRIVATE:
        out.append(_finding("private_use_characters", f"{s.private_use} private-use characters", frac))
    text = " ".join(w.text for w in pt.words)
    utf8_as_latin1 = len(re.findall(r"[ØÙÚÛ][\u0080-¿]", text))
    frac = s.latin1_letters / max(s.letters, 1)
    m["latin1_share"] = frac
    if (s.letters >= 20 and frac > T_LATIN1) or utf8_as_latin1 >= 3:
        out.append(
            _finding("legacy_encoding_mojibake", f"{s.latin1_letters} Latin-1 letters of {s.letters}", frac)
        )
    rev = _reversed_order_score([w.text for w in pt.words])
    m["rtl_forward_hits"], m["rtl_reversed_hits"] = rev
    if rev[1] >= 3 and rev[1] > 2 * rev[0]:
        out.append(
            _finding(
                "reversed_rtl_order",
                f"{rev[1]} words read as known words only when reversed ({rev[0]} forward)",
                rev[1],
            )
        )
    nums, bad = _reversed_digits([w.text for w in pt.words])
    m["number_tokens"], m["reversed_number_tokens"] = nums, bad
    if bad >= 2 or (bad >= 1 and nums <= 3):
        out.append(_finding("digits_reversed", f"{bad} of {nums} numbers read correctly only reversed", bad))
    share = _long_token_share([w.text for w in pt.words])
    m["long_token_share"] = share
    if share > T_LONG_SHARE:
        out.append(_finding("missing_spaces", "letters in implausibly long words", share))
    frac = s.invisible / printable
    m["invisible_share"] = frac
    if frac > T_INVISIBLE:
        out.append(_finding("invisible_text", f"{s.invisible} characters drawn invisible", frac))
    if s.presentation_forms:
        out.append(
            _finding(
                "presentation_forms_folded",
                f"{s.presentation_forms} presentation forms",
                s.presentation_forms,
            )
        )
    zw = _zwnj_suspects([w.text for w in pt.words])
    if zw >= 2:
        out.append(_finding("zwnj_missing_suspected", f"{zw} detached Persian affixes", zw))
    if s.rotated:
        out.append(_finding("rotated_text", f"{s.rotated} characters not horizontal", s.rotated))
    return out, m


# Frequent Persian and Arabic words (function words and invoice vocabulary), folded: Arabic yeh and
# kaf to Persian, alef forms to alef. A word counts as forward when it (or it without the Arabic
# article) is here, as reversed when its reversal is.
_COMMON_WORDS = (
    "و در به از که این را با است برای آن یک تا بر هم شده شد می ها های نیز اما یا هر کرد شود "
    "شرکت فروش خرید تاریخ شماره مبلغ جمع کل قیمت واحد تعداد شرح کالا ریال تومان مالیات ارزش افزوده "
    "فروشنده خریدار صورتحساب فاکتور نام نشانی تلفن کد اقتصادی ملی پرداخت حساب بانک مانده بدهکار "
    "بستانکار سند ردیف جمعا تخفیف عوارض خدمات قرارداد درصد روز ماه سال "
    "في من على إلى الى عن مع هذا هذه ذلك التي الذي كان لا ما او أو ثم قد كل بين بعد قبل "
    "شركة فاتورة ضريبية ضريبة القيمة المضافة المبلغ الإجمالي الاجمالي السعر الكمية الوحدة الوصف التاريخ "
    "رقم العميل المورد البائع المشتري درهم ريال دينار حساب بنك رصيد مدين دائن المجموع خصم"
)
_COMMON = set(_COMMON_WORDS.split())
_FOLD = str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک", "أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ۀ": "ه"})
_COMMON_FOLDED = {w.translate(_FOLD) for w in _COMMON}
_ARABIC_WORD = re.compile(r"^[ء-يٮ-ۓەۺ-ۿ‌]+$")


def _reversed_order_score(words: Sequence[str]) -> tuple[int, int]:
    fwd = rev = 0
    for raw_w in words:
        w = raw_w.strip(":.,;()[]«»!?؟،؛-")
        if len(w) < 2 or not _ARABIC_WORD.match(w):
            continue
        f = w.replace("‌", "").translate(_FOLD)
        r = f[::-1]

        def known(x: str) -> bool:
            return x in _COMMON_FOLDED or (x.startswith("ال") and len(x) > 3) or x[2:] in _COMMON_FOLDED

        # teh marbuta (and its Persian form) only ends a word; reversed text starts words with it.
        if w[0] in "ةۀ":
            rev += 1
            continue
        kf, kr = known(f), known(r)
        if kf and not kr:
            fwd += 1
        elif kr and not kf:
            rev += 1
    return fwd, rev


_NUM_TOKEN = re.compile(r"^[\d٠-٩۰-۹][\d٠-٩۰-۹,.٬٫/\-]*[\d٠-٩۰-۹]$")
_DATE_FWD = re.compile(r"^(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})$|^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})$")
_GROUPED = re.compile(r"^\d{1,3}(?:[,٬]\d{3})+(?:[.٫]\d+)?$")


def _plausible_date(t: str) -> bool:
    m = _DATE_FWD.match(t)
    if not m:
        return False
    if m.group(1):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        d, mo, y = int(m.group(4)), int(m.group(5)), int(m.group(6))
        if mo > 12 and d <= 12:
            d, mo = mo, d
    return 1300 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31


def _reversed_digits(words: Sequence[str]) -> tuple[int, int]:
    nums = bad = 0
    for raw_w in words:
        w = raw_w.strip(":()[]«»%٪")
        if not _NUM_TOKEN.match(w):
            continue
        nums += 1
        t = to_ascii_digits(w)
        r = t[::-1]
        if re.search(r"[/\-]", t) and re.fullmatch(r"[\d/\-.]+", t):
            if not _plausible_date(t) and _plausible_date(r):
                bad += 1
            continue
        if re.search(r"[,٬]", t) and not _GROUPED.match(t) and _GROUPED.match(r):
            bad += 1
    return nums, bad


def _long_token_share(words: Sequence[str]) -> float:
    total = long_ = 0
    for w in words:
        letters = [c for c in w if c.isalpha()]
        if not letters:
            continue
        arabic = sum(1 for c in letters if _is_arabic_letter(c))
        n = len(letters)
        total += n
        limit = T_LONG_ARABIC if arabic * 2 >= n else T_LONG_LATIN
        if n >= limit:
            long_ += n
    if total < 40:
        return 0.0
    return long_ / total


def _zwnj_suspects(words: Sequence[str]) -> int:
    affixes = {"می", "نمی", "ها", "های", "هایی", "تر", "ترین"}
    return sum(1 for w in words if w in affixes)


# ---- rendering-based checks ------------------------------------------------


def _gate_dpi(pt: PageText, limits: PdfLimits) -> int:
    """``GATE_DPI``, lowered until a page rendering fits ``limits.max_render_pixels``.

    Raises ``PdfLimitExceeded`` when even ``GATE_MIN_DPI`` does not fit: the gate never allocates a
    bitmap above the limit (``render`` refuses the same way)."""
    from desk.pdf.render import pixel_size

    def px(d: int) -> int:
        w, h = pixel_size(pt.width_pt, pt.height_pt, d)
        return w * h

    dpi = GATE_DPI
    if px(dpi) > limits.max_render_pixels:
        dpi = max(int(GATE_DPI * math.sqrt(limits.max_render_pixels / px(GATE_DPI))), GATE_MIN_DPI - 1)
        while dpi >= GATE_MIN_DPI and px(dpi) > limits.max_render_pixels:
            dpi -= 1
    if dpi < GATE_MIN_DPI:
        need = px(GATE_MIN_DPI)
        raise _limit(
            "max_render_pixels",
            need,
            limits.max_render_pixels,
            f"the gate needs {need} px even at {GATE_MIN_DPI} dpi, over the pixel limit",
            page=pt.page,
        )
    return dpi


def _set_active(objects: Iterable[int], active: bool) -> None:
    import pypdfium2.raw as raw

    for key in objects:
        raw.FPDFPageObj_SetIsActive(ctypes.cast(key, raw.FPDF_PAGEOBJECT), active)


@dataclass(slots=True)
class _Visibility:
    """Per-word visibility on an open page (``_visibility``)."""

    dpi: int
    full: Any  # grayscale rendering of the page at ``dpi``
    rects: dict[int, tuple[int, int, int, int]]  # word index -> pixel box (c0, r0, c1, r1)
    hidden: set[int]
    unverified: set[int]
    unbacked: int  # invisible words without scan evidence (part of ``hidden``)
    renders: int


def _render_mode(key: int) -> int:
    import pypdfium2.raw as raw

    return int(raw.FPDFTextObj_GetTextRenderMode(ctypes.cast(key, raw.FPDF_PAGEOBJECT)))


def _solo(key: int) -> bool:
    """Is the text object one whose declared bounds are least reliable, to be tested alone: stroked
    text (render modes 1, 2, 5, 6) or a font with no font program, as Type3 fonts (glyphs drawn by
    content streams, any size) report."""
    import pypdfium2.raw as raw

    if _render_mode(key) in (1, 2, 5, 6):
        return True
    font = raw.FPDFTextObj_GetFont(ctypes.cast(key, raw.FPDF_PAGEOBJECT))
    if not font:
        return True
    size = ctypes.c_size_t(0)
    return not raw.FPDFFont_GetFontData(font, None, 0, ctypes.byref(size)) or size.value == 0


def _px_rect(box: BoxPt, sx: float, sy: float, w: int, h: int) -> tuple[int, int, int, int] | None:
    c0, r0 = max(math.floor(box[0] * sx), 0), max(math.floor(box[1] * sy), 0)
    c1, r1 = min(math.ceil(box[2] * sx), w), min(math.ceil(box[3] * sy), h)
    return (c0, r0, c1, r1) if c1 > c0 and r1 > r0 else None


def _visibility(page: Any, pt: PageText, limits: PdfLimits) -> _Visibility:
    """Which of ``pt``'s words show on the rendered ``page`` (the one that produced ``pt``, still open).

    *Visible-mode words.* Every character must show: switching off the text object that draws it
    must change some pixel by ``T_VISIBLE_DIFF`` grey levels inside that character's own box and
    outside every sibling character's box drawn by the same objects (a neighbour kerned under it
    cannot vouch for it; a character left no pixel of its own fails closed). A word is shown only if
    all its characters pass. A fake-bold character's dropped copies mask its glyph, so for that
    character's box only the copies are switched off with it.

    Units (objects switched off together) are tested in batches, two window renderings per batch
    (everything on, the batch off). A unit joins a batch only if everything its objects draw stays
    clear of the members' padded character boxes and theirs of its own; Type3 and stroked text is
    tested alone. If a batch changes a pixel outside what its members were declared to draw, its
    units are retested one at a time. Below ``GATE_DPI`` a unit with a doubtful character is tested
    again alone at ``GATE_DPI``. Past ``MAX_VISIBILITY_RENDERS`` the remaining words are
    *unverified* (fail closed: the gate refuses the page and ``page_words`` drops them).

    *Invisible words* (render mode 3 or 7) count as an OCR layer only over scan evidence
    (``_ocr_evidence``); otherwise they are hidden. Off-page and tiny words are hidden outright.
    ``page`` is left as it was (every object active)."""
    import numpy as np

    from desk.pdf.render import render_gray, render_gray_region

    dpi = _gate_dpi(pt, limits)
    full = render_gray(page, dpi, limits)
    h, w = full.shape
    sx, sy = w / pt.width_pt, h / pt.height_pt
    hidden: set[int] = set()
    unverified: set[int] = set()
    rects: dict[int, tuple[int, int, int, int]] = {}
    invisible: list[int] = []

    # unit (objects switched off together) -> [(word, character footprint, character box)]
    footprints: dict[tuple[int, ...], list[tuple[int, tuple[int, int, int, int], BoxPt]]] = {}
    word_units: dict[int, set[tuple[int, ...]]] = {}
    for i, word in enumerate(pt.words):
        if not any(ch.isalnum() for ch in word.text):
            continue
        r = _px_rect(word.box_pt, sx, sy, w, h)
        if r is not None:
            rects[i] = r
        if r is None or "off_page" in word.flags or "tiny" in word.flags:
            hidden.add(i)
            continue
        if "invisible" in word.flags:
            invisible.append(i)
            continue
        if not word.object_boxes:  # pragma: no cover - PDFium names an object for every character
            unverified.add(i)
            continue
        word_units[i] = set()
        for objs, b in word.object_boxes:
            fp = _px_rect(b, sx, sy, w, h)
            if fp is None:
                hidden.add(i)  # a character outside the page
                continue
            word_units[i].add(objs)
            footprints.setdefault(objs, []).append((i, fp, b))

    # What each unit draws: the full bounds of its objects plus every character box they carry
    # (punctuation, symbol-only words, copies), padded. Bounds PDFium cannot give: unplaced.
    cl, cb, cr, ct = page.get_cropbox()
    crop = (min(cl, cr), min(cb, ct), max(cl, cr), max(cb, ct))
    rot = page.get_rotation() % 360
    bounds = _text_object_bounds(page) if footprints else {}
    obj_chars: dict[int, list[BoxPt]] = {}
    for word in pt.words:
        for objs, b in word.object_boxes:
            for k in objs:
                obj_chars.setdefault(k, []).append(b)
    rpad = max(2, math.ceil(2 * sx))
    unplaced: set[tuple[int, ...]] = set()
    reach: dict[tuple[int, ...], list[tuple[int, int, int, int]]] = {}
    for u in footprints:
        if any(k not in bounds for k in u):
            unplaced.add(u)
            continue
        boxes = [_box_to_display(*bounds[k], crop, rot) for k in u]
        boxes += [b for k in u for b in obj_chars.get(k, ())]
        rs = [_px_rect(b, sx, sy, w, h) for b in boxes]
        reach[u] = [(r[0] - rpad, r[1] - rpad, r[2] + rpad, r[3] + rpad) for r in rs if r is not None]

    # Greedy packing of units into batches: a unit joins a batch only if what it draws stays clear
    # of every member's padded footprints and what the members draw stays clear of its own. Units
    # whose declared bounds are least to be trusted (Type3 glyphs, stroked text) are tested alone.
    cell = max(int(24 * dpi / 72), 8)
    Grid = dict[tuple[int, int], list[tuple[int, int, int, int]]]
    batches: list[tuple[list[tuple[int, ...]], Grid, Grid, bool]] = []

    def padded(fp: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        p = max(2, math.ceil(0.25 * (fp[3] - fp[1])))
        return (fp[0] - p, fp[1] - p, fp[2] + p, fp[3] + p)

    def cells(p: tuple[int, int, int, int]) -> Iterable[tuple[int, int]]:
        for cx in range(p[0] // cell, (p[2] - 1) // cell + 1):
            for cy in range(p[1] // cell, (p[3] - 1) // cell + 1):
                yield cx, cy

    def clash(grid: Grid, ps: list) -> bool:
        for p in ps:
            for c in cells(p):
                for q in grid.get(c, ()):
                    if p[0] < q[2] and q[0] < p[2] and p[1] < q[3] and q[1] < p[3]:
                        return True
        return False

    def add(grid: Grid, ps: list) -> None:
        for p in ps:
            for c in cells(p):
                grid.setdefault(c, []).append(p)

    for u, fps in footprints.items():
        if u in unplaced:
            continue
        ps, rs = [padded(fp) for _, fp, _ in fps], reach[u]
        solo = any(_solo(k) for k in u)
        target = None
        if not solo:
            target = next(
                (bt for bt in batches if not bt[3] and not clash(bt[1], rs) and not clash(bt[2], ps)),
                None,
            )
        if target is None:
            if len(batches) >= MAX_VISIBILITY_RENDERS:
                unplaced.add(u)
                continue
            target = ([], {}, {}, solo)
            batches.append(target)
        target[0].append(u)
        add(target[1], ps)
        add(target[2], rs)

    renders = len(batches)
    # (unit, character index in footprints[unit]) -> "failed" (no change where only it draws) or
    # "no_area" (its siblings in the same objects leave it no pixel of its own)
    bad: dict[tuple[tuple[int, ...], int], str] = {}

    def judge(
        u: tuple[int, ...],
        fps: list[tuple[int, int, int, int]],
        diff: Any,
        win: tuple[int, int, int, int],
        scale: float,
    ) -> None:
        """Record the verdict for each character of ``u`` (pixel boxes ``fps`` at ``scale``) from
        ``diff``, the change over window ``win`` when ``u`` (with any batch mates) is off. A pixel
        counts for a character only inside its box (plus 1 px of slack: at low DPI grid fitting may
        draw a thin glyph just outside) and outside every sibling character's box: a neighbour of
        the same objects, kerned under it, cannot supply its pixels."""
        c0, r0, c1, r1 = win
        sibs = [b for k in u for b in obj_chars.get(k, ())]
        for j, ((_, _, own), (a, b, c, d)) in enumerate(zip(footprints[u], fps, strict=True)):
            ya, yb = max(b - 1, r0), min(d + 1, r1)
            xa, xb = max(a - 1, c0), min(c + 1, c1)
            mine = np.ones((max(yb - ya, 0), max(xb - xa, 0)), dtype=bool)
            for sb in sibs:
                if sb == own:
                    continue
                q = (
                    math.ceil(sb[0] * scale) - xa,
                    math.ceil(sb[1] * scale) - ya,
                    math.floor(sb[2] * scale) - xa,
                    math.floor(sb[3] * scale) - ya,
                )
                mine[max(q[1], 0) : max(q[3], 0), max(q[0], 0) : max(q[2], 0)] = False
            bad.pop((u, j), None)
            if not mine.any():
                bad[(u, j)] = "no_area"
            elif int(diff[ya - r0 : yb - r0, xa - c0 : xb - c0][mine].max()) < T_VISIBLE_DIFF:
                bad[(u, j)] = "failed"

    def window_diff(objs: set[int], win: tuple[int, int, int, int], at_dpi: int) -> Any:
        # The baseline is the same window with everything on: a window rendering can place a glyph
        # a pixel away from the full page's, so a comparison with ``full`` would show changes that no
        # switched-off object made.
        base = render_gray_region(page, at_dpi, *win)
        _set_active(objs, False)
        try:
            patch = render_gray_region(page, at_dpi, *win)
        finally:
            _set_active(objs, True)
        return np.abs(patch.astype(np.int16) - base.astype(np.int16))

    def test(units_in: list[tuple[int, ...]]) -> bool:
        """Test ``units_in`` switched off together; False (nothing recorded) if a pixel changed
        outside everything the units were declared to draw."""
        fps = [fp for u in units_in for _, fp, _ in footprints[u]]
        win = (
            max(min(f[0] for f in fps) - 1, 0),
            max(min(f[1] for f in fps) - 1, 0),
            min(max(f[2] for f in fps) + 1, w),
            min(max(f[3] for f in fps) + 1, h),
        )
        c0, r0 = win[0], win[1]
        diff = window_diff({k for u in units_in for k in u}, win, dpi)
        if len(units_in) > 1:
            inside = np.zeros(diff.shape, dtype=bool)
            for u in units_in:
                for ra, rb, rc, rd in reach[u]:
                    inside[max(rb - r0, 0) : max(rd - r0, 0), max(ra - c0, 0) : max(rc - c0, 0)] = True
            if bool((diff[~inside] >= T_CHANGED_DIFF).any()):
                return False
        for u in units_in:
            judge(u, [fp for _, fp, _ in footprints[u]], diff, win, sx)
        return True

    for units_in, _, _, _ in batches:
        if test(units_in):
            continue
        for u in units_in:  # a member drew outside its declared bounds: each alone, if budget
            if renders >= MAX_VISIBILITY_RENDERS:
                unplaced.add(u)
                continue
            renders += 1
            test([u])

    # Below GATE_DPI a thin glyph may be drawn a pixel into its neighbour: doubtful characters get
    # their unit tested once more alone at GATE_DPI, in a window small enough for the pixel limit.
    if dpi < GATE_DPI:
        s2 = GATE_DPI / 72
        w2, h2 = math.ceil(pt.width_pt * s2), math.ceil(pt.height_pt * s2)
        for u in sorted({u for u, _ in bad}, key=lambda x: x):
            fps2 = [_px_rect(own, s2, s2, w2, h2) for _, _, own in footprints[u]]
            if any(f is None for f in fps2) or renders >= MAX_VISIBILITY_RENDERS:
                continue
            fps2c = [f for f in fps2 if f is not None]
            win = (
                max(min(f[0] for f in fps2c) - 1, 0),
                max(min(f[1] for f in fps2c) - 1, 0),
                min(max(f[2] for f in fps2c) + 1, w2),
                min(max(f[3] for f in fps2c) + 1, h2),
            )
            if (win[2] - win[0]) * (win[3] - win[1]) > limits.max_render_pixels:
                continue
            renders += 1
            judge(u, fps2c, window_diff(set(u), win, GATE_DPI), win, s2)

    failed = {footprints[u][j][0] for (u, j), why in bad.items() if why == "failed"}
    no_area = {footprints[u][j][0] for (u, j), why in bad.items() if why == "no_area"}
    for i, units_of in word_units.items():
        if i in hidden:
            continue
        if i in failed:
            hidden.add(i)
        elif units_of & unplaced or i in no_area:
            unverified.add(i)

    unbacked = 0
    if invisible:
        ocr_objects = {k for i in invisible for k in pt.words[i].objects if _render_mode(k) in (3, 7)}
        backed = _ocr_evidence(
            page, dpi, full, [(rects[i], pt.words[i].text) for i in invisible], ocr_objects
        )
        for i, ok in zip(invisible, backed, strict=True):
            if not ok:
                hidden.add(i)
                unbacked += 1
    return _Visibility(dpi, full, rects, hidden, unverified - hidden, unbacked, renders)


def _page_objects(page: Any) -> list[tuple[Any, int]]:
    """Every page object with its type, inside form XObjects too (forms themselves included)."""
    import pypdfium2.raw as raw

    out: list[tuple[Any, int]] = []

    def walk(count: int, get: Any) -> None:
        for j in range(count):
            obj = get(j)
            kind = raw.FPDFPageObj_GetType(obj)
            out.append((obj, kind))
            if kind == raw.FPDF_PAGEOBJ_FORM:
                walk(raw.FPDFFormObj_CountObjects(obj), lambda k, f=obj: raw.FPDFFormObj_GetObject(f, k))

    walk(raw.FPDFPage_CountObjects(page), lambda k: raw.FPDFPage_GetObject(page, k))
    return out


def _text_object_bounds(page: Any) -> dict[int, BoxPt]:
    """Bounds of every text object in page user space, inside form XObjects too (whose children
    PDFium reports in form space: the form matrices are applied). Objects whose bounds PDFium
    cannot give are absent."""
    import pypdfium2.raw as raw

    out: dict[int, BoxPt] = {}
    x0, y0, x1, y1 = ctypes.c_float(), ctypes.c_float(), ctypes.c_float(), ctypes.c_float()

    def walk(count: int, get: Any, mats: list[tuple[float, ...]]) -> None:
        for j in range(count):
            obj = get(j)
            kind = raw.FPDFPageObj_GetType(obj)
            if kind == raw.FPDF_PAGEOBJ_TEXT:
                if not raw.FPDFPageObj_GetBounds(obj, x0, y0, x1, y1):
                    continue
                pts = [(x0.value, y0.value), (x1.value, y0.value), (x0.value, y1.value), (x1.value, y1.value)]
                for ma, mb, mc, md, me, mf in mats:  # innermost form first
                    pts = [(ma * x + mc * y + me, mb * x + md * y + mf) for x, y in pts]
                xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                key = ctypes.cast(obj, ctypes.c_void_p).value or 0
                out[key] = (min(xs), min(ys), max(xs), max(ys))
            elif kind == raw.FPDF_PAGEOBJ_FORM:
                m = raw.FS_MATRIX()
                if not raw.FPDFPageObj_GetMatrix(obj, ctypes.byref(m)):
                    continue  # its text then has no bounds: those units fail closed
                walk(
                    raw.FPDFFormObj_CountObjects(obj),
                    lambda k, f=obj: raw.FPDFFormObj_GetObject(f, k),
                    [(m.a, m.b, m.c, m.d, m.e, m.f), *mats],
                )

    walk(raw.FPDFPage_CountObjects(page), lambda k: raw.FPDFPage_GetObject(page, k), [])
    return out


def _ocr_evidence(
    page: Any,
    dpi: int,
    full: Any,
    words: list[tuple[tuple[int, int, int, int], str]],
    ocr_objects: set[int],
) -> list[bool]:
    """For invisible words (pixel box, text): is there a scan of them underneath?

    Only image objects count (vector paths, shadings and text are switched off), rendered onto a
    transparent bitmap so the image's own coverage is known. A word is backed when:

    * images cover every pixel of its box (no half-covered words);
    * inside the box core (the box less 10% of its height on each side), ink (luminance under 160)
      in glyph-sized connected shapes (8-connected, at least ``OCR_GLYPH_MIN_HEIGHT`` of the core's
      height and 3 pixels) is at least ``T_OCR_GLYPH_INK`` of the core, and all ink at most
      ``T_OCR_MAX_INK`` (not a flat fill);
    * those shapes span at least half the box's width, in at most 2 x characters + 2 column runs;
    * the scan is still what the reader sees: rendering the window with every object active except
      the invisible-mode text objects of the words under test (``ocr_objects``), and in ``full``
      (the page as rendered), at least ``T_OCR_SURVIVE`` of the glyph-shape pixels are still ink,
      and that rendering's core is not a fill either (at most ``T_OCR_MAX_INK`` ink).

    Dot screens, specks, flat or light fills, vector textures and scans covered by a later shape,
    image, form or visible text fail; a real scan of the words passes. The scan's content is not read, so this
    proves there is visible text-like ink under the words, not that it says what they say."""
    import numpy as np
    import pypdfium2.raw as raw

    from desk.pdf.render import render_bgra_region, render_gray_region

    c0 = min(r[0] for r, _ in words)
    r0 = min(r[1] for r, _ in words)
    c1 = max(r[2] for r, _ in words)
    r1 = max(r[3] for r, _ in words)
    # Every object is active here (``_visibility`` restores what it switches off).
    off = [
        obj
        for obj, kind in _page_objects(page)
        if kind not in (raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_FORM)
    ]
    for obj in off:
        raw.FPDFPageObj_SetIsActive(obj, False)
    try:
        bgra = render_bgra_region(page, dpi, c0, r0, c1, r1)
    finally:
        for obj in off:
            raw.FPDFPageObj_SetIsActive(obj, True)
    # The same window as the reader sees it, only the OCR words' own objects aside: every path,
    # shading, image, form and visible text drawn in order, so a scan covered by anything later no
    # longer shows.
    _set_active(ocr_objects, False)
    try:
        seen = render_gray_region(page, dpi, c0, r0, c1, r1)
    finally:
        _set_active(ocr_objects, True)
    seen_ink = (seen < 160) & (full[r0:r1, c0:c1] < 160)
    alpha = bgra[:, :, 3]
    lum = 0.114 * bgra[:, :, 0] + 0.587 * bgra[:, :, 1] + 0.299 * bgra[:, :, 2]
    ink_all = (alpha >= 128) & (lum < 160)
    out = []
    for (a, b, c, d), text in words:
        box_alpha = alpha[b - r0 : d - r0, a - c0 : c - c0]
        if box_alpha.size == 0 or int(box_alpha.min()) < 250:
            out.append(False)
            continue
        m = max(1, round(0.1 * (d - b)))
        core = ink_all[b - r0 + m : d - r0 - m, a - c0 : c - c0]
        if core.size == 0:
            out.append(False)
            continue
        share = float(core.mean())
        glyphs = _glyph_shapes(core, max(3, math.ceil(OCR_GLYPH_MIN_HEIGHT * core.shape[0])))
        glyph_share = float(glyphs.mean())
        cols = glyphs.any(axis=0)
        if not cols.any():
            out.append(False)
            continue
        xs = np.flatnonzero(cols)
        extent = (xs[-1] - xs[0] + 1) / core.shape[1]
        runs = int(cols[0]) + int(np.count_nonzero(cols[1:] & ~cols[:-1]))
        nchars = sum(1 for ch in text if not ch.isspace())
        seen_core = seen_ink[b - r0 + m : d - r0 - m, a - c0 : c - c0]
        glyph_px = int(glyphs.sum())
        survives = glyph_px > 0 and int((glyphs & seen_core).sum()) >= T_OCR_SURVIVE * glyph_px
        out.append(
            glyph_share >= T_OCR_GLYPH_INK
            and share <= T_OCR_MAX_INK
            and extent >= 0.5
            and runs <= 2 * nchars + 2
            and survives
            and float(seen_core.mean()) <= T_OCR_MAX_INK
        )
    return out


def _glyph_shapes(mask: Any, min_height: int) -> Any:
    """``mask`` restricted to 8-connected shapes at least ``min_height`` tall and 3 pixels big."""
    import numpy as np

    h, w = mask.shape
    keep = np.zeros_like(mask)
    seen = np.zeros_like(mask)
    ys, xs = np.nonzero(mask)
    for y0, x0 in zip(ys.tolist(), xs.tolist(), strict=True):
        if seen[y0, x0]:
            continue
        stack = [(y0, x0)]
        seen[y0, x0] = True
        pix = []
        while stack:
            y, x = stack.pop()
            pix.append((y, x))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    yy, xx = y + dy, x + dx
                    if 0 <= yy < h and 0 <= xx < w and mask[yy, xx] and not seen[yy, xx]:
                        seen[yy, xx] = True
                        stack.append((yy, xx))
        top = min(p[0] for p in pix)
        bottom = max(p[0] for p in pix)
        if bottom - top + 1 >= min_height and len(pix) >= 3:
            for p in pix:
                keep[p] = True
    return keep


def _ink_metrics(page: Any, pt: PageText, limits: PdfLimits) -> tuple[list[GateFinding], dict[str, float]]:
    """Hidden and unverified words (``_visibility``) and coverage of glyph-like ink, on the open
    ``page`` that produced ``pt``. ``page`` is modified (its text objects are removed at the end);
    the caller only closes it."""
    import numpy as np

    from desk.pdf.render import remove_text_objects, render_gray

    vis = _visibility(page, pt, limits)
    full, dpi = vis.full, vis.dpi
    h, w = full.shape
    ink = full < 160
    words_mask = np.zeros_like(ink)
    for c0, r0, c1, r1 in vis.rects.values():
        words_mask[max(r0 - 1, 0) : r1 + 1, max(c0 - 1, 0) : c1 + 1] = True
    remove_text_objects(page)
    notext = render_gray(page, dpi, limits)
    other = notext < 160
    other &= ~_long_lines(other, max(int(0.4 * dpi), 8))  # table rules and borders are not text
    other &= ~words_mask  # backgrounds under words (highlights, cell fills) are not missing text
    text_ink = int((ink & words_mask).sum())
    other_ink = int(other.sum())
    m: dict[str, float] = {
        "text_ink_px": text_ink,
        "other_ink_px": other_ink,
        "hidden_words": len(vis.hidden),
        "unverified_words": len(vis.unverified),
        "invisible_unbacked_words": vis.unbacked,
        "gate_dpi": dpi,
        "visibility_renders": vis.renders,
    }
    out: list[GateFinding] = []
    if vis.hidden:
        sample = ", ".join(repr(pt.words[i].text) for i in sorted(vis.hidden)[:3])
        out.append(
            _finding(
                "hidden_text", f"{len(vis.hidden)} words do not show on the page ({sample})", len(vis.hidden)
            )
        )
    if vis.unverified:
        out.append(
            _finding(
                "visibility_unverified",
                f"{len(vis.unverified)} words could not be shown to be visible within the rendering budget",
                len(vis.unverified),
            )
        )
    page_px = h * w
    coverage = text_ink / (text_ink + other_ink) if (text_ink + other_ink) else 1.0
    m["text_coverage"] = round(coverage, 4)
    if other_ink >= T_RESIDUAL_MIN * page_px and coverage < T_COVERAGE:
        out.append(
            _finding("low_text_coverage", f"text layer covers {coverage:.0%} of glyph-like ink", coverage)
        )
    return out, m


def _long_lines(mask: Any, run: int) -> Any:
    """Pixels on horizontal or vertical ink runs at least ``run`` long (rules, borders, frames)."""
    import numpy as np

    def runs(m: Any) -> Any:
        h, w = m.shape
        if w < run:
            return np.zeros_like(m)
        c = np.zeros((h, w + 1), dtype=np.int32)
        np.cumsum(m, axis=1, dtype=np.int32, out=c[:, 1:])
        full = (c[:, run:] - c[:, :-run]) == run  # window starting at x is all ink
        out = np.zeros_like(m)
        # Mark every pixel covered by a full window (dilate the window starts by run).
        acc = np.zeros((h, w + 1), dtype=np.int32)
        acc[:, : w - run + 1] += full
        acc[:, run : w + 1] -= full
        out = np.cumsum(acc[:, :w], axis=1) > 0
        return out

    return runs(mask) | runs(mask.T).T


@register("gate")
def _op_gate(data: bytes, password: str | None, limits: PdfLimits, args: dict[str, Any]) -> tuple[Any, bytes]:
    n = int(args["page"])
    with PDFIUM_LOCK:
        pdf = open_pdfium(data, password)
        try:
            page = pdf[n - 1]  # one page handle: the words' object handles must stay valid
            try:
                pt = _extract_page(page, n, limits)
                findings, metrics = assess_text(pt)
                ink_findings, ink_metrics = _ink_metrics(page, pt, limits)
            finally:
                page.close()
            findings += ink_findings
            metrics.update(ink_metrics)
        finally:
            pdf.close()
    order = list(GATE_REASONS)
    findings.sort(key=lambda f: order.index(f.code))
    script = _detect_script_text(" ".join(w.text for w in pt.words))
    return {
        "page": n,
        "findings": [asdict(f) for f in findings],
        "metrics": metrics,
        "script": str(script),
    }, b""


def gate_report(doc: PdfDoc, n: int) -> GateReport:
    """Every gate finding and metric for page ``n`` (1-based)."""
    doc.page(n)  # IndexError outside 1..page_count
    result, _ = run_doc_op(doc, "gate", {"page": n})
    findings = tuple(GateFinding(**f) for f in result["findings"])
    return GateReport(
        page=n,
        trust=not any(f.blocking for f in findings),
        findings=findings,
        metrics=result["metrics"],
        script=Script(result["script"]),
    )


def gate(doc: PdfDoc, n: int) -> GateResult:
    """PLAN interface: may page ``n``'s text layer be trusted? ``reasons`` are ``GATE_REASONS`` codes."""
    return gate_report(doc, n).result()
