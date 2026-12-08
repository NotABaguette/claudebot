import { beforeEach, describe, expect, it } from "vitest";
import { setRunQuery } from "../src/agents.ts";
import { handle } from "../src/index.ts";
import { type Harness, jsonReply, makeHarness, req, sse } from "./helpers.ts";

let h: Harness;
const call = (r: Request) => handle(r, h.ctx);
const body = async (r: Response) => r.json() as Promise<any>;

beforeEach(() => {
  h = makeHarness({ approvalTimeoutMs: 400 });
});

async function syncTeam() {
  for (const b of [
    { id: "lead", name: "Lead", role: "Coordinates the team", mode: "build" },
    { id: "eng", name: "Engineer", role: "Writes code", mode: "build" },
  ]) {
    expect((await call(req("PUT", `/bots/${b.id}`, b))).status).toBe(200);
  }
  expect((await call(req("PUT", "/chats/c1", { id: "c1", title: "Launch", botIds: ["lead", "eng"], leadId: "lead", goal: "Ship v1" }))).status).toBe(200);
}

/** A worker: one scripted agent session per call. `during` runs while the worker "works". */
let seen: { prompt: string; options: any }[] = [];
function workers(during?: (n: number, prompt: string) => Promise<void>, cost = 0.12) {
  seen = [];
  setRunQuery(((args: { prompt: string; options: any }) => {
    seen.push(args);
    const n = seen.length;
    return (async function* () {
      yield { type: "assistant", uuid: `a${n}`, session_id: `sess-${n}`, parent_tool_use_id: null, message: { content: [{ type: "text", text: `working ${n}` }] } };
      if (during) await during(n, args.prompt);
      yield { type: "result", subtype: "success", uuid: `r${n}`, session_id: `sess-${n}`, total_cost_usd: cost, result: `Report ${n}: tests pass (npm test -> 12 passed)` };
    })();
  }) as never);
}

const checklist = (done: boolean[]) => done.map((d, i) => ({ item: `Criterion ${i + 1}`, done: d, evidence: d ? `seen in report` : "" }));
function master(o: { done?: boolean[]; achieved?: boolean; assign?: "team" | "bots"; directions?: { bot: string; task: string }[]; note?: string; assessment?: string } = {}) {
  return {
    ...jsonReply({
      assessment: o.assessment ?? "Plan: build, then verify.",
      checklist: checklist(o.done ?? [false, false]),
      achieved: o.achieved ?? false,
      assign: o.assign ?? "team",
      directions: o.directions ?? [{ bot: "team", task: "Build the API and run the tests" }],
      note: o.note ?? "",
    }),
    usage: { input_tokens: 10_000, output_tokens: 1_000 },
  };
}
const retro = () => jsonReply({ memory_ops: [], skill_ops: [] });
const masterCalls = () => h.calls.filter((c) => (c.args[0] as any).system?.startsWith("You are the Master"));

