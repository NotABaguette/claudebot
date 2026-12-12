import { EventEmitter } from "node:events";
import { type Server, createServer } from "node:http";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { type LaneTransport, type ModelReply, setLaneTransport } from "../src/chatlane.ts";
import { LIVESHEET_LIMITS, attachLiveSheet, nextcloudCookies, nextcloudUser, parseRange, resetLiveSheet, sameOrigin, sheetTools } from "../src/livesheet.ts";
import { type Harness, makeHarness, until } from "./helpers.ts";

let h: Harness;
let nc: Server;
let ncSeen: { cookie?: string; ocs?: string }[];

beforeEach(async () => {
  h = makeHarness();
  ncSeen = [];
  nc = createServer((req, res) => {
    ncSeen.push({ cookie: req.headers.cookie, ocs: req.headers["ocs-apirequest"] as string });
    const ok = req.url === "/ocs/v2.php/cloud/user?format=json" && req.headers["ocs-apirequest"] === "true" && /nc_session_id=good/.test(req.headers.cookie ?? "");
    res.writeHead(ok ? 200 : 401, { "content-type": "application/json" });
    res.end(JSON.stringify(ok ? { ocs: { meta: { statuscode: 200 }, data: { id: "sara", "display-name": "Sara K" } } } : { ocs: { meta: { statuscode: 997 } } }));
  });
  await new Promise<void>((r) => nc.listen(0, "127.0.0.1", r));
  const a = nc.address();
  h.ctx.env.NEXTCLOUD_INTERNAL_URL = `http://127.0.0.1:${typeof a === "object" && a ? a.port : 0}`;
});

afterEach(async () => {
  resetLiveSheet();
  setLaneTransport(null);
  await new Promise((r) => nc.close(r));
});

describe("Nextcloud sign-in", () => {
  it("refuses without a valid Nextcloud session", async () => {
    expect(await nextcloudUser(h.ctx, undefined)).toBeNull();
    expect(await nextcloudUser(h.ctx, "nc_session_id=bad")).toBeNull();
    // Forge's own cookies are never forwarded, and alone they are no session at all
    expect(await nextcloudUser(h.ctx, "__Host-forge_session=operator")).toBeNull();
    h.ctx.env.NEXTCLOUD_INTERNAL_URL = undefined;
    expect(await nextcloudUser(h.ctx, "nc_session_id=good")).toBeNull();
  });

  it("accepts a Nextcloud user, forwarding only Nextcloud's cookies, and caches the answer", async () => {
    const cookie = "__Host-forge_session=operator; nc_session_id=good; oc_token=t";
    expect(await nextcloudUser(h.ctx, cookie)).toEqual({ id: "sara", name: "Sara K" });
    expect(ncSeen.at(-1)).toEqual({ cookie: "nc_session_id=good; oc_token=t", ocs: "true" });
    const n = ncSeen.length;
    await nextcloudUser(h.ctx, cookie);
    expect(ncSeen.length).toBe(n);
    expect(nextcloudCookies("a=1; __Host-office_session=x")).toBe("a=1");
  });

  it("checks the socket's origin against the host", () => {
    expect(sameOrigin("https://cloud.example", "cloud.example")).toBe(true);
    expect(sameOrigin("https://evil.example", "cloud.example")).toBe(false);
    expect(sameOrigin(undefined, "cloud.example")).toBe(false);
  });
});

class FakePlugin extends EventEmitter {
  sent: any[] = [];
  /** How the fake editor answers each operation. */
  answer: (name: string, args: any) => unknown = () => ({});
  send(data: string) {
    const m = JSON.parse(data);
    this.sent.push(m);
    if (m.type === "tool") setImmediate(() => this.emit("message", JSON.stringify({ type: "result", id: m.id, ok: true, data: this.answer(m.name, m.args) })));
  }
  close() {
    this.emit("close");
  }
  ask(text: string) {
    this.emit("message", JSON.stringify({ type: "ask", text }));
  }
}

function toolUse(name: string, input: unknown): ModelReply {
  return { message: { role: "assistant", content: [{ type: "tool_use", id: `tu_${name}`, name, input }] }, stopReason: "tool_use", model: "m", inputTokens: 1, outputTokens: 1 };
}
const words = (text: string): ModelReply => ({ message: { role: "assistant", content: [{ type: "text", text }] }, stopReason: "end_turn", model: "m", inputTokens: 1, outputTokens: 1 });

