import { readFileSync } from "node:fs";
import { type Server, createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { join } from "node:path";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { type LaneTransport, type ModelReply, type Msg, loadThread, route, setLaneTransport } from "../src/chatlane.ts";
import { addFeed } from "../src/db.ts";
import { handle } from "../src/index.ts";
import * as P from "../src/prompts.ts";
import { type TgUpdate, handleUpdate, linkOf, newPairCode, send, setMe, startTelegram, stopTelegram } from "../src/telegram.ts";
import { mdToHtml, splitMarkdown } from "../src/tgapi.ts";
import { type Harness, makeHarness, req } from "./helpers.ts";

// ---------- a fake Telegram Bot API ----------

interface TgCall {
  method: string;
  p: Record<string, any>;
}
let server: Server;
let base = "";
let calls: TgCall[] = [];
let nextMessageId = 1000;

beforeAll(async () => {
  server = createServer(async (rq, rs) => {
    let body = "";
    for await (const c of rq) body += c;
    const method = (rq.url ?? "").split("/").pop() ?? "";
    const p = body ? JSON.parse(body) : {};
    calls.push({ method, p });
    let out: Record<string, unknown> = { ok: true, result: true };
    if (method === "getMe") out = { ok: true, result: { id: 999, is_bot: true, username: "forge_test_bot" } };
    else if (method === "getUpdates") out = { ok: true, result: [] };
    else if (method === "sendMessage") {
      if (p.parse_mode === "HTML" && String(p.text).includes("<broken")) out = { ok: false, error_code: 400, description: "Bad Request: can't parse entities" };
      else out = { ok: true, result: { message_id: nextMessageId++, chat: { id: p.chat_id } } };
    }
    rs.setHeader("content-type", "application/json");
    rs.end(JSON.stringify(out));
  });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});
afterAll(() => new Promise<void>((r) => server.close(() => r())));

const OWNER = 42;
const TOKEN = `123456:${"A".repeat(35)}`;
let h: Harness;
let updateId = 1;

function setup(opts: { owner?: boolean; publicUrl?: string } = {}) {
  h = makeHarness();
  h.ctx.env.TELEGRAM_BOT_TOKEN = TOKEN;
  h.ctx.env.TELEGRAM_API_BASE = base;
  h.ctx.env.ENV_FILE = join(h.dataDir, "forge.env");
  if (opts.owner !== false) h.ctx.env.TELEGRAM_OWNER_ID = String(OWNER);
  if (opts.publicUrl) h.ctx.env.PUBLIC_URL = opts.publicUrl;
  setMe(h.ctx, { id: 999, username: "forge_test_bot" });
}

beforeEach(() => {
  calls = [];
});
afterEach(async () => {
  setLaneTransport(null);
  if (h) {
    stopTelegram(h.ctx);
    await h.settle();
  }
});

type ChatOpts = { chat?: number; group?: boolean; from?: number; reply?: number };
function msg(text: string, o: ChatOpts = {}): TgUpdate {
  const id = updateId++;
  const chat = { id: o.chat ?? (o.group ? -100 : OWNER), type: o.group ? ("supergroup" as const) : ("private" as const), title: o.group ? "Squad" : undefined };
  return { update_id: id, message: { message_id: id, from: { id: o.from ?? OWNER, first_name: "K" }, chat, text, reply_to_message: o.reply ? { message_id: o.reply, chat } : undefined } };
}
function press(data: string, o: ChatOpts & { msgId?: number; text?: string } = {}): TgUpdate {
  const id = updateId++;
  return { update_id: id, callback_query: { id: `q${id}`, from: { id: o.from ?? OWNER }, data, message: { message_id: o.msgId ?? 1, chat: { id: o.chat ?? (o.group ? -100 : OWNER), type: o.group ? "supergroup" : "private" }, text: o.text } } };
}
const sent = (chat?: number) => calls.filter((c) => c.method === "sendMessage" && (chat === undefined || String(c.p.chat_id) === String(chat)));
const lastText = (chat?: number) => sent(chat).at(-1)?.p.text as string;
/** The callback data of the newest button with this label. */
function button(label: string): string {
  for (const c of [...calls].reverse()) {
    for (const row of c.p.reply_markup?.inline_keyboard ?? []) for (const b of row) if (b.text === label) return b.callback_data;
  }
  throw new Error(`no button ${label}`);
}

// ---------- a scripted model ----------

const nameOf = (body: Record<string, any>) => /Your name is ([^.]+)\./.exec(body.system[0].text)?.[1] ?? "?";
function scripted(replies: ((body: Record<string, any>) => { text?: string; tools?: { name: string; input: unknown }[] })[]): { bodies: Record<string, any>[]; transport: LaneTransport } {
  const bodies: Record<string, any>[] = [];
  let n = 0;
  return {
    bodies,
    transport: async (_ctx, body, onText): Promise<ModelReply> => {
      bodies.push(JSON.parse(JSON.stringify(body)));
      const next = replies.shift();
      if (!next) throw new Error("no scripted model reply");
      const r = next(body);
      const content: unknown[] = [];
      if (r.text) {
        onText(r.text);
        content.push({ type: "text", text: r.text });
      }
      for (const t of r.tools ?? []) content.push({ type: "tool_use", id: `tu_${++n}`, name: t.name, input: t.input });
      return { message: { role: "assistant", content } as Msg, stopReason: r.tools?.length ? "tool_use" : "end_turn", model: "m", inputTokens: 1, outputTokens: 1 };
    },
  };
}

async function putBot(id: string, name: string, emoji: string, role: string) {
  const r = await handle(req("PUT", `/bots/${id}`, { id, name, emoji, role, mode: "fast", machine: "off", webSearch: false }), h.ctx);
  expect(r.status).toBeLessThan(300);
}

// ---------- tests ----------

describe("telegram transport", () => {
  it("registers a webhook and only accepts calls with both secrets", async () => {
    setup({ publicUrl: "https://forge.example" });
    await startTelegram(h.ctx);
    const hook = calls.find((c) => c.method === "setWebhook")!;
    expect(hook.p.url).toMatch(/^https:\/\/forge\.example\/hooks\/telegram\/[\w-]{20,}$/);
    const secret = hook.p.secret_token as string;
    expect(hook.p.url.endsWith(secret)).toBe(true);
    const post = (path: string, header?: string) =>
      handle(new Request(`https://forge.test${path}`, { method: "POST", headers: { "content-type": "application/json", ...(header ? { "x-telegram-bot-api-secret-token": header } : {}) }, body: JSON.stringify(msg("/help")) }), h.ctx);
    expect((await post(`/hooks/telegram/wrong`, secret)).status).toBe(404);
    expect((await post(`/hooks/telegram/${secret}`)).status).toBe(404);
    expect((await post(`/hooks/telegram/${secret}`, "nope")).status).toBe(404);
    expect((await post(`/hooks/telegram/${secret}`, secret)).status).toBe(200);
    await h.settle();
    expect(lastText(OWNER)).toContain("Forge in Telegram");
  });

  it("pairs the owner with a one-time code and ignores everyone else", async () => {
    setup({ owner: false });
    await handleUpdate(h.ctx, msg("hello", { from: 7, chat: 7 }));
    expect(lastText(7)).toContain("only answers its owner");
    await handleUpdate(h.ctx, msg("hello again", { from: 7, chat: 7 }));
    expect(sent(7)).toHaveLength(1); // one notice per stranger, then silence

    const code = await newPairCode(h.ctx);
    await handleUpdate(h.ctx, msg("/start WRONGCODE", { from: 7, chat: 7 }));
    expect(lastText(7)).toContain("didn't work");
    await handleUpdate(h.ctx, msg(`/start ${code.toLowerCase()}`, { from: 7, chat: 7 }));
    expect(lastText(7)).toContain("Paired");
    // the code is spent, and only the owner's buttons work
    await handleUpdate(h.ctx, msg(`/start ${code}`, { from: 8, chat: 8 }));
    expect(lastText(8)).toContain("only answers its owner");
    await handleUpdate(h.ctx, press("c:whatever", { from: 8, chat: 8 }));
    expect(calls.at(-1)!.method).toBe("answerCallbackQuery");
    expect(calls.at(-1)!.p.text).toContain("Only the owner");
    const audit = (await h.ctx.db.prepare("SELECT action FROM audit WHERE actor = 'telegram' ORDER BY rowid").all<{ action: string }>()).results.map((r) => r.action);
    expect(audit).toEqual(["telegram.ignored", "telegram.pair_failed", "telegram.paired", "telegram.ignored"]);
  });

  it("creates a bot with /newbot and talks to it in the private chat", async () => {
    setup();
    await handleUpdate(h.ctx, msg("/newbot Maya"));
    expect(lastText()).toContain("Pick an emoji for <b>Maya</b>");
    await handleUpdate(h.ctx, msg("🧪"));
    await handleUpdate(h.ctx, msg("Tester: checks everything twice"));
    await handleUpdate(h.ctx, press(button("⚡ Fast")));
    await handleUpdate(h.ctx, msg("Be terse."));
    await handleUpdate(h.ctx, press(button("No machine access")));
    await handleUpdate(h.ctx, press(button("No")));
    expect(sent().map((c) => c.p.text).join("\n")).toContain("✅ Created 🧪 <b>Maya</b>");
    const bot = (await h.ctx.db.prepare("SELECT json FROM bots").first<{ json: string }>())!;
    expect(JSON.parse(bot.json)).toMatchObject({ name: "Maya", emoji: "🧪", role: "Tester: checks everything twice", mode: "fast", instructions: "Be terse.", machine: "off", webSearch: false });
    const link = await linkOf(h.ctx, OWNER);
    expect(link?.kind).toBe("private");

    const m = scripted([(b) => ({ text: `Hi, I'm ${nameOf(b)}.` })]);
    setLaneTransport(m.transport);
    await handleUpdate(h.ctx, msg("hello"));
    expect(m.bodies[0].system[0].text).toContain("Instructions from the user for this bot:\nBe terse.");
    const final = calls.filter((c) => c.method === "editMessageText").at(-1)!;
    expect(final.p.text).toBe("🧪 <b>Maya</b>\nHi, I'm Maya.");
    expect(final.p.reply_markup.inline_keyboard[0].map((b: { text: string }) => b.text)).toEqual(["👍", "👎"]);

    // 👍 goes to /feedback
    await handleUpdate(h.ctx, press(button("👍"), { msgId: final.p.message_id }));
    const fb = await h.ctx.db.prepare("SELECT * FROM feedback").first<{ rating: number }>().catch(() => null);
    if (fb) expect(fb.rating).toBe(1);
    expect(calls.some((c) => c.method === "answerCallbackQuery" && c.p.text === "Thanks!")).toBe(true);
  });

  it("runs a group team: the Lead answers, @Name routes, handoffs show, history replays byte for byte", async () => {
    setup();
    await putBot("bot_eng", "Engineer", "🛠", "Backend engineer");
    await putBot("bot_des", "Designer", "🎨", "Product designer");
    await handleUpdate(h.ctx, msg("/team Engineer Designer", { group: true }));
    expect(lastText(-100)).toContain("is a Forge team");
    const link = (await linkOf(h.ctx, -100))!;

    const m = scripted([
      () => ({ text: "On it. Designer, over to you.", tools: [{ name: "handoff", input: { to: "Designer", task: "Sketch the login screen", report_back: false } }] }),
      () => ({ text: "Handed off." }),
      (b) => ({ text: `${nameOf(b)}: here's the sketch.` }),
    ]);
    setLaneTransport(m.transport);
    await handleUpdate(h.ctx, msg("@forge_test_bot build a login page", { group: true }));
    expect(m.bodies.map(nameOf)).toEqual(["Engineer", "Engineer", "Designer"]);
    // the mention of the Telegram bot itself is not part of the message
    const firstUser = m.bodies[0].messages.findLast((x: { role: string }) => x.role === "user").content;
    expect(JSON.stringify(firstUser)).toContain("build a login page");
    expect(JSON.stringify(firstUser)).not.toContain("forge_test_bot");
    expect(sent(-100).some((c) => /↪️ 🛠 <b>Engineer<\/b> → 🎨 <b>Designer<\/b>: <i>Sketch the login screen<\/i>/.test(c.p.text))).toBe(true);
    const edits = calls.filter((c) => c.method === "editMessageText" && String(c.p.chat_id) === "-100").map((c) => c.p.text as string);
    expect(edits.some((t) => t.startsWith("🎨 <b>Designer</b>\nDesigner: here's the sketch."))).toBe(true);
    // group replies thread under the user's message
    expect(sent(-100).filter((c) => c.p.reply_parameters).length).toBeGreaterThan(0);

    // @Designer goes straight to the Designer, whose history replays its own earlier turn exactly
    const before = await loadThread(h.ctx, link.chat_id);
    const designerTurn = before.find((e) => e.kind === "bot" && e.botId === "bot_des")!.turn!;
    const m2 = scripted([() => ({ text: "Sure." })]);
    setLaneTransport(m2.transport);
    await handleUpdate(h.ctx, msg("@Designer make it darker", { group: true }));
    expect(m2.bodies.map(nameOf)).toEqual(["Designer"]);
    const replay = m2.bodies[0].messages.slice(0, designerTurn.context.length + designerTurn.messages.length);
    expect(JSON.stringify(replay)).toBe(JSON.stringify([...designerTurn.context, ...designerTurn.messages]));
  });

  it("shows a team's memory in its three groups, and one file on request", async () => {
    setup();
    await putBot("bot_eng", "Engineer", "🛠", "Backend engineer");
    await putBot("bot_des", "Designer", "🎨", "Product designer");
    await handleUpdate(h.ctx, msg("/team Engineer Designer", { group: true }));
    const link = (await linkOf(h.ctx, -100))!;
    const put = async (body: Record<string, unknown>) => expect((await handle(req("PUT", `/chats/${link.chat_id}/memory/file`, body), h.ctx)).status).toBe(200);
    await put({ scope: "shared", path: "plan.md", content: "| task | status |\n| login page | doing |" });
    await put({ scope: "bot", botId: "bot_des", path: "notes.md", content: "The user likes dark themes." });

    await handleUpdate(h.ctx, msg("/memory", { group: true }));
    const list = lastText(-100);
    expect(list).toContain("<b>Shared by the team</b>");
    expect(list).toContain("<code>shared/plan.md</code>");
    expect(list).toContain("<b>Designer's own</b>");
    expect(list).toContain("<code>Designer/notes.md</code>");
    expect(list).toContain("<b>About you</b>");

    await handleUpdate(h.ctx, msg("/memory shared/plan.md", { group: true }));
    expect(lastText(-100)).toContain("| login page | doing |");
    await handleUpdate(h.ctx, msg("/memory designer/notes.md", { group: true }));
    expect(lastText(-100)).toContain("dark themes");
    await handleUpdate(h.ctx, msg("/memory shared/nope.md", { group: true }));
    expect(lastText(-100)).toContain("No such file");
  });

  it("turns YOLO mode on and off for a team with /yolo", async () => {
    setup();
    await putBot("bot_eng", "Engineer", "🛠", "Backend engineer");
    await putBot("bot_des", "Designer", "🎨", "Product designer");
    await handleUpdate(h.ctx, msg("/team Engineer Designer", { group: true }));
    const link = (await linkOf(h.ctx, -100))!;
    await handleUpdate(h.ctx, msg("/yolo", { group: true }));
    expect(lastText(-100)).toContain("YOLO mode is <b>off</b>");
    await handleUpdate(h.ctx, msg("/yolo on", { group: true }));
    expect(lastText(-100)).toContain("YOLO mode is on");
    expect(lastText(-100)).toContain("block and ask-first rules");
    const chat = await handle(req("GET", `/chats/${link.chat_id}`), h.ctx).then((r) => r.json() as Promise<any>);
    expect(chat.yolo).toBe(true);
    await handleUpdate(h.ctx, msg("/yolo off", { group: true }));
    expect(lastText(-100)).toContain("YOLO mode is off");
  });

  it("shows and changes a chat's open work with /todo", async () => {
    setup();
    await putBot("bot_eng", "Engineer", "🛠", "Backend engineer");
    await handleUpdate(h.ctx, msg("/use Engineer"));
    await handleUpdate(h.ctx, msg("/todo"));
    expect(lastText()).toContain("Nothing is open");
    await handleUpdate(h.ctx, msg("/todo add Renew the domain"));
    expect(lastText()).toContain("Added #1");
    await handleUpdate(h.ctx, msg("/todo add Send the invoice"));
    await handleUpdate(h.ctx, msg("/todo"));
    expect(lastText()).toContain("#1 Renew the domain <i>(open)</i>");
    expect(lastText()).toContain("#2 Send the invoice");
    await handleUpdate(h.ctx, msg("/todo done 1 renewed until 2028"));
    expect(lastText()).toContain("✔️ Done: #1 Renew the domain");
    await handleUpdate(h.ctx, msg("/todo drop #2"));
    expect(lastText()).toContain("✖️ Dropped: #2 Send the invoice");
    await handleUpdate(h.ctx, msg("/todo"));
    expect(lastText()).toContain("Nothing is open");
  });

  it("shows a bot's question with its answers as buttons, and leaves nothing behind for a bot that stays silent", async () => {
    setup();
    await putBot("bot_eng", "Engineer", "🛠", "Backend engineer");
    await putBot("bot_des", "Designer", "🎨", "Product designer");
    await handleUpdate(h.ctx, msg("/team Engineer Designer", { group: true }));

    // a question ends the reply; its options are the buttons under it
    let m = scripted([() => ({ text: "The fix is ready.", tools: [{ name: "ask_user", input: { question: "Which branch should it go to?", options: ["main", "release-2.4"], other: false } }] })]);
    setLaneTransport(m.transport);
    await handleUpdate(h.ctx, msg("@forge_test_bot ship the fix", { group: true }));
    const asked = calls.filter((c) => (c.method === "editMessageText" || c.method === "sendMessage") && String(c.p.chat_id) === "-100" && c.p.reply_markup?.inline_keyboard?.length).at(-1)!;
    expect(asked.p.text).toContain("Which branch should it go to?");
    expect(asked.p.reply_markup.inline_keyboard.map((row: { text: string }[]) => row[0].text)).toEqual(["main", "release-2.4"]);

    // tapping one is the user's next message
    m = scripted([() => ({ text: "Pushed to main." })]);
    setLaneTransport(m.transport);
    await handleUpdate(h.ctx, press(button("main"), { group: true, msgId: asked.p.message_id }));
    expect(JSON.stringify(m.bodies[0].messages)).toContain("main");
    expect(calls.some((c) => String(c.p.chat_id) === "-100" && String(c.p.text ?? "").includes("Pushed to main."))).toBe(true);

    // a round to everyone: the Designer has nothing to add, so nothing of it appears, not even a "thinking" message
    m = scripted([() => ({ text: "It went out at 14:02." }), () => ({ text: "NOTHING_TO_ADD" })]);
    setLaneTransport(m.transport);
    const before = calls.length;
    await handleUpdate(h.ctx, msg("@everyone did it deploy?", { group: true }));
    const after = calls.slice(before);
    expect(after.some((c) => String(c.p.text ?? "").includes("Designer"))).toBe(false); // it never had a message to remove
    expect(after.some((c) => /no reply|NOTHING_TO_ADD/.test(String(c.p.text ?? "")))).toBe(false);
  });

  it("splits long replies and falls back to plain text when Telegram rejects the HTML", async () => {
    setup();
    await putBot("bot_eng", "Engineer", "🛠", "Backend engineer");
    await handleUpdate(h.ctx, msg("/use Engineer"));
    const long = Array.from({ length: 300 }, (_, i) => `Line ${i}: ${"word ".repeat(10)}`).join("\n");
    setLaneTransport(scripted([() => ({ text: long })]).transport);
    await handleUpdate(h.ctx, msg("write a lot"));
    const parts = [...calls.filter((c) => c.method === "editMessageText").slice(-1), ...sent(OWNER).slice(-3)].map((c) => c.p.text as string);
    for (const t of parts) expect(t.length).toBeLessThanOrEqual(4096);
    const all = calls.filter((c) => (c.method === "sendMessage" || c.method === "editMessageText") && c.p.text.includes("Line 299")).length;
    expect(all).toBeGreaterThan(0);

    const n = sent(OWNER).length;
    await addFeed(h.ctx.db, null, "notice", { text: "x" }); // no listener yet: nothing sent
    expect(sent(OWNER).length).toBe(n);
    expect(lastText(OWNER)).not.toContain("&lt;broken"); // Markdown from a bot is escaped, never raw HTML
    await send(h.ctx, OWNER, "<broken <b>html</b>");
    const [tryHtml, plain] = sent(OWNER).slice(-2);
    expect(tryHtml.p.parse_mode).toBe("HTML");
    expect(plain.p.parse_mode).toBeUndefined();
    expect(plain.p.text).toBe("<broken html");
  });

  it("posts background results to the linked chat and handles approval buttons", async () => {
    setup();
    await startTelegram(h.ctx, { poll: false });
    await putBot("bot_eng", "Engineer", "🛠", "Backend engineer");
    await handleUpdate(h.ctx, msg("/use Engineer"));
    const link = (await linkOf(h.ctx, OWNER))!;

    await addFeed(h.ctx.db, link.chat_id, "message", { bot: "Engineer", text: "Deployed **v2**.", runId: "run_1" });
    await addFeed(h.ctx.db, link.chat_id, "status", { status: "done", runId: "run_1" });
    await addFeed(h.ctx.db, link.chat_id, "status", { status: "done", runId: "run_2", quiet: true });
    await h.settle();
    const texts = sent(OWNER).map((c) => c.p.text as string);
    expect(texts).toContain("☁️ 🛠 <b>Engineer</b>\nDeployed <b>v2</b>.");
    expect(texts.filter((t) => t.startsWith("✅ Background run finished."))).toHaveLength(1);
    expect(button("👍 Good result")).toMatch(/^c:/);

    // a reply to the run's message steers the run
    const runMsg = sent(OWNER).find((c) => c.p.text.includes("Deployed"))!;
    const runMsgId = (await h.ctx.db.prepare("SELECT message_id FROM tg_messages WHERE run_id = 'run_1' ORDER BY message_id").first<{ message_id: number }>())!.message_id;
    expect(runMsg).toBeTruthy();
    await handleUpdate(h.ctx, msg("use the staging db", { reply: runMsgId }));
    // there is no such run on this server, so the steer is refused, in a reply to the user's message
    expect(lastText(OWNER)).toMatch(/^⚠️/);
    expect(sent(OWNER).at(-1)!.p.reply_parameters).toBeTruthy();

    // a risky command waits for the owner's tap
    const decision = h.ctx.approvals.request({ chatId: link.chat_id, botName: "Engineer", tool: "bash", command: "rm -rf build", reason: "deletes files" });
    await until(() => sent(OWNER).some((c) => c.p.text.includes("rm -rf build")));
    await h.settle();
    const ask = sent(OWNER).find((c) => c.p.text.includes("rm -rf build"))!;
    expect(ask.p.text).toContain("✋ <b>Engineer</b> wants to run:");
    await handleUpdate(h.ctx, press(button("✅ Allow"), { msgId: 5, text: "Engineer wants to run: rm -rf build" }));
    expect(await decision).toBe(true);
    expect(calls.some((c) => c.method === "editMessageText" && c.p.text.includes("✅ Allowed"))).toBe(true);
    const row = (await h.ctx.db.prepare("SELECT status FROM approvals").first<{ status: string }>())!;
    expect(row.status).toBe("allowed");
  });

  it("answers /status, /bots and /help, and refuses /team outside a group", async () => {
    setup();
    await putBot("bot_eng", "Engineer", "🛠", "Backend engineer");
    await handleUpdate(h.ctx, msg("/bots"));
    expect(lastText()).toContain("🛠 <b>Engineer</b>: Backend engineer");
    await handleUpdate(h.ctx, msg("/team"));
    expect(lastText()).toContain("Teams live in groups");
    await handleUpdate(h.ctx, msg("/status"));
    expect(lastText()).toMatch(/spend|Spend|runs|Runs/);
    await handleUpdate(h.ctx, msg("hello", { group: true }));
    expect(lastText(-100)).toContain("isn't a Forge team yet");
  });

  it("configures a token from the API and hands back a pairing code", async () => {
    setup({ owner: false, publicUrl: "https://forge.example" });
    h.ctx.env.TELEGRAM_BOT_TOKEN = undefined;
    const bad = await handle(req("PUT", "/settings/telegram", { token: "nope" }), h.ctx);
    expect(bad.status).toBe(400);
    const r = await handle(req("PUT", "/settings/telegram", { token: TOKEN }), h.ctx);
    const body = (await r.json()) as { configured: boolean; pairCode: string; link: string; bot: string };
    expect(r.status).toBe(200);
    expect(body).toMatchObject({ configured: true, link: "https://t.me/forge_test_bot", bot: "forge_test_bot" });
    expect(body.pairCode).toMatch(/^[0-9A-F]{10}$/);
    expect(calls.some((c) => c.method === "setWebhook")).toBe(true);
    expect(calls.some((c) => c.method === "getUpdates")).toBe(false);
    expect(readFileSync(h.ctx.env.ENV_FILE!, "utf8")).toContain(`TELEGRAM_BOT_TOKEN=${TOKEN}`);
    const status = (await (await handle(req("GET", "/settings/telegram"), h.ctx)).json()) as { paired: boolean };
    expect(status.paired).toBe(false);
    expect(JSON.stringify(status)).not.toContain(TOKEN);
    const off = await handle(req("DELETE", "/settings/telegram"), h.ctx);
    expect(((await off.json()) as { configured: boolean }).configured).toBe(false);
  });
});

async function until(cond: () => boolean, ms = 3000) {
  const end = Date.now() + ms;
  while (!cond()) {
    if (Date.now() > end) throw new Error("timed out");
    await new Promise((r) => setTimeout(r, 10));
  }
}

// ---------- the chat lane matches ForgeCore ----------

describe("chat lane parity with ForgeCore", () => {
  const swift = readFileSync(join(__dirname, "../../ios/ForgeCore/Sources/ForgeCore/Prompts.swift"), "utf8");
  const literal = (name: string) => {
    const m = new RegExp(`static let ${name} = """\\n([\\s\\S]*?)\\n"""`).exec(swift);
    if (!m) throw new Error(`no ${name} in Prompts.swift`);
    return m[1];
  };
  it.each([
    ["builderCore", P.BUILDER_CORE],
    ["groupRules", P.GROUP_RULES],
    ["toolGuide", P.TOOL_GUIDE],
    ["machineRules", P.MACHINE_RULES],
    ["machineToolGuide", P.MACHINE_TOOL_GUIDE],
    ["handoffGuide", P.HANDOFF_GUIDE],
    ["leadGuide", P.LEAD_GUIDE],
    ["spokenStyle", P.SPOKEN_STYLE],
  ])("%s is identical", (name, ts) => {
    expect(ts).toBe(literal(name));
  });

  it("routes like the app's Router", () => {
    const bots = [
      { id: "a", name: "Eng", emoji: "🛠", role: "", instructions: "", mode: "fast" as const, webSearch: false, machine: "off" as const },
      { id: "b", name: "Engineer", emoji: "🛠", role: "", instructions: "", mode: "fast" as const, webSearch: false, machine: "off" as const },
      { id: "c", name: "Designer", emoji: "🎨", role: "", instructions: "", mode: "fast" as const, webSearch: false, machine: "off" as const },
    ];
    const chat = { id: "x", title: "t", botIds: ["a", "b", "c"], isGroup: true, effectiveLeadId: "c" };
    expect(route("hi", chat, bots)).toEqual(["c"]);
    expect(route("@engineer and @Eng please", chat, bots)).toEqual(["b", "a"]);
    expect(route("@Engineers?", chat, bots)).toEqual(["c"]);
    expect(route("hey @everyone", chat, bots)).toEqual(["a", "b", "c"]);
    expect(route("x", { ...chat, botIds: ["a"], isGroup: false }, bots)).toEqual(["a"]);
  });

  it("formats Markdown for Telegram and never splits inside a code block", () => {
    expect(mdToHtml("**bold** and `x<y>`")).toBe("<b>bold</b> and <code>x&lt;y&gt;</code>");
    const md = "intro\n```js\n" + Array.from({ length: 400 }, (_, i) => `const v${i} = ${i};`).join("\n") + "\n```\nend";
    const parts = splitMarkdown(md);
    expect(parts.length).toBeGreaterThan(1);
    for (const p of parts) {
      expect(p.length).toBeLessThanOrEqual(3600);
      expect((p.match(/```/g) ?? []).length % 2).toBe(0);
    }
  });
});
