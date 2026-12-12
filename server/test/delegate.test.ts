import { mkdirSync, readFileSync, writeFileSync, existsSync } from "node:fs";
import { join } from "node:path";
import { crc32, deflateRawSync } from "node:zlib";
import { beforeEach, describe, expect, it } from "vitest";
import { getTask, parseReport, snapshot, undoTask } from "../src/delegate.ts";
import { handle } from "../src/index.ts";
import { diffXlsx } from "../src/xlsxdiff.ts";
import { type Harness, makeHarness, req } from "./helpers.ts";

/** A minimal zip (deflated entries) as Excel writes them. */
export function zip(files: Record<string, string>): Buffer {
  const locals: Buffer[] = [];
  const central: Buffer[] = [];
  let off = 0;
  for (const [name, text] of Object.entries(files)) {
    const raw = Buffer.from(text);
    const data = deflateRawSync(raw);
    const n = Buffer.from(name);
    const crc = crc32(raw);
    const lh = Buffer.alloc(30);
    lh.writeUInt32LE(0x04034b50, 0);
    lh.writeUInt16LE(20, 4);
    lh.writeUInt16LE(8, 8);
    lh.writeUInt32LE(crc, 14);
    lh.writeUInt32LE(data.length, 18);
    lh.writeUInt32LE(raw.length, 22);
    lh.writeUInt16LE(n.length, 26);
    const ch = Buffer.alloc(46);
    ch.writeUInt32LE(0x02014b50, 0);
    ch.writeUInt16LE(20, 4);
    ch.writeUInt16LE(20, 6);
    ch.writeUInt16LE(8, 10);
    ch.writeUInt32LE(crc, 16);
    ch.writeUInt32LE(data.length, 20);
    ch.writeUInt32LE(raw.length, 24);
    ch.writeUInt16LE(n.length, 28);
    ch.writeUInt32LE(off, 42);
    locals.push(lh, n, data);
    central.push(ch, n);
    off += 30 + n.length + data.length;
  }
  const cd = Buffer.concat(central);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(central.length / 2, 8);
  end.writeUInt16LE(central.length / 2, 10);
  end.writeUInt32LE(cd.length, 12);
  end.writeUInt32LE(off, 16);
  return Buffer.concat([...locals, cd, end]);
}

export function xlsx(cells: string): Buffer {
  return zip({
    "xl/workbook.xml": `<workbook><sheets><sheet name="Accounts" sheetId="1" r:id="rId1"/></sheets></workbook>`,
    "xl/_rels/workbook.xml.rels": `<Relationships><Relationship Id="rId1" Type="x" Target="worksheets/sheet1.xml"/></Relationships>`,
    "xl/sharedStrings.xml": `<sst><si><t>Rent</t></si><si><t>Power &amp; water</t></si></sst>`,
    "xl/worksheets/sheet1.xml": `<worksheet><sheetData><row r="1">${cells}</row></sheetData></worksheet>`,
  });
}

let h: Harness;
let shared: string;

beforeEach(async () => {
  h = makeHarness();
  shared = join(h.dataDir, "shared");
  mkdirSync(join(shared, "Books"), { recursive: true });
  h.ctx.env.OFFICE_SHARED_DIR = shared;
});

describe("xlsx cell diff", () => {
  it("reports value and formula changes cell by cell", () => {
    const a = join(h.dataDir, "a.xlsx");
    const b = join(h.dataDir, "b.xlsx");
    writeFileSync(a, xlsx(`<c r="A1" t="s"><v>0</v></c><c r="B1"><v>100</v></c><c r="C1"><f>B1*2</f><v>200</v></c>`));
    writeFileSync(b, xlsx(`<c r="A1" t="s"><v>1</v></c><c r="B1"><v>120</v></c><c r="C1"><f>B1*2</f><v>200</v></c><c r="D1"><f>SUM(B1:C1)</f></c>`));
    const d = diffXlsx(a, b);
    expect(d.changes).toEqual([
      { sheet: "Accounts", cell: "A1", before: "Rent", after: "Power & water" },
      { sheet: "Accounts", cell: "B1", before: "100", after: "120" },
      { sheet: "Accounts", cell: "D1", before: "", after: "=SUM(B1:C1)" },
    ]);
    expect(d.more).toBe(0);
  });
});

