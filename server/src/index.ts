import Anthropic from "@anthropic-ai/sdk";
import { createHmac } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { type StartRunInput, confirmTool, needAgentAuth, replyToRun, startRun, stopRun, streamRun, upsertBot, upsertChat } from "./agents.ts";
import { buildDigest, ensureStore, normPath, parseSkill, readFile } from "./brain.ts";
import type { Ctx } from "./context.ts";
import { saveEnvValue } from "./env.ts";
import type { BotRecord, ChatRecord } from "./db.ts";
import { getBot } from "./db.ts";
import { HttpError, bad, isAuthorized, json, notFound, nowIso, readJson, safeEqual } from "./http.ts";
import { type EditInput, type FeedbackInput, approve, applyOp, forget, learnFromEdit, listLearning, recordFeedback, recordSkillUses, reject_, runRetro, undo } from "./learning.ts";
import { type GoalInput, createGoal, getGoal, goalView, listGoals, updateGoal } from "./goals.ts";
import { type OutcomeResult, setOutcome } from "./outcomes.ts";
import { editText, hostPath, listDir, readText, writeText } from "./machine.ts";
import { decideCommand, decideWrite } from "./policy.ts";
import { type StartLoopInput, loopView, pauseLoop, resumeLoop, startLoop, steerLoop, stopLoop } from "./loops.ts";
import { proxyMessages } from "./proxy.ts";
import { ANTHROPIC_URL, callProvider, checkProviderUrl, providerOf } from "./gateway.ts";
import { MODES } from "./models.ts";
import { HEARTBEAT_FILE, HEARTBEAT_TEMPLATE, type HeartbeatSettings, type RoutineInput, createRoutine, deleteRoutine, getHeartbeat, listRoutines, rememberTimeZone, runRoutineNow, setHeartbeat, setRoutinePaused } from "./routines.ts";
import { type TriggerInput, createTrigger, deleteTrigger, deliver, deliveryResponse, getTrigger, listTriggers, rotateTrigger, triggerEvents, updateTrigger } from "./triggers.ts";
import { teamBox } from "./team.ts";
import { audit, auditCsv, auditRows } from "./audit.ts";
import { isHalted, notHalted, resumeAll, stopAll } from "./queue.ts";
import { configureTelegram, disableTelegram, telegramStatus, unpairTelegram, webhook as telegramWebhook } from "./telegram.ts";

type Handler = (args: { req: Request; ctx: Ctx; params: Record<string, string>; url: URL }) => Promise<Response>;

interface Route {
  method: string;
  pattern: RegExp;
  keys: string[];
  handler: Handler;
  public?: boolean;
}

const routes: Route[] = [];
function route(method: string, path: string, handler: Handler, opts: { public?: boolean } = {}) {
  const keys: string[] = [];
  const pattern = new RegExp("^" + path.replace(/:([a-z_]+)(\*)?/gi, (_, k, star) => (keys.push(k), star ? "(.*)" : "([^/]+)")) + "$");
  routes.push({ method, pattern, keys, handler, public: opts.public });
}

// ---- health / pairing ----
route("GET", "/health", async ({ ctx }) => {
  const p = providerOf(ctx.env);
  return json({
    ok: true,
    apiKey: !!ctx.env.ANTHROPIC_API_KEY,
    provider: { kind: p.kind, host: hostOf(p.baseUrl), models: p.models },
    subscription: !!ctx.env.CLAUDE_CODE_OAUTH_TOKEN,
    halted: await isHalted(ctx),
    spend: await spendView(ctx),
    push: !!ctx.env.APNS_KEY_P8,
    selfHosted: true,
    machine: await ctx.runtime.status(),
  });
});

// ---- model provider (gateway.ts) ----
const configFile = (ctx: Ctx) => ctx.env.ENV_FILE ?? `${ctx.env.DATA_DIR}/forge.env`;
function hostOf(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return "";
  }
}
function providerView(ctx: Ctx) {
  const p = providerOf(ctx.env);
  return { kind: p.kind, baseUrl: p.baseUrl, models: p.models, hasKey: !!p.apiKey, subscription: !!ctx.env.CLAUDE_CODE_OAUTH_TOKEN, allowPrivate: ctx.env.ALLOW_PRIVATE_PROVIDER === "1" };
}

