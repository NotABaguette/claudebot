import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { activeIds, setRunQuery } from "../src/agents.ts";
import { forgeTools } from "../src/forgetools.ts";
import { handle } from "../src/index.ts";
import { dream } from "../src/outcomes.ts";
import { signBody } from "../src/triggers.ts";
import { type Harness, jsonReply, makeHarness, req, until } from "./helpers.ts";

let h: Harness;
const call = (r: Request) => handle(r, h.ctx);
const body = async (r: Response) => r.json() as Promise<any>;
const feed = async () => (await h.ctx.db.prepare("SELECT kind, json FROM feed WHERE chat_id = 'c1' ORDER BY seq").all<{ kind: string; json: string }>()).results.map((r) => ({ kind: r.kind, ...JSON.parse(r.json) }));
const coachCalls = () => h.calls.filter((c) => JSON.stringify((c.args[0] as any).messages).includes("<signals>"));
const retro = (memory_ops: unknown[] = []) => jsonReply({ memory_ops, skill_ops: [] });

/** A scripted agent that answers `reply(prompt)` at once. */
let calls: { prompt: string; options: any }[] = [];
let reply = (p: string) => `did: ${p.slice(0, 40)}`;
function scriptedAgent() {
  calls = [];
  setRunQuery(((args: { prompt: string; options: any }) => {
    calls.push({ prompt: args.prompt, options: args.options });
    const session = args.options.resume ?? `sess-${calls.length}`;
    return (async function* () {
      yield { type: "system", subtype: "init", session_id: session, uuid: "i" + Math.random() };
      yield { type: "assistant", uuid: "a" + Math.random(), session_id: session, parent_tool_use_id: null, message: { content: [{ type: "text", text: reply(args.prompt) }] } };
      yield { type: "result", subtype: "success", uuid: "r" + Math.random(), session_id: session, total_cost_usd: 0.01, result: "ok" };
    })();
  }) as never);
}

async function finishedRun(prompt: string): Promise<string> {
  h.messageReplies.push(retro()); // the Coach's retro after the run
  const { runId } = await body(await call(req("POST", "/runs", { chatId: "c1", prompt })));
  await h.settle();
  await until(async () => (await h.ctx.db.prepare("SELECT status FROM runs WHERE id = ?").bind(runId).first<{ status: string }>())?.status === "done");
  return runId;
}

beforeEach(async () => {
  h = makeHarness();
  reply = (p) => `did: ${p.slice(0, 40)}`;
  scriptedAgent();
  await call(req("PUT", "/bots/b1", { id: "b1", name: "Builder", role: "Builds things", mode: "fast", learning: { memory: "auto", skills: "auto" } }));
  await call(req("PUT", "/chats/c1", { id: "c1", title: "Solo", botIds: ["b1"] }));
});
afterEach(async () => {
  await h.settle();
  await until(() => activeIds().length === 0);
});

