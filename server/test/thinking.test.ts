import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ensureStore, writeFile } from "../src/brain.ts";
import { type LaneTransport, type ModelReply, type Msg, requestBody, setLaneTransport } from "../src/chatlane.ts";
import { handle } from "../src/index.ts";
import { sanitizeMessageRequest } from "../src/proxy.ts";
import { type Harness, makeHarness, req, until } from "./helpers.ts";

/**
 * Preserved thinking: a thinking block is only valid while the system prompt, tools and every earlier message are
 * unchanged. The chat lane keeps its system prompt fixed, appends learned knowledge as system messages, and asks the
 * API to drop (not fail on) blocks whose conversation did change.
 */

let h: Harness;

function scripted(n: number) {
  const bodies: Record<string, any>[] = [];
  let i = 0;
  const transport: LaneTransport = async (_ctx, body, onText): Promise<ModelReply> => {
    bodies.push(JSON.parse(JSON.stringify(body)));
    if (i++ >= n) throw new Error("no scripted model reply");
    onText(`answer ${i}`);
    const content = [
      { type: "thinking", thinking: `thought ${i}`, signature: `sig-${i}` },
      { type: "text", text: `answer ${i}` },
    ];
    return { message: { role: "assistant", content } as Msg, stopReason: "end_turn", model: "m", inputTokens: 1, outputTokens: 1 };
  };
  return { bodies, transport };
}

const thread = async () => (await (await handle(req("GET", "/chats/chat_1/thread"), h.ctx)).json()) as { entries: any[]; status: { running?: string; queued: string[] } };
const idle = async () => {
  const t = await thread();
  return !t.status.running && !t.status.queued.length;
};
async function say(text: string, id: string) {
  expect((await handle(req("POST", "/chats/chat_1/messages", { clientId: `client-${id}`, text }), h.ctx)).status).toBe(202);
  await until(async () => (await thread()).entries.some((e) => e.kind === "bot" && e.text.includes("answer")) && (await idle()));
}

beforeEach(async () => {
  h = makeHarness();
  await handle(req("PUT", "/bots/bot_a", { id: "bot_a", name: "Ada", emoji: "🧪", role: "strategist", mode: "deep", machine: "off", webSearch: false }), h.ctx);
  await handle(req("PUT", "/chats/chat_1", { id: "chat_1", title: "Solo", botIds: ["bot_a"] }), h.ctx);
});
afterEach(async () => {
  setLaneTransport(null);
  await until(idle).catch(() => undefined);
  await h.settle();
});

describe("thinking blocks stay valid across turns", () => {
  it("keeps the system prompt fixed and appends learned knowledge only when it changes", async () => {
    const m = scripted(3);
    setLaneTransport(m.transport);
    await say("first question", "1");
    await until(async () => m.bodies.length === 1);
    await say("second question", "2");
    await until(async () => m.bodies.length === 2);

    // the bot learns something between turns
    const store = await ensureStore(h.ctx.brain, "bot", "bot_a");
    await writeFile(h.ctx.brain, store.id, "/style.md", "The user likes short answers.");
    await say("third question", "3");
    await until(async () => m.bodies.length === 3);

    const [b1, b2, b3] = m.bodies;
    // one fixed system block, the same on every request
    expect(b1.system).toHaveLength(1);
    expect(JSON.stringify(b2.system)).toBe(JSON.stringify(b1.system));
    expect(JSON.stringify(b3.system)).toBe(JSON.stringify(b1.system));
    expect(JSON.stringify(b1.system)).not.toContain("learned_knowledge");

    const knowledgeNotes = (b: Record<string, any>) => b.messages.filter((x: Msg) => x.role === "system" && String(x.content).includes("<learned_knowledge>"));
    expect(knowledgeNotes(b1)).toHaveLength(1); // first turn: the knowledge as it is
    expect(knowledgeNotes(b2)).toHaveLength(1); // unchanged: nothing new appended
    expect(knowledgeNotes(b3)).toHaveLength(2); // changed: the new version appended after the user's message
    expect(String(knowledgeNotes(b3)[1].content)).toContain("The user likes short answers.");
    expect(b3.messages.at(-1).role).toBe("system");

    // append-only: each request starts with the previous request's messages, byte for byte
    expect(JSON.stringify(b2.messages.slice(0, b1.messages.length))).toBe(JSON.stringify(b1.messages));
    expect(JSON.stringify(b3.messages.slice(0, b2.messages.length + 1))).toBe(JSON.stringify([...b2.messages, b3.messages[b2.messages.length]]));
    // the earlier thinking block is sent back as it was
    expect(JSON.stringify(b3.messages)).toContain("sig-1");

    // outdated reasoning is dropped instead of failing the turn
    expect(b3.thinking).toEqual({ type: "adaptive", display: "summarized", block_binding: { prefix_mismatch_behavior: "drop_block" } });
  });

  it("sends the binding beta with block_binding, and strips thinking when thinking is off", () => {
    const bot = { id: "b", name: "B", emoji: "x", role: "r", instructions: "", mode: "fast" as const, machine: "off" as const, webSearch: false };
    const chat = { id: "c", title: "c", botIds: ["b"], isGroup: false, effectiveLeadId: "b" } as never;
    const history: Msg[] = [
      { role: "user", content: [{ type: "text", text: "hi" }] },
      { role: "assistant", content: [{ type: "thinking", thinking: "t", signature: "s" }, { type: "text", text: "hello" }] },
      { role: "user", content: [{ type: "text", text: "again" }] },
    ];
    const fast = requestBody(bot, chat, [bot], history);
    expect(fast.thinking).toEqual({ type: "disabled" });
    expect(JSON.stringify(fast.messages)).not.toContain("thinking\"");
    expect(sanitizeMessageRequest(fast).betas).not.toContain("thinking-binding-controls-2026-08-01");

    const build = requestBody({ ...bot, mode: "build" }, chat, [bot], history);
    expect(build.thinking).toEqual({ type: "adaptive", block_binding: { prefix_mismatch_behavior: "drop_block" } });
    expect(JSON.stringify(build.messages)).toContain("\"signature\":\"s\"");
    expect(sanitizeMessageRequest(build).betas).toContain("thinking-binding-controls-2026-08-01");
  });
});
