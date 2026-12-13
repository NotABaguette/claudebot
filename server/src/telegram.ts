import { randomBytes } from "node:crypto";
import { audit } from "./audit.ts";
import { type LaneApi, type LaneEntry, type LaneEvent, laneSetup } from "./chatlane.ts";
import { apiFor, abort as abortTurn, newTurnId, redo, submit, subscribe } from "./lanehub.ts";
import type { Ctx } from "./context.ts";
import { getBot, getChat, onFeed } from "./db.ts";
import { saveEnvValue } from "./env.ts";
import { bad, json, nowIso, safeEqual } from "./http.ts";
import { type Button, TG_LIMIT, TgError, esc, header, keyboard, mdToHtml, splitMarkdown, stripHtml, tg, tgDownload } from "./tgapi.ts";
import { runCommand, useBot, wizardStep } from "./tgcommands.ts";

/**
 * Forge in Telegram: one Telegram bot speaks for every Forge bot ("🛠 Engineer: ..."), in a group
 * (a team) or the private chat (one bot). It does what the app does: fast chat with handoffs and the
 * team machine (chatlane.ts), plus commands for everything else (tgcommands.ts), which call the same
 * HTTP routes the app calls. Background results, approvals and notices arrive here as they happen.
 *
 * Only the owner is listened to: the Telegram user who paired with /start <code> (or TELEGRAM_OWNER_ID).
 */

export interface TgUser {
  id: number;
  first_name?: string;
  username?: string;
}
export interface TgChat {
  id: number;
  type: "private" | "group" | "supergroup" | "channel";
  title?: string;
}
export interface TgMessage {
  message_id: number;
  from?: TgUser;
  chat: TgChat;
  text?: string;
  caption?: string;
  photo?: { file_id: string; file_size?: number; width: number; height: number }[];
  document?: { file_id: string; file_name?: string; mime_type?: string; file_size?: number };
  reply_to_message?: TgMessage;
  entities?: { type: string; offset: number; length: number }[];
}
export interface TgUpdate {
  update_id: number;
  message?: TgMessage;
  edited_message?: TgMessage;
  callback_query?: { id: string; from: TgUser; message?: TgMessage; data?: string };
  my_chat_member?: { chat: TgChat; from: TgUser; new_chat_member: { status: string; user: TgUser } };
}

export interface Link {
  tg_chat_id: string;
  chat_id: string;
  kind: "group" | "private";
  title: string | null;
}

interface Bridge {
  me?: { id: number; username: string };
  mode: "webhook" | "polling" | "off";
  stopPolling?: AbortController;
  unsubscribe?: () => void;
  unsubscribeWakes?: () => void;
}

const bridges = new WeakMap<Ctx, Bridge>();
function bridge(ctx: Ctx): Bridge {
  let b = bridges.get(ctx);
  if (!b) bridges.set(ctx, (b = { mode: "off" }));
  return b;
}

// ---------- small state helpers (kv) ----------

async function kvGet(ctx: Ctx, key: string): Promise<string | null> {
  return (await ctx.db.prepare("SELECT value FROM kv WHERE key = ?").bind(key).first<{ value: string }>())?.value ?? null;
}
async function kvSet(ctx: Ctx, key: string, value: string): Promise<void> {
  await ctx.db.prepare("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value").bind(key, value).run();
}
async function kvDel(ctx: Ctx, key: string): Promise<void> {
  await ctx.db.prepare("DELETE FROM kv WHERE key = ?").bind(key).run();
}
export { kvDel, kvGet, kvSet };

export async function ownerId(ctx: Ctx): Promise<string | null> {
  return ctx.env.TELEGRAM_OWNER_ID || (await kvGet(ctx, "tg:owner"));
}

/** A one-time code for /start <code>, valid for an hour. */
export async function newPairCode(ctx: Ctx): Promise<string> {
  const code = randomBytes(5).toString("hex").toUpperCase();
  await kvSet(ctx, "tg:pair", JSON.stringify({ code, exp: Date.now() + 3_600_000 }));
  return code;
}

async function webhookSecret(ctx: Ctx): Promise<string> {
  let s = await kvGet(ctx, "tg:secret");
  if (!s) await kvSet(ctx, "tg:secret", (s = randomBytes(24).toString("base64url")));
  return s;
}

/** Callback data is capped at 64 bytes: buttons carry a short id for a stored action. */
export async function cb(ctx: Ctx, action: Record<string, unknown>): Promise<string> {
  const id = randomBytes(6).toString("base64url");
  await kvSet(ctx, `tg:cb:${id}`, JSON.stringify({ ...action, at: Date.now() }));
  return `c:${id}`;
}

// ---------- links between Telegram chats and Forge chats ----------

export async function linkOf(ctx: Ctx, tgChatId: string | number): Promise<Link | null> {
  return ctx.db.prepare("SELECT * FROM tg_links WHERE tg_chat_id = ?").bind(String(tgChatId)).first<Link>();
}
export async function setLink(ctx: Ctx, tgChatId: string | number, chatId: string, kind: Link["kind"], title?: string): Promise<void> {
  await ctx.db
    .prepare("INSERT INTO tg_links (tg_chat_id, chat_id, kind, title, created_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT(tg_chat_id) DO UPDATE SET chat_id = excluded.chat_id, kind = excluded.kind, title = excluded.title")
    .bind(String(tgChatId), chatId, kind, title ?? null, nowIso())
    .run();
}
async function linksFor(ctx: Ctx, chatId: string): Promise<Link[]> {
  return (await ctx.db.prepare("SELECT * FROM tg_links WHERE chat_id = ?").bind(chatId).all<Link>()).results;
}

export { apiFor };

// ---------- sending ----------

export interface SendOpts {
  buttons?: Button[][];
  replyTo?: number;
  /** What this message stands for, so replies and buttons can find it. */
  map?: { chatId?: string; entryId?: string; runId?: string; botId?: string };
  silent?: boolean;
}

export async function remember(ctx: Ctx, tgChatId: string | number, messageId: number, map: SendOpts["map"]): Promise<void> {
  if (!map) return;
  await ctx.db
    .prepare("INSERT OR REPLACE INTO tg_messages (tg_chat_id, message_id, chat_id, entry_id, run_id, bot_id, at) VALUES (?, ?, ?, ?, ?, ?, ?)")
    .bind(String(tgChatId), messageId, map.chatId ?? null, map.entryId ?? null, map.runId ?? null, map.botId ?? null, nowIso())
    .run();
}

