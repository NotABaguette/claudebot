import Anthropic from "@anthropic-ai/sdk";
import { type IncomingMessage, type ServerResponse, createServer } from "node:http";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { type LaneTransport, type ModelReply, setLaneTransport } from "../src/chatlane.ts";
import { kvGet, kvSet } from "../src/db.ts";
import { forgetModelLists } from "../src/gateway.ts";
import { handle } from "../src/index.ts";
import { meteredFetch } from "../src/meter.ts";
import { clearModelErrors, errorReason, shownReason } from "../src/modelerrors.ts";
import { type Harness, makeHarness, req, until } from "./helpers.ts";

/**
 * A model call that fails says why: the host's own reason reaches the chat, and the failure is logged with ids
 * and sizes but nothing of the conversation.
 */

const servers: { close(): void }[] = [];
let h: Harness;
let n = 0;
const call = async (method: string, path: string, body?: unknown, token?: string | null) => {
  const res = await handle(req(method, path, body, token), h.ctx);
  const out: any = await res.json().catch(() => null);
  return { status: res.status, body: out };
};
const send = async (chat: string, text: string) => expect((await call("POST", `/chats/${chat}/messages`, { clientId: `model-err-${++n}`, text })).status).toBe(202);
const thread = async (chat: string) => (await call("GET", `/chats/${chat}/thread`)).body.entries as { kind: string; botId?: string; text: string }[];
const errors = async () => (await call("GET", "/logs/model-errors")).body.errors as Record<string, unknown>[];

type Seen = { headers: IncomingMessage["headers"]; body: string };
async function provider(handler: (res: ServerResponse) => void): Promise<{ url: string; seen: Seen[] }> {
  const seen: Seen[] = [];
  const srv = createServer((r, res) => {
    let body = "";
    r.on("data", (c) => (body += c));
    r.on("end", () => {
      seen.push({ headers: r.headers, body });
      handler(res);
    });
  });
  await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
  servers.push(srv);
  return { url: `http://127.0.0.1:${(srv.address() as { port: number }).port}`, seen };
}

/** The server as it runs: a real SDK client, through the gateway, to a provider at `url`. */
function realClient(url: string) {
  h.ctx.env.ANTHROPIC_BASE_URL = url;
  h.ctx.client = new Anthropic({ apiKey: "via-gateway", baseURL: "http://model-gateway.invalid", fetch: meteredFetch(() => h.ctx.env, h.ctx.meter!), maxRetries: 0 });
  setLaneTransport(null);
}

// what OpenRouter answers when the model host behind it refused the request
const routerError = (raw: string) => JSON.stringify({ error: { message: "Provider returned error", code: 400, metadata: { raw, provider_name: "Chutes" } }, user_id: "u_1" });

beforeEach(async () => {
  h = makeHarness();
  clearModelErrors();
  forgetModelLists();
  await call("PUT", "/bots/eng", { id: "eng", name: "Engineer", role: "Writes code", mode: "fast" });
  await call("PUT", "/chats/solo", { id: "solo", title: "Solo", botIds: ["eng"] });
});
afterEach(() => {
  setLaneTransport(null);
  for (const s of servers.splice(0)) s.close();
});

describe("the reason a host gives", () => {
  it("takes a router's upstream reason out of its wrapper", () => {
    const r = errorReason(routerError(JSON.stringify({ error: { message: "This endpoint's maximum context length is 131072 tokens. However, you requested about 250000 tokens." } })));
    expect(r).toEqual({ message: "Provider returned error", upstream: "Chutes", detail: "This endpoint's maximum context length is 131072 tokens. However, you requested about 250000 tokens." });
    expect(shownReason(r)).toBe("Provider returned error. Chutes says: This endpoint's maximum context length is 131072 tokens. However, you requested about 250000 tokens.");
    // a raw reason that isn't JSON is used as it is
    expect(shownReason(errorReason(routerError("upstream timed out")))).toBe("Provider returned error. Chutes says: upstream timed out");
  });

  it("keeps an Anthropic-style message, reads a page of HTML, and never repeats flagged input", () => {
    expect(shownReason(errorReason(JSON.stringify({ type: "error", error: { type: "invalid_request_error", message: "prompt is too long: 250000 tokens > 200000 maximum" } })))).toBe(
      "prompt is too long: 250000 tokens > 200000 maximum",
    );
    expect(shownReason(errorReason("<html><body><h1>502 Bad Gateway</h1></body></html>"))).toBe("502 Bad Gateway");
    const moderated = errorReason(JSON.stringify({ error: { message: "Input was flagged", code: 403, metadata: { reasons: ["violence"], flagged_input: "the user's own words", provider_name: "OpenAI" } } }));
    expect(shownReason(moderated)).toBe("Input was flagged. OpenAI says: refused by moderation (violence)");
    expect(JSON.stringify(moderated)).not.toContain("the user's own words");
  });
});

