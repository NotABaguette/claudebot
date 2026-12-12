"""P1 PDF ingest: hardened opening of untrusted PDFs.

``ingest(path) -> PdfDoc`` reads the file once (size-capped), pre-scans the raw bytes, then opens it
with PDFium (pypdfium2) and walks every page once. Every later operation (``textlayer.page_text``,
``textlayer.gate``, ``render.render``) re-opens the document from the bytes held by ``PdfDoc``, so
nothing depends on the file staying unchanged after ingest.

Safety model (untrusted input):

* **Isolation.** With ``PdfLimits.isolate`` (the default) every PDFium call runs in a fresh child
  process (``python -I -m desk.pdf.ingest --worker``) that sets its own resource limits before it
  reads the document: CPU seconds, address space (Linux; macOS does not enforce ``RLIMIT_AS``), no
  file writes (``RLIMIT_FSIZE=0``), no core dumps, few file descriptors. The parent kills the child at
  the wall-clock timeout. The child gets a minimal environment (no proxies, no home), its answer is
  JSON plus raw PNG bytes (never pickle), and a crash or kill becomes a typed error.
* **Limits.** File size, PDF object count (largest trailer ``/Size`` and the ``obj`` headers), page
  count, page size, objects and characters per page, rendered pixels: each refusal is a typed
  ``PdfLimitExceeded`` naming the limit.
* **No active content.** Forms are never initialised (``init_forms`` is never called), so PDFium runs
  no JavaScript and no XFA (the pypdfium2 build has neither V8 nor XFA in any case). No action is ever
  followed, nothing is fetched (PDFium has no network code), embedded files are never extracted or
  opened. Their presence is recorded in ``PdfDoc.active_content`` for the audit trail and can be made
  a refusal with ``PdfLimits.refuse_active_content``.
* **Encryption.** An encrypted PDF is refused (``PdfEncrypted``) unless a password is supplied. A PDF
  with only an owner password (opens with the empty user password) is refused too, and the error says
  ``opens_with_empty_password=True``; pass ``password=""`` to open it deliberately.
* **Malformed files** give ``PdfMalformed`` with PDFium's error kind; nothing is repaired silently
  beyond what PDFium's own parser does to read the file.

Page numbers are 1-based everywhere in this package (as in ``Citation.page``).
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from desk.interfaces import DeskError
from desk.types import Reason, ReasonCode

__all__ = [
    "TEXT_LAYER_GATED",
    "ActiveContent",
    "PageInfo",
    "PdfDoc",
    "PdfEncrypted",
    "PdfError",
    "PdfLimitExceeded",
    "PdfLimits",
    "PdfMalformed",
    "PdfTimeout",
    "ingest",
    "open_pdfium",
    "pdfium_version",
]

KiB = 1024
MiB = 1024 * KiB

# ===========================================================================
# Errors
# ===========================================================================

# Reason codes. Dedicated codes (pdf_malformed, pdf_encrypted, pdf_limit_exceeded, pdf_timeout) are
# proposed in office/contracts/CHANGES.md; until accepted the closest existing codes are used and
# ``params["pdf_error"]`` carries the precise kind. One place to switch.
CODE_MALFORMED = ReasonCode.unsupported_media_type
CODE_ENCRYPTED = ReasonCode.unsupported_media_type
CODE_LIMIT = ReasonCode.file_too_large
CODE_TIMEOUT = ReasonCode.file_too_large


class PdfError(DeskError):
    """Base of every typed PDF error. ``reason.params["pdf_error"]`` names the kind."""

    kind = "pdf_error"
    code = CODE_MALFORMED

    @classmethod
    def make(cls, message: str, **params: Any) -> PdfError:
        clean: dict[str, Any] = {}
        for k, v in params.items():  # Reason params are JSON scalars without floats
            if isinstance(v, float):
                v = int(v) if v.is_integer() else f"{v:g}"
            if v is None or isinstance(v, (str, int, bool)):
                clean[k] = v
        return cls(Reason(code=cls.code, message=message[:2000], params={"pdf_error": cls.kind, **clean}))


class PdfMalformed(PdfError):
    """Not a PDF, or a PDF PDFium cannot parse; also a worker that crashed on the file."""

    kind = "malformed"
    code = CODE_MALFORMED


class PdfEncrypted(PdfError):
    """Encrypted and no (or a wrong) password was supplied. ``params.opens_with_empty_password``."""

    kind = "encrypted"
    code = CODE_ENCRYPTED


class PdfLimitExceeded(PdfError):
    """A safety limit was exceeded. ``params.limit`` names it, ``params.actual`` and ``params.maximum``."""

    kind = "limit_exceeded"
    code = CODE_LIMIT


class PdfTimeout(PdfError):
    """The isolated worker did not finish within ``PdfLimits.timeout_s`` (or hit its CPU limit)."""

    kind = "timeout"
    code = CODE_TIMEOUT


_ERROR_CLASSES: dict[str, type[PdfError]] = {
    c.__name__: c for c in (PdfError, PdfMalformed, PdfEncrypted, PdfLimitExceeded, PdfTimeout)
}


def _limit(name: str, actual: float, maximum: float, message: str | None = None, **params: Any) -> PdfError:
    return PdfLimitExceeded.make(
        message or f"{name} {actual} exceeds the limit {maximum}",
        limit=name,
        actual=actual,
        maximum=maximum,
        **params,
    )


# ===========================================================================
# Limits and the document handle
# ===========================================================================


@dataclass(frozen=True, slots=True)
class PdfLimits:
    """Safety limits. Defaults admit ordinary company documents (invoices, statements, letters,
    scanned contracts of a few hundred pages) and refuse what only an attack or an accident produces."""

    max_bytes: int = 200 * MiB
    max_pages: int = 2_000
    max_objects: int = 2_000_000  # largest /Size of any trailer, and `obj` headers in the raw bytes
    max_objects_per_page: int = 200_000  # page objects (text, path, image, shading, form)
    max_chars_per_page: int = 200_000
    max_page_side_pt: float = 14_400.0  # 200 inches, PDF 1.7's own user-unit-free maximum
    max_render_pixels: int = 64_000_000  # width x height of one rendering (A2 at 300 DPI is 35 Mpx)
    # window renderings per page for the text-layer gate's visibility test (two per text object
    # tested, about 40 us each for one glyph object: a 3000-object page takes 6020 in 0.26 s); past
    # it the remaining words are unverified and the page is refused (fail closed)
    max_visibility_renders: int = 20_000
    timeout_s: float = 60.0  # wall clock per isolated operation
    memory_mb: int = 2_048  # address-space limit of the worker (enforced on Linux)
    isolate: bool = True  # run PDFium in a child process with resource limits
    refuse_active_content: bool = False  # refuse JavaScript, launch actions, embedded files, XFA

    def __post_init__(self) -> None:
        n = self.max_visibility_renders
        if not isinstance(n, int) or isinstance(n, bool) or n < 2:
            raise ValueError(f"max_visibility_renders must be an integer of at least 2, not {n!r}")


DEFAULT_LIMITS = PdfLimits()


@dataclass(frozen=True, slots=True)
class ActiveContent:
    """Active or external content found in the document. Recorded, never executed or followed."""

    javascript: int = 0  # document-level JavaScript actions (PDFium) plus /JS names in the raw bytes
    embedded_files: int = 0  # attachments (PDFium) plus /EmbeddedFile names in the raw bytes
    open_action: bool = False
    launch_actions: bool = False
    uri_actions: bool = False
    submit_form: bool = False
    remote_goto: bool = False  # /GoToR, /GoToE: links into other files
    xfa: bool = False
    acroform: bool = False
    rich_media: bool = False

    @property
    def any(self) -> bool:
        return bool(
            self.javascript
            or self.embedded_files
            or self.launch_actions
            or self.submit_form
            or self.remote_goto
            or self.xfa
            or self.rich_media
        )

    def names(self) -> tuple[str, ...]:
        """Kinds present, for audit records and error messages."""
        out = []
        for k, v in asdict(self).items():
            if v:
                out.append(k)
        return tuple(out)


@dataclass(frozen=True, slots=True)
class PageInfo:
    """One page as displayed. Sizes are in PDF points (1/72 inch) after the page's /Rotate and its
    CropBox (the visible area); ``rotation`` is /Rotate in degrees clockwise (0, 90, 180, 270)."""

    number: int  # 1-based
    width_pt: float
    height_pt: float
    rotation: int
    crop_box: tuple[float, float, float, float]  # (left, bottom, right, top) in PDF user space
    objects: int  # top-level page objects


TEXT_LAYER_GATED = "text_layer_gated"  # ``PdfDoc.text_trust`` and ``GateResult.basis``


@dataclass(frozen=True, slots=True)
class PdfDoc:
    """An ingested PDF. Holds its own bytes; nothing re-reads the file."""

    sha256: str
    size: int
    pdf_version: int | None  # e.g. 17 for PDF 1.7, from PDFium
    pages: tuple[PageInfo, ...]
    encrypted: bool
    active_content: ActiveContent
    limits: PdfLimits
    name: str | None = None
    data: bytes = field(default=b"", repr=False, compare=False)
    password: str | None = field(default=None, repr=False, compare=False)
    # How far its text layer can be trusted: gated only. P3 must cross-check every text-layer word
    # against an independent reading of the rendered page and drop words the page does not show.
    text_trust: str = TEXT_LAYER_GATED

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def page(self, n: int) -> PageInfo:
        """Page ``n`` (1-based); IndexError outside 1..page_count."""
        if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= len(self.pages):
            raise IndexError(f"page {n!r} outside 1..{len(self.pages)}")
        return self.pages[n - 1]


# ===========================================================================
# PDFium access (in-process part, also what the worker runs)
# ===========================================================================

# PDFium is not thread-safe: in-process calls are serialised.
PDFIUM_LOCK = threading.RLock()

_PDFIUM_ERRORS = {
    1: "unknown",
    2: "file",
    3: "format",
    4: "password",
    5: "security",
    6: "page",
}


def pdfium_version() -> str:
    """PDFium build in use, e.g. ``pdfium 159.0.8149.0 (pypdfium2 5.15.2)``; recorded with renderings."""
    import pypdfium2 as pdfium

    return f"pdfium {pdfium.PDFIUM_INFO} (pypdfium2 {pdfium.PYPDFIUM_INFO})"


def open_pdfium(data: bytes, password: str | None) -> Any:
    """Open bytes with PDFium; typed errors. Refuses encrypted documents opened without a password."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    try:
        pdf = pdfium.PdfDocument(data, password=password)
    except pdfium.PdfiumError as e:
        kind = _PDFIUM_ERRORS.get(getattr(e, "err_code", None) or 1, "unknown")
        if kind == "password":
            raise PdfEncrypted.make(
                "the PDF is encrypted and the password is missing or wrong",
                opens_with_empty_password=False,
                password_supplied=password is not None,
            ) from None
        if kind == "security":
            raise PdfEncrypted.make("unsupported security handler", security_handler="unsupported") from None
        raise PdfMalformed.make(f"PDFium cannot parse the file ({kind} error)", pdfium_error=kind) from None
    if raw.FPDF_GetSecurityHandlerRevision(pdf) != -1 and password is None:
        pdf.close()
        raise PdfEncrypted.make(
            "the PDF is encrypted (owner password only); pass password='' to open it deliberately",
            opens_with_empty_password=True,
            password_supplied=False,
        )
    return pdf


