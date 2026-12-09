import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { type LaneTransport, type ModelReply, type Msg, setLaneTransport } from "../src/chatlane.ts";
import { handle } from "../src/index.ts";
import { publish, submit, subscribe } from "../src/lanehub.ts";
import { type Harness, makeHarness, req, until } from "./helpers.ts";

let h: Harness;

type Reply = { text?: string; wait?: Promise<void> };
function scripted(replies: ((body: Record<string, any>, signal?: AbortSignal) => Reply)[]) {
  const bodies: Record<string, any>[] = [];
  const transport: LaneTransport = async (_ctx, body, onText, signal): Promise<ModelReply> => {
    bodies.push(JSON.parse(JSON.stringify(body)));
    const next = replies.shift();
    if (!next) throw new Error("no scripted model reply");
    const r = next(body, signal);
    if (r.wait) {
      await Promise.race([
        r.wait,
        new Promise((_, rej) => signal?.addEventListener("abort", () => rej(Object.assign(new Error("aborted"), { name: "AbortError" })))),
      ]);
    }
    if (r.text) onText(r.text);
    return { message: { role: "assistant", content: r.text ? [{ type: "text", text: r.text }] : [] } as Msg, stopReason: "end_turn", model: "m", inputTokens: 1, outputTokens: 1 };
  };
  return { bodies, transport };
}
const lastUser = (b: Record<string, any>) => JSON.stringify(b.messages.findLast((m: { role: string }) => m.role === "user").content);

/** Read data events from a live SSE response until `n` arrived (or time runs out), then hang up. */
async function sseTake(res: Response, n: number, ms = 3000): Promise<{ id?: string; data: any }[]> {
  const reader = res.body!.getReader();
  const dec = new TextDecoder();
  const out: { id?: string; data: any }[] = [];
  let buf = "";
  const end = Date.now() + ms;
  while (out.length < n && Date.now() < end) {
    const chunk = await Promise.race([reader.read(), new Promise<null>((r) => setTimeout(() => r(null), Math.max(1, end - Date.now())))]);
    if (!chunk || chunk.done) break;
    buf += dec.decode(chunk.value, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i);
      buf = buf.slice(i + 2);
      const id = /^id: (.*)$/m.exec(block)?.[1];
      const data = /^data: (.*)$/m.exec(block)?.[1];
      if (data) out.push({ id, data: JSON.parse(data) });
    }
  }
  await reader.cancel().catch(() => undefined);
  return out;
}

async function setup() {
  h = makeHarness();
  for (const [id, name] of [["bot_a", "Ada"]]) {
    expect((await handle(req("PUT", `/bots/${id}`, { id, name, emoji: "🧪", role: "helper", mode: "fast", machine: "off", webSearch: false }), h.ctx)).status).toBe(200);
  }
  expect((await handle(req("PUT", "/chats/chat_1", { id: "chat_1", title: "Solo", botIds: ["bot_a"] }), h.ctx)).status).toBe(200);
}
const send = (text: string, clientId: string, attachments?: unknown[]) => handle(req("POST", "/chats/chat_1/messages", { clientId: `client-${clientId}`, text, attachments }), h.ctx);
const thread = async () => (await (await handle(req("GET", "/chats/chat_1/thread"), h.ctx)).json()) as { entries: any[]; status: { running?: string; queued: string[] } };

beforeEach(setup);
afterEach(async () => {
  setLaneTransport(null);
  await until(async () => !(await thread()).status.running && !(await thread()).status.queued.length).catch(() => undefined);
  await h.settle();
});

