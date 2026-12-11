import Anthropic from "@anthropic-ai/sdk";
import { createServer } from "node:http";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { meteredFetch } from "../src/meter.ts";
import { type LaneTransport, MAX_TOOL_ROUNDS, type ModelReply, type Msg, appendThread, setLaneTransport } from "../src/chatlane.ts";
import { handle } from "../src/index.ts";
import { drain, resumeInterrupted } from "../src/lanehub.ts";
import { UNPARSED_INPUT } from "../src/openai.ts";
import { type Harness, makeHarness, req, until } from "./helpers.ts";

let h: Harness;
const call = async (method: string, path: string, body?: unknown) => {
  const r = await handle(req(method, path, body), h.ctx);
  return { status: r.status, body: (await r.json().catch(() => null)) as any };
};

beforeEach(async () => {
  h = makeHarness({ approvalTimeoutMs: 400 });
  await call("PUT", "/bots/ada", { id: "ada", name: "Ada", role: "Researches", mode: "fast", machine: "off", webSearch: false });
  await call("PUT", "/chats/s1", { id: "s1", title: "Solo", botIds: ["ada"] });
  await call("PUT", "/chats/s2", { id: "s2", title: "Other", botIds: ["ada"] });
});
afterEach(async () => {
  setLaneTransport(null);
  await h.settle();
});

type Body = Record<string, any>;
const text = (t: string): ModelReply => ({ message: { role: "assistant", content: t ? [{ type: "text", text: t }] : [] } as Msg, stopReason: "end_turn", model: "m", inputTokens: 1, outputTokens: 1 });
const tool = (n: number, stopReason = "tool_use"): ModelReply => ({ message: { role: "assistant", content: [{ type: "tool_use", id: `toolu_${n}`, name: "save_page", input: { title: `Note ${n}`, markdown: "x" } }] } as Msg, stopReason, model: "m", inputTokens: 1, outputTokens: 1 });
const last = (b: Body) => JSON.stringify(b.messages.at(-1));

/** A model driven by a function of the request it is sent. */
function model(next: (body: Body, n: number) => ModelReply): Body[] {
  const bodies: Body[] = [];
  const transport: LaneTransport = async (_ctx, body, onText) => {
    bodies.push(JSON.parse(JSON.stringify(body)));
    const reply = next(body, bodies.length);
    for (const b of reply.message.content as { type: string; text?: string }[]) if (b.type === "text") onText(b.text ?? "");
    return reply;
  };
  setLaneTransport(transport);
  return bodies;
}

async function ask(chat: string, message: string) {
  expect((await call("POST", `/chats/${chat}/messages`, { clientId: `client-${Math.random().toString(36).slice(2)}`, text: message })).status).toBe(202);
  await until(async () => (await call("GET", `/chats/${chat}/thread`)).body.entries.at(-1)?.kind === "bot", 10_000);
  return (await call("GET", `/chats/${chat}/thread`)).body.entries.at(-1);
}

/** Every tool call in a request has its result right after it: what the model API insists on. */
function answered(b: Body): boolean {
  return (b.messages as { role: string; content: any }[]).every((m, i, all) => {
    if (m.role !== "assistant" || !Array.isArray(m.content)) return true;
    if (!m.content.length) return false; // an empty message can't be sent
    const ids = m.content.filter((c: any) => c.type === "tool_use").map((c: any) => c.id);
    const next = all[i + 1];
    return ids.every((id: string) => Array.isArray(next?.content) && next.content.some((c: any) => c.type === "tool_result" && c.tool_use_id === id));
  });
}

