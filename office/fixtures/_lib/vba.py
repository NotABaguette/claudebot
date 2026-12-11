"""Deterministic writer for a minimal VBA project (`xl/vbaProject.bin`).

No Python library can author a macro part, so this writes it from the specs:
[MS-CFB] compound file (version 3, 512-byte sectors, mini stream) holding the
[MS-OVBA] streams PROJECT, PROJECTwm, VBA/_VBA_PROJECT, VBA/dir and one stream per
module. `_VBA_PROJECT` carries version 0xFFFF (no performance cache), so a host
recompiles the modules from their compressed source text. Every timestamp and
CLSID is zero, so output is byte-identical on rerun.
"""

from __future__ import annotations

import struct

# ------------------------------------------------------------------ MS-OVBA compression


def ovba_compress(data: bytes) -> bytes:
    """CompressedContainer using raw chunks for full 4096-byte chunks and
    literal-only token sequences for the final partial chunk (both are valid per MS-OVBA 2.4.1)."""
    out = bytearray(b"\x01")
    pos = 0
    while pos < len(data):
        chunk = data[pos:pos + 4096]
        pos += 4096
        if len(chunk) == 4096:
            header = (4096 + 2 - 3) | (0b011 << 12)  # flag bit 15 = 0: raw chunk
            out += struct.pack("<H", header) + chunk
            continue
        body = bytearray()
        for i in range(0, len(chunk), 8):
            body.append(0)  # flag byte: all eight tokens are literals
            body += chunk[i:i + 8]
        size = len(body) + 2
        if size > 4098:
            raise ValueError("module source too large for literal-only chunk")
        header = (size - 3) | (0b011 << 12) | 0x8000
        out += struct.pack("<H", header) + body
    return bytes(out)


def _rec(rid: int, payload: bytes) -> bytes:
    return struct.pack("<HI", rid, len(payload)) + payload


def _dir_stream(modules: list[tuple[str, str]], codepage: int = 1252) -> bytes:
    """modules: list of (name, kind) with kind 'document' or 'procedural'."""
    enc = "cp1252"
    d = bytearray()
    d += _rec(0x0001, struct.pack("<I", 1))           # PROJECTSYSKIND: Win32
    d += _rec(0x0002, struct.pack("<I", 0x409))       # PROJECTLCID
    d += _rec(0x0014, struct.pack("<I", 0x409))       # PROJECTLCIDINVOKE
    d += _rec(0x0003, struct.pack("<H", codepage))    # PROJECTCODEPAGE
    d += _rec(0x0004, b"VBAProject")                   # PROJECTNAME
    d += _rec(0x0005, b"") + _rec(0x0040, b"")         # PROJECTDOCSTRING (+unicode)
    d += _rec(0x0006, b"") + _rec(0x003D, b"")         # PROJECTHELPFILEPATH (+2)
    d += _rec(0x0007, struct.pack("<I", 0))           # PROJECTHELPCONTEXT
    d += _rec(0x0008, struct.pack("<I", 0))           # PROJECTLIBFLAGS
    d += struct.pack("<HIIH", 0x0009, 4, 1, 0)        # PROJECTVERSION (reserved=4, major, minor)
    d += _rec(0x000C, b"") + _rec(0x003C, b"")         # PROJECTCONSTANTS (+unicode)
    d += _rec(0x000F, struct.pack("<H", len(modules)))  # PROJECTMODULES count
    d += _rec(0x0013, struct.pack("<H", 0xFFFF))      # PROJECTCOOKIE
    for name, kind in modules:
        d += _rec(0x0019, name.encode(enc))
        d += _rec(0x0047, name.encode("utf-16-le"))
        d += _rec(0x001A, name.encode(enc)) + _rec(0x0032, name.encode("utf-16-le"))
        d += _rec(0x001C, b"") + _rec(0x0048, b"")
        d += _rec(0x0031, struct.pack("<I", 0))       # MODULEOFFSET: source starts at 0
        d += _rec(0x001E, struct.pack("<I", 0))
        d += _rec(0x002C, struct.pack("<H", 0xFFFF))
        d += struct.pack("<HI", 0x0021 if kind == "procedural" else 0x0022, 0)
        d += struct.pack("<HI", 0x002B, 0)            # module terminator
    d += struct.pack("<HI", 0x0010, 0)                # dir terminator
    return bytes(d)


