import type { Ctx } from "./context.ts";
import { kvGet, kvSet } from "./db.ts";
import type { Env } from "./env.ts";
import { listedWindow, mapModel, providerOf } from "./gateway.ts";
import { tagHeaders } from "./meter.ts";
import { configuredTierWindow } from "./modelsettings.ts";

/**
 * Keeping a bot's request within its model's context window by compacting, not cutting.
 *
 * Each turn a bot sends its own earlier turns again (chatlane.ts). When they, with what happened since, pass
 * COMPACT_AT of the model's window (never more than CEILING_TOKENS), the older turns are summarized into the
 * bot's memory of the chat by its own model: what was asked, done and found, decided, handed off, still open,
 * and what failed. The summary is saved, and the newest turns stay whole. The next compaction folds the turns
 * since into the summary so far. A bot that was away long gets the older part of what happened summarized too.
 *
 * The window comes from what a host said when it refused a request as too long (learned), else from the
 * provider's model list, else a safe default. A request a host still refuses as too long teaches the window,
 * is compacted, and is sent again once.
 *
 * If a summary can't be made (the model refuses or is down), that turn's older turns are cut down to what was
 * said instead, so the reply still goes out; the next turn tries to summarize again.
 */

/** Compact when a request passes this share of the model's window. */
export const COMPACT_AT = 0.74;
/** ... and never let it grow past this many tokens, however large the window. */
export const CEILING_TOKENS = 400_000;
/** On the safe side: code and non-English text take more tokens per character than English prose. */
export const CHARS_PER_TOKEN = 3;
/** When nothing says otherwise. */
export const DEFAULT_WINDOW = 128_000;
/** The newest turns stay whole (when they fit in a quarter of the limit). */
export const WHOLE_TURNS = 2;
/** The newest tool outputs of one reply are never cleared. */
export const KEPT_OUTPUTS = 3;
const LEARNED_DAYS = 7;
const SUMMARY_TIMEOUT_MS = 240_000;

const GOAL_MARK = "The team's locked goal is:";
const KNOWLEDGE_MARK = "<learned_knowledge>";
export const CLEARED_OUTPUT = "[Output cleared to keep this reply within the model's limit. Run the tool again if you need it.]";

type Role = "user" | "assistant" | "system";
export type CMsg = { role: Role; content: unknown };
export type CTurn = { context: CMsg[]; messages: CMsg[] };
type Block = { type: string; text?: string; content?: unknown; name?: string; input?: unknown; is_error?: boolean; [k: string]: unknown };

export const chars = (x: unknown): number => JSON.stringify(x)?.length ?? 0;
const blocksOf = (m: CMsg): Block[] => (Array.isArray(m.content) ? (m.content as Block[]) : typeof m.content === "string" ? [{ type: "text", text: m.content }] : []);
const textOf = (m: CMsg): string =>
  blocksOf(m)
    .filter((b) => b.type === "text")
    .map((b) => b.text ?? "")
    .join("\n");

function shorten(t: string, n: number): string {
  if (t.length <= n) return t;
  const head = Math.round((n * 2) / 3);
  return `${t.slice(0, head)}\n[… ${t.length - n} characters left out …]\n${t.slice(t.length - (n - head))}`;
}

// ---------- the window ----------

/** The model's context window in tokens, by the provider's name for it. */
export async function contextWindow(env: Env, tierModel: string): Promise<{ tokens: number; model: string; source: "settings" | "learned" | "listed" | "default" }> {
  const model = mapModel(providerOf(env), tierModel);
  // the owner's window for the tier (Settings → Models) comes first, but never past what a host said it takes
  const set = configuredTierWindow(tierModel);
  const learned = await learnedWindow(env, model);
  if (set) return { tokens: learned ? Math.min(set, learned) : set, model, source: "settings" };
  if (learned) return { tokens: learned, model, source: "learned" };
  const listed = await listedWindow(env, model).catch(() => null);
  if (listed) return { tokens: listed, model, source: "listed" };
  return { tokens: DEFAULT_WINDOW, model, source: "default" };
}

