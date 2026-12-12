import { readFileSync } from "node:fs";
import { inflateRawSync } from "node:zlib";

/**
 * Cell-level before/after for two .xlsx files, without dependencies: a small zip reader (stored and deflated
 * entries, no zip64) and the few parts of SpreadsheetML that hold cells (workbook, its rels, shared strings,
 * worksheets). Read-only; anything it can't read gives an error the caller reports instead of a diff.
 */

export interface CellChange {
  sheet: string;
  cell: string;
  before: string;
  after: string;
}

const MAX_ENTRY = 64 * 1024 * 1024;

/** The entries of a zip; reading one inflates at most `budget` bytes (past it: TooLargeToDiff). */
export function unzip(buf: Buffer): Map<string, (budget?: number) => Buffer> {
  let eocd = -1;
  for (let i = buf.length - 22; i >= Math.max(0, buf.length - 65_557); i--) {
    if (buf.readUInt32LE(i) === 0x06054b50) {
      eocd = i;
      break;
    }
  }
  if (eocd < 0) throw new Error("not a zip file");
  const count = buf.readUInt16LE(eocd + 10);
  let p = buf.readUInt32LE(eocd + 16);
  const out = new Map<string, (budget?: number) => Buffer>();
  for (let n = 0; n < count; n++) {
    if (p + 46 > buf.length || buf.readUInt32LE(p) !== 0x02014b50) throw new Error("broken zip directory");
    const method = buf.readUInt16LE(p + 10);
    const comp = buf.readUInt32LE(p + 20);
    const size = buf.readUInt32LE(p + 24);
    const nameLen = buf.readUInt16LE(p + 28);
    const extra = buf.readUInt16LE(p + 30);
    const comment = buf.readUInt16LE(p + 32);
    const local = buf.readUInt32LE(p + 42);
    const name = buf.toString("utf8", p + 46, p + 46 + nameLen);
    p += 46 + nameLen + extra + comment;
    out.set(name, (budget = MAX_ENTRY) => {
      const cap = Math.min(budget, MAX_ENTRY);
      if (size > cap || comp === 0xffffffff) throw new TooLargeToDiff();
      if (buf.readUInt32LE(local) !== 0x04034b50) throw new Error("broken zip entry");
      const start = local + 30 + buf.readUInt16LE(local + 26) + buf.readUInt16LE(local + 28);
      const data = buf.subarray(start, start + comp);
      if (method === 0) return Buffer.from(data);
      if (method === 8) {
        // the declared size may lie (a zip bomb): inflating stops at the cap
        try {
          return inflateRawSync(data, { maxOutputLength: Math.max(1, cap) });
        } catch (e) {
          if ((e as NodeJS.ErrnoException).code === "ERR_BUFFER_TOO_LARGE" || e instanceof RangeError) throw new TooLargeToDiff();
          throw e;
        }
      }
      throw new Error(`unsupported zip method ${method}`);
    });
  }
  return out;
}

/** Thrown when a workbook is past the caps: the delivery says so instead of a diff. */
export class TooLargeToDiff extends Error {
  constructor() {
    super("too large to diff");
  }
}

/** Caps per workbook: the file itself, every part inflated together, and cells per sheet. */
export const XLSX_LIMITS = { fileBytes: 50 * 1024 * 1024, inflatedBytes: 50 * 1024 * 1024, cellsPerSheet: 200_000 };

const decode = (s: string) =>
  s.replace(/&(lt|gt|amp|quot|apos|#\d+|#x[0-9a-f]+);/gi, (_, e: string) => {
    const k = e.toLowerCase();
    if (k === "lt") return "<";
    if (k === "gt") return ">";
    if (k === "amp") return "&";
    if (k === "quot") return '"';
    if (k === "apos") return "'";
    return String.fromCodePoint(k.startsWith("#x") ? parseInt(k.slice(2), 16) : parseInt(k.slice(1), 10));
  });

const attr = (tag: string, name: string) => new RegExp(`\\s${name}="([^"]*)"`).exec(tag)?.[1];

interface Element {
  attrs: string; // the start tag's text after the name
  inner: string | null; // null for a self-closing element
}

/**
 * Every `<name ...>...</name>` or `<name .../>` in `xml`, in one linear pass of indexOf (no backtracking regex):
 * each search starts past the previous match, and a missing `>` or close tag ends the scan.
 */