describe("tool relay", () => {
  it("relays the bot's sheet tools to the plugin, keeps prior cells for Undo all, and streams the reply", async () => {
    const bodies: any[] = [];
    const script = [toolUse("sheet_read", { range: "Data!A1:B2" }), toolUse("sheet_write", { range: "Data!C1:C2", values: [[3], [7]] }), words("Totals are in C1:C2.")];
    const transport: LaneTransport = async (_ctx, body, onText) => {
      bodies.push(JSON.parse(JSON.stringify(body)));
      const r = script.shift()!;
      const text = (r.message.content as { type: string; text?: string }[]).find((b) => b.type === "text")?.text;
      if (text) onText(text);
      return r;
    };
    setLaneTransport(transport);
    const plugin = new FakePlugin();
    plugin.answer = (name) =>
      name === "read" ? { values: [[1, 2], [3, 4]], formulas: [[1, 1, "=A2+1"]] } : name === "snapshot" ? { cells: [[{ v: "" }], [{ f: "=A1" }]] } : {};
    const chatId = await attachLiveSheet(h.ctx, plugin, { id: "sara", name: "Sara K" }, { key: "doc-1", title: "Budget.xlsx" });
    expect(sheetTools.owns(chatId)).toBe(true);
    plugin.ask("Add totals");
    await until(() => plugin.sent.some((m) => m.type === "done"));

    // the bot only had the sheet tools
    expect(bodies[0].tools.map((t: { name: string }) => t.name)).toEqual(["sheet_list", "sheet_used_range", "sheet_read", "sheet_write", "sheet_set_formula", "sheet_insert_rows", "sheet_delete_rows", "sheet_highlight"]);
    const ops = plugin.sent.filter((m) => m.type === "tool").map((m) => [m.name, m.args.label, !!m.quiet]);
    expect(ops).toEqual([
      ["read", "Data!A1:B2", false],
      ["snapshot", "Data!C1:C2", true],
      ["write", "Data!C1:C2", false],
    ]);
    expect(plugin.sent.find((m) => m.name === "write").args.data).toEqual([[3], [7]]);
    // the read result reached the model, formulas keyed by cell
    const readResult = JSON.stringify(bodies[1].messages.at(-1));
    expect(readResult).toContain('\\"B2\\":\\"=A2+1\\"');
    expect(plugin.sent.filter((m) => m.type === "text").map((m) => m.text).join("")).toContain("Totals are in C1:C2.");
    expect(plugin.sent.find((m) => m.type === "done")).toMatchObject({ changes: ["Data!C1:C2"], undo: 1 });

    // Undo all puts back exactly what was there
    plugin.emit("message", JSON.stringify({ type: "undo" }));
    await until(() => plugin.sent.some((m) => m.type === "undone"));
    const restore = plugin.sent.find((m) => m.name === "restore");
    expect(restore.args).toMatchObject({ op: "restore", sheet: "Data", r1: 1, c1: 3, cells: [[{ v: "" }], [{ f: "=A1" }]] });
    expect(plugin.sent.find((m) => m.type === "undone")).toMatchObject({ ok: true, steps: 1 });
  });

  it("says so when the editor is not open", async () => {
    expect((await sheetTools.run("ls_000000000000000000000000", "sheet_list", {})).isError).toBe(true);
  });
});

describe("size limits", () => {
  it("refuses ranges, writes and row counts over the limits before anything reaches the editor", async () => {
    const plugin = new FakePlugin();
    const chatId = await attachLiveSheet(h.ctx, plugin, { id: "sara", name: "Sara K" }, { key: "doc-2" });
    const big = await sheetTools.run(chatId, "sheet_read", { range: "A1:Z1000" });
    expect(big.isError).toBe(true);
    expect(big.text).toMatch(new RegExp(`at most ${LIVESHEET_LIMITS.readCells} cells`));
    const values = Array.from({ length: 2001 }, () => [1]);
    expect((await sheetTools.run(chatId, "sheet_write", { range: "A1:A2001", values })).isError).toBe(true);
    expect((await sheetTools.run(chatId, "sheet_write", { range: "A1:A2", values: [[1]] })).text).toMatch(/2 row/);
    expect((await sheetTools.run(chatId, "sheet_write", { range: "A1", values: [["=1+1"]] })).text).toMatch(/sheet_set_formula/);
    expect((await sheetTools.run(chatId, "sheet_insert_rows", { row: 1, count: 501 })).isError).toBe(true);
    expect((await sheetTools.run(chatId, "sheet_read", { range: "A1:B; DROP" })).isError).toBe(true);
    expect(plugin.sent.filter((m) => m.type === "tool")).toEqual([]);
    expect(parseRange("'My sheet'!$b$2:a1")).toMatchObject({ sheet: "My sheet", a1: "A1:B2", rows: 2, cols: 2 });
  });
});