/** Save the Claude API key from the app: checked against the API, kept only in the server's config file. */
route("PUT", "/settings/api-key", async ({ req, ctx }) => {
  const { key } = await readJson<{ key?: string }>(req);
  const k = String(key ?? "").trim();
  if (!/^sk-ant-[A-Za-z0-9_-]{20,300}$/.test(k)) bad("that doesn't look like an Anthropic API key (sk-ant-…)");
  const base = ctx.env.MODEL_PROVIDER === "openai" ? ANTHROPIC_URL : ctx.env.ANTHROPIC_BASE_URL.replace(/\/+$/, "");
  const check = await fetch(`${base}/v1/models?limit=1`, {
    headers: { "x-api-key": k, "anthropic-version": "2023-06-01" },
    signal: AbortSignal.timeout(15_000),
  }).catch(() => null);
  if (!check) throw new HttpError(502, "the server couldn't reach the Claude API to check the key");
  if (check.status === 401 || check.status === 403) bad("Claude rejected that key");
  if (!check.ok) throw new HttpError(502, `the Claude API answered ${check.status} while checking the key`);
  const file = configFile(ctx);
  saveEnvValue(file, "MODEL_PROVIDER", "anthropic");
  saveEnvValue(file, "MODEL_BASE_URL", base);
  saveEnvValue(file, "MODEL_API_KEY", k);
  Object.assign(ctx.env, { MODEL_PROVIDER: "anthropic", ANTHROPIC_BASE_URL: base, ANTHROPIC_API_KEY: k });
  await audit(ctx.db, { actor: "app", action: "settings.api_key", target: hostOf(base) });
  return json({ ok: true, apiKey: true });
});

route("GET", "/settings/provider", async ({ ctx }) => json(providerView(ctx)));

// ---- Telegram: one BotFather bot speaks for every Forge bot (telegram.ts) ----
route("GET", "/settings/telegram", async ({ ctx }) => json(await telegramStatus(ctx)));
/** Check a BotFather token, keep it in forge.env, start answering, and hand back a one-time pairing code. */
route("PUT", "/settings/telegram", async ({ req, ctx }) => {
  const { token } = await readJson<{ token?: string }>(req);
  return json(await configureTelegram(ctx, String(token ?? "")));
});
route("DELETE", "/settings/telegram", async ({ ctx }) => json(await disableTelegram(ctx)));
/** Forget the paired Telegram user; returns a new pairing code. */
route("POST", "/settings/telegram/unpair", async ({ ctx }) => json(await unpairTelegram(ctx)));
route("POST", "/hooks/telegram/:secret", async ({ req, ctx, params }) => telegramWebhook(ctx, params.secret, req), { public: true });

/**
 * Point Forge at any Anthropic- or OpenAI-compatible endpoint. The server makes one tiny test call with the
 * Fast model before saving; the key is kept only in the server's config file.
 */
