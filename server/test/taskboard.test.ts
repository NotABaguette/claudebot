import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { activeIds, setRunQuery } from "../src/agents.ts";
import { type LaneTransport, type ModelReply, type Msg, setLaneTransport } from "../src/chatlane.ts";
import { taskTools } from "../src/forgetools.ts";
import { handle } from "../src/index.ts";
import { QUIET_REPLY } from "../src/prompts.ts";
import { checkTransition, createTask, findCovering, overlap, recoverTasks, resumeBrief, starterBody, statusLineOf, updateTask } from "../src/taskboard.ts";
import { type Todo, getTodo, runEndedFor, updateTodo } from "../src/todos.ts";
import { type Harness, jsonReply, makeHarness, req, until } from "./helpers.ts";

/** The team's task board (taskboard.ts): the status rules, covering requests, workers, and resuming from the body. */

let h: Harness;
const call = async (method: string, path: string, body?: unknown) => {
  const r = await handle(req(method, path, body), h.ctx);
  return { status: r.status, body: (await r.json().catch(() => null)) as any };
};

beforeEach(async () => {
  h = makeHarness({ approvalTimeoutMs: 5000 });
  (h.ctx.client as any).messages.create = async () => jsonReply({ memory_ops: [], skill_ops: [] });
  await call("PUT", "/bots/lead", { id: "lead", name: "Lead", role: "Coordinates", mode: "fast" });
  await call("PUT", "/bots/eng", { id: "eng", name: "Engineer", role: "Writes code", mode: "fast" });
  await call("PUT", "/chats/c1", { id: "c1", title: "Launch", botIds: ["lead", "eng"], leadId: "lead", talk: "lead" });
  await call("PUT", "/chats/c2", { id: "c2", title: "Solo", botIds: ["eng"] });
});
afterEach(async () => {
  for (const a of agent) a.release();
  setLaneTransport(null);
  await h.settle();
  await until(() => activeIds().length === 0);
  await h.settle();
});

type Body = Record<string, any>;
const text = (t: string): ModelReply => ({ message: { role: "assistant", content: [{ type: "text", text: t }] } as Msg, stopReason: "end_turn", model: "m", inputTokens: 1, outputTokens: 1 });
let toolN = 0;
const tool = (name: string, input: Record<string, unknown>): ModelReply => ({ message: { role: "assistant", content: [{ type: "tool_use", id: `toolu_bp${++toolN}`, name, input }] } as Msg, stopReason: "tool_use", model: "m", inputTokens: 1, outputTokens: 1 });
const last = (b: Body) => JSON.stringify(b.messages.at(-1));
const all = (b: Body) => JSON.stringify(b.messages);

/** A chat model that answers from a script, one reply for each request it gets. */
function script(...replies: (ModelReply | ((b: Body) => ModelReply))[]): Body[] {
  const bodies: Body[] = [];
  const transport: LaneTransport = async (_ctx, body, onText) => {
    bodies.push(JSON.parse(JSON.stringify(body)));
    const next = replies[bodies.length - 1] ?? text("ok");
    const reply = typeof next === "function" ? next(body) : next;
    for (const b of reply.message.content as { type: string; text?: string }[]) if (b.type === "text") onText(b.text ?? "");
    return reply;
  };
  setLaneTransport(transport);
  return bodies;
}

let agent: { prompt: string; options: any; release: (report?: string) => void }[] = [];
function runs(auto?: (prompt: string) => string | undefined, ending: { subtype: string } = { subtype: "success" }) {
  agent = [];
  setRunQuery(((args: { prompt: string; options: any }) => {
    let release!: (report?: string) => void;
    const gate = new Promise<string | undefined>((r) => (release = r));
    const n = agent.push({ prompt: args.prompt, options: args.options, release });
    const ready = auto?.(args.prompt);
    if (ready !== undefined) release(ready);
    return (async function* () {
      yield { type: "system", subtype: "init", session_id: `sess-${n}`, uuid: `i${Math.random()}` };
      const aborted = new Promise<undefined>((r) => args.options.abortController.signal.addEventListener("abort", () => r(undefined), { once: true }));
      const report = (await Promise.race([gate, aborted])) ?? "STATUS: done\nAll found.";
      if (args.options.abortController.signal.aborted) throw new Error("aborted");
      yield { type: "assistant", uuid: `b${Math.random()}`, session_id: `sess-${n}`, parent_tool_use_id: null, message: { content: [{ type: "text", text: report }] } };
      yield { type: "result", subtype: ending.subtype, uuid: `r${Math.random()}`, session_id: `sess-${n}`, total_cost_usd: 0.01, result: report };
    })();
  }) as never);
}

