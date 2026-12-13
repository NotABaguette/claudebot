import type { Ctx } from "./context.ts";
import { HttpError, bad, nowIso } from "./http.ts";
import { rolePromptText } from "./roleprompts.ts";
import { type TaskQuestion, type TaskStage, TASK_STAGES, type Todo, addTodo, getTodo, listTodos, updateTodo } from "./todos.ts";

/**
 * The team's task board. It is the list of open work (todos.ts) with more to it, not a second task system: the
 * Lead turns a chat request into tasks (one per independent piece of work, each called by its outcome), a
 * background run (agents.ts, the same queue, spend caps and approvals as any run) works each one, and the body
 * of a task is everything needed to pick it up again, so any bot can resume it after a restart.
 *
 * Stages: queued -> in_progress -> done, with for_review (waiting on the human's approval or choice) and
 * canceled. The rules, enforced here for bots and the app alike:
 * - done stays done once the human has the result; only the human can reopen a done or canceled task (to queued);
 * - a task that waits on an outside event goes back to queued with a note of what will wake it;
 * - for_review needs a multiple-choice question (2 to 4 options, exactly one recommended);
 * - line 1 of the body is a one-line status the human sees.
 */

export type Actor = "bot" | "human" | "server";

export const MAX_BODY = 20_000;
export const MAX_STATUS_LINE = 160;
/** A finished task this recent still counts as covering a new request (it is followed up, not redone). */
export const RECENT_DAYS = 7;

export interface TransitionInput {
  wake?: string | null;
  question?: TaskQuestion | null;
  /** the body the task will have: a bot's done needs a "Verified:" line in it */
  body?: string | null;
}

/** A bot's done needs a body line saying how the result was checked ("Verify before saying done"). */
export const VERIFIED_LINE = /^\s*(?:[-*]\s*)?(?:\d{4}-\d\d-\d\dT[\d:]+Z\s+)?(?:\*\*)?Verified(?:\*\*)?:\s*\S.{6,}/im;

/** null when the move is allowed, otherwise why not (said to the bot or the app as is). */
export function checkTransition(from: TaskStage, to: TaskStage, by: Actor, p: TransitionInput = {}): string | null {
  if (!TASK_STAGES.includes(to)) return `stage is one of ${TASK_STAGES.join(", ")}`;
  if (from === to && to !== "queued" && to !== "for_review") return null;
  if (from === "done" || from === "canceled") {
    if (by !== "human") return from === "done" ? "This task is done: its result reached the human, and it stays done. Open a new task that follows it up instead." : "This task was canceled. Only the human can reopen it; open a new task if the work is wanted again.";
    if (to !== "queued" && to !== from) return "A reopened task starts again in queued.";
    return null;
  }
  if (to === "queued" && by === "bot" && (from === "in_progress" || from === "for_review" || from === "queued") && (p.wake ?? "").trim().length < 8)
    return "Back to queued needs wake: what outside event will wake this task (a reply from someone, a date, a file arriving), in one line.";
  if (to === "done" && by === "bot" && p.body !== undefined && !VERIFIED_LINE.test(p.body ?? ""))
    return "Before done, verify the result (open the file, re-check the totals, read the rendered page) and add a body line starting \"Verified:\" saying how you checked.";
  if (to === "for_review" && by !== "human") {
    const q = p.question;
    if (!q || !q.question?.trim()) return "for_review needs a question for the human, in one sentence.";
    if (!Array.isArray(q.options) || q.options.length < 2 || q.options.length > 4 || q.options.some((o) => !String(o).trim())) return "for_review needs 2 to 4 options, each written as the answer the human would give.";
    if (!Number.isInteger(q.recommended) || q.recommended < 0 || q.recommended >= q.options.length) return "Mark exactly one option as recommended (its number, starting at 1).";
  }
  return null;
}

/** The body's first line: the status the human sees. Refuses a body without one. */
export function statusLineOf(body: string): string {
  const first = body.split("\n")[0].trim();
  if (!first) throw new HttpError(400, "Line 1 of the body is the task's status, in one line the human can read; it is empty.");
  if (first.length > MAX_STATUS_LINE) throw new HttpError(400, `Line 1 of the body is a one-line status: keep it under ${MAX_STATUS_LINE} characters.`);
  return first;
}

