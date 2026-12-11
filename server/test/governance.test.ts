import { describe, expect, it } from "vitest";
import { redactRequest, redactText } from "../src/redact.ts";
import { addRule, matchRule, withRules } from "../src/rules.ts";
import { addSecret, knownSecretValues, listSecrets, secretFor } from "../src/secrets.ts";
import { Vault } from "../src/vault.ts";
import { activeIds, setRunQuery } from "../src/agents.ts";
import { handle } from "../src/index.ts";
import { meteredCall } from "../src/meter.ts";
import { createRoutine, tick } from "../src/routines.ts";
import { type Harness, jsonReply, makeHarness, req, until } from "./helpers.ts";
import { join } from "node:path";
import { readFileSync, statSync } from "node:fs";

describe("vault", () => {
  it("seals and opens; the key file is private", () => {
    const h = makeHarness();
    const file = join(h.dataDir, "k", "secret.key");
    const v = new Vault(file);
    const sealed = v.seal("hunter2-hunter2");
    expect(sealed).not.toContain("hunter2");
    expect(new Vault(file).open(sealed)).toBe("hunter2-hunter2");
    expect(statSync(file).mode & 0o777).toBe(0o600);
    expect(readFileSync(file, "utf8").trim().length).toBeGreaterThan(40);
  });
});

describe("secrets", () => {
  it("stores write-only values and resolves the header per host, chat first", async () => {
    const h = makeHarness();
    await addSecret(h.ctx, { preset: "github", value: "ghp_global_token_value_1234567890" });
    await addSecret(h.ctx, { name: "Chat key", hosts: "api.example.com, *.svc.example.com", scheme: "bearer", value: "chat-secret-value", chatId: "chat_1" });
    const list = await listSecrets(h.ctx.db);
    expect(JSON.stringify(list)).not.toContain("token_value");
    expect(list.map((s) => s.name)).toEqual(["GitHub", "Chat key"]);
    const gh = await secretFor(h.ctx.env, "chat_9", "github.com");
    expect(gh?.header).toBe("authorization");
    expect(Buffer.from(gh!.value.replace("Basic ", ""), "base64").toString()).toBe("x-access-token:ghp_global_token_value_1234567890");
    expect((await secretFor(h.ctx.env, "chat_1", "a.svc.example.com"))?.value).toBe("Bearer chat-secret-value");
    expect(await secretFor(h.ctx.env, "chat_2", "api.example.com")).toBeNull();
    expect(await knownSecretValues(h.ctx.env)).toContain("chat-secret-value");
  });
});

describe("redaction", () => {
  it("replaces stored values and key formats, but leaves thinking blocks alone", () => {
    expect(redactText("key sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123 ok", []).text).toBe("key [redacted] ok");
    expect(redactText("my value is chat-secret-value!", ["chat-secret-value"])).toEqual({ text: "my value is [redacted]!", count: 1 });
    const body = JSON.stringify({
      model: "m",
      system: [{ type: "text", text: "token chat-secret-value" }],
      messages: [
        { role: "user", content: [{ type: "tool_result", tool_use_id: "t1", content: "ghp_abcdefghijklmnopqrstuvwxyz0123456789" }] },
        { role: "assistant", content: [{ type: "thinking", thinking: "chat-secret-value", signature: "sig" }, { type: "tool_use", id: "t2", name: "bash", input: { command: "echo chat-secret-value" } }] },
      ],
    });
    const r = redactRequest(body, ["chat-secret-value"]);
    expect(r.count).toBe(3);
    const out = JSON.parse(r.body);
    expect(out.system[0].text).toBe("token [redacted]");
    expect(out.messages[0].content[0].content).toBe("[redacted]");
    expect(out.messages[1].content[0].thinking).toBe("chat-secret-value"); // signed: untouched
    expect(out.messages[1].content[1].input.command).toBe("echo [redacted]");
    expect(redactRequest(JSON.stringify({ messages: [{ role: "user", content: "hello" }] }), ["chat-secret-value"]).count).toBe(0);
  });
});