let n = 0;
const send = async (chat: string, message: string) => expect((await call("POST", `/chats/${chat}/messages`, { clientId: `bp-${++n}-${Math.random().toString(36).slice(2)}`, text: message })).status).toBe(202);
const busy = async () => activeIds().length > 0 || (await call("GET", "/chats")).body.some((c: any) => c.busy);
async function idle() {
  for (let calm = 0; calm < 3; ) {
    await h.settle();
    calm = (await busy()) ? 0 : calm + 1;
    await new Promise((r) => setTimeout(r, 5));
  }
}
const _todos = async (chat = "c1") => (await call("GET", `/chats/${chat}/todos?all=1`)).body as { n: number; title: string; status: string; note: string | null; owner: string | null; runId: string | null; createdBy: string }[];
const tasks = async (chat = "c1") => (await call("GET", `/chats/${chat}/tasks?closed=20`)).body as Todo[];
const ask = (q: string) => ({ question: q, options: ["Use the October numbers", "Wait for November"], recommended: 0 });

describe("status rules", () => {
  it("keeps done done for bots, and lets only the human reopen", () => {
    expect(checkTransition("in_progress", "done", "bot")).toBeNull();
    expect(checkTransition("done", "in_progress", "bot")).toContain("stays done");
    expect(checkTransition("done", "queued", "server")).toContain("stays done");
    expect(checkTransition("done", "queued", "human")).toBeNull();
    expect(checkTransition("done", "in_progress", "human")).toContain("starts again in queued");
    expect(checkTransition("canceled", "queued", "bot")).toContain("Only the human");
    expect(checkTransition("canceled", "queued", "human")).toBeNull();
  });

  it("sends a waiting task back to queued only with what will wake it", () => {
    expect(checkTransition("in_progress", "queued", "bot")).toContain("wake");
    expect(checkTransition("in_progress", "queued", "bot", { wake: "ok" })).toContain("wake");
    expect(checkTransition("in_progress", "queued", "bot", { wake: "Ali's reply with the November invoice" })).toBeNull();
    expect(checkTransition("in_progress", "queued", "human")).toBeNull();
  });

  it("puts a task up for review only with a multiple-choice question and one recommended option", () => {
    expect(checkTransition("in_progress", "for_review", "bot")).toContain("question");
    expect(checkTransition("in_progress", "for_review", "bot", { question: { question: "Which?", options: ["A"], recommended: 0 } })).toContain("2 to 4");
    expect(checkTransition("in_progress", "for_review", "bot", { question: { question: "Which?", options: ["A", "B", "C", "D", "E"], recommended: 0 } })).toContain("2 to 4");
    expect(checkTransition("in_progress", "for_review", "bot", { question: { question: "Which?", options: ["A", "B"], recommended: 2 } })).toContain("recommended");
    expect(checkTransition("in_progress", "for_review", "bot", { question: ask("Which month?") })).toBeNull();
    expect(checkTransition("queued", "sideways" as never, "human")).toContain("stage is one of");
  });

  it("reads line 1 of the body as the status", () => {
    expect(statusLineOf("Drafting the sheet\n## Goal\nx")).toBe("Drafting the sheet");
    expect(() => statusLineOf("\n## Goal")).toThrow(/Line 1/);
    expect(() => statusLineOf("x".repeat(200))).toThrow(/one-line status/);
    expect(starterBody("Q3 sheet", "Update it").split("\n")[0]).toBe("Queued: not started yet.");
  });
});