def _prescan(data: bytes, limits: PdfLimits) -> dict[str, Any]:
    """Cheap checks on the raw bytes before any parser sees them."""
    head = data[:1024]
    pos = head.find(b"%PDF-")
    if pos < 0:
        raise PdfMalformed.make("not a PDF: no %PDF- header in the first 1024 bytes", pdfium_error="header")
    sizes = [int(m) for m in re.findall(rb"/Size\s+(\d{1,12})", data)]
    max_size = max(sizes, default=0)
    if max_size > limits.max_objects:
        raise _limit("max_objects", max_size, limits.max_objects, "trailer /Size exceeds the object limit")
    headers = len(re.findall(rb"\d{1,10}\s+\d{1,5}\s+obj\b", data))
    objstm = sum(int(n) for n in re.findall(rb"/Type\s*/ObjStm[^>]{0,200}?/N\s+(\d{1,9})", data))
    objstm += sum(int(n) for n in re.findall(rb"/N\s+(\d{1,9})[^>]{0,200}?/Type\s*/ObjStm", data))
    if headers + objstm > limits.max_objects:
        raise _limit("max_objects", headers + objstm, limits.max_objects, "too many PDF objects")

    def has(pat: bytes) -> bool:
        return re.search(pat, data) is not None

    return {
        "js_names": len(re.findall(rb"/(?:JavaScript|JS)\b", data)),
        "embedded_names": len(re.findall(rb"/EmbeddedFiles?\b", data)),
        "open_action": has(rb"/OpenAction\b"),
        "launch": has(rb"/Launch\b"),
        "uri": has(rb"/URI\b"),
        "submit": has(rb"/SubmitForm\b"),
        "goto_remote": has(rb"/GoTo[RE]\b"),
        "xfa": has(rb"/XFA\b"),
        "acroform": has(rb"/AcroForm\b"),
        "rich_media": has(rb"/RichMedia\b"),
    }


