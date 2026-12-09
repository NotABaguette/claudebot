import { randomBytes } from "node:crypto";
import { type LaneApi, type LaneEntry, type LaneEvent, appendThread, cutThread, hadLastingEffects, laneSetup, loadThread, respond } from "./chatlane.ts";
import type { Ctx } from "./context.ts";
import { nowIso } from "./http.ts";
import { onFeed } from "./db.ts";

/**
 * The chat lane for every surface (web, Telegram): one queue per Forge chat, so turns never overlap,
 * whichever surface sent first. Every turn's events go to every subscriber of the chat, numbered
 * `${epoch}.${seq}`, and the last few thousand are kept so a client that reconnects can replay what it
 * missed (or is told to "resync" and reload the thread). A client going away never stops a turn.
 */

// ---------- the public view of a thread entry (no prompts, no context, no attachment bytes) ----------

export interface PublicStep {
  label: string;
  exit?: number | null;
}
export interface PublicAttachment {
  type: "image" | "pdf" | "text";
  mediaType: string;
  name: string;
  bytes: number;
}
export interface PublicEntry {
  seq?: number;
  id: string;
  kind: LaneEntry["kind"];
  botId?: string;
  toBotId?: string;
  text: string;
  runId?: string;
  at: string;
  /** A complete model turn (👍/👎 and "edit to teach" apply). */
  canRate: boolean;
  steps?: PublicStep[];
  attachments?: PublicAttachment[];
}

function attachmentView(block: any, i: number): PublicAttachment {
  if (block?.type === "image") {
    const data = String(block.source?.data ?? "");
    return { type: "image", mediaType: String(block.source?.media_type ?? "image/png"), name: `image-${i + 1}`, bytes: Math.floor((data.length * 3) / 4) };
  }
  if (block?.type === "document") {
    const data = String(block.source?.data ?? "");
    return { type: "pdf", mediaType: "application/pdf", name: String(block.title ?? `document-${i + 1}.pdf`), bytes: Math.floor((data.length * 3) / 4) };
  }
  const text = String(block?.text ?? "");
  return { type: "text", mediaType: "text/plain", name: /<file name="([^"]*)">/.exec(text)?.[1] ?? `file-${i + 1}.txt`, bytes: text.length };
}

const EXIT = /^Exit code (-?\d+)\./;

function stepsOf(e: LaneEntry): PublicStep[] | undefined {
  const msgs = e.turn?.messages ?? [];
  const results = new Map<string, string>();
  for (const m of msgs) if (m.role === "user" && Array.isArray(m.content)) for (const b of m.content as any[]) if (b?.type === "tool_result") results.set(b.tool_use_id, typeof b.content === "string" ? b.content : "");
  const steps: PublicStep[] = [];
  for (const m of msgs) {
    if (m.role !== "assistant" || !Array.isArray(m.content)) continue;
    for (const b of m.content as any[]) {
      if (b?.type === "tool_use") {
        if (b.name === "bash") {
          const r = results.get(b.id) ?? "";
          const code = EXIT.exec(r);
          steps.push({ label: `$ ${String(b.input?.command ?? "").split("\n")[0].slice(0, 300)}`, exit: code ? Number(code[1]) : r.startsWith("Started in the background") ? undefined : null });
        } else steps.push({ label: b.name });
      } else if (b?.type === "server_tool_use") steps.push({ label: b.name });
    }
  }
  return steps.length ? steps : undefined;
}

export function publicEntry(e: LaneEntry, seq?: number): PublicEntry {
  const out: PublicEntry = { id: e.id, kind: e.kind, text: e.text, at: e.at, canRate: !!e.turn };
  if (seq !== undefined) out.seq = seq;
  if (e.botId) out.botId = e.botId;
  if (e.toBotId) out.toBotId = e.toBotId;
  if (e.runId) out.runId = e.runId;
  const steps = stepsOf(e);
  if (steps) out.steps = steps;
  if (e.attachments?.length) out.attachments = e.attachments.map(attachmentView);
  return out;
}