describe("a reply always ends with an answer", () => {
  it("is told when its tool rounds are running out, and wraps up in words", async () => {
    // a bot that would search forever, but listens when told it is the last round
    const bodies = model((b, n) => (last(b).includes("last round of tool use") ? text("Here is what I found so far.") : tool(n)));
    const reply = await ask("s1", "research everything");
    expect(reply.text).toBe("Here is what I found so far.");
    expect(reply.steps).toHaveLength(MAX_TOOL_ROUNDS);
    expect(bodies).toHaveLength(MAX_TOOL_ROUNDS + 1);
    expect(last(bodies[MAX_TOOL_ROUNDS - 3])).toContain("3 more rounds of tool use in this reply");
    expect(bodies.every((b) => b.tool_choice === undefined)).toBe(true); // the request never changed shape: the cache held
    expect(bodies.every(answered)).toBe(true);
  });

  it("is made to answer in words when it reaches for a tool after the last round anyway", async () => {
    const bodies = model((b, n) => (b.tool_choice?.type === "none" ? text("Forced to answer: here is the summary.") : tool(n)));
    const reply = await ask("s1", "research everything");
    expect(reply.text).toBe("Forced to answer: here is the summary.");
    expect(reply.steps).toHaveLength(MAX_TOOL_ROUNDS + 1); // the extra call is listed, but it was refused, not run
    expect((await call("GET", "/chats/s1/pages")).body).toHaveLength(MAX_TOOL_ROUNDS);
    expect(bodies).toHaveLength(MAX_TOOL_ROUNDS + 2);
    expect(last(bodies.at(-1)!)).toContain("no tool rounds are left in this reply");
    expect(bodies.at(-1)!.tool_choice).toEqual({ type: "none" });
    expect(bodies.at(-1)!.tools.length).toBeGreaterThan(0); // tools stay listed, they just can't be called
    expect(bodies.every(answered)).toBe(true);
    // the next message replays that history as it was
    model(() => text("And more."));
    expect((await ask("s1", "go on")).text).toBe("And more.");
  });

  it("asks once more when the bot stopped without saying anything", async () => {
    const bodies = model((_b, n) => (n === 1 ? tool(1) : n === 2 ? text("") : text("Sorry: here is the answer.")));
    const reply = await ask("s1", "look it up");
    expect(reply.text).toBe("Sorry: here is the answer.");
    expect(bodies).toHaveLength(3);
    expect(last(bodies[2])).toContain("You stopped without writing an answer");
    expect(bodies[2].tool_choice).toEqual({ type: "none" });
    expect(answered(bodies[2])).toBe(true);
  });

  it("shows something even when the bot never writes an answer", async () => {
    model(() => text(""));
    const reply = await ask("s1", "hello?");
    expect(reply.text).toContain("I didn't get to an answer this time");
    model(() => text("Now I can."));
    expect((await ask("s1", "go on")).text).toBe("Now I can."); // and the chat still works afterwards
  });

  it("carries on when a tool call is cut off by the length limit", async () => {
    const bodies = model((b, n) => (n === 1 ? tool(1, "max_tokens") : last(b).includes("length limit") ? text("Shorter this time: done.") : text("unexpected")));
    const reply = await ask("s1", "write a long page");
    expect(reply.text).toBe("Shorter this time: done.");
    expect((await call("GET", "/chats/s1/pages")).body).toHaveLength(0); // the cut-off call was never run
    expect(bodies.every(answered)).toBe(true);
  });
});

describe("replies survive a restart", () => {
  it("answers the message that was waiting when the server stopped, and nothing else", async () => {
    const now = new Date().toISOString();
    const old = new Date(Date.now() - 3 * 3_600_000).toISOString();
    // s1: asked just before the restart, never answered. s2: asked hours ago (left alone).
    await appendThread(h.ctx, "s1", [{ id: "web-1", kind: "user", text: "Go on", at: now }]);
    await appendThread(h.ctx, "s2", [{ id: "web-2", kind: "user", text: "An old question", at: old }]);
    const bodies = model(() => text("Picking up where the restart cut me off."));
    expect(await resumeInterrupted(h.ctx)).toEqual(["s1"]);
    await until(async () => (await call("GET", "/chats/s1/thread")).body.entries.at(-1)?.kind === "bot");
    const thread = (await call("GET", "/chats/s1/thread")).body.entries;
    expect(thread.map((e: any) => [e.kind, e.text])).toEqual([["user", "Go on"], ["bot", "Picking up where the restart cut me off."]]); // the message isn't asked twice
    expect(bodies).toHaveLength(1);
    expect((await call("GET", "/chats/s2/thread")).body.entries).toHaveLength(1);
    // answered now: a second start has nothing to resume
    expect(await resumeInterrupted(h.ctx)).toEqual([]);
    expect(await drain(h.ctx, 50)).toBe(0);
  });

  it("hands a Telegram message back to Telegram to answer there", async () => {
    await appendThread(h.ctx, "s1", [{ id: "tg-555-12", kind: "user", text: "From Telegram", at: new Date().toISOString() }]);
    const bodies = model(() => text("should not be called here"));
    const seen: [string, string, number][] = [];
    const resumed = await resumeInterrupted(h.ctx, { render: async (chatId, user, fromSeq) => (seen.push([chatId, user.id, fromSeq]), true) });
    expect(resumed).toEqual(["s1"]);
    expect(seen).toEqual([["s1", "tg-555-12", 2]]);
    expect(bodies).toHaveLength(0);
  });

  it("waits for a reply in progress before the server stops", async () => {
    let release = () => {};
    const gate = new Promise<void>((r) => (release = r));
    model(() => text("Finished in time."));
    setLaneTransport(async (_ctx, _body, onText) => {
      await gate;
      onText("Finished in time.");
      return text("Finished in time.");
    });
    expect((await call("POST", "/chats/s1/messages", { clientId: "client-drain-1", text: "quick one" })).status).toBe(202);
    await until(async () => (await call("GET", "/chats")).body.find((c: any) => c.id === "s1").busy === true);
    expect(await drain(h.ctx, 100)).toBe(1); // still running when the short wait ran out
    const waiting = drain(h.ctx, 5_000);
    release();
    expect(await waiting).toBe(0);
    expect((await call("GET", "/chats/s1/thread")).body.entries.at(-1).text).toBe("Finished in time.");
  });
});