function checkBody(body: string): string {
  const b = body.replace(/\r\n/g, "\n").trim();
  if (b.length > MAX_BODY) bad(`the body is longer than ${MAX_BODY} characters: keep it to what is needed to resume`);
  statusLineOf(b);
  return b;
}

/** A first body for a new task: status, goal and the sections a worker keeps. */
export function starterBody(title: string, goal: string): string {
  return ["Queued: not started yet.", "", "## Goal", goal.trim() || title, "", "## Plan", "", "## Decisions", "", "## Findings", "", "## Next steps", "- Start."].join("\n");
}

// ---------- does an existing task already cover this request? ----------

const STOP = new Set("the a an and or for to of in on at by with from into about this that these those please can could would will should make do does get put set new our your my me us it its is are be as then than also just some any all".split(" "));

export function words(s: string): Set<string> {
  return new Set(
    s
      .toLowerCase()
      .normalize("NFKC")
      .split(/[^\p{L}\p{N}]+/u)
      .filter((w) => w.length >= 3 && !STOP.has(w)),
  );
}

/** How much of the smaller set of words the two share: 1 when one says everything the other does. */
export function overlap(a: string, b: string): number {
  const A = words(a);
  const B = words(b);
  if (!A.size || !B.size) return 0;
  let shared = 0;
  for (const w of A) if (B.has(w)) shared++;
  return shared < 2 && Math.min(A.size, B.size) > 1 ? 0 : shared / Math.min(A.size, B.size);
}

export const COVER_THRESHOLD = 0.6;

/** The open task, or failing that the recently finished one, that best covers a request; null if none does. */
export function findCovering(tasks: Todo[], request: string, now = Date.now()): Todo | null {
  const recent = now - RECENT_DAYS * 86_400_000;
  let best: { t: Todo; score: number; open: boolean } | null = null;
  for (const t of tasks) {
    const open = t.status === "open" || t.status === "waiting";
    if (!open && !(t.stage === "done" && t.closedAt && Date.parse(t.closedAt) >= recent)) continue;
    const score = Math.max(overlap(request, t.title), t.statusLine ? overlap(request, `${t.title} ${t.statusLine}`) * 0.9 : 0);
    if (score < COVER_THRESHOLD) continue;
    if (!best || (open && !best.open) || (open === best.open && score > best.score)) best = { t, score, open };
  }
  return best?.t ?? null;
}

// ---------- create, update, list ----------

export interface CreateResult {
  task: Todo;
  /** false when an existing task already covered the request and is returned instead */
  created: boolean;
  /** set when the covering task is recently done: a new task follows it up only when asked to */
  coveredByDone?: Todo;
}

export async function createTask(ctx: Ctx, chatId: string, p: { title: string; goal?: string; body?: string; owner?: string; by: Todo["createdBy"]; followUp?: boolean; force?: boolean }): Promise<CreateResult> {
  const title = p.title.replace(/\s+/g, " ").trim();
  if (!title) bad("a task needs a short title: its outcome, like 'Q3 sales sheet updated'");
  if (!p.force) {
    const all = await listTodos(ctx, chatId, { closed: 30 });
    const cover = findCovering(all, `${title} ${p.goal ?? ""}`);
    if (cover && cover.stage !== "done") return { task: cover, created: false };
    if (cover && !p.followUp) return { task: cover, created: false, coveredByDone: cover };
    if (cover && p.followUp) {
      const body = checkBody(p.body ?? starterBody(title, `${p.goal ?? title}\n\nFollows up #${cover.n} ("${cover.title}"), which is done.`));
      return { task: await addTodo(ctx, chatId, { title, owner: p.owner, by: p.by, body }), created: true };
    }
  }
  const body = checkBody(p.body ?? starterBody(title, p.goal ?? ""));
  return { task: await addTodo(ctx, chatId, { title, owner: p.owner, by: p.by, body }), created: true };
}

