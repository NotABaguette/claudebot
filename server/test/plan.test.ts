import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { activeIds, setRunQuery } from "../src/agents.ts";
import { handle } from "../src/index.ts";
import { isPlanLimitText } from "../src/plan.ts";
import { type Harness, jsonReply, makeHarness, req, until } from "./helpers.ts";

let h: Harness;
const call = (r: Request) => handle(r, h.ctx);
const body = async (r: Response) => r.json() as Promise<any>;
const PLAN = "sk-ant-oat01-plan-token-for-tests-0123456789";

/** What the agent process would see: spawn `env` through the run's own spawner and read it back. */
async function agentEnvOf(options: any): Promise<Record<string, string>> {
  const child = options.spawnClaudeCodeProcess({ command: "/usr/bin/env", args: [], env: { CLAUDE_CODE_ENTRYPOINT: "sdk-ts" }, cwd: options.cwd, signal: new AbortController().signal });
  let out = "";
  for await (const c of child.stdout) out += c;
  return Object.fromEntries(out.trim().split("\n").map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1)]));
}

interface Seen {
  prompt: string;
  resume?: string;
  plan: boolean;
  apiKey?: string;
}
let seen: Seen[] = [];
/** The first call on the plan hits its usage limit; calls on the API key finish. */
let planLimited = true;

function agent() {
  seen = [];
  setRunQuery(((args: { prompt: string; options: any }) => {
    return (async function* () {
      const env = await agentEnvOf(args.options);
      const onPlan = !!env.CLAUDE_CODE_OAUTH_TOKEN;
      seen.push({ prompt: args.prompt, resume: args.options.resume, plan: onPlan, apiKey: env.ANTHROPIC_API_KEY });
      const session = args.options.resume ?? `sess-${seen.length}`;
      yield { type: "system", subtype: "init", session_id: session, uuid: "i" + Math.random() };
      if (onPlan && planLimited) {
        const reset = Math.floor(Date.now() / 1000) + 3 * 3600;
        yield { type: "rate_limit_event", session_id: session, uuid: "l" + Math.random(), rate_limit_info: { status: "rejected", resetsAt: reset, rateLimitType: "five_hour" } };
        yield { type: "result", subtype: "success", is_error: true, uuid: "r" + Math.random(), session_id: session, total_cost_usd: 0, result: `Claude AI usage limit reached|${reset}` };
        return;
      }
      yield { type: "assistant", uuid: "a" + Math.random(), session_id: session, parent_tool_use_id: null, message: { content: [{ type: "text", text: onPlan ? "done on the plan" : "done on the API" }] } };
      yield { type: "result", subtype: "success", is_error: false, uuid: "r" + Math.random(), session_id: session, total_cost_usd: 0.02, result: "ok" };
    })();
  }) as never);
}

async function run(prompt: string): Promise<{ id: string; status: string }> {
  h.messageReplies.push(jsonReply({ memory_ops: [], skill_ops: [] })); // the Coach's retro afterwards
  const { runId } = await body(await call(req("POST", "/runs", { chatId: "c1", prompt })));
  await h.settle();
  let status = "";
  await until(async () => {
    status = (await h.ctx.db.prepare("SELECT status FROM runs WHERE id = ?").bind(runId).first<{ status: string }>())?.status ?? "";
    return ["done", "failed", "budget"].includes(status) && !activeIds().includes(runId);
  }, 8000);
  await h.settle();
  return { id: runId, status };
}

beforeEach(async () => {
  h = makeHarness();
  h.ctx.env.CLAUDE_CODE_OAUTH_TOKEN = PLAN;
  planLimited = true;
  agent();
  await call(req("PUT", "/bots/b1", { id: "b1", name: "Builder", role: "Builds things", mode: "fast", learning: { memory: "off", skills: "off" } }));
  await call(req("PUT", "/chats/c1", { id: "c1", title: "Solo", botIds: ["b1"] }));
});
afterEach(async () => {
  await h.settle();
  await until(() => activeIds().length === 0);
});

describe("plan first, then the API key", () => {
  it("runs on the plan while it has usage", async () => {
    planLimited = false;
    expect((await run("hello")).status).toBe("done");
    expect(seen).toHaveLength(1);
    expect(seen[0].plan).toBe(true);
    expect(seen[0].apiKey).toBeUndefined(); // Claude Code would prefer an API key over the plan
    expect((await body(await call(req("GET", "/settings/plan")))).using).toBe("plan");
  });

  it("carries on with the API key from where the plan stopped, and stays there until the reset", async () => {
    const r = await run("write the report");
    expect(r.status).toBe("done");
    expect(seen).toHaveLength(2);
    expect(seen[0]).toMatchObject({ plan: true, prompt: expect.stringContaining("write the report") });
    // the second attempt resumes the same session on the gateway token, never the provider key
    expect(seen[1].plan).toBe(false);
    expect(seen[1].resume).toBe("sess-1");
    expect(seen[1].prompt).toMatch(/cut off by a usage limit/);
    expect(seen[1].apiKey).toBeTruthy();
    expect(seen[1].apiKey).not.toBe("sk-ant-test");

    const status = await body(await call(req("GET", "/settings/plan")));
    expect(status.using).toBe("api");
    expect(new Date(status.limitedUntil).getTime()).toBeGreaterThan(Date.now() + 2 * 3600_000);
    const notices = (await h.ctx.db.prepare("SELECT json FROM feed WHERE kind = 'notice'").all<{ json: string }>()).results.map((n) => JSON.parse(n.json).text);
    expect(notices.filter((t: string) => /usage limit was reached/.test(t))).toHaveLength(1);
    const items = (await h.ctx.db.prepare("SELECT json FROM run_events WHERE run_id = ?").bind(r.id).all<{ json: string }>()).results.map((e) => JSON.parse(e.json));
    expect(items.some((i) => /Continuing on the API key/.test(i.text ?? ""))).toBe(true);

    // the next run goes straight to the API key
    seen = [];
    expect((await run("next task")).status).toBe("done");
    expect(seen.map((s) => s.plan)).toEqual([false]);

    // the user can ask to try the plan again (say, after upgrading)
    planLimited = false;
    expect((await body(await call(req("DELETE", "/settings/plan/limit")))).using).toBe("plan");
    seen = [];
    await run("third");
    expect(seen.map((s) => s.plan)).toEqual([true]);
  });

  it("without an API key it reports the plan's limit instead of switching", async () => {
    h.ctx.env.ANTHROPIC_API_KEY = "";
    const r = await run("write the report");
    expect(r.status).toBe("failed");
    expect(seen).toHaveLength(1);
    const status = await body(await call(req("GET", "/settings/plan")));
    expect(status).toMatchObject({ using: "plan", hasKey: false });
    expect(status.limitedUntil).toBeTruthy();
  });

  it("recognises how Claude Code words a plan limit", () => {
    expect(isPlanLimitText("Claude AI usage limit reached|1767225600")).toEqual({ resetsAt: 1767225600_000 });
    expect(isPlanLimitText("You've hit your limit · resets 3pm (Europe/Berlin)")).toEqual({});
    expect(isPlanLimitText("5-hour limit reached ∙ resets 2pm")).toEqual({});
    expect(isPlanLimitText("API Error: 500 internal server error")).toBeNull();
  });
});
