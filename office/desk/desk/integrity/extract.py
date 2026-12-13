"""Schema-driven extraction with two independent passes and a citation for every value.

Pass A reads the text layer line by line: a field's label followed by its value, up to the next label of
the same document type; table rows are split into cells at wide gaps. Pass B reads the page geometry:
the words to the right of the label on the same baseline (or the line below), and table cells by the x
range of their column header. A team can swap pass B for a model (``second_pass``), which gets the
schema and the page text as untrusted data.

Each value carries a citation: file, page, box (points, top-left origin) and the exact text. Values are
normalised by type before the passes are compared; a disagreement is kept with both readings and
becomes a check that a human resolves.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from desk.integrity.expr import norm_text, to_date, to_number
from desk.integrity.pack import ColumnDef, DocTypeDef, FieldDef, Pack, TableDef

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Word:
    text: str
    box: Box
    page: int
    line: int


@dataclass
class Line:
    page: int
    words: list[Word]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def y(self) -> float:
        return self.words[0].box[1]


@dataclass(frozen=True)
class Citation:
    file: str
    page: int
    box: Box
    text: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "page": self.page,
            "box": [round(v, 1) for v in self.box],
            "text": self.text,
        }


@dataclass
class Reading:
    value: Any
    raw: str
    citation: Citation | None


@dataclass
class FieldResult:
    name: str
    value: Any
    a: Reading | None
    b: Reading | None
    agree: bool
    resolved_by: str | None = None

    def as_dict(self) -> dict[str, Any]:
        def r(x: Reading | None) -> dict[str, Any] | None:
            return (
                None
                if x is None
                else {
                    "value": x.value,
                    "raw": x.raw,
                    "citation": x.citation.as_dict() if x.citation else None,
                }
            )

        return {
            "name": self.name,
            "value": self.value,
            "agree": self.agree,
            "a": r(self.a),
            "b": r(self.b),
            "resolved_by": self.resolved_by,
        }


@dataclass
class Extraction:
    file: str
    doc_type: str
    fields: dict[str, FieldResult] = field(default_factory=dict)
    tables: dict[str, list[dict[str, FieldResult]]] = field(default_factory=dict)

    def values(self) -> dict[str, Any]:
        """The document as the rules see it: field values, and tables as lists of row dicts."""
        out: dict[str, Any] = {k: f.value for k, f in self.fields.items()}
        for t, rows in self.tables.items():
            out[t] = [{k: c.value for k, c in row.items()} for row in rows]
        return out

    def disagreements(self) -> list[tuple[str, FieldResult]]:
        out = [(k, f) for k, f in self.fields.items() if not f.agree]
        for t, rows in self.tables.items():
            for i, row in enumerate(rows, 1):
                out += [(f"{t}[{i}].{k}", c) for k, c in row.items() if not c.agree]
        return out

    def as_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "doc_type": self.doc_type,
            "fields": {k: f.as_dict() for k, f in self.fields.items()},
            "tables": {
                t: [{k: c.as_dict() for k, c in row.items()} for row in rows]
                for t, rows in self.tables.items()
            },
        }


# ---------------------------------------------------------------------------- reading pages


def read_lines(data: bytes, max_pages: int = 30) -> list[Line]:
    """The visible words of a PDF grouped into lines (hidden text is stripped by the text layer)."""
    from desk.pdf.ingest import ingest
    from desk.pdf.textlayer import page_words

    doc = ingest(data)
    lines: list[Line] = []
    for p in range(1, min(doc.page_count, max_pages) + 1):
        by: dict[int, list[Word]] = {}
        for w in page_words(doc, p).words:
            for part in split_label_word(Word(w.text, tuple(w.box_pt), p, w.line)):  # type: ignore[arg-type]
                by.setdefault(w.line, []).append(part)
        for k in sorted(by):
            lines.append(Line(p, sorted(by[k], key=lambda w: w.box[0])))
    return lines


def split_label_word(w: Word) -> list[Word]:
    """'Total:514.70' (a label glued to its value by a tight gap) becomes 'Total:' and '514.70'."""
    m = re.fullmatch(r"([^\W\d][\w/.-]*:)(\S+)", w.text)
    if not m or w.text.startswith("http"):
        return [w]
    x0, y0, x1, y1 = w.box
    cut = x0 + (x1 - x0) * len(m.group(1)) / len(w.text)
    return [
        Word(m.group(1), (x0, y0, cut, y1), w.page, w.line),
        Word(m.group(2), (cut, y0, x1, y1), w.page, w.line),
    ]


def lines_from_text(text: str) -> list[Line]:
    """Lines from plain text (a model's OCR, a .txt): boxes are synthetic, one character = 5 pt."""
    out = []
    for i, ln in enumerate(text.splitlines()):
        words = []
        for m in re.finditer(r"\S+", ln):
            words.append(Word(m.group(), (m.start() * 5.0, i * 12.0, m.end() * 5.0, i * 12.0 + 10), 1, i))
        if words:
            out.append(Line(1, words))
    return out


def full_text(lines: Sequence[Line]) -> str:
    return "\n".join(ln.text for ln in lines)


def classify(lines: Sequence[Line], pack: Pack) -> str | None:
    """The document type whose detect phrases best match the first page; None if none does."""
    first = norm_text(" ".join(ln.text for ln in lines if ln.page == 1))
    best, score = None, 0
    for d in pack.document_types:
        s = sum(len(p) for p in d.detect if norm_text(p) and f" {norm_text(p)} " in f" {first} ")
        if s > score:
            best, score = d.id, s
    return best


# ---------------------------------------------------------------------------- normalising


def normalise(value: str | None, ftype: str) -> Any:
    if value is None:
        return None
    v = value.strip().strip(":").strip()
    if not v:
        return None
    if ftype in ("number", "money"):
        return to_number(v)
    if ftype == "date":
        d = to_date(v)
        return d.isoformat() if d else None
    if ftype == "code":
        return re.sub(r"\s+", "", v).upper()
    return " ".join(v.split())


def _box(words: Sequence[Word]) -> Box:
    return (
        min(w.box[0] for w in words),
        min(w.box[1] for w in words),
        max(w.box[2] for w in words),
        max(w.box[3] for w in words),
    )


def _tokens(s: str) -> list[str]:
    return [t for t in (norm_text(x) for x in s.split()) if t]


def _find_label(line: Line, label: str) -> int | None:
    """Index of the first word after the label's words in the line, or None."""
    lt = _tokens(label)
    wt = [norm_text(w.text) for w in line.words]
    n = len(lt)
    for i in range(len(wt) - n + 1):
        if wt[i : i + n] == lt:
            return i + n
    return None


# ---------------------------------------------------------------------------- pass A: text lines


def _all_labels(dt: DocTypeDef) -> list[str]:
    return sorted({lab for f in dt.fields for lab in f.labels}, key=len, reverse=True)


def pass_a_field(lines: Sequence[Line], f: FieldDef, dt: DocTypeDef, file: str) -> Reading | None:
    others = [lab for lab in _all_labels(dt) if lab not in f.labels]
    for lab in sorted(f.labels, key=len, reverse=True):
        for ln in lines:
            j = _find_label(ln, lab)
            if j is None:
                continue
            rest = ln.words[j:]
            # stop at the next label of this document type on the same line
            cut = len(rest)
            for o in others:
                k = _find_label(Line(ln.page, rest), o)
                if k is not None:
                    cut = min(cut, k - len(_tokens(o)))
            rest = [w for w in rest[:cut] if w.text.strip(":")]
            if not rest:
                continue
            raw = " ".join(w.text for w in rest)
            val = normalise(raw, f.type)
            if f.pattern and val is not None and not re.fullmatch(f.pattern, str(val)):
                continue
            return Reading(val, raw, Citation(file, ln.page, _box(rest), raw))
    return None


# ---------------------------------------------------------------------------- pass B: geometry

GAP = 24.0  # points: a wider gap ends a value


def pass_b_field(lines: Sequence[Line], f: FieldDef, file: str) -> Reading | None:
    words = [w for ln in lines for w in ln.words]
    for lab in sorted(f.labels, key=len, reverse=True):
        lt = _tokens(lab)
        for idx in range(len(words)):
            seq = words[idx : idx + len(lt)]
            if [norm_text(x.text) for x in seq] != lt:
                continue
            end = seq[-1]
            same = sorted(
                (
                    x
                    for x in words
                    if x.page == end.page and x.box[0] >= end.box[2] - 0.5 and _overlap_y(x.box, end.box)
                ),
                key=lambda x: x.box[0],
            )
            picked: list[Word] = []
            prev = end.box[2]
            for x in same:
                if x.text in (":",):
                    prev = x.box[2]
                    continue
                if x.box[0] - prev > GAP:
                    break
                picked.append(x)
                prev = x.box[2]
            if not picked:  # the value under the label
                below = [
                    x
                    for x in words
                    if x.page == end.page
                    and 0 < x.box[1] - end.box[3] < 16
                    and x.box[0] < end.box[2] + 60
                    and x.box[2] > seq[0].box[0] - 5
                ]
                picked = sorted(below, key=lambda x: x.box[0])
            if not picked:
                continue
            raw = " ".join(x.text for x in picked).strip(": ")
            val = normalise(raw, f.type)
            if f.pattern and val is not None and not re.fullmatch(f.pattern, str(val)):
                continue
            return Reading(val, raw, Citation(file, end.page, _box(picked), raw))
    return None


def _overlap_y(a: Box, b: Box) -> bool:
    return min(a[3], b[3]) - max(a[1], b[1]) > 0.4 * min(a[3] - a[1], b[3] - b[1])


# ---------------------------------------------------------------------------- tables


def _header(lines: Sequence[Line], t: TableDef) -> tuple[int, list[tuple[ColumnDef, float]]] | None:
    for i, ln in enumerate(lines):
        anchors = []
        for c in t.columns:
            for lab in c.labels:
                j = _find_label(ln, lab)
                if j is not None:
                    anchors.append((c, ln.words[j - len(_tokens(lab))].box[0]))
                    break
        if len(anchors) >= max(2, (len(t.columns) + 1) // 2):
            return i, sorted(anchors, key=lambda a: a[1])
    return None


def _rows(lines: Sequence[Line], start: int, t: TableDef, extra_stops: Sequence[str] = ()) -> list[Line]:
    out = []
    stops = [*t.stop, *extra_stops]
    prev_y = lines[start].y
    for ln in lines[start + 1 :]:
        if ln.page != lines[start].page or ln.y - prev_y > 40:
            break
        if any(_find_label(ln, s) is not None for s in stops):
            break
        out.append(ln)
        prev_y = ln.y
    return out


def table_pass_a(
    lines: Sequence[Line], t: TableDef, file: str, stops: Sequence[str] = ()
) -> list[dict[str, Reading]]:
    """Cells split at gaps wider than 12 pt, matched to the columns in order."""
    h = _header(lines, t)
    if not h:
        return []
    start, anchors = h
    out = []
    for ln in _rows(lines, start, t, stops):
        cells: list[list[Word]] = [[ln.words[0]]]
        for w in ln.words[1:]:
            if w.box[0] - cells[-1][-1].box[2] > 12:
                cells.append([w])
            else:
                cells[-1].append(w)
        if len(cells) != len(anchors):
            out.append({})
            continue
        row = {}
        for (c, _x), ws in zip(anchors, cells, strict=False):
            raw = " ".join(w.text for w in ws)
            row[c.name] = Reading(normalise(raw, c.type), raw, Citation(file, ln.page, _box(ws), raw))
        out.append(row)
    return out


def table_pass_b(
    lines: Sequence[Line], t: TableDef, file: str, stops: Sequence[str] = ()
) -> list[dict[str, Reading]]:
    """Each word goes to the column whose header range holds its centre."""
    h = _header(lines, t)
    if not h:
        return []
    start, anchors = h
    edges = [x - 6 for _c, x in anchors] + [10_000.0]
    out = []
    for ln in _rows(lines, start, t, stops):
        groups: dict[str, list[Word]] = {}
        for w in ln.words:
            cx = (w.box[0] + w.box[2]) / 2
            for k, (c, _x) in enumerate(anchors):
                if edges[k] <= cx < edges[k + 1]:
                    groups.setdefault(c.name, []).append(w)
                    break
        row = {}
        for c, _x in anchors:
            ws = groups.get(c.name, [])
            if ws:
                raw = " ".join(w.text for w in ws)
                row[c.name] = Reading(normalise(raw, c.type), raw, Citation(file, ln.page, _box(ws), raw))
        out.append(row)
    return out


# ---------------------------------------------------------------------------- both passes

SecondPass = Callable[[DocTypeDef, Sequence[Line], str], dict[str, Any]]


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) < 1e-6
    if isinstance(a, str) and isinstance(b, str):
        return norm_text(a) == norm_text(b)
    return a == b


def _combine(name: str, a: Reading | None, b: Reading | None) -> FieldResult:
    va, vb = (a.value if a else None), (b.value if b else None)
    if va is None and vb is None:
        return FieldResult(name, None, a, b, True)
    if va is not None and vb is not None and _same(va, vb):
        return FieldResult(name, va, a, b, True)
    # one pass found nothing: the value stands, but is flagged as read only once
    return FieldResult(name, None, a, b, False)


def _from_model(
    dt: DocTypeDef, out: dict[str, Any], file: str
) -> tuple[dict[str, Reading | None], dict[str, list[dict[str, Reading]]]]:
    fields: dict[str, Reading | None] = {}
    for f in dt.fields:
        v = out.get(f.name)
        fields[f.name] = None if v in (None, "") else Reading(normalise(str(v), f.type), str(v), None)
    tables: dict[str, list[dict[str, Reading]]] = {}
    for t in dt.tables:
        rows = out.get(t.name) or []
        types = {c.name: c.type for c in t.columns}
        tables[t.name] = [
            {
                k: Reading(normalise(str(v), types[k]), str(v), None)
                for k, v in r.items()
                if k in types and v not in (None, "")
            }
            for r in rows
            if isinstance(r, dict)
        ]
    return fields, tables


def extract(
    lines: Sequence[Line], dt: DocTypeDef, file: str, second_pass: SecondPass | None = None
) -> Extraction:
    ex = Extraction(file, dt.id)
    if second_pass is not None:
        b_fields, b_tables = _from_model(dt, second_pass(dt, lines, file), file)
    else:
        b_fields = {f.name: pass_b_field(lines, f, file) for f in dt.fields}
        b_tables = {t.name: table_pass_b(lines, t, file, _all_labels(dt)) for t in dt.tables}
    for f in dt.fields:
        ex.fields[f.name] = _combine(f.name, pass_a_field(lines, f, dt, file), b_fields.get(f.name))
    for t in dt.tables:
        a_rows = table_pass_a(lines, t, file, _all_labels(dt))
        b_rows = b_tables.get(t.name, [])
        rows = []
        for i in range(max(len(a_rows), len(b_rows))):
            ra = a_rows[i] if i < len(a_rows) else {}
            rb = b_rows[i] if i < len(b_rows) else {}
            rows.append({c.name: _combine(c.name, ra.get(c.name), rb.get(c.name)) for c in t.columns})
        ex.tables[t.name] = rows
    return ex