/** A lane event as clients see it: entries projected, bots trimmed to what the UI shows. */
export type PublicLaneEvent =
  | { type: "turn_started"; entry: PublicEntry; bot: { id: string; name: string; emoji: string } }
  | { type: "turn_finished"; entry: PublicEntry; bot: { id: string; name: string; emoji: string } }
  | { type: "added"; entry: PublicEntry }
  | Exclude<LaneEvent, { type: "turn_started" | "turn_finished" | "added" }>;

function publicLane(e: LaneEvent): PublicLaneEvent {
  switch (e.type) {
    case "turn_started":
    case "turn_finished":
      return { type: e.type, entry: publicEntry(e.entry), bot: { id: e.bot.id, name: e.bot.name, emoji: e.bot.emoji } };
    case "added":
      return { type: "added", entry: publicEntry(e.entry) };
    case "command_output":
      return { ...e, data: e.data.length > 16_000 ? e.data.slice(0, 16_000) + "…" : e.data };
    default:
      return e;
  }
}

// ---------- events ----------

export type Origin = { surface: "web" | "telegram" | "api"; tgChatId?: string; replyTo?: number };

export type HubEvent =
  | { type: "queued"; turnId: string; user: PublicEntry; origin: Origin["surface"]; position: number }
  | { type: "started"; turnId: string }
  | { type: "lane"; turnId: string; event: PublicLaneEvent }
  | { type: "done"; turnId: string; added: PublicEntry[]; aborted: boolean; error?: string }
  | { type: "feed"; kind: string; data: unknown }
  | { type: "cleared" }
  | { type: "rewound"; fromSeq: number }
  | { type: "deleted" };

export interface Envelope {
  id: string;
  seq: number;
  chatId: string | null;
  ev: HubEvent;
}

/** In-process subscribers also get the raw lane event (Telegram needs the full entry). */
export type Subscriber = (env: Envelope, raw?: LaneEvent) => void;

interface Ring {
  items: Envelope[];
  bytes: number;
  /** The highest seq dropped from this ring: a client that last saw something older missed events. */
  evicted: number;
}

interface ChatLane {
  tail: Promise<void>;
  current?: { turnId: string; abort: AbortController };
  queue: string[];
  cancelled: Set<string>;
  submitted: Map<string, string>; // user entry id -> turn id (idempotent sends)
}

interface Hub {
  epoch: string;
  seq: number;
  chats: Map<string, ChatLane>;
  rings: Map<string, Ring>; // chatId or "*"
  subs: Map<string, Set<Subscriber>>;
  unsubscribeFeed?: () => void;
}

const RING_MAX = 2000;
const RING_BYTES = 1_000_000;
const hubs = new WeakMap<Ctx, Hub>();

function hub(ctx: Ctx): Hub {
  let h = hubs.get(ctx);
  if (!h) {
    h = { epoch: randomBytes(4).toString("hex"), seq: 0, chats: new Map(), rings: new Map(), subs: new Map() };
    hubs.set(ctx, h);
    const me = h;
    me.unsubscribeFeed = onFeed(ctx.db, (chatId, kind, data) => publish(ctx, chatId, { type: "feed", kind, data }));
  }
  return h;
}

function lane(h: Hub, chatId: string): ChatLane {
  let l = h.chats.get(chatId);
  if (!l) h.chats.set(chatId, (l = { tail: Promise.resolve(), queue: [], cancelled: new Set(), submitted: new Map() }));
  return l;
}

function keep(h: Hub, key: string, env: Envelope, size: number) {
  let r = h.rings.get(key);
  if (!r) h.rings.set(key, (r = { items: [], bytes: 0, evicted: 0 }));
  r.items.push(env);
  r.bytes += size;
  while (r.items.length > RING_MAX || (r.bytes > RING_BYTES && r.items.length > 1)) {
    const old = r.items.shift()!;
    r.bytes -= JSON.stringify(old).length;
    r.evicted = old.seq;
  }
}