describe("covering a request", () => {
  const t = (n: number, title: string, stage: Todo["stage"], closedDaysAgo?: number): Todo =>
    ({ n, title, stage, status: stage === "done" ? "done" : stage === "canceled" ? "dropped" : stage === "for_review" ? "waiting" : "open", closedAt: closedDaysAgo === undefined ? null : new Date(Date.now() - closedDaysAgo * 86_400_000).toISOString(), body: "x", statusLine: null }) as Todo;

  it("finds the open task that already covers it, then a recent done one, never an old or canceled one", () => {
    expect(overlap("Update the Q3 sales sheet", "Q3 sales sheet updated")).toBeGreaterThanOrEqual(0.6);
    expect(overlap("Book flights to Tokyo", "Q3 sales sheet updated")).toBe(0);
    const board = [t(1, "Q3 sales sheet updated", "in_progress"), t(2, "Supplier contract reviewed", "done", 2), t(3, "Logo redesigned", "done", 30), t(4, "Office lease renewed", "canceled", 1)];
    expect(findCovering(board, "please update the q3 sales sheet with october")?.n).toBe(1);
    expect(findCovering(board, "review the supplier contract again")?.n).toBe(2);
    expect(findCovering(board, "the logo needs a redesign")).toBeNull();
    expect(findCovering(board, "renew the office lease")).toBeNull();
    // an open task wins over a done one that matches as well
    expect(findCovering([t(5, "Supplier contract reviewed", "done", 1), t(6, "Supplier contract reviewed by legal", "queued")], "supplier contract reviewed")?.n).toBe(6);
  });
});