/** Send HTML; if Telegram can't parse it, send it as plain text. Returns the message id. */
export async function send(ctx: Ctx, tgChatId: string | number, html: string, o: SendOpts = {}): Promise<number> {
  const base: Record<string, unknown> = { chat_id: tgChatId, link_preview_options: { is_disabled: true } };
  if (o.buttons?.length) base.reply_markup = keyboard(o.buttons);
  if (o.replyTo) base.reply_parameters = { message_id: o.replyTo, allow_sending_without_reply: true };
  if (o.silent) base.disable_notification = true;
  const text = html.length > TG_LIMIT ? html.slice(0, TG_LIMIT - 1) + "…" : html;
  let m: { message_id: number };
  try {
    m = await tg(ctx.env, "sendMessage", { ...base, text, parse_mode: "HTML" });
  } catch (e) {
    if (!(e instanceof TgError) || e.code !== 400) throw e;
    m = await tg(ctx.env, "sendMessage", { ...base, text: stripHtml(text).slice(0, TG_LIMIT) });
  }
  await remember(ctx, tgChatId, m.message_id, o.map);
  return m.message_id;
}

export async function edit(ctx: Ctx, tgChatId: string | number, messageId: number, html: string, buttons?: Button[][]): Promise<void> {
  const base: Record<string, unknown> = { chat_id: tgChatId, message_id: messageId, link_preview_options: { is_disabled: true } };
  if (buttons) base.reply_markup = keyboard(buttons);
  const text = html.length > TG_LIMIT ? html.slice(0, TG_LIMIT - 1) + "…" : html;
  try {
    await tg(ctx.env, "editMessageText", { ...base, text, parse_mode: "HTML" });
  } catch (e) {
    if (!(e instanceof TgError)) throw e;
    if (/not modified/i.test(e.message)) return;
    if (e.code === 400) await tg(ctx.env, "editMessageText", { ...base, text: stripHtml(text).slice(0, TG_LIMIT) }).catch(() => undefined);
  }
}

/** A bot's Markdown reply under its header, split across messages as needed; buttons go on the last one. */
export async function sendReply(ctx: Ctx, tgChatId: string | number, head: string, md: string, o: SendOpts = {}, firstMessageId?: number): Promise<number[]> {
  const parts = splitMarkdown(md.trim() || "…");
  const ids: number[] = [];
  for (let i = 0; i < parts.length; i++) {
    const html = (i === 0 ? `${head}\n` : "") + mdToHtml(parts[i]);
    const last = i === parts.length - 1;
    const opts: SendOpts = { ...o, buttons: last ? o.buttons : undefined, replyTo: i === 0 ? o.replyTo : undefined };
    if (i === 0 && firstMessageId) {
      await edit(ctx, tgChatId, firstMessageId, html, opts.buttons ?? []);
      await remember(ctx, tgChatId, firstMessageId, o.map);
      ids.push(firstMessageId);
    } else ids.push(await send(ctx, tgChatId, html, opts));
  }
  return ids;
}

// ---------- a chat turn, streamed into Telegram ----------

interface View {
  botName: string;
  head: string;
  text: string;
  steps: string[];
  status?: string;
  msgId?: number;
  botId?: string;
  /** Resolves once the placeholder message exists. */
  ready?: Promise<unknown>;
  lastEdit: number;
  timer?: NodeJS.Timeout;
  rendering?: Promise<void>;
}

const EDIT_EVERY_MS = 1500;

function stepsHtml(steps: string[]): string {
  if (!steps.length) return "";
  const shown = steps.slice(-6);
  return (steps.length > shown.length ? `<i>… ${steps.length - shown.length} earlier steps</i>\n` : "") + shown.map((s) => `<code>${esc(s.slice(0, 160))}</code>`).join("\n") + "\n";
}

function liveHtml(v: View): string {
  const tail = v.text.length > 3000 ? "…" + v.text.slice(-3000) : v.text;
  return `${v.head}\n${stepsHtml(v.steps)}${tail ? mdToHtml(tail) : `<i>${esc(v.status ?? "thinking…")}</i>`}${v.status && tail ? `\n<i>${esc(v.status)}</i>` : ""}`;
}

/**
 * Answer a user message in a linked chat. The turn goes through the shared lane (lanehub.ts), so it waits
 * for any turn already running on this chat (from the web app or another Telegram chat); this function
 * renders only its own turn, streaming each bot's reply into Telegram.
 */
