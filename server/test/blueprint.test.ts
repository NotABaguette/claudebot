import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { RUN_MAX_TURNS, activeIds, runMaxTurns, setRunQuery } from "../src/agents.ts";
import { type LaneTransport, type ModelReply, type Msg, displayText, setLaneTransport, workerBrief } from "../src/chatlane.ts";
import { handle } from "../src/index.ts";
import { QUIET_REPLY } from "../src/prompts.ts";
import { MAX_OPEN_TODOS } from "../src/todos.ts";
import { type Harness, jsonReply, makeHarness, req, until } from "./helpers.ts";

/**
 * The parts of the coordinator-and-workers design that are kept by the server rather than left to a prompt:
 * a list of open work, briefs a worker can finish, one call that stops everything, a cap on a worker's steps,
 * memory that can be searched, and one writer for each shared file.
 */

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
const startTask = (task: string, more: Record<string, unknown> = {}) => tool("start_background_task", { task, done_when: "every price has a dated source", inputs: "", out_of_scope: "", item: "", deliverable: false, who: "me", ...more });
const todo = (action: string, item: string, t = "", waiting = false) => tool("todo", { action, item, text: t, waiting_on_user: waiting });
const memory = (action: string, path: string, content = "", old = "") => tool("memory", { action, path, content, old });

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
const todos = async (chat = "c1") => (await call("GET", `/chats/${chat}/todos?all=1`)).body as { n: number; title: string; status: string; note: string | null; owner: string | null; runId: string | null; createdBy: string }[];
const today = () => new Date().toISOString().slice(0, 10);
const result = (b: Body) => JSON.stringify(b.messages.at(-1));