def _probe(data: bytes, password: str | None, limits: PdfLimits) -> dict[str, Any]:
    """Open with PDFium and walk every page once (what ``ingest`` returns, as JSON-able data)."""
    import pypdfium2.raw as raw

    scan = _prescan(data, limits)
    with PDFIUM_LOCK:
        pdf = open_pdfium(data, password)
        try:
            n = len(pdf)
            if n < 1:
                raise PdfMalformed.make("the PDF has no pages", pdfium_error="page")
            if n > limits.max_pages:
                raise _limit("max_pages", n, limits.max_pages)
            ver = ctypes.c_int()
            pdf_version = ver.value if raw.FPDF_GetFileVersion(pdf, ver) else None
            js = raw.FPDFDoc_GetJavaScriptActionCount(pdf)
            attachments = raw.FPDFDoc_GetAttachmentCount(pdf)
            form_type = raw.FPDF_GetFormType(pdf)
            encrypted = raw.FPDF_GetSecurityHandlerRevision(pdf) != -1
            pages = []
            for i in range(n):
                page = pdf[i]
                try:
                    info = _page_info(page, i + 1, limits)
                finally:
                    page.close()
                pages.append(info)
        finally:
            pdf.close()
    active = ActiveContent(
        javascript=max(js, 0) + (scan["js_names"] if js <= 0 else 0),
        embedded_files=max(attachments, 0) + (scan["embedded_names"] if attachments <= 0 else 0),
        open_action=scan["open_action"],
        launch_actions=scan["launch"],
        uri_actions=scan["uri"],
        submit_form=scan["submit"],
        remote_goto=scan["goto_remote"],
        xfa=scan["xfa"] or form_type in (2, 3),  # FORMTYPE_XFA_FULL, FORMTYPE_XFA_FOREGROUND
        acroform=scan["acroform"] or form_type == 1,
        rich_media=scan["rich_media"],
    )
    if limits.refuse_active_content and active.any:
        raise PdfMalformed.make(
            "active content refused: " + ", ".join(active.names()), pdfium_error="active_content"
        )
    return {
        "pdf_version": pdf_version,
        "encrypted": encrypted,
        "active": asdict(active),
        "pages": [asdict(p) for p in pages],
    }