export async function laneMessage(ctx: Ctx, link: Link, user: LaneEntry, replyTo?: number, redoFrom?: { fromSeq: number; appendUser: boolean }): Promise<void> {
  const tgChat = link.tg_chat_id;
  const setup = await laneSetup(ctx, link.chat_id);
  if (!setup) {
    await send(ctx, tgChat, "This chat's team no longer exists on the server. Run /team to set it up again.");
    return;
  }
  const turnId = newTurnId();
  const views = new Map<string, View>();
  let typing: NodeJS.Timeout | undefined;
  const pending: Promise<unknown>[] = [];
  const later = (p: Promise<unknown>) => pending.push(p.catch((e) => console.warn("telegram send failed", e)));

  const render = (v: View, force = false) => {
    if (!v.msgId) return;
    const now = Date.now();
    if (!force && now - v.lastEdit < EDIT_EVERY_MS) {
      v.timer ??= setTimeout(() => {
        v.timer = undefined;
        render(v, true);
      }, EDIT_EVERY_MS - (now - v.lastEdit));
      return;
    }
    v.lastEdit = now;
    const html = liveHtml(v);
    v.rendering = (v.rendering ?? Promise.resolve()).then(() => edit(ctx, tgChat, v.msgId!, html)).catch(() => undefined);
    later(v.rendering);
  };

  /** Post the bot's live message, once. */
  const open = (v: View) => {
    if (v.ready) return;
    v.ready = send(ctx, tgChat, liveHtml(v), { replyTo, map: { chatId: link.chat_id, botId: v.botId } }).then((id) => {
      v.msgId = id;
      if (v.text || v.steps.length) render(v);
    });
    later(v.ready);
  };

  const onEvent = (e: LaneEvent) => {
    switch (e.type) {
      case "turn_started": {
        const v: View = { botName: e.bot.name, head: header(e.bot), text: "", steps: [], lastEdit: Date.now(), botId: e.bot.id };
        views.set(e.entry.id, v);
        // (a bot that has the floor but may say nothing gets its message when it first says or does something)
        if (!e.quiet) open(v);
        break;
      }
      case "text": {
        const v = views.get(e.entryId);
        if (!v) break;
        open(v);
        v.text += e.text;
        v.status = undefined;
        render(v);
        break;
      }
      case "command": {
        const v = views.get(e.entryId);
        if (!v) break;
        open(v);
        v.steps.push(`$ ${e.command.split("\n")[0]}`);
        v.status = "running a command…";
        render(v);
        break;
      }
      case "command_done": {
        const v = views.get(e.entryId);
        if (!v || !v.steps.length) break;
        v.steps[v.steps.length - 1] += e.exitCode == null ? " → not run" : ` → exit ${e.exitCode}`;
        v.status = undefined;
        render(v);
        break;
      }
      case "approval": {
        const v = views.get(e.entryId);
        if (!v) break;
        open(v);
        v.status = "waiting for your approval (buttons below)";
        render(v, true);
        break;
      }
      case "tool": {
        const v = views.get(e.entryId);
        if (!v || e.name === "bash") break;
        open(v);
        v.steps.push(TOOL_LABEL[e.name] ?? e.name);
        render(v);
        break;
      }
      case "turn_finished": {
        const v = views.get(e.entry.id);
        if (!v) break;
        if (v.timer) clearTimeout(v.timer);
        const entry = e.entry;
        if (entry.silent) {
          // the bot had nothing to add: its "thinking" message goes away instead of turning into "(no reply)"
          later(
            (async () => {
              await v.ready?.catch(() => undefined);
              await v.rendering;
              if (v.msgId) await tg(ctx.env, "deleteMessage", { chat_id: tgChat, message_id: v.msgId }).catch(() => undefined);
            })(),
          );
          break;
        }
        later(
          (async () => {
            await v.ready?.catch(() => undefined);
            await v.rendering;
            // a question: one button for each answer (tapping one sends it as your reply); the rating buttons can wait
            const answers: Button[][] = [];
            for (const option of entry.ask?.options ?? []) answers.push([{ text: option.slice(0, 60), data: await cb(ctx, { a: "answer", text: option }) }]);
            const rate = [[{ text: "👍", data: await cb(ctx, { a: "rate", chat: link.chat_id, entry: entry.id, bot: e.bot.id, r: 1 }) }, { text: "👎", data: await cb(ctx, { a: "rate", chat: link.chat_id, entry: entry.id, bot: e.bot.id, r: -1 }) }]];
            const md = (v.steps.length ? v.steps.map((s) => `\`${s.slice(0, 160).replace(/`/g, "'")}\``).join("\n") + "\n\n" : "") + (entry.text || "(no reply)");
            await sendReply(ctx, tgChat, v.head, md, { buttons: answers.length ? answers : entry.turn ? rate : undefined, map: { chatId: link.chat_id, entryId: entry.id, botId: e.bot.id } }, v.msgId);
          })(),
        );
        break;
      }
      case "added": {
        const en = e.entry;
        const names = new Map(setup.bots.map((x) => [x.id, x]));
        if (en.kind === "handoff") {
          const from = names.get(en.botId ?? "");
          const to = names.get(en.toBotId ?? "");
          later(send(ctx, tgChat, `↪️ ${esc(from?.emoji ?? "")} <b>${esc(from?.name ?? "Bot")}</b> → ${esc(to?.emoji ?? "")} <b>${esc(to?.name ?? "Bot")}</b>: <i>${esc(en.text.slice(0, 700))}</i>`, { silent: true, map: { chatId: link.chat_id, entryId: en.id } }));
        } else if (en.kind === "note") {
          later(send(ctx, tgChat, `${esc(en.text)}\n<i>Reply to this message to steer it; /runs to watch.</i>`, { silent: true, map: { chatId: link.chat_id, runId: en.runId, entryId: en.id } }));
        }
        break;
      }
    }
  };

  const sub = subscribe(ctx, link.chat_id, undefined, (env, raw) => {
    const ev = env.ev;
    if (!("turnId" in ev) || ev.turnId !== turnId) return;
    if (ev.type === "started") {
      void tg(ctx.env, "sendChatAction", { chat_id: tgChat, action: "typing" }).catch(() => undefined);
      typing = setInterval(() => void tg(ctx.env, "sendChatAction", { chat_id: tgChat, action: "typing" }).catch(() => undefined), 4500);
    } else if (ev.type === "lane" && raw) onEvent(raw);
    else if (ev.type === "done") {
      if (typing) clearInterval(typing);
      if (ev.error) later(send(ctx, tgChat, `⚠️ ${esc(ev.error)}`));
    }
  });
  try {
    const origin = { surface: "telegram" as const, tgChatId: tgChat, replyTo };
    if (redoFrom) {
      const r = redo(ctx, link.chat_id, { ...redoFrom, user, origin }, turnId);
      if (!r) await send(ctx, tgChat, "Wait for the current reply to finish (or /stop it) first.");
      else await r.done;
    } else await submit(ctx, link.chat_id, user, origin, turnId).done;
  } catch (e) {
    console.warn("telegram lane failed", e);
  } finally {
    sub.off();
    if (typing) clearInterval(typing);
    for (let i = 0; i < pending.length; i++) await pending[i]; // pending can grow while we wait
  }
}

const TOOL_LABEL: Record<string, string> = {
  save_page: "📄 saved a page",
  remember: "🧠 remembered",
  load_skill: "📘 loaded a skill",
  propose_skill: "📘 proposed a skill",
  read_file: "📂 read a file",
  write_file: "✏️ wrote a file",
  edit_file: "✏️ edited a file",
  start_background_task: "☁️ started a background run",
  handoff: "↪️ handed off",
  web_search: "🔎 searched the web",
  read_page: "📰 read a web page",
  crawl_site: "🕸 read pages of a site",
  find_tools: "🔌 looked for a connected tool",
  call_tool: "🔌 used a connected tool",
  memory: "🗂 used the team's memory",
  background_tasks: "☁️ checked on background work",
  todo: "📋 updated the list of open work",
  ask_user: "❓ asked you a question",
};