describe("standing goals", () => {
  it("makes a review schedule, tells every run about the goal, and records measured progress", async () => {
    const g = await body(await call(req("POST", "/goals", { chatId: "c1", title: "Faster homepage", outcome: "Visitors don't wait", metric: "p95 load time", unit: "ms", target: 800, direction: "down", timezone: "Europe/Berlin" })));
    expect(g.status).toBe("active");
    expect(g.cadence).toBe("0 9 * * 1");
    const routines = await body(await call(req("GET", "/routines?chatId=c1")));
    expect(routines).toHaveLength(1);
    expect(routines[0]).toMatchObject({ id: g.routine_id, created_by: "goal", continue_thread: 1, timezone: "Europe/Berlin" });
    expect(routines[0].prompt).toContain(`goal ${g.id}`);

    // every run in the chat sees it
    await finishedRun("tidy the CSS");
    expect(calls[0].options.systemPrompt.append).toContain("Standing goals");
    expect(calls[0].options.systemPrompt.append).toContain("p95 load time, lower is better. Latest: not measured yet; target 800 ms");
    expect(calls[0].options.systemPrompt.append).toContain("never game");

    // measurements need evidence
    const tool = forgeTools(h.ctx, { runId: "run_x", chatId: "c1", botName: "Builder", soloBotId: "b1" }).find((t) => t.name === "report_metric")!;
    const report = (args: Record<string, unknown>) => tool.handler(args as never, {}) as Promise<{ content: { text: string }[]; isError?: boolean }>;
    const noEvidence = await report({ goal_id: g.id, value: 1200, evidence: "" });
    expect(noEvidence.isError).toBe(true);
    expect(noEvidence.content[0].text).toContain("evidence required");
    expect((await report({ goal_id: "goal_nope", value: 1, evidence: "lighthouse run" })).isError).toBe(true);
    expect((await report({ goal_id: g.id, value: 1200, evidence: "lighthouse --preset=desktop: p95 1200ms" })).content[0].text).toContain("p95 load time: 1200 ms, target 800 ms");
    const done = await report({ goal_id: g.id, value: 750, evidence: "lighthouse after lazy-loading images: p95 750ms" });
    expect(done.content[0].text).toContain("was 1200 ms");
    expect(done.content[0].text).toContain("target is met");

    const after = await body(await call(req("GET", `/goals/${g.id}`)));
    expect(after.status).toBe("met");
    expect(after.value).toBe(750);
    expect(after.history.map((v: any) => v.value)).toEqual([750, 1200]);
    expect(after.history[0]).toMatchObject({ evidence: "lighthouse after lazy-loading images: p95 750ms", run_id: "run_x", bot: "Builder" });
    expect((await feed()).find((f) => f.kind === "notice")).toMatchObject({ title: "Goal met: Faster homepage" });

    // the next run is told it is met, with the history
    await finishedRun("anything else?");
    expect(calls[1].options.systemPrompt.append).toContain("met: keep it there");
    expect(calls[1].options.systemPrompt.append).toMatch(/History: \d{4}-\d\d-\d\d 1200 ms, \d{4}-\d\d-\d\d 750 ms/);
  });

  it("runs a review on demand, pauses and archives with its schedule", async () => {
    const g = await body(await call(req("POST", "/goals", { chatId: "c1", title: "Signups", metric: "weekly signups", target: 100 })));
    h.messageReplies.push(retro());
    const run = await body(await call(req("POST", `/goals/${g.id}/review`)));
    await h.settle();
    expect(run.runId).toBeTruthy();
    expect(calls[0].prompt).toContain('Goal review for "Signups"');
    expect(calls[0].prompt).toContain("report_metric");

    // editing keeps the review's thread going
    const edited = await body(await call(req("PATCH", `/goals/${g.id}`, { target: 150, cadence: "0 8 * * *" })));
    expect(edited.target).toBe(150);
    const r = (await body(await call(req("GET", "/routines?chatId=c1"))))[0];
    expect(r).toMatchObject({ id: edited.routine_id, cron: "0 8 * * *", last_run_id: run.runId });

    const paused = await body(await call(req("PATCH", `/goals/${g.id}`, { status: "paused" })));
    expect(paused.status).toBe("paused");
    expect((await body(await call(req("GET", "/routines?chatId=c1"))))[0].paused).toBe(1);
    expect((await call(req("PATCH", `/goals/${g.id}`, { status: "done" }))).status).toBe(400);

    await call(req("PATCH", `/goals/${g.id}`, { status: "archived" }));
    expect(await body(await call(req("GET", "/routines?chatId=c1")))).toEqual([]);
    expect(await body(await call(req("GET", "/goals?chatId=c1")))).toEqual([]);
    expect((await call(req("POST", `/goals/${g.id}/review`))).status).toBe(400);
  });

  it("checks what it is given", async () => {
    expect((await call(req("POST", "/goals", { chatId: "c1", title: "x" }))).status).toBe(400);
    expect((await call(req("POST", "/goals", { chatId: "nope", title: "x", metric: "y" }))).status).toBe(404);
    expect((await call(req("POST", "/goals", { chatId: "c1", title: "x", metric: "y", cadence: "every day" }))).status).toBe(400);
    expect((await call(req("POST", "/goals", { chatId: "c1", title: "x", metric: "y", direction: "sideways" }))).status).toBe(400);
  });
});

