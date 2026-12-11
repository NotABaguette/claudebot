import { TERMINAL, getRun, noModel, startRun } from "./agents.ts";
import { audit } from "./audit.ts";
import type { Ctx } from "./context.ts";
import { cronMatches, parseCron, upcoming, validTimeZone, zonedParts } from "./cron.ts";
import { newId } from "./db.ts";
import { bad, notFound, nowIso } from "./http.ts";
import { consolidateAll } from "./learning.ts";
import { nightly } from "./outcomes.ts";
import { dispatch, isHalted } from "./queue.ts";

/**
 * Routines: scheduled runs, fired by this server's own clock.
 * Made by you (the app), by a bot for itself (the forge `schedule` tool), or by a chat's heartbeat.
 * One-offs (`run_at`) fire once and are deleted. `continue_thread` resumes the last run's session,
 * so a daily check remembers yesterday and a bot's follow-up picks up where it left off.
 */

export interface RoutineInput {
  chatId: string;
  botId?: string;
  name: string;
  cron?: string;
  runAt?: string;
  timezone: string;
  prompt: string;
  budgetUsd?: number;
  continueThread?: boolean;
}

export type CreatedBy = "user" | "agent" | "heartbeat" | "goal";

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
  run_at: string | null;
  created_by: CreatedBy;
  continue_thread: number;
  last_run_id: string | null;
  source_run_id: string | null;
}

/** Limits on what a bot may schedule for itself. */
export const AGENT_LIMITS = { perChat: 10, minGapMinutes: 15, maxDaysAhead: 90 };

export async function userTimeZone(ctx: Ctx): Promise<string> {
  const row = await ctx.db.prepare("SELECT value FROM kv WHERE key = 'timezone'").first<{ value: string }>();
  return row?.value && validTimeZone(row.value) ? row.value : "UTC";
}

/** The app's time zone, remembered so bots schedule in your local time. */
export async function rememberTimeZone(ctx: Ctx, tz?: string): Promise<void> {
  if (!tz || !validTimeZone(tz)) return;
  await ctx.db.prepare("INSERT INTO kv (key, value) VALUES ('timezone', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value").bind(tz).run();
}

/** "in 90 minutes" / "in 2 hours" / an ISO time → a one-off; five fields → cron. */
export function parseWhen(when: string, now = new Date()): { runAt?: string; cron?: string } {
  const w = when.trim();
  const rel = /^in\s+(\d+(?:\.\d+)?)\s*(m|min|mins|minutes?|h|hr|hrs|hours?|d|days?)$/i.exec(w);
  if (rel) {
    const n = Number(rel[1]);
    const unit = rel[2][0].toLowerCase();
    const ms = n * (unit === "m" ? 60_000 : unit === "h" ? 3_600_000 : 86_400_000);
    return { runAt: new Date(now.getTime() + ms).toISOString() };
  }
  if (/^\d{4}-\d{2}-\d{2}/.test(w)) {
    const t = Date.parse(w);
    if (Number.isNaN(t)) throw new Error(`can't read the time "${w}"`);
    return { runAt: new Date(t).toISOString() };
  }
  parseCron(w); // throws with a clear message
  return { cron: w };
}

function checkSchedule(cron: string | undefined, runAt: string | undefined, tz: string, limits?: typeof AGENT_LIMITS, now = new Date()): void {
  if (runAt) {
    const t = Date.parse(runAt);
    if (Number.isNaN(t)) bad("run_at is not a time");
    if (t < now.getTime() - 60_000) bad("that time is in the past");
    if (limits && t > now.getTime() + limits.maxDaysAhead * 86_400_000) bad(`at most ${limits.maxDaysAhead} days ahead`);
    return;
  }
  try {
    parseCron(cron ?? "");
  } catch (e) {
    bad((e as Error).message);
  }
  if (limits) {
    const next = upcoming(cron!, tz, now, 6).map((s) => Date.parse(s));
    for (let i = 1; i < next.length; i++) {
      if (next[i] - next[i - 1] < limits.minGapMinutes * 60_000) bad(`a bot's schedule must be at least ${limits.minGapMinutes} minutes apart`);
    }
  }
}

async function chatBots(ctx: Ctx, chatId: string): Promise<string[]> {
  const chat = await ctx.db.prepare("SELECT json FROM chats WHERE id = ?").bind(chatId).first<{ json: string }>();
  if (!chat) notFound("chat not synced");
  return (JSON.parse(chat.json) as { botIds: string[] }).botIds;
}