/** Stop the chat turn in progress for a Forge chat, if any (whichever surface started it). */
export function abortLane(ctx: Ctx, chatId: string): boolean {
  return abortTurn(ctx, chatId);
}

// ---------- background results, approvals and notices ----------

async function botByName(ctx: Ctx, chatId: string, name?: string): Promise<{ id?: string; emoji: string; name: string }> {
  const chat = (await getChat(ctx.db, chatId))?.chat;
  for (const id of chat?.botIds ?? []) {
    const b = (await getBot(ctx.db, id))?.bot;
    if (b && name && b.name.toLowerCase() === name.toLowerCase()) return { id: b.id, emoji: b.emoji || "🤖", name: b.name };
  }
  return { emoji: "🤖", name: name ?? "Bot" };
}

const STATUS_LINE: Record<string, string> = {
  done: "✅ Background run finished.",
  failed: "❌ Background run failed.",
  budget: "💸 Background run hit its budget.",
  limit: "🔁 Loop reached its cap.",
  stopped: "⏹ Background run stopped.",
};

/** One feed item, posted to every Telegram chat linked to its Forge chat (global notices go to the owner). */
export async function fanOut(ctx: Ctx, chatId: string | null, kind: string, data: Record<string, any>): Promise<void> {
  if (!ctx.env.TELEGRAM_BOT_TOKEN) return;
  const owner = await ownerId(ctx);
  const targets = chatId ? (await linksFor(ctx, chatId)).map((l) => l.tg_chat_id) : owner ? [owner] : [];
  if (!targets.length) return;
  for (const t of targets) {
    try {
      await postFeedItem(ctx, t, chatId, kind, data);
    } catch (e) {
      console.warn("telegram fan-out failed", kind, e);
    }
  }
}

async function postFeedItem(ctx: Ctx, t: string, chatId: string | null, kind: string, d: Record<string, any>): Promise<void> {
  const runId: string | undefined = d.runId;
  switch (kind) {
    case "message": {
      if (!chatId || !d.text) return;
      const bot = await botByName(ctx, chatId, d.bot);
      await sendReply(ctx, t, `${d.quiet ? "🏋️" : "☁️"} ${header(bot)}`, d.text, { map: { chatId, runId, botId: bot.id }, silent: !!d.quiet });
      return;
    }
    case "handoff": {
      if (!chatId) return;
      await send(ctx, t, `☁️ ↪️ <b>${esc(d.bot ?? "Bot")}</b> → <b>${esc(d.to ?? "Bot")}</b>: <i>${esc(String(d.text ?? "").slice(0, 500))}</i>`, { silent: true, map: { chatId, runId } });
      return;
    }
    case "status": {
      if (!chatId || d.quiet) return;
      const line = STATUS_LINE[d.status];
      if (!line) return;
      const buttons = runId && (d.status === "done" || d.status === "budget" || d.status === "failed" || d.status === "limit")
        ? [[{ text: "👍 Good result", data: await cb(ctx, { a: "outcome", run: runId, r: "good" }) }, { text: "👎 Bad result", data: await cb(ctx, { a: "outcome", run: runId, r: "bad" }) }]]
        : undefined;
      await send(ctx, t, `${line}${runId ? ` <i>(${esc(runId)})</i>` : ""}`, { buttons, silent: true, map: { chatId, runId } });
      return;
    }
    case "approval": {
      if (!chatId || !runId || !d.toolUseId) return;
      await send(ctx, t, `✋ <b>Approve this action?</b>\n<code>${esc(String(d.text ?? "").slice(0, 1500))}</code>`, {
        buttons: [[{ text: "✅ Allow", data: await cb(ctx, { a: "confirm", run: runId, tu: d.toolUseId, allow: true }) }, { text: "⛔ Deny", data: await cb(ctx, { a: "confirm", run: runId, tu: d.toolUseId, allow: false }) }]],
        map: { chatId, runId },
      });
      return;
    }
    case "box_approval": {
      if (!chatId || d.status !== "pending") return;
      const msgId = await send(ctx, t, `✋ <b>${esc(d.bot ?? "A bot")}</b> wants to ${d.tool === "bash" ? "run" : "change"}:\n<pre>${esc(String(d.command ?? "").slice(0, 1500))}</pre>\n<i>${esc(d.reason ?? "risky")}</i>`, {
        buttons: [[{ text: "✅ Allow", data: await cb(ctx, { a: "approve", id: d.id, allow: true }) }, { text: "⛔ Deny", data: await cb(ctx, { a: "approve", id: d.id, allow: false }) }]],
        map: { chatId, runId },
      });
      await kvSet(ctx, `tg:apr:${d.id}:${t}`, String(msgId));
      return;
    }
    case "notice": {
      const text = d.title ? `🔔 <b>${esc(d.title)}</b>${d.body ? `\n${esc(d.body)}` : ""}` : esc(d.text ?? "");
      if (!text) return;
      await send(ctx, t, text, { map: chatId ? { chatId, runId } : undefined });
      return;
    }
    case "loop": {
      if (!chatId || !d.loop) return;
      const l = d.loop as { phase: string; n: number; maxLoops: number; achieved?: boolean; checklist?: { item: string; done: boolean }[] };
      if (l.phase === "start") return;
      const checks = (l.checklist ?? []).map((c) => `${c.done ? "☑" : "☐"} ${esc(c.item)}`).join("\n");
      const what = l.phase === "plan" ? "🔁 <b>Loop plan</b>" : l.achieved ? `🎯 <b>Goal achieved</b> after loop ${l.n}` : `🔁 <b>Loop ${l.n}/${l.maxLoops}</b> reviewed`;
      await send(ctx, t, `${what}${d.text ? `\n${mdToHtml(String(d.text).slice(0, 1500))}` : ""}${checks ? `\n${checks}` : ""}`, { silent: true, map: { chatId, runId } });
      return;
    }
    case "problem": {
      await send(ctx, t, `⚠️ <b>${esc(d.bot ?? "A bot")}</b> ran into a problem: ${esc(String(d.what ?? ""))}\n<i>/problems shows the details.</i>`, { silent: true, map: chatId ? { chatId, runId } : undefined });
      return;
    }
    case "learning": {
      if (d.status !== "pending") return;
      const who = d.source === "coach" || d.source === "dream" || d.source === "edit" || d.source === "outcome" ? "🧑‍🏫 Coach" : d.source === "practice" ? "🏋️ A practice session" : "A bot";
      // a skill with code in it: say so, since approving it lets that code run on every team's machine
      const files: string[] = Array.isArray(d.files) ? d.files : [];
      const code = files.length ? `\nComes with: <code>${esc(files.slice(0, 12).join(", "))}</code>. Read the files in the web app (More → Learning) before approving.` : "";
      await send(ctx, t, `🧠 ${who} proposes ${d.kind === "skill" ? "a skill" : "a memory"}: <code>${esc(`${d.store ?? ""}${d.path ?? ""}`)}</code>${d.reason ? `\n<i>${esc(d.reason)}</i>` : ""}${code}`, {
        buttons: [[{ text: "✅ Approve", data: await cb(ctx, { a: "learn", id: d.id, op: "approve" }) }, { text: "✖️ Reject", data: await cb(ctx, { a: "learn", id: d.id, op: "reject" }) }]],
        silent: true,
      });
      return;
    }
  }
}