/**
 * Where compaction starts, in characters: `share` of the window (the tier's compaction point, COMPACT_AT unless
 * the owner changed it), never past CEILING_TOKENS unless the owner chose a window larger than that (`owned`).
 */
export function compactAtChars(windowTokens: number, share: number = COMPACT_AT, owned = false): number {
  const ceiling = owned ? Math.max(CEILING_TOKENS, windowTokens) : CEILING_TOKENS;
  return Math.round(Math.min(windowTokens * share, ceiling) * CHARS_PER_TOKEN);
}

async function learnedWindow(env: Env, model: string): Promise<number | null> {
  const raw = await kvGet(env.DB, `model-window:${model}`);
  if (!raw) return null;
  try {
    const v = JSON.parse(raw) as { tokens: number; at: string };
    return Date.now() - Date.parse(v.at) < LEARNED_DAYS * 86_400_000 && v.tokens > 0 ? v.tokens : null;
  } catch {
    return null;
  }
}

/** A host said how much it takes: believed for LEARNED_DAYS (it may be raised later). */
export async function learnWindow(env: Env, model: string, tokens: number): Promise<void> {
  await kvSet(env.DB, `model-window:${model}`, JSON.stringify({ tokens: Math.max(4_000, Math.round(tokens)), at: new Date().toISOString() }));
}

/**
 * A refusal because the request was too long, and the limit it names: the number given as the maximum or the
 * context length ("maximum context length is 131072 tokens. However, you requested 140000 tokens (8000 in the
 * messages, 132000 in the completion)" -> 131072; "prompt is too long: 250000 tokens > 200000 maximum" -> 200000).
 */
export function contextLimitOf(status: number | undefined, message: string): { tokens?: number } | null {
  if (status !== undefined && ![400, 413, 422].includes(status)) return null;
  if (!/context.{0,12}(length|window|limit|size)|too long|maximum (context|prompt|input)|too many (input )?tokens|exceeds? .{0,30}(context|token|limit)|reduce the length/i.test(message)) return null;
  const m = message.replace(/(\d),(?=\d{3})/g, "$1");
  const named = [
    /context (?:length|window|limit|size)(?: of this model)?(?: is| of)?:?\s*(\d{4,8})/i,
    /(\d{4,8})\s*(?:tokens?\s*)?(?:maximum|max\b|limit)/i,
    /(?:maximum|max|limit)(?: of| is)?:?\s*(\d{4,8})/i,
  ];
  for (const re of named) {
    const hit = re.exec(m);
    if (hit) return { tokens: Number(hit[1]) };
  }
  return {};
}

// ---------- the bot's memory of the chat ----------

export interface Compaction {
  /** The last of the bot's turns folded into the summary (its entry id). */
  upTo: string;
  summary: string;
  /** How many turns it covers. */
  turns: number;
  at: string;
}

const compactionKey = (chatId: string, botId: string) => `compaction:${chatId}:${botId}`;

export async function loadCompaction(env: Env, chatId: string, botId: string): Promise<Compaction | null> {
  const raw = await kvGet(env.DB, compactionKey(chatId, botId));
  try {
    return raw ? (JSON.parse(raw) as Compaction) : null;
  } catch {
    return null;
  }
}

async function saveCompaction(env: Env, chatId: string, botId: string, c: Compaction): Promise<void> {
  await kvSet(env.DB, compactionKey(chatId, botId), JSON.stringify(c));
}

export function summaryNote(c: Pick<Compaction, "summary" | "turns">): string {
  return `[Your memory of this chat so far: your ${c.turns} earlier turn${c.turns === 1 ? "" : "s"}, summarized when they no longer fit the model's window. Your newer turns follow in full.]\n\n${c.summary}`;
}