route("PUT", "/settings/provider", async ({ req, ctx }) => {
  const b = await readJson<{ kind?: string; baseUrl?: string; apiKey?: string; models?: Partial<Record<"fast" | "build" | "deep", string>> }>(req);
  if (b.kind !== "anthropic" && b.kind !== "openai") bad('kind must be "anthropic" or "openai"');
  const allowPrivate = ctx.env.ALLOW_PRIVATE_PROVIDER === "1";
  const rawUrl = (b.baseUrl ?? "").trim() || (b.kind === "anthropic" ? ANTHROPIC_URL : "");
  if (!rawUrl) bad("baseUrl required (for example https://api.openai.com/v1)");
  const baseUrl = await checkProviderUrl(rawUrl, allowPrivate).catch((e: Error) => bad(e.message));
  const models: Record<string, string> = {};
  for (const m of ["fast", "build", "deep"] as const) {
    const v = String(b.models?.[m] ?? "").trim();
    if (v.length > 200 || /[\s"'\\]/.test(v)) bad(`invalid model name for ${m}`);
    if (!v && b.kind === "openai") bad(`name the provider's model for ${m} (Fast, Build and Deep)`);
    models[m] = v;
  }
  const key = String(b.apiKey ?? "").trim();
  if (/[\r\n\s]/.test(key) || key.length > 500) bad("invalid API key");
  // never send the saved key to a different host: a new endpoint needs its key
  if (!key && hostOf(baseUrl) !== hostOf(providerOf(ctx.env).baseUrl)) bad("enter the API key for this endpoint");
  if (!key && !ctx.env.ANTHROPIC_API_KEY) bad("enter the API key for this endpoint");
  const candidate = { ...ctx.env, MODEL_PROVIDER: b.kind, ANTHROPIC_BASE_URL: baseUrl, ANTHROPIC_API_KEY: key || ctx.env.ANTHROPIC_API_KEY, MODEL_FAST: models.fast, MODEL_BUILD: models.build, MODEL_DEEP: models.deep };
  const test = await callProvider(candidate, "/v1/messages", {
    method: "POST",
    body: JSON.stringify({ model: MODES.fast.model, max_tokens: 16, messages: [{ role: "user", content: "Reply with OK." }] }),
    signal: AbortSignal.timeout(30_000),
  }).catch((e: Error) => {
    throw new HttpError(502, `couldn't reach ${hostOf(baseUrl)}: ${String(e.message).slice(0, 200)}`);
  });
  if (!test.ok) {
    const err = (await test.json().catch(() => ({}))) as { error?: { message?: string } };
    bad(`the provider answered ${test.status}: ${String(err.error?.message ?? "").slice(0, 300) || "no details"}`);
  }
  const file = configFile(ctx);
  saveEnvValue(file, "MODEL_PROVIDER", b.kind);
  saveEnvValue(file, "MODEL_BASE_URL", baseUrl);
  if (key) saveEnvValue(file, "MODEL_API_KEY", key);
  saveEnvValue(file, "MODEL_FAST", models.fast);
  saveEnvValue(file, "MODEL_BUILD", models.build);
  saveEnvValue(file, "MODEL_DEEP", models.deep);
  Object.assign(ctx.env, candidate);
  await audit(ctx.db, { actor: "app", action: "settings.provider", target: hostOf(baseUrl), detail: { kind: b.kind, models, newKey: !!key } });
  return json(providerView(ctx));
});

/**
 * Your Claude subscription for Claude Code on the team machines (background runs, loop workers, routines):
 * a token from `claude setup-token` on your own computer. The app's chat and the server's own calls still use
 * the model provider above: Anthropic only documents subscription login for Claude Code itself.
 */
route("PUT", "/settings/subscription", async ({ req, ctx }) => {
  const { token } = await readJson<{ token?: string }>(req);
  const t = String(token ?? "").trim();
  if (!/^sk-ant-oat\d{2}-[A-Za-z0-9_-]{20,500}$/.test(t)) bad("that doesn't look like a token from `claude setup-token` (sk-ant-oat01-…)");
  saveEnvValue(configFile(ctx), "CLAUDE_CODE_OAUTH_TOKEN", t);
  ctx.env.CLAUDE_CODE_OAUTH_TOKEN = t;
  await audit(ctx.db, { actor: "app", action: "settings.subscription.set" });
  return json(providerView(ctx));
});
route("DELETE", "/settings/subscription", async ({ ctx }) => {
  saveEnvValue(configFile(ctx), "CLAUDE_CODE_OAUTH_TOKEN", "");
  ctx.env.CLAUDE_CODE_OAUTH_TOKEN = undefined;
  await audit(ctx.db, { actor: "app", action: "settings.subscription.remove" });
  return json(providerView(ctx));
});

/** Model calls need the provider's key: say so plainly instead of sending a placeholder upstream. */
function needKey(ctx: Ctx): void {
  if (!ctx.env.ANTHROPIC_API_KEY) throw new HttpError(409, "No model API key on your server yet. Add it in the app: Settings → Model provider.");
}
/** Claude Code on the team machines can also run on your Claude subscription. */

route("POST", "/v1/messages", async ({ req, ctx }) => {
  needKey(ctx);
  return proxyMessages(ctx.client, await readJson(req), req.signal);
});

// ---- bots & chats ----
route("PUT", "/bots/:id", async ({ req, ctx, params }) => {
  const bot = await readJson<BotRecord>(req);
  if (bot.id !== params.id) bad("id mismatch");
  return json(await upsertBot(ctx, bot));
});
route("PUT", "/chats/:id", async ({ req, ctx, params }) => {
  const chat = await readJson<ChatRecord>(req);
  if (chat.id !== params.id) bad("id mismatch");
  return json(await upsertChat(ctx, chat));
});

// ---- cloud runs (agent sessions on the team machine) ----
route("POST", "/runs", async ({ req, ctx }) => {
  needAgentAuth(ctx);
  await notHalted(ctx);
  return json(await startRun(ctx, await readJson<StartRunInput>(req)));
});
route("GET", "/runs/:id/stream", async ({ req, ctx, params }) => streamRun(ctx, params.id, req.signal));
route("POST", "/runs/:id/reply", async ({ req, ctx, params }) => {
  const { text, mode } = await readJson<{ text: string; mode?: string }>(req);
  if (params.id.startsWith("loop_")) return json(await steerLoop(ctx, params.id, text ?? "")); // a reply to a loop is a steer
  if (mode !== undefined && mode !== "queue" && mode !== "interrupt" && mode !== "steer") bad('mode must be "queue", "interrupt" or "steer"');
  return json({ ok: true, ...(await replyToRun(ctx, params.id, text ?? "", mode)) });
});
route("POST", "/runs/:id/confirm", async ({ req, ctx, params }) => {
  const { toolUseId, allow } = await readJson<{ toolUseId: string; allow: boolean }>(req);
  if (!toolUseId) bad("toolUseId required");
  await confirmTool(ctx, params.id, toolUseId, !!allow);
  return json({ ok: true });
});
/** The user's verdict on a finished run, for the Coach (and, later, evals). */
route("POST", "/runs/:id/outcome", async ({ req, ctx, params }) => {
  const { result, note } = await readJson<{ result: OutcomeResult; note?: string }>(req);
  return json({ ok: true, outcome: await setOutcome(ctx, params.id, { result, note, source: "user" }) });
});
route("POST", "/runs/:id/stop", async ({ ctx, params }) => {
  if (params.id.startsWith("loop_")) await stopLoop(ctx, params.id);
  else await stopRun(ctx, params.id);
  return json({ ok: true });
});

// ---- loop mode: a Master drives the workers in loops until the goal is met ----
route("POST", "/loops", async ({ req, ctx }) => {
  needKey(ctx);
  await notHalted(ctx);
  return json(await startLoop(ctx, await readJson<StartLoopInput>(req)));
});
route("GET", "/loops/:id", async ({ ctx, params }) => json(await loopView(ctx, params.id)));
route("POST", "/loops/:id/steer", async ({ req, ctx, params }) => {
  const { text } = await readJson<{ text: string }>(req);
  return json(await steerLoop(ctx, params.id, text ?? ""));
});
route("POST", "/loops/:id/pause", async ({ ctx, params }) => json(await pauseLoop(ctx, params.id)));
route("POST", "/loops/:id/resume", async ({ req, ctx, params }) => {
  needKey(ctx);
  await notHalted(ctx);
  const body = await readJson<{ extraLoops?: number; extraBudgetUsd?: number }>(req).catch(() => ({}));
  return json(await resumeLoop(ctx, params.id, body));
});
route("POST", "/loops/:id/stop", async ({ ctx, params }) => {
  await stopLoop(ctx, params.id);
  return json({ ok: true });
});
route("GET", "/runs", async ({ ctx, url }) => {
  const chat = url.searchParams.get("chat");
  const q = chat
    ? ctx.db.prepare("SELECT * FROM runs WHERE chat_id = ? ORDER BY created_at DESC LIMIT 50").bind(chat)
    : ctx.db.prepare("SELECT * FROM runs ORDER BY created_at DESC LIMIT 50");
  return json((await q.all()).results);
});

// ---- routines ----
route("GET", "/routines", async ({ ctx, url }) => json(await listRoutines(ctx, url.searchParams.get("chatId") ?? undefined)));
route("POST", "/routines", async ({ req, ctx }) => {
  const input = await readJson<RoutineInput>(req);
  await rememberTimeZone(ctx, input.timezone);
  const r = await createRoutine(ctx, input);
  await audit(ctx.db, { actor: "app", action: "schedule.create", target: r.id, detail: { chat: input.chatId, name: input.name } });
  return json(r);
});
route("PATCH", "/routines/:id", async ({ req, ctx, params }) => {
  const { paused } = await readJson<{ paused: boolean }>(req);
  await setRoutinePaused(ctx, params.id, !!paused);
  return json({ ok: true });
});
route("POST", "/routines/:id/run", async ({ ctx, params }) => {
  needAgentAuth(ctx);
  await notHalted(ctx);
  return json(await runRoutineNow(ctx, params.id));
});
route("DELETE", "/routines/:id", async ({ ctx, params }) => {
  await deleteRoutine(ctx, params.id);
  await audit(ctx.db, { actor: "app", action: "schedule.delete", target: params.id });
  return json({ ok: true });
});

// ---- goals: outcomes a chat's team keeps working toward, measured on a cadence ----
route("GET", "/goals", async ({ ctx, url }) => json(await listGoals(ctx, url.searchParams.get("chatId") ?? undefined)));
route("GET", "/goals/:id", async ({ ctx, params }) => json(await goalView(ctx, await getGoal(ctx, params.id))));
route("POST", "/goals", async ({ req, ctx }) => {
  const input = await readJson<GoalInput>(req);
  if (input.timezone) await rememberTimeZone(ctx, input.timezone);
  return json(await createGoal(ctx, input));
});
route("PATCH", "/goals/:id", async ({ req, ctx, params }) => json(await updateGoal(ctx, params.id, await readJson(req))));
/** Run the goal's review now instead of waiting for its cadence. */
route("POST", "/goals/:id/review", async ({ ctx, params }) => {
  const g = await getGoal(ctx, params.id);
  if (!g.routine_id) bad("this goal is archived");
  needAgentAuth(ctx);
  await notHalted(ctx);
  return json(await runRoutineNow(ctx, g.routine_id));
});

// ---- heartbeat: a chat's bots check in on a schedule, quietly when nothing needs doing ----
route("GET", "/chats/:id/heartbeat", async ({ ctx, params }) => json(await getHeartbeat(ctx, params.id)));
route("PUT", "/chats/:id/heartbeat", async ({ req, ctx, params }) => json(await setHeartbeat(ctx, params.id, await readJson<HeartbeatSettings>(req))));
/** The checklist every heartbeat reads (/workspace/HEARTBEAT.md); the starter text until one exists. */
route("GET", "/chats/:id/heartbeat/checklist", async ({ ctx, params }) => {
  const { box } = await teamBox(ctx, params.id);
  const full = hostPath(box, HEARTBEAT_FILE, []).full;
  return json(existsSync(full) ? { content: readFileSync(full, "utf8"), exists: true } : { content: HEARTBEAT_TEMPLATE, exists: false });
});
route("PUT", "/chats/:id/heartbeat/checklist", async ({ req, ctx, params }) => {
  const { content } = await readJson<{ content: string }>(req);
  if (typeof content !== "string" || content.length > 100_000) bad("content must be text under 100 KB");
  const { box } = await teamBox(ctx, params.id);
  writeText(hostPath(box, HEARTBEAT_FILE, []).full, content);
  await audit(ctx.db, { actor: "app", action: "file_write", target: HEARTBEAT_FILE, detail: { chat: params.id } });
  return json({ ok: true });
});

// ---- event triggers: webhooks that start runs ----
function publicBase(ctx: Ctx, req: Request, url: URL): string {
  return (ctx.env.PUBLIC_URL ?? `${req.headers.get("x-forwarded-proto") ?? url.protocol.replace(":", "")}://${req.headers.get("x-forwarded-host") ?? url.host}`).replace(/\/+$/, "");
}
route("GET", "/triggers", async ({ req, ctx, url }) => json(await listTriggers(ctx, publicBase(ctx, req, url))));
route("POST", "/triggers", async ({ req, ctx, url }) => json(await createTrigger(ctx, await readJson<TriggerInput>(req), publicBase(ctx, req, url))));
route("PATCH", "/triggers/:id", async ({ req, ctx, params, url }) => json(await updateTrigger(ctx, params.id, await readJson<Partial<TriggerInput> & { enabled?: boolean }>(req), publicBase(ctx, req, url))));
route("POST", "/triggers/:id/rotate", async ({ ctx, params }) => json({ secret: await rotateTrigger(ctx, params.id) }));
route("GET", "/triggers/:id/events", async ({ ctx, params }) => json(await triggerEvents(ctx, params.id)));
route("DELETE", "/triggers/:id", async ({ ctx, params }) => {
  await deleteTrigger(ctx, params.id);
  return json({ ok: true });
});
route("POST", "/triggers/:id/test", async ({ req, ctx, params, url }) => {
  needAgentAuth(ctx);
  await getTrigger(ctx, params.id);
  return deliveryResponse(await deliver(ctx, params.id, req, url, { test: true }));
});
// public: authenticated by the trigger's own key or signature, not the app token
route("POST", "/hooks/:id", async ({ req, ctx, params, url }) => deliveryResponse(await deliver(ctx, params.id, req, url)), { public: true });

// ---- feed & devices ----
route("GET", "/feed", async ({ ctx, url }) => {
  const since = Number(url.searchParams.get("since") ?? "0") || 0;
  const rows = (
    await ctx.db.prepare("SELECT seq, chat_id, kind, json, created_at FROM feed WHERE seq > ? ORDER BY seq LIMIT 500").bind(since).all<{ seq: number; chat_id: string | null; kind: string; json: string; created_at: string }>()
  ).results;
  return json(rows.map((r) => ({ seq: r.seq, chatId: r.chat_id, kind: r.kind, data: JSON.parse(r.json), at: r.created_at })));
});
route("POST", "/devices", async ({ req, ctx }) => {
  const { token } = await readJson<{ token: string }>(req);
  if (!token || !/^[0-9a-fA-F]{32,200}$/.test(token)) bad("invalid device token");
  await ctx.db.prepare("INSERT OR IGNORE INTO devices (token, created_at) VALUES (?, ?)").bind(token, nowIso()).run();
  return json({ ok: true });
});

// ---- brain (shared memory & skills) ----
route("GET", "/brain/digest", async ({ ctx, url }) => json(await buildDigest(ctx.brain, url.searchParams.get("bot") ?? undefined, url.searchParams.get("chat") ?? undefined)));
route("GET", "/skills/:name", async ({ ctx, params }) => {
  const skills = await ensureStore(ctx.brain, "skills");
  const file = await readFile(ctx.brain, skills.id, normPath(`/${params.name.replace(/\.md$/, "")}.md`));
  if (!file || !parseSkill(file.content)) notFound("skill not found");
  return json({ name: params.name, content: file.content, versionId: file.versionId });
});
route("POST", "/brain/ops", async ({ req, ctx }) => {
  const body = await readJson<{
    op: "remember" | "propose_skill";
    botId?: string;
    chatId?: string;
    store?: "you" | "team" | "bot";
    path?: string;
    note?: string;
    name?: string;
    description?: string;
    whenToUse?: string;
    body?: string;
    reason?: string;
  }>(req);
  if (body.op === "remember") {
    if (!body.note?.trim()) bad("note required");
    const store = body.store ?? "bot";
    const path = body.path?.trim() || (store === "you" ? "/preferences.md" : "/notes.md");
    // append to the file so a remember never clobbers what's there
    const target = store === "you" ? await ensureStore(ctx.brain, "you") : store === "team" ? await ensureStore(ctx.brain, "team", body.chatId) : await ensureStore(ctx.brain, "bot", body.botId);
    const existing = await readFile(ctx.brain, target.id, normPath(path));
    const line = `- ${body.note.trim().replace(/\s+/g, " ")}`;
    const content = existing ? `${existing.content.trimEnd()}\n${line}\n` : `${line}\n`;
    return json(await applyOp(ctx, { kind: "memory", store, botId: body.botId, chatId: body.chatId, path, content, action: "upsert", reason: body.reason ?? "noted during chat" }, "bot"));
  }
  if (body.op === "propose_skill") {
    if (!body.name || !body.body) bad("name and body required");
    return json(
      await applyOp(
        ctx,
        { kind: "skill", name: body.name, description: body.description ?? "", whenToUse: body.whenToUse ?? "", body: body.body, action: "create", reason: body.reason ?? "proposed during chat", botId: body.botId, chatId: body.chatId },
        "bot",
      ),
    );
  }
  bad("unknown op");
});
route("POST", "/skill-uses", async ({ req, ctx }) => {
  const { messageId, uses } = await readJson<{ messageId: string; uses: { skill: string; versionId: string }[] }>(req);
  if (!messageId || !Array.isArray(uses)) bad("messageId and uses required");
  await recordSkillUses(ctx.db, messageId, uses);
  return json({ ok: true });
});
route("POST", "/feedback", async ({ req, ctx }) => {
  const f = await readJson<FeedbackInput>(req);
  if (!f.messageId || ![1, -1, 0].includes(f.rating)) bad("messageId and rating (1, -1, 0) required");
  return json(await recordFeedback(ctx, f));
});
/** The user rewrote a bot's reply: the Coach turns the difference into a preference (answers now, learns in the background). */
route("POST", "/feedback/edit", async ({ req, ctx }) => {
  const e = await readJson<EditInput>(req);
  if (!e.chatId || !e.botId || !e.before?.trim() || !e.after?.trim()) bad("chatId, botId, before and after required");
  if (e.before.trim() === e.after.trim()) bad("nothing changed");
  if (!(await getBot(ctx.db, e.botId))) notFound("bot not synced");
  ctx.defer(learnFromEdit(ctx, e));
  return json({ ok: true, queued: true }, 202);
});
route("POST", "/retro", async ({ req, ctx }) => {
  const body = await readJson<{ chatId: string; transcript: string; signals?: string }>(req);
  if (!body.chatId || !body.transcript?.trim()) bad("chatId and transcript required");
  // the Coach can take a while; answer now, results arrive in the learning feed
  ctx.defer(runRetro(ctx, body));
  return json({ ok: true, queued: true }, 202);
});
route("GET", "/learning", async ({ ctx, url }) => json(await listLearning(ctx.db, 200, url.searchParams.get("status") ?? undefined)));
route("POST", "/learning/:id/:action", async ({ ctx, params }) => {
  switch (params.action) {
    case "approve":
      return json(await approve(ctx, params.id));
    case "reject":
      return json(await reject_(ctx, params.id));
    case "undo":
      return json(await undo(ctx, params.id));
    case "forget":
      return json(await forget(ctx, params.id));
    default:
      notFound("unknown action");
  }
});

// ---- the team machine ----
route("GET", "/machine", async ({ ctx }) => json(await ctx.runtime.status()));

async function botPolicy(ctx: Ctx, botId?: string) {
  if (!botId) return { policy: undefined, name: undefined };
  const b = await getBot(ctx.db, botId);
  return { policy: b?.bot.machine, name: b?.bot.name };
}

/** Run a command on the team machine. Streams SSE: output, approval, approval_result, denied, exit. */
route("POST", "/chats/:id/machine/exec", async ({ req, ctx, params }) => {
  const body = await readJson<{ command: string; timeoutS?: number; background?: boolean; botId?: string }>(req);
  const command = String(body.command ?? "");
  if (!command.trim()) bad("command required");
  if (command.length > 100_000) bad("command too long");
  const { policy, name } = await botPolicy(ctx, body.botId);
  const decision = decideCommand(policy, command);
  const { box } = await teamBox(ctx, params.id);
  const enc = new TextEncoder();
  const abort = new AbortController();
  req.signal.addEventListener("abort", () => abort.abort(), { once: true });
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      let open = true;
      const send = (e: Record<string, unknown>) => open && controller.enqueue(enc.encode(`data: ${JSON.stringify(e)}\n\n`));
      try {
        if (decision.action === "deny") {
          send({ type: "denied", reason: decision.reason });
          return;
        }
        if (decision.action === "ask") {
          const allowed = await ctx.approvals.request(
            { chatId: params.id, botId: body.botId, botName: name, tool: "bash", command, reason: decision.reason },
            (id) => send({ type: "approval", id, command, reason: decision.reason }),
            abort.signal,
          );
          send({ type: "approval_result", allow: allowed });
          if (!allowed) {
            send({ type: "denied", reason: "the user did not approve this command" });
            return;
          }
        }
        await audit(ctx.db, { actor: `bot:${name}`, action: "exec", target: command.slice(0, 2000), detail: { chat: params.id, decision: decision.action } });
        const r = await ctx.runtime.shell(box, command, { timeoutS: body.timeoutS, background: body.background, signal: abort.signal, onOutput: (s, data) => send({ type: "output", stream: s, data }) });
        send({ type: "exit", ...r });
      } catch (e) {
        send({ type: "error", message: e instanceof HttpError ? e.message : String((e as Error).message ?? e) });
      } finally {
        open = false;
        controller.close();
      }
    },
    cancel() {
      abort.abort();
    },
  });
  return new Response(stream, { headers: { "content-type": "text/event-stream", "cache-control": "no-cache" } });
});

