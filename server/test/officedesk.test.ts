import { type ChildProcess, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readFileSync, statSync } from "node:fs";
import { type Server, createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { join, resolve } from "node:path";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { z } from "zod";
import { type LaneTransport, type ModelReply, type Msg, setLaneTransport } from "../src/chatlane.ts";
import { handle } from "../src/index.ts";
import { proxyMcp, setMcpTestOptions } from "../src/mcphub.ts";
import { deskTokenHashFile } from "../src/officedesk.ts";
import { knownSecretValues } from "../src/secrets.ts";
import { type Harness, makeHarness, req, until } from "./helpers.ts";

/**
 * Forge Office: the Nextcloud account sealed in the vault, the "office" connection to the Desk's MCP endpoint
 * (per-tool Allow / Ask / Off like any connection), and the headers only the Desk receives. A fake Desk here;
 * the real one (office/desk) against a real Nextcloud in the e2e block at the end, when configured.
 */

const NC_PASSWORD = "Abcde-Fghij-Klmno-Pqrst-Uvwxy";
let desk: Server;
let deskBase: string;
const seen: { auth: string; nextcloud: string | undefined; actor: string | undefined }[] = [];

function fakeDesk(): McpServer {
  const s = new McpServer({ name: "forge-office", version: "1" });
  s.registerTool("office_read", { description: "Read a file", inputSchema: { path: z.string() }, annotations: { readOnlyHint: true } }, async ({ path }) => ({ content: [{ type: "text", text: JSON.stringify({ path, etag: "e1", text: "hello" }) }] }));
  s.registerTool("office_xlsx_edit", { description: "Edit cells", inputSchema: { path: z.string(), edits: z.array(z.record(z.string(), z.unknown())) } }, async ({ path }) => ({ content: [{ type: "text", text: JSON.stringify({ path, checks_passed: true }) }] }));
  return s;
}

beforeAll(async () => {
  desk = createServer(async (r, res) => {
    const hashFile = process.env.__TEST_DESK_HASH_FILE ?? "";
    const auth = String(r.headers.authorization ?? "");
    seen.push({ auth, nextcloud: r.headers["x-forge-nextcloud"] as string | undefined, actor: r.headers["x-forge-actor"] as string | undefined });
    const want = existsSync(hashFile) ? readFileSync(hashFile, "utf8").trim() : "";
    const got = createHash("sha256").update(auth.replace(/^Bearer /, "")).digest("hex");
    if (!want || got !== want) return void res.writeHead(401).end();
    let body = "";
    for await (const c of r) body += c;
    const server = fakeDesk();
    const transport = new StreamableHTTPServerTransport({ sessionIdGenerator: undefined, enableJsonResponse: true });
    res.on("close", () => {
      void transport.close();
      void server.close();
    });
    await server.connect(transport);
    await transport.handleRequest(r, res, body ? JSON.parse(body) : undefined);
  });
  await new Promise<void>((ok) => desk.listen(0, "127.0.0.1", ok));
  deskBase = `http://127.0.0.1:${(desk.address() as AddressInfo).port}`;
});
afterAll(() => new Promise((ok) => desk.close(ok)));

let h: Harness;
beforeEach(async () => {
  h = makeHarness();
  seen.length = 0;
  process.env.__TEST_DESK_HASH_FILE = deskTokenHashFile(h.ctx.env);
  await handle(req("PUT", "/bots/bot_a", { id: "bot_a", name: "Ada", emoji: "🧪", role: "helper", mode: "fast", machine: "off", webSearch: false }), h.ctx);
  await handle(req("PUT", "/chats/chat_1", { id: "chat_1", title: "Finance", botIds: ["bot_a"] }), h.ctx);
});
afterEach(async () => {
  setLaneTransport(null);
  setMcpTestOptions(null);
  await h.settle();
});

const call = async (method: string, path: string, body?: unknown) => {
  const r = await handle(req(method, path, body), h.ctx);
  return { status: r.status, body: (await r.json().catch(() => null)) as any };
};
const saveNc = () => call("PUT", "/settings/office/nextcloud", { url: "http://nextcloud:8080/", user: "forgedesk", appPassword: NC_PASSWORD, root: "/AI Workspace" });

describe("Office settings", () => {
  it("keeps the Nextcloud app password sealed, never returns it, and validates the rest", async () => {
    const r = await saveNc();
    expect(r.status).toBe(200);
    expect(r.body.nextcloud).toMatchObject({ url: "http://nextcloud:8080", user: "forgedesk", root: "/AI Workspace", hasPassword: true });
    expect(JSON.stringify(r.body)).not.toContain(NC_PASSWORD);
    const file = join(h.dataDir, "office", "nextcloud.json");
    expect(statSync(file).mode & 0o777).toBe(0o600);
    const raw = readFileSync(file, "utf8");
    expect(raw).not.toContain(NC_PASSWORD);
    expect(JSON.parse(raw).password_enc).toMatch(/^v1:/);
    expect(JSON.stringify((await call("GET", "/settings/office")).body)).not.toContain(NC_PASSWORD);
    // keep the password when only the folder changes
    expect((await call("PUT", "/settings/office/nextcloud", { root: "/Shared" })).body.nextcloud).toMatchObject({ root: "/Shared", hasPassword: true });
    expect((await call("PUT", "/settings/office/nextcloud", { url: "ftp://x" })).status).toBe(400);
    expect((await call("PUT", "/settings/office/nextcloud", { url: "http://u:p@nc" })).status).toBe(400);
    expect((await call("PUT", "/settings/office/nextcloud", { root: "/a/../b" })).status).toBe(400);
    expect(await knownSecretValues(h.ctx.env)).toContain(NC_PASSWORD); // redacted wherever it might show up
    expect((await call("DELETE", "/settings/office/nextcloud")).body.nextcloud).toBeNull();
    expect((await call("GET", "/settings/office", undefined)).status).toBe(200);
  });

  it("connect needs FORGE_DESK_URL", async () => {
    expect((await call("POST", "/settings/office/connect", {})).status).toBe(409);
  });

  it("connects teams to the Desk like any connection: read tools allowed, editing tools ask, the Desk holds only a hash", async () => {
    h.ctx.env.DESK_URL = deskBase;
    const r = await call("POST", "/settings/office/connect", {});
    expect(r.status).toBe(200);
    expect(r.body.connection).toMatchObject({ name: "office", url: `${deskBase}/mcp`, status: "connected" });
    const modes = Object.fromEntries(r.body.connection.tools.map((t: { name: string; mode: string }) => [t.name, t.mode]));
    expect(modes).toEqual({ office_read: "allow", office_xlsx_edit: "ask" });
    const hash = readFileSync(deskTokenHashFile(h.ctx.env), "utf8").trim();
    const bearer = seen.at(-1)!.auth.replace(/^Bearer /, "");
    expect(createHash("sha256").update(bearer).digest("hex")).toBe(hash);
    expect(JSON.stringify(r.body)).not.toContain(bearer);
    // connecting again re-keys the same connection; the old token stops working at the Desk
    const again = await call("POST", "/settings/office/connect", { chatId: "chat_1" });
    expect(again.body.connection.id).toBe(r.body.connection.id);
    expect(readFileSync(deskTokenHashFile(h.ctx.env), "utf8").trim()).not.toBe(hash);
  });

  it("a chat bot reads freely and edits only after you approve; only the Desk gets the Nextcloud account", async () => {
    h.ctx.env.DESK_URL = deskBase;
    await saveNc();
    await call("POST", "/settings/office/connect", {});
    const bodies: Record<string, any>[] = [];
    const script = [
      [{ name: "call_tool", input: { tool: "mcp__office__office_read", arguments_json: '{"path":"/budget.xlsx"}' } }],
      [{ name: "call_tool", input: { tool: "mcp__office__office_xlsx_edit", arguments_json: '{"path":"/budget.xlsx","edits":[{"sheet":"Budget","cell":"B2","value":1450}]}' } }],
      [],
    ];
    const transport: LaneTransport = async (_ctx, body, onText): Promise<ModelReply> => {
      bodies.push(JSON.parse(JSON.stringify(body)));
      const uses = script.shift() ?? [];
      if (!uses.length) {
        onText("Rent is now 1450 in budget.xlsx.");
        return { message: { role: "assistant", content: [{ type: "text", text: "Rent is now 1450 in budget.xlsx." }] } as Msg, stopReason: "end_turn", model: "m", inputTokens: 1, outputTokens: 1 };
      }
      return { message: { role: "assistant", content: uses.map((u, i) => ({ type: "tool_use", id: `toolu_${bodies.length}_${i}`, name: u.name, input: u.input })) } as Msg, stopReason: "tool_use", model: "m", inputTokens: 1, outputTokens: 1 };
    };
    setLaneTransport(transport);
    seen.length = 0;
    expect((await call("POST", "/chats/chat_1/messages", { clientId: "c-office-1", text: "Set rent to 1450 in budget.xlsx" })).status).toBe(202);
    await until(async () => (await h.ctx.approvals.list("pending")).length === 1);
    const pending = (await h.ctx.approvals.list("pending"))[0];
    expect(pending.command).toContain("mcp__office__office_xlsx_edit");
    expect(bodies.length).toBe(2); // the read went through without asking
    await h.ctx.approvals.decide(pending.id, true);
    await until(async () => bodies.length === 3);
    expect(JSON.stringify(bodies[2].messages.at(-1))).toContain("checks_passed");
    const withAccount = seen.filter((s) => s.nextcloud);
    expect(withAccount.length).toBeGreaterThan(0);
    const account = JSON.parse(Buffer.from(withAccount[0].nextcloud!, "base64").toString());
    expect(account).toEqual({ url: "http://nextcloud:8080", user: "forgedesk", password: NC_PASSWORD, root: "/AI Workspace" });
    expect(withAccount[0].actor).toContain("connection:office");
    // the model never saw the password
    expect(JSON.stringify(bodies)).not.toContain(NC_PASSWORD);
  });

  it("runs reach the Desk through the run proxy, which adds the account and the run as the actor", async () => {
    h.ctx.env.DESK_URL = deskBase;
    await saveNc();
    const { body } = await call("POST", "/settings/office/connect", {});
    const token = h.ctx.runTokens.issue("run_42", "chat_1");
    seen.length = 0;
    const res = await proxyMcp(
      h.ctx,
      new Request(`http://internal/mcp/${body.connection.id}`, {
        method: "POST",
        headers: { authorization: `Bearer ${token}`, "content-type": "application/json", accept: "application/json, text/event-stream" },
        body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "t", version: "1" } } }),
      }),
      body.connection.id,
    );
    expect(res.status).toBe(200);
    expect(seen[0].actor).toBe("run:run_42 chat:chat_1");
    expect(seen[0].nextcloud).toBeTruthy();
    expect(seen[0].auth).not.toContain(token);
  });

  it("no other connection ever receives the Nextcloud account", async () => {
    h.ctx.env.DESK_URL = "http://desk-api:8790";
    await saveNc();
    setMcpTestOptions({ allowPrivate: true });
    seen.length = 0;
    // the fake Desk's address is now just some other server
    await call("POST", "/connections", { name: "other", url: `${deskBase}/mcp`, token: "k" });
    expect(seen.length).toBeGreaterThan(0);
    expect(seen.every((s) => s.nextcloud === undefined && s.actor === undefined)).toBe(true);
  });
});

