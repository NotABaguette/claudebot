import { createServer } from "node:http";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { activeIds, setRunQuery, startRun } from "../src/agents.ts";
import { handle } from "../src/index.ts";
import { meteredCall, priceOf } from "../src/meter.ts";
import { MODES } from "../src/models.ts";
import { RESTART_PROMPT, dispatch, onSpendCap, requeueInterrupted } from "../src/queue.ts";
import { type Harness, makeHarness, req, until } from "./helpers.ts";

let h: Harness;
const call = (r: Request) => handle(r, h.ctx);
const body = async (r: Response) => r.json() as Promise<any>;
const status = async (id: string) => (await h.ctx.db.prepare("SELECT status FROM runs WHERE id = ?").bind(id).first<{ status: string }>())!.status;

/** A scripted agent whose turns wait until the test lets them finish (or the turn is aborted). */
let calls: { prompt: string; options: any; release: () => void }[] = [];
function blockingAgent() {
  calls = [];
  setRunQuery(((args: { prompt: string; options: any }) => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    calls.push({ prompt: args.prompt, options: args.options, release });
    return (async function* () {
      yield { type: "system", subtype: "init", session_id: "sess-1", uuid: "i" + Math.random() };
      const aborted = new Promise<void>((r) => args.options.abortController.signal.addEventListener("abort", () => r(), { once: true }));
      await Promise.race([gate, aborted]);
      if (args.options.abortController.signal.aborted) throw new Error("aborted");
      yield { type: "assistant", uuid: "a" + Math.random(), session_id: "sess-1", parent_tool_use_id: null, message: { content: [{ type: "text", text: `did: ${args.prompt.slice(0, 40)}` }] } };
      yield { type: "result", subtype: "success", uuid: "r" + Math.random(), session_id: "sess-1", total_cost_usd: 0.01, result: "ok" };
    })();
  }) as never);
}

async function syncSolo() {
  await call(req("PUT", "/bots/b1", { id: "b1", name: "Builder", role: "Builds things", mode: "fast" }));
  await call(req("PUT", "/chats/c1", { id: "c1", title: "Solo", botIds: ["b1"] }));
}

beforeEach(async () => {
  h = makeHarness({ approvalTimeoutMs: 400 });
  blockingAgent();
  await syncSolo();
});
afterEach(async () => {
  for (const c of calls) c.release();
  await h.settle();
  await until(() => activeIds().length === 0);
});

describe("run queue", () => {
  it("runs up to the concurrency limit and starts what you asked for before scheduled work", async () => {
    await h.ctx.meter.setLimits({ maxConcurrentRuns: 1 });
    const a = await body(await call(req("POST", "/runs", { chatId: "c1", prompt: "first" })));
    expect(a.status).toBe("running");
    const scheduled = await startRun(h.ctx, { chatId: "c1", prompt: "routine work" }, "routine", "Daily");
    const mine = await body(await call(req("POST", "/runs", { chatId: "c1", prompt: "second" })));
    expect(scheduled.status).toBe("queued");
    expect(mine.status).toBe("queued");

    await until(() => calls.length === 1);
    calls[0].release();
    await until(() => calls.length === 2);
    expect(calls[1].prompt).toBe("second"); // interactive beats the older scheduled run
    expect(await status(scheduled.runId)).toBe("queued");
    calls[1].release();
    await until(() => calls.length === 3);
    expect(calls[2].prompt).toBe("routine work");
    calls[2].release();
    await until(async () => (await status(scheduled.runId)) === "done");
  });

  it("puts interrupted work back on the queue after a restart and resumes its session", async () => {
    const now = new Date().toISOString();
    const ins = (id: string, st: string, attempts: number, session: string | null) =>
      h.ctx.db
        .prepare("INSERT INTO runs (id, chat_id, bot_id, kind, status, title, created_at, session_id, attempts, input) VALUES (?, 'c1', 'b1', 'run', ?, 't', ?, ?, ?, ?)")
        .bind(id, st, now, session, attempts, JSON.stringify({ prompt: "build it", budget: 1 }))
        .run();
    await ins("run_a", "running", 0, "sess-a");
    await ins("run_b", "waiting", 2, "sess-b");
    await ins("run_c", "running", 0, null);
    expect(await requeueInterrupted(h.ctx)).toEqual({ requeued: 2, failed: 1 });
    expect(await status("run_a")).toBe("queued");
    expect(await status("run_b")).toBe("failed"); // interrupted too many times
    await dispatch(h.ctx);
    await until(() => calls.length === 2);
    const resumed = calls.find((c) => c.options.resume === "sess-a")!;
    expect(resumed.prompt).toBe(RESTART_PROMPT);
    expect(calls.find((c) => c.options.resume === undefined)!.prompt).toBe("build it"); // never got a session: starts over
    const row = await h.ctx.db.prepare("SELECT attempts FROM runs WHERE id = 'run_a'").first<{ attempts: number }>();
    expect(row!.attempts).toBe(1);
  });
});

