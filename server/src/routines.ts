import { startRun } from "./agents.ts";
import type { Ctx } from "./context.ts";
import { cronMatches, parseCron, upcoming, validTimeZone, zonedParts } from "./cron.ts";
import { newId } from "./db.ts";
import { bad, notFound, nowIso } from "./http.ts";
import { consolidateAll } from "./learning.ts";
import { dispatch, isHalted } from "./queue.ts";

/** Routines: scheduled runs, fired by this server's own clock. */

export interface RoutineInput {
  chatId: string;
  botId?: string;
  name: string;
  cron: string;
  timezone: string;
  prompt: string;
  budgetUsd?: number;
}

export interface RoutineRow {
  id: string;
  chat_id: string;
  bot_id: string | null;
  solo_bot_id: string | null;
  name: string;
  cron: string;
  timezone: string;
  prompt: string;
  budget_usd: number | null;
  paused: number;
  last_fired: string | null;
  created_at: string;
}

export async function createRoutine(ctx: Ctx, r: RoutineInput): Promise<{ id: string; upcoming: string[] }> {
  if (!r.prompt?.trim() || !r.name?.trim()) bad("name and prompt required");
  try {
    parseCron(r.cron ?? "");
  } catch (e) {
    bad((e as Error).message);
  }
  const tz = r.timezone || "UTC";
  if (!validTimeZone(tz)) bad(`unknown time zone ${tz}`);
  const chat = await ctx.db.prepare("SELECT json FROM chats WHERE id = ?").bind(r.chatId).first<{ json: string }>();
  if (!chat) notFound("chat not synced");
  const botIds = (JSON.parse(chat.json) as { botIds: string[] }).botIds;
  if (r.botId && !botIds.includes(r.botId)) bad("bot is not in this chat");
  const id = newId("rtn");
  await ctx.db
    .prepare("INSERT INTO routines (id, chat_id, bot_id, solo_bot_id, name, cron, timezone, prompt, budget_usd, paused, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)")
    .bind(id, r.chatId, r.botId ?? botIds[0], r.botId ?? null, r.name.trim(), r.cron.trim(), tz, r.prompt.trim(), r.budgetUsd ?? null, nowIso())
    .run();
  return { id, upcoming: upcoming(r.cron, tz) };
}

export async function getRoutine(ctx: Ctx, id: string): Promise<RoutineRow> {
  const row = await ctx.db.prepare("SELECT * FROM routines WHERE id = ?").bind(id).first<RoutineRow>();
  if (!row) notFound("routine not found");
  return row;
}

export async function setRoutinePaused(ctx: Ctx, id: string, paused: boolean): Promise<void> {
  await getRoutine(ctx, id);
  await ctx.db.prepare("UPDATE routines SET paused = ? WHERE id = ?").bind(paused ? 1 : 0, id).run();
}

export async function runRoutineNow(ctx: Ctx, id: string): Promise<{ runId: string }> {
  const row = await getRoutine(ctx, id);
  return startRun(ctx, { chatId: row.chat_id, botId: row.solo_bot_id ?? undefined, prompt: row.prompt, budgetUsd: row.budget_usd ?? undefined }, "routine", row.name);
}

export async function deleteRoutine(ctx: Ctx, id: string): Promise<void> {
  await getRoutine(ctx, id);
  await ctx.db.prepare("DELETE FROM routines WHERE id = ?").bind(id).run();
}

export async function listRoutines(ctx: Ctx): Promise<(RoutineRow & { upcoming: string[] })[]> {
  const rows = (await ctx.db.prepare("SELECT * FROM routines ORDER BY created_at DESC").all<RoutineRow>()).results;
  return rows.map((r) => ({ ...r, upcoming: r.paused ? [] : upcoming(r.cron, r.timezone) }));
}

/** Called once a minute: fire every routine whose schedule matches this minute (at most once). */
export async function tick(ctx: Ctx, now = new Date()): Promise<string[]> {
  const fired: string[] = [];
  if (await isHalted(ctx)) return fired; // the kill switch pauses schedules
  const capped = await ctx.meter.blocked();
  if (capped) return fired; // over a spend cap: skip (they run again at their next time)
  const rows = (await ctx.db.prepare("SELECT * FROM routines WHERE paused = 0").all<RoutineRow>()).results;
  for (const r of rows) {
    try {
      if (!cronMatches(parseCron(r.cron), now, r.timezone)) continue;
      const key = zonedParts(now, r.timezone).key;
      const claimed = await ctx.db.prepare("UPDATE routines SET last_fired = ? WHERE id = ? AND (last_fired IS NULL OR last_fired != ?)").bind(key, r.id, key).run();
      if (!claimed.meta.changes) continue;
      await runRoutineNow(ctx, r.id);
      fired.push(r.id);
    } catch (e) {
      console.error("routine failed to start", r.id, e);
    }
  }
  return fired;
}

/** Start the clock: routines every minute, the Coach's memory tidy-up nightly at 04:17 server time. */
export function startScheduler(ctx: Ctx): () => void {
  let lastNightly = "";
  let timer: NodeJS.Timeout | undefined;
  const everyMinute = () => {
    const now = new Date();
    void tick(ctx, now);
    void dispatch(ctx); // queued work waiting for a cap or a free slot
    const day = now.toISOString().slice(0, 10);
    if (now.getHours() === 4 && now.getMinutes() === 17 && lastNightly !== day) {
      lastNightly = day;
      ctx.defer(consolidateAll(ctx).then((n) => console.log(`consolidated ${n} memory changes`)));
    }
  };
  // line up with the start of each minute so "9:00" fires at 9:00
  const first = setTimeout(() => {
    everyMinute();
    timer = setInterval(everyMinute, 60_000);
  }, 60_000 - (Date.now() % 60_000) + 50);
  return () => {
    clearTimeout(first);
    if (timer) clearInterval(timer);
  };
}