describe("web chat lane", () => {
  it("answers a message, idempotently, and the thread hides prompts and context", async () => {
    const m = scripted([() => ({ text: "Hello from **Ada**." })]);
    setLaneTransport(m.transport);
    const r = await send("hi there", "c1");
    expect(r.status).toBe(202);
    const body = (await r.json()) as { entryId: string; turnId: string; duplicate: boolean };
    expect(body.entryId).toBe("web-client-c1");
    const again = (await (await send("hi there", "c1")).json()) as { duplicate: boolean };
    expect(again.duplicate).toBe(true);
    await until(async () => (await thread()).entries.length === 2);
    const t = await thread();
    expect(t.entries.map((e) => e.kind)).toEqual(["user", "bot"]);
    expect(t.entries[1].text).toBe("Hello from **Ada**.");
    expect(t.entries[1].canRate).toBe(true);
    expect(JSON.stringify(t)).not.toContain("context");
    expect(JSON.stringify(t)).not.toContain("turn");
    expect(m.bodies).toHaveLength(1);
  });

  it("runs web and Telegram messages one at a time, in arrival order", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const m = scripted([() => ({ text: "first", wait: gate }), () => ({ text: "second" })]);
    setLaneTransport(m.transport);
    await send("from the web", "w1");
    await until(() => m.bodies.length === 1);
    const tg = submit(h.ctx, "chat_1", { id: "tg-1", kind: "user", text: "from telegram", at: new Date().toISOString() } as any, { surface: "telegram", tgChatId: "5" });
    expect(tg.position).toBe(1);
    await new Promise((r) => setTimeout(r, 30));
    expect(m.bodies).toHaveLength(1); // the second waits for the first
    release();
    await tg.done;
    expect(m.bodies.map(lastUser)).toEqual([expect.stringContaining("from the web"), expect.stringContaining("from telegram")]);
    const t = await thread();
    expect(t.entries.map((e) => e.text)).toEqual(["from the web", "first", "from telegram", "second"]);
  });

  it("streams events, replays what a reconnecting client missed, and asks it to resync after a gap", async () => {
    const m = scripted([() => ({ text: "streamed" })]);
    setLaneTransport(m.transport);
    const ctl = new AbortController();
    const live = await handle(new Request("https://forge.test/chats/chat_1/events", { headers: { authorization: `Bearer ${(h.ctx.env.APP_TOKEN)}` }, signal: ctl.signal }), h.ctx);
    const reading = sseTake(live, 7);
    await send("stream please", "s1");
    const evs = await reading;
    ctl.abort();
    expect(evs[0].data.type).toBe("hello");
    const types = evs.map((e) => (e.data.type === "lane" ? `lane:${e.data.event.type}` : e.data.type));
    expect(types).toEqual(expect.arrayContaining(["queued", "started", "lane:turn_started", "lane:text", "lane:turn_finished", "done"]));
    const started = evs.find((e) => e.data.type === "started")!;

    // reconnect after "started": the rest is replayed, in order
    const replay = await handle(req("GET", `/chats/chat_1/events?after=${started.id}`), h.ctx);
    const again = await sseTake(replay, 10, 300);
    expect(again[0].data.type).toBe("hello");
    expect(again.slice(1).map((e) => e.data.type)).toEqual(evs.slice(evs.indexOf(started) + 1).map((e) => e.data.type));

    // an id from another server run (or long gone) gets a resync
    const gap = await sseTake(await handle(req("GET", "/chats/chat_1/events?after=deadbeef.5"), h.ctx), 2, 300);
    expect(gap.map((e) => e.data.type)).toEqual(["hello", "resync"]);
    for (let i = 0; i < 2100; i++) publish(h.ctx, "chat_1", { type: "cleared" });
    const old = await sseTake(await handle(req("GET", `/chats/chat_1/events?after=${started.id}`), h.ctx), 2, 300);
    expect(old.map((e) => e.data.type)).toEqual(["hello", "resync"]);
  });

  it("stops the running turn only; a client hanging up stops nothing", async () => {
    const m = scripted([(_b) => ({ text: "never", wait: new Promise(() => undefined) }), () => ({ text: "next one" })]);
    setLaneTransport(m.transport);
    const ctl = new AbortController();
    const live = await handle(new Request("https://forge.test/chats/chat_1/events", { headers: { authorization: `Bearer ${h.ctx.env.APP_TOKEN}` }, signal: ctl.signal }), h.ctx);
    void sseTake(live, 1);
    await send("long task", "l1");
    await until(() => m.bodies.length === 1);
    ctl.abort(); // the browser went away
    await new Promise((r) => setTimeout(r, 20));
    expect((await thread()).status.running).toBeTruthy();
    await send("after", "l2");
    expect((await handle(req("POST", "/chats/chat_1/stop", {}), h.ctx)).status).toBe(200);
    await until(async () => (await thread()).entries.some((e) => e.text === "next one"));
    const texts = (await thread()).entries.map((e) => e.text);
    expect(texts).toContain("long task");
    expect(texts).toContain("next one");
  });

  it("checks attachments and keeps their bytes out of the thread", async () => {
    expect((await send("too many", "a1", Array.from({ length: 6 }, () => ({ kind: "text", name: "a.txt", data: "aGk=" })))).status).toBe(400);
    expect((await send("bad type", "a2", [{ kind: "image", mediaType: "image/svg+xml", name: "x.svg", data: "aGk=" }])).status).toBe(400);
    expect((await send("bad b64", "a3", [{ kind: "image", mediaType: "image/png", name: "x.png", data: "not base64!!" }])).status).toBe(400);
    const m = scripted([() => ({ text: "got it" })]);
    setLaneTransport(m.transport);
    const png = Buffer.from("89504e470d0a1a0a0000000d49484452", "hex").toString("base64");
    expect((await send("look", "a4", [{ kind: "image", mediaType: "image/png", name: "shot.png", data: png }, { kind: "text", name: "notes.md", data: Buffer.from("# notes").toString("base64") }])).status).toBe(202);
    await until(async () => (await thread()).entries.length === 2);
    const t = await thread();
    expect(t.entries[0].attachments).toEqual([
      { type: "image", mediaType: "image/png", name: "image-1", bytes: expect.any(Number) },
      { type: "text", mediaType: "text/plain", name: "notes.md", bytes: expect.any(Number) },
    ]);
    expect(JSON.stringify(t)).not.toContain(png);
    expect(JSON.stringify(m.bodies[0])).toContain(png); // the model did get it
    const file = await handle(req("GET", "/chats/chat_1/entries/web-client-a4/attachments/0"), h.ctx);
    expect(file.headers.get("content-type")).toBe("image/png");
    expect(file.headers.get("content-security-policy")).toContain("sandbox");
  });

  it("deletes a chat for good", async () => {
    const m = scripted([() => ({ text: "bye" })]);
    setLaneTransport(m.transport);
    await send("hello", "d1");
    await until(async () => (await thread()).entries.length === 2);
    expect((await handle(req("DELETE", "/chats/chat_1"), h.ctx)).status).toBe(200);
    expect((await handle(req("GET", "/chats/chat_1"), h.ctx)).status).toBe(404);
    expect((await handle(req("PUT", "/chats/chat_1", { id: "chat_1", title: "Solo", botIds: ["bot_a"] }), h.ctx)).status).toBe(410);
    const subs: unknown[] = [];
    const s = subscribe(h.ctx, "chat_1", undefined, (e) => subs.push(e));
    s.off();
  });
});