/** The system notes still in effect: the newest that states the goal and the newest with learned knowledge. */
function notesInEffect(turns: CTurn[]): Set<CMsg> {
  let goal: CMsg | undefined;
  let knowledge: CMsg | undefined;
  for (const t of turns)
    for (const m of [...t.context, ...t.messages]) {
      if (m.role !== "system") continue;
      const text = textOf(m);
      if (text.includes(GOAL_MARK)) goal = m;
      if (text.includes(KNOWLEDGE_MARK)) knowledge = m;
    }
  return new Set([goal, knowledge].filter((m): m is CMsg => !!m));
}

/**
 * The history as sent: the summary (when there is one), then the turns after it whole. A goal or knowledge note
 * still in effect that sat in a summarized turn is kept, after the first message that follows the summary.
 */
function assemble(turns: { id: string; turn: CTurn }[], from: number, head: CMsg[]): CMsg[] {
  const rest = turns.slice(from).flatMap((t) => [...t.turn.context, ...t.turn.messages]);
  if (!head.length) return rest;
  const keep = notesInEffect(turns.map((t) => t.turn));
  const carried = turns.slice(0, from).flatMap((t) => [...t.turn.context, ...t.turn.messages].filter((m) => keep.has(m)));
  return rest.length ? [...head, rest[0], ...carried, ...rest.slice(1)] : [...head, ...carried];
}

/** One earlier turn cut down to what was said (the fallback when no summary can be made). */
export function cutDown(t: CTurn): CMsg[] {
  const out: CMsg[] = [];
  for (const m of [...t.context, ...t.messages]) {
    if (m.role === "system") continue;
    const kept: Block[] = [];
    let attachments = 0;
    for (const b of blocksOf(m)) {
      if (b.type === "text" && typeof b.text === "string" && b.text.trim()) kept.push({ type: "text", text: shorten(b.text, 3000) });
      else if (b.type === "image" || b.type === "document") attachments++;
    }
    if (attachments && m.role === "user") kept.push({ type: "text", text: `[${attachments} attachment${attachments === 1 ? "" : "s"} left out]` });
    if (!kept.length) continue;
    const last = out.at(-1);
    if (last && last.role === m.role) last.content = [...(last.content as Block[]), ...kept];
    else out.push({ role: m.role, content: kept });
  }
  return out;
}

/** Turns as a transcript for the summarizer: everything said, each tool call, and its output shortened. */
export function transcript(turns: CTurn[], botName: string): string {
  const out: string[] = [];
  turns.forEach((t, i) => {
    out.push(`--- turn ${i + 1} ---`);
    for (const m of [...t.context, ...t.messages]) {
      if (m.role === "system") continue;
      for (const b of blocksOf(m)) {
        if (b.type === "text" && b.text?.trim()) out.push(m.role === "assistant" ? `[${botName} (you)]: ${shorten(b.text, 8000)}` : shorten(b.text, 8000));
        else if (b.type === "tool_use") out.push(`[You called ${b.name}: ${shorten(JSON.stringify(b.input ?? {}), 600)}]`);
        else if (b.type === "tool_result") {
          const body = typeof b.content === "string" ? b.content : blocksOf({ role: "user", content: b.content }).map((x) => x.text ?? `[${x.type}]`).join("\n");
          out.push(`[Result${b.is_error ? " (error)" : ""}: ${shorten(body, 2000)}]`);
        } else if (b.type === "image" || b.type === "document") out.push("[attachment]");
      }
    }
  });
  return out.join("\n");
}

const SUMMARY_SYSTEM = "You write the working memory of one bot on a team of AI assistants, so it can carry on in a long chat after its earlier turns are no longer shown to it. Write only the memory itself.";