// ---------- incoming updates ----------

function commandOf(text: string, username?: string): { name: string; args: string } | null {
  const m = /^\/([a-zA-Z0-9_]+)(?:@([\w]+))?(?:\s+([\s\S]*))?$/.exec(text.trim());
  if (!m) return null;
  if (m[2] && username && m[2].toLowerCase() !== username.toLowerCase()) return null; // meant for another bot
  return { name: m[1].toLowerCase(), args: (m[3] ?? "").trim() };
}

/** "@forge_bot hello" -> "hello" */
function withoutBotMention(text: string, username?: string): string {
  return username ? text.replace(new RegExp(`@${username}\\b`, "ig"), "").trim() : text;
}

async function attachmentsOf(ctx: Ctx, m: TgMessage): Promise<unknown[]> {
  const out: unknown[] = [];
  if (m.photo?.length) {
    const best = [...m.photo].sort((a, b) => (b.file_size ?? b.width * b.height) - (a.file_size ?? a.width * a.height))[0];
    const { bytes } = await tgDownload(ctx.env, best.file_id);
    out.push({ type: "image", source: { type: "base64", media_type: "image/jpeg", data: Buffer.from(bytes).toString("base64") } });
  }
  if (m.document) {
    const d = m.document;
    const { bytes } = await tgDownload(ctx.env, d.file_id);
    const mime = d.mime_type ?? "";
    if (mime === "application/pdf") out.push({ type: "document", source: { type: "base64", media_type: "application/pdf", data: Buffer.from(bytes).toString("base64") }, title: d.file_name });
    else if (mime.startsWith("image/") && /png|jpeg|gif|webp/.test(mime)) out.push({ type: "image", source: { type: "base64", media_type: mime, data: Buffer.from(bytes).toString("base64") } });
    else if (bytes.length <= 400_000) out.push({ type: "text", text: `<file name="${d.file_name ?? "file"}">\n${Buffer.from(bytes).toString("utf8")}\n</file>` });
    else throw new TgError(413, "that file is too big to read; send a PDF, an image, or a text file under 400 KB");
  }
  return out;
}

export interface Incoming {
  ctx: Ctx;
  msg: TgMessage;
  tgChat: string;
  isGroup: boolean;
  link: Link | null;
  reply: (html: string, o?: SendOpts) => Promise<number>;
  api: LaneApi;
  me?: { id: number; username: string };
}

