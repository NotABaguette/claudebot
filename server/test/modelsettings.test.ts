import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { budgetUsd, draftRubric, harnessLimits, harnessWindowEnv, memberAgents, runMaxTurns, runTier } from "../src/agents.ts";
import { requestBody } from "../src/chatlane.ts";
import { compactAtChars, contextWindow } from "../src/compact.ts";
import { handle } from "../src/index.ts";
import { ALLOWED_MODELS, MODES } from "../src/models.ts";
import { DEFAULT_SETTINGS, callParams, currentModelSettings, effectiveTier, loadModelSettings } from "../src/modelsettings.ts";
import { sanitizeMessageRequest } from "../src/proxy.ts";
import { type Harness, makeHarness, req } from "./helpers.ts";

/**
 * Settings → Models: the owner tunes each tier (model, effort, thinking, context window, reply limit, compaction)
 * and the run defaults. With nothing set, every request is exactly what it was before the settings existed.
 */

let h: Harness;
const call = async (method: string, path: string, body?: unknown, token?: string | null) => {
  const r = await handle(token === undefined ? req(method, path, body) : req(method, path, body, token), h.ctx);
  return { status: r.status, body: (await r.json().catch(() => null)) as any };
};
const bot = (mode: "fast" | "build" | "deep") => ({ id: "b", name: "B", emoji: "x", role: "r", instructions: "", mode, machine: "off" as const, webSearch: false });
const chat = { id: "c1", title: "c", botIds: ["b"], isGroup: false, effectiveLeadId: "b" } as never;
const msgs = [{ role: "user" as const, content: [{ type: "text", text: "hi" }] }];
const strip = (b: Record<string, unknown>) => ({ model: b.model, max_tokens: b.max_tokens, output_config: b.output_config, thinking: b.thinking });

beforeEach(async () => {
  h = makeHarness();
  await loadModelSettings(h.ctx.db);
});
afterEach(async () => {
  await h.settle();
  // back to the defaults for the next test (the tier map is module state)
  await loadModelSettings(makeHarness().ctx.db);
});

describe("defaults are what Forge did before", () => {
  it("serves the defaults, the models each tier can use and the limits", async () => {
    const r = await call("GET", "/settings/models");
    expect(r.status).toBe(200);
    expect(r.body.settings).toEqual(DEFAULT_SETTINGS);
    expect(r.body.defaults).toEqual(DEFAULT_SETTINGS);
    expect(r.body.models.map((m: { id: string }) => m.id)).toEqual(["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-2"]);
    expect(r.body.models.every((m: { thinkingCap: boolean }) => m.thinkingCap === false)).toBe(true);
    expect(r.body.effective.run).toEqual({ budgetUsd: 2, maxTurns: 300 });
  });

  it("chat requests are unchanged per tier", () => {
    expect(strip(requestBody(bot("fast"), chat, [], msgs))).toEqual({ model: "claude-haiku-5-5", max_tokens: 8000, output_config: { effort: "low" }, thinking: { type: "disabled" } });
    expect(strip(requestBody(bot("build"), chat, [], msgs))).toEqual({ model: "claude-sonnet-5-5", max_tokens: 32000, output_config: { effort: "medium" }, thinking: { type: "adaptive", block_binding: { prefix_mismatch_behavior: "drop_block" } } });
    expect(strip(requestBody(bot("deep"), chat, [], msgs))).toEqual({
      model: "claude-opus-5-5",
      max_tokens: 64000,
      output_config: { effort: "high" },
      thinking: { type: "adaptive", display: "summarized", block_binding: { prefix_mismatch_behavior: "drop_block" } },
    });
  });

  it("direct calls, runs and the proxy are unchanged", async () => {
    expect(callParams({ tier: "deep", maxTokens: 16000, effort: "high" })).toEqual({ model: "claude-opus-5-5", max_tokens: 16000, output_config: { effort: "high" } });
    expect(callParams({ tier: "build", maxTokens: 8000, effort: "medium" })).toEqual({ model: "claude-sonnet-5-5", max_tokens: 8000, output_config: { effort: "medium" } });
    expect(callParams({ tier: "fast", maxTokens: 1200, effort: "low" })).toEqual({ model: "claude-haiku-5-5", max_tokens: 1200, output_config: { effort: "low" } });
    const s = currentModelSettings();
    for (const t of ["fast", "build", "deep"] as const) {
      const r = runTier(s, t);
      expect(r.thinking).toBeUndefined();
      expect(r.outputCap).toBeUndefined();
      expect(r.tier.model).toBe(MODES[t].model);
      expect(r.tier.effort).toBe(MODES[t].effort);
    }
    expect(budgetUsd(h.ctx.env)).toBe(2);
    expect(runMaxTurns(h.ctx.env)).toBe(300);
    expect(await harnessLimits(h.ctx.env, ["build", "deep"])).toBeUndefined();
    expect([...ALLOWED_MODELS].sort()).toEqual(["claude-haiku-5-5", "claude-opus-5-5", "claude-sonnet-5-5"]);
    expect(compactAtChars(1_000_000)).toBe(400_000 * 3);
    expect(memberAgents({ chat: { id: "c", title: "c", botIds: [] }, isGroup: true, primaryBot: {} as never, members: [{ id: "m", name: "M", role: "r", mode: "deep" }], botIds: [], storeNames: [] }).m.effort).toBeUndefined();
  });
});