export async function createRoutine(
  ctx: Ctx,
  r: RoutineInput,
  by: { createdBy?: CreatedBy; sourceRunId?: string } = {},
): Promise<{ id: string; upcoming: string[] }> {
  if (!r.prompt?.trim() || !r.name?.trim()) bad("name and prompt required");
  const tz = r.timezone || "UTC";
  if (!validTimeZone(tz)) bad(`unknown time zone ${tz}`);
  const createdBy = by.createdBy ?? "user";
  checkSchedule(r.cron?.trim(), r.runAt, tz, createdBy === "agent" ? AGENT_LIMITS : undefined);
  const botIds = await chatBots(ctx, r.chatId);
  if (r.botId && !botIds.includes(r.botId)) bad("bot is not in this chat");
  if (createdBy === "agent") {
    const n = await ctx.db.prepare("SELECT COUNT(*) AS n FROM routines WHERE chat_id = ? AND created_by = 'agent'").bind(r.chatId).first<{ n: number }>();
    if ((n?.n ?? 0) >= AGENT_LIMITS.perChat) bad(`this chat already has ${AGENT_LIMITS.perChat} bot-made schedules: cancel one first`);
  }
  const id = newId("rtn");
  const runAt = r.runAt ? new Date(r.runAt).toISOString() : null;
  await ctx.db
    .prepare(
      "INSERT INTO routines (id, chat_id, bot_id, solo_bot_id, name, cron, timezone, prompt, budget_usd, paused, created_at, run_at, created_by, continue_thread, source_run_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)",
    )
    .bind(id, r.chatId, r.botId ?? botIds[0], r.botId ?? null, r.name.trim(), runAt ? "" : r.cron!.trim(), tz, r.prompt.trim(), r.budgetUsd ?? null, nowIso(), runAt, createdBy, r.continueThread ? 1 : 0, by.sourceRunId ?? null)
    .run();
  return { id, upcoming: runAt ? [runAt] : upcoming(r.cron!, tz) };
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

/** The run a routine continues from, if it still has a session; null if that run is still going. */
async function threadOf(ctx: Ctx, row: RoutineRow): Promise<{ resume?: string; busy: boolean }> {
  if (!row.continue_thread) return { busy: false };
  const from = row.last_run_id ?? row.source_run_id;
  if (!from) return { busy: false };
  const run = await getRun(ctx, from).catch(() => null);
  if (!run) return { busy: false };
  if (!TERMINAL.includes(run.status)) return { busy: true };
  return { resume: run.session_id ?? undefined, busy: false };
}

export async function runRoutineNow(ctx: Ctx, id: string): Promise<{ runId: string }> {
  const row = await getRoutine(ctx, id);
  const thread = await threadOf(ctx, row);
  if (thread.busy) bad("its last run is still going");
  const title = row.created_by === "heartbeat" ? "Heartbeat" : row.name;
  const { runId } = await startRun(
    ctx,
    { chatId: row.chat_id, botId: row.solo_bot_id ?? undefined, prompt: row.prompt, budgetUsd: row.budget_usd ?? undefined },
    "routine",
    title,
    { resume: thread.resume, heartbeat: row.created_by === "heartbeat" },
  );
  await ctx.db.prepare("UPDATE routines SET last_run_id = ? WHERE id = ?").bind(runId, id).run();
  return { runId };
}

export async function deleteRoutine(ctx: Ctx, id: string): Promise<void> {
  await getRoutine(ctx, id);
  await ctx.db.prepare("DELETE FROM routines WHERE id = ?").bind(id).run();
}

export type RoutineView = RoutineRow & { upcoming: string[] };

function view(r: RoutineRow): RoutineView {
  if (r.paused) return { ...r, upcoming: [] };
  if (r.run_at) return { ...r, upcoming: [r.run_at] };
  try {
    return { ...r, upcoming: upcoming(r.cron, r.timezone) };
  } catch {
    return { ...r, upcoming: [] };
  }
}

export async function listRoutines(ctx: Ctx, chatId?: string): Promise<RoutineView[]> {
  const rows = chatId
    ? (await ctx.db.prepare("SELECT * FROM routines WHERE chat_id = ? ORDER BY created_at DESC").bind(chatId).all<RoutineRow>()).results
    : (await ctx.db.prepare("SELECT * FROM routines ORDER BY created_at DESC").all<RoutineRow>()).results;
  return rows.map(view);
}

/** Called once a minute: fire every routine that is due (at most once per minute, once ever for one-offs). */
export async function tick(ctx: Ctx, now = new Date()): Promise<string[]> {
  const fired: string[] = [];
  if (await isHalted(ctx)) return fired; // the kill switch pauses schedules
  if (noModel(ctx.env)) return fired; // nothing can run yet; one-offs wait
  const capped = await ctx.meter.blocked();
  if (capped) return fired; // over a spend cap: skip (recurring ones run again at their next time; one-offs wait)
  const rows = (await ctx.db.prepare("SELECT * FROM routines WHERE paused = 0").all<RoutineRow>()).results;
  for (const r of rows) {
    try {
      if (r.run_at) {
        if (Date.parse(r.run_at) > now.getTime()) continue;
        if (await ctx.meter.teamBlocked(r.chat_id)) continue; // the team is over its own daily budget: the one-off waits
        if ((await threadOf(ctx, r)).busy) continue; // wait for the run it continues to finish
        const claimed = await ctx.db.prepare("UPDATE routines SET last_fired = ? WHERE id = ? AND last_fired IS NULL").bind(nowIso(), r.id).run();
        if (!claimed.meta.changes) continue;
        await runRoutineNow(ctx, r.id);
        await ctx.db.prepare("DELETE FROM routines WHERE id = ?").bind(r.id).run();
        fired.push(r.id);
        continue;
      }
      if (!cronMatches(parseCron(r.cron), now, r.timezone)) continue;
      const key = zonedParts(now, r.timezone).key;
      if (await ctx.meter.teamBlocked(r.chat_id)) continue; // over the team's own daily budget: skipped this time
      if ((await threadOf(ctx, r)).busy) continue; // e.g. the last heartbeat is still working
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

// ---------- heartbeat ----------

export const HEARTBEAT_EVERY = ["off", "30m", "1h", "4h"] as const;
export type HeartbeatEvery = (typeof HEARTBEAT_EVERY)[number];

export const HEARTBEAT_FILE = "/workspace/HEARTBEAT.md";
export const HEARTBEAT_OK = "HEARTBEAT_OK";

export const HEARTBEAT_TEMPLATE = `# Heartbeat checklist
What to look at on every heartbeat. Edit it freely: the bots read it each time, and may update it.

- Anything unfinished from earlier runs? Pick it up, or note why it's parked.
- Open pull requests or failing checks in /workspace/repo, if there is one.
- Follow-ups promised to the user.
`;

export const HEARTBEAT_PROMPT = `Heartbeat check-in. Read ${HEARTBEAT_FILE}: it's this team's standing checklist. If it doesn't exist yet, create it with this starter text, then use it:

${HEARTBEAT_TEMPLATE}
Work on whatever needs attention right now: check on things, follow up, finish small items, and keep the checklist current (tick things off, add what you learn, note dates). Use the forge tools to schedule a follow-up or to notify the user when something matters to them.
If nothing needs doing, reply with exactly ${HEARTBEAT_OK} and nothing else.`;

export interface HeartbeatSettings {
  every: HeartbeatEvery;
  /** Local hours it may run, start inclusive and end exclusive (e.g. 8 and 22). Absent: around the clock. */
  activeStart?: number | null;
  activeEnd?: number | null;
  timezone?: string;
  budgetUsd?: number | null;
  botId?: string | null;
}

/** A cron line for a heartbeat. The minute is spread by chat so heartbeats don't all start together. */
export function heartbeatCron(chatId: string, s: HeartbeatSettings): string {
  let h = 0;
  for (const ch of chatId) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  const m = h % 30;
  let hours = "*";
  const { activeStart: a, activeEnd: b } = s;
  if (a != null && b != null && a !== b) hours = a < b ? `${a}-${b - 1}` : b === 0 ? `${a}-23` : `${a}-23,0-${b - 1}`;
  if (s.every === "30m") return `${m},${m + 30} ${hours} * * *`;
  if (s.every === "1h") return `${m} ${hours} * * *`;
  return `${m} ${hours === "*" ? "*/4" : hours.split(",").map((p) => `${p}/4`).join(",")} * * *`;
}

export async function getHeartbeat(ctx: Ctx, chatId: string): Promise<HeartbeatSettings & { routineId?: string; upcoming: string[]; lastRun?: { id: string; status: string; at: string; quiet: boolean }; file: string; template: string }> {
  const row = await ctx.db.prepare("SELECT * FROM routines WHERE chat_id = ? AND created_by = 'heartbeat'").bind(chatId).first<RoutineRow>();
  const base = { file: HEARTBEAT_FILE, template: HEARTBEAT_TEMPLATE };
  if (!row) return { every: "off", upcoming: [], ...base };
  const meta = (await ctx.db.prepare("SELECT value FROM kv WHERE key = ?").bind(`heartbeat:${chatId}`).first<{ value: string }>())?.value;
  const s = (meta ? JSON.parse(meta) : {}) as HeartbeatSettings;
  let lastRun: { id: string; status: string; at: string; quiet: boolean } | undefined;
  if (row.last_run_id) {
    const run = await getRun(ctx, row.last_run_id).catch(() => null);
    if (run) {
      const quiet = !!(await ctx.db.prepare("SELECT 1 FROM feed WHERE chat_id = ? AND kind = 'status' AND json LIKE ?").bind(chatId, `%"id":"${run.id}-quiet"%`).first());
      lastRun = { id: run.id, status: run.status, at: (run as { finished_at?: string }).finished_at ?? run.created_at, quiet };
    }
  }
  return { ...s, timezone: row.timezone, budgetUsd: row.budget_usd, botId: row.solo_bot_id, routineId: row.id, upcoming: view(row).upcoming, lastRun, ...base };
}

export async function setHeartbeat(ctx: Ctx, chatId: string, s: HeartbeatSettings) {
  if (!HEARTBEAT_EVERY.includes(s.every)) bad(`every must be one of ${HEARTBEAT_EVERY.join(", ")}`);
  for (const h of [s.activeStart, s.activeEnd]) if (h != null && (!Number.isInteger(h) || h < 0 || h > 23)) bad("active hours are 0-23");
  if (s.budgetUsd != null && !(s.budgetUsd > 0 && s.budgetUsd <= 50)) bad("budget must be between 0 and 50");
  const existing = await ctx.db.prepare("SELECT id, last_run_id FROM routines WHERE chat_id = ? AND created_by = 'heartbeat'").bind(chatId).first<{ id: string; last_run_id: string | null }>();
  if (existing) await ctx.db.prepare("DELETE FROM routines WHERE id = ?").bind(existing.id).run();
  await rememberTimeZone(ctx, s.timezone);
  if (s.every === "off") {
    await ctx.db.prepare("DELETE FROM kv WHERE key = ?").bind(`heartbeat:${chatId}`).run();
    await audit(ctx.db, { actor: "app", action: "heartbeat.off", target: chatId });
    return getHeartbeat(ctx, chatId);
  }
  const tz = s.timezone || (await userTimeZone(ctx));
  const { id } = await createRoutine(
    ctx,
    { chatId, botId: s.botId ?? undefined, name: "Heartbeat", cron: heartbeatCron(chatId, s), timezone: tz, prompt: HEARTBEAT_PROMPT, budgetUsd: s.budgetUsd ?? 0.5, continueThread: true },
    { createdBy: "heartbeat" },
  );
  // keep the thread going across settings changes
  if (existing?.last_run_id) await ctx.db.prepare("UPDATE routines SET last_run_id = ? WHERE id = ?").bind(existing.last_run_id, id).run();
  const meta = { every: s.every, activeStart: s.activeStart ?? null, activeEnd: s.activeEnd ?? null };
  await ctx.db.prepare("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value").bind(`heartbeat:${chatId}`, JSON.stringify(meta)).run();
  await audit(ctx.db, { actor: "app", action: "heartbeat.set", target: chatId, detail: meta });
  return getHeartbeat(ctx, chatId);
}

/** Start the clock: routines every minute, the nightly dream and memory tidy-up at 04:17 server time. */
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
      // dream first (the day's runs become lessons), then tidy the stores those lessons landed in
      ctx.defer(
        (async () => {
          if (!(await isHalted(ctx)) && !noModel(ctx.env)) console.log(`nightly review for ${await nightly(ctx).catch(() => 0)} chats`);
          console.log(`consolidated ${await consolidateAll(ctx)} memory changes`);
        })(),
      );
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