/** Handle one Telegram update. Exported for tests (the webhook and polling both end here). */
export async function handleUpdate(ctx: Ctx, u: TgUpdate): Promise<void> {
  const b = bridge(ctx);
  const owner = await ownerId(ctx);

  if (u.callback_query) {
    const q = u.callback_query;
    if (!owner || String(q.from.id) !== owner) {
      await tg(ctx.env, "answerCallbackQuery", { callback_query_id: q.id, text: "Only the owner can use these buttons." }).catch(() => undefined);
      return;
    }
    await onButton(ctx, q).catch(async (e) => {
      await tg(ctx.env, "answerCallbackQuery", { callback_query_id: q.id, text: String((e as Error).message).slice(0, 190), show_alert: true }).catch(() => undefined);
    });
    return;
  }

  if (u.my_chat_member) {
    const m = u.my_chat_member;
    const added = ["member", "administrator"].includes(m.new_chat_member.status) && m.new_chat_member.user.id === b.me?.id;
    if (added && m.chat.type !== "private" && owner && String(m.from.id) === owner)
      await send(ctx, m.chat.id, "👋 Forge is here. Run /team to make this group a Forge team: your bots will answer here, each under its own name.\n\nTip: make me an admin (or turn off privacy mode in BotFather) so I see every message, not only commands and replies.");
    return;
  }

  const msg = u.message;
  if (!msg?.from || msg.chat.type === "channel") return;
  const from = String(msg.from.id);
  const text = msg.text ?? msg.caption ?? "";
  const cmd = commandOf(text, b.me?.username);
  const tgChat = String(msg.chat.id);

  if (!owner || from !== owner) {
    // pairing: /start <code> in a private chat, while nobody owns this Forge yet
    if (!owner && msg.chat.type === "private" && cmd?.name === "start" && cmd.args) {
      const pair = JSON.parse((await kvGet(ctx, "tg:pair")) ?? "null") as { code: string; exp: number } | null;
      if (pair && pair.exp > Date.now() && safeEqual(pair.code, cmd.args.trim().toUpperCase())) {
        await kvSet(ctx, "tg:owner", from);
        await kvDel(ctx, "tg:pair");
        await audit(ctx.db, { actor: "telegram", action: "telegram.paired", target: from });
        await send(ctx, tgChat, PAIRED);
        return;
      }
      await audit(ctx.db, { actor: "telegram", action: "telegram.pair_failed", target: from });
      await send(ctx, tgChat, "That code didn't work. Get a fresh one from your server (it lasts an hour).");
      return;
    }
    if (msg.chat.type === "private") {
      const seen = `tg:stranger:${from}`;
      if (!(await kvGet(ctx, seen))) {
        await kvSet(ctx, seen, nowIso());
        await audit(ctx.db, { actor: "telegram", action: "telegram.ignored", target: from, detail: { username: msg.from.username } });
        await send(ctx, tgChat, "This is a private Forge. It only answers its owner.").catch(() => undefined);
      }
    }
    return;
  }

  const link = await linkOf(ctx, tgChat);
  const isGroup = msg.chat.type !== "private";
  const io: Incoming = { ctx, msg, tgChat, isGroup, link, reply: (html, o) => send(ctx, tgChat, html, o), api: apiFor(ctx), me: b.me };

  try {
    if (cmd) {
      await runCommand(io, cmd.name, cmd.args);
      return;
    }
    if (await wizardStep(io, text)) return;

    // a reply to a background run's message steers that run
    const replied = msg.reply_to_message ? await ctx.db.prepare("SELECT * FROM tg_messages WHERE tg_chat_id = ? AND message_id = ?").bind(tgChat, msg.reply_to_message.message_id).first<{ run_id: string | null }>() : null;
    if (replied?.run_id && text.trim()) {
      const r = await io.api("POST", `/runs/${replied.run_id}/reply`, { text, mode: "steer" });
      const data = (await r.json().catch(() => ({}))) as { mode?: string; error?: string };
      await io.reply(r.ok ? `☁️ Sent to the run${data.mode === "steer" ? " (it reads it now)" : data.mode === "queue" ? " (it continues with it)" : ""}.` : `⚠️ ${esc(data.error ?? "couldn't reach the run")}`, { replyTo: msg.message_id });
      return;
    }

    let chatLink = link;
    if (!chatLink) {
      if (isGroup) {
        await io.reply("This group isn't a Forge team yet. Run /team to set it up.");
        return;
      }
      chatLink = await defaultPrivateLink(io);
      if (!chatLink) return;
    }
    const clean = isGroup ? withoutBotMention(text, b.me?.username) : text;
    const attachments = await attachmentsOf(ctx, msg);
    if (!clean.trim() && !attachments.length) return;
    const user: LaneEntry = { id: `tg-${tgChat}-${msg.message_id}`, kind: "user", text: clean, attachments: attachments.length ? attachments : undefined, at: nowIso() };
    await laneMessage(ctx, chatLink, user, isGroup ? msg.message_id : undefined);
  } catch (e) {
    await io.reply(`⚠️ ${esc((e as Error).message ?? String(e))}`).catch(() => undefined);
  }
}

const PAIRED = `✅ <b>Paired.</b> This Forge now answers you here.

Start with:
• /newbot: create a bot (name, role, personality)
• Then just write to it here, or add me to a group and run /team for a team chat.
• /help lists everything.`;

/** The private chat talks to one bot. With a single bot, it's that one; with several, ask. */
async function defaultPrivateLink(io: Incoming): Promise<Link | null> {
  const bots = (await io.ctx.db.prepare("SELECT id, json FROM bots ORDER BY updated_at DESC").all<{ id: string; json: string }>()).results.map((r) => JSON.parse(r.json) as { id: string; name: string; emoji?: string });
  if (!bots.length) {
    await io.reply("You don't have any bots yet. Create one with /newbot.");
    return null;
  }
  if (bots.length === 1) {
    return useBot(io, bots[0].id, true);
  }
  const rows: Button[][] = [];
  for (const bot of bots.slice(0, 12)) rows.push([{ text: `${bot.emoji ?? "🤖"} ${bot.name}`, data: await cb(io.ctx, { a: "use", bot: bot.id }) }]);
  await io.reply("Who do you want to talk to here? (Change any time with /use.)", { buttons: rows });
  return null;
}

async function onButton(ctx: Ctx, q: NonNullable<TgUpdate["callback_query"]>): Promise<void> {
  const ack = (text?: string) => tg(ctx.env, "answerCallbackQuery", { callback_query_id: q.id, ...(text ? { text } : {}) }).catch(() => undefined);
  const data = q.data ?? "";
  if (!data.startsWith("c:")) return void (await ack());
  const raw = await kvGet(ctx, `tg:cb:${data.slice(2)}`);
  if (!raw) return void (await ack("This button has expired."));
  const a = JSON.parse(raw) as Record<string, any>;
  const api = apiFor(ctx);
  const tgChat = q.message ? String(q.message.chat.id) : undefined;
  const msgId = q.message?.message_id;
  const call = async (method: string, path: string, body?: unknown) => {
    const r = await api(method, path, body);
    const d = (await r.json().catch(() => ({}))) as Record<string, any>;
    if (!r.ok) throw new Error(d.error ?? `HTTP ${r.status}`);
    return d;
  };
  const clearButtons = async () => {
    if (tgChat && msgId) await tg(ctx.env, "editMessageReplyMarkup", { chat_id: tgChat, message_id: msgId, reply_markup: { inline_keyboard: [] } }).catch(() => undefined);
  };

  switch (a.a) {
    case "approve": {
      await call("POST", `/approvals/${a.id}`, { allow: !!a.allow });
      await ack(a.allow ? "Allowed" : "Denied");
      if (tgChat && msgId && q.message?.text) await edit(ctx, tgChat, msgId, `${esc(q.message.text)}\n\n${a.allow ? "✅ Allowed" : "⛔ Denied"}`, []);
      return;
    }
    case "confirm": {
      await call("POST", `/runs/${a.run}/confirm`, { toolUseId: a.tu, allow: !!a.allow });
      await ack(a.allow ? "Allowed" : "Denied");
      if (tgChat && msgId && q.message?.text) await edit(ctx, tgChat, msgId, `${esc(q.message.text)}\n\n${a.allow ? "✅ Allowed" : "⛔ Denied"}`, []);
      return;
    }
    case "answer": {
      // an answer tapped under a bot's question is the user's next message in that chat
      const link = tgChat ? await linkOf(ctx, tgChat) : null;
      if (!link) return void (await ack("This chat isn't linked to a team any more."));
      await ack();
      await clearButtons();
      const text = String(a.text ?? "").slice(0, 300);
      if (tgChat) await send(ctx, tgChat, `<i>You: ${esc(text)}</i>`, { silent: true }).catch(() => undefined);
      await laneMessage(ctx, link, { id: `tg-${tgChat}-answer-${q.id}`, kind: "user", text, at: nowIso() });
      return;
    }
    case "rate": {
      await call("POST", "/feedback", { messageId: a.entry, chatId: a.chat, botId: a.bot, rating: a.r });
      await ack(a.r > 0 ? "Thanks!" : "Noted. Reply to the message with /teach and a better answer to teach it.");
      await clearButtons();
      return;
    }
    case "outcome": {
      await call("POST", `/runs/${a.run}/outcome`, { result: a.r });
      await ack(a.r === "good" ? "Marked as a good result" : "Marked as bad: the Coach will look at what went wrong");
      await clearButtons();
      return;
    }
    case "learn": {
      const row = await call("POST", `/learning/${a.id}/${a.op}`);
      await ack(row.status === "applied" ? "Approved" : row.status === "rejected" ? "Rejected" : String(row.status));
      if (tgChat && msgId && q.message?.text) await edit(ctx, tgChat, msgId, `${esc(q.message.text)}\n\n${row.status === "applied" ? "✅ Approved" : "✖️ Rejected"}`, []);
      return;
    }
    case "problem": {
      await call("POST", `/problems/${a.id}`, { status: "dismissed" });
      await ack("Marked done");
      if (tgChat && msgId && q.message?.text) await edit(ctx, tgChat, msgId, `${esc(q.message.text)}\n\n✔️ Done`, []);
      return;
    }
    default: {
      const { onCommandButton } = await import("./tgcommands.ts");
      const handled = await onCommandButton(ctx, a, { tgChat, msgId, ack, call });
      if (!handled) await ack();
    }
  }
}

