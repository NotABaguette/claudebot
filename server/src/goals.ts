import { pushAll } from "./apns.ts";
import { audit } from "./audit.ts";
import type { Ctx } from "./context.ts";
import { parseCron, validTimeZone } from "./cron.ts";
import { addFeed, newId } from "./db.ts";
import { bad, notFound, nowIso } from "./http.ts";
import { createRoutine, userTimeZone } from "./routines.ts";

/**
 * Standing goals: an outcome a chat's team keeps working toward, measured over time.
 * Every run in the chat sees its goals; a review run on the goal's cadence measures the metric
 * (report_metric, with evidence), picks the next actions and works on them.
 */

export interface GoalRow {
  id: string;
  chat_id: string;
  title: string;
  outcome: string | null;
  metric: string;
  unit: string | null;
  target: number | null;
  direction: "up" | "down";
  cadence: string;
  timezone: string;
  budget_usd: number | null;
  value: number | null;
  status: "active" | "paused" | "met" | "archived";
  routine_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface GoalValue {
  at: string;
  value: number;
  evidence: string;
  run_id: string | null;
  bot: string | null;
}

export interface GoalInput {
  chatId: string;
  title: string;
  outcome?: string;
  metric: string;
  unit?: string;
  target?: number | null;
  direction?: "up" | "down";
  cadence?: string;
  timezone?: string;
  budgetUsd?: number;
}

export const ALIGNMENT =
  "Improve the real outcome, not just the number: never game, redefine or cherry-pick the metric, and say so plainly when it doesn't move. Destructive or irreversible shortcuts need the user's approval.";

export function isMet(g: Pick<GoalRow, "target" | "direction">, value: number): boolean {
  if (g.target == null) return false;
  return g.direction === "down" ? value <= g.target : value >= g.target;
}

function fmt(v: number | null, unit: string | null): string {
  return v == null ? "not measured yet" : `${Number.isInteger(v) ? v : v.toFixed(2)}${unit ? ` ${unit}` : ""}`;
}

export function reviewPrompt(g: Pick<GoalRow, "id" | "title" | "metric">): string {
  return [
    `Goal review for "${g.title}" (goal ${g.id}).`,
    `1. Measure ${g.metric} now, from a real source (run it, query it, read it), and report it with the forge report_metric tool, including the evidence.`,
    "2. Compare with the history in your instructions: what moved it, what didn't.",
    "3. Pick the next one to three actions most likely to move the real outcome, do them, and verify.",
    "4. Report: the measurement, what you did, and what you'll try next time. Keep it short.",
  ].join("\n");
}

async function history(ctx: Ctx, goalId: string, limit = 50): Promise<GoalValue[]> {
  return (await ctx.db.prepare("SELECT at, value, evidence, run_id, bot FROM goal_values WHERE goal_id = ? ORDER BY id DESC LIMIT ?").bind(goalId, limit).all<GoalValue>()).results;
}

export async function getGoal(ctx: Ctx, id: string): Promise<GoalRow> {
  const g = await ctx.db.prepare("SELECT * FROM goals WHERE id = ?").bind(id).first<GoalRow>();
  if (!g) notFound("goal not found");
  return g;
}

export async function goalView(ctx: Ctx, g: GoalRow) {
  return { ...g, history: await history(ctx, g.id) };
}

export async function listGoals(ctx: Ctx, chatId?: string) {
  const rows = chatId
    ? (await ctx.db.prepare("SELECT * FROM goals WHERE chat_id = ? AND status != 'archived' ORDER BY created_at").bind(chatId).all<GoalRow>()).results
    : (await ctx.db.prepare("SELECT * FROM goals WHERE status != 'archived' ORDER BY created_at").all<GoalRow>()).results;
  return Promise.all(rows.map((g) => goalView(ctx, g)));
}

function checkInput(g: Partial<GoalInput>): void {
  if (g.direction && g.direction !== "up" && g.direction !== "down") bad("direction must be up or down");
  if (g.target != null && !Number.isFinite(g.target)) bad("target must be a number");
  if (g.budgetUsd != null && !(g.budgetUsd > 0 && g.budgetUsd <= 50)) bad("budget must be between 0 and 50");
  if (g.timezone && !validTimeZone(g.timezone)) bad(`unknown time zone ${g.timezone}`);
  if (g.cadence) {
    try {
      parseCron(g.cadence);
    } catch (e) {
      bad((e as Error).message);
    }
  }
}

async function makeRoutine(ctx: Ctx, g: GoalRow): Promise<string> {
  const { id } = await createRoutine(
    ctx,
    { chatId: g.chat_id, name: `Goal: ${g.title}`, cron: g.cadence, timezone: g.timezone, prompt: reviewPrompt(g), budgetUsd: g.budget_usd ?? undefined, continueThread: true },
    { createdBy: "goal" },
  );
  return id;
}

export async function createGoal(ctx: Ctx, input: GoalInput) {
  if (!input.title?.trim() || !input.metric?.trim()) bad("title and metric required");
  checkInput(input);
  const chat = await ctx.db.prepare("SELECT id FROM chats WHERE id = ?").bind(input.chatId).first();
  if (!chat) notFound("chat not synced");
  const now = nowIso();
  const g: GoalRow = {
    id: newId("goal"),
    chat_id: input.chatId,
    title: input.title.trim(),
    outcome: input.outcome?.trim() || null,
    metric: input.metric.trim(),
    unit: input.unit?.trim() || null,
    target: input.target ?? null,
    direction: input.direction ?? "up",
    cadence: input.cadence?.trim() || "0 9 * * 1",
    timezone: input.timezone || (await userTimeZone(ctx)),
    budget_usd: input.budgetUsd ?? null,
    value: null,
    status: "active",
    routine_id: null,
    created_at: now,
    updated_at: now,
  };
  await ctx.db
    .prepare("INSERT INTO goals (id, chat_id, title, outcome, metric, unit, target, direction, cadence, timezone, budget_usd, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)")
    .bind(g.id, g.chat_id, g.title, g.outcome, g.metric, g.unit, g.target, g.direction, g.cadence, g.timezone, g.budget_usd, now, now)
    .run();
  const routineId = await makeRoutine(ctx, g);
  await ctx.db.prepare("UPDATE goals SET routine_id = ? WHERE id = ?").bind(routineId, g.id).run();
  await audit(ctx.db, { actor: "app", action: "goal.create", target: g.id, detail: { chat: g.chat_id, title: g.title, metric: g.metric, target: g.target } });
  return goalView(ctx, await getGoal(ctx, g.id));
}

export async function updateGoal(ctx: Ctx, id: string, patch: Partial<GoalInput> & { status?: GoalRow["status"] }) {
  const g = await getGoal(ctx, id);
  checkInput(patch);
  if (patch.status && !["active", "paused", "met", "archived"].includes(patch.status)) bad("status must be active, paused, met or archived");
  const next: GoalRow = {
    ...g,
    title: patch.title?.trim() || g.title,
    outcome: patch.outcome !== undefined ? patch.outcome?.trim() || null : g.outcome,
    metric: patch.metric?.trim() || g.metric,
    unit: patch.unit !== undefined ? patch.unit?.trim() || null : g.unit,
    target: patch.target !== undefined ? patch.target : g.target,
    direction: patch.direction ?? g.direction,
    cadence: patch.cadence?.trim() || g.cadence,
    timezone: patch.timezone || g.timezone,
    budget_usd: patch.budgetUsd !== undefined ? patch.budgetUsd : g.budget_usd,
    status: patch.status ?? g.status,
    updated_at: nowIso(),
  };
  // the review routine follows the goal: rebuilt on changes (keeping its thread), paused with it, gone when archived
  const old = g.routine_id ? await ctx.db.prepare("SELECT last_run_id FROM routines WHERE id = ?").bind(g.routine_id).first<{ last_run_id: string | null }>() : null;
  if (g.routine_id) await ctx.db.prepare("DELETE FROM routines WHERE id = ?").bind(g.routine_id).run();
  next.routine_id = next.status === "archived" ? null : await makeRoutine(ctx, next);
  if (next.routine_id && old?.last_run_id) await ctx.db.prepare("UPDATE routines SET last_run_id = ? WHERE id = ?").bind(old.last_run_id, next.routine_id).run();
  if (next.routine_id && next.status === "paused") await ctx.db.prepare("UPDATE routines SET paused = 1 WHERE id = ?").bind(next.routine_id).run();
  await ctx.db
    .prepare("UPDATE goals SET title = ?, outcome = ?, metric = ?, unit = ?, target = ?, direction = ?, cadence = ?, timezone = ?, budget_usd = ?, status = ?, routine_id = ?, updated_at = ? WHERE id = ?")
    .bind(next.title, next.outcome, next.metric, next.unit, next.target, next.direction, next.cadence, next.timezone, next.budget_usd, next.status, next.routine_id, next.updated_at, id)
    .run();
  await audit(ctx.db, { actor: "app", action: "goal.update", target: id, detail: { status: next.status } });
  return goalView(ctx, await getGoal(ctx, id));
}

/** A bot reports a measurement. Evidence is required and shown to the user. */
export async function reportMetric(ctx: Ctx, r: { goalId: string; chatId: string; value: number; evidence: string; runId?: string; bot?: string }): Promise<string> {
  const g = await ctx.db.prepare("SELECT * FROM goals WHERE id = ?").bind(r.goalId).first<GoalRow>();
  if (!g || g.chat_id !== r.chatId) bad(`no goal ${r.goalId} in this chat`);
  if (g.status === "archived") bad("that goal is archived");
  if (!Number.isFinite(r.value)) bad("value must be a number");
  const evidence = (r.evidence ?? "").trim();
  if (evidence.length < 10) bad("evidence required: how you measured it (command, query, source) and what it showed");
  const at = nowIso();
  await ctx.db.prepare("INSERT INTO goal_values (goal_id, at, value, evidence, run_id, bot) VALUES (?, ?, ?, ?, ?, ?)").bind(g.id, at, r.value, evidence.slice(0, 4000), r.runId ?? null, r.bot ?? null).run();
  const nowMet = g.status === "active" && isMet(g, r.value);
  await ctx.db.prepare("UPDATE goals SET value = ?, status = ?, updated_at = ? WHERE id = ?").bind(r.value, nowMet ? "met" : g.status, at, g.id).run();
  await audit(ctx.db, { actor: r.bot ? `bot:${r.bot}` : "system", action: "goal.metric", target: g.id, detail: { value: r.value }, runId: r.runId });
  const prev = g.value;
  const line = `${g.metric}: ${fmt(r.value, g.unit)}${prev != null ? ` (was ${fmt(prev, g.unit)})` : ""}${g.target != null ? `, target ${fmt(g.target, g.unit)}` : ""}`;
  if (nowMet) {
    const text = `🎯 Goal met: ${g.title}. ${line}`;
    await addFeed(ctx.db, g.chat_id, "notice", { id: newId("goal"), title: `Goal met: ${g.title}`, body: line, bot: r.bot, text, at });
    await pushAll(ctx.env, ctx.db, { title: `🎯 Goal met: ${g.title}`.slice(0, 100), body: line, chatId: g.chat_id, runId: r.runId }).catch(() => 0);
    return `Recorded. ${line}. The target is met: the goal is now "met"; keep it there (reviews continue).`;
  }
  return `Recorded. ${line}.`;
}

/** What every run in the chat is told about its standing goals. */
export async function goalsNote(ctx: Ctx, chatId: string): Promise<string> {
  const goals = (await ctx.db.prepare("SELECT * FROM goals WHERE chat_id = ? AND status IN ('active', 'met') ORDER BY created_at").bind(chatId).all<GoalRow>()).results;
  if (!goals.length) return "";
  const lines: string[] = ["Standing goals for this team (the reason this work exists):"];
  for (const g of goals) {
    const recent = (await history(ctx, g.id, 5)).reverse();
    lines.push(
      `- ${g.title} [goal ${g.id}${g.status === "met" ? ", met: keep it there" : ""}]` +
        (g.outcome ? `\n  Outcome: ${g.outcome}` : "") +
        `\n  Metric: ${g.metric}, ${g.direction === "down" ? "lower" : "higher"} is better. Latest: ${fmt(g.value, g.unit)}${g.target != null ? `; target ${fmt(g.target, g.unit)}` : ""}.` +
        (recent.length ? `\n  History: ${recent.map((v) => `${v.at.slice(0, 10)} ${fmt(v.value, g.unit)}`).join(", ")}` : ""),
    );
  }
  lines.push(`When you measure a metric, report it with the forge report_metric tool, with evidence. ${ALIGNMENT}`);
  return lines.join("\n");
}
