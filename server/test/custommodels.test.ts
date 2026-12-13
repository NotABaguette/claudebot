import { type Server, createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { MODES } from "../src/models.ts";
import { handle } from "../src/index.ts";
import { meteredCall } from "../src/meter.ts";
import { modelForRole, routeFor } from "../src/custommodels.ts";
import { type Harness, makeHarness, req } from "./helpers.ts";

/** Custom models: add any compatible endpoint, test it, assign it per team; that team's calls go there. */

const KEY = "sk-local-0123456789abcdef";
let srv: Server;
let base = "";
const seen: { path: string; auth: string; model: string }[] = [];
beforeAll(async () => {
  srv = createServer(async (r, res) => {
    let body = "";
    for await (const c of r) body += c;
    const j = body ? JSON.parse(body) : {};
    seen.push({ path: r.url ?? "", auth: String(r.headers.authorization ?? ""), model: j.model });
    if (r.headers.authorization !== `Bearer ${KEY}`) return void res.writeHead(401, { "content-type": "application/json" }).end(JSON.stringify({ error: { message: `bad key ${r.headers.authorization}` } }));
    res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify({ id: "x", object: "chat.completion", model: j.model, choices: [{ index: 0, message: { role: "assistant", content: "OK" }, finish_reason: "stop" }], usage: { prompt_tokens: 3, completion_tokens: 1 } }));
  });
  await new Promise<void>((ok) => srv.listen(0, "127.0.0.1", ok));
  base = `http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`;
});
afterAll(() => new Promise((ok) => srv.close(ok)));

let h: Harness;
beforeEach(async () => {
  h = makeHarness();
  seen.length = 0;
  h.ctx.env.ALLOW_PRIVATE_PROVIDER = "1";
  await handle(req("PUT", "/bots/bot_a", { id: "bot_a", name: "Ada", emoji: "🧪", role: "helper", mode: "fast", machine: "off", webSearch: false }), h.ctx);
  await handle(req("PUT", "/chats/c1", { id: "c1", title: "Finance", botIds: ["bot_a"] }), h.ctx);
});
afterEach(async () => {
  await h.settle();
});
const call = async (method: string, path: string, body?: unknown) => {
  const r = await handle(req(method, path, body), h.ctx);
  return { status: r.status, body: (await r.json().catch(() => null)) as any };
};

describe("custom models", () => {
  it("adds an endpoint with its key sealed, tests it, and never shows the key", async () => {
    const add = await call("POST", "/settings/models/custom", { name: "Local Qwen", kind: "openai", baseUrl: base, model: "qwen3-72b", apiKey: KEY });
    expect(add.status).toBe(201);
    expect(add.body).toMatchObject({ id: "local-qwen", kind: "openai", model: "qwen3-72b", hasKey: true, test: null });
    expect(JSON.stringify(add.body)).not.toContain(KEY);
    const row = await h.ctx.db.prepare("SELECT key_enc FROM custom_models WHERE id = 'local-qwen'").first<{ key_enc: string }>();
    expect(row?.key_enc).toBeTruthy();
    expect(row?.key_enc).not.toContain(KEY);
    const tested = await call("POST", "/settings/models/custom/local-qwen/test");
    expect(tested.body.test).toMatchObject({ ok: true });
    expect(seen.at(-1)).toMatchObject({ path: "/v1/chat/completions", model: "qwen3-72b" });
    // a wrong key: the endpoint's error comes back in plain words, without the key in it
    await call("POST", "/settings/models/custom", { name: "Wrong", kind: "openai", baseUrl: base, model: "m", apiKey: "sk-wrong-key-123456" });
    const bad = await call("POST", "/settings/models/custom/wrong/test");
    expect(bad.body.test.ok).toBe(false);
    expect(bad.body.test.note).toContain("401");
    expect(bad.body.test.note).not.toContain("sk-wrong-key-123456");
    expect((await call("POST", "/settings/models/custom", { name: "x", kind: "grpc", baseUrl: base, model: "m" })).status).toBe(400);
    expect((await call("POST", "/settings/models/custom", { name: "Local Qwen", kind: "openai", baseUrl: base, model: "m" })).status).toBe(400); // same id
    h.ctx.env.ALLOW_PRIVATE_PROVIDER = "0";
    expect((await call("POST", "/settings/models/custom", { name: "Lan", kind: "openai", baseUrl: base, model: "m" })).status).toBe(400); // private needs the opt-in
  });

  it("routes a team's tier to its model; other teams and tiers keep the server's provider", async () => {
    await call("POST", "/settings/models/custom", { name: "Local Qwen", kind: "openai", baseUrl: base, model: "qwen3-72b", apiKey: KEY });
    expect((await call("PUT", "/chats/c1/models", { fast: "local-qwen", embedding: "local-qwen", nope: "x" })).status).toBe(400);
    const set = await call("PUT", "/chats/c1/models", { fast: "local-qwen", verifier: "local-qwen" });
    expect(set.body).toEqual({ fast: "local-qwen", verifier: "local-qwen" });
    expect(routeFor(h.ctx.env, "c1", MODES.fast.model)?.models.fast).toBe("qwen3-72b");
    expect(routeFor(h.ctx.env, "c1", MODES.build.model)).toBeNull();
    expect(routeFor(h.ctx.env, "c2", MODES.fast.model)).toBeNull();
    expect(modelForRole(h.ctx.env, "c1", "verifier")?.model).toBe("qwen3-72b");
    const res = await meteredCall(h.ctx.env, undefined, { source: "chat", chatId: "c1" } as never, "/v1/messages", {
      method: "POST",
      body: JSON.stringify({ model: MODES.fast.model, max_tokens: 8, messages: [{ role: "user", content: "hi" }] }),
    });
    expect(res.status).toBe(200);
    expect(((await res.json()) as any).content[0].text).toBe("OK");
    expect(seen.at(-1)).toMatchObject({ path: "/v1/chat/completions", model: "qwen3-72b", auth: `Bearer ${KEY}` });
    expect((await call("PUT", "/chats/c1/models", { fast: null })).body).toEqual({ verifier: "local-qwen" });
    expect((await call("DELETE", "/settings/models/custom/local-qwen")).status).toBe(200);
    expect((await call("GET", "/chats/c1/models")).body).toEqual({});
  });
});