describe("double texting", () => {
  it("interrupts the current turn and continues the same session with the message", async () => {
    const { runId } = await body(await call(req("POST", "/runs", { chatId: "c1", prompt: "write a long report" })));
    await until(() => calls.length === 1);
    const r = await body(await call(req("POST", `/runs/${runId}/reply`, { text: "make it short", mode: "interrupt" })));
    expect(r.mode).toBe("interrupt");
    await until(() => calls.length === 2);
    expect(calls[1].prompt).toBe("make it short");
    expect(calls[1].options.resume).toBe("sess-1");
    calls[1].release();
    await until(async () => (await status(runId)) === "done");
  });

  it("steers with a framed message, and queues by default", async () => {
    const { runId } = await body(await call(req("POST", `/runs`, { chatId: "c1", prompt: "task" })));
    await until(() => calls.length === 1);
    expect((await body(await call(req("POST", `/runs/${runId}/reply`, { text: "also add tests" })))).mode).toBe("queue");
    await call(req("POST", `/runs/${runId}/reply`, { text: "use TypeScript", mode: "steer" }));
    await until(() => calls.length === 2);
    expect(calls[1].prompt).toContain("steering your current work");
    expect(calls[1].prompt).toContain("use TypeScript");
    calls[1].release();
    await until(() => calls.length === 3);
    expect(calls[2].prompt).toBe("also add tests"); // the queued one comes after
    calls[2].release();
    await until(async () => (await status(runId)) === "done");
    expect((await call(req("POST", `/runs/${runId}/reply`, { text: "x", mode: "shout" }))).status).toBe(400);
  });
});

describe("kill switch and spend caps", () => {
  it("stops running and queued work, refuses new work, and resumes", async () => {
    await h.ctx.meter.setLimits({ maxConcurrentRuns: 1 });
    const a = await body(await call(req("POST", "/runs", { chatId: "c1", prompt: "one" })));
    const b = await body(await call(req("POST", "/runs", { chatId: "c1", prompt: "two" })));
    await until(() => calls.length === 1);
    const stop = await body(await call(req("POST", "/control/stop-all")));
    expect(stop.stopped).toBe(2);
    await until(async () => (await status(a.runId)) === "stopped");
    expect(await status(b.runId)).toBe("stopped");
    expect((await body(await call(req("GET", "/health")))).halted).toBe(true);
    const refused = await call(req("POST", "/runs", { chatId: "c1", prompt: "three" }));
    expect(refused.status).toBe(409);
    expect((await body(refused)).error).toContain("kill switch");
    await call(req("POST", "/control/resume"));
    expect((await body(await call(req("GET", "/health")))).halted).toBe(false);
    const audit = await (await call(req("GET", "/audit?format=csv"))).text();
    expect(audit).toContain("kill_switch.on");
    expect(audit).toContain("kill_switch.off");
  });

  it("stops running work with status budget when a cap is hit", async () => {
    const { runId } = await body(await call(req("POST", "/runs", { chatId: "c1", prompt: "spend" })));
    await until(() => calls.length === 1);
    await onSpendCap(h.ctx, "The hourly spend cap ($5) is reached.");
    await until(async () => (await status(runId)) === "budget");
    const feed = await body(await call(req("GET", "/feed?since=0")));
    expect(feed.some((f: any) => f.kind === "notice" && f.data.text.includes("hourly spend cap"))).toBe(true);
  });

  it("prices every model call, refuses calls over the cap and keeps the limits editable", async () => {
    const srv = createServer((q, r) => {
      let b = "";
      q.on("data", (c) => (b += c));
      q.on("end", () => {
        if (JSON.parse(b).stream) {
          r.writeHead(200, { "content-type": "text/event-stream" });
          r.write(`event: message_start\ndata: ${JSON.stringify({ type: "message_start", message: { usage: { input_tokens: 1000, output_tokens: 1 } } })}\n\n`);
          r.end(`event: message_delta\ndata: ${JSON.stringify({ type: "message_delta", usage: { output_tokens: 2000 } })}\n\n`);
          return;
        }
        r.writeHead(200, { "content-type": "application/json" });
        r.end(JSON.stringify({ type: "message", content: [], usage: { input_tokens: 1_000_000, output_tokens: 0 } }));
      });
    });
    await new Promise<void>((r) => srv.listen(0, "127.0.0.1", r));
    try {
      h.ctx.env.ANTHROPIC_BASE_URL = `http://127.0.0.1:${(srv.address() as { port: number }).port}`;
      const send = (stream: boolean) =>
        meteredCall(h.ctx.env, h.ctx.meter, { source: "chat" }, "/v1/messages", { method: "POST", body: JSON.stringify({ model: MODES.build.model, max_tokens: 5, messages: [], stream }) });
      await (await send(false)).json();
      await (await send(true)).text();
      await until(async () => ((await h.ctx.db.prepare("SELECT COUNT(*) AS n FROM spend").first<{ n: number }>())!.n === 2));
      const t = await h.ctx.meter.totals();
      expect(t.hourUsd).toBeCloseTo(priceOf(MODES.build.model, { input_tokens: 1_000_000 }) + priceOf(MODES.build.model, { input_tokens: 1000, output_tokens: 2000 }), 6);

      let capEvent = "";
      h.ctx.bus.on("spend-cap", (w: string) => (capEvent = w));
      const limits = await body(await call(req("PUT", "/settings/limits", { hourlyUsd: 1 })));
      expect(limits.limits.hourlyUsd).toBe(1);
      expect(limits.blocked).toContain("hourly spend cap");
      const refused = await send(false);
      expect(refused.status).toBe(429);
      expect(refused.headers.get("x-should-retry")).toBe("false");
      expect((await body(await call(req("POST", "/runs", { chatId: "c1", prompt: "x" })))).status).toBe("queued"); // waits for the cap
      expect((await call(req("PUT", "/settings/limits", { hourlyUsd: -1 }))).status).toBe(400);
      await call(req("PUT", "/settings/limits", { hourlyUsd: 0 }));
      await dispatch(h.ctx);
      await until(() => calls.length === 1);
      expect(typeof capEvent).toBe("string");
      const spend = await body(await call(req("GET", "/spend?days=1")));
      expect(spend.rows[0]).toMatchObject({ source: "chat", calls: 2 });
      expect((await body(await call(req("GET", "/audit")))).some((r: any) => r.action === "settings.limits")).toBe(true);
    } finally {
      srv.close();
    }
  });
});