describe("a failed model call in a chat", () => {
  it("shows the host's reason, and logs the call by ids and size only", async () => {
    const up = await provider((res) => {
      res.writeHead(400, { "content-type": "application/json" });
      res.end(routerError(JSON.stringify({ error: { message: "maximum context length is 131072 tokens; key sk-ant-test was used" } })));
    });
    realClient(up.url);
    await send("solo", "Plan the PINEAPPLE launch");
    await until(async () => (await thread("solo")).some((e) => e.kind === "bot"), 8000);

    const reply = (await thread("solo")).find((e) => e.kind === "bot")!;
    expect(reply.text).toContain("Provider returned error. Chutes says: maximum context length is 131072 tokens");
    // the API key never comes back out, not even in an error
    expect(reply.text).not.toContain("sk-ant-test");
    expect(reply.text).toContain("[redacted]");

    const logged = await errors();
    expect(logged).toHaveLength(1);
    expect(logged[0]).toMatchObject({ status: 400, source: "chat", chatId: "solo", botId: "eng", host: "127.0.0.1", upstream: "Chutes" });
    expect(logged[0].requestChars).toBeGreaterThan(1000);
    expect(logged[0].messages).toBeGreaterThanOrEqual(1);
    // nothing of the conversation, and no secret
    const all = JSON.stringify(logged);
    expect(all).not.toContain("PINEAPPLE");
    expect(all).not.toContain("sk-ant-test");
    // the tags that name the chat and bot stay on this server
    const sent = up.seen.filter((s) => s.body);
    expect(sent.every((s) => s.headers["x-forge-chat"] === undefined && s.headers["x-forge-bot"] === undefined)).toBe(true);
    expect(sent[0].body).toContain("PINEAPPLE");
  });

  it("says why through an OpenAI-compatible router too (OpenRouter, as the translation layer sees it)", async () => {
    const up = await provider((res) => {
      res.writeHead(403, { "content-type": "application/json" });
      res.end(JSON.stringify({ error: { message: "Provider returned error", code: 403, metadata: { raw: JSON.stringify({ error: { message: "Request blocked by the host's safety policy" } }), provider_name: "Meta" } } }));
    });
    realClient(up.url);
    Object.assign(h.ctx.env, { MODEL_PROVIDER: "openai", MODEL_FAST: "meta/muse-ember-1.1:free", MODEL_BUILD: "meta/muse-ember-1.1:free", MODEL_DEEP: "nvidia/nemotron:free" });
    await send("solo", "check the login page");
    await until(async () => (await thread("solo")).some((e) => e.kind === "bot"), 8000);
    expect((await thread("solo")).find((e) => e.kind === "bot")!.text).toContain("403 Provider returned error. Meta says: Request blocked by the host's safety policy");
    expect((await errors())[0]).toMatchObject({ status: 403, upstream: "Meta", model: "meta/muse-ember-1.1:free", host: "127.0.0.1", chatId: "solo", botId: "eng" });
    expect(up.seen.find((s) => s.body)!.body).toContain('"model":"meta/muse-ember-1.1:free"');
  });

  it("logs a host that doesn't answer at all", async () => {
    const up = await provider(() => {});
    const url = up.url;
    servers.splice(0).forEach((s) => s.close());
    realClient(url);
    await send("solo", "hello");
    await until(async () => (await thread("solo")).some((e) => e.kind === "bot"), 8000);
    const logged = await errors();
    expect(logged[0]).toMatchObject({ status: 0, source: "chat", chatId: "solo", botId: "eng" });
  });

  it("serves the log and the busy counts only to the app, as counts", async () => {
    expect((await call("GET", "/logs/model-errors", undefined, null)).status).toBe(401);
    expect((await call("GET", "/status/busy", undefined, null)).status).toBe(401);
    expect((await call("GET", "/status/busy")).body).toEqual({ busyChats: 0, activeRuns: 0 });

    let release!: () => void;
    const held = new Promise<void>((r) => (release = r));
    const slow: LaneTransport = async () => {
      await held;
      return { message: { role: "assistant", content: [{ type: "text", text: "Done." }] }, stopReason: "end_turn", model: "m", inputTokens: 1, outputTokens: 1 } as ModelReply;
    };
    setLaneTransport(slow);
    await send("solo", "work on it");
    await until(async () => (await call("GET", "/status/busy")).body.busyChats === 1);
    release();
    await until(async () => (await call("GET", "/status/busy")).body.busyChats === 0);
  });
});