function summaryPrompt(botName: string, previous: string | undefined, text: string, words: number, about: "turns" | "chat"): string {
  const what = about === "turns" ? `your earlier turns in this chat${previous ? " (the memory so far, then the turns after it)" : ""}` : "what happened in this chat while you were away";
  return [
    previous ? `<memory_so_far>\n${previous}\n</memory_so_far>` : "",
    `<${about}>\n${text}\n</${about}>`,
    `You are ${botName}. Write your memory of ${what}, as notes to yourself ("You ..."), in the language the chat is in. Keep what you need to carry on:`,
    "- what the user asked for and the goal, in their words where it matters;",
    "- what was done and found: facts, figures, names, links, file paths, commands that worked;",
    "- decisions made, and why;",
    "- what was handed to whom, and what teammates reported;",
    "- what is still open, and the next step;",
    "- what failed or was refused, so it isn't tried again the same way.",
    `Leave out greetings, repetition and raw tool output. Be concrete. At most about ${words} words.`,
  ]
    .filter(Boolean)
    .join("\n\n");
}

export interface Summarizer {
  ctx: Ctx;
  chatId: string;
  botId: string;
  botName: string;
  /** The bot's tier model (its own model writes its memory). */
  model: string;
  windowTokens: number;
  /** The tier's compaction point (a share of the window; COMPACT_AT when not given). */
  compactAt?: number;
  /** The owner set the window (Settings → Models): the token ceiling doesn't hold it back. */
  ownedWindow?: boolean;
  /** The tier's reply limit, when the owner changed it: the summary call keeps within it. */
  maxOutput?: number;
  signal?: AbortSignal;
}

async function summarizeOnce(s: Summarizer, prompt: string, words: number): Promise<string> {
  const signal = s.signal ? AbortSignal.any([s.signal, AbortSignal.timeout(SUMMARY_TIMEOUT_MS)]) : AbortSignal.timeout(SUMMARY_TIMEOUT_MS);
  const res = (await s.ctx.client.messages.create(
    { model: s.model, max_tokens: s.maxOutput ? Math.min(s.maxOutput, Math.max(4000, words * 3)) : Math.max(4000, words * 3), system: SUMMARY_SYSTEM, messages: [{ role: "user", content: prompt }] } as never,
    { headers: tagHeaders({ source: "compact", chatId: s.chatId, botId: s.botId }), signal },
  )) as unknown as { stop_reason?: string; content: { type: string; text?: string }[] };
  const text = res.content.flatMap((b) => (b.type === "text" && b.text ? [b.text] : [])).join("").trim();
  if (!text || res.stop_reason === "refusal") throw new Error("the summary came back empty");
  return text;
}

/** A memory of `text`, folded into `previous`; a text too long for one call goes in pieces. */
export async function summarize(s: Summarizer, previous: string | undefined, text: string, about: "turns" | "chat"): Promise<string> {
  const words = Math.round(Math.min(3000, Math.max(800, s.windowTokens * 0.004)));
  const piece = Math.max(20_000, Math.round(compactAtChars(s.windowTokens, s.compactAt, s.ownedWindow) * 0.8));
  let memory = previous;
  for (let at = 0; at < text.length; at += piece) memory = await summarizeOnce(s, summaryPrompt(s.botName, memory, text.slice(at, at + piece), words, about), words);
  return memory ?? "";
}

/**
 * A bot's own earlier turns as they are sent again: whole while they fit with `alsoChars` (what happened since),
 * otherwise with the older ones summarized. `force` compacts whatever is not yet in the summary but the newest turns.
 */
