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

export function unzip(buf: Buffer): Map<string, () => Buffer> {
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
  const out = new Map<string, () => Buffer>();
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
    out.set(name, () => {
      if (size > MAX_ENTRY || comp === 0xffffffff) throw new Error(`${name} is too large`);
      if (buf.readUInt32LE(local) !== 0x04034b50) throw new Error("broken zip entry");
      const start = local + 30 + buf.readUInt16LE(local + 26) + buf.readUInt16LE(local + 28);
      const data = buf.subarray(start, start + comp);
      if (method === 0) return Buffer.from(data);
      if (method === 8) return inflateRawSync(data, { maxOutputLength: MAX_ENTRY });
      throw new Error(`unsupported zip method ${method}`);
    });
  }
  return out;
}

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
const texts = (xml: string) => [...xml.matchAll(/<t(?:\s[^>]*)?>([\s\S]*?)<\/t>/g)].map((m) => decode(m[1])).join("");

/** Every sheet's cells: sheet name -> cell ref -> shown content ("=FORMULA" or the value). */
export function readCells(file: string): Map<string, Map<string, string>> {
  const zip = unzip(readFileSync(file));
  const part = (name: string) => zip.get(name)?.().toString("utf8");
  const workbook = part("xl/workbook.xml");
  if (!workbook) throw new Error("not an .xlsx workbook");
  const rels = new Map<string, string>();
  for (const m of (part("xl/_rels/workbook.xml.rels") ?? "").matchAll(/<Relationship\b[^>]*>/g)) {
    const id = attr(m[0], "Id");
    const target = attr(m[0], "Target");
    if (id && target) rels.set(id, target.startsWith("/") ? target.slice(1) : `xl/${target}`);
  }
  const shared = [...(part("xl/sharedStrings.xml") ?? "").matchAll(/<si>([\s\S]*?)<\/si>/g)].map((m) => texts(m[1]));
  const out = new Map<string, Map<string, string>>();
  for (const m of workbook.matchAll(/<sheet\b[^>]*>/g)) {
    const name = decode(attr(m[0], "name") ?? "");
    const target = rels.get(attr(m[0], "r:id") ?? "");
    const xml = target ? part(target) : undefined;
    const cells = new Map<string, string>();
    out.set(name, cells);
    if (!xml) continue;
    for (const c of xml.matchAll(/<c\b([^>]*?)(?:\/>|>([\s\S]*?)<\/c>)/g)) {
      const ref = attr(c[1], "r");
      if (!ref) continue;
      const inner = c[2] ?? "";
      const f = /<f(?:\s[^>]*)?>([\s\S]*?)<\/f>/.exec(inner);
      const v = /<v>([\s\S]*?)<\/v>/.exec(inner)?.[1];
      const t = attr(c[1], "t");
      let shown: string;
      if (f) shown = `=${decode(f[1])}`;
      else if (/<f\b[^>]*\/>/.test(inner)) shown = "=(shared formula)";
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
export function diffXlsx(before: string, after: string, limit = 500): { changes: CellChange[]; more: number } {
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
