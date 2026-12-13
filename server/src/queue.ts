import { pushAll } from "./apns.ts";
import { abortRun, activeIds, emit, launchQueuedRun, settleInterrupted } from "./agents.ts";
import { audit } from "./audit.ts";
import type { Ctx } from "./context.ts";
import { addFeed, kvGet, kvSet, newId } from "./db.ts";
import { HttpError, nowIso } from "./http.ts";
import { launchLoop } from "./loops.ts";

/**
 * The runtime around background work (runs and loops):
 * - a queue: runs wait as "queued" and start by priority (you > events > schedules), up to maxConcurrentRuns
 * - durable: work interrupted by a restart or update goes back on the queue and resumes from its saved session
 * - a kill switch that stops everything and pauses schedules and triggers
 * - spend caps: when the meter says a cap is hit, running work stops (status "budget")
 */

export const PRIORITY = { interactive: 0, event: 1, scheduled: 2 } as const;
export type Priority = keyof typeof PRIORITY;

/** Restarts a run survives before it is marked failed. */
export const MAX_ATTEMPTS = 2;

export const RESTART_PROMPT =
  "The server restarted while you were working, so your last step may not have finished. Check the current state (files, command output) first, then continue the task where you left off. Don't redo work that is already done.";

export async function isHalted(ctx: Ctx): Promise<boolean> {
  return (await kvGet(ctx.db, "halted")) === "1";
}

/** Refuse new background work while the kill switch is on. */
export async function notHalted(ctx: Ctx): Promise<void> {
  if (await isHalted(ctx)) throw new HttpError(409, "Forge is stopped (kill switch). Resume it in Settings → Safety.");
}

let dispatching = false;
let again = false;

/** Start queued work while there is room. Safe to call any time, from anywhere. */
export async function dispatch(ctx: Ctx): Promise<void> {
  if (dispatching) {
    again = true;
    return;
  }
  dispatching = true;
  try {
    do {
      again = false;
      await dispatchOnce(ctx);
    } while (again);
  } finally {
    dispatching = false;
  }
}

async function dispatchOnce(ctx: Ctx): Promise<void> {
  if (await isHalted(ctx)) return;
  if (await ctx.meter.blocked()) return; // over a spend cap: queued work waits
  const { maxConcurrentRuns } = await ctx.meter.limits();
  const free = maxConcurrentRuns - activeIds().length;
  if (free <= 0) return;
  const rows = (
    await ctx.db.prepare("SELECT id, kind, chat_id FROM runs WHERE status = 'queued' ORDER BY priority, created_at LIMIT ?").bind(free).all<{ id: string; kind: string; chat_id: string }>()
  ).results;
  for (const r of rows) {
    const claimed = await ctx.db.prepare("UPDATE runs SET status = 'running' WHERE id = ? AND status = 'queued'").bind(r.id).run();
    if (!claimed.meta.changes) continue;
    // queued before its team went over its own daily budget: it doesn't start, and says why
    const overBudget = await ctx.meter.teamBlocked(r.chat_id);
    if (overBudget) {
      await settleInterrupted(ctx, r.id, "failed", overBudget);
      continue;
    }
    try {
      if (r.kind === "loop") await launchLoop(ctx, r.id);
      else await launchQueuedRun(ctx, r.id);
    } catch (e) {
      console.error("could not start queued run", r.id, e);
      await settleInterrupted(ctx, r.id, "failed", String((e as Error).message ?? e));
    }
  }
}

/**
 * On boot: work that was running when the server stopped goes back on the queue (it resumes from its session),
 * unless it has already been interrupted MAX_ATTEMPTS times.
 */