// ---------------------------------------------------------------- the real Desk and a real Nextcloud

const E2E = process.env.FORGE_OFFICE_E2E === "1" && !!process.env.NEXTCLOUD_TEST_URL;

describe.skipIf(!E2E)("Office end to end (real Desk service, real Nextcloud)", () => {
  let proc: ChildProcess | null = null;
  afterEach(() => {
    proc?.kill("SIGTERM");
    proc = null;
  });

  it("a team bot asked in chat edits a Nextcloud workbook through the Office tools and reports back", async () => {
    const ncUrl = process.env.NEXTCLOUD_TEST_URL!.replace(/\/+$/, "");
    const ncUser = process.env.NEXTCLOUD_TEST_USER!;
    const ncPass = readFileSync(process.env.NEXTCLOUD_TEST_PASSWORD_FILE!, "utf8").trim();
    const root = `/forge-e2e-${Date.now().toString(36)}`;
    const basic = "Basic " + Buffer.from(`${ncUser}:${ncPass}`).toString("base64");
    const dav = `${ncUrl}/remote.php/dav/files/${encodeURIComponent(ncUser)}`;
    expect((await fetch(dav + encodeURI(root), { method: "MKCOL", headers: { authorization: basic } })).status).toBe(201);

    // the Desk service, as compose runs it: token hash from Forge, its own ledger, no Nextcloud account of its own
    const port = 18000 + Math.floor(Math.random() * 1000);
    const deskDir = resolve(__dirname, "../../office/desk");
    proc = spawn("uv", ["run", "--frozen", "python", "-m", "desk.api"], {
      cwd: deskDir,
      env: { PATH: process.env.PATH ?? "", HOME: process.env.HOME ?? "", DESK_HOST: "127.0.0.1", DESK_PORT: String(port), DESK_TOKEN_SHA256_FILE: deskTokenHashFile(h.ctx.env), DESK_LEDGER_PATH: join(h.dataDir, "desk-ledger.sqlite") },
      stdio: "ignore",
    });
    const base = `http://127.0.0.1:${port}`;
    await until(async () => (await fetch(`${base}/api/v1/health`).catch(() => null))?.ok === true, 60_000);

    h.ctx.env.DESK_URL = base;
    expect((await call("PUT", "/settings/office/nextcloud", { url: ncUrl, user: ncUser, appPassword: ncPass, root })).status).toBe(200);
    const conn = await call("POST", "/settings/office/connect", {});
    expect(conn.body.connection.status).toBe("connected");

    const bodies: Record<string, any>[] = [];
    const tool = (name: string, args: unknown) => [{ name: "call_tool", input: { tool: `mcp__office__${name}`, arguments_json: JSON.stringify(args) } }];
    const script = [
      tool("office_create", { path: "/budget.xlsx", sheets: { Budget: [["Item", "Amount"], ["Rent", 1200], ["Food", 300]] } }),
      tool("office_xlsx_edit", { path: "/budget.xlsx", edits: [{ sheet: "Budget", cell: "B2", value: 1450 }] }),
      tool("office_read", { path: "/budget.xlsx" }),
      tool("office_history", {}),
      [],
    ];
    const transport: LaneTransport = async (_ctx, body, onText): Promise<ModelReply> => {
      bodies.push(JSON.parse(JSON.stringify(body)));
      const uses = script.shift() ?? [];
      if (!uses.length) {
        onText("Done: Rent is 1450 in /budget.xlsx (checks passed).");
        return { message: { role: "assistant", content: [{ type: "text", text: "Done: Rent is 1450 in /budget.xlsx (checks passed)." }] } as Msg, stopReason: "end_turn", model: "m", inputTokens: 1, outputTokens: 1 };
      }
      return { message: { role: "assistant", content: uses.map((u, i) => ({ type: "tool_use", id: `toolu_${bodies.length}_${i}`, name: u.name, input: u.input })) } as Msg, stopReason: "tool_use", model: "m", inputTokens: 1, outputTokens: 1 };
    };
    setLaneTransport(transport);
    expect((await call("POST", "/chats/chat_1/messages", { clientId: "c-e2e-1", text: "Make budget.xlsx and set rent to 1450" })).status).toBe(202);
    for (const n of [1, 2]) {
      await until(async () => (await h.ctx.approvals.list("pending")).length === 1, 30_000);
      const p = (await h.ctx.approvals.list("pending"))[0];
      expect(p.command).toContain(n === 1 ? "office_create" : "office_xlsx_edit");
      await h.ctx.approvals.decide(p.id, true);
      await until(async () => (await h.ctx.approvals.list("pending")).length === 0, 30_000);
    }
    await until(async () => bodies.length === 5, 60_000);
    const last = (i: number) => JSON.stringify(bodies[i].messages.at(-1));
    expect(last(2)).toContain('\\"checks_passed\\": true');
    expect(last(3)).toContain("1450");
    expect(last(4)).toContain("office_xlsx_edit");
    expect(last(4)).toContain("connection:office");
    expect(JSON.stringify(bodies)).not.toContain(ncPass);
    // the bot's report lands in the team chat
    await until(async () => JSON.stringify((await call("GET", "/chats/chat_1/thread")).body).includes("Rent is 1450"), 10_000);
    // the file in Nextcloud is the edited one
    const got = await fetch(dav + encodeURI(root + "/budget.xlsx"), { headers: { authorization: basic } });
    expect(got.status).toBe(200);
  }, 180_000);
});
