"""P1 text layer and gate (synthetic fixtures; nothing here is accuracy on company files)."""

from __future__ import annotations

import io

import pytest
from hypothesis import given
from hypothesis import strategies as st
from p1_util import (
    FAST,
    decode_png,
    doc,
    fold,
    gray,
    match_words,
    p1_entry,
    p1_manifest,
    t0_entry,
    t0_key,
    t0_manifest,
    to_display,
)

from desk.interfaces import GateResult, Script, Word
from desk.pdf import render as rnd
from desk.pdf import textlayer as tl
from desk.pdf.ingest import ingest
from desk.pdf.textlayer import (
    GATE_REASONS,
    CharStats,
    PageText,
    PdfWord,
    _Char,
    _line_words,
    assess_text,
    display_to_user,
    normalise_box,
    user_to_display,
)
from desk.types import Box

# ---------------------------------------------------------------------------
# Acceptance: gate verdicts on every fixture
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("entry", t0_manifest()["pdfs"], ids=lambda e: e["file"])
def test_t0_gate_verdicts(entry: dict) -> None:
    """The broken-text-layer fixture is gated out, clean ones pass, the image-only page is not trusted."""
    result = tl.gate(doc(entry["file"]), 1)
    assert isinstance(result, GateResult)
    assert result.trust is entry["expected_gate"]["trust"]
    assert all(r in GATE_REASONS for r in result.reasons)
    if result.trust:
        assert not any(GATE_REASONS[r][0] for r in result.reasons)


def test_t0_broken_text_layer_reasons() -> None:
    reasons = set(tl.gate(doc("invoice_fa_broken_textlayer.pdf"), 1).reasons)
    assert {"unmapped_glyphs", "control_characters"} <= reasons


def test_t0_image_only_page() -> None:
    d = doc("invoice_scan.pdf")
    assert tl.page_text(d, 1) == []
    rep = tl.gate_report(d, 1)
    assert rep.trust is False
    assert {"no_text_layer", "low_text_coverage"} <= {f.code for f in rep.findings}
    assert rep.metrics["text_coverage"] == 0.0
    assert tl.detect_script(d, 1) == Script.none


@pytest.mark.parametrize("entry", p1_manifest()["pdfs"], ids=lambda e: e["file"])
def test_p1_gate_verdicts(entry: dict) -> None:
    if entry["expected_gate"] is None:
        pytest.skip("encrypted fixture: covered by the ingest tests")
    d = doc(entry["file"])
    for n in range(1, d.page_count + 1):
        rep = tl.gate_report(d, n)
        blocking = {f.code for f in rep.findings if f.blocking}
        assert rep.trust is entry["expected_gate"]["trust"], (n, rep.findings)
        assert set(entry["expected_gate"]["reasons"]) <= blocking, (n, rep.findings)
        res = rep.result()
        assert res.trust is rep.trust
        assert set(res.reasons) == (blocking if blocking else {f.code for f in rep.findings})


def test_gate_isolated_matches_in_process() -> None:
    isolated = ingest(doc("fa_actualtext_reversed.pdf").data)
    assert tl.gate(isolated, 1) == tl.gate(doc("fa_actualtext_reversed.pdf"), 1)


# ---------------------------------------------------------------------------
# Acceptance: word boxes match the manifests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["invoice_en.pdf", "invoice_fa.pdf", "invoice_ar.pdf", "bank_statement.pdf"])
def test_t0_words_match_manifest(name: str) -> None:
    d = doc(name)
    pt = tl.page_words(d, 1)
    expected = t0_entry(name)["words"][0]
    assert len(pt.words) == len(expected)
    matched, worst, missing = match_words(
        expected, pt.words, lambda b: to_display(b, pt.height_pt), key=t0_key, tol=2.0
    )
    assert missing == [] and matched == len(expected)
    assert worst <= 2.0


def test_t0_rtl_words_are_logical_with_brackets_oriented() -> None:
    fa = [w.text for w in tl.page_text(doc("invoice_fa.pdf"), 1)]
    assert fa[:2] == ["صورتحساب", "فروش"]
    assert fa.count("(ساختگی)") == 2
    assert "۱۴۰۴/۰۲/۱۵" in fa and "۴۸۵٬۱۰۰٬۰۰۰" in fa
    ar = [w.text for w in tl.page_text(doc("invoice_ar.pdf"), 1)]
    assert "(وهمية)" in ar and "الإجمالي" in ar  # lam-alef ligatures keep their order
    assert "١٤٤٦/١١/٠٧" in ar


