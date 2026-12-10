import { type IncomingMessage, createServer } from "node:http";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { activeIds } from "../src/agents.ts";
import { type LaneTransport, type ModelReply, type Msg, setLaneTransport } from "../src/chatlane.ts";
import {
  CLEARED_OUTPUT,
  type CTurn,
  type Summarizer,
  clearOldOutput,
  compactAtChars,
  contextLimitOf,
  contextWindow,
  fitFreshContext,
  learnWindow,
  loadCompaction,
  pastFor,
} from "../src/compact.ts";
import { kvGet, kvSet } from "../src/db.ts";
import { forgetModelLists } from "../src/gateway.ts";
import { handle } from "../src/index.ts";
import { type Harness, jsonReply, makeHarness, req, until } from "./helpers.ts";

/**
 * A long chat is not cut: when a bot's own earlier turns no longer fit the model's window (74% of it, at most
 * 400k tokens), the older ones are summarized by the bot's model into its memory of the chat, and the newest stay
 * whole. A host that refuses a request as too long teaches the window, and the call is made again, smaller.
 */

let h: Harness;
const call = async (method: string, path: string, body?: unknown) => {
  const r = await handle(req(method, path, body), h.ctx);
  return { status: r.status, body: (await r.json().catch(() => null)) as any };
};

type Body = Record<string, any>;
const text = (t: string): ModelReply => ({ message: { role: "assistant", content: [{ type: "text", text: t }] } as Msg, stopReason: "end_turn", model: "m", inputTokens: 1, outputTokens: 1 });
let bodies: Body[] = [];
let replies: (ModelReply | Error)[] = [];
const scripted: LaneTransport = async (_ctx, body, onText) => {
  bodies.push(JSON.parse(JSON.stringify(body)));
  const next = replies.shift() ?? text("ok");
  if (next instanceof Error) throw next;
  for (const b of next.message.content as { type: string; text?: string }[]) if (b.type === "text") onText(b.text ?? "");
  return next;
};

// the summarizer is the bot's own model through ctx.client; anything else asking it (learning) gets "nothing"
let summaries: Body[] = [];
let summarizer: (p: Body) => string = () => "MEMORY-ONE: the user wants the launch plan; drafts 1-3 were written.";
const isSummary = (p: Body) => typeof p.system === "string" && p.system.startsWith("You write the working memory");

let n = 0;
const send = async (chat: string, message: string) => expect((await call("POST", `/chats/${chat}/messages`, { clientId: `cmp-${++n}-${Math.random().toString(36).slice(2)}`, text: message })).status).toBe(202);
async function idle() {
  for (let calm = 0; calm < 3; ) {
    await h.settle();
    calm = (await call("GET", "/chats")).body.some((c: any) => c.busy) ? 0 : calm + 1;
    await new Promise((r) => setTimeout(r, 5));
  }
}
async function turn(chat: string, message: string, reply?: ModelReply | Error) {
  if (reply) replies.push(reply);
  await send(chat, message);
  await idle();
}
const big = (tag: string, size = 9000) => `${tag} ` + "x".repeat(size);

beforeEach(async () => {
  h = makeHarness();
  forgetModelLists();
  bodies = [];
  replies = [];
  summaries = [];
  summarizer = () => "MEMORY-ONE: the user wants the launch plan; drafts 1-3 were written.";
  (h.ctx.client as any).messages.create = async (p: Body) => {
    if (!isSummary(p)) return jsonReply({ memory_ops: [], skill_ops: [] });
    summaries.push(p);
    return { stop_reason: "end_turn", content: [{ type: "text", text: summarizer(p) }] };
  };
  setLaneTransport(scripted);
  await call("PUT", "/bots/eng", { id: "eng", name: "Engineer", role: "Writes code", mode: "fast" });
  await call("PUT", "/chats/solo", { id: "solo", title: "Solo", botIds: ["eng"] });
});
afterEach(async () => {
  setLaneTransport(null);
  await h.settle();
  await until(() => activeIds().length === 0);
  await h.settle();
});

/** Three long turns, then two short ones, while the window is the model's full million. */
async function longChat(chat = "solo") {
  await turn(chat, "draft one", text(big("DRAFT-ONE")));
  await turn(chat, "draft two", text(big("DRAFT-TWO")));
  await turn(chat, "draft three", text(big("DRAFT-THREE")));
  await turn(chat, "short four", text("REPLY-FOUR"));
  await turn(chat, "short five", text("REPLY-FIVE"));
}