def _page_info(page: Any, number: int, limits: PdfLimits) -> PageInfo:
    import pypdfium2.raw as raw

    left, bottom, right, top = page.get_cropbox()
    w0, h0 = abs(right - left), abs(top - bottom)
    rot = page.get_rotation() % 360
    if w0 <= 0 or h0 <= 0:
        raise PdfMalformed.make(f"page {number} has an empty crop box", pdfium_error="page", page=number)
    if max(w0, h0) > limits.max_page_side_pt:
        raise _limit("max_page_side_pt", round(max(w0, h0), 2), limits.max_page_side_pt, page=number)
    objects = raw.FPDFPage_CountObjects(page)
    if objects > limits.max_objects_per_page:
        raise _limit("max_objects_per_page", objects, limits.max_objects_per_page, page=number)
    w, h = (h0, w0) if rot in (90, 270) else (w0, h0)
    return PageInfo(
        number=number,
        width_pt=round(w, 4),
        height_pt=round(h, 4),
        rotation=rot,
        crop_box=(min(left, right), min(bottom, top), max(left, right), max(bottom, top)),
        objects=objects,
    )


# ===========================================================================
# Public entry point
# ===========================================================================


def _read_capped(path: Path, limits: PdfLimits) -> bytes:
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            if size > limits.max_bytes:
                raise _limit("max_bytes", size, limits.max_bytes)
            data = f.read(limits.max_bytes + 1)
    except OSError as e:
        raise PdfMalformed.make(f"cannot read the file: {e.strerror}", pdfium_error="file") from None
    if len(data) > limits.max_bytes:
        raise _limit("max_bytes", len(data), limits.max_bytes)
    return data