def test_t0_broken_layer_boxes_still_match() -> None:
    """The broken layer has the right geometry and the wrong characters: boxes match the manifest,
    texts do not."""
    pt = tl.page_words(doc("invoice_fa_broken_textlayer.pdf"), 1)
    expected = t0_entry("invoice_fa_broken_textlayer.pdf")["words"][0]
    assert len(pt.words) == len(expected)
    matched, _, _ = match_words(expected, pt.words, lambda b: to_display(b, pt.height_pt), key=lambda t: "")
    assert matched == len(expected)
    assert sum(fold(w.text) == fold(e["text"]) for w, e in zip(pt.words, expected, strict=True)) < 5


def test_p1_visual_order_reads_logical() -> None:
    """Lines drawn in visual order (one bidi-reordered string each) come back in logical order,
    hyphenated numbers after Persian letters included (UAX #9 rule W2)."""
    d = doc("fa_visual_order.pdf")
    pt = tl.page_words(d, 1)
    expected = p1_entry("fa_visual_order.pdf")["words"][0]
    matched, _, missing = match_words(expected, pt.words, lambda b: to_display(b, pt.height_pt), tol=2.0)
    assert missing == [] and matched == len(pt.words) == len(expected)
    assert pt.lines[3] == "شماره صورتحساب: ۱۴۰۴-۲۱۵"
    assert pt.lines[6] == "مبلغ کل: ۴۸٬۷۵۰٬۰۰۰ ریال"


def test_rotated_cropped_words_and_boxes() -> None:
    d = doc("rotated_cropped.pdf")
    entry = p1_entry("rotated_cropped.pdf")
    for n, page in enumerate(d.pages, start=1):
        pt = tl.page_words(d, n)
        assert not pt.stats.rotated  # content reads horizontally once displayed
        texts = [w.text for w in pt.words]
        assert texts[:5] == ["Page", str(n), "displayed", "with", "Rotate"]
        assert texts[-3:] == ["صفحه", "۱۲۳"[n - 1], "چرخیده"]
        expected = entry["words"][n - 1]

        def conv(b: list[float], page=page) -> tuple[float, ...]:
            x0, y0 = user_to_display(b[0], b[1], page.crop_box, page.rotation)
            x1, y1 = user_to_display(b[2], b[3], page.crop_box, page.rotation)
            return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

        matched, _, missing = match_words(expected, pt.words, conv, tol=2.0)
        assert missing == [] and matched == len(pt.words), (n, missing)
        for w in pt.words:
            assert 0 <= w.box.x0 < w.box.x1 <= 1 and 0 <= w.box.y0 < w.box.y1 <= 1


def test_word_boxes_sit_on_the_rendered_ink() -> None:
    """Independent of our coordinate maths: PDFium's own rendering has ink inside every word box
    (box_pt * dpi / 72) and none outside them, on rotated and cropped pages too."""
    d = doc("rotated_cropped.pdf")
    for n in range(1, 4):
        w, h, rgb, _ = decode_png(rnd.render(d, n, 72))
        g = gray(rgb, w, h)
        ink = g < 128
        covered = ink.copy()
        covered[:] = False
        for word in tl.page_words(d, n).words:
            x0, y0, x1, y1 = (round(v) for v in word.box_pt)
            assert ink[max(y0, 0) : y1, max(x0, 0) : x1].any(), (n, word.text)
            covered[max(y0 - 2, 0) : y1 + 2, max(x0 - 2, 0) : x1 + 2] = True
        assert not (ink & ~covered).any(), n


def test_page_text_contract_shapes() -> None:
    words = tl.page_text(doc("invoice_en.pdf"), 1)
    assert words and all(isinstance(w, Word) and isinstance(w.box, Box) for w in words)
    pt = tl.page_words(doc("invoice_en.pdf"), 1)
    for pw in pt.words:
        assert pw.box == normalise_box(pw.box_pt, pt.width_pt, pt.height_pt)
        assert pw.box.x0 == pytest.approx(pw.box_pt[0] / pt.width_pt, abs=1e-5)
        assert pw.box.y1 == pytest.approx(pw.box_pt[3] / pt.height_pt, abs=1e-5)
    assert pt.text.splitlines()[0] == "TAX INVOICE"