/** Events the sidebar cares about go to "*" too; streaming deltas stay per chat. */
const GLOBAL_TYPES = new Set<HubEvent["type"]>(["queued", "started", "done", "feed", "cleared", "deleted"]);

export function publish(ctx: Ctx, chatId: string | null, ev: HubEvent, raw?: LaneEvent): Envelope {
  const h = hub(ctx);
  const seq = ++h.seq;
  const env: Envelope = { id: `${h.epoch}.${seq}`, seq, chatId, ev };
  const size = JSON.stringify(env).length;
  if (chatId) keep(h, chatId, env, size);
  if (!chatId || GLOBAL_TYPES.has(ev.type)) keep(h, "*", env, size);
  const targets = [...(chatId ? (h.subs.get(chatId) ?? []) : []), ...(!chatId || GLOBAL_TYPES.has(ev.type) ? (h.subs.get("*") ?? []) : [])];
  for (const fn of targets) {
    try {
      fn(env, raw);
    } catch (e) {
      console.warn("lane subscriber failed", e);
    }
  }
  return env;
}

/**
 * Listen to a chat ("*" for all chats: queue changes, finished turns, feed items). With `after` (the
 * last event id a client saw), the events since then are replayed, or "gap" if they are gone.
 */
export function subscribe(ctx: Ctx, chatId: string, after: string | undefined, fn: Subscriber): { replay: Envelope[] | "gap"; epoch: string; off: () => void } {
  const h = hub(ctx);
  let set = h.subs.get(chatId);
  if (!set) h.subs.set(chatId, (set = new Set()));
  set.add(fn);
  const off = () => set!.delete(fn);
  if (!after) return { replay: [], epoch: h.epoch, off };
  const [epoch, s] = after.split(".");
  const seq = Number(s);
  const ring = h.rings.get(chatId);
  if (epoch !== h.epoch || !Number.isFinite(seq) || seq > h.seq) return { replay: "gap", epoch: h.epoch, off };
  if (ring && seq < ring.evicted) return { replay: "gap", epoch: h.epoch, off };
  return { replay: ring ? ring.items.filter((e) => e.seq > seq) : [], epoch: h.epoch, off };
}

export function status(ctx: Ctx, chatId: string): { running?: string; queued: string[] } {
  const l = hub(ctx).chats.get(chatId);
  return { running: l?.current?.turnId, queued: [...(l?.queue ?? [])] };
}

// ---------- in-process access to the app's own routes (tools and commands use the same checks) ----------