def ingest(
    path: str | os.PathLike[str] | bytes,
    *,
    password: str | None = None,
    limits: PdfLimits | None = None,
    name: str | None = None,
) -> PdfDoc:
    """Read, check and open a PDF (a path, or the bytes themselves); returns a ``PdfDoc``.

    Raises ``PdfMalformed``, ``PdfEncrypted``, ``PdfLimitExceeded`` or ``PdfTimeout``.
    """
    limits = limits or DEFAULT_LIMITS
    if isinstance(path, (bytes, bytearray, memoryview)):
        data = bytes(path)
        if len(data) > limits.max_bytes:
            raise _limit("max_bytes", len(data), limits.max_bytes)
    else:
        p = Path(path)
        data = _read_capped(p, limits)
        name = name or p.name
    if not data:
        raise PdfMalformed.make("empty file", pdfium_error="header")
    result, _ = run_op("probe", data, password, limits, {})
    pages = tuple(
        PageInfo(**{**pg, "crop_box": tuple(pg["crop_box"])})  # type: ignore[arg-type]
        for pg in result["pages"]
    )
    return PdfDoc(
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        pdf_version=result["pdf_version"],
        pages=pages,
        encrypted=result["encrypted"],
        active_content=ActiveContent(**result["active"]),
        limits=limits,
        name=name,
        data=data,
        password=password,
    )


# ===========================================================================
# Operations and the isolated worker
# ===========================================================================

# An operation takes (data, password, limits, args) and returns (json_result, blob). The other P1
# modules register theirs here at import; the worker imports them all and dispatches by name.
Operation = Callable[[bytes, "str | None", PdfLimits, dict[str, Any]], "tuple[Any, bytes]"]
OPERATIONS: dict[str, Operation] = {}


def register(name: str) -> Callable[[Operation], Operation]:
    def deco(fn: Operation) -> Operation:
        OPERATIONS[name] = fn
        return fn

    return deco


@register("probe")
def _op_probe(
    data: bytes, password: str | None, limits: PdfLimits, args: dict[str, Any]
) -> tuple[Any, bytes]:
    return _probe(data, password, limits), b""


def _load_operations() -> None:
    # Imported lazily: textlayer and render import this module.
    import desk.pdf.render
    import desk.pdf.textlayer  # noqa: F401


def run_op(
    op: str, data: bytes, password: str | None, limits: PdfLimits, args: dict[str, Any]
) -> tuple[Any, bytes]:
    """Run a registered operation in-process or in the isolated worker, per ``limits.isolate``."""
    if not limits.isolate:
        _load_operations()
        return OPERATIONS[op](data, password, limits, args)
    return _run_isolated(op, data, password, limits, args)