/** File tools: read | write | edit | list, under /workspace and /mnt/memory. */
route("POST", "/chats/:id/machine/files/:op", async ({ req, ctx, params }) => {
  const body = await readJson<{ path: string; offset?: number; limit?: number; content?: string; old?: string; new?: string; all?: boolean; botId?: string }>(req);
  const { box, mounts } = await teamBox(ctx, params.id);
  const { policy, name } = await botPolicy(ctx, body.botId);
  if (policy === "off") bad("machine access is off for this bot");
  const target = hostPath(box, String(body.path ?? ""), mounts);
  if (params.op === "read") return json(readText(target.full, body.offset, body.limit));
  if (params.op === "list") return json({ entries: listDir(target.full) });
  if (params.op !== "write" && params.op !== "edit") notFound("unknown file op");
  const virtual = String(body.path).startsWith("/") ? String(body.path) : `/workspace/${body.path}`;
  const decision = target.memoryStore?.endsWith(":ro") ? { action: "deny" as const, reason: "the skills library is read-only" } : decideWrite(policy, virtual);
  if (decision.action === "deny") bad(decision.reason);
  if (decision.action === "ask") {
    const ok = await ctx.approvals.request({ chatId: params.id, botId: body.botId, botName: name, tool: params.op === "write" ? "write_file" : "edit_file", command: virtual, reason: decision.reason }, undefined, req.signal);
    if (!ok) throw new HttpError(403, "the user did not approve this change");
  }
  await audit(ctx.db, { actor: `bot:${name}`, action: "file_write", target: virtual, detail: { chat: params.id, op: params.op } });
  if (params.op === "write") return json(writeText(target.full, String(body.content ?? "")));
  return json(editText(target.full, String(body.old ?? ""), String(body.new ?? ""), !!body.all));
});