// ---------- setup: token, webhook or polling, pairing ----------

export const COMMANDS: [string, string][] = [
  ["help", "What I can do"],
  ["newbot", "Create a bot"],
  ["bots", "Your bots"],
  ["team", "Make this group a team"],
  ["use", "Pick who you talk to (private chat)"],
  ["run", "Start a background run"],
  ["loop", "Loop mode: work until a goal is met"],
  ["runs", "Recent runs"],
  ["tasks", "The team's task board"],
  ["stop", "Stop work in this chat"],
  ["retry", "Answer your last message again"],
  ["edit", "Replace your last message and ask again"],
  ["status", "Server, runs and spend"],
  ["goals", "Standing goals"],
  ["heartbeat", "Check-ins on a schedule"],
  ["schedules", "Scheduled work"],
  ["triggers", "Webhook triggers"],
  ["learning", "What the team learned"],
  ["skills", "Skills your bots have"],
  ["install", "Install skills from a GitHub repository"],
  ["practice", "Practice session: learn from recent work"],
  ["problems", "Problems bots ran into"],
  ["pages", "This chat's Library"],
  ["sh", "Run a command on the team machine"],
  ["spend", "Spend and caps"],
  ["stopall", "Kill switch"],
];

/** Post what a woken bot said (and what it started or handed on) to the Telegram chats linked to this team. */
async function postWake(ctx: Ctx, chatId: string, added: { id: string; kind: string; botId?: string; toBotId?: string; text: string; runId?: string; canRate?: boolean }[]): Promise<void> {
  if (!ctx.env.TELEGRAM_BOT_TOKEN) return;
  const setup = await laneSetup(ctx, chatId);
  if (!setup) return;
  const byId = new Map(setup.bots.map((b) => [b.id, b]));
  for (const link of await linksFor(ctx, chatId)) {
    for (const e of added) {
      try {
        const bot = e.botId ? byId.get(e.botId) : undefined;
        if (e.kind === "bot" && bot && e.text.trim()) {
          const rate = [[{ text: "👍", data: await cb(ctx, { a: "rate", chat: chatId, entry: e.id, bot: bot.id, r: 1 }) }, { text: "👎", data: await cb(ctx, { a: "rate", chat: chatId, entry: e.id, bot: bot.id, r: -1 }) }]];
          await sendReply(ctx, link.tg_chat_id, header(bot), e.text, { buttons: e.canRate ? rate : undefined, map: { chatId, entryId: e.id, botId: bot.id } });
        } else if (e.kind === "handoff") {
          await send(ctx, link.tg_chat_id, `↪️ <b>${esc(bot?.name ?? "Bot")}</b> → <b>${esc((e.toBotId && byId.get(e.toBotId)?.name) || "Bot")}</b>: <i>${esc(e.text.slice(0, 500))}</i>`, { silent: true });
        } else if (e.kind === "note" && e.text.trim()) {
          await send(ctx, link.tg_chat_id, `<i>${esc(e.text.slice(0, 500))}</i>`, { silent: true, map: e.runId ? { chatId, runId: e.runId } : undefined });
        }
      } catch (err) {
        console.warn("telegram wake post failed", err);
      }
    }
  }
}

/** After a restart: a message that came from Telegram and was never answered is answered there (lanehub.resumeInterrupted). */
export async function resumeInTelegram(ctx: Ctx, chatId: string, user: LaneEntry, fromSeq: number): Promise<boolean> {
  if (!ctx.env.TELEGRAM_BOT_TOKEN || !user.id.startsWith("tg-")) return false;
  const link = (await linksFor(ctx, chatId)).find((l) => user.id.startsWith(`tg-${l.tg_chat_id}-`));
  if (!link) return false;
  ctx.defer(laneMessage(ctx, link, user, undefined, { fromSeq, appendUser: false }));
  return true;
}