describe("loop mode", () => {
  it("plans a checklist, pushes chosen workers in parallel, steers, and stops when the goal is met", async () => {
    await syncTeam();
    let runId = "";
    workers(async (n) => {
      if (n === 1) expect((await call(req("POST", `/runs/${runId}/reply`, { text: "Use Postgres, not SQLite" }))).status).toBe(200);
    });
    h.messageReplies.push(
      master({ assign: "bots", directions: [{ bot: "Engineer", task: "Write the API" }, { bot: "lead", task: "Write the deploy script" }] }),
      master({ done: [true, false], assign: "bots", directions: [{ bot: "engineer", task: "Switch to Postgres and rerun the tests" }], note: "User wants Postgres", assessment: "API works; folding in Postgres." }),
      master({ done: [true, true], achieved: true, directions: [], assessment: "Both criteria verified." }),
      retro(),
    );
    ({ runId } = await body(await call(req("POST", "/loops", { chatId: "c1", goal: "Ship the API", maxLoops: 5, budgetUsd: 3 }))));
    expect(runId).toMatch(/^loop_/);
    await h.settle();

    // loop 1: two named workers, each as a solo session; loop 2: the Engineer again, resuming its session
    expect(seen).toHaveLength(3);
    const [w1, w2, w3] = seen;
    expect([w1.prompt, w2.prompt].join("\n")).toContain("Write the API");
    expect([w1.prompt, w2.prompt].join("\n")).toContain("Write the deploy script");
    expect(w1.prompt).toContain("loop 1 of 5");
    expect(w1.options.agents).toBeUndefined();
    expect(w1.options.maxBudgetUsd).toBeLessThanOrEqual(3);
    expect(w3.prompt).toContain("Switch to Postgres");
    expect(w3.prompt).toContain("User wants Postgres");
    const engSession = w1.prompt.includes("Write the API") ? "sess-1" : "sess-2";
    expect(w3.options.resume).toBe(engSession);

    // the Master saw the reports and the user's steer at its review
    const reviews = masterCalls();
    expect(reviews).toHaveLength(3);
    const review1 = (reviews[1].args[0] as any).messages[0].content as string;
    expect(review1).toContain("Use Postgres, not SQLite");
    expect(review1).toContain("tests pass");
    expect((reviews[0].args[0] as any).output_config.format.type).toBe("json_schema");

    const view = await body(await call(req("GET", `/loops/${runId}`)));
    expect(view).toMatchObject({ status: "done", loop: 2, maxLoops: 5, checklist: [{ item: "Criterion 1", done: true }, { item: "Criterion 2", done: true }] });
    // 3 worker sessions at $0.12 + 3 Master calls at 10k in / 1k out
    expect(view.spentUsd).toBeCloseTo(0.36 + 3 * 0.06, 4);

    const items = await sse(await call(req("GET", `/runs/${runId}/stream`)));
    const loops = items.filter((i) => i.kind === "loop").map((i) => `${i.loop.phase}${i.loop.n}`);
    expect(loops).toEqual(["plan0", "start1", "review1", "start2", "review2"]);
    expect(items.find((i) => i.kind === "message" && i.bot === "You")?.text).toBe("Use Postgres, not SQLite");
    expect(items.at(-1)).toMatchObject({ kind: "status", status: "done" });
    expect(items.filter((i) => i.kind === "loop").at(-1).loop.achieved).toBe(true);

    const feed = await body(await call(req("GET", "/feed")));
    expect(feed.filter((f: any) => f.kind === "loop").map((f: any) => f.data.loop.phase)).toEqual(["plan", "review", "review"]);
  });

  it("hands a loop to the whole team under its Lead", async () => {
    await syncTeam();
    workers();
    h.messageReplies.push(master(), master({ done: [true, true], achieved: true }), retro());
    await call(req("POST", "/loops", { chatId: "c1", goal: "Ship the API" }));
    await h.settle();
    expect(seen).toHaveLength(1);
    expect(seen[0].options.agents.engineer.prompt).toContain("Your name is Engineer");
    expect(seen[0].prompt).toContain("The Master's directions for the team this loop:\nBuild the API and run the tests");
  });

  it("stops at the loop cap, and resumes when loops are added", async () => {
    await syncTeam();
    workers();
    h.messageReplies.push(master(), master({ done: [true, false] }), retro());
    const { runId } = await body(await call(req("POST", "/loops", { chatId: "c1", goal: "Ship the API", maxLoops: 1 })));
    await h.settle();
    expect((await body(await call(req("GET", `/loops/${runId}`)))).status).toBe("limit");
    expect((await call(req("POST", `/loops/${runId}/resume`, {}))).status).toBe(400);

    h.messageReplies.push(master({ done: [true, true], achieved: true }), retro());
    expect((await call(req("POST", `/loops/${runId}/resume`, { extraLoops: 2 }))).status).toBe(200);
    await h.settle();
    expect(await body(await call(req("GET", `/loops/${runId}`)))).toMatchObject({ status: "done", loop: 2, maxLoops: 3 });
    expect(masterCalls()).toHaveLength(3); // the plan is kept on resume
  });

  it("stops at the dollar cap", async () => {
    await syncTeam();
    workers(undefined, 0.2);
    h.messageReplies.push(master(), master(), master(), master(), retro());
    const { runId } = await body(await call(req("POST", "/loops", { chatId: "c1", goal: "Ship the API", maxLoops: 10, budgetUsd: 0.6 })));
    await h.settle();
    const view = await body(await call(req("GET", `/loops/${runId}`)));
    expect(view.status).toBe("budget");
    expect(view.loop).toBeLessThan(10);
    for (const s of seen) expect(s.options.maxBudgetUsd).toBeLessThanOrEqual(0.6);
  });

  it("pauses after the current loop's review and picks up where it left off", async () => {
    await syncTeam();
    let runId = "";
    workers(async (n) => {
      if (n === 1) expect((await call(req("POST", `/loops/${runId}/pause`))).status).toBe(200);
    });
    h.messageReplies.push(master(), master({ done: [true, false], directions: [{ bot: "team", task: "Finish criterion 2" }] }));
    ({ runId } = await body(await call(req("POST", "/loops", { chatId: "c1", goal: "Ship the API" }))));
    await h.settle();
    expect(await body(await call(req("GET", `/loops/${runId}`)))).toMatchObject({ status: "paused", loop: 1, paused: true, next: { directions: [{ task: "Finish criterion 2" }] } });

    // a steer while paused waits for the resume
    expect(await body(await call(req("POST", `/loops/${runId}/steer`, { text: "Ship it today" })))).toMatchObject({ when: "on resume" });
    h.messageReplies.push(master({ done: [true, true], achieved: true }), retro());
    expect((await call(req("POST", `/loops/${runId}/resume`))).status).toBe(200);
    await h.settle();
    expect(seen[1].prompt).toContain("Finish criterion 2");
    expect((masterCalls().at(-1)!.args[0] as any).messages[0].content).toContain("Ship it today");
    expect((await body(await call(req("GET", `/loops/${runId}`)))).status).toBe("done");
  });

  it("stops a paused loop, and refuses a bad start", async () => {
    await syncTeam();
    expect((await call(req("POST", "/loops", { chatId: "c1", goal: " " }))).status).toBe(400);
    expect((await call(req("POST", "/loops", { chatId: "nope", goal: "x" }))).status).toBe(404);
    let runId = "";
    workers(async (n) => {
      if (n === 1) await call(req("POST", `/loops/${runId}/pause`));
    });
    h.messageReplies.push(master(), master(), retro());
    ({ runId } = await body(await call(req("POST", "/loops", { chatId: "c1", goal: "Ship the API" }))));
    await h.settle();
    expect((await call(req("POST", `/runs/${runId}/stop`))).status).toBe(200);
    await h.settle();
    expect((await body(await call(req("GET", `/loops/${runId}`)))).status).toBe("stopped");
    const runs = await body(await call(req("GET", "/runs?chat=c1")));
    expect(runs[0]).toMatchObject({ kind: "loop", status: "stopped" });
  });
});