function* elements(xml: string, name: string): Generator<Element> {
  const open = `<${name}`;
  const close = `</${name}>`;
  let pos = 0;
  for (;;) {
    const s = xml.indexOf(open, pos);
    if (s < 0) return;
    const after = xml.charCodeAt(s + open.length);
    // only this element: the name ends at whitespace, ">" or "/"
    if (!(after === 62 || after === 47 || after === 32 || after === 9 || after === 10 || after === 13)) {
      pos = s + open.length;
      continue;
    }
    const e = xml.indexOf(">", s + open.length);
    if (e < 0) return;
    if (xml.charCodeAt(e - 1) === 47) {
      yield { attrs: xml.slice(s + open.length, e - 1), inner: null };
      pos = e + 1;
      continue;
    }
    const c = xml.indexOf(close, e + 1);
    if (c < 0) return;
    yield { attrs: xml.slice(s + open.length, e), inner: xml.slice(e + 1, c) };
    pos = c + close.length;
  }
}

function first(xml: string, name: string): Element | undefined {
  for (const el of elements(xml, name)) return el;
  return undefined;
}

const texts = (xml: string) => {
  let out = "";
  for (const t of elements(xml, "t")) out += decode(t.inner ?? "");
  return out;
};

/** Every sheet's cells: sheet name -> cell ref -> shown content ("=FORMULA" or the value). Throws TooLargeToDiff past the caps. */
export function readCells(file: string | Buffer): Map<string, Map<string, string>> {
  const buf = typeof file === "string" ? readFileSync(file) : file;
  if (buf.length > XLSX_LIMITS.fileBytes) throw new TooLargeToDiff();
  const zip = unzip(buf);
  let budget = XLSX_LIMITS.inflatedBytes;
  const part = (name: string) => {
    const read = zip.get(name);
    if (!read) return undefined;
    const data = read(budget);
    budget -= data.length;
    return data.toString("utf8");
  };
  const workbook = part("xl/workbook.xml");
  if (!workbook) throw new Error("not an .xlsx workbook");
  const rels = new Map<string, string>();
  for (const r of elements(part("xl/_rels/workbook.xml.rels") ?? "", "Relationship")) {
    const id = attr(r.attrs, "Id");
    const target = attr(r.attrs, "Target");
    if (id && target) rels.set(id, target.startsWith("/") ? target.slice(1) : `xl/${target}`);
  }
  const shared: string[] = [];
  for (const si of elements(part("xl/sharedStrings.xml") ?? "", "si")) shared.push(texts(si.inner ?? ""));
  const out = new Map<string, Map<string, string>>();
  for (const sh of elements(workbook, "sheet")) {
    const name = decode(attr(sh.attrs, "name") ?? "");
    const target = rels.get(attr(sh.attrs, "r:id") ?? "");
    const xml = target ? part(target) : undefined;
    const cells = new Map<string, string>();
    out.set(name, cells);
    if (!xml) continue;
    let seen = 0;
    for (const c of elements(xml, "c")) {
      if (++seen > XLSX_LIMITS.cellsPerSheet) throw new TooLargeToDiff();
      const ref = attr(c.attrs, "r");
      if (!ref) continue;
      const inner = c.inner ?? "";
      const f = first(inner, "f");
      const v = first(inner, "v")?.inner ?? undefined;
      const t = attr(c.attrs, "t");
      let shown: string;
      if (f && f.inner !== null) shown = `=${decode(f.inner)}`;
      else if (f) shown = "=(shared formula)";
      else if (t === "s") shown = shared[Number(v)] ?? "";
      else if (t === "inlineStr") shown = texts(inner);
      else if (t === "b") shown = v === "1" ? "TRUE" : "FALSE";
      else shown = v === undefined ? "" : decode(v);
      if (shown !== "") cells.set(ref, shown);
    }
  }
  return out;
}

/** What changed, cell by cell (at most `limit` changes; `more` counts the rest). */
export function diffXlsx(before: string | Buffer, after: string | Buffer, limit = 500): { changes: CellChange[]; more: number } {
  const a = readCells(before);
  const b = readCells(after);
  const changes: CellChange[] = [];
  let more = 0;
  for (const sheet of new Set([...a.keys(), ...b.keys()])) {
    const x = a.get(sheet) ?? new Map<string, string>();
    const y = b.get(sheet) ?? new Map<string, string>();
    for (const cell of new Set([...x.keys(), ...y.keys()])) {
      const p = x.get(cell) ?? "";
      const q = y.get(cell) ?? "";
      if (p === q) continue;
      if (changes.length < limit) changes.push({ sheet, cell, before: p, after: q });
      else more++;
    }
  }
  const order = (r: string) => {
    const m = /^([A-Z]+)(\d+)$/.exec(r);
    return m ? Number(m[2]) * 20_000 + [...m[1]].reduce((n, ch) => n * 26 + ch.charCodeAt(0) - 64, 0) : 0;
  };
  changes.sort((p, q) => (p.sheet === q.sheet ? order(p.cell) - order(q.cell) : p.sheet < q.sheet ? -1 : 1));
  return { changes, more };
}