describe("a host that shuts a team out of a model", () => {
  const blocked = JSON.stringify({
    error: { message: "Provider returned error", code: 403, metadata: { raw: JSON.stringify({ error: { message: "Your access has been restricted due to repeated policy violations." } }), provider_name: "Meta" } },
  });
  /** An OpenRouter-like router: Meta refuses this team's chat; every other request is answered. */
  async function router(refuse: (body: string) => boolean) {
    return provider((res) => {
      const body = up.seen.at(-1)!.body;
      if (!body) {
        res.writeHead(200, { "content-type": "application/json" });
        return res.end(JSON.stringify({ data: [] }));
      }
      if (refuse(body)) {
        res.writeHead(403, { "content-type": "application/json" });
        return res.end(blocked);
      }
      res.writeHead(200, { "content-type": "text/event-stream" });
      res.write(`data: ${JSON.stringify({ choices: [{ delta: { content: "Answered." }, finish_reason: "stop" }] })}\n\n`);
      res.end("data: [DONE]\n\n");
    });
  }
  let up: { url: string; seen: Seen[] };
  const asked = () => up.seen.filter((s) => s.body).length;
  const botReplies = async (chat: string) => (await thread(chat)).filter((e) => e.kind === "bot").map((e) => e.text);
  async function say(chat: string, text: string) {
    const before = (await botReplies(chat)).length;
    await send(chat, text);
    await until(async () => (await botReplies(chat)).length > before, 8000);
    return (await botReplies(chat)).at(-1)!;
  }

  beforeEach(async () => {
    await call("PUT", "/chats/other", { id: "other", title: "Other", botIds: ["eng"] });
  });

  it("is not asked again from that team for that model until a few hours pass or the model is changed", async () => {
    up = await router((body) => body.includes('"model":"meta/muse-ember-1.1:free"') && body.includes("TEAM-ONE"));
    realClient(up.url);
    Object.assign(h.ctx.env, { MODEL_PROVIDER: "openai", MODEL_FAST: "meta/muse-ember-1.1:free", MODEL_BUILD: "meta/muse-ember-1.1:free", MODEL_DEEP: "nvidia/nemotron:free" });

    // the refusal is shown with the host's reason, once
    expect(await say("solo", "TEAM-ONE first")).toContain("Meta says: Your access has been restricted due to repeated policy violations.");
    const calls = asked();
    expect(calls).toBe(1);

    // the next message in that chat is not sent: the reply says so, what to do, and when Forge tries again
    const again = await say("solo", "TEAM-ONE second");
    expect(again).toContain("Not sent: Meta shut this team out of meta/muse-ember-1.1:free");
    expect(again).toContain("Your access has been restricted due to repeated policy violations.");
    expect(again).toMatch(/Settings → Model provider; Forge tries this one again after \d\d:\d\d UTC/);
    expect(asked()).toBe(calls);
    // the log shows only the real refusal, not the calls held back
    expect((await errors()).filter((e) => e.status === 403)).toHaveLength(1);

    // another team is not held back
    expect(await say("other", "a different team")).toBe("Answered.");
    expect(asked()).toBe(calls + 1);

    // another model for this team: sent at once
    h.ctx.env.MODEL_FAST = "openai/gpt-oss-120b:free";
    expect(await say("solo", "TEAM-ONE on another model")).toBe("Answered.");

    // and the first model is tried again once the hold runs out
    h.ctx.env.MODEL_FAST = "meta/muse-ember-1.1:free";
    const key = "model-block:solo:meta/muse-ember-1.1:free";
    const hold = JSON.parse((await kvGet(h.ctx.env.DB, key))!);
    expect(Date.parse(hold.until) - Date.now()).toBeGreaterThan(5.9 * 3_600_000);
    await kvSet(h.ctx.env.DB, key, JSON.stringify({ ...hold, until: new Date(Date.now() - 1000).toISOString() }));
    const n0 = asked();
    expect(await say("solo", "TEAM-ONE later")).toContain("Meta says:");
    expect(asked()).toBe(n0 + 1);
  });

  it("holds back only a refusal of access, not other 403s", async () => {
    // a refusal of one request (moderation, a safety filter) says nothing about the next
    const once = JSON.stringify({ error: { message: "Provider returned error", code: 403, metadata: { raw: JSON.stringify({ error: { message: "Request blocked by the host's safety policy" } }), provider_name: "Meta" } } });
    up = await provider((res) => {
      res.writeHead(403, { "content-type": "application/json" });
      res.end(up.seen.at(-1)!.body ? once : JSON.stringify({ data: [] }));
    });
    realClient(up.url);
    Object.assign(h.ctx.env, { MODEL_PROVIDER: "openai", MODEL_FAST: "meta/muse-ember-1.1:free", MODEL_BUILD: "meta/muse-ember-1.1:free", MODEL_DEEP: "nvidia/nemotron:free" });
    await say("solo", "one");
    await say("solo", "two");
    expect(asked()).toBe(2);
    expect(await kvGet(h.ctx.env.DB, "model-block:solo:meta/muse-ember-1.1:free")).toBeNull();
  });
});