describe("a tool call whose arguments weren't valid JSON", () => {
  it("runs nothing and tells the model what it sent", async () => {
    // what openai.ts makes of arguments that don't parse
    const broken: ModelReply = { message: { role: "assistant", content: [{ type: "tool_use", id: "toolu_bad", name: "save_page", input: { [UNPARSED_INPUT]: { raw: '{"title": "Notes", "markdown": "x', len: 32 } } }] } as Msg, stopReason: "tool_use", model: "m", inputTokens: 1, outputTokens: 1 };
    const bodies = model((b) => (last(b).includes("InputValidationError") ? text("Sorry, fixed my call.") : broken));
    const reply = await ask("s1", "save a note");
    expect(reply.text).toBe("Sorry, fixed my call.");
    expect((await call("GET", "/chats/s1/pages")).body).toHaveLength(0);
    const result = bodies[1].messages.at(-1).content.find((c: any) => c.type === "tool_result");
    expect(result.is_error).toBe(true);
    expect(result.content).toContain('{"title": "Notes", "markdown": "x');
  });
});

describe("the chat lane's model calls", () => {
  it("name the chat as the session for a gateway", async () => {
    const seen: { url: string; session?: string }[] = [];
    const sse = (type: string, data: object) => `event: ${type}\ndata: ${JSON.stringify({ type, ...data })}\n\n`;
    const srv = createServer((r, res) => {
      seen.push({ url: r.url ?? "", session: r.headers["x-forge-session"] as string | undefined });
      r.resume();
      r.on("end", () => {
        if (!r.url?.startsWith("/v1/messages") || r.url.includes("count_tokens")) return void res.writeHead(404).end();
        res.writeHead(200, { "content-type": "text/event-stream" });
        res.end(
          sse("message_start", { message: { id: "m1", type: "message", role: "assistant", model: "local", content: [], stop_reason: null, usage: { input_tokens: 3, output_tokens: 0 } } }) +
            sse("content_block_start", { index: 0, content_block: { type: "text", text: "" } }) +
            sse("content_block_delta", { index: 0, delta: { type: "text_delta", text: "Hi from the gateway." } }) +
            sse("content_block_stop", { index: 0 }) +
            sse("message_delta", { delta: { stop_reason: "end_turn", stop_sequence: null }, usage: { output_tokens: 4 } }) +
            sse("message_stop", {}),
        );
      });
    });
    await new Promise<void>((ok) => srv.listen(0, "127.0.0.1", ok));
    try {
      h.ctx.env.ANTHROPIC_BASE_URL = `http://127.0.0.1:${(srv.address() as { port: number }).port}`;
      h.ctx.client = new Anthropic({ apiKey: "via-gateway", baseURL: "http://model-gateway.invalid", fetch: meteredFetch(() => h.ctx.env, h.ctx.meter), maxRetries: 0 });
      const reply = await ask("s1", "hello");
      expect(reply.text).toBe("Hi from the gateway.");
      const calls = seen.filter((s) => s.url.startsWith("/v1/messages"));
      expect(calls.length).toBeGreaterThan(0);
      expect(calls.every((s) => s.session === "s1")).toBe(true);
    } finally {
      srv.close();
    }
  });
});