export async function pastFor(
  s: Summarizer,
  turns: { id: string; turn: CTurn }[],
  alsoChars: number,
  o: { force?: boolean; onCompact?: () => void } = {},
): Promise<{ messages: CMsg[]; compacted: boolean }> {
  const limit = compactAtChars(s.windowTokens, s.compactAt, s.ownedWindow);
  let comp = await loadCompaction(s.ctx.env, s.chatId, s.botId);
  let from = comp ? turns.findIndex((t) => t.id === comp!.upTo) + 1 : 0;
  // a retry or an edit took away the turns it was made from: it no longer holds
  if (comp && from === 0) comp = null;
  const asSent = () => assemble(turns, from, comp ? [{ role: "user", content: [{ type: "text", text: summaryNote(comp) }] }] : []);
  let messages = asSent();
  if (!o.force && chars(messages) + alsoChars <= limit) return { messages, compacted: false };

  // the newest turns stay whole while they fit in a quarter of the limit
  let keepFrom = turns.length;
  let kept = 0;
  while (keepFrom - 1 >= from && turns.length - keepFrom < WHOLE_TURNS && kept + chars(turns[keepFrom - 1].turn) <= limit / 4) kept += chars(turns[--keepFrom].turn);
  // only the newest turns are left, and they fit: what is too long is the rest (fitFreshContext), unless forced
  if (keepFrom === from) {
    if (!o.force) return { messages, compacted: false };
    keepFrom = turns.length - from > 1 ? turns.length - 1 : turns.length;
  }
  const fold = turns.slice(from, keepFrom);
  if (!fold.length) return { messages, compacted: false };

  o.onCompact?.();
  try {
    const summary = await summarize(s, comp?.summary, transcript(fold.map((t) => t.turn), s.botName), "turns");
    comp = { upTo: fold.at(-1)!.id, summary, turns: (comp?.turns ?? 0) + fold.length, at: new Date().toISOString() };
    await saveCompaction(s.ctx.env, s.chatId, s.botId, comp);
    from = keepFrom;
    messages = asSent();
  } catch (e) {
    if (s.signal?.aborted) throw e;
    console.warn("compaction failed; older turns are cut down this time", (e as Error).message);
    const head = comp ? [{ role: "user" as const, content: [{ type: "text", text: summaryNote(comp) }] }] : [];
    messages = [...head, ...fold.flatMap((t) => cutDown(t.turn)), ...turns.slice(keepFrom).flatMap((t) => [...t.turn.context, ...t.turn.messages])];
  }
  return { messages, compacted: true };
}

/**
 * What happened in the chat since the bot's last turn, when it is too long: what came before the newest message
 * from the user is summarized (cut to its newest part if no summary can be made). `blocks` are the content of
 * the one user message newContext makes; nothing from `protectFrom` on is touched.
 */
export async function fitFreshContext(s: Summarizer, blocks: unknown[], protectFrom: number, o: { onCompact?: () => void } = {}): Promise<unknown[]> {
  const limit = compactAtChars(s.windowTokens, s.compactAt, s.ownedWindow);
  if (chars(blocks) <= limit / 2 || protectFrom <= 0) return blocks;
  const older = blocks.slice(0, protectFrom) as Block[];
  o.onCompact?.();
  try {
    const text = older.map((b) => (b.type === "text" ? (b.text ?? "") : `[${b.type}]`)).join("\n");
    const summary = await summarize(s, undefined, text, "chat");
    return [{ type: "text", text: `[What happened in this chat earlier, while you were away, summarized (${older.length} items)]:\n${summary}` }, ...blocks.slice(protectFrom)];
  } catch (e) {
    if (s.signal?.aborted) throw e;
    console.warn("summary of the chat failed; its older part is left out this time", (e as Error).message);
    let total = chars(blocks);
    let cut = 0;
    while (cut < protectFrom && total > limit / 2) total -= chars(blocks[cut++]);
    return [{ type: "text", text: `[Note]: ${cut} earlier item${cut === 1 ? "" : "s"} of this chat since your last turn ${cut === 1 ? "is" : "are"} left out here to keep within the model's limit.` }, ...blocks.slice(cut)];
  }
}

/**
 * In one reply that has grown past the window: the output of all but the newest KEPT_OUTPUTS tool calls is
 * cleared, in place, so it stays cleared in the bot's history too. Returns how many were cleared.
 */
export function clearOldOutput(messages: CMsg[]): number {
  const results: Block[] = [];
  for (const m of messages) if (m.role === "user" && Array.isArray(m.content)) for (const b of m.content as Block[]) if (b.type === "tool_result") results.push(b);
  let cleared = 0;
  for (const b of results.slice(0, Math.max(0, results.length - KEPT_OUTPUTS))) {
    if (b.content === CLEARED_OUTPUT || chars(b.content) < 600) continue;
    b.content = CLEARED_OUTPUT;
    cleared++;
  }
  return cleared;
}
