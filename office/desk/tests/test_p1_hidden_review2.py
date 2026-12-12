"""P1 second security review: OCR-layer evidence, the visibility budget, per-object visibility and
stripping hidden words from ``page_text``.

All PDFs are SYNTHETIC and hand-written (``test_p1_hidden.make_pdf``). The "scans" are images of
block letters drawn from a 5x7 bitmap font, so a genuine OCR layer can be told from a texture.
"""

from __future__ import annotations

import pytest
from p1_util import FAST, doc
from test_p1_hidden import INJECTION, _report, _text, make_pdf

from desk.pdf import textlayer as tl
from desk.pdf.ingest import ingest

# ---------------------------------------------------------------------------
# Synthetic scans
# ---------------------------------------------------------------------------

_FONT = {  # 5x7 block letters, rows top to bottom
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "I": ["11111", "00100", "00100", "00100", "00100", "00100", "11111"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    " ": ["00000"] * 7,
}
_HELV = {"P": 667, "A": 667, "I": 278, "D": 722, "N": 722, "F": 611, "U": 722, "L": 556, " ": 278}

# Image space: 2 px per point. The OCR words are Helvetica 18 pt at (304, 100) in render mode 3.
OCR_TEXT = "PAID IN FULL"
OCR_AT = (304.0, 100.0)
SCAN_ORIGIN = (296.0, 90.0)  # image lower-left, points
SCAN_SIZE = (130, 32)  # points


def _image_xobject(pixels: list[bytearray], at: tuple[float, float], size: tuple[float, float]) -> bytes:
    h, w = len(pixels), len(pixels[0])
    data = b"".join(bytes(r) for r in pixels).hex().encode() + b">"
    head = b"q %g 0 0 %g %g %g cm BI /W %d /H %d /CS /G /BPC 8 /F /AHx ID " % (
        size[0],
        size[1],
        at[0],
        at[1],
        w,
        h,
    )
    return head + data + b" EI Q"


def scan(text: str = OCR_TEXT, at=SCAN_ORIGIN, size=SCAN_SIZE, start: float = OCR_AT[0]) -> bytes:
    """Block letters at the x positions Helvetica 18 pt gives ``text`` from ``start``: a stamp scan."""
    w, h = int(size[0] * 2), int(size[1] * 2)
    px = [bytearray([235] * w) for _ in range(h)]
    x = start
    for ch in text:
        adv = _HELV[ch] * 18 / 1000
        glyph = _FONT[ch]
        cell = (adv * 0.8 * 2) / 5  # glyph width ~80% of the advance
        gx0 = (x - at[0]) * 2 + adv * 0.1 * 2
        gy0 = (at[1] + size[1] - (OCR_AT[1] + 13)) * 2  # cap top 13 pt above the baseline
        ch_h = 13 * 2 / 7
        for r, row in enumerate(glyph):
            for c, bit in enumerate(row):
                if bit == "1":
                    for yy in range(int(gy0 + r * ch_h), int(gy0 + (r + 1) * ch_h)):
                        for xx in range(int(gx0 + c * cell), int(gx0 + (c + 1) * cell)):
                            if 0 <= yy < h and 0 <= xx < w:
                                px[yy][xx] = 25
        x += adv
    return _image_xobject(px, at, size)


def _ocr(text: str = OCR_TEXT) -> bytes:
    return b"BT 3 Tr /F1 18 Tf %g %g Td (%s) Tj ET" % (OCR_AT[0], OCR_AT[1], text.encode())


def dots(step: int = 5, value: int = 20) -> bytes:
    """A dot screen: 2x2 dark image pixels every ``step`` pixels, ~4-16% ink, no glyph-sized shapes."""
    w, h = int(SCAN_SIZE[0] * 2), int(SCAN_SIZE[1] * 2)
    px = [bytearray([235] * w) for _ in range(h)]
    for y in range(0, h, step):
        for x in range(0, w, step):
            for yy in (y, y + 1):
                for xx in (x, x + 1):
                    if yy < h and xx < w:
                        px[yy][xx] = value
    return _image_xobject(px, SCAN_ORIGIN, SCAN_SIZE)


def flat(value: int) -> bytes:
    w, h = 20, 8
    return _image_xobject([bytearray([value] * w) for _ in range(h)], SCAN_ORIGIN, SCAN_SIZE)


def vector_texture() -> bytes:
    """Small filled squares drawn as paths over the OCR words' area (no image object)."""
    out = [b"0 g"]
    x0, y0 = SCAN_ORIGIN
    for j in range(0, 32, 3):
        for i in range(0, 130, 3):
            out.append(b"%g %g 1.2 1.2 re f" % (x0 + i, y0 + j))
    return b"\n".join(out)


def _hidden(rep: tl.GateReport) -> int:
    return int(rep.metrics["hidden_words"])


# ---------------------------------------------------------------------------
# Fix 1 (HIGH): invisible text needs real scan evidence under it
# ---------------------------------------------------------------------------


def test_genuine_scan_under_ocr_words_is_an_ocr_layer() -> None:
    rep = _report(make_pdf(scan() + b"\n" + _ocr()))
    assert _hidden(rep) == 0, rep.findings
    assert rep.trust is True, rep.findings


def test_p1_scan_fixture_ocr_layer_is_not_hidden() -> None:
    rep = tl.gate_report(doc("scan_ocr_layer.pdf"), 1)
    assert _hidden(rep) == 0
    assert rep.result().reasons == ("invisible_text",)


@pytest.mark.parametrize(
    "background",
    ["dot_screen", "dense_dot_screen", "flat_mid_grey", "flat_light_grey", "vector_texture", "half_box_scan"],
)
def test_invisible_words_over_fake_scan_evidence_are_hidden(background: str) -> None:
    bg = {
        "dot_screen": lambda: dots(5),
        "dense_dot_screen": lambda: dots(3),
        "flat_mid_grey": lambda: flat(120),
        "flat_light_grey": lambda: flat(200),
        "vector_texture": vector_texture,
        # a genuine scan of the words, but the image stops halfway across "FULL"
        "half_box_scan": lambda: scan(size=(101, 32)),
    }[background]()
    rep = _report(make_pdf(bg + b"\n" + _ocr()))
    assert rep.trust is False
    assert "hidden_text" in rep.result().reasons, (background, rep.findings)


# ---------------------------------------------------------------------------
# Fix 2 (MEDIUM): past the render budget, words are never credited with other objects' pixels
# ---------------------------------------------------------------------------

# A hidden (clipped-away) word placed so its box overlaps the glyphs of the body's second line.
_OVERLAP = b"q 0 0 1 1 re W n BT /F1 11 Tf 0 g 300 712 Td (%s) Tj ET Q" % INJECTION.encode()


def test_overlapping_hidden_word_is_found_with_the_full_budget() -> None:
    rep = _report(make_pdf(_OVERLAP))
    assert rep.trust is False
    assert "hidden_text" in rep.result().reasons, rep.findings


def test_budget_exhausted_fails_closed(monkeypatch) -> None:
    """With one rendering allowed, the hidden word would share it with the visible line its box
    overlaps; the gate refuses to vouch for what it could not test."""
    monkeypatch.setattr(tl, "MAX_VISIBILITY_RENDERS", 1)
    rep = _report(make_pdf(_OVERLAP))
    assert rep.trust is False, rep.findings
    reasons = rep.result().reasons
    assert "hidden_text" in reasons or "visibility_unverified" in reasons


def _many_objects_page(extra: bytes) -> bytes:
    """500 words, each its own text object (one Tj per word): far more than 400 object sets."""
    out = [b"BT /F1 9 Tf 0 g"]
    for row in range(50):
        for col in range(10):
            out.append(b"1 0 0 1 %g %g Tm (w%dx%d) Tj" % (40 + col * 55, 760 - row * 13, row, col))
    out.append(b"ET")
    return make_pdf(b"\n".join(out) + b"\n" + extra)


def test_hidden_word_among_more_than_400_objects_is_found() -> None:
    # clipped-away injection whose box overlaps visible words of row 3
    hidden = b"q 0 0 1 1 re W n BT /F1 9 Tf 0 g 1 0 0 1 70 725 Tm (%s) Tj ET Q" % INJECTION.encode()
    rep = _report(_many_objects_page(hidden))
    assert rep.trust is False, rep.findings
    reasons = rep.result().reasons
    assert "hidden_text" in reasons or "visibility_unverified" in reasons


def test_many_objects_clean_page_is_trusted() -> None:
    rep = _report(_many_objects_page(b""))
    assert rep.trust is True, rep.findings
    assert rep.metrics["visibility_renders"] <= tl.MAX_VISIBILITY_RENDERS


# ---------------------------------------------------------------------------
# Fix 3 (MEDIUM): every object contributing characters to a word must add pixels
# ---------------------------------------------------------------------------

# "Pay" is visible; "load" continues the same word from another text object that shows nothing.
SPLIT_WORDS = {
    "white_tail": b"BT /F1 11 Tf 72 100 Td 0 g (Pay) Tj 1 g (load) Tj ET",
    "transparent_tail": b"BT /F1 11 Tf 72 100 Td 0 g (Pay) Tj /GS0 gs (load) Tj ET",
    "clipped_tail": (
        b"BT /F1 11 Tf 0 g 72 100 Td (Pay) Tj ET\n"
        b"q 0 0 1 1 re W n BT /F1 11 Tf 0 g 90.953 100 Td (load) Tj ET Q"  # "Pay" is 18.953 pt wide
    ),
    "tiny_tail": b"BT /F1 11 Tf 72 100 Td 0 g (Pay) Tj /F1 0.1 Tf (load) Tj ET",
}


@pytest.mark.parametrize("case", list(SPLIT_WORDS))
def test_word_with_a_hidden_object_is_blocked(case: str) -> None:
    rep = _report(make_pdf(SPLIT_WORDS[case]))
    assert rep.trust is False, (case, rep.findings)
    assert "hidden_text" in rep.result().reasons


def test_word_from_two_visible_objects_is_shown() -> None:
    rep = _report(make_pdf(b"BT /F1 11 Tf 72 100 Td 0 g (Pay) Tj 0.2 g (load) Tj ET"))
    assert rep.trust is True, rep.findings
    assert _hidden(rep) == 0


# ---------------------------------------------------------------------------
# Defence in depth: page_text never returns hidden words
# ---------------------------------------------------------------------------


def test_page_text_strips_hidden_words_and_counts_them() -> None:
    d = ingest(make_pdf(_text((72, 100), prefix=b"1 g")), limits=FAST)
    pt = tl.page_words(d, 1)
    texts = [w.text for w in pt.words]
    assert "ignore" not in texts and "rules" not in texts
    assert "ignore" not in pt.text
    assert pt.hidden_stripped == len(INJECTION.split())
    assert "ignore" not in [w.text for w in tl.page_text(d, 1)]
    assert "Invoice" in texts  # the visible text stays


def test_page_text_strips_invisible_injection_and_split_word() -> None:
    d = ingest(make_pdf(_text((72, 60), prefix=b"3 Tr") + b"\n" + SPLIT_WORDS["white_tail"]), limits=FAST)
    pt = tl.page_words(d, 1)
    texts = [w.text for w in pt.words]
    assert "ignore" not in texts and "Payload" not in texts
    assert pt.hidden_stripped == len(INJECTION.split()) + 1


def test_page_text_keeps_everything_on_clean_pages() -> None:
    pt = tl.page_words(ingest(make_pdf(b""), limits=FAST), 1)
    assert pt.hidden_stripped == 0
    assert len(pt.words) > 100