describe("the board", () => {
  it("continues an existing task instead of opening a duplicate, and follows up a done one only when asked", async () => {
    const a = await call("POST", "/chats/c1/tasks", { title: "Q3 sales sheet updated", goal: "Add October sales to the Q3 sheet" });
    expect(a.status).toBe(201);
    expect(a.body.task).toMatchObject({ n: 1, stage: "queued", statusLine: "Queued: not started yet.", status: "open" });
    const again = await call("POST", "/chats/c1/tasks", { title: "Update the Q3 sales sheet" });
    expect(again.status).toBe(200);
    expect(again.body).toMatchObject({ created: false, task: { n: 1 } });
    expect(await tasks()).toHaveLength(1);

    expect((await call("PATCH", "/chats/c1/tasks/1", { stage: "done", statusLine: "Done: October added, totals checked" })).body).toMatchObject({ stage: "done", status: "done", statusLine: "Done: October added, totals checked" });
    const covered = await call("POST", "/chats/c1/tasks", { title: "Q3 sales sheet updated" });
    expect(covered.body).toMatchObject({ created: false, coveredByDone: { n: 1 } });
    const follow = await call("POST", "/chats/c1/tasks", { title: "Q3 sales sheet updated", followUp: true });
    expect(follow.status).toBe(201);
    expect(follow.body.task.body).toContain("Follows up #1");
    // the board lists tasks only, not plain to-do items
    await call("POST", "/chats/c1/todos", { title: "Renew the domain" });
    expect((await tasks()).map((x) => x.n)).toEqual([2, 1]);
    expect((await call("GET", "/tasks")).body.map((x: Todo) => x.n)).toEqual([2]);
  });

  it("enforces the rules for bots, while the human can reopen", async () => {
    const { task } = await createTask(h.ctx, "c1", { title: "Supplier contract reviewed", by: "bot" });
    await updateTask(h.ctx, "c1", task.n, { stage: "in_progress" }, "bot", "bot:Lead");
    await expect(updateTask(h.ctx, "c1", task.n, { stage: "queued" }, "bot", "bot:Lead")).rejects.toThrow(/wake/);
    const waiting = await updateTask(h.ctx, "c1", task.n, { stage: "queued", wake: "the supplier's signed copy by email" }, "bot", "bot:Lead");
    expect(waiting).toMatchObject({ stage: "queued", status: "open", wake: "the supplier's signed copy by email" });
    await expect(updateTask(h.ctx, "c1", task.n, { stage: "for_review", question: { question: "Sign?", options: ["Yes"], recommended: 0 } }, "bot", "bot:Lead")).rejects.toThrow(/2 to 4/);
    const review = await updateTask(h.ctx, "c1", task.n, { stage: "for_review", question: ask("Accept clause 7 as is?") }, "bot", "bot:Lead");
    expect(review).toMatchObject({ stage: "for_review", status: "waiting", wake: null, question: { recommended: 0 } });
    // verify before saying done: a bot's done needs a "Verified:" line saying how it checked
    await expect(updateTask(h.ctx, "c1", task.n, { stage: "done", statusLine: "Done: reviewed, two changes sent" }, "bot", "bot:Lead")).rejects.toThrow(/Verified:/);
    const done = await updateTask(h.ctx, "c1", task.n, { stage: "done", statusLine: "Done: reviewed, two changes sent", note: "Verified: re-read the marked-up copy; both changes are in clause 7" }, "bot", "bot:Lead");
    expect(done).toMatchObject({ stage: "done", status: "done", question: null });
    await expect(updateTask(h.ctx, "c1", task.n, { note: "one more thing" }, "bot", "bot:Lead")).rejects.toThrow(/stays done/);
    await expect(updateTask(h.ctx, "c1", task.n, { stage: "in_progress" }, "bot", "bot:Lead")).rejects.toThrow(/stays done/);
    expect((await call("PATCH", `/chats/c1/tasks/${task.n}`, { stage: "in_progress" })).status).toBe(409);
    expect((await call("PATCH", `/chats/c1/tasks/${task.n}`, { stage: "queued" })).body).toMatchObject({ stage: "queued", status: "open" });
    expect((await call("PATCH", `/chats/c1/tasks/${task.n}`, { body: "  \n  " })).status).toBe(400);
  });

  it("moves a task when its worker ends: done when clean, canceled when stopped, queued to resume when it failed", async () => {
    const mk = async (title: string, runId: string) => {
      const { task } = await createTask(h.ctx, "c1", { title, by: "bot", force: true });
      return updateTodo(h.ctx, "c1", task.n, { runId, by: "test" });
    };
    const a = await mk("Prices table made", "run_a");
    const b = await mk("Invoices filed away", "run_b");
    const c = await mk("Report translated to Persian", "run_c");
    expect(a.stage).toBe("in_progress");
    expect((await runEndedFor(h.ctx, "run_a", "finished", { clean: true, stopped: false }))?.stage).toBe("done");
    expect((await runEndedFor(h.ctx, "run_b", "was stopped", { clean: false, stopped: true }))?.stage).toBe("canceled");
    const failed = await runEndedFor(h.ctx, "run_c", "failed", { clean: false, stopped: false });
    expect(failed).toMatchObject({ stage: "queued", status: "open", runId: null });
    expect(failed?.wake).toContain("resume it from the body");
    // a worker that put its task up for review keeps it there when it ends
    const d = await mk("Budget approved", "run_d");
    await updateTask(h.ctx, "c1", d.n, { stage: "for_review", question: ask("Which budget?") }, "bot", "bot:W");
    expect(await runEndedFor(h.ctx, "run_d", "finished", { clean: true, stopped: false })).toMatchObject({ stage: "for_review", runId: null });
    expect(b.n).toBeGreaterThan(a.n);
  });
});