@pytest.mark.parametrize(
    "name, script",
    [("invoice_fa.pdf", Script.persian), ("invoice_ar.pdf", Script.arabic), ("invoice_en.pdf", Script.latin)],
)
def test_detect_script(name: str, script: Script) -> None:
    assert tl.detect_script(doc(name), 1) == script
    assert tl.detect_script(tl.page_words(doc(name), 1)) == script
    with pytest.raises(TypeError):
        tl.detect_script(doc(name))


# ---------------------------------------------------------------------------
# Coordinates
# ---------------------------------------------------------------------------


def test_user_to_display_corners() -> None:
    crop = (20.0, 30.0, 320.0, 520.0)  # 300 x 490 unrotated
    # The unrotated top-left corner (20, 520) lands top-left, top-right, bottom-right, bottom-left.
    assert user_to_display(20, 520, crop, 0) == (0, 0)
    assert user_to_display(20, 520, crop, 90) == (490, 0)
    assert user_to_display(20, 520, crop, 180) == (300, 490)
    assert user_to_display(20, 520, crop, 270) == (0, 300)
    with pytest.raises(ValueError):
        user_to_display(0, 0, crop, 45)


@given(
    x=st.floats(-100, 1000),
    y=st.floats(-100, 1000),
    rot=st.sampled_from([0, 90, 180, 270]),
    crop=st.tuples(st.floats(-50, 50), st.floats(-50, 50), st.floats(100, 900), st.floats(100, 900)),
)
def test_display_round_trip(x: float, y: float, rot: int, crop: tuple) -> None:
    dx, dy = user_to_display(x, y, crop, rot)
    ux, uy = display_to_user(dx, dy, crop, rot)
    assert ux == pytest.approx(x, abs=1e-6) and uy == pytest.approx(y, abs=1e-6)


def test_normalise_box_clamps_and_never_empties() -> None:
    b = normalise_box((-5, 10, 700, 10), 600, 800)
    assert b.x0 == 0 and b.x1 == 1 and b.y1 > b.y0


# ---------------------------------------------------------------------------
# Logical order from geometry (unit level)
# ---------------------------------------------------------------------------


def _visual_line(visual: str, size: float = 10.0) -> list[_Char]:
    """Characters placed left to right in visual order, 5 pt each, spaces included."""
    return [_Char(ch, (5.0 * i, 0.0, 5.0 * i + 5.0, size), i, size) for i, ch in enumerate(visual)]


@pytest.mark.parametrize(
    "visual, logical",
    [
        ("ایند مالس", "سلام دنیا"),
        ("ایند ۱۲۳ مالس", "سلام ۱۲۳ دنیا"),
        # ۱۴۰۴-۲۱۵ after Persian letters: two Arabic-number runs and a right-to-left hyphen (W2, W4)
        ("۲۱۵-۱۴۰۴ :هرامش", "شماره: ۱۴۰۴-۲۱۵"),
        ("۱۴۰۴/۰۳/۱۸ :خیرات", "تاریخ: ۱۴۰۴/۰۳/۱۸"),
        ("لایر ۴۸٬۷۵۰٬۰۰۰ :غلبم", "مبلغ: ۴۸٬۷۵۰٬۰۰۰ ریال"),
        ("M8 چیپ", "پیچ M8"),
        ("M8 ددع هبعج", "جعبه عدد M8"),
        ("Steel bolts ددع", "Steel bolts عدد"),  # left-to-right paragraph
        # Limitation: in a left-to-right line a number just left of right-to-left words is read as
        # preceding them; the visual order cannot tell "ریال 12" from "12 ریال" there.
        ("Invoice 12 لایر", "Invoice 12 ریال"),
        ("Total 1,250.00 AED", "Total 1,250.00 AED"),
        ("50% off", "50% off"),
        # bracket codes in either orientation come out oriented by position in the word
        (")یگتخاس( تکرش", "شرکت (ساختگی)"),
        ("(یگتخاس) تکرش", "شرکت (ساختگی)"),
    ],
)
def test_visual_to_logical(visual: str, logical: str) -> None:
    text, words = _line_words(_visual_line(visual), 0, 1000.0, 1000.0)
    assert text == logical
    assert [w.text for w in words] == logical.split(" ")