route("POST", "/chats/:id/machine/reset", async ({ ctx, params }) => {
  await ctx.runtime.reset(params.id);
  await teamBox(ctx, params.id);
  return json({ ok: true });
});

route("POST", "/chats/:id/machine/preview", async ({ req, ctx, params, url }) => {
  const { port } = await readJson<{ port: number }>(req);
  if (!Number.isInteger(port) || port < 1 || port > 65535) bad("port must be 1-65535");
  await teamBox(ctx, params.id);
  const token = signPreview(ctx, params.id, port, Date.now() + 12 * 60 * 60 * 1000);
  return json({ url: `${publicBase(ctx, req, url)}/preview/${token}/` });
});

// ---- safety: spend caps, kill switch, audit ----
async function spendView(ctx: Ctx) {
  const t = await ctx.meter.totals();
  const round = (n: number) => Math.round(n * 10000) / 10000;
  return { hourUsd: round(t.hourUsd), dayUsd: round(t.dayUsd), subscriptionDayUsd: round(t.notionalDayUsd), limits: await ctx.meter.limits(), blocked: await ctx.meter.blocked() };
}
route("GET", "/settings/limits", async ({ ctx }) => json(await spendView(ctx)));
route("PUT", "/settings/limits", async ({ req, ctx }) => {
  const b = await readJson<{ dailyUsd?: number; hourlyUsd?: number; maxConcurrentRuns?: number }>(req);
  for (const k of ["dailyUsd", "hourlyUsd", "maxConcurrentRuns"] as const) {
    if (b[k] !== undefined && (typeof b[k] !== "number" || !Number.isFinite(b[k]) || b[k]! < 0)) bad(`${k} must be a number ≥ 0`);
  }
  const limits = await ctx.meter.setLimits(b);
  await audit(ctx.db, { actor: "app", action: "settings.limits", detail: limits });
  return json(await spendView(ctx));
});
/** Spend per day and per source, for the last N days. */
route("GET", "/spend", async ({ ctx, url }) => {
  const days = Math.max(1, Math.min(Number(url.searchParams.get("days") ?? 7) || 7, 90));
  const since = new Date(Date.now() - days * 86400_000).toISOString();
  const rows = (
    await ctx.db
      .prepare("SELECT substr(at, 1, 10) AS day, source, notional, ROUND(SUM(usd), 4) AS usd, COUNT(*) AS calls FROM spend WHERE at >= ? GROUP BY day, source, notional ORDER BY day")
      .bind(since)
      .all()
  ).results;
  return json({ since, rows });
});
route("POST", "/control/stop-all", async ({ ctx }) => json({ ok: true, ...(await stopAll(ctx)) }));
route("POST", "/control/resume", async ({ ctx }) => {
  await resumeAll(ctx);
  return json({ ok: true });
});
route("GET", "/audit", async ({ ctx, url }) => {
  const rows = await auditRows(ctx.db, { since: url.searchParams.get("since") ?? undefined, limit: Number(url.searchParams.get("limit") ?? 1000) });
  const format = url.searchParams.get("format") ?? "json";
  if (format === "csv") return new Response(auditCsv(rows), { headers: { "content-type": "text/csv; charset=utf-8", "content-disposition": 'attachment; filename="forge-audit.csv"' } });
  if (format === "jsonl") return new Response(rows.map((r) => JSON.stringify(r)).join("\n") + "\n", { headers: { "content-type": "application/x-ndjson" } });
  return json(rows);
});