describe("resuming", () => {
  it("puts a task whose worker a restart lost back in the queue, and resumes it from its body alone", async () => {
    const { task } = await createTask(h.ctx, "c1", { title: "Competitor prices table made", by: "bot" });
    const body = "Drafting: 3 of 5 competitors priced\n\n## Goal\nA table of five competitors' prices.\n\n## Findings\n- Acme $10 (acme.com, 2026-12-01)\n\n## Next steps\n- Price Globex and Initech.";
    await updateTask(h.ctx, "c1", task.n, { body }, "bot", "bot:W");
    await updateTodo(h.ctx, "c1", task.n, { runId: "run_gone", by: "test" });
    expect((await getTodo(h.ctx, "c1", task.n)).stage).toBe("in_progress");
    expect(await recoverTasks(h.ctx)).toBe(1);
    const after = await getTodo(h.ctx, "c1", task.n);
    expect(after).toMatchObject({ stage: "queued", runId: null, body, statusLine: "Drafting: 3 of 5 competitors priced" });
    expect(after.wake).toContain("restarted");
    expect(await recoverTasks(h.ctx)).toBe(0);
    const brief = resumeBrief(after);
    expect(brief).toContain("Task #1: Competitor prices table made");
    expect(brief).toContain(body);
    expect(brief).toContain("do not redo what its findings say is done");

    // a worker started on it gets that brief, and its tools work on the task it was started for
    runs();
    const started = await call("POST", "/chats/c1/tasks/1/start");
    expect(started.body.task).toMatchObject({ stage: "in_progress" });
    await until(() => agent.length === 1);
    expect(agent[0].prompt).toContain(body);
    const tools = taskTools(h.ctx, { runId: started.body.runId, chatId: "c1", botName: "Worker", botId: "lead" }) as any[];
    const use = async (name: string, args: Record<string, unknown>) => (await tools.find((t) => t.name === name).handler(args, {})).content[0].text as string;
    expect(await use("task_get", {})).toContain("Price Globex and Initech");
    expect(await use("task_update", { status_line: "Drafting: 5 of 5 priced, checking sources", note: "Globex $12, Initech $9" })).toContain("in_progress");
    expect(await use("task_post", { text: "All five competitors priced." })).toContain("Posted");
    expect(await use("task_update", { stage: "for_review", question: "Publish the table to the shared folder?", options: ["Publish it", "Keep it private"], recommended: 1 })).toContain("for_review");
    agent[0].release("STATUS: done\nWaiting on the user's choice.");
    await idle();
    const t = await getTodo(h.ctx, "c1", 1);
    expect(t).toMatchObject({ stage: "for_review", statusLine: "Drafting: 5 of 5 priced, checking sources" });
    expect(t.body).toContain("Globex $12, Initech $9");
    const thread = JSON.stringify((await call("GET", "/chats/c1/thread")).body);
    expect(thread).toContain("📌 #1 Competitor prices table made: All five competitors priced.");
    expect(thread).toContain("Publish it (recommended)");
  });
});

describe("the Lead", () => {
  it("turns a request into a task, starts its worker, and the task is done when the result reaches the chat", async () => {
    runs(() => "STATUS: done\nThe table is in /workspace/outputs/prices.md.");
    const bodies = script(
      tool("tasks", { action: "create", title: "Rice prices table made", goal: "This week's FOB rice prices with dated sources" }),
      tool("tasks", { action: "create", title: "Rice prices table", goal: "" }),
      tool("tasks", { action: "start", item: "1", who: "me" }),
      text("On it."),
      text(QUIET_REPLY),
    );
    await send("c1", "make me a table of this week's rice prices");
    await idle();
    expect(last(bodies[1])).toContain("Created #1 [queued] Rice prices table made");
    expect(last(bodies[2])).toContain("Already covered by #1");
    expect(last(bodies[3])).toContain("Started a worker on #1");
    expect(agent[0].prompt).toContain("Task #1: Rice prices table made");
    const [t] = await tasks();
    expect(t).toMatchObject({ n: 1, stage: "done", status: "done", createdBy: "bot" });
    expect(JSON.stringify(bodies[0].tools)).toContain('"name":"tasks"');
  });

  it("asks the human a multiple-choice question with the recommended option, and the task waits in for_review", async () => {
    await createTask(h.ctx, "c1", { title: "Q3 sales sheet updated", by: "bot" });
    script(tool("tasks", { action: "update", item: "1", stage: "for_review", question: "Which month's numbers go in?", options: ["October", "November"], recommended: 2 }), text("Asked."));
    await send("c1", "update the Q3 sheet");
    await idle();
    const t = (await tasks())[0];
    expect(t).toMatchObject({ stage: "for_review", question: { question: "Which month's numbers go in?", recommended: 1 } });
    const thread = (await call("GET", "/chats/c1/thread")).body;
    expect(JSON.stringify(thread)).toContain("November (recommended)");
    // the next reply opens with the task and its open question
    const next = script(text("Got it."));
    await send("c1", "November");
    await idle();
    expect(all(next[0])).toContain("stage for_review");
  });
});