def run_doc_op(doc: PdfDoc, op: str, args: dict[str, Any]) -> tuple[Any, bytes]:
    return run_op(op, doc.data, doc.password, doc.limits, args)


_HEADER_MAX = 64 * KiB


def _worker_env() -> dict[str, str]:
    env = {"PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"}
    if "PATH" in os.environ:
        env["PATH"] = os.environ["PATH"]
    return env


def _run_isolated(
    op: str, data: bytes, password: str | None, limits: PdfLimits, args: dict[str, Any]
) -> tuple[Any, bytes]:
    header = json.dumps(
        {"op": op, "args": args, "password": password, "limits": asdict(limits), "size": len(data)},
        ensure_ascii=True,
    ).encode()
    payload = header + b"\n" + data
    cmd = [sys.executable, "-I", "-m", "desk.pdf.ingest", "--worker"]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_worker_env(),
            close_fds=True,
            start_new_session=True,
            cwd="/",
        )
    except OSError as e:  # pragma: no cover - environment failure
        raise PdfMalformed.make(f"cannot start the PDF worker: {e}", pdfium_error="worker") from None
    cap = 3 * limits.max_render_pixels + 64 * MiB  # a PNG, or the words of the largest allowed page
    try:
        out, err = _exchange(proc, payload, limits.timeout_s, cap)
    except subprocess.TimeoutExpired:
        _kill(proc)
        raise PdfTimeout.make(
            f"PDF operation {op} did not finish within {limits.timeout_s} s",
            op=op,
            timeout_s=limits.timeout_s,
        ) from None
    except _OutputTooLarge:
        _kill(proc)
        raise _limit(
            "worker_output_bytes", cap + 1, cap, "PDF worker answer exceeds its size limit"
        ) from None
    nl = out.find(b"\n", 0, _HEADER_MAX)
    if proc.returncode != 0 or nl < 0:
        rc = proc.returncode
        if rc == -24:  # SIGXCPU: the CPU-seconds limit
            raise PdfTimeout.make(f"PDF worker for {op} reached its CPU limit", op=op, signal=24)
        if rc == -9:  # SIGKILL from the kernel: out of memory
            raise _limit("memory_mb", limits.memory_mb, limits.memory_mb, "PDF worker was killed (memory)")
        tail = err.decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
        raise PdfMalformed.make(
            f"PDF worker for {op} failed (exit {rc}): {tail[0][:300]}", pdfium_error="worker_crashed", exit=rc
        )
    try:
        resp = json.loads(out[:nl])
    except ValueError:
        raise PdfMalformed.make("PDF worker returned an unreadable answer", pdfium_error="worker") from None
    if not resp.get("ok"):
        e = resp.get("error") or {}
        cls = _ERROR_CLASSES.get(e.get("class", ""), PdfMalformed)
        reason = e.get("reason") or {}
        try:
            raise cls(Reason.model_validate(reason))
        except PdfError:
            raise
        except Exception:
            raise PdfMalformed.make("PDF worker returned a malformed error", pdfium_error="worker") from None
    blob = out[nl + 1 :]
    if len(blob) != resp.get("blob", 0):
        raise PdfMalformed.make("PDF worker answer was truncated", pdfium_error="worker")
    return resp.get("result"), blob


class _OutputTooLarge(Exception):
    pass


def _exchange(proc: subprocess.Popen[bytes], payload: bytes, timeout: float, cap: int) -> tuple[bytes, bytes]:
    """Feed stdin and read stdout/stderr with a deadline and a cap on the answer's size (a compromised
    worker must not be able to flood the caller's memory)."""
    import selectors
    import time

    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

    def feed() -> None:
        try:
            proc.stdin.write(payload)  # type: ignore[union-attr]
            proc.stdin.close()  # type: ignore[union-attr]
        except (BrokenPipeError, OSError, ValueError):
            pass

    writer = threading.Thread(target=feed, daemon=True)
    writer.start()
    out = bytearray()
    err = bytearray()
    deadline = time.monotonic() + timeout
    with selectors.DefaultSelector() as sel:
        sel.register(proc.stdout, selectors.EVENT_READ)
        sel.register(proc.stderr, selectors.EVENT_READ)
        while sel.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(proc.args, timeout)
            for key, _ in sel.select(remaining):
                chunk = os.read(key.fd, 1 << 20)
                if not chunk:
                    sel.unregister(key.fileobj)
                    continue
                if key.fileobj is proc.stdout:
                    out += chunk
                    if len(out) > cap:
                        raise _OutputTooLarge
                else:
                    err += chunk
                    del err[: max(0, len(err) - 64 * KiB)]  # keep the tail only
    remaining = max(deadline - time.monotonic(), 0.01)
    proc.wait(remaining)
    writer.join(1)
    return bytes(out), bytes(err)