export async function requeueInterrupted(ctx: Ctx): Promise<{ requeued: number; failed: number }> {
  const rows = (
    await ctx.db.prepare("SELECT id, kind, attempts, input FROM runs WHERE status IN ('running', 'waiting')").all<{ id: string; kind: string; attempts: number; input: string | null }>()
  ).results;
  let requeued = 0;
  let failed = 0;
  for (const r of rows) {
    if (r.attempts >= MAX_ATTEMPTS) {
      await settleInterrupted(ctx, r.id, "failed", "Interrupted by server restarts too many times.");
      failed++;
      continue;
    }
    const input = { ...(r.input ? (JSON.parse(r.input) as Record<string, unknown>) : {}), restarted: true };
    await ctx.db
      .prepare("UPDATE runs SET status = 'queued', attempts = attempts + 1, input = ?, priority = MIN(priority, 1) WHERE id = ?")
      .bind(JSON.stringify(input), r.id)
      .run();
    await emit(ctx, r.id, { id: newId("rst"), kind: "status", status: "queued", text: "The server restarted; this picks up where it left off.", at: nowIso() });
    requeued++;
  }
  return { requeued, failed };
}

/** The kill switch: stop everything running or queued, and pause schedules and triggers until resumed. */
export interface StopReport {
  stopped: number;
  /** every run that was queued or running, with its title: what the owner is told was halted */
  runs: { id: string; title: string | null; was: "queued" | "running" }[];
  /** board tasks that had a worker: back to queued, saying they were stopped (resumable from their body) */
  tasks: { chatId: string; n: number; title: string }[];
  /** runs still winding down a moment after the abort (normally none) */
  stillRunning: string[];
}

/** "Stop means stop": halt every run, park the board's in-progress tasks, and report what was running. */
export async function stopAll(ctx: Ctx, actor = "app", reason = "Stopped with the kill switch."): Promise<StopReport> {
  await kvSet(ctx.db, "halted", "1");
  const runs: StopReport["runs"] = [];
  const titleOf = async (id: string) => (await ctx.db.prepare("SELECT title FROM runs WHERE id = ?").bind(id).first<{ title: string | null }>())?.title ?? null;
  const queued = (await ctx.db.prepare("SELECT id, title FROM runs WHERE status = 'queued'").all<{ id: string; title: string | null }>()).results;
  for (const r of queued) {
    await settleInterrupted(ctx, r.id, "stopped", reason);
    runs.push({ id: r.id, title: r.title, was: "queued" });
  }
  for (const id of activeIds()) {
    runs.push({ id, title: await titleOf(id), was: "running" });
    abortRun(id, "stopped");
  }
  const tasks: StopReport["tasks"] = [];
  const working = (await ctx.db.prepare("SELECT chat_id, n, title FROM todos WHERE stage = 'in_progress'").all<{ chat_id: string; n: number; title: string }>()).results;
  for (const t of working) {
    await ctx.db.prepare("UPDATE todos SET stage = 'queued', wake = ? WHERE chat_id = ? AND n = ? AND stage = 'in_progress'").bind("the owner stopped all work; start it again when they ask", t.chat_id, t.n).run();
    tasks.push({ chatId: t.chat_id, n: t.n, title: t.title });
  }
  await new Promise((r) => setTimeout(r, 50));
  const stillRunning = activeIds();
  await audit(ctx.db, { actor, action: "kill_switch.on", detail: { stopped: runs.length, tasks: tasks.length, stillRunning: stillRunning.length } });
  return { stopped: runs.length, runs, tasks, stillRunning };
}

export async function resumeAll(ctx: Ctx, actor = "app"): Promise<void> {
  await kvSet(ctx.db, "halted", "0");
  await audit(ctx.db, { actor, action: "kill_switch.off" });
  await dispatch(ctx);
}

/** Wire the runtime's listeners (called once by main.ts). */
export function installRuntime(ctx: Ctx): void {
  ctx.bus.on("spend-cap", (why: string) => void onSpendCap(ctx, why));
}

export async function onSpendCap(ctx: Ctx, why: string): Promise<void> {
  const running = activeIds();
  for (const id of running) abortRun(id, "budget");
  await addFeed(ctx.db, null, "notice", { id: newId("cap"), text: why, at: nowIso() });
  await audit(ctx.db, { actor: "system", action: "spend_cap", detail: { why, stopped: running.length } });
  await pushAll(ctx.env, ctx.db, { title: "Spend cap reached", body: running.length ? `${why} ${running.length} run(s) stopped.` : why }).catch(() => {});
}

