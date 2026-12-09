import { audit } from "./audit.ts";
import type { Ctx } from "./context.ts";
import { addFeed, newId } from "./db.ts";
import { bad, nowIso } from "./http.ts";
import { type FeedItem, getRun, runItems, transcriptOf } from "./agents.ts";
import { recordFeedback, runRetro } from "./learning.ts";
import { activeChats, getImprove, startPractice } from "./improve.ts";
import { startRun } from "./agents.ts";

/**
 * Outcomes arrive later than the run: the user says a result was good or bad, or GitHub reports
 * that the run's pull request was merged or closed. Each one is a signal for the Coach.
 * Dreaming: overnight the Coach reviews the day's runs together, looking for what repeats.
 */

export type OutcomeResult = "good" | "bad";
export interface Outcome {
  result: OutcomeResult;
  note?: string;
  source: "user" | "github";
  at: string;
  detail?: string;
}

export function parseOutcome(raw: string | null | undefined): Outcome | null {
  if (!raw) return null;
  try {
    return JSON.parse(raw) as Outcome;
  } catch {
    return null;
  }
}

/** Attach an outcome to a run and let the Coach learn from it. A user's verdict is never overwritten by GitHub's. */
export async function setOutcome(ctx: Ctx, runId: string, o: { result: OutcomeResult; note?: string; source?: Outcome["source"]; detail?: string }): Promise<Outcome | null> {
  if (o.result !== "good" && o.result !== "bad") bad("result must be good or bad");
  const run = await getRun(ctx, runId);
  const source = o.source ?? "user";
  const prev = parseOutcome(run.outcome);
  if (source === "github" && prev?.source === "user") return prev;
  const outcome: Outcome = { result: o.result, note: o.note?.trim().slice(0, 2000) || undefined, source, at: nowIso(), detail: o.detail };
  await ctx.db.prepare("UPDATE runs SET outcome = ? WHERE id = ?").bind(JSON.stringify(outcome), runId).run();
  await audit(ctx.db, { actor: source === "user" ? "app" : "github", action: "run.outcome", target: runId, detail: { result: o.result }, runId });
  await addFeed(ctx.db, run.chat_id, "outcome", { runId, id: `${runId}-outcome`, outcome });
  // the verdict also counts for every skill the run opened (and puts back a skill version that does worse)
  await recordFeedback(ctx, { messageId: runId, chatId: run.chat_id, rating: o.result === "good" ? 1 : -1 }).catch((e) => console.warn("outcome not counted for skills", e));

  const transcript = transcriptOf(await runItems(ctx, runId));
  if (transcript) {
    const signals =
      `Outcome of the run "${run.title ?? runId}", reported ${source === "user" ? "by the user" : `by GitHub${o.detail ? ` (${o.detail})` : ""}`}: ${o.result.toUpperCase()}.` +
      (outcome.note ? ` Their note: ${outcome.note}` : "") +
      (o.result === "bad"
        ? " Find what went wrong and record how to avoid it next time (a memory, or a fix to the skill that was used)."
        : " Record what made it work only if it is a reusable approach not already captured.");
    ctx.defer(runRetro(ctx, { chatId: run.chat_id, transcript, signals, source: "outcome" }).then(() => undefined));
  }
  return outcome;
}

/**
 * GitHub tells us a pull request closed. If its branch came from a Forge run (forge/...), the run
 * that mentions the branch gets the outcome: merged is good, closed without merging is bad.
 */
export async function outcomeFromPullRequest(ctx: Ctx, chatId: string, payload: unknown): Promise<string | null> {
  const p = payload as { action?: string; pull_request?: { merged?: boolean; html_url?: string; head?: { ref?: string } } } | null;
  if (!p || p.action !== "closed" || !p.pull_request) return null;
  const ref = p.pull_request.head?.ref ?? "";
  if (!/^forge\/[\w.\-/]+$/.test(ref)) return null;
  const run = await ctx.db
    .prepare(
      "SELECT r.id FROM runs r WHERE r.chat_id = ? AND EXISTS (SELECT 1 FROM run_events e WHERE e.run_id = r.id AND instr(e.json, ?) > 0) ORDER BY r.created_at DESC LIMIT 1",
    )
    .bind(chatId, ref)
    .first<{ id: string }>();
  if (!run) return null;
  const merged = !!p.pull_request.merged;
  await setOutcome(ctx, run.id, { result: merged ? "good" : "bad", source: "github", detail: `pull request ${merged ? "merged" : "closed without merging"}: ${ref}` });
  return run.id;
}