DOC_BASES = {"workbook": "0{00020819-0000-0000-C000-000000000046}",
             "sheet": "0{00020820-0000-0000-C000-000000000046}"}


def _module_source(name: str, kind: str, base: str | None, body: str) -> bytes:
    lines = [f'Attribute VB_Name = "{name}"']
    if kind == "document":
        lines += [f'Attribute VB_Base = "{base}"', "Attribute VB_GlobalNameSpace = False",
                  "Attribute VB_Creatable = False", "Attribute VB_PredeclaredId = True",
                  "Attribute VB_Exposed = True", "Attribute VB_TemplateDerived = False",
                  "Attribute VB_Customizable = True"]
    text = "\r\n".join(lines) + "\r\n" + body.replace("\r\n", "\n").replace("\n", "\r\n")
    if not text.endswith("\r\n"):
        text += "\r\n"
    return text.encode("cp1252")


def vba_streams(sheet_code_names: list[str], module_name: str, module_body: str) -> dict[str, bytes]:
    mods: list[tuple[str, str, str | None, str]] = [("ThisWorkbook", "document", DOC_BASES["workbook"], "")]
    for cn in sheet_code_names:
        mods.append((cn, "document", DOC_BASES["sheet"], ""))
    mods.append((module_name, "procedural", None, module_body))
    streams: dict[str, bytes] = {}
    streams["VBA/_VBA_PROJECT"] = struct.pack("<HHBH", 0x61CC, 0xFFFF, 0, 0)
    streams["VBA/dir"] = ovba_compress(_dir_stream([(m[0], m[1]) for m in mods]))
    for name, kind, base, body in mods:
        streams[f"VBA/{name}"] = ovba_compress(_module_source(name, kind, base, body))
    proj = ['ID="{00000000-0000-0000-0000-000000000000}"']
    for name, kind, _b, _ in mods:
        proj.append(f"Document={name}/&H00000000" if kind == "document" else f"Module={name}")
    proj += ['Name="VBAProject"', 'HelpContextID="0"', 'VersionCompatible32="393222000"', "",
             "[Host Extender Info]", "&H00000001={3832D640-CF90-11CF-8E43-00A0C911005A};VBE;&H00000000", "",
             "[Workspace]"]
    proj += [f"{m[0]}=0, 0, 0, 0, C" for m in mods]
    streams["PROJECT"] = ("\r\n".join(proj) + "\r\n").encode("cp1252")
    wm = bytearray()
    for name, *_ in mods:
        wm += name.encode("cp1252") + b"\x00" + name.encode("utf-16-le") + b"\x00\x00"
    wm += b"\x00\x00"
    streams["PROJECTwm"] = bytes(wm)
    return streams


# ------------------------------------------------------------------ MS-CFB writer

SECT = 512
MINI = 64
CUTOFF = 4096
FREESECT, ENDOFCHAIN, FATSECT = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD
NOSTREAM = 0xFFFFFFFF


def _cfb_key(name: str) -> tuple[int, str]:
    return (len(name), name.upper())


class _Node:
    def __init__(self, name: str, kind: int) -> None:
        self.name, self.kind = name, kind  # kind: 1 storage, 2 stream, 5 root
        self.children: dict[str, _Node] = {}
        self.data = b""
        self.id = 0
        self.left = self.right = self.child = NOSTREAM
        self.start = ENDOFCHAIN
        self.size = 0


def _balanced(nodes: list[_Node]) -> int:
    if not nodes:
        return NOSTREAM
    mid = len(nodes) // 2
    n = nodes[mid]
    n.left = _balanced(nodes[:mid])
    n.right = _balanced(nodes[mid + 1:])
    return n.id