// ---- approvals ----
route("GET", "/approvals", async ({ ctx, url }) => json(await ctx.approvals.list(url.searchParams.get("status") ?? undefined)));
route("POST", "/approvals/:id", async ({ req, ctx, params }) => {
  const { allow } = await readJson<{ allow: boolean }>(req);
  const row = await ctx.approvals.decide(params.id, !!allow);
  await audit(ctx.db, { actor: "app", action: allow ? "approval.allow" : "approval.deny", target: row.command ?? undefined, runId: row.run_id ?? undefined });
  return json(row);
});
/** New and decided approvals as they happen (the app keeps this open while in the foreground). */
route("GET", "/approvals/stream", async ({ req, ctx }) => {
  const enc = new TextEncoder();
  let cleanup = () => {};
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      const on = (row: unknown) => controller.enqueue(enc.encode(`data: ${JSON.stringify(row)}\n\n`));
      ctx.bus.on("approval", on);
      const ping = setInterval(() => controller.enqueue(enc.encode(": ping\n\n")), 15_000);
      cleanup = () => {
        clearInterval(ping);
        ctx.bus.off("approval", on);
      };
      req.signal.addEventListener("abort", () => {
        cleanup();
        try {
          controller.close();
        } catch {
          // closed
        }
      });
    },
    cancel() {
      cleanup();
    },
  });
  return new Response(body, { headers: { "content-type": "text/event-stream", "cache-control": "no-cache" } });
});