// ---------- dreaming ----------

const DREAM_LIMIT = 20_000;

export const DREAM_SIGNALS =
  "Nightly review of everything this team did in the last day, with each run's status and outcome. Look across the runs, not at one: " +
  "mistakes that repeat, steps that were slow or wasted, approaches that worked, and facts about the user or project that kept coming up. " +
  "Record only lessons that will change how the next task goes: a memory, or a new or improved skill. Merge with what is already there; " +
  "fix memories the day proved wrong. Propose nothing if the day taught nothing new.";

function runDigest(run: { id: string; title: string | null; status: string; outcome: string | null; score: number | null }, items: FeedItem[], room: number): string {
  const o = parseOutcome(run.outcome);
  const head = `## ${run.title ?? run.id} (${run.status}${o ? `, outcome ${o.result}${o.note ? `: ${o.note}` : ""}` : ""}${run.score != null ? `, score ${run.score}` : ""})`;
  const steps = items.filter((i) => i.kind === "activity").map((i) => `- ${i.bot ?? ""}: ${i.text ?? ""}`).slice(-15).join("\n");
  let body = transcriptOf(items);
  if (steps) body += `\n\nSteps (last 15):\n${steps}`;
  if (body.length > room) body = body.slice(0, room) + "\n[trimmed]";
  return `${head}\n${body}`;
}

/** Start a practice session for one chat (improve.ts): a run on its machine, led by the team's Lead. */
export function practice(ctx: Ctx, chatId: string, o: { manual?: boolean; now?: Date } = {}) {
  return startPractice(ctx, chatId, (i) => startRun(ctx, { chatId: i.chatId, botId: i.botId, prompt: i.prompt, budgetUsd: i.budgetUsd }, "improve", "Practice session"), o);
}

/**
 * Overnight, by the user's setting: a practice session for every team that did something today, or the lighter
 * Coach review of the day's runs, or nothing. Returns how many teams were reviewed.
 */
export async function nightly(ctx: Ctx, now = new Date()): Promise<number> {
  const { mode } = await getImprove(ctx);
  if (mode === "off") return 0;
  if (mode === "coach") return dream(ctx, now);
  let n = 0;
  for (const chatId of await activeChats(ctx, now)) {
    try {
      if ((await practice(ctx, chatId, { now })).runId) n++;
    } catch (e) {
      console.warn("practice session not started", chatId, e);
    }
  }
  return n;
}

/** Overnight: each chat's team reviews the day's runs together. Returns how many chats dreamed. */
export async function dream(ctx: Ctx, now = new Date()): Promise<number> {
  const since = new Date(now.getTime() - 86_400_000).toISOString();
  const rows = (
    await ctx.db
      .prepare("SELECT id, chat_id, title, status, outcome, score FROM runs WHERE finished_at IS NOT NULL AND finished_at > ? AND status != 'stopped' ORDER BY finished_at")
      .bind(since)
      .all<{ id: string; chat_id: string; title: string | null; status: string; outcome: string | null; score: number | null }>()
  ).results;
  const byChat = new Map<string, typeof rows>();
  for (const r of rows) byChat.set(r.chat_id, [...(byChat.get(r.chat_id) ?? []), r]);
  let dreamed = 0;
  for (const [chatId, runs] of byChat) {
    const room = Math.floor(DREAM_LIMIT / runs.length);
    const parts: string[] = [];
    for (const r of runs) {
      const items = await runItems(ctx, r.id);
      if (items.some((i) => i.kind === "message" && i.text?.trim() === "HEARTBEAT_OK")) continue; // quiet beats teach nothing
      parts.push(runDigest(r, items, room));
    }
    if (!parts.length) continue;
    try {
      const learned = await runRetro(ctx, { chatId, transcript: parts.join("\n\n"), signals: DREAM_SIGNALS, source: "dream" });
      const kept = learned.filter((l) => l.status !== "rejected" && l.status !== "forgotten").length;
      const n = parts.length;
      const text = `🌙 Overnight the team reviewed ${n} run${n === 1 ? "" : "s"} from the last day${kept ? ` and learned ${kept} thing${kept === 1 ? "" : "s"} (see Learning)` : "; nothing new to keep"}.`;
      await addFeed(ctx.db, chatId, "notice", { id: newId("dream"), text, at: nowIso() });
      dreamed++;
    } catch (e) {
      console.warn("dream failed", chatId, e);
    }
  }
  return dreamed;
}
