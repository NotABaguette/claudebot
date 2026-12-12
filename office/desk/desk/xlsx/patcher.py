"""X2 surgical patcher: apply resolved cell writes to an .xlsx/.xlsm package without rebuilding it.

Safety model (DESIGN.md section 4, rule 3):

* Only these parts can change: the worksheet parts that hold a written cell (only the touched ``<c>``
  and ``<row>`` elements and the ``<dimension>`` ref), the shared-strings part (new ``<si>`` entries are
  appended; existing entries are never renumbered or edited), the table parts of tables that grow,
  and the workbook part (``fullCalcOnLoad="1"`` on ``<calcPr>``).
* Every other zip member is copied as the original raw record (local header, compressed bytes, data
  descriptor), in the original order, with its central-directory record unchanged except the offset.
* Changes are made by splicing bytes, never by re-serialising a part. Each spliced part is re-parsed and
  compared with the original: every untouched cell and row must be byte-identical, every touched cell
  must decode to the intended value. Any mismatch refuses the whole patch.
* A refused operation raises ``PatchRefused`` and nothing is written (the output is written to a
  temporary file next to ``dst`` and renamed into place only after every check passed).
* Formulas of appended rows are written one per cell (never shared): LibreOffice reads a shared formula
  that holds an external-workbook reference as ``#REF!``. They carry no cached value; the workbook is
  marked for full recalculation on load and ``inject_cached_values`` fills values later (C4).
* ``calcChain.xml`` is left byte-identical: the patcher never removes or adds a formula on an existing
  cell, so every chain entry still names a formula cell; new formula cells are absent from the chain,
  which Excel accepts and fixes on its full recalculation.

Hardening: zip64, encryption, multi-disk archives, overlapping or duplicate members, unsafe member
names, unknown compression methods and oversized parts are refused; every XML part is scanned for a
DOCTYPE (entity bombs) before anything is parsed, and lxml runs without entity resolution or network.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import itertools
import os
import posixpath
import re
import struct
import tempfile
import zlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from lxml import etree
from openpyxl.formula.tokenizer import Token, Tokenizer
from openpyxl.formula.translate import Translator
from pydantic import TypeAdapter

from desk.interfaces import PatchRefused
from desk.types import (
    AppendRowOp,
    BoolValue,
    CellAddress,
    CellValue,
    DateCellValue,
    EmptyValue,
    ErrorValue,
    NumberValue,
    PatchReport,
    Reason,
    ReasonCode,
    ResolvedOp,
    TextValue,
    WriteCellOp,
)

__all__ = ["LIMITS", "SurgicalPatcher", "apply_cell_ops", "inject_cached_values"]

# ---------------------------------------------------------------------------
# Limits and namespaces
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Limits:
    max_file_bytes: int = 512 * 1024 * 1024
    max_members: int = 10_000
    max_part_bytes: int = 256 * 1024 * 1024
    max_total_uncompressed: int = 4 * 1024 * 1024 * 1024


LIMITS = Limits()

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
OFFICE_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
REL_OFFICE_DOCUMENT = OFFICE_REL_NS + "/officeDocument"
REL_WORKSHEET = OFFICE_REL_NS + "/worksheet"
REL_SHARED_STRINGS = OFFICE_REL_NS + "/sharedStrings"
REL_STYLES = OFFICE_REL_NS + "/styles"
REL_TABLE = OFFICE_REL_NS + "/table"
REL_PIVOT = OFFICE_REL_NS + "/pivotTable"

_N = "{" + MAIN_NS + "}"
_R = "{" + OFFICE_REL_NS + "}"

MAX_ROW = 1_048_576
MAX_COL = 16_384

_XML_PARSER = etree.XMLParser(
    resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False, huge_tree=False
)

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


def _refuse(
    code: ReasonCode,
    message: str,
    *,
    op_index: int | None = None,
    row_offset: int | None = None,
    sheet: str | None = None,
    cell: str | None = None,
    **params: Any,
) -> PatchRefused:
    address = None
    if sheet is not None and cell is not None:
        try:
            address = CellAddress(sheet=sheet, cell=cell)
        except Exception:
            address = None
    clean = {k: v for k, v in params.items() if v is None or isinstance(v, str | int | float | bool)}
    return PatchRefused(
        Reason(
            code=code,
            message=message[:2000],
            params=clean,
            op_index=op_index,
            row_offset=row_offset,
            address=address,
        )
    )


def _fail(message: str, **params: Any) -> PatchRefused:
    return _refuse(ReasonCode.patch_failed, message, **params)


# ---------------------------------------------------------------------------
# Cell references
# ---------------------------------------------------------------------------

_REF_RE = re.compile(r"^\$?([A-Z]{1,3})\$?([1-9][0-9]{0,6})$")


def _col_to_idx(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def _idx_to_col(n: int) -> str:
    out = ""
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _parse_ref(ref: str) -> tuple[int, int]:
    m = _REF_RE.match(ref)
    if not m:
        raise ValueError(ref)
    col, row = _col_to_idx(m.group(1)), int(m.group(2))
    if col > MAX_COL or row > MAX_ROW:
        raise ValueError(ref)
    return col, row


def _ref(col: int, row: int) -> str:
    return f"{_idx_to_col(col)}{row}"


@dataclass(frozen=True)
class _Range:
    c1: int
    r1: int
    c2: int
    r2: int

    @staticmethod
    def parse(text: str) -> _Range:
        parts = text.strip().split(":")
        if len(parts) == 1:
            c, r = _parse_ref(parts[0])
            return _Range(c, r, c, r)
        if len(parts) != 2:
            raise ValueError(text)
        a, b = _parse_ref(parts[0]), _parse_ref(parts[1])
        return _Range(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))

    def contains(self, col: int, row: int) -> bool:
        return self.c1 <= col <= self.c2 and self.r1 <= row <= self.r2

    def intersects_row(self, row: int, c1: int = 1, c2: int = MAX_COL) -> bool:
        return self.r1 <= row <= self.r2 and not (self.c2 < c1 or self.c1 > c2)

    def text(self) -> str:
        a, b = _ref(self.c1, self.r1), _ref(self.c2, self.r2)
        return a if a == b else f"{a}:{b}"


# ---------------------------------------------------------------------------
# Zip layer: raw member records, copied verbatim
# ---------------------------------------------------------------------------

_LOCAL = struct.Struct("<4s5H3L2H")
_CENTRAL = struct.Struct("<4s6H3L5H2L")
_EOCD = struct.Struct("<4s4H2LH")


@dataclass
class _Member:
    name: str
    raw_name: bytes
    flags: int
    method: int
    crc: int
    csize: int
    usize: int
    local_offset: int
    data_offset: int
    record_end: int
    local_fixed: tuple[Any, ...]
    local_extra: bytes
    central: bytes


def _safe_member_name(name: str) -> bool:
    if not name or len(name) > 1024 or name.startswith("/") or "\\" in name or "\x00" in name:
        return False
    if re.match(r"^[A-Za-z]:", name):
        return False
    segments = name.split("/")
    if name.endswith("/"):
        segments = segments[:-1]
    return all(seg not in ("", ".", "..") for seg in segments)


class _Zip:
    """A zip archive parsed strictly from its central directory; members are read with size bounds."""

    def __init__(self, data: bytes, limits: Limits = LIMITS) -> None:
        self.data = data
        self.limits = limits
        self.members: list[_Member] = []  # central-directory order
        self.by_name: dict[str, _Member] = {}
        self._parse()

    def _parse(self) -> None:
        data = self.data
        eocd = data.rfind(b"PK\x05\x06", max(0, len(data) - 65_557))
        if eocd < 0 or len(data) - eocd < _EOCD.size:
            raise _fail("not a zip archive (no end of central directory)")
        sig, disk, cd_disk, n_disk, n_total, cd_size, cd_offset, comment_len = _EOCD.unpack_from(data, eocd)
        if eocd + _EOCD.size + comment_len != len(data):
            raise _fail("zip has trailing data after the end of central directory")
        if eocd >= 20 and data[eocd - 20 : eocd - 16] == b"PK\x06\x07":
            raise _fail("zip64 archives are not supported")
        if disk or cd_disk or n_disk != n_total:
            raise _fail("multi-disk zip archives are not supported")
        if 0xFFFF in (n_disk, n_total) or 0xFFFFFFFF in (cd_size, cd_offset):
            raise _fail("zip64 archives are not supported")
        if cd_offset + cd_size != eocd:
            raise _fail("zip central directory is not where the end record says")
        if n_total > self.limits.max_members:
            raise _fail("zip has too many members", members=n_total)
        self.eocd_offset = eocd
        pos = cd_offset
        seen: set[str] = set()
        total = 0
        for _ in range(n_total):
            if pos + _CENTRAL.size > eocd:
                raise _fail("zip central directory is truncated")
            fields = _CENTRAL.unpack_from(data, pos)
            (sig, _made, _need, flags, method, _t, _d, crc, csize, usize, n, m, k, dsk, _ia, _ea, off) = (
                fields
            )
            if sig != b"PK\x01\x02":
                raise _fail("bad zip central directory record")
            end = pos + _CENTRAL.size + n + m + k
            if end > eocd:
                raise _fail("zip central directory is truncated")
            raw_name = data[pos + _CENTRAL.size : pos + _CENTRAL.size + n]
            central = data[pos:end]
            pos = end
            if flags & 0x1 or flags & 0x40 or flags & 0x2000:
                raise _fail("encrypted zip members are not supported")
            if method not in (0, 8):
                raise _fail("unsupported zip compression method", method=method)
            if dsk != 0 or 0xFFFFFFFF in (csize, usize, off):
                raise _fail("zip64 members are not supported")
            name = raw_name.decode("utf-8" if flags & 0x800 else "cp437")
            if not _safe_member_name(name):
                raise _fail("unsafe zip member name", member=name[:200])
            folded = name.casefold()
            if folded in seen:
                raise _fail("duplicate zip member name", member=name[:200])
            seen.add(folded)
            total += usize
            if total > self.limits.max_total_uncompressed:
                raise _fail("zip declares too much uncompressed data")
            # local header
            if off + _LOCAL.size > cd_offset:
                raise _fail("zip local header outside the archive", member=name[:200])
            lf = _LOCAL.unpack_from(data, off)
            if lf[0] != b"PK\x03\x04":
                raise _fail("bad zip local header", member=name[:200])
            ln, lm = lf[9], lf[10]
            if data[off + _LOCAL.size : off + _LOCAL.size + ln] != raw_name:
                raise _fail("zip local and central names differ", member=name[:200])
            if lf[2] != flags or lf[3] != method:
                raise _fail("zip local and central headers disagree", member=name[:200])
            local_extra = data[off + _LOCAL.size + ln : off + _LOCAL.size + ln + lm]
            data_offset = off + _LOCAL.size + ln + lm
            data_end = data_offset + csize
            if flags & 0x8:
                dd = 16 if data[data_end : data_end + 4] == b"PK\x07\x08" else 12
                dd_fields = data[data_end + (4 if dd == 16 else 0) : data_end + dd]
                if len(dd_fields) != 12 or struct.unpack("<3L", dd_fields) != (crc, csize, usize):
                    raise _fail("zip data descriptor disagrees with the central directory", member=name)
                record_end = data_end + dd
            else:
                if (lf[6], lf[7], lf[8]) != (crc, csize, usize):
                    raise _fail("zip local and central sizes disagree", member=name[:200])
                record_end = data_end
            if record_end > cd_offset:
                raise _fail("zip member data overruns the central directory", member=name[:200])
            member = _Member(
                name=name,
                raw_name=raw_name,
                flags=flags,
                method=method,
                crc=crc,
                csize=csize,
                usize=usize,
                local_offset=off,
                data_offset=data_offset,
                record_end=record_end,
                local_fixed=lf,
                local_extra=local_extra,
                central=central,
            )
            self.members.append(member)
            self.by_name[name] = member
        if pos != eocd:
            raise _fail("zip central directory size mismatch")
        spans = sorted((m.local_offset, m.record_end) for m in self.members)
        for (_a0, a1), (b0, _b1) in itertools.pairwise(spans):
            if b0 < a1:
                raise _fail("overlapping zip members")
        self.order = sorted(self.members, key=lambda m: m.local_offset)

    def names(self) -> list[str]:
        return [m.name for m in self.order]

    def read(self, name: str) -> bytes:
        m = self.by_name.get(name)
        if m is None:
            raise _fail("package part missing", part=name)
        if m.usize > self.limits.max_part_bytes:
            raise _fail("package part too large", part=name, size=m.usize)
        comp = self.data[m.data_offset : m.data_offset + m.csize]
        if m.method == 0:
            out = comp
        else:
            d = zlib.decompressobj(-15)
            try:
                out = d.decompress(comp, self.limits.max_part_bytes + 1)
            except zlib.error as exc:
                raise _fail("corrupt deflate data", part=name) from exc
            if not d.eof or d.unconsumed_tail:
                raise _fail("deflate stream longer than declared", part=name)
        if len(out) != m.usize or zlib.crc32(out) != m.crc:
            raise _fail("zip member size or CRC mismatch", part=name)
        return out

    def write(self, replacements: Mapping[str, bytes]) -> bytes:
        out = bytearray()
        new_offset: dict[str, int] = {}
        replaced: dict[str, tuple[int, int, int, int]] = {}
        for m in self.order:
            new_offset[m.name] = len(out)
            if m.name in replacements:
                payload = replacements[m.name]
                crc = zlib.crc32(payload)
                if m.method == 8:
                    c = zlib.compressobj(6, zlib.DEFLATED, -15)
                    comp = c.compress(payload) + c.flush()
                else:
                    comp = payload
                if len(comp) >= 0xFFFFFFFF or len(payload) >= 0xFFFFFFFF:
                    raise _fail("patched part too large for a zip32 archive", part=m.name)
                flags = m.flags & ~0x8
                lf = m.local_fixed
                out += _LOCAL.pack(
                    b"PK\x03\x04",
                    lf[1],
                    flags,
                    m.method,
                    lf[4],
                    lf[5],
                    crc,
                    len(comp),
                    len(payload),
                    len(m.raw_name),
                    len(m.local_extra),
                )
                out += m.raw_name + m.local_extra + comp
                replaced[m.name] = (flags, crc, len(comp), len(payload))
            else:
                out += self.data[m.local_offset : m.record_end]
        cd_start = len(out)
        for m in self.members:
            rec = bytearray(m.central)
            struct.pack_into("<L", rec, 42, new_offset[m.name])
            if m.name in replaced:
                flags, crc, csize, usize = replaced[m.name]
                struct.pack_into("<H", rec, 8, flags)
                struct.pack_into("<3L", rec, 16, crc, csize, usize)
            out += rec
        cd_size = len(out) - cd_start
        if len(out) >= 0xFFFFFFFF:
            raise _fail("patched archive too large for zip32")
        eocd = bytearray(self.data[self.eocd_offset :])
        struct.pack_into("<2L", eocd, 12, cd_size, cd_start)
        out += eocd
        return bytes(out)


# ---------------------------------------------------------------------------
# XML helpers
# ---------------------------------------------------------------------------

_ATTR = rb"""(?:\s+[A-Za-z_][\w.\-]*(?::[A-Za-z_][\w.\-]*)?\s*=\s*(?:"[^"]*"|'[^']*'))"""
_ATTR_ITER = re.compile(rb"""\s+([A-Za-z_][\w.\-]*(?::[A-Za-z_][\w.\-]*)?)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_XML_DECL = re.compile(rb"""^(?:\xef\xbb\xbf)?<\?xml[^>]*encoding\s*=\s*["']([^"']+)["']""")


def _scan_doctype(name: str, raw: bytes) -> None:
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise _fail("XML part has a DOCTYPE or entity declaration; refused", part=name)


def _check_xml_bytes(name: str, raw: bytes) -> None:
    _scan_doctype(name, raw)
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise _fail("XML part is not UTF-8", part=name)
    m = _XML_DECL.match(raw[:200])
    if m and m.group(1).decode("ascii", "replace").lower().replace("_", "-") not in ("utf-8", "utf8"):
        raise _fail("XML part is not UTF-8", part=name)


def _parse_xml(name: str, raw: bytes) -> Any:
    _check_xml_bytes(name, raw)
    try:
        return etree.fromstring(raw, _XML_PARSER)
    except etree.XMLSyntaxError as exc:
        raise _fail("XML part is not well formed", part=name) from exc


def _attrs(blob: bytes) -> list[tuple[bytes, bytes, bytes]]:
    """(name, value, raw segment) for each attribute in a start-tag attribute string."""
    out = []
    for m in _ATTR_ITER.finditer(blob):
        value = m.group(2) if m.group(2) is not None else m.group(3)
        out.append((m.group(1), value, m.group(0)))
    return out


def _unescape_attr(v: bytes) -> str:
    s = v.decode("utf-8")
    if "&" not in s:
        return s
    return (
        s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'")
    ).replace("&amp;", "&")


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _prefix_of(root: Any) -> bytes:
    if root.prefix:
        return root.prefix.encode("ascii") + b":"
    return b""


def _c14n(el: Any) -> bytes:
    return etree.tostring(el, method="c14n")


_XESC_RE = re.compile(r"_(x[0-9A-Fa-f]{4})_")


def _encode_ooxml_text(s: str) -> str:
    """Escape text for a <t> element: OOXML _xHHHH_ escapes for characters XML cannot carry."""
    try:
        s.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("text holds an unpaired surrogate") from exc
    s = _XESC_RE.sub(r"_x005F_\1_", s)
    out = []
    for ch in s:
        o = ord(ch)
        if ch in "\t\n":
            out.append(ch)
        elif o < 0x20:
            out.append(f"_x{o:04X}_")
        elif o in (0xFFFE, 0xFFFF):
            raise ValueError("text holds a non-character")
        else:
            out.append(ch)
    return _esc("".join(out))


_XDEC_RE = re.compile(r"_x([0-9A-Fa-f]{4})_")


def _decode_ooxml_text(s: str) -> str:
    return _XDEC_RE.sub(lambda m: chr(int(m.group(1), 16)), s)


def _t_element(prefix: bytes, text: str) -> bytes:
    enc = _encode_ooxml_text(text).encode("utf-8")
    preserve = text != text.strip(" \t\n\r") or "\n" in text or "\t" in text or "\r" in text
    space = b' xml:space="preserve"' if preserve else b""
    return b"<" + prefix + b"t" + space + b">" + enc + b"</" + prefix + b"t>"


def _plain_text_of(el: Any) -> str | None:
    """Text of an <si>/<is> holding exactly one <t> (no runs, no phonetics); else None."""
    kids = list(el)
    if len(kids) != 1 or etree.QName(kids[0]).localname != "t" or len(kids[0]):
        return None
    return _decode_ooxml_text(kids[0].text or "")


def _rich_text_of(el: Any) -> str:
    parts = []
    for t in el.iter(_N + "t"):
        parent = t.getparent()
        if parent is not None and etree.QName(parent).localname == "rPh":
            continue
        parts.append(t.text or "")
    return _decode_ooxml_text("".join(parts))


# ---------------------------------------------------------------------------
# Number formats and values
# ---------------------------------------------------------------------------

_BUILTIN_DATE_FMTS = set(range(14, 23)) | set(range(27, 37)) | set(range(45, 48)) | set(range(50, 59))


def _is_date_format(num_fmt_id: int, code: str | None) -> bool:
    if code is None:
        return num_fmt_id in _BUILTIN_DATE_FMTS
    s = re.sub(r'"[^"]*"', "", code)
    s = re.sub(r"\\.", "", s)
    s = re.sub(r"\[(?:h+|m+|s+)\]", "h", s, flags=re.I)
    s = re.sub(r"\[[^\]]*\]", "", s)
    s = s.split(";")[0]
    s = re.sub(r"(?i)general", "", s)
    return bool(re.search(r"[dmyhs]", s, flags=re.I))


def _number_text(d: Decimal) -> str:
    if not d.is_finite():
        raise ValueError("number is not finite")
    if d == 0:
        return "0"
    t = d.normalize()
    if len(t.as_tuple().digits) > 15:
        raise ValueError("more than 15 significant digits cannot be stored exactly")
    if abs(t) >= Decimal("1e308") or abs(t) < Decimal("1e-300"):
        raise ValueError("number outside the range a spreadsheet can store")
    if -10 <= t.adjusted() <= 15:
        s = format(t, "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return s
    return repr(float(t)).upper().replace("E+", "E")


def _date_serial(v: DateCellValue, date1904: bool) -> str:
    text = v.value
    try:
        if "T" in text:
            moment = dt.datetime.fromisoformat(text)
        else:
            moment = dt.datetime.combine(dt.date.fromisoformat(text), dt.time())
    except ValueError as exc:
        raise ValueError(f"not a valid ISO date: {text}") from exc
    day = moment.date()
    secs = Decimal(moment.hour * 3600 + moment.minute * 60 + moment.second) + Decimal(
        moment.microsecond
    ) / Decimal(1_000_000)
    if date1904:
        days = (day - dt.date(1904, 1, 1)).days
        if days < 0:
            raise ValueError("date before 1904-01-01 in a 1904-date-system workbook")
    else:
        if day < dt.date(1900, 1, 1):
            raise ValueError("date before 1900-01-01")
        days = (day - dt.date(1899, 12, 31)).days
        if day >= dt.date(1900, 3, 1):
            days += 1  # Excel's 1900 leap-year bug
    text_out = str(days) if secs == 0 else repr(float(Decimal(days) + secs / Decimal(86400)))
    if v.serial is not None and abs(Decimal(text_out) - Decimal(v.serial)) > Decimal("1e-9"):
        raise ValueError(f"serial {v.serial} disagrees with date {text}")
    return text_out


# ---------------------------------------------------------------------------
# Package context
# ---------------------------------------------------------------------------


def _rels_path(part: str) -> str:
    d, b = posixpath.split(part)
    return posixpath.join(d, "_rels", b + ".rels")


def _resolve_target(source_part: str, target: str) -> str:
    path = target[1:] if target.startswith("/") else posixpath.join(posixpath.dirname(source_part), target)
    norm = posixpath.normpath(path)
    if norm.startswith("../") or norm == ".." or norm.startswith("/") or not _safe_member_name(norm):
        raise _fail("relationship target escapes the package", target=target[:200])
    return norm


@dataclass
class _Rel:
    id: str
    type: str
    target: str
    external: bool


@dataclass
class _Styles:
    xf_numfmt: list[int]
    xf_locked: list[bool]
    numfmt_codes: dict[int, str]

    def is_date(self, s: int) -> bool:
        if s < 0 or s >= len(self.xf_numfmt):
            return False
        fid = self.xf_numfmt[s]
        return _is_date_format(fid, self.numfmt_codes.get(fid))

    def locked(self, s: int) -> bool:
        if s < 0 or s >= len(self.xf_locked):
            return True
        return self.xf_locked[s]


class _Package:
    def __init__(self, path: Path, limits: Limits = LIMITS) -> None:
        size = path.stat().st_size
        if size > limits.max_file_bytes:
            raise _fail("workbook file too large", size=size)
        self.src_bytes = path.read_bytes()
        self.zip = _Zip(self.src_bytes, limits)
        self._cache: dict[str, bytes] = {}
        # Every XML part is scanned for DOCTYPE/entity declarations before anything is parsed.
        for name in self.zip.names():
            if name.endswith((".xml", ".rels", ".vml")):
                _scan_doctype(name, self.zip.read(name))
        self._load_workbook()

    def read(self, name: str) -> bytes:
        if name not in self._cache:
            self._cache[name] = self.zip.read(name)
        return self._cache[name]

    def has(self, name: str) -> bool:
        return name in self.zip.by_name

    def rels(self, part: str) -> list[_Rel]:
        rp = _rels_path(part) if part else "_rels/.rels"
        if not self.has(rp):
            return []
        root = _parse_xml(rp, self.read(rp))
        out = []
        for el in root:
            if etree.QName(el).localname != "Relationship":
                continue
            external = (el.get("TargetMode") or "").lower() == "external"
            target = el.get("Target") or ""
            out.append(
                _Rel(
                    id=el.get("Id") or "",
                    type=el.get("Type") or "",
                    target=target if external else _resolve_target(part, target),
                    external=external,
                )
            )
        return out

    def _load_workbook(self) -> None:
        office = [r for r in self.rels("") if r.type == REL_OFFICE_DOCUMENT and not r.external]
        if len(office) != 1:
            raise _fail("package has no single officeDocument relationship (strict OOXML is not supported)")
        self.wb_part = office[0].target
        self.wb_raw = self.read(self.wb_part)
        root = _parse_xml(self.wb_part, self.wb_raw)
        if etree.QName(root).namespace != MAIN_NS or etree.QName(root).localname != "workbook":
            raise _fail("workbook part is not a transitional SpreadsheetML workbook")
        self.wb_root = root
        self.wb_prefix = _prefix_of(root)
        pr = root.find(_N + "workbookPr")
        self.date1904 = pr is not None and (pr.get("date1904") or "").lower() in ("1", "true")
        rels = {r.id: r for r in self.rels(self.wb_part)}
        self.sheet_parts: dict[str, str] = {}
        self.other_sheets: set[str] = set()
        sheets = root.find(_N + "sheets")
        for sh in sheets if sheets is not None else []:
            name = sh.get("name")
            rid = sh.get(_R + "id")
            rel = rels.get(rid or "")
            if name is None or rel is None or rel.external:
                continue
            if rel.type == REL_WORKSHEET and self.has(rel.target):
                self.sheet_parts[name] = rel.target
            else:
                self.other_sheets.add(name)
        sst = [r for r in rels.values() if r.type == REL_SHARED_STRINGS and not r.external]
        self.sst_part = sst[0].target if sst and self.has(sst[0].target) else None
        st = [r for r in rels.values() if r.type == REL_STYLES and not r.external]
        self.styles = self._load_styles(st[0].target if st and self.has(st[0].target) else None)

    def _load_styles(self, part: str | None) -> _Styles:
        if part is None:
            return _Styles([0], [True], {})
        root = _parse_xml(part, self.read(part))
        codes: dict[int, str] = {}
        nf = root.find(_N + "numFmts")
        for el in nf if nf is not None else []:
            try:
                codes[int(el.get("numFmtId", "-1"))] = el.get("formatCode") or ""
            except ValueError:
                continue
        xf_numfmt, xf_locked = [], []
        cx = root.find(_N + "cellXfs")
        for xf in cx if cx is not None else []:
            try:
                xf_numfmt.append(int(xf.get("numFmtId", "0")))
            except ValueError:
                xf_numfmt.append(0)
            prot = xf.find(_N + "protection")
            locked = True
            if prot is not None and (prot.get("locked") or "1").lower() in ("0", "false"):
                locked = False
            xf_locked.append(locked)
        return _Styles(xf_numfmt or [0], xf_locked or [True], codes)


# ---------------------------------------------------------------------------
# Worksheet scanner: byte spans of every <row> and <c>, cross-checked against lxml
# ---------------------------------------------------------------------------


@dataclass
class _CellLoc:
    ref: str
    col: int
    row: int
    start: int
    end: int
    attr_blob: bytes
    inner: bytes
    self_closing: bool

    def attr(self, name: str) -> str | None:
        key = name.encode("ascii")
        for n, v, _seg in _attrs(self.attr_blob):
            if n == key:
                return _unescape_attr(v)
        return None


@dataclass
class _RowLoc:
    r: int
    start: int
    tag_end: int
    end: int
    attr_blob: bytes
    self_closing: bool
    close_start: int
    cells: list[_CellLoc] = field(default_factory=list)


@dataclass
class _TableInfo:
    part: str
    raw: bytes
    root: Any
    name: str
    display: str
    ref: _Range
    header_rows: int
    totals_rows: int
    calc_formulas: dict[int, str]  # absolute column -> calculatedColumnFormula text
    calc_array: set[int]


class _Sheet:
    def __init__(self, pkg: _Package, name: str, part: str) -> None:
        self.pkg = pkg
        self.name = name
        self.part = part
        self.raw = pkg.read(part)
        self.root = _parse_xml(part, self.raw)
        q = etree.QName(self.root)
        if q.namespace != MAIN_NS or q.localname != "worksheet":
            raise _fail("sheet part is not a SpreadsheetML worksheet", sheet=name)
        self.prefix = _prefix_of(self.root)
        self._scan()
        self._cross_check()
        self._collect()

    # -- scanning ----------------------------------------------------------
    def _scan(self) -> None:
        raw, p = self.raw, re.escape(self.prefix)
        sd = list(re.finditer(rb"<" + p + rb"sheetData(" + _ATTR + rb"*)\s*(/?)>", raw))
        if len(sd) != 1:
            raise _fail("worksheet has no single sheetData element", sheet=self.name)
        m = sd[0]
        self.sd_start, self.sd_open_end = m.start(), m.end()
        self.sd_self_closing = m.group(2) == b"/"
        self.rows: list[_RowLoc] = []
        if self.sd_self_closing:
            self.sd_close_start = self.sd_close_end = m.end()
            return
        close = re.compile(rb"</" + p + rb"sheetData\s*>").search(raw, m.end())
        if close is None:
            raise _fail("worksheet sheetData is not closed", sheet=self.name)
        self.sd_close_start, self.sd_close_end = close.start(), close.end()
        row_open = re.compile(rb"<" + p + rb"row(" + _ATTR + rb"*)\s*(/?)>")
        row_close = re.compile(rb"</" + p + rb"row\s*>")
        cell_open = re.compile(rb"<" + p + rb"c(" + _ATTR + rb"*)\s*(/?)>")
        cell_close = re.compile(rb"</" + p + rb"c\s*>")
        nested_cell = re.compile(rb"<" + p + rb"c[\s/>]")
        ws = re.compile(rb"\s*")
        pos, end = m.end(), close.start()
        last_row = 0
        while True:
            pos = ws.match(raw, pos).end()
            if pos >= end:
                break
            rm = row_open.match(raw, pos)
            if rm is None:
                raise _fail("unexpected content in sheetData", sheet=self.name, offset=pos)
            rattrs = {n: _unescape_attr(v) for n, v, _ in _attrs(rm.group(1))}
            if b"r" not in rattrs or not rattrs[b"r"].isdigit():
                raise _fail("row without a row number; refusing an ambiguous sheet", sheet=self.name)
            r = int(rattrs[b"r"])
            if r <= last_row or r > MAX_ROW:
                raise _fail("rows out of order", sheet=self.name, row=r)
            last_row = r
            if rm.group(2) == b"/":
                self.rows.append(_RowLoc(r, rm.start(), rm.end(), rm.end(), rm.group(1), True, rm.end()))
                pos = rm.end()
                continue
            row = _RowLoc(r, rm.start(), rm.end(), -1, rm.group(1), False, -1)
            pos = rm.end()
            last_col = 0
            while True:
                pos = ws.match(raw, pos).end()
                if pos >= end:
                    raise _fail("row is not closed", sheet=self.name, row=r)
                rc = row_close.match(raw, pos)
                if rc:
                    row.close_start, row.end = rc.start(), rc.end()
                    pos = rc.end()
                    break
                cm = cell_open.match(raw, pos)
                if cm is None:
                    raise _fail("unexpected content in a row", sheet=self.name, row=r)
                cattrs = {n: _unescape_attr(v) for n, v, _ in _attrs(cm.group(1))}
                ref = cattrs.get(b"r")
                if ref is None:
                    raise _fail(
                        "cell without a reference; refusing an ambiguous sheet", sheet=self.name, row=r
                    )
                try:
                    col, crow = _parse_ref(ref)
                except ValueError as exc:
                    raise _fail("bad cell reference", sheet=self.name, cell=ref[:20]) from exc
                if crow != r or col <= last_col:
                    raise _fail("cells out of order", sheet=self.name, cell=ref)
                last_col = col
                if cm.group(2) == b"/":
                    row.cells.append(_CellLoc(ref, col, r, cm.start(), cm.end(), cm.group(1), b"", True))
                    pos = cm.end()
                    continue
                cc = cell_close.search(raw, cm.end(), end)
                if cc is None:
                    raise _fail("cell is not closed", sheet=self.name, cell=ref)
                inner = raw[cm.end() : cc.start()]
                if nested_cell.search(inner) or b"<!--" in inner or b"<![CDATA[" in inner or b"<?" in inner:
                    raise _fail("cell content cannot be located safely", sheet=self.name, cell=ref)
                row.cells.append(_CellLoc(ref, col, r, cm.start(), cc.end(), cm.group(1), inner, False))
                pos = cc.end()
            self.rows.append(row)
        self.row_by_r = {row.r: row for row in self.rows}
        self.cell_by_ref = {c.ref: c for row in self.rows for c in row.cells}

    def _cross_check(self) -> None:
        sd = self.root.find(_N + "sheetData")
        parsed = []
        for row in sd if sd is not None else []:
            if etree.QName(row).localname != "row":
                raise _fail("unexpected element in sheetData", sheet=self.name)
            refs = []
            for c in row:
                if etree.QName(c).localname != "c":
                    raise _fail("unexpected element in a row", sheet=self.name)
                refs.append((c.get("r") or "").replace("$", ""))
            parsed.append((int(row.get("r", "0")), refs))
        scanned = [(row.r, [c.ref.replace("$", "") for c in row.cells]) for row in self.rows]
        if parsed != scanned:
            raise _fail("sheet scan disagrees with the XML parser; refusing", sheet=self.name)
        self._el_cache: dict[str, Any] = {}

    def elements(self, refs: Iterable[str]) -> dict[str, Any]:
        """Parsed <c> elements for the given refs (one pass over the needed rows; nothing cached in bulk)."""
        want = {r.replace("$", "") for r in refs} - set(self._el_cache)
        if want:
            rows = {_parse_ref(r)[1] for r in want}
            sd = self.root.find(_N + "sheetData")
            for row in sd if sd is not None else []:
                if int(row.get("r", "0")) in rows:
                    for c in row:
                        ref = (c.get("r") or "").replace("$", "")
                        if ref in want:
                            self._el_cache[ref] = c
        return {r: self._el_cache[r] for r in (x.replace("$", "") for x in refs) if r in self._el_cache}

    # -- structure ---------------------------------------------------------
    def _collect(self) -> None:
        ns = _N
        root = self.root
        self.merges: list[_Range] = []
        mc = root.find(ns + "mergeCells")
        for el in mc if mc is not None else []:
            try:
                self.merges.append(_Range.parse(el.get("ref", "")))
            except ValueError as exc:
                raise _fail("bad merged range", sheet=self.name) from exc
        prot = root.find(ns + "sheetProtection")
        self.protected = prot is not None and (prot.get("sheet") or "").lower() in ("1", "true")
        self.cols: list[tuple[int, int, int]] = []
        cols = root.find(ns + "cols")
        for el in cols if cols is not None else []:
            try:
                self.cols.append(
                    (int(el.get("min", "0")), int(el.get("max", "0")), int(el.get("style", "0")))
                )
            except ValueError:
                continue
        self.dimension = root.find(ns + "dimension")
        # array / data-table formula ranges and shared formula masters
        self.block_ranges: list[_Range] = []
        self.shared: dict[str, tuple[str, str]] = {}  # si -> (master ref, text)
        sd = root.find(ns + "sheetData")
        for f in sd.iter(ns + "f") if sd is not None else []:
            c = f.getparent()
            ref = (c.get("r") or "").replace("$", "")
            t = f.get("t") or "normal"
            if t in ("array", "dataTable"):
                try:
                    self.block_ranges.append(_Range.parse(f.get("ref") or ref))
                except ValueError as exc:
                    raise _fail("bad array formula range", sheet=self.name) from exc
            elif t == "shared" and f.get("ref") is not None and f.get("si") is not None:
                self.shared[f.get("si")] = (ref, f.text or "")
        # tables and pivot tables
        self.tables: list[_TableInfo] = []
        self.pivots: list[_Range] = []
        rels = {r.id: r for r in self.pkg.rels(self.part)}
        tp = root.find(ns + "tableParts")
        for el in tp if tp is not None else []:
            rel = rels.get(el.get(_R + "id") or "")
            if rel is None or rel.external or rel.type != REL_TABLE or not self.pkg.has(rel.target):
                raise _fail("table part cannot be resolved", sheet=self.name)
            self.tables.append(self._load_table(rel.target))
        for rel in rels.values():
            if rel.type == REL_PIVOT and not rel.external and self.pkg.has(rel.target):
                proot = _parse_xml(rel.target, self.pkg.read(rel.target))
                loc = proot.find(ns + "location")
                if loc is not None and loc.get("ref"):
                    try:
                        self.pivots.append(_Range.parse(loc.get("ref")))
                    except ValueError as exc:
                        raise _fail("bad pivot table location", sheet=self.name) from exc

    def _load_table(self, part: str) -> _TableInfo:
        ns = _N
        raw = self.pkg.read(part)
        root = _parse_xml(part, raw)
        try:
            ref = _Range.parse(root.get("ref", ""))
        except ValueError as exc:
            raise _fail("bad table reference", part=part) from exc
        calc: dict[int, str] = {}
        calc_array: set[int] = set()
        cols = root.find(ns + "tableColumns")
        for i, tc in enumerate(cols if cols is not None else []):
            ccf = tc.find(ns + "calculatedColumnFormula")
            if ccf is not None:
                calc[ref.c1 + i] = ccf.text or ""
                if (ccf.get("array") or "").lower() in ("1", "true"):
                    calc_array.add(ref.c1 + i)
        return _TableInfo(
            part=part,
            raw=raw,
            root=root,
            name=root.get("name") or "",
            display=root.get("displayName") or "",
            ref=ref,
            header_rows=int(root.get("headerRowCount", "1")),
            totals_rows=int(root.get("totalsRowCount", "0")),
            calc_formulas=calc,
            calc_array=calc_array,
        )

    # -- helpers -----------------------------------------------------------
    def col_style(self, col: int) -> int:
        for lo, hi, style in self.cols:
            if lo <= col <= hi:
                return style
        return 0

    def default_style(self, col: int, row: int) -> int:
        rl = self.row_by_r.get(row)
        if rl is not None:
            ra = {n: _unescape_attr(v) for n, v, _ in _attrs(rl.attr_blob)}
            if ra.get(b"customFormat", "0").lower() in ("1", "true") and ra.get(b"s", "").isdigit():
                return int(ra[b"s"])
        return self.col_style(col)

    def formula_of(self, cell: _CellLoc) -> tuple[str, str] | None:
        """(kind, formula text as written for this cell) of a formula cell; shared formulas expanded."""
        el = self.elements([cell.ref]).get(cell.ref.replace("$", ""))
        if el is None:
            return None
        f = el.find(_N + "f")
        if f is None:
            return None
        t = f.get("t") or "normal"
        if t == "shared":
            si = f.get("si")
            if si not in self.shared:
                raise _fail("shared formula without a master", sheet=self.name, cell=cell.ref)
            master_ref, text = self.shared[si]
            if master_ref == cell.ref.replace("$", ""):
                return ("normal", text)
            return ("normal", _translate(text, master_ref, cell.ref.replace("$", "")))
        return (t, f.text or "")


# ---------------------------------------------------------------------------
# Formula translation (fill down in relative form)
# ---------------------------------------------------------------------------

_STRUCTURED = re.compile(r"^(?:'[^']*'!|[A-Za-z_\\][\w.\\]*!)?[A-Za-z_\\][\w.\\]*\[")
_CELL_IN_RANGE = re.compile(r"\$?[A-Za-z]{1,3}\$?([0-9]+)")
_ROWS_RANGE = re.compile(r"^\$?([0-9]+):\$?([0-9]+)$")


def _translate(text: str, origin: str, dest: str) -> str:
    oc, orow = _parse_ref(origin)
    dc, drow = _parse_ref(dest)
    if oc != dc:
        raise _fail("formula fill-down must stay in its column")
    rdelta = drow - orow
    try:
        tok = Tokenizer("=" + text)
    except Exception as exc:
        raise _fail("formula cannot be tokenized", formula=text[:200]) from exc
    out = ["="]
    for token in tok.items:
        if (
            token.type == Token.OPERAND
            and token.subtype == Token.RANGE
            and not _STRUCTURED.match(token.value)
        ):
            moved = Translator.translate_range(token.value, rdelta, 0)
            local = moved.rsplit("!", 1)[-1]
            rows = _ROWS_RANGE.match(local)
            nums = (
                [int(x) for x in rows.groups()] if rows else [int(x) for x in _CELL_IN_RANGE.findall(local)]
            )
            if any(n < 1 or n > MAX_ROW for n in nums):
                raise _fail("filled-down formula would reference beyond the sheet", formula=text[:200])
            out.append(moved)
        else:
            out.append(token.value)
    return "".join(out)[1:]


def _norm_formula(text: str) -> str:
    return re.sub(r"\s+", "", text)


# ---------------------------------------------------------------------------
# Shared strings
# ---------------------------------------------------------------------------


class _SharedStrings:
    def __init__(self, part: str, raw: bytes) -> None:
        self.part = part
        self.raw = raw
        self.root = _parse_xml(part, raw)
        if etree.QName(self.root).namespace != MAIN_NS:
            raise _fail("shared strings part is not SpreadsheetML")
        if self.root.find(_N + "extLst") is not None:
            raise _fail("shared strings part has an extension list; appending is not supported")
        self.prefix = _prefix_of(self.root)
        self.items = [el for el in self.root if etree.QName(el).localname == "si"]
        self.base = len(self.items)
        self.lookup: dict[str, int] = {}
        for i, el in enumerate(self.items):
            text = _plain_text_of(el)
            if text is not None and text not in self.lookup:
                self.lookup[text] = i
        self.added: list[str] = []
        self.ref_delta = 0

    def index_for(self, text: str) -> int:
        if text in self.lookup:
            return self.lookup[text]
        idx = self.base + len(self.added)
        self.added.append(text)
        self.lookup[text] = idx
        return idx

    def text_at(self, idx: int) -> str | None:
        if 0 <= idx < self.base:
            return _rich_text_of(self.items[idx])
        if self.base <= idx < self.base + len(self.added):
            return self.added[idx - self.base]
        return None

    def render(self) -> bytes | None:
        """New part bytes, or None when nothing was appended (reused entries leave the part untouched)."""
        if not self.added:
            return None
        raw, p = self.raw, re.escape(self.prefix)
        m = re.compile(rb"<" + p + rb"sst(" + _ATTR + rb"*)\s*(/?)>").search(raw)
        if m is None:
            raise _fail("shared strings root not found")
        blob = m.group(1)
        new_blob = blob
        for name, delta in ((b"uniqueCount", len(self.added)), (b"count", self.ref_delta)):
            for n, v, seg in _attrs(blob):
                if n == name and v.decode().isdigit():
                    value = max(0, int(v) + delta)
                    new_seg = seg[: seg.index(b"=")] + b'="' + str(value).encode() + b'"'
                    new_blob = new_blob.replace(seg, new_seg, 1)
        items = b"".join(
            b"<" + self.prefix + b"si>" + _t_element(self.prefix, t) + b"</" + self.prefix + b"si>"
            for t in self.added
        )
        if m.group(2) == b"/":
            tag = b"<" + self.prefix + b"sst" + new_blob + b">"
            return raw[: m.start()] + tag + items + b"</" + self.prefix + b"sst>" + raw[m.end() :]
        close = raw.rfind(b"</" + self.prefix + b"sst")
        if close < m.end():
            raise _fail("shared strings root is not closed")
        head = raw[: m.start()] + b"<" + self.prefix + b"sst" + new_blob + b">"
        return head + raw[m.end() : close] + items + raw[close:]

    def verify(self, new_raw: bytes) -> None:
        root = _parse_xml(self.part, new_raw)
        items = [el for el in root if etree.QName(el).localname == "si"]
        if len(items) != self.base + len(self.added):
            raise _fail("shared strings verification failed: wrong entry count")
        for old, new in zip(self.items, items[: self.base], strict=True):
            if _c14n(old) != _c14n(new):
                raise _fail("shared strings verification failed: an existing entry changed")
        for text, el in zip(self.added, items[self.base :], strict=True):
            if _plain_text_of(el) != text:
                raise _fail("shared strings verification failed: appended entry does not read back")


# ---------------------------------------------------------------------------
# Planned cell content
# ---------------------------------------------------------------------------


@dataclass
class _Planned:
    """What a touched cell must contain after the patch."""

    kind: str  # "value" | "formula" | "styled_empty"
    value: CellValue | None = None
    formula: str | None = None
    xml_t: str | None = None
    xml_inner: bytes = b""
    sst_index: int | None = None


def _value_xml(
    value: CellValue,
    *,
    prefix: bytes,
    sst: _SharedStrings | None,
    style: int,
    styles: _Styles,
    date1904: bool,
) -> tuple[str | None, bytes, int | None]:
    """(t attribute, inner XML, shared-string index) for a typed value. Raises ValueError/TypeError."""
    p = prefix
    if isinstance(value, EmptyValue):
        return None, b"", None
    if isinstance(value, NumberValue):
        return None, b"<" + p + b"v>" + _number_text(Decimal(value.value)).encode() + b"</" + p + b"v>", None
    if isinstance(value, BoolValue):
        return "b", b"<" + p + b"v>" + (b"1" if value.value else b"0") + b"</" + p + b"v>", None
    if isinstance(value, ErrorValue):
        return "e", b"<" + p + b"v>" + _esc(str(value.value.value)).encode() + b"</" + p + b"v>", None
    if isinstance(value, TextValue):
        _encode_ooxml_text(value.value)  # validates
        if sst is not None:
            idx = sst.index_for(value.value)
            return "s", b"<" + p + b"v>" + str(idx).encode() + b"</" + p + b"v>", idx
        return "inlineStr", b"<" + p + b"is>" + _t_element(p, value.value) + b"</" + p + b"is>", None
    if isinstance(value, DateCellValue):
        if not styles.is_date(style):
            raise TypeError("the cell's number format is not a date format; a serial would show as a number")
        return None, b"<" + p + b"v>" + _date_serial(value, date1904).encode() + b"</" + p + b"v>", None
    raise TypeError(f"unsupported value type {type(value).__name__}")


def _cell_bytes(prefix: bytes, attr_segments: Iterable[bytes], t: str | None, inner: bytes) -> bytes:
    head = b"<" + prefix + b"c" + b"".join(attr_segments)
    if t is not None:
        head += b' t="' + t.encode() + b'"'
    if not inner:
        return head + b"/>"
    return head + b">" + inner + b"</" + prefix + b"c>"


def _attr_seg(name: str, value: str) -> bytes:
    return b" " + name.encode() + b'="' + _esc(value).replace('"', "&quot;").encode() + b'"'


# ---------------------------------------------------------------------------
# Sheet editor
# ---------------------------------------------------------------------------

_ROW_ATTRS_COPIED = (
    b"s",
    b"customFormat",
    b"ht",
    b"customHeight",
    b"thickTop",
    b"thickBot",
    b"ph",
    b"x14ac:dyDescent",
)


@dataclass
class _NewRow:
    r: int
    attr_segments: list[bytes]
    cells: dict[int, tuple[int | None, _Planned]]  # col -> (style, planned)


class _SheetEditor:
    def __init__(self, pkg: _Package, sheet: _Sheet, sst: _SharedStrings | None) -> None:
        self.pkg = pkg
        self.sheet = sheet
        self.sst = sst
        self.planned: dict[str, _Planned] = {}  # ref -> planned (existing rows)
        self.new_cell_style: dict[str, int | None] = {}  # ref -> style for cells that do not exist yet
        self.new_rows: dict[int, _NewRow] = {}
        self.replaced_rows: set[int] = set()
        self.table_end: dict[str, int] = {}  # table part -> current last row
        self.tables_extended: list[str] = []
        self.cells_written = 0
        self.rows_appended = 0

    # -- checks shared by writes -----------------------------------------
    def _guard_cell(self, col: int, row: int, ref: str, oi: int, ro: int | None = None) -> None:
        sh = self.sheet
        ctx = {"op_index": oi, "row_offset": ro, "sheet": sh.name, "cell": ref}
        for rng in sh.merges:
            if rng.contains(col, row) and (col, row) != (rng.c1, rng.r1):
                raise _refuse(
                    ReasonCode.merged_non_anchor, f"{ref} is inside merged range {rng.text()}", **ctx
                )
        for rng in sh.block_ranges:
            if rng.contains(col, row):
                raise _refuse(
                    ReasonCode.formula_cell, f"{ref} is inside array formula range {rng.text()}", **ctx
                )
        for rng in sh.pivots:
            if rng.contains(col, row):
                raise _refuse(ReasonCode.not_input_cell, f"{ref} is inside a pivot table", **ctx)
        for t in sh.tables:
            r = t.ref
            if r.contains(col, row):
                if t.header_rows and row < r.r1 + t.header_rows:
                    raise _refuse(
                        ReasonCode.not_input_cell, f"{ref} is a header cell of table {t.name}", **ctx
                    )
                if t.totals_rows and row > r.r2 - t.totals_rows:
                    raise _refuse(
                        ReasonCode.not_input_cell, f"{ref} is in the totals row of table {t.name}", **ctx
                    )

    # -- write_cell --------------------------------------------------------
    def write(self, op: WriteCellOp, oi: int) -> None:
        sh = self.sheet
        try:
            col, row = _parse_ref(op.cell)
        except ValueError as exc:
            raise _refuse(ReasonCode.patch_failed, f"bad cell reference {op.cell}", op_index=oi) from exc
        ref = _ref(col, row)
        ctx = {"op_index": oi, "sheet": sh.name, "cell": ref}
        if ref in self.planned or row in self.new_rows:
            raise _refuse(ReasonCode.patch_failed, f"{ref} is written more than once in one patch", **ctx)
        self._guard_cell(col, row, ref, oi)
        loc = sh.cell_by_ref.get(ref)
        if loc is not None:
            self._guard_existing(loc, ctx)
            style = int(loc.attr("s") or "0") if (loc.attr("s") or "0").isdigit() else 0
        else:
            style = sh.default_style(col, row)
        if sh.protected and sh.pkg.styles.locked(style):
            raise _refuse(ReasonCode.not_input_cell, f"{ref} is locked on a protected sheet", **ctx)
        planned = self._plan_value(op.value, style, ctx)
        if loc is not None and loc.attr("t") == "s" and self.sst is not None:
            self.sst.ref_delta -= 1
        self.planned[ref] = planned
        if loc is None:
            self.new_cell_style[ref] = style if style else None
        self.cells_written += 1

    def _guard_existing(self, loc: _CellLoc, ctx: dict[str, Any]) -> None:
        p = re.escape(self.sheet.prefix)
        if re.search(rb"<" + p + rb"f[\s/>]", loc.inner):
            raise _refuse(ReasonCode.formula_cell, f"{loc.ref} holds a formula", **ctx)
        if loc.attr("cm") is not None or loc.attr("vm") is not None:
            raise _refuse(ReasonCode.patch_failed, f"{loc.ref} carries cell or value metadata", **ctx)
        if re.search(rb"<" + p + rb"extLst[\s/>]", loc.inner):
            raise _refuse(ReasonCode.patch_failed, f"{loc.ref} has a cell extension", **ctx)

    def _plan_value(self, value: CellValue, style: int, ctx: dict[str, Any]) -> _Planned:
        sh = self.sheet
        try:
            t, inner, idx = _value_xml(
                value,
                prefix=sh.prefix,
                sst=self.sst,
                style=style,
                styles=sh.pkg.styles,
                date1904=sh.pkg.date1904,
            )
        except TypeError as exc:
            raise _refuse(ReasonCode.type_mismatch, str(exc), **ctx) from exc
        except (ValueError, InvalidOperation) as exc:
            raise _refuse(ReasonCode.unparseable_value, str(exc), **ctx) from exc
        if idx is not None and self.sst is not None:
            self.sst.ref_delta += 1
        return _Planned(kind="value", value=value, xml_t=t, xml_inner=inner, sst_index=idx)

    # -- append_row --------------------------------------------------------
    def append(self, op: AppendRowOp, oi: int) -> None:
        sh = self.sheet
        ro = op.row_offset
        base = {"op_index": oi, "row_offset": ro}
        row = op.row
        if row > MAX_ROW:
            raise _refuse(ReasonCode.op_not_allowed, "row beyond the sheet", **base)
        if sh.protected:
            raise _refuse(
                ReasonCode.op_not_allowed, f"sheet {sh.name} is protected; rows cannot be appended", **base
            )
        if op.style_from_row >= row:
            raise _refuse(ReasonCode.patch_failed, "style_from_row must be above the appended row", **base)
        if row in self.new_rows or any(_parse_ref(r)[1] == row for r in self.planned):
            raise _refuse(
                ReasonCode.patch_failed, f"row {row} is written more than once in one patch", **base
            )
        existing = sh.row_by_r.get(row)
        if existing is not None:
            for c in existing.cells:
                if c.inner.strip() or c.attr("cm") is not None or c.attr("vm") is not None:
                    raise _refuse(
                        ReasonCode.op_not_allowed, f"row {row} is not empty; append only adds rows", **base
                    )
        # table bounds
        table = None
        c_lo, c_hi = 1, MAX_COL
        if op.table_object is not None:
            matches = [
                t
                for t in sh.tables
                if op.table_object.casefold() in (t.name.casefold(), t.display.casefold())
            ]
            if len(matches) != 1:
                raise _refuse(
                    ReasonCode.unknown_table, f"table {op.table_object} not found on {sh.name}", **base
                )
            table = matches[0]
            if table.totals_rows:
                raise _refuse(
                    ReasonCode.op_not_allowed,
                    f"table {table.name} has a totals row; appending needs a row insert",
                    **base,
                )
            end = self.table_end.get(table.part, table.ref.r2)
            if row != end + 1:
                raise _refuse(
                    ReasonCode.op_not_allowed,
                    f"row {row} is not directly below table {table.name} (ends at {end})",
                    **base,
                )
            first_data = table.ref.r1 + table.header_rows
            if not (first_data <= op.style_from_row <= end):
                raise _refuse(
                    ReasonCode.patch_failed, "style_from_row is not a data row of the table", **base
                )
            c_lo, c_hi = table.ref.c1, table.ref.c2
        for t in sh.tables:
            if t is table:
                continue
            if t.ref.intersects_row(row, c_lo, c_hi) or (
                table is None and t.ref.r2 + 1 == row and t.ref.c1 <= c_hi and t.ref.c2 >= c_lo
            ):
                raise _refuse(
                    ReasonCode.op_not_allowed,
                    f"row {row} touches table {t.name}; name the table to extend it",
                    **base,
                )
        for rng in sh.merges:
            if rng.intersects_row(row, c_lo, c_hi):
                raise _refuse(
                    ReasonCode.merged_non_anchor, f"row {row} meets merged range {rng.text()}", **base
                )
        for rng in sh.block_ranges:
            if rng.intersects_row(row, c_lo, c_hi):
                raise _refuse(
                    ReasonCode.formula_cell, f"row {row} meets array formula range {rng.text()}", **base
                )
        for rng in sh.pivots:
            if rng.intersects_row(row, c_lo, c_hi):
                raise _refuse(ReasonCode.not_input_cell, f"row {row} meets a pivot table", **base)

        # style row: original row or a row appended earlier in this patch
        style_cells: dict[int, tuple[int | None, tuple[str, str] | None, str]] = {}
        row_attr_segments: list[bytes] = []
        src_new = self.new_rows.get(op.style_from_row)
        if src_new is not None:
            row_attr_segments = list(src_new.attr_segments)
            for col, (style, planned) in src_new.cells.items():
                if c_lo <= col <= c_hi:
                    f = ("normal", planned.formula or "") if planned.kind == "formula" else None
                    style_cells[col] = (style, f, _ref(col, op.style_from_row))
        else:
            srow = sh.row_by_r.get(op.style_from_row)
            if srow is None:
                raise _refuse(
                    ReasonCode.patch_failed, f"style row {op.style_from_row} does not exist", **base
                )
            for n, _v, seg in _attrs(srow.attr_blob):
                if n in _ROW_ATTRS_COPIED:
                    row_attr_segments.append(seg)
            for c in srow.cells:
                if not (c_lo <= c.col <= c_hi):
                    continue
                s = c.attr("s")
                style = int(s) if s and s.isdigit() else None
                style_cells[c.col] = (style, sh.formula_of(c), c.ref.replace("$", ""))

        inputs: dict[int, CellValue] = {}
        for rc in op.cells:
            col, crow = _parse_ref(rc.cell)
            ref = _ref(col, crow)
            if crow != row:
                raise _refuse(
                    ReasonCode.patch_failed,
                    f"{ref} is not in appended row {row}",
                    **base,
                    sheet=sh.name,
                    cell=ref,
                )
            if not (c_lo <= col <= c_hi):
                raise _refuse(
                    ReasonCode.patch_failed,
                    f"{ref} is outside table {op.table_object}",
                    **base,
                    sheet=sh.name,
                    cell=ref,
                )
            if col in inputs:
                raise _refuse(ReasonCode.patch_failed, f"{ref} given twice", **base, sheet=sh.name, cell=ref)
            inputs[col] = rc.value
        fcols: list[int] = []
        for fref in op.formula_cells:
            col, crow = _parse_ref(fref)
            ref = _ref(col, crow)
            if crow != row or not (c_lo <= col <= c_hi):
                raise _refuse(
                    ReasonCode.patch_failed, f"formula cell {ref} is outside the appended row", **base
                )
            if col in inputs or col in fcols:
                raise _refuse(
                    ReasonCode.formula_cell,
                    f"{ref} is both an input and a formula cell",
                    **base,
                    sheet=sh.name,
                    cell=ref,
                )
            fcols.append(col)
        for col, (_style, f, sref) in style_cells.items():
            if f is None:
                continue
            ref = _ref(col, row)
            if col in inputs:
                raise _refuse(
                    ReasonCode.formula_cell,
                    f"{ref} would put a constant under the formula column of {sref}",
                    **base,
                    sheet=sh.name,
                    cell=ref,
                )
            if col not in fcols:
                raise _refuse(
                    ReasonCode.patch_failed,
                    f"{sref} holds a formula but {ref} is not listed as a formula cell",
                    **base,
                    sheet=sh.name,
                    cell=ref,
                )

        cells: dict[int, tuple[int | None, _Planned]] = {}
        for col, (style, _f, _sref) in style_cells.items():
            cells[col] = (style, _Planned(kind="styled_empty"))
        for col, value in inputs.items():
            style = style_cells[col][0] if col in style_cells else (sh.col_style(col) or None)
            ref = _ref(col, row)
            planned = self._plan_value(value, style or 0, {**base, "sheet": sh.name, "cell": ref})
            cells[col] = (style, planned)
            self.cells_written += 1
        for col in fcols:
            ref = _ref(col, row)
            ctx = {**base, "sheet": sh.name, "cell": ref}
            candidates: list[str] = []
            if col in style_cells and style_cells[col][1] is not None:
                kind, text = style_cells[col][1]
                if kind != "normal":
                    raise _refuse(
                        ReasonCode.formula_cell, f"{style_cells[col][2]} is an array formula", **ctx
                    )
                candidates.append(_translate(text, style_cells[col][2], ref))
            if table is not None and col in table.calc_formulas:
                if col in table.calc_array:
                    raise _refuse(ReasonCode.formula_cell, "calculated column is an array formula", **ctx)
                origin = _ref(col, table.ref.r1 + table.header_rows)
                candidates.append(_translate(table.calc_formulas[col], origin, ref))
            if not candidates:
                raise _refuse(ReasonCode.patch_failed, f"no formula to fill down into {ref}", **ctx)
            if len({_norm_formula(c) for c in candidates}) != 1:
                raise _refuse(
                    ReasonCode.patch_failed,
                    f"the formula above {ref} and the table's calculated column formula disagree",
                    **ctx,
                    above=candidates[0][:200],
                    calculated=candidates[-1][:200],
                )
            formula = candidates[0]
            esc = _esc(formula).encode("utf-8")
            p = sh.prefix
            inner = b"<" + p + b"f>" + esc + b"</" + p + b"f>"
            style = style_cells[col][0] if col in style_cells else None
            cells[col] = (style, _Planned(kind="formula", formula=formula, xml_inner=inner))
            self.cells_written += 1
        if not cells:
            raise _refuse(ReasonCode.patch_failed, "appended row has no cells", **base)
        self.new_rows[row] = _NewRow(row, row_attr_segments, cells)
        if existing is not None:
            self.replaced_rows.add(row)
        if table is not None:
            self.table_end[table.part] = row
            if table.name not in self.tables_extended:
                self.tables_extended.append(table.name)
        self.rows_appended += 1

    # -- rendering ---------------------------------------------------------
    def _new_row_bytes(self, nr: _NewRow) -> bytes:
        p = self.sheet.prefix
        cols = sorted(nr.cells)
        head = b"<" + p + b"row" + _attr_seg("r", str(nr.r)) + _attr_seg("spans", f"{cols[0]}:{cols[-1]}")
        head += b"".join(nr.attr_segments) + b">"
        body = []
        for col in cols:
            style, planned = nr.cells[col]
            segs = [_attr_seg("r", _ref(col, nr.r))]
            if style:
                segs.append(_attr_seg("s", str(style)))
            body.append(_cell_bytes(p, segs, planned.xml_t, planned.xml_inner))
        return head + b"".join(body) + b"</" + p + b"row>"

    def render(self) -> bytes:
        sh = self.sheet
        raw, p = sh.raw, sh.prefix
        edits: list[tuple[int, int, bytes]] = []
        by_row: dict[int, list[str]] = {}
        for ref in self.planned:
            by_row.setdefault(_parse_ref(ref)[1], []).append(ref)
        new_row_bytes: dict[int, bytes] = {r: self._new_row_bytes(nr) for r, nr in self.new_rows.items()}
        # existing rows
        for r, refs in by_row.items():
            rl = sh.row_by_r.get(r)
            if rl is None:
                # a write into a row that does not exist: make a new row element
                cells = {}
                for ref in refs:
                    col = _parse_ref(ref)[0]
                    cells[col] = (self.new_cell_style.get(ref), self.planned[ref])
                new_row_bytes[r] = self._new_row_bytes(_NewRow(r, [], cells))
                continue
            inserts: dict[int, list[tuple[int, bytes]]] = {}
            cols = []
            for ref in refs:
                col = _parse_ref(ref)[0]
                cols.append(col)
                planned = self.planned[ref]
                loc = sh.cell_by_ref.get(ref)
                if loc is not None:
                    segs = [seg for n, _v, seg in _attrs(loc.attr_blob) if n != b"t"]
                    edits.append((loc.start, loc.end, _cell_bytes(p, segs, planned.xml_t, planned.xml_inner)))
                else:
                    segs = [_attr_seg("r", ref)]
                    style = self.new_cell_style.get(ref)
                    if style:
                        segs.append(_attr_seg("s", str(style)))
                    data = _cell_bytes(p, segs, planned.xml_t, planned.xml_inner)
                    pos = next((c.start for c in rl.cells if c.col > col), None)
                    if pos is None:
                        pos = rl.close_start if not rl.self_closing else -1
                    inserts.setdefault(pos, []).append((col, data))
            # spans hint: widen when a new cell falls outside it
            new_blob = rl.attr_blob
            for n, v, seg in _attrs(rl.attr_blob):
                if n == b"spans":
                    try:
                        lo, hi = (int(x) for x in v.decode().split(":"))
                    except ValueError:
                        break
                    nlo, nhi = min([lo, *cols]), max([hi, *cols])
                    if (nlo, nhi) != (lo, hi):
                        new_blob = new_blob.replace(seg, _attr_seg("spans", f"{nlo}:{nhi}"), 1)
            if rl.self_closing:
                items = sorted(inserts.pop(-1, []))
                tag = b"<" + p + b"row" + new_blob + b">"
                edits.append((rl.start, rl.end, tag + b"".join(d for _c, d in items) + b"</" + p + b"row>"))
            else:
                if new_blob != rl.attr_blob:
                    edits.append((rl.start, rl.tag_end, b"<" + p + b"row" + new_blob + b">"))
                for pos, items in inserts.items():
                    edits.append((pos, pos, b"".join(d for _c, d in sorted(items))))
        # new rows (appended, or writes into absent rows), and replaced empty rows
        row_inserts: dict[int, list[tuple[int, bytes]]] = {}
        for r, data in new_row_bytes.items():
            if r in self.replaced_rows:
                rl = sh.row_by_r[r]
                edits.append((rl.start, rl.end, data))
                continue
            pos = next((row.start for row in sh.rows if row.r > r), None)
            if pos is None:
                pos = -1 if sh.sd_self_closing else sh.sd_close_start
            row_inserts.setdefault(pos, []).append((r, data))
        if sh.sd_self_closing and -1 in row_inserts:
            items = sorted(row_inserts.pop(-1))
            tag = raw[sh.sd_start : sh.sd_open_end]
            open_tag = tag[: tag.rindex(b"/")].rstrip() + b">"
            edits.append(
                (
                    sh.sd_start,
                    sh.sd_open_end,
                    open_tag + b"".join(d for _r, d in items) + b"</" + p + b"sheetData>",
                )
            )
        for pos, items in row_inserts.items():
            edits.append((pos, pos, b"".join(d for _r, d in sorted(items))))
        # dimension
        dim = self._dimension_edit()
        if dim is not None:
            edits.append(dim)
        edits.sort(key=lambda e: (e[0], e[1]))
        for (_a0, a1, _), (b0, _b1, _) in itertools.pairwise(edits):
            if b0 < a1:
                raise _fail("internal error: overlapping edits", sheet=sh.name)
        return _splice(raw, edits)

    def touched_refs(self) -> set[str]:
        refs = set(self.planned)
        for r, nr in self.new_rows.items():
            refs.update(_ref(c, r) for c in nr.cells)
        return refs

    def _dimension_edit(self) -> tuple[int, int, bytes] | None:
        sh = self.sheet
        p = re.escape(sh.prefix)
        m = re.compile(rb"<" + p + rb"dimension(" + _ATTR + rb"*)\s*/>").search(sh.raw, 0, sh.sd_start)
        if m is None:
            return None
        refs = [_parse_ref(r) for r in self.touched_refs()]
        if not refs:
            return None
        blob = m.group(1)
        for n, v, seg in _attrs(blob):
            if n != b"ref":
                continue
            try:
                cur = _Range.parse(v.decode())
            except ValueError:
                return None
            new = _Range(
                min([cur.c1, *[c for c, _ in refs]]),
                min([cur.r1, *[r for _, r in refs]]),
                max([cur.c2, *[c for c, _ in refs]]),
                max([cur.r2, *[r for _, r in refs]]),
            )
            if cur == _Range(1, 1, 1, 1) and not sh.rows:
                new = _Range(
                    min(c for c, _ in refs),
                    min(r for _, r in refs),
                    max(c for c, _ in refs),
                    max(r for _, r in refs),
                )
            if new == cur:
                return None
            new_blob = blob.replace(seg, _attr_seg("ref", new.text()), 1)
            return (m.start(), m.end(), b"<" + sh.prefix + b"dimension" + new_blob + b"/>")
        return None

    # -- verification --------------------------------------------------------
    def verify(self, new_raw: bytes, sst_after: _SharedStrings | None) -> None:
        sh = self.sheet
        new = _Sheet.__new__(_Sheet)
        new.pkg, new.name, new.part, new.raw = sh.pkg, sh.name, sh.part, new_raw
        new.root = _parse_xml(sh.part, new_raw)
        new.prefix = sh.prefix
        new._scan()
        new._cross_check()
        touched = self.touched_refs()
        old_refs = set(sh.cell_by_ref)
        new_refs = set(new.cell_by_ref)
        if new_refs - old_refs - touched:
            raise _fail("verification failed: unexpected new cells", sheet=sh.name)
        if old_refs - new_refs:
            raise _fail("verification failed: a cell disappeared", sheet=sh.name)
        for ref, loc in sh.cell_by_ref.items():
            if ref in touched:
                continue
            nloc = new.cell_by_ref[ref]
            if sh.raw[loc.start : loc.end] != new_raw[nloc.start : nloc.end]:
                raise _fail("verification failed: an untouched cell changed", sheet=sh.name, cell=ref)
        for r, rl in sh.row_by_r.items():
            nrl = new.row_by_r.get(r)
            if nrl is None:
                raise _fail("verification failed: a row disappeared", sheet=sh.name, row=r)
            if r in self.replaced_rows:
                continue
            old_attrs = [(n, v) for n, v, _ in _attrs(rl.attr_blob) if n != b"spans"]
            new_attrs = [(n, v) for n, v, _ in _attrs(nrl.attr_blob) if n != b"spans"]
            if old_attrs != new_attrs:
                raise _fail("verification failed: row attributes changed", sheet=sh.name, row=r)
        if sh.raw[sh.sd_close_end :] != new_raw[new.sd_close_end :]:
            raise _fail("verification failed: content after sheetData changed", sheet=sh.name)
        dim_re = re.compile(rb"<" + re.escape(sh.prefix) + rb"dimension(" + _ATTR + rb"*)\s*/>")
        if dim_re.sub(b"", sh.raw[: sh.sd_start]) != dim_re.sub(b"", new_raw[: new.sd_start]):
            raise _fail("verification failed: content before sheetData changed", sheet=sh.name)
        # touched cells read back
        planned_all: dict[str, tuple[int | None, _Planned]] = {}
        for ref, planned in self.planned.items():
            planned_all[ref] = (None, planned)
        for r, nr in self.new_rows.items():
            for c, (style, planned) in nr.cells.items():
                planned_all[_ref(c, r)] = (style, planned)
        new_elements = new.elements(planned_all)
        for ref, (_style, planned) in planned_all.items():
            el = new_elements.get(ref)
            if el is None:
                raise _fail("verification failed: a written cell is missing", sheet=sh.name, cell=ref)
            _check_readback(el, planned, sst_after, sh.name, ref)


def _check_readback(el: Any, planned: _Planned, sst: _SharedStrings | None, sheet: str, ref: str) -> None:
    ns = _N
    t = el.get("t")
    f = el.find(ns + "f")
    v = el.find(ns + "v")
    is_ = el.find(ns + "is")
    ok = True
    if planned.kind == "styled_empty":
        ok = f is None and v is None and is_ is None
    elif planned.kind == "formula":
        ok = f is not None and f.get("t") is None and (f.text or "") == planned.formula and v is None
    else:
        val = planned.value
        if f is not None:
            ok = False
        elif isinstance(val, EmptyValue):
            ok = v is None and is_ is None and t is None
        elif isinstance(val, TextValue):
            if t == "s" and v is not None and sst is not None:
                ok = sst.text_at(int(v.text or "-1")) == val.value
            elif t == "inlineStr" and is_ is not None:
                ok = _plain_text_of(is_) == val.value
            else:
                ok = False
        elif isinstance(val, NumberValue):
            ok = t is None and v is not None and Decimal(v.text or "x") == Decimal(val.value)
        elif isinstance(val, BoolValue):
            ok = t == "b" and v is not None and v.text == ("1" if val.value else "0")
        elif isinstance(val, ErrorValue):
            ok = t == "e" and v is not None and v.text == val.value.value
        elif isinstance(val, DateCellValue):
            want = re.search(rb">([^<]*)<", planned.xml_inner)
            ok = t is None and v is not None and want is not None and (v.text or "").encode() == want.group(1)
    if not ok:
        raise _fail("verification failed: a written cell does not read back", sheet=sheet, cell=ref)


# ---------------------------------------------------------------------------
# Workbook and table part edits
# ---------------------------------------------------------------------------

_CALCPR_FOLLOWERS = (
    b"oleSize",
    b"customWorkbookViews",
    b"pivotCaches",
    b"smartTagPr",
    b"smartTagTypes",
    b"webPublishing",
    b"fileRecoveryPr",
    b"webPublishObjects",
    b"extLst",
)


def _set_full_calc(pkg: _Package) -> bytes | None:
    raw, p = pkg.wb_raw, pkg.wb_prefix
    ep = re.escape(p)
    calc = pkg.wb_root.find(_N + "calcPr")
    if calc is not None and (calc.get("fullCalcOnLoad") or "").lower() in ("1", "true"):
        return None
    m = re.compile(rb"<" + ep + rb"calcPr(" + _ATTR + rb"*)\s*(/?)>").search(raw)
    if calc is not None:
        if m is None:
            raise _fail("calcPr cannot be located")
        blob = m.group(1)
        segs = _attrs(blob)
        if any(n == b"fullCalcOnLoad" for n, _v, _s in segs):
            new_blob = blob
            for n, _v, seg in segs:
                if n == b"fullCalcOnLoad":
                    new_blob = blob.replace(seg, b' fullCalcOnLoad="1"', 1)
        else:
            new_blob = blob + b' fullCalcOnLoad="1"'
        end = b"/>" if m.group(2) == b"/" else b">"
        out = raw[: m.start()] + b"<" + p + b"calcPr" + new_blob + end + raw[m.end() :]
    else:
        if m is not None:
            raise _fail("calcPr found by the scanner but not by the parser")
        pos = None
        for name in _CALCPR_FOLLOWERS:
            fm = re.compile(rb"<" + ep + name + rb"[\s/>]").search(raw)
            if fm is not None and (pos is None or fm.start() < pos):
                pos = fm.start()
        if pos is None:
            pos = raw.rfind(b"</" + p + b"workbook")
            if pos < 0:
                raise _fail("workbook root is not closed")
        out = raw[:pos] + b"<" + p + b'calcPr fullCalcOnLoad="1"/>' + raw[pos:]
    # verify: only calcPr changed
    new_root = _parse_xml(pkg.wb_part, out)
    a = etree.fromstring(etree.tostring(pkg.wb_root))
    b = etree.fromstring(etree.tostring(new_root))
    for root in (a, b):
        c = root.find(_N + "calcPr")
        if c is not None:
            root.remove(c)
    nc = new_root.find(_N + "calcPr")
    if _c14n(a) != _c14n(b) or nc is None or nc.get("fullCalcOnLoad") != "1":
        raise _fail("verification failed: workbook part changed beyond calcPr")
    if calc is not None:
        old_attrs = dict(calc.attrib)
        new_attrs = dict(nc.attrib)
        old_attrs.pop("fullCalcOnLoad", None)
        new_attrs.pop("fullCalcOnLoad", None)
        if old_attrs != new_attrs:
            raise _fail("verification failed: calcPr attributes changed")
    return out


def _extend_table(table: _TableInfo, new_r2: int) -> bytes:
    raw = table.raw
    prefix = _prefix_of(table.root)
    ep = re.escape(prefix)
    new_ref = _Range(table.ref.c1, table.ref.r1, table.ref.c2, new_r2)
    af = table.root.find(_N + "autoFilter")
    if af is not None and af.get("ref") and _Range.parse(af.get("ref")) != table.ref:
        raise _fail(
            "table autoFilter does not match its range; refusing an ambiguous table", table=table.name
        )
    out = raw
    for tag in (b"autoFilter", b"table"):
        if tag == b"autoFilter" and af is None:
            continue
        m = re.compile(rb"<" + ep + tag + rb"(" + _ATTR + rb"*)\s*(/?)>").search(out)
        if m is None:
            raise _fail("table element cannot be located", table=table.name)
        blob = m.group(1)
        segs = [seg for n, _v, seg in _attrs(blob) if n == b"ref"]
        if len(segs) != 1:
            raise _fail("table element has no single ref", table=table.name)
        new_blob = blob.replace(segs[0], _attr_seg("ref", new_ref.text()), 1)
        out = out[: m.start(1)] + new_blob + out[m.end(1) :]
    root = _parse_xml(table.part, out)
    a = etree.fromstring(etree.tostring(table.root))
    b = etree.fromstring(etree.tostring(root))
    for r in (a, b):
        r.attrib.pop("ref", None)
        f = r.find(_N + "autoFilter")
        if f is not None:
            f.attrib.pop("ref", None)
    if _c14n(a) != _c14n(b) or root.get("ref") != new_ref.text():
        raise _fail("verification failed: table part changed beyond its ref", table=table.name)
    return out


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def _splice(raw: bytes, edits: list[tuple[int, int, bytes]]) -> bytes:
    """Apply non-overlapping (start, end, replacement) edits."""
    parts, pos = [], 0
    for start, end, data in sorted(edits, key=lambda e: (e[0], e[1])):
        if start < pos:
            raise _fail("internal error: overlapping edits")
        parts += [raw[pos:start], data]
        pos = end
    parts.append(raw[pos:])
    return b"".join(parts)


def _atomic_write(dst: Path, data: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".patch-", suffix=".tmp", dir=str(dst.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dst)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


_OPS_ADAPTER: TypeAdapter[list[ResolvedOp]] = TypeAdapter(list[ResolvedOp])


def _coerce_ops(ops: Sequence[Any]) -> list[WriteCellOp | AppendRowOp]:
    out: list[WriteCellOp | AppendRowOp] = []
    for i, op in enumerate(ops):
        if isinstance(op, WriteCellOp | AppendRowOp):
            out.append(op)
        else:
            try:
                out.append(_OPS_ADAPTER.validate_python([op])[0])
            except Exception as exc:
                raise _refuse(
                    ReasonCode.patch_failed, "operation is not a valid ResolvedOp", op_index=i
                ) from exc
    return out


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def apply_cell_ops(
    src: Path | str, ops: Sequence[ResolvedOp], dst: Path | str, *, file_id: str | None = None
) -> PatchReport:
    """Apply resolved cell operations to ``src`` and write the result to ``dst``.

    Raises ``PatchRefused`` (and writes nothing) for a refused op or a package it cannot patch safely.
    ``file_id`` is needed only for an empty op list (a no-op patch copies the bytes unchanged).
    """
    src, dst = Path(src), Path(dst)
    resolved = _coerce_ops(ops)
    ids = {op.file_id for op in resolved}
    if len(ids) > 1:
        raise _refuse(ReasonCode.patch_failed, "operations name more than one workbook")
    if ids:
        fid = ids.pop()
        if file_id is not None and file_id != fid:
            raise _refuse(ReasonCode.patch_failed, "file_id does not match the operations")
    elif file_id is not None:
        fid = file_id
    else:
        raise _refuse(ReasonCode.patch_failed, "an empty patch needs a file_id")
    if dst.exists() and src.exists() and os.path.samefile(src, dst):
        raise _refuse(ReasonCode.patch_failed, "the patcher never writes over its source")
    if not src.is_file():
        raise _refuse(ReasonCode.patch_failed, "source workbook not found")

    pkg = _Package(src)
    if not resolved:
        _atomic_write(dst, pkg.src_bytes)
        return PatchReport(
            file_id=fid,
            output_sha256=hashlib.sha256(pkg.src_bytes).hexdigest(),
            parts_changed=[],
            cells_written=0,
            rows_appended=0,
        )

    sst = _SharedStrings(pkg.sst_part, pkg.read(pkg.sst_part)) if pkg.sst_part else None
    editors: dict[str, _SheetEditor] = {}
    for i, op in enumerate(resolved):
        if op.sheet not in pkg.sheet_parts:
            kind = "is not a worksheet" if op.sheet in pkg.other_sheets else "does not exist"
            raise _refuse(
                ReasonCode.missing_sheet, f"sheet {op.sheet} {kind}", op_index=i, sheet_name=op.sheet
            )
        if op.sheet not in editors:
            editors[op.sheet] = _SheetEditor(pkg, _Sheet(pkg, op.sheet, pkg.sheet_parts[op.sheet]), sst)
        ed = editors[op.sheet]
        if isinstance(op, WriteCellOp):
            ed.write(op, i)
        else:
            ed.append(op, i)

    replacements: dict[str, bytes] = {}
    tables_extended: list[str] = []
    for ed in editors.values():
        new_raw = ed.render()
        replacements[ed.sheet.part] = new_raw
        for t in ed.sheet.tables:
            if t.part in ed.table_end:
                replacements[t.part] = _extend_table(t, ed.table_end[t.part])
        tables_extended.extend(ed.tables_extended)
    if sst is not None:
        sst_raw = sst.render()
        if sst_raw is not None:
            sst.verify(sst_raw)
            replacements[sst.part] = sst_raw
    for ed in editors.values():
        ed.verify(replacements[ed.sheet.part], sst)
    wb = _set_full_calc(pkg)
    if wb is not None:
        replacements[pkg.wb_part] = wb
    replacements = {k: v for k, v in replacements.items() if v != pkg.read(k)}

    out = pkg.zip.write(replacements)
    # Final self-check: the output parses, and every untouched member is the same raw record.
    check = _Zip(out)
    if check.names() != pkg.zip.names():
        raise _fail("verification failed: member order changed")
    for m in check.order:
        if m.name in replacements:
            if check.read(m.name) != replacements[m.name]:
                raise _fail("verification failed: patched part does not read back", part=m.name)
        else:
            om = pkg.zip.by_name[m.name]
            if out[m.local_offset : m.record_end] != pkg.src_bytes[om.local_offset : om.record_end]:
                raise _fail("verification failed: untouched member changed", part=m.name)
    _atomic_write(dst, out)
    return PatchReport(
        file_id=fid,
        output_sha256=hashlib.sha256(out).hexdigest(),
        parts_changed=[n for n in pkg.zip.names() if n in replacements],
        cells_written=sum(ed.cells_written for ed in editors.values()),
        rows_appended=sum(ed.rows_appended for ed in editors.values()),
        tables_extended=tables_extended,
    )


def _cached_xml(value: CellValue, prefix: bytes, date1904: bool) -> tuple[str | None, bytes]:
    p = prefix
    if isinstance(value, EmptyValue):
        return "str", b"<" + p + b"v></" + p + b"v>"
    if isinstance(value, TextValue):
        return "str", b"<" + p + b"v>" + _encode_ooxml_text(value.value).encode("utf-8") + b"</" + p + b"v>"
    if isinstance(value, NumberValue):
        return None, b"<" + p + b"v>" + _number_text(Decimal(value.value)).encode() + b"</" + p + b"v>"
    if isinstance(value, BoolValue):
        return "b", b"<" + p + b"v>" + (b"1" if value.value else b"0") + b"</" + p + b"v>"
    if isinstance(value, ErrorValue):
        return "e", b"<" + p + b"v>" + _esc(value.value.value).encode() + b"</" + p + b"v>"
    if isinstance(value, DateCellValue):
        return None, b"<" + p + b"v>" + _date_serial(value, date1904).encode() + b"</" + p + b"v>"
    raise TypeError(type(value).__name__)


def inject_cached_values(path: Path | str, values: Mapping[tuple[str, str], CellValue | None]) -> None:
    """Set the cached values of formula cells in place: ``(sheet, ref) -> value``; ``None`` removes it.

    Only the ``<v>`` and ``t`` of the named formula cells change; formula text is kept byte for byte.
    Raises ``PatchRefused`` and leaves the file untouched for a cell that is not a formula cell.
    """
    path = Path(path)
    if not values:
        return
    pkg = _Package(path)
    adapter: TypeAdapter[CellValue] = TypeAdapter(CellValue)
    by_sheet: dict[str, dict[str, CellValue | None]] = {}
    for (sheet, cell), value in values.items():
        try:
            col, row = _parse_ref(cell)
        except ValueError as exc:
            raise _refuse(ReasonCode.patch_failed, f"bad cell reference {cell}") from exc
        if value is not None and not isinstance(
            value, EmptyValue | NumberValue | TextValue | BoolValue | DateCellValue | ErrorValue
        ):
            value = adapter.validate_python(value)
        ref = _ref(col, row)
        bucket = by_sheet.setdefault(sheet, {})
        if ref in bucket:
            raise _refuse(ReasonCode.patch_failed, f"{ref} given twice", sheet=sheet, cell=ref)
        bucket[ref] = value
    replacements: dict[str, bytes] = {}
    for sheet_name, cells in by_sheet.items():
        if sheet_name not in pkg.sheet_parts:
            raise _refuse(
                ReasonCode.missing_sheet, f"sheet {sheet_name} does not exist", sheet_name=sheet_name
            )
        sh = _Sheet(pkg, sheet_name, pkg.sheet_parts[sheet_name])
        p = sh.prefix
        ep = re.escape(p)
        f_re = re.compile(
            rb"\s*(<"
            + ep
            + rb"f(?:"
            + _ATTR
            + rb")*\s*/>|<"
            + ep
            + rb"f(?:"
            + _ATTR
            + rb")*\s*>.*?</"
            + ep
            + rb"f\s*>)",
            re.S,
        )
        v_re = re.compile(rb"\s*(?:<" + ep + rb"v\s*/>|<" + ep + rb"v\s*>[^<]*</" + ep + rb"v\s*>)?\s*$")
        edits = []
        expected: dict[str, tuple[bytes, str | None, bytes]] = {}
        for ref, value in cells.items():
            ctx = {"sheet": sheet_name, "cell": ref}
            loc = sh.cell_by_ref.get(ref)
            fm = f_re.match(loc.inner) if loc is not None else None
            if loc is None or fm is None:
                raise _refuse(
                    ReasonCode.patch_failed, f"{ref} is not a formula cell", detail="not_formula_cell", **ctx
                )
            if not v_re.match(loc.inner, fm.end()):
                raise _refuse(
                    ReasonCode.patch_failed, f"{ref} has content besides its formula and value", **ctx
                )
            try:
                t, vxml = (None, b"") if value is None else _cached_xml(value, p, pkg.date1904)
            except (ValueError, InvalidOperation) as exc:
                raise _refuse(ReasonCode.unparseable_value, str(exc), **ctx) from exc
            f_bytes = fm.group(1)
            segs = [seg for n, _v, seg in _attrs(loc.attr_blob) if n != b"t"]
            edits.append((loc.start, loc.end, _cell_bytes(p, segs, t, f_bytes + vxml)))
            expected[ref] = (f_bytes, t, vxml)
        out = _splice(sh.raw, edits)
        # verify
        new = _Sheet.__new__(_Sheet)
        new.pkg, new.name, new.part, new.raw = pkg, sheet_name, sh.part, out
        new.root = _parse_xml(sh.part, out)
        new.prefix = p
        new._scan()
        new._cross_check()
        if set(new.cell_by_ref) != set(sh.cell_by_ref):
            raise _fail("verification failed: cell set changed", sheet=sheet_name)
        for ref, loc in sh.cell_by_ref.items():
            nloc = new.cell_by_ref[ref]
            if ref in expected:
                f_bytes, t, vxml = expected[ref]
                if not nloc.inner.startswith(f_bytes) or nloc.attr("t") != t:
                    raise _fail("verification failed: formula changed", sheet=sheet_name, cell=ref)
            elif sh.raw[loc.start : loc.end] != out[nloc.start : nloc.end]:
                raise _fail("verification failed: an untouched cell changed", sheet=sheet_name, cell=ref)
        replacements[sh.part] = out
    replacements = {k: v for k, v in replacements.items() if v != pkg.read(k)}
    if not replacements:
        return
    data = pkg.zip.write(replacements)
    _Zip(data)
    _atomic_write(path, data)


class SurgicalPatcher:
    """``desk.interfaces.Patcher`` implementation (X2)."""

    def apply_cell_ops(
        self, src: Path, ops: Sequence[ResolvedOp], dst: Path, *, file_id: str | None = None
    ) -> PatchReport:
        return apply_cell_ops(src, ops, dst, file_id=file_id)

    def inject_cached_values(self, path: Path, values: Mapping[tuple[str, str], CellValue | None]) -> None:
        inject_cached_values(path, values)