describe("learning from the user", () => {
  it("turns an edited reply into a style preference in the bot's memory", async () => {
    h.messageReplies.push(retro([{ store: "bot", bot: "Builder", path: "/style.md", content: "- Keep answers under five lines.\n- No emoji.", action: "upsert", reason: "the user cut a long reply down" }]));
    const res = await call(req("POST", "/feedback/edit", { chatId: "c1", botId: "b1", before: "Sure! 🎉 Here is a very long answer...", after: "Done. Deployed to staging." }));
    expect(res.status).toBe(202);
    await h.settle();
    const prompt = JSON.stringify((coachCalls()[0].args[0] as any).messages);
    expect(prompt).toContain("Here is a very long answer");
    expect(prompt).toContain("Done. Deployed to staging.");
    expect(prompt).toContain("/style.md");
    const learned = await body(await call(req("GET", "/learning")));
    expect(learned[0]).toMatchObject({ source: "edit", path: "/style.md", status: "applied" });
    expect(h.file("bot-b1", "/style.md")).toContain("under five lines");

    expect((await call(req("POST", "/feedback/edit", { chatId: "c1", botId: "b1", before: "same", after: "same" }))).status).toBe(400);
    expect((await call(req("POST", "/feedback/edit", { chatId: "c1", botId: "ghost", before: "a", after: "b" }))).status).toBe(404);
  });

  it("attaches outcomes: the user's verdict, and GitHub's when a Forge branch is merged", async () => {
    reply = () => "Pushed branch forge/fix-login and opened a pull request.";
    const runId = await finishedRun("fix the login bug");

    h.messageReplies.push(retro());
    const res = await body(await call(req("POST", `/runs/${runId}/outcome`, { result: "bad", note: "it broke signup" })));
    expect(res.outcome).toMatchObject({ result: "bad", source: "user", note: "it broke signup" });
    await h.settle();
    const signals = JSON.stringify((coachCalls().at(-1)!.args[0] as any).messages);
    expect(signals).toContain("reported by the user: BAD");
    expect(signals).toContain("it broke signup");
    expect((await call(req("POST", `/runs/${runId}/outcome`, { result: "meh" }))).status).toBe(400);

    // GitHub never overrides the user's own verdict...
    const { trigger, secret } = await body(await call(req("POST", "/triggers", { chatId: "c1", name: "PRs", kind: "github", prompt: "Review it.", events: ["pull_request.opened"] })));
    const pr = (ref: string, merged: boolean) => {
      const p = JSON.stringify({ action: "closed", pull_request: { merged, head: { ref } } });
      return call(new Request(`https://forge.test/hooks/${trigger.id}`, { method: "POST", headers: { "content-type": "application/json", "x-github-event": "pull_request", "x-hub-signature-256": signBody(secret, Buffer.from(p)), "x-github-delivery": Math.random().toString() }, body: p }));
    };
    expect((await pr("forge/fix-login", true)).status).toBe(202); // filtered out as a run, but the outcome is read
    const outcome = async (id: string) => JSON.parse((await h.ctx.db.prepare("SELECT outcome FROM runs WHERE id = ?").bind(id).first<{ outcome: string }>())!.outcome ?? "null");
    expect(await outcome(runId)).toMatchObject({ result: "bad", source: "user" });

    // ...but sets it when the user hasn't
    reply = () => "Work is on branch forge/dark-mode, PR opened.";
    const second = await finishedRun("add dark mode");
    h.messageReplies.push(retro());
    await pr("forge/dark-mode", true);
    await h.settle();
    expect(await outcome(second)).toMatchObject({ result: "good", source: "github", detail: "pull request merged: forge/dark-mode" });
    expect(JSON.stringify((coachCalls().at(-1)!.args[0] as any).messages)).toContain("by GitHub (pull request merged: forge/dark-mode): GOOD");
    await pr("feature/not-ours", false); // not a Forge branch: nothing happens
    expect((await feed()).filter((f) => f.kind === "outcome")).toHaveLength(2);
  });

  it("dreams overnight over the day's runs and says what it learned", async () => {
    reply = () => "Tests failed twice because the DB wasn't migrated first.";
    await finishedRun("run the tests");
    reply = () => "Had to migrate the DB again before the tests passed.";
    await finishedRun("fix the flaky test");
    reply = () => "HEARTBEAT_OK";
    h.messageReplies.push(jsonReply({ memory_ops: [{ store: "team", bot: "", path: "/testing.md", content: "Run migrations before the test suite.", action: "upsert", reason: "two runs lost time to this" }], skill_ops: [] }));

    expect(await dream(h.ctx)).toBe(1);
    const prompt = JSON.stringify((coachCalls().at(-1)!.args[0] as any).messages);
    expect(prompt).toContain("Nightly review");
    expect(prompt).toContain("DB wasn't migrated first");
    expect(prompt).toContain("migrate the DB again");
    const learned = await body(await call(req("GET", "/learning")));
    expect(learned[0]).toMatchObject({ source: "dream", path: "/testing.md" });
    expect((await feed()).at(-1)).toMatchObject({ kind: "notice", text: "🌙 Overnight the team reviewed 2 runs from the last day and learned 1 thing (see Learning)." });

    // a day later there is nothing to review
    expect(await dream(h.ctx, new Date(Date.now() + 2 * 86_400_000))).toBe(0);
  });
});