/** Start answering in Telegram (main.ts). Webhook when the server knows its public URL, long polling otherwise. */
export async function startTelegram(ctx: Ctx, opts: { poll?: boolean } = {}): Promise<() => void> {
  const b = bridge(ctx);
  stopTelegram(ctx);
  if (!ctx.env.TELEGRAM_BOT_TOKEN) return () => undefined;
  b.unsubscribe = onFeed(ctx.db, (chatId, kind, data) => ctx.defer(fanOut(ctx, chatId, kind, data as Record<string, any>)));
  // a turn a bot got because its background run ended: nobody here started it, so it is posted when it is done
  b.unsubscribeWakes = subscribe(ctx, "*", undefined, (env) => {
    const ev = env.ev;
    if (ev.type === "done" && ev.wake && env.chatId && ev.added.length) ctx.defer(postWake(ctx, env.chatId, ev.added));
  }).off;
  try {
    b.me = await tg(ctx.env, "getMe");
    await tg(ctx.env, "setMyCommands", { commands: COMMANDS.map(([command, description]) => ({ command, description })) }).catch(() => undefined);
    if (ctx.env.PUBLIC_URL && opts.poll !== true) {
      const secret = await webhookSecret(ctx);
      await tg(ctx.env, "setWebhook", { url: `${ctx.env.PUBLIC_URL.replace(/\/+$/, "")}/hooks/telegram/${secret}`, secret_token: secret, allowed_updates: ["message", "callback_query", "my_chat_member"], drop_pending_updates: false });
      b.mode = "webhook";
    } else {
      await tg(ctx.env, "deleteWebhook", {});
      b.mode = "polling";
      if (opts.poll !== false) void poll(ctx);
    }
    if (!(await ownerId(ctx))) console.log(`Telegram: @${b.me?.username} is ready. Pair it: send /start ${await newPairCode(ctx)} to it (code valid for an hour).`);
    else console.log(`Telegram: @${b.me?.username} (${b.mode})`);
  } catch (e) {
    console.warn("Telegram didn't start:", (e as Error).message);
    b.mode = "off";
  }
  return () => stopTelegram(ctx);
}

export function stopTelegram(ctx: Ctx): void {
  const b = bridge(ctx);
  b.stopPolling?.abort();
  b.stopPolling = undefined;
  b.unsubscribe?.();
  b.unsubscribe = undefined;
  b.unsubscribeWakes?.();
  b.unsubscribeWakes = undefined;
  b.mode = "off";
}

async function poll(ctx: Ctx): Promise<void> {
  const b = bridge(ctx);
  const stop = new AbortController();
  b.stopPolling = stop;
  let offset = Number((await kvGet(ctx, "tg:offset")) ?? 0);
  while (!stop.signal.aborted) {
    try {
      const updates = await tg<TgUpdate[]>(ctx.env, "getUpdates", { offset, timeout: 50, allowed_updates: ["message", "callback_query", "my_chat_member"] });
      for (const u of updates) {
        offset = u.update_id + 1;
        await kvSet(ctx, "tg:offset", String(offset));
        ctx.defer(handleUpdate(ctx, u).catch((e) => console.warn("telegram update failed", e)));
      }
    } catch (e) {
      if (stop.signal.aborted) break;
      if (e instanceof TgError && e.code === 409) {
        console.warn("Telegram: another process is polling this bot token; stopping");
        break;
      }
      await new Promise((r) => setTimeout(r, 5000));
    }
  }
}

/** POST /hooks/telegram/:secret (public). Checks the path secret and Telegram's secret header, answers at once. */
export async function webhook(ctx: Ctx, secret: string, req: Request): Promise<Response> {
  const expected = await kvGet(ctx, "tg:secret");
  if (!ctx.env.TELEGRAM_BOT_TOKEN || !expected || !safeEqual(secret, expected) || !safeEqual(req.headers.get("x-telegram-bot-api-secret-token") ?? "", expected)) return json({ error: "not found" }, 404);
  const u = (await req.json().catch(() => null)) as TgUpdate | null;
  if (u) ctx.defer(handleUpdate(ctx, u).catch((e) => console.warn("telegram update failed", e)));
  return json({ ok: true });
}

export async function telegramStatus(ctx: Ctx) {
  const b = bridge(ctx);
  const owner = await ownerId(ctx);
  return { configured: !!ctx.env.TELEGRAM_BOT_TOKEN, bot: b.me?.username ?? null, mode: b.mode, paired: !!owner, links: (await ctx.db.prepare("SELECT COUNT(*) AS n FROM tg_links").first<{ n: number }>())?.n ?? 0 };
}

/** PUT /settings/telegram: check a BotFather token, keep it in forge.env, start, and hand back a pairing code. */
export async function configureTelegram(ctx: Ctx, token: string, opts: { poll?: boolean } = {}) {
  token = token.trim();
  if (!/^\d{5,}:[\w-]{30,}$/.test(token)) bad("that doesn't look like a BotFather token (123456789:AA...)");
  let me: { username: string };
  try {
    me = await tg(ctx.env, "getMe", {}, token);
  } catch {
    bad("Telegram refused that token. Copy it again from @BotFather.");
  }
  saveEnvValue(ctx.env.ENV_FILE ?? `${ctx.env.DATA_DIR}/forge.env`, "TELEGRAM_BOT_TOKEN", token);
  ctx.env.TELEGRAM_BOT_TOKEN = token;
  await audit(ctx.db, { actor: "app", action: "telegram.configure", target: me.username });
  await startTelegram(ctx, opts);
  const owner = await ownerId(ctx);
  return { ...(await telegramStatus(ctx)), pairCode: owner ? null : await newPairCode(ctx), link: `https://t.me/${me.username}` };
}

export async function disableTelegram(ctx: Ctx) {
  if (ctx.env.TELEGRAM_BOT_TOKEN) await tg(ctx.env, "deleteWebhook", {}).catch(() => undefined);
  stopTelegram(ctx);
  saveEnvValue(ctx.env.ENV_FILE ?? `${ctx.env.DATA_DIR}/forge.env`, "TELEGRAM_BOT_TOKEN", "");
  ctx.env.TELEGRAM_BOT_TOKEN = undefined;
  await audit(ctx.db, { actor: "app", action: "telegram.disable" });
  return telegramStatus(ctx);
}

/** Forget the owner (they pair again with a new code). */
export async function unpairTelegram(ctx: Ctx) {
  await kvDel(ctx, "tg:owner");
  await audit(ctx.db, { actor: "app", action: "telegram.unpair" });
  return { ...(await telegramStatus(ctx)), pairCode: await newPairCode(ctx) };
}

export function setMe(ctx: Ctx, me: { id: number; username: string }): void {
  bridge(ctx).me = me;
}