// ---- previews: a bot's dev server, opened in Safari (signed link, no app token) ----
for (const method of ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"]) {
  route(method, "/preview/:token/:rest*", async ({ req, ctx, params, url }) => proxyPreview(ctx, req, params.token, params.rest, url), { public: true });
}

export function signPreview(ctx: Ctx, chatId: string, port: number, expires: number): string {
  const payload = Buffer.from(JSON.stringify({ c: chatId, p: port, e: expires })).toString("base64url");
  const sig = createHmac("sha256", `preview:${ctx.env.APP_TOKEN}`).update(payload).digest("base64url").slice(0, 32);
  return `${payload}.${sig}`;
}

export function verifyPreview(ctx: Ctx, token: string): { chatId: string; port: number } | null {
  const [payload, sig] = token.split(".");
  if (!payload || !sig) return null;
  const want = createHmac("sha256", `preview:${ctx.env.APP_TOKEN}`).update(payload).digest("base64url").slice(0, 32);
  if (!safeEqual(sig, want)) return null;
  try {
    const p = JSON.parse(Buffer.from(payload, "base64url").toString()) as { c: string; p: number; e: number };
    return p.e > Date.now() ? { chatId: p.c, port: p.p } : null;
  } catch {
    return null;
  }
}

async function proxyPreview(ctx: Ctx, req: Request, token: string, rest: string, url: URL): Promise<Response> {
  const grant = verifyPreview(ctx, token);
  if (!grant) return new Response("This preview link expired. Open a new one from the app.", { status: 403 });
  const { box } = await teamBox(ctx, grant.chatId);
  const target = await ctx.runtime.previewTarget(box, grant.port);
  const headers = new Headers(req.headers);
  for (const h of ["host", "authorization", "cookie", "connection", "content-length", "accept-encoding"]) headers.delete(h);
  let upstream: Response;
  try {
    upstream = await fetch(`http://${target.host}:${target.port}/${rest}${url.search}`, {
      method: req.method,
      headers,
      body: req.method === "GET" || req.method === "HEAD" ? undefined : await req.arrayBuffer(),
      redirect: "manual",
      signal: req.signal,
    });
  } catch {
    return new Response(`Nothing is answering on port ${grant.port} in the team machine yet.`, { status: 502 });
  }
  const out = new Headers();
  for (const [k, v] of upstream.headers) if (!["content-encoding", "content-length", "transfer-encoding", "connection", "set-cookie"].includes(k)) out.set(k, v);
  const loc = upstream.headers.get("location");
  if (loc?.startsWith("/")) out.set("location", `/preview/${token}${loc}`);
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

export async function handle(req: Request, ctx: Ctx): Promise<Response> {
  const url = new URL(req.url);
  try {
    for (const r of routes) {
      if (r.method !== req.method) continue;
      const m = r.pattern.exec(url.pathname);
      if (!m) continue;
      if (!r.public && !isAuthorized(req, ctx.env.APP_TOKEN)) return json({ error: "unauthorized" }, 401);
      const params: Record<string, string> = {};
      r.keys.forEach((k, i) => (params[k] = decodeURIComponent(m[i + 1] ?? "")));
      return await r.handler({ req, ctx, params, url });
    }
    return json({ error: "not found" }, 404);
  } catch (e) {
    if (e instanceof HttpError) return json({ error: e.message }, e.status);
    if (e instanceof Anthropic.APIError) {
      return json({ error: e.message, upstream: true }, typeof e.status === "number" ? e.status : 502);
    }
    console.error(e);
    return json({ error: "internal error" }, 500);
  }
}
