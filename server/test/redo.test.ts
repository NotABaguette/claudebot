import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { type LaneEntry, type LaneTransport, type ModelReply, type Msg, hadLastingEffects, setLaneTransport } from "../src/chatlane.ts";
import { handle } from "../src/index.ts";
import { type Harness, makeHarness, req, until } from "./helpers.ts";

/**
 * Retry and edit rewind the thread and answer again. What stays must be exactly what was replayed before, so the
 * bots' earlier reasoning (thinking blocks) stays valid and the prompt cache still matches.
 */

let h: Harness;
let bodies: Record<string, any>[];
let gate: Promise<void> | null;

function scripted(): LaneTransport {
  let n = 0;
  return async (_ctx, body, onText): Promise<ModelReply> => {
    bodies.push(JSON.parse(JSON.stringify(body)));
    if (gate) await gate;
    n++;
    onText(`answer ${n}`);
    const content = [
      { type: "thinking", thinking: `thought ${n}`, signature: `sig-${n}` },
      { type: "text", text: `answer ${n}` },
    ];
    return { message: { role: "assistant", content } as Msg, stopReason: "end_turn", model: "m", inputTokens: 1, outputTokens: 1 };
  };
}

type Thread = { entries: { id: string; kind: string; text: string }[]; status: { running?: string; queued: string[] } };
const thread = async () => (await (await handle(req("GET", "/chats/chat_1/thread"), h.ctx)).json()) as Thread;
const idle = async () => {
  const t = await thread();
  return !t.status.running && !t.status.queued.length;
};
async function say(text: string, id: string) {
  expect((await handle(req("POST", "/chats/chat_1/messages", { clientId: `client-${id}`, text }), h.ctx)).status).toBe(202);
  const want = bodies.length + 1;
  await until(async () => bodies.length >= want && (await idle()));
}
const redo = (entryId: string, body: Record<string, unknown> = {}) => handle(req("POST", `/chats/chat_1/entries/${entryId}/redo`, body), h.ctx);

beforeEach(async () => {
  h = makeHarness();
  bodies = [];
  gate = null;
  setLaneTransport(scripted());
  await handle(req("PUT", "/bots/bot_a", { id: "bot_a", name: "Ada", emoji: "🧪", role: "strategist", mode: "deep", machine: "off", webSearch: false }), h.ctx);
  await handle(req("PUT", "/chats/chat_1", { id: "chat_1", title: "Solo", botIds: ["bot_a"] }), h.ctx);
});
afterEach(async () => {
  setLaneTransport(null);
  await until(idle).catch(() => undefined);
  await h.settle();
});

describe("retry and edit", () => {
  it("retry sends exactly the request the first answer came from, and hides the old answer", async () => {
    await say("first question", "1");
    await say("second question", "2");
    const before = await thread();
    expect(before.entries.map((e) => e.text)).toEqual(["first question", "answer 1", "second question", "answer 2"]);

    expect((await redo(before.entries[3].id)).status).toBe(202);
    await until(async () => bodies.length === 3 && (await idle()));
    // byte for byte the same request: same system, tools, history and earlier thinking blocks
    expect(JSON.stringify(bodies[2])).toBe(JSON.stringify(bodies[1]));
    expect(JSON.stringify(bodies[2].messages)).toContain("sig-1");
    expect((await thread()).entries.map((e) => e.text)).toEqual(["first question", "answer 1", "second question", "answer 3"]);

    // retry from your own message works the same way
    const t = await thread();
    expect((await redo(t.entries[2].id)).status).toBe(202);
    await until(async () => bodies.length === 4 && (await idle()));
    expect(JSON.stringify(bodies[3])).toBe(JSON.stringify(bodies[1]));
    expect((await thread()).entries.map((e) => e.text)).toEqual(["first question", "answer 1", "second question", "answer 4"]);
    expect(((await (await handle(req("GET", "/chats"), h.ctx)).json()) as { id: string; last: { text: string } }[]).find((c) => c.id === "chat_1")?.last.text).toBe("answer 4");
  });

  it("edit replaces your message, keeps everything before it as it was, and takes out what came after", async () => {
    await say("first question", "1");
    await say("second question", "2");
    await say("third question", "3");
    const t = await thread();
    const second = t.entries[2];
    expect((await redo(second.id, { clientId: "client-edit-1", text: "second question, better" })).status).toBe(202);
    await until(async () => bodies.length === 4 && (await idle()));

    const [, b2, , b4] = bodies;
    // the request up to the edited message is the one the second answer came from
    expect(JSON.stringify(b4.messages.slice(0, b2.messages.length - 1))).toBe(JSON.stringify(b2.messages.slice(0, -1)));
    expect(JSON.stringify(b4.messages.at(-1))).toContain("second question, better");
    expect(JSON.stringify(b4)).not.toContain("third question");
    expect((await thread()).entries.map((e) => e.text)).toEqual(["first question", "answer 1", "second question, better", "answer 4"]);

    // the old messages are kept for the record (feedback and Telegram links still find them)
    const kept = await h.ctx.db.prepare("SELECT COUNT(*) AS n FROM lane_entries WHERE chat_id = 'chat_1' AND cut_at IS NOT NULL").first<{ n: number }>();
    expect(kept?.n).toBe(4);
    expect((await redo(t.entries[4].id)).status).toBe(404);
    expect((await redo(t.entries[1].id, { clientId: "client-edit-2", text: "not mine" })).status).toBe(400);
    const audit = await h.ctx.db.prepare("SELECT action FROM audit WHERE action LIKE 'chat.%' ORDER BY at").all<{ action: string }>();
    expect(audit.results.map((r) => r.action)).toContain("chat.edit");
  });

  it("waits for the chat to be free", async () => {
    await say("first question", "1");
    let release!: () => void;
    gate = new Promise((r) => (release = r));
    expect((await handle(req("POST", "/chats/chat_1/messages", { clientId: "client-busy", text: "slow one" }), h.ctx)).status).toBe(202);
    await until(async () => bodies.length === 2);
    const first = (await thread()).entries[1];
    expect((await redo(first.id)).status).toBe(409);
    release();
    gate = null;
    await until(idle);
  });

  it("notes when a discarded answer had already changed something", () => {
    const turn = (name: string): LaneEntry =>
      ({
        id: "e",
        kind: "bot",
        text: "",
        at: "",
        turn: { context: [], messages: [{ role: "assistant", content: [{ type: "tool_use", id: "t", name, input: {} }] }], model: "m", inputTokens: 0, outputTokens: 0, skillsUsed: [] },
      }) as unknown as LaneEntry;
    expect(hadLastingEffects([turn("web_search")])).toBe(false);
    expect(hadLastingEffects([turn("write_file")])).toBe(true);
  });
});