describe("the window", () => {
  it("is what a host said, else what the provider lists, else 128k", async () => {
    // Claude's own models: a million tokens
    expect(await contextWindow(h.ctx.env, "claude-haiku-5-5")).toMatchObject({ tokens: 1_000_000, source: "listed" });
    // an OpenAI-compatible router lists its models with their context length
    const seen: IncomingMessage[] = [];
    const srv = createServer((r, res) => {
      seen.push(r);
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ data: [{ id: "meta/muse-ember-1.1:free", context_length: 1_048_576 }, { id: "small/model", max_model_len: 32_768 }] }));
    });
    await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
    try {
      Object.assign(h.ctx.env, {
        MODEL_PROVIDER: "openai",
        ANTHROPIC_BASE_URL: `http://127.0.0.1:${(srv.address() as { port: number }).port}`,
        MODEL_FAST: "meta/muse-ember-1.1:free",
        MODEL_BUILD: "small/model",
        MODEL_DEEP: "unlisted/model",
      });
      expect(await contextWindow(h.ctx.env, "claude-haiku-5-5")).toEqual({ tokens: 1_048_576, model: "meta/muse-ember-1.1:free", source: "listed" });
      expect((await contextWindow(h.ctx.env, "claude-sonnet-5-5")).tokens).toBe(32_768);
      expect(await contextWindow(h.ctx.env, "claude-opus-5-5")).toMatchObject({ tokens: 128_000, source: "default" });
      // one look at the list serves every model
      expect(seen).toHaveLength(1);
      expect(seen[0].url).toBe("/v1/models");
      // a host that refused a request as too long is believed over the list
      await learnWindow(h.ctx.env, "meta/muse-ember-1.1:free", 131_072);
      expect(await contextWindow(h.ctx.env, "claude-haiku-5-5")).toMatchObject({ tokens: 131_072, source: "learned" });
    } finally {
      srv.close();
    }
  });

  it("compacts at 74% of the window, and never later than 400k tokens", () => {
    expect(compactAtChars(128_000)).toBe(Math.round(128_000 * 0.74 * 3));
    expect(compactAtChars(1_000_000)).toBe(400_000 * 3);
  });

  it("is read from a host's refusal", () => {
    expect(contextLimitOf(400, "This endpoint's maximum context length is 131072 tokens. However, you requested about 250000 tokens.")).toEqual({ tokens: 131_072 });
    expect(contextLimitOf(400, "prompt is too long: 250,000 tokens > 200,000 maximum")).toEqual({ tokens: 200_000 });
    // the window, not the part of the request that was too much
    expect(contextLimitOf(400, "This model's maximum context length is 32768 tokens. However, you requested 70000 tokens (6000 in the messages, 64000 in the completion).")).toEqual({ tokens: 32_768 });
    expect(contextLimitOf(400, "Input too long: 9000 tokens exceeds the limit of 8192")).toEqual({ tokens: 8192 });
    expect(contextLimitOf(413, "Request too long")).toEqual({});
    expect(contextLimitOf(400, "input exceeds the context window of this model")).toEqual({});
    // not a length problem
    expect(contextLimitOf(403, "maximum context length is 131072 tokens")).toBeNull();
    expect(contextLimitOf(400, "Provider returned error. Meta says: Your access has been restricted")).toBeNull();
    expect(contextLimitOf(429, "rate limit exceeded")).toBeNull();
  });
});