def test_word_gap_without_space_character_splits_words() -> None:
    chars = [_Char(c, (5.0 * i, 0, 5.0 * i + 5, 10), i, 10.0) for i, c in enumerate("ab")]
    chars += [_Char(c, (20.0 + 5.0 * i, 0, 25.0 + 5.0 * i, 10), 2 + i, 10.0) for i, c in enumerate("cd")]
    _, words = _line_words(chars, 0, 100, 100)
    assert [w.text for w in words] == ["ab", "cd"]


def test_fake_bold_duplicates_and_form_xobject_text() -> None:
    """A PDF written here with PDFium itself: a word drawn twice 0.3 pt apart (fake bold) is read once;
    text inside a form XObject counts as text for coverage."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    src = pdfium.PdfDocument.new()
    page = src.new_page(400, 200)
    font = raw.FPDFText_LoadStandardFont(src, b"Helvetica")
    for dx in (0.0, 0.3):
        obj = raw.FPDFPageObj_NewTextObj(src, b"Helvetica", 12.0)
        text = "Invoice total 125.00\x00".encode("utf-16-le")
        raw.FPDFText_SetText(obj, (pdfium.raw.c_ushort * (len(text) // 2)).from_buffer_copy(text))
        raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, 40 + dx, 120)
        raw.FPDFPage_InsertObject(page, obj)
    assert font
    page.gen_content()
    buf = io.BytesIO()
    src.save(buf)
    d = ingest(buf.getvalue(), limits=FAST)
    pt = tl.page_words(d, 1)
    assert [w.text for w in pt.words] == ["Invoice", "total", "125.00"]
    # (PDFium drops such overprints itself; CharStats.duplicates counts any that get through)
    # Place that page as a form XObject on a new page.
    dest = pdfium.PdfDocument.new()
    dpage = dest.new_page(400, 200)
    xobj = src.page_as_xobject(0, dest)
    dpage.insert_obj(xobj.as_pageobject())
    dpage.gen_content()
    buf2 = io.BytesIO()
    dest.save(buf2)
    d2 = ingest(buf2.getvalue(), limits=FAST)
    rep = tl.gate_report(d2, 1)
    assert [w.text for w in tl.page_words(d2, 1).words] == ["Invoice", "total", "125.00"]
    assert rep.trust is True and rep.metrics["text_coverage"] > 0.9


# ---------------------------------------------------------------------------
# Gate reasons (unit level, on synthetic words)
# ---------------------------------------------------------------------------


def _page(words: list[str], **stats) -> PageText:
    pws = tuple(
        PdfWord(
            t,
            (10.0 * i, 10.0, 10.0 * i + 9, 20.0),
            normalise_box((10.0 * i, 10.0, 10.0 * i + 9, 20.0), 9999, 99),
            "ltr",
            0,
        )
        for i, t in enumerate(words)
    )
    text = "".join(words)
    base = {
        "chars": len(text) + len(words),
        "printable": len(text),
        "letters": sum(c.isalpha() for c in text),
        "digits": sum(c.isdigit() for c in text),
    }
    base.update(stats)
    return PageText(1, 9999, 99, 0, pws, (" ".join(words),), CharStats(**base))


def _codes(pt: PageText) -> set[str]:
    return {f.code for f in assess_text(pt)[0]}


FA_FORWARD = [
    "این",
    "صورتحساب",
    "برای",
    "پرداخت",
    "از",
    "طریق",
    "حساب",
    "بانکی",
    "شرکت",
    "صادر",
    "شده",
    "است",
    "و",
    "مبلغ",
    "کل",
]
AR_FORWARD = [
    "فاتورة",
    "ضريبية",
    "من",
    "شركة",
    "النخلة",
    "إلى",
    "المشتري",
    "في",
    "التاريخ",
    "المبلغ",
    "الإجمالي",
]


def test_reversed_order_detected_and_forward_text_not() -> None:
    assert "reversed_rtl_order" not in _codes(_page(FA_FORWARD))
    assert "reversed_rtl_order" not in _codes(_page(AR_FORWARD))
    assert "reversed_rtl_order" in _codes(_page([w[::-1] for w in FA_FORWARD]))
    assert "reversed_rtl_order" in _codes(_page([w[::-1] for w in AR_FORWARD]))


@pytest.mark.parametrize(
    "tokens, flagged",
    [
        (["1404/02/15", "15/02/1404", "2025-04-14", "48,750,000", "۴۸٬۷۵۰٬۰۰۰", "1,250.00"], False),
        (["51/20/4041", "000,000,15"], True),
        (["۵۱/۲۰/۴۰۴۱", "۰۰۰٬۰۰۰٬۵۱", "12"], True),
        (["41-40-5202"], True),
    ],
)
def test_digit_order(tokens: list[str], flagged: bool) -> None:
    assert ("digits_reversed" in _codes(_page(tokens))) is flagged


def test_missing_spaces() -> None:
    joined = ["شرحکالالولهفولادیواتصالات", "برایپروژهانبارمرکزیشرکت", "ستارهکویرساختگیخریدار"]
    assert "missing_spaces" in _codes(_page(joined))
    assert "missing_spaces" not in _codes(_page(FA_FORWARD * 3))
    assert "missing_spaces" in _codes(
        _page(["Paymenttermsthirtydaysfromtheinvoice", "dateby", "Goodsremainthepropertyoftheseller"])
    )
    # An IBAN or a long number is not a run-together word.
    assert "missing_spaces" not in _codes(
        _page(
            ["IBAN:", "AE070331234567890123456", "Account", "holder", "Saffron", "Logistics", "FZE", "bank"]
        )
    )


def test_character_level_reasons() -> None:
    assert "control_characters" in _codes(_page(["\x01\x02\x03"], controls=3))
    assert "private_use_characters" in _codes(_page(["", "abc"], private_use=2))
    assert "unmapped_glyphs" in _codes(_page(["abc"], unicode_map_errors=3))
    assert "invisible_text" in _codes(_page(["abc"], invisible=3))
    assert "presentation_forms_folded" in _codes(_page(["abc"], presentation_forms=1))
    assert "rotated_text" in _codes(_page(["abc"], rotated=3))
    assert _codes(_page([], printable=0, chars=0)) == {"no_text_layer"}


def test_legacy_mojibake_and_accented_latin() -> None:
    mojibake = ["ÇØÎ", "ÀøøÞ", "ÙØþîá÷ùÆ", "ôÓâñØý", "øýùÎ", "ô÷Øâý", "àÎøÂ", "ôôóÂøøÞ"]
    n = sum(c.isalpha() for c in "".join(mojibake))
    assert "legacy_encoding_mojibake" in _codes(_page(mojibake, latin1_letters=n, latin_letters=n))
    utf8_as_latin1 = ["Ø³Ù„Ø§Ù…", "Ø¯Ù†ÛŒØ§"]
    assert "legacy_encoding_mojibake" in _codes(_page(utf8_as_latin1))
    french = [
        "Facture",
        "de",
        "café",
        "pour",
        "le",
        "résumé",
        "du",
        "bureau",
        "à",
        "Genève",
        "avec",
        "élégance",
    ]
    accented = sum(c in "éàè" for c in "".join(french))
    assert "legacy_encoding_mojibake" not in _codes(_page(french, latin1_letters=accented))


def test_zwnj_note_is_not_blocking() -> None:
    pt = _page(["این", "کالا", "ها", "را", "می", "خریم", "و", "نمی", "فروشیم"])
    findings = assess_text(pt)[0]
    zw = [f for f in findings if f.code == "zwnj_missing_suspected"]
    assert zw and not zw[0].blocking


def test_gate_reason_table() -> None:
    blocking = {k for k, (b, _) in GATE_REASONS.items() if b}
    assert {
        "no_text_layer",
        "unmapped_glyphs",
        "control_characters",
        "private_use_characters",
        "legacy_encoding_mojibake",
        "reversed_rtl_order",
        "digits_reversed",
        "missing_spaces",
        "invisible_text",
        "hidden_text",
        "visibility_unverified",
        "low_text_coverage",
    } == blocking
