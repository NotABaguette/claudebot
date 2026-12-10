import { audit } from "./audit.ts";
import { deleteFile, ensureStore, listFiles, readFile, writeFile } from "./brain.ts";
import type { Ctx } from "./context.ts";
import { getBot, getChat } from "./db.ts";
import { bad, notFound, nowIso } from "./http.ts";

/**
 * A chat's open work: what the user asked for that has not reached them yet.
 *
 * A bot that hands work to a background run ends its reply, and nothing in a conversation keeps a promise for it.
 * So the promise is kept here, in the server: an item is opened when work starts and closed only when its result
 * has been delivered. Every background task a bot starts gets an item without the bot having to remember, the
 * open items are shown to the bots at the start of every turn, and the user can see, close and drop them.
 *
 * Finished items also leave a line in the team's dated work log (log/ in its memory), which the bots can search
 * long after the conversation that did the work has been cleared.
 */

export type TodoStatus = "open" | "waiting" | "done" | "dropped";

export interface Todo {
  chatId: string;
  n: number;
  title: string;
  status: TodoStatus;
  owner: string | null;
  runId: string | null;
  note: string | null;
  createdBy: "bot" | "user" | "auto";
  createdAt: string;
  updatedAt: string;
  closedAt: string | null;
  /** Where the run working on it stands, while it is still going. */
  runStatus?: string;
}

interface Row {
  chat_id: string;
  n: number;
  title: string;
  status: TodoStatus;
  owner: string | null;
  run_id: string | null;
  note: string | null;
  created_by: Todo["createdBy"];
  created_at: string;
  updated_at: string;
  closed_at: string | null;
}

/** How many items a chat can have open: a list longer than this is no longer a list anyone reads. */
export const MAX_OPEN_TODOS = 12;

const view = (r: Row): Todo => ({ chatId: r.chat_id, n: r.n, title: r.title, status: r.status, owner: r.owner, runId: r.run_id, note: r.note, createdBy: r.created_by, createdAt: r.created_at, updatedAt: r.updated_at, closedAt: r.closed_at });
const oneLine = (s: unknown, max: number) => String(s ?? "").replace(/\s+/g, " ").trim().slice(0, max);
const isOpen = (s: TodoStatus) => s === "open" || s === "waiting";

function changed(ctx: Ctx, chatId: string) {
  ctx.bus.emit("todo", chatId);
}

export async function getTodo(ctx: Ctx, chatId: string, n: number): Promise<Todo> {
  const r = await ctx.db.prepare("SELECT * FROM todos WHERE chat_id = ? AND n = ?").bind(chatId, n).first<Row>();
  if (!r) notFound(`there is no item #${n} in this chat`);
  return view(r);
}

/** Open items first (oldest first: the longest-waiting promise leads), then what was closed most recently. */
export async function listTodos(ctx: Ctx, chatId: string, o: { closed?: number } = {}): Promise<Todo[]> {
  const open = (await ctx.db.prepare("SELECT * FROM todos WHERE chat_id = ? AND status IN ('open', 'waiting') ORDER BY n").bind(chatId).all<Row>()).results;
  const closed = o.closed ? (await ctx.db.prepare("SELECT * FROM todos WHERE chat_id = ? AND status IN ('done', 'dropped') ORDER BY closed_at DESC LIMIT ?").bind(chatId, o.closed).all<Row>()).results : [];
  const out = [...open, ...closed].map(view);
  for (const t of out) {
    if (!t.runId || (t.status !== "open" && t.status !== "waiting")) continue;
    const run = await ctx.db.prepare("SELECT status FROM runs WHERE id = ?").bind(t.runId).first<{ status: string }>();
    if (run && ["queued", "running", "waiting"].includes(run.status)) t.runStatus = run.status;
  }
  return out;
}

export async function addTodo(ctx: Ctx, chatId: string, p: { title: string; owner?: string; runId?: string; by: Todo["createdBy"]; waiting?: boolean }): Promise<Todo> {
  const title = oneLine(p.title, 160);
  if (title.length < 3) bad("say what is to be done, in one line");
  const open = await ctx.db.prepare("SELECT COUNT(*) AS c FROM todos WHERE chat_id = ? AND status IN ('open', 'waiting')").bind(chatId).first<{ c: number }>();
  if ((open?.c ?? 0) >= MAX_OPEN_TODOS) bad(`${MAX_OPEN_TODOS} items are already open in this chat: close or drop one before adding another`);
  const last = await ctx.db.prepare("SELECT MAX(n) AS n FROM todos WHERE chat_id = ?").bind(chatId).first<{ n: number | null }>();
  const n = (last?.n ?? 0) + 1;
  const at = nowIso();
  await ctx.db
    .prepare("INSERT INTO todos (chat_id, n, title, status, owner, run_id, note, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)")
    .bind(chatId, n, title, p.waiting ? "waiting" : "open", p.owner ?? null, p.runId ?? null, p.by, at, at)
    .run();
  changed(ctx, chatId);
  return getTodo(ctx, chatId, n);
}