export interface TaskPatch {
  stage?: TaskStage;
  body?: string;
  /** replaces only line 1 of the body */
  statusLine?: string;
  /** a line added under "## Findings" style notes at the end of the body */
  note?: string;
  wake?: string | null;
  question?: TaskQuestion | null;
  title?: string;
  runId?: string | null;
}

export async function updateTask(ctx: Ctx, chatId: string, n: number, p: TaskPatch, by: Actor, who: string): Promise<Todo> {
  const t = await getTodo(ctx, chatId, n);
  const to = p.stage ?? t.stage;
  let body = p.body !== undefined ? checkBody(p.body) : (t.body ?? starterBody(t.title, t.title));
  if (p.statusLine !== undefined) {
    const line = p.statusLine.replace(/\s+/g, " ").trim();
    body = checkBody([line, ...body.split("\n").slice(1)].join("\n"));
  }
  if (p.note?.trim()) body = checkBody(`${body}\n- ${nowIso().slice(0, 16)}Z ${p.note.replace(/\s+/g, " ").trim()}`);
  const why = p.stage ? checkTransition(t.stage, to, by, { wake: p.wake, question: p.question, body }) : t.stage === "done" || t.stage === "canceled" ? (by === "human" ? null : checkTransition(t.stage, t.stage === "done" ? "in_progress" : "queued", by)) : null;
  if (why) throw new HttpError(409, why);
  return updateTodo(ctx, chatId, n, {
    stage: p.stage,
    body,
    wake: p.wake !== undefined ? p.wake : undefined,
    question: p.question !== undefined ? p.question : undefined,
    title: p.title,
    runId: p.runId,
    note: p.statusLine ?? (p.stage ? statusLineOf(body) : undefined),
    by: who,
  });
}

/** The board: tasks only (items with a body), open first, then those finished recently. */
export async function listTasks(ctx: Ctx, chatId: string, o: { closed?: number } = {}): Promise<Todo[]> {
  return (await listTodos(ctx, chatId, { closed: o.closed ?? 20 })).filter((t) => t.body !== null);
}

/** Every team's open tasks, for a board across teams (the app's Tasks view). */
export async function allOpenTasks(ctx: Ctx): Promise<Todo[]> {
  const chats = (await ctx.db.prepare("SELECT DISTINCT chat_id FROM todos WHERE body IS NOT NULL AND status IN ('open', 'waiting')").all<{ chat_id: string }>()).results;
  const out: Todo[] = [];
  for (const c of chats) out.push(...(await listTasks(ctx, c.chat_id, { closed: 0 })));
  return out;
}

// ---------- workers ----------

/** What a worker run is told: the task's body is all it has, so the same brief resumes it after a restart. */
export function resumeBrief(t: Pick<Todo, "n" | "title" | "body">): string {
  // an integrity case's task gets the integrity reviewer's rules; any other task the worker's
  const role = /integrity:[A-Za-z0-9._-]+:/.test(t.body ?? "") ? "integrity-reviewer" : "worker";
  return [
    `Task #${t.n}: ${t.title}`,
    "",
    rolePromptText(null, role),
    "",
    "You are this task's worker. Its body below is its whole state, written so that anyone can pick it up from it alone: read it, carry on from its next steps, and do not redo what its findings say is done.",
    "",
    "--- task body ---",
    t.body ?? "",
    "--- end of body ---",
    "",
    "How to work it:",
    "- Keep the body current with task_update as you go: line 1 a one-line status the human can read, then the goal, plan, decisions, findings (with sources) and next steps, so the task can be resumed from it after a restart.",
    "- Post milestones and the result to the team chat with task_post: what was reached or found, never a narration of each step.",
    "- A decision only the human can make: task_update with stage for_review and a question with 2 to 4 options, one marked recommended, then finish.",
    "- Waiting on something outside (a reply, a date, a file): task_update with stage queued and wake saying what will wake it, then finish.",
    "- Before done, check the result itself (open the file, re-run the totals) and add a line to the body starting \"Verified:\" that says how. Then, once the result is posted to the chat: task_update with stage done, and finish with a short report.",
  ].join("\n");
}