describe("a bot's earlier turns", () => {
  it("are sent whole while they fit", async () => {
    await longChat();
    await turn("solo", "and now?");
    const all = JSON.stringify(bodies.at(-1)!.messages);
    for (const t of ["DRAFT-ONE", "DRAFT-TWO", "DRAFT-THREE", "REPLY-FOUR", "REPLY-FIVE"]) expect(all).toContain(t);
    expect(all).not.toContain("Your memory of this chat");
    expect(summaries).toHaveLength(0);
  });

  it("are summarized by the bot's model when they don't, and the newest stay whole", async () => {
    await longChat();
    // the window turns out smaller: 10k tokens, so compaction starts at 22,200 characters
    await learnWindow(h.ctx.env, "claude-haiku-5-5", 10_000);
    await turn("solo", "where are we?", text("REPLY-SIX"));

    // the summarizer saw the old turns and is asked for the bot's own memory; more than fits in one call at
    // this window goes in two pieces, the second folded into the memory the first made
    expect(summaries).toHaveLength(2);
    const asked = JSON.stringify(summaries.map((s) => s.messages));
    for (const t of ["DRAFT-ONE", "DRAFT-THREE", "You are Engineer."]) expect(asked).toContain(t);
    expect(asked).not.toContain("REPLY-FOUR");
    expect(JSON.stringify(summaries[1].messages)).toContain("<memory_so_far>\\nMEMORY-ONE");
    expect(summaries.every((s) => s.model === "claude-haiku-5-5")).toBe(true);

    const sent = JSON.stringify(bodies.at(-1)!.messages);
    expect(sent).toContain("Your memory of this chat so far: your 3 earlier turns");
    expect(sent).toContain("MEMORY-ONE");
    for (const t of ["DRAFT-ONE", "DRAFT-TWO", "DRAFT-THREE"]) expect(sent).not.toContain(t);
    // the two newest turns, and what the user just said, are whole
    for (const t of ["REPLY-FOUR", "REPLY-FIVE", "where are we?"]) expect(sent).toContain(t);
    expect(sent.length).toBeLessThan(22_200);
    expect(await loadCompaction(h.ctx.env, "solo", "eng")).toMatchObject({ turns: 3, summary: expect.stringContaining("MEMORY-ONE") });

    // the user's thread is untouched: every reply is still there to read
    const shown = JSON.stringify((await call("GET", "/chats/solo/thread")).body.entries);
    for (const t of ["DRAFT-ONE", "DRAFT-THREE", "REPLY-SIX"]) expect(shown).toContain(t);

    // the next turn reuses the memory: no new summary while the rest fits
    await turn("solo", "go on", text("REPLY-SEVEN"));
    expect(summaries).toHaveLength(2);
    const next = JSON.stringify(bodies.at(-1)!.messages);
    expect(next).toContain("MEMORY-ONE");
    expect(next).toContain("REPLY-SIX");
    expect(next).not.toContain("DRAFT-TWO");
  });

  it("are folded into the memory they already have when they outgrow it again", async () => {
    await longChat();
    await learnWindow(h.ctx.env, "claude-haiku-5-5", 10_000);
    await turn("solo", "where are we?", text("REPLY-SIX"));
    // (in pieces when it's long: each piece gets the memory the one before made)
    summarizer = (p) => (/<memory_so_far>\\nMEMORY-(ONE|TWO)/.test(JSON.stringify(p.messages)) ? "MEMORY-TWO: carries memory one and drafts 4-9." : "wrong: the old memory was not passed on");
    await turn("solo", "draft seven", text(big("DRAFT-SEVEN")));
    await turn("solo", "draft eight", text(big("DRAFT-EIGHT")));
    await turn("solo", "draft nine", text(big("DRAFT-NINE")));
    await turn("solo", "and?", text("REPLY-NINE"));
    const c = await loadCompaction(h.ctx.env, "solo", "eng");
    expect(c?.summary).toContain("MEMORY-TWO");
    expect(c!.turns).toBeGreaterThan(3);
    expect(JSON.stringify(bodies.at(-1)!.messages)).toContain("MEMORY-TWO");
  });

  it("are cut down to what was said when no summary can be made", async () => {
    await longChat();
    await learnWindow(h.ctx.env, "claude-haiku-5-5", 10_000);
    summarizer = () => "";
    await turn("solo", "where are we?", text("REPLY-SIX"));
    const sent = JSON.stringify(bodies.at(-1)!.messages);
    // each old reply's start and end are kept, the middle left out
    expect(sent).toContain("DRAFT-ONE");
    expect(sent).toContain("characters left out");
    expect(sent).not.toContain("Your memory of this chat");
    expect(sent.length).toBeLessThan(3 * 9000);
    expect(await loadCompaction(h.ctx.env, "solo", "eng")).toBeNull();
    // and the reply still went out
    expect(JSON.stringify((await call("GET", "/chats/solo/thread")).body.entries)).toContain("REPLY-SIX");
  });

  it("keep the team's goal in force after the turn that announced it is summarized", async () => {
    await call("PUT", "/chats/goal", { id: "goal", title: "Goal", botIds: ["eng"], goal: "Ship the PINEAPPLE beta by Friday" });
    await longChat("goal");
    expect(JSON.stringify(bodies[0].messages)).toContain("The team's locked goal is: Ship the PINEAPPLE beta");
    // later turns don't repeat it: it was said once, in the first
    expect(JSON.stringify(bodies.at(-1)!.messages.slice(-1))).not.toContain("PINEAPPLE");
    await learnWindow(h.ctx.env, "claude-haiku-5-5", 10_000);
    await turn("goal", "status?", text("REPLY-SIX"));
    const sent = JSON.stringify(bodies.at(-1)!.messages);
    expect(sent).not.toContain("DRAFT-ONE");
    expect(sent).toContain("The team's locked goal is: Ship the PINEAPPLE beta");
  });

  it("are compacted and sent again when the host refuses the request as too long", async () => {
    await longChat();
    expect(summaries).toHaveLength(0);
    const refused = Object.assign(new Error("400 prompt is too long: 12000 tokens > 10000 maximum"), { status: 400 });
    // the first attempt is refused; the second, compacted, gets the reply
    replies.push(refused, text("REPLY-SIX"));
    await turn("solo", "where are we?");
    const entries = JSON.stringify((await call("GET", "/chats/solo/thread")).body.entries);
    expect(entries).toContain("REPLY-SIX");
    expect(entries).not.toContain("too long");
    expect(summaries.length).toBeGreaterThan(0);
    const [first, second] = bodies.slice(-2);
    expect(JSON.stringify(first.messages)).toContain("DRAFT-ONE");
    expect(JSON.stringify(second.messages)).not.toContain("DRAFT-ONE");
    expect(JSON.stringify(second.messages)).toContain("MEMORY-ONE");
    // the window it named is remembered for this model
    expect(JSON.parse((await kvGet(h.ctx.env.DB, "model-window:claude-haiku-5-5"))!).tokens).toBe(10_000);
  });

  it("are not sent again when compacting can't make the request smaller", async () => {
    const refused = () => Object.assign(new Error("400 prompt is too long: 9000 tokens > 8000 maximum"), { status: 400 });
    replies.push(refused(), refused());
    await turn("solo", "hello");
    const bot = (await call("GET", "/chats/solo/thread")).body.entries.find((e: any) => e.kind === "bot");
    expect(bot.text).toContain("prompt is too long");
    expect(bodies).toHaveLength(1);
  });
});