describe("rules", () => {
  it("block beats ask, per bot or for everyone, and tighten a decision", async () => {
    const h = makeHarness();
    await addRule(h.ctx.db, { kind: "command", pattern: "terraform apply", action: "ask" });
    await addRule(h.ctx.db, { kind: "command", pattern: "/rm\\s+-rf\\s+\\/data/", action: "block", note: "prod data" });
    await addRule(h.ctx.db, { kind: "tool", pattern: "mcp__github__*", action: "ask", botId: "bot_a" });
    await addRule(h.ctx.db, { kind: "host", pattern: "*.evil.test", action: "block" });
    expect((await matchRule(h.ctx.db, "command", "cd x && TERRAFORM APPLY -auto-approve"))?.action).toBe("ask");
    expect(await withRules(h.ctx.db, { action: "allow" }, "command", "rm -rf /data/x")).toEqual({ action: "deny", reason: 'blocked by your rule "/rm\\s+-rf\\s+\\/data/" (prod data)' });
    expect((await withRules(h.ctx.db, { action: "allow" }, "tool", "mcp__github__create_issue", "bot_a")).action).toBe("ask");
    expect((await withRules(h.ctx.db, { action: "allow" }, "tool", "mcp__github__create_issue", "bot_b")).action).toBe("allow");
    expect((await matchRule(h.ctx.db, "host", "x.evil.test"))?.action).toBe("block");
    expect(await matchRule(h.ctx.db, "host", "evil.test")).toBeNull();
    await expect(addRule(h.ctx.db, { kind: "command", pattern: "/(/", action: "block" })).rejects.toThrow(/regex/);
  });
});