/** Change where an item stands. Closing or dropping it also writes the line in the work log. */
export async function updateTodo(ctx: Ctx, chatId: string, n: number, p: { status?: TodoStatus; note?: string; runId?: string | null; title?: string; by: string }): Promise<Todo> {
  const before = await getTodo(ctx, chatId, n);
  const status = p.status ?? before.status;
  if (!["open", "waiting", "done", "dropped"].includes(status)) bad("status is one of open, waiting, done, dropped");
  const closing = isOpen(before.status) && !isOpen(status);
  const reopening = !isOpen(before.status) && isOpen(status);
  const at = nowIso();
  await ctx.db
    .prepare("UPDATE todos SET status = ?, note = ?, run_id = ?, title = ?, updated_at = ?, closed_at = ? WHERE chat_id = ? AND n = ?")
    .bind(status, p.note === undefined ? before.note : oneLine(p.note, 400) || null, p.runId === undefined ? before.runId : p.runId, p.title ? oneLine(p.title, 160) : before.title, at, closing ? at : reopening ? null : before.closedAt, chatId, n)
    .run();
  const after = await getTodo(ctx, chatId, n);
  if (closing) {
    await workLog(ctx, chatId, `#${n} ${status === "done" ? "done" : "dropped"}: ${after.title}${after.note ? ` — ${after.note}` : ""}${after.runId ? ` (${after.runId})` : ""}`).catch((e) => console.warn("work log skipped", e));
    await audit(ctx.db, { actor: p.by, action: status === "done" ? "todo.done" : "todo.dropped", target: `${chatId}#${n}`, detail: { title: after.title } });
  }
  changed(ctx, chatId);
  return after;
}

/** The item a run is working on, if it is still open. */
export async function todoForRun(ctx: Ctx, runId: string): Promise<Todo | null> {
  const r = await ctx.db.prepare("SELECT * FROM todos WHERE run_id = ? AND status IN ('open', 'waiting') ORDER BY n DESC LIMIT 1").bind(runId).first<Row>();
  return r ? view(r) : null;
}

/**
 * A run ended. An item that was made for that run alone is finished with it when it ended cleanly (its report is
 * in the chat, so the result has been delivered), and dropped when the user stopped it. Anything else stays open
 * and says how the run ended: the bot that owns it has to deliver, carry on, or drop it.
 */
export async function runEndedFor(ctx: Ctx, runId: string, how: string, o: { clean: boolean; stopped: boolean }): Promise<Todo | null> {
  const t = await todoForRun(ctx, runId);
  if (!t) return null;
  if (t.createdBy === "auto" && o.clean) return updateTodo(ctx, t.chatId, t.n, { status: "done", note: "its run finished and the report is in the chat", by: "server" });
  if (t.createdBy === "auto" && o.stopped) return updateTodo(ctx, t.chatId, t.n, { status: "dropped", note: "its run was stopped", by: "server" });
  return updateTodo(ctx, t.chatId, t.n, { note: `its run ${runId} ${how}`, by: "server" });
}

/** The open items as a bot reads them at the start of its turn. */
export async function openWorkNote(ctx: Ctx, chatId: string, botId: string): Promise<string> {
  const open = await listTodos(ctx, chatId);
  if (!open.length) return "";
  const parts: string[] = [];
  for (const t of open) {
    const who = t.owner === botId ? "yours" : t.owner ? `${(await getBot(ctx.db, t.owner))?.bot.name ?? "a teammate"}'s` : "the user's";
    const bits = [who];
    if (t.status === "waiting") bits.push("waiting on the user");
    if (t.runStatus) bits.push(`${t.runId} is ${t.runStatus === "waiting" ? "waiting for an approval" : t.runStatus}`);
    if (t.note) bits.push(t.note);
    parts.push(`#${t.n} "${t.title}" (${bits.join("; ")})`);
  }
  return `[Open work in this chat, not delivered yet]: ${parts.join(". ")}. An item is closed with the todo tool once its result has reached the user, or dropped if the user no longer wants it.`;
}

// ---------- the dated work log ----------

export const LOG_DIR = "/log/";
const LOG_DAYS = 120;
const LOG_FILE_BYTES = 14_000;

/** Where a chat's working state lives: the team's store, or the bot's own in a chat with one bot. */
async function homeStore(ctx: Ctx, chatId: string): Promise<string | null> {
  const chat = (await getChat(ctx.db, chatId))?.chat;
  if (!chat) return null;
  return (chat.botIds.length > 1 ? await ensureStore(ctx.brain, "team", chatId) : await ensureStore(ctx.brain, "bot", chat.botIds[0])).id;
}

/**
 * One line in the day's file of the work log. The log is written by the server, not by a bot, so it is a record
 * of what happened rather than of what a bot said happened. It is kept out of the notes every turn starts with
 * (it would crowd them) and is there to be searched.
 */
export async function workLog(ctx: Ctx, chatId: string, line: string): Promise<void> {
  const store = await homeStore(ctx, chatId);
  if (!store) return;
  const now = new Date();
  const path = `${LOG_DIR}${now.toISOString().slice(0, 10)}.md`;
  const before = (await readFile(ctx.brain, store, path))?.content ?? `# Work log, ${now.toISOString().slice(0, 10)} (UTC)\n`;
  if (Buffer.byteLength(before) > LOG_FILE_BYTES) return; // a day this busy has said enough
  await writeFile(ctx.brain, store, path, `${before.trimEnd()}\n- ${now.toISOString().slice(11, 16)} ${oneLine(line, 300)}\n`);
  // old days fall off the end
  const cutoff = new Date(now.getTime() - LOG_DAYS * 86_400_000).toISOString().slice(0, 10);
  for (const f of await listFiles(ctx.brain, store, LOG_DIR)) if (f.path.slice(LOG_DIR.length, LOG_DIR.length + 10) < cutoff) await deleteFile(ctx.brain, store, f.path);
}
