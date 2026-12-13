import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { type Server, createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { handle } from "../src/index.ts";
import { allowedPath } from "../src/integrity.ts";
import { deskTokenHashFile } from "../src/officedesk.ts";
import { type Harness, makeHarness, req } from "./helpers.ts";

/** Document integrity through Forge: the Desk's key added server-side, the person named, blockers as decision cards. */

let desk: Server;
let deskBase: string;
let hashFile = "";
const seen: { method: string; url: string; auth: boolean; user?: string; actor?: string; body: string }[] = [];
const REVIEW = [
  { check: "rule:bl.container-check-digit", title: "Container numbers pass the ISO 6346 check digit", why: "the rule failed", values: { "BL.containers.container_no": ["TGHU8875461"] }, question: "Container numbers…: the rule failed. What should happen?", options: ["Request a corrected document from the issuer", "Accept as an exception (with a reason)", "Correct the Excel report instead"], recommended: 0 },
  { check: "report:shipment-report.xlsx:shipment-report", title: "shipment-report.xlsx matches the documents", why: "1 cell differs", question: "Report: 1 cell differs. What should happen?", options: ["Correct the Excel report", "The documents are wrong: request corrected documents", "Accept as an exception (with a reason)", "Leave it", "too many"], recommended: 0 },
];

beforeAll(async () => {
  desk = createServer(async (r, res) => {
    let body = "";
    for await (const c of r) body += c;
    const want = existsSync(hashFile) ? readFileSync(hashFile, "utf8").trim() : "";
    const got = createHash("sha256").update(String(r.headers.authorization ?? "").replace(/^Bearer /, "")).digest("hex");
    seen.push({ method: r.method ?? "", url: r.url ?? "", auth: !!want && got === want, user: r.headers["x-forge-user"] as string | undefined, actor: r.headers["x-forge-actor"] as string | undefined, body });
    if (!want || got !== want) return void res.writeHead(401).end();
    const u = r.url ?? "";
    if (u === "/api/v1/integrity/packs") return void res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify([{ id: "trade-import", status: "approved" }]));
    if (u.endsWith("/review")) return void res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify(REVIEW));
    if (u.endsWith("/approve")) return void res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify({ approved_by: r.headers["x-forge-user"] }));
    if (u.endsWith("/report.pdf")) return void res.writeHead(200, { "content-type": "application/pdf" }).end("%PDF-1.4 fake");
    res.writeHead(404, { "content-type": "application/json" }).end("{}");
  });
  await new Promise<void>((ok) => desk.listen(0, "127.0.0.1", ok));
  deskBase = `http://127.0.0.1:${(desk.address() as AddressInfo).port}`;
});
afterAll(() => new Promise((ok) => desk.close(ok)));

let h: Harness;
beforeEach(async () => {
  h = makeHarness();
  seen.length = 0;
  hashFile = deskTokenHashFile(h.ctx.env);
  await handle(req("PUT", "/bots/bot_a", { id: "bot_a", name: "Ada", emoji: "🧪", role: "helper", mode: "fast", machine: "off", webSearch: false }), h.ctx);
  await handle(req("PUT", "/chats/chat_1", { id: "chat_1", title: "Imports", botIds: ["bot_a"] }), h.ctx);
});
afterEach(async () => {
  await h.settle();
});

const call = async (method: string, path: string, body?: unknown) => {
  const r = await handle(req(method, path, body), h.ctx);
  const text = await r.text();
  let parsed: any = text;
  try {
    parsed = JSON.parse(text);
  } catch {}
  return { status: r.status, body: parsed, type: r.headers.get("content-type") };
};
const connect = async () => {
  h.ctx.env.DESK_URL = deskBase;
  expect((await call("POST", "/settings/office/connect", {})).status).toBe(200);
};

describe("integrity through Forge", () => {
  it("needs the office connection, then adds the key and names the person", async () => {
    expect((await call("GET", "/integrity/packs")).status).toBe(409);
    await connect();
    const r = await call("GET", "/integrity/packs");
    expect(r.status).toBe(200);
    expect(r.body[0].id).toBe("trade-import");
    expect(seen.at(-1)).toMatchObject({ auth: true, user: "app:owner", actor: "app" });
    const pdf = await call("GET", "/integrity/cases/case_1/report/pdf");
    expect(pdf.type).toBe("application/pdf");
    expect(seen.at(-1)?.url).toBe("/api/v1/integrity/cases/case_1/report.pdf");
    const ok = await call("POST", "/integrity/cases/case_1/approve", {});
    expect(ok.body.approved_by).toBe("app:owner");
    const audit = await h.ctx.db.prepare("SELECT action, target FROM audit WHERE action = 'integrity.human'").all<{ action: string; target: string }>();
    expect(audit.results.map((a) => a.target)).toEqual(["/cases/case_1/approve"]);
  });

  it("forwards only the integrity endpoints", () => {
    expect(allowedPath("GET", "/cases/c1/report.xlsx")).toBe(true);
    expect(allowedPath("GET", "/cases/../ledger")).toBe(false);
    expect(allowedPath("DELETE", "/cases/c1")).toBe(false);
    expect(allowedPath("GET", "/cases/c1/report.exe")).toBe(false);
    expect(allowedPath("POST", "/packs/x/approve")).toBe(true);
  });

  it("turns each blocker into a for_review task with a decision card, once", async () => {
    await connect();
    const r = await call("POST", "/chats/chat_1/integrity/case_1/review-tasks");
    expect(r.status).toBe(200);
    expect(r.body.created).toHaveLength(2);
    expect(seen.at(-1)).toMatchObject({ user: undefined, actor: "chat:chat_1 integrity" }); // a server call names nobody
    const tasks = (await call("GET", "/chats/chat_1/tasks")).body as any[];
    const t = tasks.find((x) => x.title.startsWith("Decide: Container"));
    expect(t.stage).toBe("for_review");
    expect(t.question.options[t.question.recommended]).toBe("Request a corrected document from the issuer");
    expect(t.body).toContain("integrity:case_1:rule:bl.container-check-digit");
    expect(t.body).toContain("TGHU8875461");
    const rep = tasks.find((x) => x.title.startsWith("Decide: shipment"));
    expect(rep.question.options).toHaveLength(4);
    const again = await call("POST", "/chats/chat_1/integrity/case_1/review-tasks");
    expect(again.body).toEqual({ created: [], existing: expect.arrayContaining(r.body.created) });
  });
});