describe("the pieces", () => {
  const turnOf = (said: string, reply: string): CTurn => ({ context: [{ role: "user", content: [{ type: "text", text: said }] }], messages: [{ role: "assistant", content: [{ type: "text", text: reply }] }] });
  const memory = (windowTokens: number): Summarizer => ({ ctx: h.ctx, chatId: "solo", botId: "eng", botName: "Engineer", model: "claude-haiku-5-5", windowTokens });

  it("a memory made from turns that were since retried or edited away no longer holds", async () => {
    await kvSet(h.ctx.env.DB, "compaction:solo:eng", JSON.stringify({ upTo: "ent_gone", summary: "STALE-MEMORY", turns: 4, at: new Date().toISOString() }));
    const turns = [
      { id: "ent_1", turn: turnOf("a", "REPLY-A") },
      { id: "ent_2", turn: turnOf("b", "REPLY-B") },
    ];
    const out = await pastFor(memory(1_000_000), turns, 0);
    expect(JSON.stringify(out.messages)).not.toContain("STALE-MEMORY");
    expect(JSON.stringify(out.messages)).toContain("REPLY-A");
  });

  it("what happened while the bot was away is summarized when it is too long, but never the user's newest message", async () => {
    const blocks = [...Array.from({ length: 8 }, (_, i) => ({ type: "text", text: `[Designer]: ${big(`AWAY-${i}`, 3000)}` })), { type: "text", text: "USER-NOW: so what do we do?" }, { type: "text", text: "[Lead]: LEAD-AFTER" }];
    summarizer = () => "WHILE-AWAY: the designer proposed eight layouts.";
    const out = JSON.stringify(await fitFreshContext(memory(10_000), blocks, 8));
    expect(out).toContain("WHILE-AWAY");
    expect(out).toContain("USER-NOW");
    expect(out).toContain("LEAD-AFTER");
    expect(out).not.toContain("AWAY-3");
    // short enough: left as it is
    expect(await fitFreshContext(memory(1_000_000), blocks, 8)).toBe(blocks);
    // no summary: the oldest part is left out, with a note saying so
    summarizer = () => "";
    const cut = JSON.stringify(await fitFreshContext(memory(10_000), blocks, 8));
    expect(cut).toMatch(/earlier items? of this chat since your last turn/);
    expect(cut).not.toContain("AWAY-0");
    expect(cut).toContain("USER-NOW");
  });

  it("within one long reply, older tool output is cleared and the newest kept", () => {
    const result = (id: number, size: number) => ({ role: "user" as const, content: [{ type: "tool_result", tool_use_id: `t${id}`, content: `OUT-${id} ${"y".repeat(size)}` }] });
    const msgs = [result(1, 5000), result(2, 100), result(3, 5000), result(4, 5000), result(5, 5000), result(6, 5000)];
    expect(clearOldOutput(msgs)).toBe(2);
    const contents = msgs.map((m) => (m.content[0] as { content: string }).content);
    expect(contents[0]).toBe(CLEARED_OUTPUT);
    // short output isn't worth clearing
    expect(contents[1]).toContain("OUT-2");
    expect(contents[2]).toBe(CLEARED_OUTPUT);
    for (const i of [3, 4, 5]) expect(contents[i]).toContain(`OUT-${i + 1}`);
  });
});
