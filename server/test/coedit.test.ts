import { readFileSync } from "node:fs";
import { type Server, createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { join } from "node:path";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { handle } from "../src/index.ts";
import { signJwt, verifyJwt } from "../src/coedit.ts";
import { type Harness, makeHarness, req } from "./helpers.ts";

/** Live co-editing: ONLYOFFICE Docs and the Desk are mocked; configs, callbacks, saves, conflicts and the agents' queue. */

const SECRET = "jwt-secret-0123456789-abcdefghijklmnop";
let ds: Server;
let dsBase = "";
let dsBody = Buffer.from("EDITED BY PEOPLE");
let deskSrv: Server;
let deskBase = "";

// ---- the mock Desk: files with ETags, open sessions, cell reads and edits ----
interface File {
  data: Buffer;
  etag: number;
  cells: Record<string, unknown>;
}
let files: Record<string, File> = {};
let open = new Map<string, string>();
const deskCalls: { method: string; url: string; ifMatch?: string; actor?: string; body?: string }[] = [];

beforeAll(async () => {
  ds = createServer((r, res) => {
    if (r.url === "/cache/files/out.docx") return void res.writeHead(200, { "content-type": "application/octet-stream" }).end(dsBody);
    res.writeHead(404).end();
  });
  await new Promise<void>((ok) => ds.listen(0, "127.0.0.1", ok));
  dsBase = `http://127.0.0.1:${(ds.address() as AddressInfo).port}`;
  deskSrv = createServer(async (r, res) => {
    const chunks: Buffer[] = [];
    for await (const c of r) chunks.push(c as Buffer);
    const raw = Buffer.concat(chunks);
    const u = new URL(r.url ?? "/", "http://x");
    deskCalls.push({ method: r.method ?? "", url: u.pathname + u.search, ifMatch: r.headers["if-match"] as string | undefined, actor: r.headers["x-forge-actor"] as string | undefined, body: raw.toString().slice(0, 500) });
    const send = (code: number, body: unknown) => void res.writeHead(code, { "content-type": "application/json" }).end(JSON.stringify(body));
    const path = u.searchParams.get("path") ?? "";
    if (u.pathname === "/api/v1/coedit/sessions") {
      const b = JSON.parse(raw.toString() || "{}");
      if (b.open) open.set(b.path, b.by);
      else open.delete(b.path);
      return send(200, { open: [...open].map(([p, by]) => ({ path: p, by })) });
    }
    if (u.pathname === "/api/v1/files/stat") return files[path] ? send(200, { path, etag: `e${files[path].etag}` }) : send(404, { error: "no file" });
    if (u.pathname === "/api/v1/files/raw" && r.method === "GET") return void res.writeHead(200, { etag: `"e${files[path].etag}"` }).end(files[path].data);
    if (u.pathname === "/api/v1/files/raw" && r.method === "PUT") {
      if (u.searchParams.get("new") === "1") {
        files[path] = { data: raw, etag: 1, cells: {} };
        return send(200, { path, etag: "e1" });
      }
      const f = files[path];
      if (!f || r.headers["if-match"] !== `"e${f.etag}"`) return send(412, { error: "changed", code: "file_changed_since_base" });
      f.data = raw;
      f.etag++;
      return send(200, { path, etag: `e${f.etag}` });
    }
    if (u.pathname === "/api/v1/files/op") {
      const b = JSON.parse(raw.toString());
      const f = files[b.path];
      if (b.op === "read") return send(200, { cells: Object.entries(f.cells).filter(([k]) => k.startsWith(`${b.sheet}!`)).map(([k, value]) => ({ cell: k.split("!")[1], value })) });
      if (open.has(b.path)) return send(423, { error: "file is open in the live editor", code: "file_locked" });
      if (b.expected_etag && b.expected_etag !== `e${f.etag}`) return send(412, { error: "changed", code: "file_changed_since_base" });
      if (b.op === "xlsx_edit") for (const e of b.edits) f.cells[`${e.sheet}!${e.cell}`] = e.value;
      if (b.op === "write_text") f.data = Buffer.from(b.content);
      f.etag++;
      return send(200, { path: b.path, etag: `e${f.etag}` });
    }
    send(404, { error: "not found" });
  });
  await new Promise<void>((ok) => deskSrv.listen(0, "127.0.0.1", ok));
  deskBase = `http://127.0.0.1:${(deskSrv.address() as AddressInfo).port}`;
});
afterAll(async () => {
  await new Promise((ok) => ds.close(ok));
  await new Promise((ok) => deskSrv.close(ok));
});

let h: Harness;
beforeEach(async () => {
  h = makeHarness();
  files = {
    "/Team/report.docx": { data: Buffer.from("ORIGINAL"), etag: 1, cells: {} },
    "/Team/budget.xlsx": { data: Buffer.from("PK"), etag: 1, cells: { "Budget!B2": 1200, "Budget!B3": 90 } },
  };
  open = new Map();
  deskCalls.length = 0;
  dsBody = Buffer.from("EDITED BY PEOPLE");
  await handle(req("PUT", "/bots/bot_a", { id: "bot_a", name: "Ada", emoji: "🧪", role: "helper", mode: "fast", machine: "off", webSearch: false }), h.ctx);
  await handle(req("PUT", "/chats/c1", { id: "c1", title: "Finance", botIds: ["bot_a"] }), h.ctx);
  h.ctx.env.DESK_URL = deskBase;
  expect((await call("POST", "/settings/office/connect", {})).status).toBe(200);
});
afterEach(async () => {
  await h.settle();
});
const call = async (method: string, path: string, body?: unknown, token?: string | null) => {
  const r = await handle(req(method, path, body, token), h.ctx);
  const text = await r.text();
  let parsed: any = text;
  try {
    parsed = JSON.parse(text);
  } catch {}
  return { status: r.status, body: parsed, raw: text };
};
const setUp = () => call("PUT", "/settings/office/editor", { url: dsBase, callbackUrl: "http://forge.internal:8787", jwtSecret: SECRET });
const callback = (cb: string, payload: Record<string, unknown>, o: { token?: string | null } = {}) => {
  const u = new URL(cb);
  return call("POST", u.pathname + u.search, o.token === null ? payload : { ...payload, token: o.token ?? signJwt(payload, SECRET) }, null);
};

describe("live co-editing (ONLYOFFICE)", () => {
  it("keeps the JWT secret in the vault and refuses to open until it is set up", async () => {
    expect((await call("POST", "/coedit/open", { path: "/Team/report.docx" })).status).toBe(409);
    expect((await call("PUT", "/settings/office/editor", { jwtSecret: "short" })).status).toBe(400);
    const v = await setUp();
    expect(v.body).toMatchObject({ ready: true, hasSecret: true, url: dsBase });
    expect(v.raw).not.toContain(SECRET);
    expect(readFileSync(join(h.ctx.env.DATA_DIR, "office", "onlyoffice.json"), "utf8")).not.toContain(SECRET);
    expect((await call("GET", "/settings/office/editor")).raw).not.toContain(SECRET);
  });

  it("signs the editor config, joins one session per file, and names agents as track-changes authors", async () => {
    await setUp();
    const human = (await call("POST", "/coedit/open", { path: "/Team/report.docx" })).body;
    expect(human.apiJs).toBe(`${dsBase}/web-apps/apps/api/documents/api.js`);
    const cfg = human.config;
    expect(cfg.documentType).toBe("word");
    expect(cfg.editorConfig.callbackUrl).toMatch(/^http:\/\/forge\.internal:8787\/coedit\/callback\/ced_/);
    expect(cfg.editorConfig.coEditing).toEqual({ mode: "fast", change: true });
    expect(cfg.editorConfig.customization.review.trackChanges).toBe(false);
    const { token, ...unsigned } = cfg;
    expect(verifyJwt(token, SECRET)).toMatchObject(JSON.parse(JSON.stringify(unsigned)));
    const agent = (await call("POST", "/coedit/open", { path: "/Team/report.docx", botId: "bot_a" })).body;
    expect(agent.config.document.key).toBe(cfg.document.key); // the same live session
    expect(agent.config.editorConfig.user).toEqual({ id: "agent:bot_a", name: "Ada (AI)" });
    expect(agent.config.editorConfig.customization.review.trackChanges).toBe(true);
    expect(open.get("/Team/report.docx")).toBe("Ada (AI)");
    expect((await call("POST", "/coedit/open", { path: "/Team/notes.zip" })).status).toBe(400);
    expect((await call("POST", "/coedit/open", { path: "/Team/../etc/passwd.docx" })).status).toBe(400);
    // the file URL: the session's HMAC, no app token
    const fileUrl = new URL(cfg.document.url);
    expect((await call("GET", fileUrl.pathname + "?t=wrong", undefined, null)).status).toBe(403);
    const got = await call("GET", fileUrl.pathname + fileUrl.search, undefined, null);
    expect(got.status).toBe(200);
    expect(got.raw).toBe("ORIGINAL");
  });

  it("checks callbacks, shows who is editing, saves a version with If-Match, then applies the agents' queue with conflict checks", async () => {
    await setUp();
    const cfg = (await call("POST", "/coedit/open", { path: "/Team/budget.xlsx" })).body.config;
    const cb = cfg.editorConfig.callbackUrl;
    const key = cfg.document.key;
    expect((await callback(cb, { key, status: 1, users: ["owner"] }, { token: null })).status).toBe(403);
    expect((await callback(cb, { key, status: 1, users: ["owner"] }, { token: signJwt({ key, status: 1 }, "another-secret-0123456789abcdefghij") })).status).toBe(403);
    expect((await callback(cb, { key: "other", status: 1, users: [] })).status).toBe(404);
    expect((await callback(cb.replace(/t=[^&]+/, "t=forged"), { key, status: 1, users: [] })).status).toBe(403);
    expect((await callback(cb, { key, status: 1, users: ["owner"] })).body).toEqual({ error: 0 });
    const sessions = (await call("GET", "/coedit/sessions?path=/Team/budget.xlsx")).body.sessions;
    expect(sessions[0]).toMatchObject({ status: "open", editors: [{ id: "owner", name: "Owner" }] });
    // a bot's changes while people edit: queued, not written
    const { runQueueTool } = await import("../src/coedit.ts");
    const ok = await runQueueTool(h.ctx, { chatId: "c1", botId: "bot_a", author: "bot:Ada" }, { path: "/Team/budget.xlsx", op: "xlsx_edit", edits: [{ sheet: "Budget", cell: "B3", value: "95", prior: "90" }], base_etag: "e1" });
    expect(ok.text).toMatch(/^Queued/);
    const clash = await runQueueTool(h.ctx, { chatId: "c1", botId: "bot_a", author: "bot:Ada" }, { path: "/Team/budget.xlsx", op: "xlsx_edit", edits: [{ sheet: "Budget", cell: "B2", value: "1300", prior: "1200" }], base_etag: "e1" });
    expect(clash.text).toMatch(/^Queued/);
    expect(files["/Team/budget.xlsx"].cells["Budget!B3"]).toBe(90);
    // a person changed B2 in the editor; everyone leaves; ONLYOFFICE sends the result
    files["/Team/budget.xlsx"].cells["Budget!B2"] = 1250;
    const saved = await callback(cb, { key, status: 2, users: ["owner"], url: `${dsBase}/cache/files/out.docx` });
    expect(saved.body).toEqual({ error: 0 });
    const put = deskCalls.find((c) => c.method === "PUT" && c.url.startsWith("/api/v1/files/raw"));
    expect(put).toMatchObject({ ifMatch: '"e1"', actor: "editor:Owner" });
    expect(files["/Team/budget.xlsx"].data.toString()).toBe("EDITED BY PEOPLE");
    expect(open.has("/Team/budget.xlsx")).toBe(false);
    // the queue ran after the save: B3 untouched by people -> applied; B2 changed by a person -> conflict and a review task
    expect(files["/Team/budget.xlsx"].cells["Budget!B3"]).toBe("95");
    expect(files["/Team/budget.xlsx"].cells["Budget!B2"]).toBe(1250);
    const q = (await call("GET", "/coedit/queue?path=/Team/budget.xlsx")).body.queue as { status: string; note: string }[];
    expect(q.map((x) => x.status).sort()).toEqual(["applied", "conflict"]);
    expect(q.find((x) => x.status === "conflict")?.note).toContain("Budget!B2");
    const task = await h.ctx.db.prepare("SELECT title FROM todos WHERE chat_id = 'c1' AND title LIKE 'Review:%'").first<{ title: string }>();
    expect(task?.title).toContain("budget.xlsx");
    expect((await call("GET", "/coedit/sessions?path=/Team/budget.xlsx")).body.sessions[0]).toMatchObject({ status: "closed", versions: 1, queued: 0 });
  });

  it("never overwrites a file changed outside the session: the editor's result becomes a conflict copy", async () => {
    await setUp();
    const cfg = (await call("POST", "/coedit/open", { path: "/Team/report.docx" })).body.config;
    files["/Team/report.docx"] = { data: Buffer.from("CHANGED IN NEXTCLOUD"), etag: 7, cells: {} };
    const r = await callback(cfg.editorConfig.callbackUrl, { key: cfg.document.key, status: 2, users: ["owner"], url: `${dsBase}/cache/files/out.docx` });
    expect(r.body).toEqual({ error: 0 });
    expect(files["/Team/report.docx"].data.toString()).toBe("CHANGED IN NEXTCLOUD");
    const copy = Object.keys(files).find((p) => p.startsWith("/Team/report (edited "));
    expect(copy).toMatch(/\.docx$/);
    expect(files[copy!].data.toString()).toBe("EDITED BY PEOPLE");
    expect((await call("GET", "/coedit/sessions?path=/Team/report.docx")).body.sessions[0]).toMatchObject({ status: "conflict" });
  });

  it("downloads saved files from ONLYOFFICE only, and applies at once when the file isn't open", async () => {
    await setUp();
    const cfg = (await call("POST", "/coedit/open", { path: "/Team/report.docx" })).body.config;
    const r = await callback(cfg.editorConfig.callbackUrl, { key: cfg.document.key, status: 2, users: [], url: "http://169.254.169.254/latest/meta-data" });
    expect(r.body).toEqual({ error: 1 });
    expect(files["/Team/report.docx"].data.toString()).toBe("ORIGINAL");
    // closing without changes releases the file
    expect((await callback(cfg.editorConfig.callbackUrl, { key: cfg.document.key, status: 4, users: [] })).body).toEqual({ error: 0 });
    expect(open.size).toBe(0);
    const { runQueueTool } = await import("../src/coedit.ts");
    const now = await runQueueTool(h.ctx, { chatId: "c1", author: "bot:Ada" }, { path: "/Team/report.docx", op: "write_text", content: "AGENT", base_etag: "e1" });
    expect(now.text).toMatch(/^Applied now/);
    const stale = await runQueueTool(h.ctx, { chatId: "c1", author: "bot:Ada" }, { path: "/Team/report.docx", op: "write_text", content: "AGAIN", base_etag: "e1" });
    expect(stale).toMatchObject({ isError: true });
    expect(stale.text).toMatch(/conflict/);
  });

  it("fetches a saved file named by ONLYOFFICE's public address on its internal one", async () => {
    await call("PUT", "/settings/office/editor", { url: "http://office.example.invalid/ds", internalUrl: dsBase, callbackUrl: "http://forge.internal:8787", jwtSecret: SECRET });
    const cfg = (await call("POST", "/coedit/open", { path: "/Team/report.docx" })).body.config;
    const r = await callback(cfg.editorConfig.callbackUrl, { key: cfg.document.key, status: 2, users: [], url: "http://office.example.invalid/ds/cache/files/out.docx" });
    expect(r.body).toEqual({ error: 0 });
    expect(files["/Team/report.docx"].data.toString()).toBe("EDITED BY PEOPLE");
  });

  it("verifies HS256 only", () => {
    const t = signJwt({ a: 1 }, SECRET);
    expect(verifyJwt(t, SECRET)).toEqual({ a: 1 });
    const none = `${Buffer.from('{"alg":"none"}').toString("base64url")}.${t.split(".")[1]}.`;
    expect(() => verifyJwt(none, SECRET)).toThrow();
    expect(() => verifyJwt(t.slice(0, -2) + "xx", SECRET)).toThrow();
    expect(() => verifyJwt(signJwt({ exp: 1 }, SECRET), SECRET)).toThrow(/expired/);
  });
});
