"""P1 ingest: hardened opening of untrusted PDFs (synthetic fixtures)."""

from __future__ import annotations

import hashlib
import os
import random
import socket
import sys

import pytest
from p1_util import FAST, P1, T0, doc, p1_entry, p1_manifest, t0_manifest

import desk.pdf.ingest as ing
from desk.pdf import render as rnd
from desk.pdf import textlayer as tl
from desk.pdf.ingest import (
    PdfDoc,
    PdfEncrypted,
    PdfError,
    PdfLimitExceeded,
    PdfLimits,
    PdfMalformed,
    PdfTimeout,
    ingest,
    with_limits,
)
from desk.types import ReasonCode

# ---------------------------------------------------------------------------
# Fixtures open, with the right shape
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("entry", t0_manifest()["pdfs"], ids=lambda e: e["file"])
def test_t0_pdfs_ingest(entry: dict) -> None:
    d = doc(entry["file"])
    assert d.page_count == entry["pages"]
    assert d.sha256 == entry["sha256"]
    assert d.encrypted is False
    assert not d.active_content.any
    p = d.page(1)
    assert (p.width_pt, p.height_pt, p.rotation) == (pytest.approx(595.2756), pytest.approx(841.8898), 0)


def test_p1_fixture_files_match_manifest() -> None:
    """Fixture drift: every P1 fixture still has the bytes its manifest records (the encrypted two
    are regenerated with fresh keys and only checked for presence)."""
    for e in p1_manifest()["pdfs"]:
        data = (P1 / e["file"]).read_bytes()
        if e["file"].startswith("encrypted_"):
            assert data.startswith(b"%PDF-")
            continue
        assert hashlib.sha256(data).hexdigest() == e["sha256"], e["file"]


def test_rotated_and_cropped_page_info() -> None:
    d = doc("rotated_cropped.pdf")
    p1, p2, p3 = d.pages
    assert (p1.rotation, p2.rotation, p3.rotation) == (90, 180, 270)
    # CropBox [20 30 320 520] is 300 x 490 unrotated; rotated by 90 it is displayed 490 wide, 300 high.
    assert p1.crop_box == (20, 30, 320, 520)
    assert (p1.width_pt, p1.height_pt) == (490, 300)
    assert (p2.width_pt, p2.height_pt) == (pytest.approx(595.2756), pytest.approx(841.8898))
    assert (p3.width_pt, p3.height_pt) == (pytest.approx(841.8898), pytest.approx(595.2756))


def test_ingest_from_bytes_and_doc_keeps_its_bytes(tmp_path) -> None:
    src = (T0 / "invoice_en.pdf").read_bytes()
    target = tmp_path / "x.pdf"
    target.write_bytes(src)
    d = ingest(target, limits=FAST)
    assert d.name == "x.pdf" and d.size == len(src)
    target.write_bytes(b"garbage")  # the file changes after ingest: nothing re-reads it
    assert tl.page_text(d, 1)
    d2 = ingest(src, limits=FAST, name="from-bytes.pdf")
    assert d2.sha256 == d.sha256 and d2.name == "from-bytes.pdf"
    assert "data" not in repr(d2) and "password" not in repr(d2)


def test_page_numbers_are_one_based_and_checked() -> None:
    d = doc("multipage.pdf")
    assert d.page_count == 3 and d.page(3).number == 3
    for bad in (0, 4, -1, True, 1.0):
        with pytest.raises(IndexError):
            d.page(bad)  # type: ignore[arg-type]
    with pytest.raises(IndexError):
        tl.page_text(d, 0)
    with pytest.raises(IndexError):
        rnd.render(d, 4)


# ---------------------------------------------------------------------------
# Malformed input gives typed errors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "data, kind",
    [
        (b"", "header"),
        (b"hello world, not a pdf", "header"),
        (b"\x00" * 2000 + b"%PDF-1.7\n", "header"),  # header past the first 1024 bytes
        (b"%PDF-1.7\n%%EOF\n", "format"),
        (
            b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF",
            None,
        ),
    ],
)
def test_malformed_files_raise_pdf_malformed(data: bytes, kind: str | None) -> None:
    with pytest.raises(PdfMalformed) as e:
        ingest(data, limits=FAST)
    assert e.value.reason.code == ReasonCode.unsupported_media_type
    assert e.value.reason.params["pdf_error"] == "malformed"
    if kind:
        assert e.value.reason.params["pdfium_error"] == kind