export function apiFor(ctx: Ctx): LaneApi {
  return async (method, path, body) => {
    const { handle } = await import("./index.ts");
    const headers: Record<string, string> = { authorization: `Bearer ${ctx.env.APP_TOKEN}` };
    if (body !== undefined) headers["content-type"] = "application/json";
    return handle(new Request(`http://forge.internal${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) }), ctx);
  };
}

// ---------- turns ----------

export function newTurnId(): string {
  return `turn_${randomBytes(8).toString("hex")}`;
}

/**
 * Queue a user message on a chat. Returns at once; `done` resolves when the turn has finished (or was
 * dropped). Sending the same user entry id twice returns the first turn.
 */
export function submit(ctx: Ctx, chatId: string, user: LaneEntry, origin: Origin, turnId = newTurnId()): { turnId: string; position: number; done: Promise<void>; duplicate: boolean } {
  const h = hub(ctx);
  const l = lane(h, chatId);
  const existing = l.submitted.get(user.id);
  if (existing) return { turnId: existing, position: 0, done: Promise.resolve(), duplicate: true };
  l.submitted.set(user.id, turnId);
  if (l.submitted.size > 500) l.submitted.delete(l.submitted.keys().next().value!);
  l.queue.push(turnId);
  const position = l.queue.length - 1 + (l.current ? 1 : 0);
  publish(ctx, chatId, { type: "queued", turnId, user: publicEntry(user), origin: origin.surface, position });
  const run = l.tail.then(() => runTurn(ctx, chatId, l, turnId, user)).catch((e) => console.warn("chat turn failed", e));
  l.tail = run;
  return { turnId, position, done: run, duplicate: false };
}

/**
 * Retry or edit: rewind the thread to `fromSeq` and answer `user` again. `appendUser` is false when the user's
 * message is kept (retry) and true for an edited message. Refused while the chat is busy, so the cut never lands
 * under a turn that is running or waiting.
 */
export function redo(ctx: Ctx, chatId: string, o: { fromSeq: number; user: LaneEntry; appendUser: boolean; origin: Origin }, turnId = newTurnId()): { turnId: string; done: Promise<void> } | null {
  const h = hub(ctx);
  const l = lane(h, chatId);
  if (l.current || l.queue.length) return null;
  if (o.appendUser) l.submitted.set(o.user.id, turnId);
  l.queue.push(turnId);
  const run = l.tail.then(() => runTurn(ctx, chatId, l, turnId, o.user, { cutFrom: o.fromSeq, appendUser: o.appendUser, origin: o.origin })).catch((e) => console.warn("chat turn failed", e));
  l.tail = run;
  return { turnId, done: run };
}

async function runTurn(ctx: Ctx, chatId: string, l: ChatLane, turnId: string, user: LaneEntry, redoOf?: { cutFrom: number; appendUser: boolean; origin: Origin }): Promise<void> {
  l.queue = l.queue.filter((t) => t !== turnId);
  if (l.cancelled.delete(turnId)) {
    publish(ctx, chatId, { type: "done", turnId, added: [], aborted: true });
    return;
  }
  const setup = await laneSetup(ctx, chatId);
  if (!setup) {
    publish(ctx, chatId, { type: "done", turnId, added: [], aborted: false, error: "This chat no longer exists on the server." });
    return;
  }
  const added0: LaneEntry[] = [];
  if (redoOf) {
    const cut = await cutThread(ctx, chatId, redoOf.cutFrom);
    publish(ctx, chatId, { type: "rewound", fromSeq: redoOf.cutFrom });
    if (redoOf.appendUser) publish(ctx, chatId, { type: "queued", turnId, user: publicEntry(user), origin: redoOf.origin.surface, position: 0 });
    // the bots learn that a reply was thrown away when it had already changed something
    if (hadLastingEffects(cut)) added0.push({ id: `note-${turnId}`, kind: "note", text: "An earlier answer was discarded and asked again. Changes it made (files, memory, pages, background runs) are still in place.", at: nowIso() });
  }
  const entries = await loadThread(ctx, chatId);
  if (!redoOf || redoOf.appendUser) await appendThread(ctx, chatId, [user]);
  if (added0.length) await appendThread(ctx, chatId, added0);
  const abort = new AbortController();
  l.current = { turnId, abort };
  publish(ctx, chatId, { type: "started", turnId });
  const api = apiFor(ctx);
  const skillPosts: Promise<unknown>[] = [];
  try {
    const withUser = !redoOf || redoOf.appendUser ? [...entries, user] : entries;
    const added = await respond(ctx, api, setup.chat, setup.bots, [...withUser, ...added0], (e) => {
      publish(ctx, chatId, { type: "lane", turnId, event: publicLane(e) }, e);
      if (e.type === "turn_finished" && e.entry.turn?.skillsUsed.length) skillPosts.push(api("POST", "/skill-uses", { messageId: e.entry.id, uses: e.entry.turn.skillsUsed }).catch(() => undefined));
    }, abort.signal);
    await appendThread(ctx, chatId, added);
    await Promise.all(skillPosts);
    publish(ctx, chatId, { type: "done", turnId, added: [...added0, ...added].map((e) => publicEntry(e)), aborted: false });
  } catch (e) {
    const aborted = abort.signal.aborted;
    publish(ctx, chatId, { type: "done", turnId, added: [], aborted, error: aborted ? undefined : ((e as Error).message ?? String(e)) });
  } finally {
    if (l.current?.turnId === turnId) l.current = undefined;
  }
}

/**
 * After a restart: answer the messages that were being answered (or had just arrived) when the server stopped.
 * Nothing of an unfinished reply is kept, so a chat that ends on the user's message is one that still owes an
 * answer. Old ones are left alone. `render` lets a surface that draws its own replies (Telegram) take a turn.
 */
export async function resumeInterrupted(
  ctx: Ctx,
  o: { maxAgeMs?: number; render?: (chatId: string, user: LaneEntry, fromSeq: number) => Promise<boolean> } = {},
): Promise<string[]> {
  const rows = (
    await ctx.db
      .prepare("SELECT e.chat_id, e.seq, e.json FROM lane_entries e JOIN (SELECT chat_id, MAX(seq) AS seq FROM lane_entries WHERE cut_at IS NULL GROUP BY chat_id) m ON e.chat_id = m.chat_id AND e.seq = m.seq")
      .all<{ chat_id: string; seq: number; json: string }>()
  ).results;
  const resumed: string[] = [];
  for (const r of rows) {
    const user = JSON.parse(r.json) as LaneEntry;
    if (user.kind !== "user" || !(Date.now() - Date.parse(user.at) <= (o.maxAgeMs ?? 2 * 3_600_000))) continue;
    if (!(await laneSetup(ctx, r.chat_id))) continue;
    try {
      const taken = (await o.render?.(r.chat_id, user, r.seq + 1)) ?? false;
      if (!taken && !redo(ctx, r.chat_id, { fromSeq: r.seq + 1, user, appendUser: false, origin: { surface: "web" } })) continue;
      resumed.push(r.chat_id);
    } catch (e) {
      console.warn("could not resume a chat's reply", r.chat_id, e);
    }
  }
  return resumed;
}

/** Wait for replies in progress to finish, up to `ms` (the server is about to stop). Returns how many were still running. */
export async function drain(ctx: Ctx, ms: number): Promise<number> {
  const end = Date.now() + ms;
  const running = () => [...hub(ctx).chats.values()].filter((l) => l.current).length;
  while (running() && Date.now() < end) await new Promise((r) => setTimeout(r, 250));
  return running();
}

/** Stop the turn in progress (or a given queued one). Queued turns still run unless dropQueued. */
export function abort(ctx: Ctx, chatId: string, o: { turnId?: string; dropQueued?: boolean } = {}): boolean {
  const l = hub(ctx).chats.get(chatId);
  if (!l) return false;
  let stopped = false;
  if (o.turnId && o.turnId !== l.current?.turnId) {
    if (l.queue.includes(o.turnId)) {
      l.cancelled.add(o.turnId);
      stopped = true;
    }
  } else if (l.current) {
    l.current.abort.abort();
    stopped = true;
  }
  if (o.dropQueued) for (const t of l.queue) (l.cancelled.add(t), (stopped = true));
  return stopped;
}

/** Run something on a chat between turns (clearing or deleting it), after what is already queued. */
export function exclusive<T>(ctx: Ctx, chatId: string, fn: () => Promise<T>): Promise<T> {
  const l = lane(hub(ctx), chatId);
  const run = l.tail.then(fn);
  l.tail = run.then(
    () => undefined,
    () => undefined,
  );
  return run;
}

/** Forget a deleted chat's lane (its events stay in the global ring as "deleted"). */
export function dropChat(ctx: Ctx, chatId: string): void {
  const h = hub(ctx);
  h.chats.delete(chatId);
  h.rings.delete(chatId);
}