describe("delegated tasks", () => {
  async function delivered(report: string) {
    const dir = join(shared, "Books");
    writeFileSync(join(dir, "accounts.xlsx"), xlsx(`<c r="B1"><v>100</v></c>`));
    writeFileSync(join(dir, "notes.txt"), "keep");
    const runId = "run_test1";
    const base = join(h.dataDir, "office", "tasks", runId);
    const before = snapshot(dir, join(base, "before"));
    writeFileSync(join(base, "task.json"), JSON.stringify({ runId, chatId: "chat_1", folder: "Books", task: "book March", createdAt: new Date().toISOString(), before }));
    await h.ctx.db.prepare("INSERT INTO runs (id, chat_id, kind, status, title, created_at) VALUES (?, 'chat_1', 'run', 'running', 'book March', ?)").bind(runId, new Date().toISOString()).run();
    // the team works: one cell changed, a new file, an audit log line (not part of the delivery)
    writeFileSync(join(dir, "accounts.xlsx"), xlsx(`<c r="B1"><v>130</v></c>`));
    writeFileSync(join(dir, "march-summary.txt"), "new");
    writeFileSync(join(dir, "_forge_audit.log"), "B1 100 -> 130\n");
    expect((await getTask(h.ctx, runId)).delivery).toBeUndefined();
    await h.ctx.db.prepare("UPDATE runs SET status = 'done' WHERE id = ?").bind(runId).run();
    await h.ctx.db.prepare("INSERT INTO run_events (run_id, seq, json) VALUES (?, 1, ?)").bind(runId, JSON.stringify({ id: "m1", kind: "message", bot: "Booker", text: report })).run();
    return { runId, dir };
  }

  it("delivers the report, the discrepancies and the cell-level changes, and Undo all restores", async () => {
    const report = 'Booked March.\n\n```json\n{"discrepancies":[{"issue":"Invoice 17 is 30 more than the ledger","source":"inv-17.pdf","page":2}]}\n```';
    const { runId, dir } = await delivered(report);
    const t = await getTask(h.ctx, runId);
    expect(t.delivery!.summary).toBe("Booked March.");
    expect(t.delivery!.discrepancies).toEqual([{ issue: "Invoice 17 is 30 more than the ledger", source: "inv-17.pdf", page: 2 }]);
    expect(t.delivery!.files.map((f) => [f.path, f.change])).toEqual([
      ["accounts.xlsx", "changed"],
      ["march-summary.txt", "added"],
    ]);
    expect(t.delivery!.files[0].cells).toEqual([{ sheet: "Accounts", cell: "B1", before: "100", after: "130" }]);

    const u = await undoTask(h.ctx, runId);
    expect(u.undo).toMatchObject({ restored: ["accounts.xlsx"], moved: ["march-summary.txt"], skipped: [] });
    expect(diffXlsx(join(h.dataDir, "office", "tasks", runId, "before", "accounts.xlsx"), join(dir, "accounts.xlsx")).changes).toEqual([]);
    expect(existsSync(join(dir, "march-summary.txt"))).toBe(false);
    expect(readFileSync(join(dir, "notes.txt"), "utf8")).toBe("keep");
    await expect(undoTask(h.ctx, runId)).rejects.toThrow(/already undone/);
  });

  it("leaves a file someone changed after the delivery alone", async () => {
    const { runId, dir } = await delivered("Done.");
    await getTask(h.ctx, runId);
    writeFileSync(join(dir, "accounts.xlsx"), xlsx(`<c r="B1"><v>999</v></c>`));
    const u = await undoTask(h.ctx, runId);
    expect(u.undo!.skipped).toEqual(["accounts.xlsx"]);
    expect(diffXlsx(join(h.dataDir, "office", "tasks", runId, "before", "accounts.xlsx"), join(dir, "accounts.xlsx")).changes[0].after).toBe("999");
  });

  it("parses a report without a JSON block as all summary", () => {
    expect(parseReport("Just words.")).toEqual({ summary: "Just words.", discrepancies: [] });
  });

  it("the Tasks routes need the operator", async () => {
    expect((await handle(req("GET", "/office/tasks", undefined, null), h.ctx)).status).toBe(401);
    const r = await handle(req("GET", "/office/tasks"), h.ctx);
    expect(r.status).toBe(200);
    expect(((await r.json()) as { folders: string[] }).folders).toEqual(["Books"]);
    expect((await handle(req("POST", "/office/tasks", { chatId: "nope", folder: "../etc", task: "x" }), h.ctx)).status).toBe(400);
  });
});