def test_truncated_and_mutated_files_never_escape_typed_errors() -> None:
    """Truncations and byte flips (seeded) either open and work, or raise a PdfError: in the isolated
    worker, so even a parser crash would surface as a typed error rather than kill the caller."""
    src = (T0 / "invoice_fa.pdf").read_bytes()
    rng = random.Random(1404)
    variants = [src[: len(src) // 2], src[: len(src) - 40]]
    for _ in range(6):
        b = bytearray(src)
        for _ in range(40):
            b[rng.randrange(200, len(b))] = rng.randrange(256)
        variants.append(bytes(b))
    opened = 0
    for v in variants:
        try:
            d = ingest(v)  # isolated (default limits)
        except PdfError:
            continue
        opened += 1
        try:
            tl.gate(d, 1)
            rnd.render(d, 1, dpi=36)
        except PdfError:
            pass
    assert opened >= 1  # PDFium repairs some damage; the point is that nothing else escapes


# ---------------------------------------------------------------------------
# Encryption
# ---------------------------------------------------------------------------


def test_encrypted_without_password_is_refused() -> None:
    with pytest.raises(PdfEncrypted) as e:
        ingest(P1 / "encrypted_user.pdf", limits=FAST)
    assert e.value.reason.params == {
        "pdf_error": "encrypted",
        "opens_with_empty_password": False,
        "password_supplied": False,
    }


def test_encrypted_wrong_password_is_refused() -> None:
    with pytest.raises(PdfEncrypted) as e:
        ingest(P1 / "encrypted_user.pdf", password="wrong", limits=FAST)
    assert e.value.reason.params["password_supplied"] is True


def test_encrypted_opens_with_supplied_password_in_every_operation() -> None:
    entry = p1_entry("encrypted_user.pdf")
    d = ingest(P1 / "encrypted_user.pdf", password=entry["user_password"])  # isolated
    assert d.encrypted is True and d.page_count == 1
    words = [w.text for w in tl.page_text(d, 1)]
    assert "Encrypted" in words
    assert tl.gate(d, 1).trust is True
    assert rnd.render(d, 1, dpi=50).startswith(b"\x89PNG")


def test_owner_password_only_is_refused_unless_empty_password_given() -> None:
    with pytest.raises(PdfEncrypted) as e:
        ingest(P1 / "encrypted_owner.pdf", limits=FAST)
    assert e.value.reason.params["opens_with_empty_password"] is True
    d = ingest(P1 / "encrypted_owner.pdf", password="", limits=FAST)
    assert d.encrypted and tl.page_text(d, 1)


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------


def _limit_of(e: pytest.ExceptionInfo) -> str:
    assert e.value.reason.code == ReasonCode.file_too_large
    assert e.value.reason.params["pdf_error"] == "limit_exceeded"
    return e.value.reason.params["limit"]


def test_max_bytes(tmp_path) -> None:
    lim = PdfLimits(isolate=False, max_bytes=1000)
    with pytest.raises(PdfLimitExceeded) as e:
        ingest(T0 / "invoice_en.pdf", limits=lim)
    assert _limit_of(e) == "max_bytes"
    with pytest.raises(PdfLimitExceeded):
        ingest((T0 / "invoice_en.pdf").read_bytes(), limits=lim)


def test_max_pages() -> None:
    with pytest.raises(PdfLimitExceeded) as e:
        ingest(P1 / "multipage.pdf", limits=PdfLimits(isolate=False, max_pages=2))
    assert _limit_of(e) == "max_pages"
    assert e.value.reason.params["actual"] == 3


def test_max_objects_from_trailer_size() -> None:
    src = (T0 / "invoice_en.pdf").read_bytes()
    import re

    bomb = re.sub(rb"/Size \d+", b"/Size 999999999", src)
    with pytest.raises(PdfLimitExceeded) as e:
        ingest(bomb, limits=FAST)
    assert _limit_of(e) == "max_objects"


def test_max_objects_from_object_headers() -> None:
    with pytest.raises(PdfLimitExceeded) as e:
        ingest(T0 / "invoice_fa.pdf", limits=PdfLimits(isolate=False, max_objects=10))
    assert _limit_of(e) == "max_objects"


def test_max_objects_per_page() -> None:
    with pytest.raises(PdfLimitExceeded) as e:
        ingest(T0 / "invoice_fa.pdf", limits=PdfLimits(isolate=False, max_objects_per_page=50))
    assert _limit_of(e) == "max_objects_per_page"
    assert e.value.reason.params["page"] == 1


def test_max_chars_per_page() -> None:
    d = with_limits(doc("invoice_en.pdf"), max_chars_per_page=50)
    with pytest.raises(PdfLimitExceeded) as e:
        tl.page_text(d, 1)
    assert _limit_of(e) == "max_chars_per_page"


def _blank_pdf(width: float, height: float, pages: int = 1) -> bytes:
    import io

    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument.new()
    for _ in range(pages):
        pdf.new_page(width, height)
    buf = io.BytesIO()
    pdf.save(buf)
    pdf.close()
    return buf.getvalue()


def test_max_page_side() -> None:
    with pytest.raises(PdfLimitExceeded) as e:
        ingest(_blank_pdf(20_000, 600), limits=FAST)
    assert _limit_of(e) == "max_page_side_pt"


def test_render_pixel_limit_is_checked_before_rendering() -> None:
    d = ingest(_blank_pdf(14_400, 14_400), limits=FAST)  # PDF's largest page: allowed, but not at 300 DPI
    with pytest.raises(PdfLimitExceeded) as e:
        rnd.render(d, 1, 300)
    assert _limit_of(e) == "max_render_pixels"
    assert e.value.reason.params["actual"] == 60_000 * 60_000
    assert rnd.render(d, 1, 18).startswith(b"\x89PNG")  # 3600 x 3600 is fine


def test_timeout_kills_the_worker() -> None:
    lim = PdfLimits(timeout_s=0.001)
    with pytest.raises(PdfTimeout) as e:
        ingest(T0 / "invoice_en.pdf", limits=lim)
    assert e.value.reason.params["pdf_error"] == "timeout"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="RLIMIT_AS is enforced on Linux only")
def test_worker_memory_limit_on_linux() -> None:
    d = ingest(T0 / "invoice_en.pdf", limits=PdfLimits(memory_mb=2048))
    tight = with_limits(d, memory_mb=40)
    with pytest.raises(PdfError):
        rnd.render(tight, 1, 600)


@pytest.mark.parametrize(
    "script, cls, kind",
    [
        ("exit 3", PdfMalformed, "worker_crashed"),
        ("kill -SEGV $$", PdfMalformed, "worker_crashed"),
        ("kill -XCPU $$", PdfTimeout, None),
        ("kill -KILL $$", PdfLimitExceeded, None),
        ("cat >/dev/null; printf 'not json\\n'", PdfMalformed, "worker"),
        ("cat >/dev/null & exec yes", PdfLimitExceeded, None),  # a flooding worker cannot fill our memory
    ],
)
def test_worker_failures_become_typed_errors(tmp_path, monkeypatch, script, cls, kind) -> None:
    fake = tmp_path / "fake-python"
    fake.write_text(f"#!/bin/sh\n{script}\n")
    fake.chmod(0o755)
    monkeypatch.setattr(ing.sys, "executable", str(fake))
    with pytest.raises(cls) as e:
        ingest(T0 / "invoice_en.pdf", limits=PdfLimits(timeout_s=10))
    if kind:
        assert e.value.reason.params["pdfium_error"] == kind


def test_worker_environment_is_minimal(monkeypatch) -> None:
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "HOME", "PYTHONPATH", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "x")
    env = ing._worker_env()
    assert set(env) <= {"PATH", "PYTHONHASHSEED", "PYTHONDONTWRITEBYTECODE", "LC_ALL", "LANG"}