def build_cfb(streams: dict[str, bytes]) -> bytes:
    root = _Node("Root Entry", 5)
    for path, data in sorted(streams.items()):
        parts = path.split("/")
        cur = root
        for p in parts[:-1]:
            cur = cur.children.setdefault(p, _Node(p, 1))
        leaf = _Node(parts[-1], 2)
        leaf.data = data
        cur.children[parts[-1]] = leaf
    order: list[_Node] = []

    def walk(n: _Node) -> None:
        n.id = len(order)
        order.append(n)
        for k in sorted(n.children, key=_cfb_key):
            walk(n.children[k])

    walk(root)
    for n in order:
        kids = sorted(n.children.values(), key=lambda c: _cfb_key(c.name))
        n.child = _balanced(kids)

    # mini stream
    mini = bytearray()
    minifat: list[int] = []
    big: list[_Node] = []
    for n in order:
        if n.kind != 2:
            continue
        n.size = len(n.data)
        if n.size < CUTOFF:
            if n.size == 0:
                n.start = ENDOFCHAIN
                continue
            first = len(mini) // MINI
            count = (n.size + MINI - 1) // MINI
            mini += n.data + b"\x00" * (count * MINI - n.size)
            for i in range(count):
                minifat.append(first + i + 1 if i < count - 1 else ENDOFCHAIN)
            n.start = first
        else:
            big.append(n)

    def nsect(nbytes: int) -> int:
        return (nbytes + SECT - 1) // SECT

    dir_bytes = len(order) * 128
    n_dir = nsect(dir_bytes)
    n_minifat = nsect(len(minifat) * 4) if minifat else 0
    n_mini = nsect(len(mini)) if mini else 0
    n_big = sum(nsect(n.size) for n in big)
    content = n_dir + n_minifat + n_mini + n_big
    n_fat = 1
    while n_fat * (SECT // 4) < content + n_fat:
        n_fat += 1
    if n_fat > 109:
        raise ValueError("too large for a header-only DIFAT")
    fat: list[int] = [FATSECT] * n_fat
    body = bytearray()

    def alloc(data: bytes, count: int) -> int:
        start = len(fat)
        for i in range(count):
            fat.append(start + i + 1 if i < count - 1 else ENDOFCHAIN)
        body.extend(data + b"\x00" * (count * SECT - len(data)))
        return start

    dir_start_placeholder = len(fat)
    # reserve directory sectors now; fill after start sectors are known
    for i in range(n_dir):
        fat.append(dir_start_placeholder + i + 1 if i < n_dir - 1 else ENDOFCHAIN)
    body.extend(b"\x00" * (n_dir * SECT))
    minifat_start = ENDOFCHAIN
    if minifat:
        minifat_start = alloc(b"".join(struct.pack("<I", v) for v in minifat), n_minifat)
    if mini:
        root.start = alloc(bytes(mini), n_mini)
        root.size = len(mini)
    for n in big:
        n.start = alloc(n.data, nsect(n.size))
    while len(fat) % (SECT // 4):
        fat.append(FREESECT)
    # directory
    d = bytearray()
    for n in order:
        name16 = n.name.encode("utf-16-le") + b"\x00\x00"
        e = bytearray(128)
        e[0:len(name16)] = name16
        struct.pack_into("<HBB", e, 64, len(name16), n.kind, 1)
        struct.pack_into("<III", e, 68, n.left, n.right, n.child)
        struct.pack_into("<I", e, 116, n.start if (n.kind == 2 or n.kind == 5) else 0)
        struct.pack_into("<Q", e, 120, n.size if n.kind != 1 else 0)
        d += e
    while len(d) % SECT:
        e = bytearray(128)
        struct.pack_into("<III", e, 68, NOSTREAM, NOSTREAM, NOSTREAM)
        d += e
    off = (dir_start_placeholder - n_fat) * SECT
    body[off:off + len(d)] = d
    fat_bytes = b"".join(struct.pack("<I", v) for v in fat)
    hdr = bytearray(512)
    hdr[0:8] = bytes.fromhex("D0CF11E0A1B11AE1")
    struct.pack_into("<HHHHH", hdr, 24, 0x003E, 0x0003, 0xFFFE, 9, 6)
    struct.pack_into("<I", hdr, 44, n_fat)
    struct.pack_into("<I", hdr, 48, dir_start_placeholder)
    struct.pack_into("<I", hdr, 56, CUTOFF)
    struct.pack_into("<II", hdr, 60, minifat_start, n_minifat)
    struct.pack_into("<II", hdr, 68, ENDOFCHAIN, 0)
    difat = list(range(n_fat)) + [FREESECT] * (109 - n_fat)
    struct.pack_into("<109I", hdr, 76, *difat)
    return bytes(hdr) + fat_bytes + bytes(body)


def vba_project_bin(sheet_code_names: list[str], module_name: str, module_body: str) -> bytes:
    return build_cfb(vba_streams(sheet_code_names, module_name, module_body))