def _kill(proc: subprocess.Popen[bytes]) -> None:
    import signal

    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        proc.kill()
    with contextlib.suppress(Exception):
        proc.wait(timeout=5)


def _set_worker_limits(limits: PdfLimits) -> None:
    try:
        import resource
    except ImportError:  # pragma: no cover - not POSIX
        return
    cpu = int(limits.timeout_s) + 2

    def setr(which: int, value: int) -> None:
        try:
            _soft, hard = resource.getrlimit(which)
            if hard != resource.RLIM_INFINITY:
                value = min(value, hard)
            resource.setrlimit(which, (value, hard))
        except (ValueError, OSError):
            pass  # not supported here (macOS ignores RLIMIT_AS)

    setr(resource.RLIMIT_CPU, cpu)
    setr(resource.RLIMIT_CORE, 0)
    setr(resource.RLIMIT_FSIZE, 0)
    setr(resource.RLIMIT_NOFILE, 32)
    if sys.platform.startswith("linux"):
        setr(resource.RLIMIT_AS, limits.memory_mb * MiB)


def _worker_main() -> int:
    """Child side: read header and bytes from stdin, run one operation, answer on stdout."""
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    _load_operations()
    import pypdfium2  # noqa: F401  (import before limits: loading the library needs descriptors)

    line = stdin.readline(_HEADER_MAX)
    try:
        req = json.loads(line)
        limits = PdfLimits(**req["limits"])
        _set_worker_limits(limits)
        data = stdin.read(int(req["size"]))
        if len(data) != int(req["size"]):
            raise PdfMalformed.make("short input", pdfium_error="worker")
        fn = OPERATIONS[req["op"]]
        result, blob = fn(data, req.get("password"), limits, req.get("args") or {})
        resp = {"ok": True, "result": result, "blob": len(blob)}
    except PdfError as e:
        resp = {"ok": False, "error": {"class": type(e).__name__, "reason": e.reason.model_dump(mode="json")}}
        blob = b""
    except MemoryError:
        resp = {
            "ok": False,
            "error": {
                "class": "PdfLimitExceeded",
                "reason": Reason(
                    code=CODE_LIMIT,
                    message="the PDF worker ran out of memory",
                    params={"pdf_error": "limit_exceeded", "limit": "memory_mb"},
                ).model_dump(mode="json"),
            },
        }
        blob = b""
    stdout.write(json.dumps(resp, ensure_ascii=True).encode() + b"\n")
    stdout.write(blob)
    stdout.flush()
    return 0


# Struct kept for PNG helpers in render.py (shared, deterministic).
def png_chunk(kind: bytes, body: bytes) -> bytes:
    import zlib

    return (
        struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    )


def with_limits(doc: PdfDoc, **changes: Any) -> PdfDoc:
    """A copy of ``doc`` with some limits changed (e.g. ``isolate=False`` in tests)."""
    return replace(doc, limits=replace(doc.limits, **changes))


if __name__ == "__main__":
    # Run the worker from the importable module, not from __main__, so that the operations that
    # textlayer and render register (and the error classes they raise) are the same objects.
    if sys.argv[1:] == ["--worker"]:
        from desk.pdf import ingest as _module

        sys.exit(_module._worker_main())
    sys.exit("usage: python -m desk.pdf.ingest --worker")