describe("per-team daily budget", () => {
  /** A run that answers at once. */
  const quickAgent = () =>
    setRunQuery((() =>
      (async function* () {
        yield { type: "system", subtype: "init", session_id: "s", uuid: "i" + Math.random() };
        yield { type: "assistant", uuid: "a" + Math.random(), session_id: "s", parent_tool_use_id: null, message: { content: [{ type: "text", text: "STATUS: done\nok" }] } };
        yield { type: "result", subtype: "success", uuid: "r" + Math.random(), session_id: "s", total_cost_usd: 0, result: "ok" };
      })()) as never);
  const setup = async () => {
    const h = makeHarness();
    (h.ctx.client as any).messages.create = async () => jsonReply({ memory_ops: [], skill_ops: [] });
    quickAgent();
    const call = async (method: string, path: string, b?: unknown) => {
      const r = await handle(req(method, path, b), h.ctx);
      return { status: r.status, body: (await r.json().catch(() => null)) as any };
    };
    await call("PUT", "/bots/b1", { id: "b1", name: "Clerk", role: "Keys invoices", mode: "fast" });
    await call("PUT", "/chats/desk_a", { id: "desk_a", title: "Desk A", botIds: ["b1"] });
    await call("PUT", "/chats/desk_b", { id: "desk_b", title: "Desk B", botIds: ["b1"] });
    return { h, call };
  };
  const finish = async (h: Harness) => {
    await h.settle();
    await until(() => activeIds().length === 0);
    await h.settle();
  };
  const ask = { method: "POST", body: JSON.stringify({ model: "claude-haiku-5-5", messages: [] }) };

  it("is off until set, stored on the team, validated, and survives a team edit", async () => {
    const { h, call } = await setup();
    expect((await call("GET", "/chats/desk_a/budget")).body).toEqual({ dailyUsd: null, dayUsd: 0, blocked: null });
    expect((await call("PUT", "/chats/desk_a/budget", { dailyUsd: -1 })).status).toBe(400);
    expect((await call("PUT", "/chats/desk_a/budget", { dailyUsd: "5" })).status).toBe(400);
    expect((await call("PUT", "/chats/nope/budget", { dailyUsd: 5 })).status).toBe(404);
    expect((await call("PUT", "/chats/desk_a/budget", { dailyUsd: 2.5 })).body).toMatchObject({ dailyUsd: 2.5 });
    // a client that edits the team's name doesn't send the budget: it stays
    await call("PUT", "/chats/desk_a", { id: "desk_a", title: "Desk A renamed", botIds: ["b1"] });
    expect((await call("GET", "/chats/desk_a/budget")).body.dailyUsd).toBe(2.5);
    const logged = await h.ctx.db.prepare("SELECT target FROM audit WHERE action = 'chat.budget'").all<{ target: string }>();
    expect(logged.results.map((r) => r.target)).toEqual(["desk_a"]);
    // 0 or null: no limit
    expect((await call("PUT", "/chats/desk_a/budget", { dailyUsd: 0 })).body.dailyUsd).toBeNull();
    expect((await call("PUT", "/chats/desk_a/budget", { dailyUsd: null })).body.dailyUsd).toBeNull();
    await finish(h);
  });

  it("a team over its limit cannot start work and says why; other teams go on", async () => {
    const { h, call } = await setup();
    await h.ctx.meter.setLimits({ dailyUsd: 100, hourlyUsd: 100 }); // the global caps are far off
    await call("PUT", "/chats/desk_a/budget", { dailyUsd: 2 });
    await h.ctx.meter.record({ source: "run", chatId: "desk_a" }, "claude-sonnet-5-5", 1.5);
    await h.ctx.meter.record({ source: "run", chatId: "desk_b" }, "claude-sonnet-5-5", 9); // another team's spend never counts
    await h.ctx.meter.record({ source: "run", chatId: "desk_a" }, "claude-sonnet-5-5", 5, true); // nor notional (Claude plan) spend
    expect(await h.ctx.meter.teamBlocked("desk_a")).toBeNull();
    await h.ctx.meter.record({ source: "chat", chatId: "desk_a" }, "claude-sonnet-5-5", 0.6);

    const view = (await call("GET", "/chats/desk_a/budget")).body;
    expect(view.dayUsd).toBeCloseTo(2.1, 5);
    expect(view.blocked).toContain("daily budget ($2)");

    const refused = await call("POST", "/runs", { chatId: "desk_a", prompt: "key today's invoices" });
    expect(refused.status).toBe(429);
    expect(refused.body.error).toContain("daily budget ($2)");
    expect((await call("POST", "/loops", { chatId: "desk_a", goal: "reconcile the ledger" })).status).toBe(429);
    // the model gateway refuses the team's calls too, with the same reason
    const res = await meteredCall(h.ctx.env, h.ctx.meter, { source: "chat", chatId: "desk_a" }, "/v1/messages", ask);
    expect(res.status).toBe(429);
    expect(JSON.stringify(await res.json())).toContain("daily budget");

    // desk B has no budget of its own
    const ok = await call("POST", "/runs", { chatId: "desk_b", prompt: "file the scans" });
    expect(ok.status).toBe(200);
    await until(async () => (await h.ctx.db.prepare("SELECT status FROM runs WHERE id = ?").bind(ok.body.runId).first<{ status: string }>())?.status === "done", 5000);

    // spend older than 24 hours no longer counts
    await h.ctx.db.prepare("UPDATE spend SET at = ? WHERE chat_id = 'desk_a'").bind(new Date(Date.now() - 25 * 3600_000).toISOString()).run();
    expect(await h.ctx.meter.teamBlocked("desk_a")).toBeNull();
    await finish(h);
  });

  it("routines of a team over its limit don't fire; other teams' do", async () => {
    const { h, call } = await setup();
    const soon = new Date(Date.now() + 5 * 60_000).toISOString();
    const later = new Date(Date.now() + 6 * 60_000);
    const a = await createRoutine(h.ctx, { chatId: "desk_a", name: "Daily close", runAt: soon, timezone: "UTC", prompt: "close the day" });
    const b = await createRoutine(h.ctx, { chatId: "desk_b", name: "Daily close", runAt: soon, timezone: "UTC", prompt: "close the day" });
    await call("PUT", "/chats/desk_a/budget", { dailyUsd: 1 });
    await h.ctx.meter.record({ source: "run", chatId: "desk_a" }, "claude-sonnet-5-5", 1);
    expect(await tick(h.ctx, later)).toEqual([b.id]);
    // the one-off waits for the budget, it isn't dropped
    expect(await h.ctx.db.prepare("SELECT id FROM routines WHERE id = ?").bind(a.id).first()).toBeTruthy();
    await call("PUT", "/chats/desk_a/budget", { dailyUsd: 10 });
    expect(await tick(h.ctx, later)).toEqual([a.id]);
    await finish(h);
  });

  it("the global caps and the kill switch still apply to a team under its own limit", async () => {
    const { h, call } = await setup();
    await call("PUT", "/chats/desk_b/budget", { dailyUsd: 100 });
    await h.ctx.meter.setLimits({ dailyUsd: 1 });
    await h.ctx.meter.record({ source: "run", chatId: "desk_a" }, "claude-sonnet-5-5", 1.2);
    expect(await h.ctx.meter.teamBlocked("desk_b")).toBeNull();
    expect(await h.ctx.meter.blockedFor("desk_b")).toContain("daily spend cap");
    expect((await meteredCall(h.ctx.env, h.ctx.meter, { source: "chat", chatId: "desk_b" }, "/v1/messages", ask)).status).toBe(429);
    await h.ctx.meter.setLimits({ dailyUsd: 0 });
    await call("POST", "/control/stop-all");
    expect((await call("POST", "/runs", { chatId: "desk_b", prompt: "file the scans" })).status).toBeGreaterThanOrEqual(400);
    await call("POST", "/control/resume");
    await finish(h);
  });
});