describe("validation", () => {
  const bad = async (body: unknown, msg: RegExp) => {
    const r = await call("PUT", "/settings/models", body);
    expect(r.status).toBe(400);
    expect(r.body.error).toMatch(msg);
  };

  it("refuses unknown models, fields and tiers", async () => {
    await bad({ tiers: { deep: { model: "claude-opus-4-1" } } }, /model not allowed/);
    await bad({ tiers: { deep: { model: "gpt-5" } } }, /model not allowed/);
    await bad({ tiers: { deep: { temperature: 1 } } }, /unknown setting temperature/);
    await bad({ tiers: { turbo: {} } }, /unknown tier/);
    await bad({ other: 1 }, /unknown setting/);
  });

  it("refuses thinking settings the model doesn't take", async () => {
    await bad({ tiers: { deep: { thinking: "off" } } }, /can't turn thinking off/);
    await bad({ tiers: { build: { model: "claude-fable-5-2", thinking: "off" } } }, /can't turn thinking off/);
    await bad({ tiers: { build: { thinking: "off", effort: "xhigh" } } }, /effort high or below/);
    await bad({ tiers: { fast: { effort: "max" } } }, /effort high or below/); // fast's thinking is off by default
    await bad({ tiers: { deep: { effort: "extreme" } } }, /effort must be one of/);
    await bad({ tiers: { deep: { display: "full" } } }, /display must be one of/);
  });

  it("checks ranges and clamps the window to the model's maximum", async () => {
    await bad({ tiers: { deep: { maxOutputTokens: 200_000 } } }, /maxOutputTokens must be between 1024 and 128000/);
    await bad({ tiers: { deep: { maxOutputTokens: 5000.5 } } }, /whole number/);
    await bad({ tiers: { deep: { contextWindow: 1000 } } }, /at least 32000/);
    await bad({ tiers: { deep: { compactAtPct: 99 } } }, /between 40 and 95/);
    await bad({ run: { budgetUsd: 500 } }, /between 0.05 and 50/);
    await bad({ run: { maxTurns: 2 } }, /between 5 and 1000/);
    const r = await call("PUT", "/settings/models", { tiers: { deep: { contextWindow: 5_000_000 } } });
    expect(r.status).toBe(200);
    expect(r.body.settings.tiers.deep.contextWindow).toBe(1_000_000);
  });

  it("saves nothing when any part is wrong", async () => {
    await bad({ tiers: { deep: { effort: "max" }, build: { model: "nope" } } }, /model not allowed/);
    expect((await call("GET", "/settings/models")).body.settings).toEqual(DEFAULT_SETTINGS);
  });
});

describe("owner only", () => {
  it("needs the app token or a web session", async () => {
    expect((await call("GET", "/settings/models", undefined, null)).status).toBe(401);
    expect((await call("PUT", "/settings/models", { tiers: { deep: { effort: "max" } } }, null)).status).toBe(401);
    expect((await call("PUT", "/settings/models", { tiers: { deep: { effort: "max" } } }, "forge-run-not-the-app-token-123456")).status).toBe(401);
    expect((await call("POST", "/settings/models/reset", {}, null)).status).toBe(401);
    expect((await call("PUT", "/chats/c1/tuning", { deep: { effort: "max" } }, null)).status).toBe(401);
    expect(currentModelSettings().tiers.deep.effort).toBe("high");
  });

  it("a browser request without the app's header is refused", async () => {
    const login = await handle(new Request("https://forge.test/auth/session", { method: "POST", headers: { "content-type": "application/json", origin: "https://forge.test", "x-forge-csrf": "1" }, body: JSON.stringify({ token: h.ctx.env.APP_TOKEN }) }), h.ctx);
    const cookie = (login.headers.get("set-cookie") ?? "").split(";")[0];
    expect(cookie).toContain("=");
    const put = await handle(new Request("https://forge.test/settings/models", { method: "PUT", headers: { "content-type": "application/json", cookie }, body: JSON.stringify({ tiers: { deep: { effort: "max" } } }) }), h.ctx);
    expect(put.status).toBe(403);
    const ok = await handle(new Request("https://forge.test/settings/models", { method: "PUT", headers: { "content-type": "application/json", cookie, origin: "https://forge.test", "x-forge-csrf": "1" }, body: JSON.stringify({ tiers: { deep: { effort: "max" } } }) }), h.ctx);
    expect(ok.status).toBe(200);
  });
});

describe("applied everywhere", () => {
  it("moves a tier onto another model: the proxy's allowlist, chat requests, direct calls and pricing follow", async () => {
    const r = await call("PUT", "/settings/models", { tiers: { deep: { model: "claude-fable-5-2", effort: "max" } } });
    expect(r.status).toBe(200);
    expect(MODES.deep).toEqual({ model: "claude-fable-5-2", effort: "max" });
    expect(ALLOWED_MODELS.has("claude-fable-5-2")).toBe(true);
    expect(ALLOWED_MODELS.has("claude-opus-5-5")).toBe(false);
    expect(() => sanitizeMessageRequest({ model: "claude-opus-5-5", messages: msgs })).toThrow(/model not allowed/);
    expect(sanitizeMessageRequest({ model: "claude-fable-5-2", messages: msgs }).betas).toContain("server-side-fallback-2026-07-01");
    expect(strip(requestBody(bot("deep"), chat, [], msgs))).toMatchObject({ model: "claude-fable-5-2", output_config: { effort: "max" } });
    // the architect's call: the tier's model and (changed) effort; its own reply limit
    expect(callParams({ tier: "deep", maxTokens: 16000, effort: "high" })).toEqual({ model: "claude-fable-5-2", max_tokens: 16000, output_config: { effort: "max" } });
  });

  it("turns thinking off the way each model takes it, in chat, runs and direct calls", async () => {
    await call("PUT", "/settings/models", { tiers: { build: { thinking: "off" }, fast: { thinking: "adaptive", display: "summarized" } } });
    const build = requestBody(bot("build"), chat, [], msgs);
    expect(build.thinking).toEqual({ type: "between_tools" }); // Sonnet 5.5: no other field allowed with it
    expect(sanitizeMessageRequest(build).betas).not.toContain("thinking-binding-controls-2026-08-01");
    expect(callParams({ tier: "build", maxTokens: 8000, effort: "medium" }).thinking).toEqual({ type: "between_tools" });
    const fast = requestBody(bot("fast"), chat, [], msgs);
    expect(fast.thinking).toEqual({ type: "adaptive", display: "summarized", block_binding: { prefix_mismatch_behavior: "drop_block" } });
    const s = currentModelSettings();
    expect(runTier(s, "fast").thinking).toEqual({ type: "adaptive", display: "summarized" });
    // the SDK can't send between_tools: a Sonnet run keeps adaptive (no thinking option passed)
    expect(runTier(s, "build").thinking).toBeUndefined();
  });

  it("applies the reply limit, window, compaction point and run defaults", async () => {
    const r = await call("PUT", "/settings/models", {
      tiers: { build: { maxOutputTokens: 4000, contextWindow: 200_000, compactAtPct: 60 } },
      run: { budgetUsd: 7.5, maxTurns: 40 },
    });
    expect(r.body.effective.run).toEqual({ budgetUsd: 7.5, maxTurns: 40 });
    expect(requestBody(bot("build"), chat, [], msgs).max_tokens).toBe(4000);
    expect(callParams({ tier: "build", maxTokens: 8000, effort: "medium" }).max_tokens).toBe(4000);
    expect(callParams({ tier: "build", maxTokens: 400, effort: "low" }).max_tokens).toBe(400);
    expect(runTier(currentModelSettings(), "build").outputCap).toBe(4000);
    expect(await contextWindow(h.ctx.env, "claude-sonnet-5-5")).toMatchObject({ tokens: 200_000, source: "settings" });
    expect(compactAtChars(200_000, 0.6, true)).toBe(120_000 * 3);
    const limits = await harnessLimits(h.ctx.env, ["build"], currentModelSettings(), 4000);
    expect(limits).toEqual({ window: 200_000, maxOutput: 4000, compactPct: 60 });
    expect(harnessWindowEnv(limits!)).toMatchObject({ CLAUDE_CODE_AUTO_COMPACT_WINDOW: "200000", CLAUDE_CODE_MAX_OUTPUT_TOKENS: "4000", CLAUDE_AUTOCOMPACT_PCT_OVERRIDE: "60" });
    expect(budgetUsd(h.ctx.env)).toBe(7.5);
    expect(budgetUsd(h.ctx.env, 3)).toBe(3); // a run given its own budget keeps it
    expect(runMaxTurns(h.ctx.env)).toBe(40);
  });

  it("a 1M window lifts the 400k compaction ceiling", async () => {
    await call("PUT", "/settings/models", { tiers: { deep: { contextWindow: 1_000_000 } } });
    expect(await contextWindow(h.ctx.env, "claude-opus-5-5")).toMatchObject({ tokens: 1_000_000, source: "settings" });
    expect(compactAtChars(1_000_000, 0.74, true)).toBe(740_000 * 3);
  });

  it("a real direct call (the rubric) is sent with the tier's settings, read at the call", async () => {
    await call("PUT", "/settings/models", { tiers: { fast: { model: "claude-sonnet-5-5", effort: "xhigh", maxOutputTokens: 1024, thinking: "adaptive", display: "summarized" } } });
    h.messageReplies.push({ stop_reason: "end_turn", content: [{ type: "text", text: "- a" }] });
    await draftRubric(h.ctx, "write a report");
    const sent = h.calls.at(-1)!.args[0] as Record<string, unknown>;
    expect(strip(sent)).toEqual({ model: "claude-sonnet-5-5", max_tokens: 1024, output_config: { effort: "xhigh" }, thinking: { type: "adaptive", display: "summarized" } });
  });

  it("logs every change in the audit log", async () => {
    await call("PUT", "/settings/models", { tiers: { deep: { effort: "max" } } });
    await call("POST", "/settings/models/reset", { tier: "deep" });
    const rows = (await h.ctx.db.prepare("SELECT action, target, detail FROM audit WHERE action LIKE 'settings.models%' ORDER BY id").all<{ action: string; target: string | null; detail: string }>()).results;
    expect(rows.map((r) => r.action)).toEqual(["settings.models", "settings.models.reset"]);
    expect(JSON.parse(rows[0].detail).changed).toEqual({ "deep.effort": ["high", "max"] });
    expect(rows[1].target).toBe("deep");
    expect(currentModelSettings().tiers.deep).toEqual(DEFAULT_SETTINGS.tiers.deep);
  });

  it("reads the settings again at each use (not cached forever)", async () => {
    await call("PUT", "/settings/models", { tiers: { deep: { effort: "max" } } });
    // another process (or a restore) changed the stored value: the next load picks it up
    await h.ctx.db.prepare("UPDATE kv SET value = ? WHERE key = 'model-settings'").bind(JSON.stringify({ tiers: { deep: { effort: "low" } } })).run();
    expect((await loadModelSettings(h.ctx.db)).tiers.deep.effort).toBe("low");
    expect(MODES.deep.effort).toBe("low");
  });
});

describe("a chat's override", () => {
  beforeEach(async () => {
    await call("PUT", "/bots/b", { id: "b", name: "B", role: "r", mode: "deep" });
    await call("PUT", "/chats/c1", { id: "c1", title: "c", botIds: ["b"] });
  });

  it("changes effort, thinking and reply limit for one chat only", async () => {
    const r = await call("PUT", "/chats/c1/tuning", { deep: { effort: "max", maxOutputTokens: 100_000 }, build: { thinking: "off" } });
    expect(r.status).toBe(200);
    expect(r.body.effective.deep).toMatchObject({ effort: "max", maxOutputTokens: 100_000, overridden: ["effort", "maxOutputTokens"] });
    expect(r.body.effective.build.thinking).toBe("off");
    const tuned = { ...(chat as object), tuning: r.body.tuning } as never;
    expect(strip(requestBody(bot("deep"), tuned, [], msgs))).toMatchObject({ max_tokens: 100_000, output_config: { effort: "max" } });
    expect(strip(requestBody(bot("deep"), chat, [], msgs))).toMatchObject({ max_tokens: 64_000, output_config: { effort: "high" } });
    // the proxy lets a reply limit through up to what some tier or chat may use (64k floor)
    expect(runTier(currentModelSettings(), "deep", r.body.tuning)).toMatchObject({ outputCap: 100_000 });
    expect((await call("GET", "/chats/c1/tuning")).body.tuning).toEqual(r.body.tuning);
    const audit = await h.ctx.db.prepare("SELECT target FROM audit WHERE action = 'chat.tuning'").first<{ target: string }>();
    expect(audit?.target).toBe("c1");
  });

  it("is checked against the tier's model", async () => {
    expect((await call("PUT", "/chats/c1/tuning", { deep: { thinking: "off" } })).status).toBe(400);
    expect((await call("PUT", "/chats/c1/tuning", { deep: { model: "claude-fable-5-2" } })).status).toBe(400);
    expect((await call("PUT", "/chats/c1/tuning", { deep: { maxOutputTokens: 500_000 } })).status).toBe(400);
    expect((await call("PUT", "/chats/nope/tuning", {})).status).toBe(404);
  });

  it("survives a chat save, and a chat save can't set one", async () => {
    await call("PUT", "/chats/c1/tuning", { deep: { effort: "low" } });
    await call("PUT", "/chats/c1", { id: "c1", title: "renamed", botIds: ["b"], tuning: { deep: { effort: "max" } } });
    expect((await call("GET", "/chats/c1/tuning")).body.tuning).toEqual({ deep: { effort: "low" } });
    await call("PUT", "/chats/c1/tuning", null);
    expect((await call("GET", "/chats/c1/tuning")).body.tuning).toEqual({});
  });

  it("an override the tier no longer allows is ignored", async () => {
    await call("PUT", "/chats/c1/tuning", { build: { thinking: "off" } });
    await call("PUT", "/settings/models", { tiers: { build: { model: "claude-opus-5-5" } } });
    const t = effectiveTier(currentModelSettings(), "build", { build: { thinking: "off" } });
    expect(t.thinking).toBe("adaptive");
    expect(t.overridden).toEqual([]);
  });
});