# ---------------------------------------------------------------------------
# Active content: recorded, never executed, optionally refused
# ---------------------------------------------------------------------------


def test_active_content_is_recorded() -> None:
    d = doc("active_content.pdf")
    a = d.active_content
    assert a.javascript >= 1 and a.embedded_files >= 1
    assert a.open_action and a.launch_actions and a.uri_actions and a.acroform
    assert a.any
    assert set(p1_entry("active_content.pdf")["active"]) <= set(a.names())


def test_active_content_can_be_refused() -> None:
    with pytest.raises(PdfMalformed) as e:
        ingest(P1 / "active_content.pdf", limits=PdfLimits(isolate=False, refuse_active_content=True))
    assert e.value.reason.params["pdfium_error"] == "active_content"
    assert "javascript" in e.value.reason.message


def test_no_forms_no_network_no_files_during_operations(monkeypatch, tmp_path) -> None:
    """In-process run of every operation on the active-content fixture with form initialisation,
    sockets and file creation booby-trapped: none of them is touched."""
    import builtins

    import pypdfium2 as pdfium

    def boom(*a, **k):
        raise AssertionError("must not be called")

    monkeypatch.setattr(pdfium.PdfDocument, "init_forms", boom)
    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    real_open = builtins.open

    def guarded_open(file, mode="r", *a, **k):
        if any(m in mode for m in "wax+"):
            raise AssertionError(f"write attempted: {file}")
        return real_open(file, mode, *a, **k)

    monkeypatch.setattr(builtins, "open", guarded_open)
    before = set(os.listdir(tmp_path))
    d = ingest(P1 / "active_content.pdf", limits=FAST)
    assert tl.page_text(d, 1)
    assert tl.gate(d, 1).trust is True
    assert rnd.render(d, 1, 72).startswith(b"\x89PNG")
    assert set(os.listdir(tmp_path)) == before


# ---------------------------------------------------------------------------
# Isolated and in-process runs agree
# ---------------------------------------------------------------------------


def test_isolated_and_in_process_results_are_identical() -> None:
    isolated = ingest(T0 / "invoice_fa.pdf")
    local = with_limits(isolated, isolate=False)
    assert isinstance(isolated, PdfDoc) and isolated.limits.isolate
    assert ingest(T0 / "invoice_fa.pdf", limits=FAST) == local  # same document either way
    assert tl.page_words(isolated, 1) == tl.page_words(local, 1)
    assert tl.gate_report(isolated, 1) == tl.gate_report(local, 1)
    assert rnd.render(isolated, 1, 100) == rnd.render(local, 1, 100)