/** What a verifier run is told: check the finished work against the task's success criteria, then pass or send back. */
export function verifyBrief(t: Pick<Todo, "n" | "title" | "body">): string {
  return [
    `Verify task #${t.n}: ${t.title}`,
    "",
    rolePromptText(null, "verifier"),
    "",
    "--- task body (its success criteria, findings and deliverables) ---",
    t.body ?? "",
    "--- end of body ---",
    "",
    "When you have checked every criterion:",
    "- All pass: task_update with a note starting \"Verified:\" (what you checked, with sources) and stage done.",
    "- Anything fails: task_update with stage queued, wake \"the worker fixes the verifier's notes\", and a note listing each failure (what, where, what right looks like). Do not fix it yourself.",
  ].join("\n");
}

/**
 * Start a worker for a task: through the run queue (startRun or POST /runs), so caps, approvals and the
 * per-chat limit apply. When there is no room, the task stays queued with what will wake it.
 */
export async function startWorker(ctx: Ctx, chatId: string, n: number, start: (prompt: string) => Promise<{ runId: string; status?: string }>, who: string): Promise<{ task: Todo; runId?: string; why?: string }> {
  const t = await getTodo(ctx, chatId, n);
  if (t.body === null) bad(`#${n} is not a task on the board`);
  if (t.stage === "done" || t.stage === "canceled") throw new HttpError(409, `#${n} is ${t.stage}; it is not started again`);
  if (t.runId && t.stage === "in_progress") {
    const live = await ctx.db.prepare("SELECT status FROM runs WHERE id = ?").bind(t.runId).first<{ status: string }>();
    if (live && ["queued", "running", "waiting"].includes(live.status)) return { task: t, runId: t.runId, why: "its worker is already going" };
  }
  try {
    const r = await start(resumeBrief(t));
    const line = r.status === "queued" ? "Queued for a worker: starts when a slot frees up." : "In progress: a worker is on it.";
    const body = [line, ...(t.body ?? "").split("\n").slice(1)].join("\n");
    return { task: await updateTodo(ctx, chatId, n, { stage: "in_progress", runId: r.runId, body, note: line, by: who }), runId: r.runId };
  } catch (e) {
    const why = (e as Error).message;
    if (e instanceof HttpError && (e.status === 409 || e.status === 429 || e.status === 503))
      return { task: await updateTodo(ctx, chatId, n, { stage: "queued", wake: `a free worker slot or budget (${why.slice(0, 160)})`, by: who }), why };
    throw e;
  }
}

/**
 * After a restart: a task still in progress whose run is gone (or ended without moving it) goes back to queued,
 * with a wake note, so the Lead (or the app) starts a fresh worker that resumes it from its body. Runs that the
 * queue restarts on its own keep their task.
 */
export async function recoverTasks(ctx: Ctx): Promise<number> {
  const rows = (await ctx.db.prepare("SELECT chat_id, n, run_id FROM todos WHERE body IS NOT NULL AND stage = 'in_progress'").all<{ chat_id: string; n: number; run_id: string | null }>()).results;
  let moved = 0;
  for (const r of rows) {
    const run = r.run_id ? await ctx.db.prepare("SELECT status FROM runs WHERE id = ?").bind(r.run_id).first<{ status: string }>() : null;
    if (run && ["queued", "running", "waiting"].includes(run.status)) continue;
    await updateTodo(ctx, r.chat_id, r.n, { stage: "queued", runId: null, wake: "the server restarted while it was in progress: start a worker to resume it from its body", note: "back in the queue after a restart", by: "server" });
    moved++;
  }
  return moved;
}

/** One line per task, for tools and Telegram. */
export function taskLine(t: Todo): string {
  const extra = t.stage === "queued" && t.wake ? ` (wakes when: ${t.wake})` : t.stage === "for_review" && t.question ? ` (asks: ${t.question.question})` : "";
  return `#${t.n} [${t.stage}] ${t.title}${t.statusLine ? ` — ${t.statusLine}` : ""}${extra}`;
}

/** A question as the options people tap, the recommended one marked. */
export function questionOptions(q: TaskQuestion): string[] {
  return q.options.map((o, i) => (i === q.recommended ? `${o} (recommended)` : o));
}