describe("open work", () => {
  it("puts every background task on the list, and closes the item when its run delivers", async () => {
    runs(() => "STATUS: done\nAll five prices found; the table is in /workspace/outputs/prices.md.");
    const bodies = script(startTask("Find this week's FOB prices for rice, wheat and sugar.", { inputs: "Sources: IGC and the Thai Rice Exporters Association", out_of_scope: "Do not email anyone." }), text("On it: I'll tell you when the prices are in."), text(QUIET_REPLY));
    await send("c1", "get me this week's prices");
    await idle();

    // the bot never mentioned the list: the server opened the item, and closed it when the report reached the chat
    const list = await todos();
    expect(list).toMatchObject([{ n: 1, title: "Find this week's FOB prices for rice, wheat and sugar.", status: "done", createdBy: "auto", owner: "lead" }]);
    expect(list[0].runId).toMatch(/^run_/);
    expect(result(bodies[1])).toContain("for #1");

    // the worker got a brief it can finish: the goal, exact inputs, how to know it is done, what to leave alone, when to stop
    expect(agent[0].prompt.startsWith("Find this week's FOB prices for rice, wheat and sugar.\n\nInputs (use these exact values):\nSources: IGC and the Thai Rice Exporters Association\n\nDone when:\nevery price has a dated source\n\nLeave alone:\nDo not email anyone.")).toBe(true);
    expect(agent[0].prompt).toContain("when the same step has failed three different ways");
    expect(agent[0].options.maxTurns).toBe(RUN_MAX_TURNS);
    // and the run is still called by what it is for
    expect((await call("GET", "/runs?chat=c1")).body[0].title).toBe("Find this week's FOB prices for rice, wheat and sugar.");

    // the server's own record of the day
    const log = h.file("team-c1", `log/${today()}.md`)!;
    expect(log).toMatch(/- \d\d:\d\d run_\w+ finished: Find this week's FOB prices for rice, wheat and sugar\./);
    expect(log).toContain("#1 done: Find this week's FOB prices for rice, wheat and sugar.");
  });

  it("keeps a promise in front of the bot until it is closed", async () => {
    const bodies = script(todo("add", "", "Send the sugar price when the source is back"), text("Noted: I'll send it."), text("Nothing new yet."), todo("close", "1", "Sugar is $410/t FOB Santos; sent to the user."), text("Sent."), text("All clear."));
    await send("c1", "the sugar source is down, send me the price later");
    await idle();
    expect(result(bodies[1])).toContain("Added #1");

    await send("c1", "anything new?");
    await idle();
    // a later reply starts with what is still owed, though nothing in that message mentions it
    expect(all(bodies[2])).toContain('[Open work in this chat, not delivered yet]: #1 \\"Send the sugar price when the source is back\\" (yours)');

    await send("c1", "the source is back");
    await idle();
    expect(await todos()).toMatchObject([{ n: 1, status: "done", note: "Sugar is $410/t FOB Santos; sent to the user." }]);
    await send("c1", "thanks");
    await idle();
    expect(last(bodies[5])).not.toContain("[Open work");

    // a teammate sees whose it is
    script(todo("add", "", "Review the landing page", true), text("Waiting on you."), text("Hello."));
    await send("c1", "remind me to review the page");
    await idle();
    const teammate = script(text("Hi."));
    await send("c1", "@Engineer hello");
    await idle();
    expect(all(teammate[0])).toContain('#2 \\"Review the landing page\\" (Lead\'s; waiting on the user)');
  });

  it("leaves an item open when its run did not finish the job, and says so to the bot that owns it", async () => {
    runs(() => "STATUS: partial\nTwo of three found; the sugar source was down.");
    const bodies = script(todo("add", "", "Weekly prices for the shortlist"), startTask("Find this week's prices.", { item: "1" }), text("On it."), text("Two of three are in. I'll retry sugar tomorrow."));
    await send("c1", "weekly prices please");
    await idle();

    const [item] = await todos();
    expect(item).toMatchObject({ n: 1, status: "open", createdBy: "bot" });
    expect(item.note).toMatch(/^its run run_\w+ finished, reporting partial$/);
    expect(bodies).toHaveLength(4);
    // the woken bot is told which promise this was for, and sees it on the list
    expect(all(bodies[3])).toContain('#1 (\\"Weekly prices for the shortlist\\") on the list of open work, which is still open');
    expect(all(bodies[3])).toContain("[Open work in this chat, not delivered yet]: #1");

    // a brief with no way to tell it is done never starts a run
    const refused = script(startTask("Do the thing.", { done_when: "" }), text("I need to say what done means."));
    await send("c1", "do the thing");
    await idle();
    expect(result(refused[1])).toContain("Say what done looks like");
    expect((await call("GET", "/runs?chat=c1")).body).toHaveLength(1);
  });

  it("stops everything in one call when the bot decides to", async () => {
    runs();
    const bodies = script(startTask("Job A"), startTask("Job B"), text("Both started."), tool("background_tasks", { action: "stop_all", run: "", message: "" }), text("Stopped both."));
    await send("c1", "start both jobs");
    await until(() => bodies.length === 3);
    await send("c1", "actually we won't need either of those any more");
    await idle();

    expect(result(bodies[4])).toContain("Stopping 2 runs");
    expect(((await call("GET", "/runs?chat=c1")).body as { status: string }[]).map((r) => r.status)).toEqual(["stopped", "stopped"]);
    // the items made for those runs go with them; nobody is woken for work the user stopped
    expect((await todos()).map((t) => [t.status, t.note])).toEqual([["dropped", "its run was stopped"], ["dropped", "its run was stopped"]]);
    expect(bodies).toHaveLength(5);
  });

  it("stops everything itself when the user just says stop", async () => {
    runs();
    const bodies = script(startTask("Job A"), startTask("Job B"), text("Both started."), text("Stopped both jobs."));
    await send("c1", "start both jobs");
    await until(() => bodies.length === 3);
    await send("c1", "Stop everything.");
    await idle();

    // the runs were ended by the server before the bot read the message; the bot is told, and only reports it
    expect(((await call("GET", "/runs?chat=c1")).body as { status: string }[]).map((r) => r.status)).toEqual(["stopped", "stopped"]);
    expect(bodies).toHaveLength(4);
    expect(last(bodies[3])).toContain("[Stopped]: The user asked to stop. The server has already ended 2 background runs in this chat");
    expect(last(bodies[3])).toContain("Job A");
    expect(last(bodies[3])).toContain("Do not continue, restart or hand off that work.");
    const entries = (await call("GET", "/chats/c1/thread")).body.entries as { kind: string; text: string }[];
    expect(entries.filter((e) => e.kind === "bot").at(-1)!.text).toBe("Stopped both jobs.");
    // each run still leaves its own line saying it was stopped, and nobody is woken for it
    expect(entries.filter((e) => e.text.includes("Background run was stopped")).length).toBe(2);
  });

  it("is the user's list too", async () => {
    expect((await call("POST", "/chats/c1/todos", { title: "Renew the domain" })).status).toBe(201);
    expect(await todos()).toMatchObject([{ n: 1, title: "Renew the domain", status: "open", createdBy: "user", owner: null }]);
    const bodies = script(text("I see it."));
    await send("c1", "what's open?");
    await idle();
    expect(all(bodies[0])).toContain('#1 \\"Renew the domain\\" (the user\'s)');

    expect((await call("PATCH", "/chats/c1/todos/1", { status: "done", note: "renewed until 2028" })).body).toMatchObject({ status: "done", note: "renewed until 2028" });
    expect((await call("PATCH", "/chats/c1/todos/9", { status: "done" })).status).toBe(404);
    expect((await call("PATCH", "/chats/c1/todos/1", { status: "sideways" })).status).toBe(400);
    // a list nobody could read is not allowed to form
    for (let i = 0; i < MAX_OPEN_TODOS; i++) expect((await call("POST", "/chats/c1/todos", { title: `Thing ${i + 1}` })).status).toBe(201);
    const full = await call("POST", "/chats/c1/todos", { title: "One too many" });
    expect(full.status).toBe(400);
    expect(full.body.error).toContain(`${MAX_OPEN_TODOS} items are already open`);
  });
});

describe("workers", () => {
  it("are capped in steps as well as in money", async () => {
    expect(runMaxTurns({})).toBe(300);
    expect(runMaxTurns({ RUN_MAX_TURNS: "40" })).toBe(40);
    expect(runMaxTurns({ RUN_MAX_TURNS: "nonsense" })).toBe(300);
    expect(runMaxTurns({ RUN_MAX_TURNS: "1" })).toBe(300);

    // a run that uses up its steps ends as one that reached its limit, not as a failure
    runs(() => "Still going…", { subtype: "error_max_turns" });
    const started = await call("POST", "/runs", { chatId: "c2", prompt: "Tidy every file in the repository" });
    await idle();
    expect((await call("GET", `/runs/${started.body.runId}/brief`)).body.status).toBe("limit");
    expect((await call("GET", "/chats/c2/thread")).body.entries.at(-1).text).toContain("Background run reached its limit");
  });

  it("leave a reply that reads as separate remarks around a tool call", () => {
    const turn = {
      messages: [
        { role: "assistant", content: [{ type: "text", text: "Starting it now." }, { type: "tool_use", id: "t1", name: "start_background_task", input: {} }] },
        { role: "user", content: [{ type: "tool_result", tool_use_id: "t1", content: "Started." }] },
        { role: "assistant", content: [{ type: "text", text: "It's running: I'll report when it ends.\n" }] },
        { role: "assistant", content: [{ type: "text", text: "  " }] },
      ],
    };
    expect(displayText(turn as never)).toBe("Starting it now.\n\nIt's running: I'll report when it ends.");
    // said again after the tool call, or said again and continued: it is shown once
    const again = (a: string, b: string) => ({ messages: [{ role: "assistant", content: [{ type: "text", text: a }, { type: "tool_use", id: "t1", name: "x", input: {} }] }, { role: "user", content: [] }, { role: "assistant", content: [{ type: "text", text: b }] }] });
    expect(displayText(again("Stopped the run.", "Stopped the run.") as never)).toBe("Stopped the run.");
    expect(displayText(again("Stopped the run.", "Stopped the run. Nothing else is going.") as never)).toBe("Stopped the run. Nothing else is going.");
  });

  it("get a brief that says what done is", () => {
    expect(workerBrief({ task: "Fix the login bug.", doneWhen: "the login test passes" })).toBe("Fix the login bug.\n\nDone when:\nthe login test passes");
    expect(workerBrief({ task: " Fix it. ", doneWhen: "tests pass", inputs: "repo: /workspace/repo", outOfScope: "the billing code" })).toBe("Fix it.\n\nInputs (use these exact values):\nrepo: /workspace/repo\n\nDone when:\ntests pass\n\nLeave alone:\nthe billing code");
  });
});

describe("memory", () => {
  const LAYOUT = { shape: "lead_and_specialists", shape_name: "A lead and an engineer", why: "", flow: [], checks: [], state: [{ path: "plan.md", purpose: "The plan with status", owner: "Engineer", starts_as: "" }], heartbeat: "off", heartbeat_why: "", schedules: [], risks: [], alternatives: [], cost: "light", cost_why: "" };

  it("has one writer for each shared file the layout assigns, can be searched, and keeps the server's log out of reach", async () => {
    await call("PUT", "/chats/c1", { id: "c1", title: "Launch", botIds: ["lead", "eng"], leadId: "lead", layout: LAYOUT });
    await call("PUT", "/chats/c1/memory/file", { scope: "shared", path: "plan.md", content: "| task | status |\n| checkout bug | doing |" });
    await call("PUT", "/chats/c1/memory/file", { scope: "shared", path: "decisions.md", content: "- Launch moved to the 15th." });
    await call("POST", "/chats/c1/todos", { title: "Ship the landing page" });
    await call("PATCH", "/chats/c1/todos/1", { status: "done", note: "live at example.com" });

    const lead = script(
      memory("write", "shared/plan.md", "| task | status |\n| checkout bug | done |"),
      memory("write", "shared/decisions.md", "- Launch moved to the 15th.\n- Checkout ships first."),
      memory("search", "", "landing page"),
      memory("search", "shared", "CHECKOUT bug"),
      memory("search", "", "zeppelin"),
      memory("write", `shared/log/${today()}.md`, "- 00:00 nothing happened"),
      text("Done."),
    );
    await send("c1", "update the plan");
    await idle();
    // the plan is the Engineer's to write; a file nobody was given is anybody's
    expect(result(lead[1])).toContain("shared/plan.md is kept by Engineer");
    expect(result(lead[1])).toContain("is_error");
    expect(h.file("team-c1", "plan.md")).toContain("| checkout bug | doing |");
    expect(result(lead[2])).toContain("Updated shared/decisions.md");
    // search reaches the work log, which no turn carries
    expect(result(lead[3])).toMatch(new RegExp(`shared/log/${today()}\\.md:\\d+: - \\d\\d:\\d\\d #1 done: Ship the landing page — live at example\\.com`));
    expect(all(lead[0])).not.toContain("#1 done: Ship the landing page");
    expect(result(lead[4])).toContain("shared/plan.md:2: | checkout bug | doing |");
    expect(result(lead[4])).toContain("shared/decisions.md:2: - Checkout ships first.");
    expect(result(lead[5])).toContain('Nothing in memory mentions \\"zeppelin\\"');
    expect(result(lead[6])).toContain("the server's record of finished work");

    const eng = script(memory("edit", "shared/plan.md", "done", "doing"), text("Marked."));
    await send("c1", "@Engineer mark the checkout bug done");
    await idle();
    expect(result(eng[1])).toContain("Edited shared/plan.md");
    expect(h.file("team-c1", "plan.md")).toContain("| checkout bug | done |");
  });
});
