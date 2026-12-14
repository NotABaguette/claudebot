import { webStatus } from "./websearch.ts";
import Anthropic from "@anthropic-ai/sdk";
import { createHmac } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { type StartRunInput, budgetUsd, confirmTool, needAgentAuth, replyToRun, runBrief, runMaxTurns, startRun, stopRun, streamRun, upsertBot, upsertChat } from "./agents.ts";
import { buildDigest, ensureStore, findSkill, normPath, readFile, readSkillFile, readSkillFiles, skillVersion } from "./brain.ts";
import type { Ctx } from "./context.ts";
import { saveEnvValue } from "./env.ts";
import type { BotRecord, ChatRecord } from "./db.ts";
import { chatYolo, getBot, getChat } from "./db.ts";
import { HttpError, bad, json, notFound, nowIso, readJson, safeEqual, sseResponse } from "./http.ts";
import { type Auth, authOf, csrfOk, listSessions, login, logout, revokeSession } from "./websession.ts";
import { applyTeam, planTeam } from "./builder.ts";
import { type ApplyInput, type ArchitectInput, applyDesign, architect, normalizeLayout, presets } from "./architect.ts";
import { clearPlanLimit, planStatus } from "./plan.ts";
import { type Envelope, type PublicEntry, abort as abortTurn, busyChats, dropChat, exclusive, publicEntry, publish, redo, status as laneStatus, submit, subscribe } from "./lanehub.ts";
import { type LaneEntry, clearThread, entrySeq, getPage, listPages } from "./chatlane.ts";
import { type ConnectionPatch, type NewConnection, addConnection, approveTools, finishOAuth, getConnection, listConnections, refreshConnection, removeConnection, updateConnection } from "./mcphub.ts";
import { serveWeb } from "./webapp.ts";
import { OFFICE_METHODS, proxyOffice } from "./office.ts";
import { delegate, getTask, listFolders, listTasks, undoTask } from "./delegate.ts";
import { type ImproveSettings, type Problem, getImprove, listProblems, setImprove, setProblemStatus } from "./improve.ts";
import { type PackInput, installPack, listPacks, previewPack, removePack, updatePack } from "./packs.ts";
import { practice } from "./outcomes.ts";
import { type ViewScope, deleteMemoryFile, memoryView, readMemoryFile, writeMemoryFile } from "./memoryview.ts";
import { recentModelErrors } from "./modelerrors.ts";
import { type TaskQuestion, type TaskStage, type TodoStatus, addTodo, listTodos, updateTodo } from "./todos.ts";
import { allOpenTasks, createTask, listTasks as listBoardTasks, startWorker, updateTask, verifyBrief } from "./taskboard.ts";
import { getReview, setReview } from "./reviewer.ts";
import { addRule, deleteRule, listRules } from "./rules.ts";
import { type EditInput, type FeedbackInput, approve, applyOp, forget, learnFromEdit, listLearning, recordFeedback, recordSkillUses, reject_, removeSkill, runRetro, skillsView, undo } from "./learning.ts";
import { type GoalInput, createGoal, getGoal, goalView, listGoals, updateGoal } from "./goals.ts";
import { type OutcomeResult, setOutcome } from "./outcomes.ts";
import { editText, hostPath, listDir, readText, writeText } from "./machine.ts";
import { decideCommand, decideWrite, effectivePolicy } from "./policy.ts";
import { withRules } from "./rules.ts";
import { type StartLoopInput, loopView, pauseLoop, resumeLoop, startLoop, steerLoop, stopLoop } from "./loops.ts";
import { proxyMessages } from "./proxy.ts";
import { ANTHROPIC_URL, callProvider, checkProviderUrl, providerOf } from "./gateway.ts";
import { MODES, type Mode } from "./models.ts";
import { DEFAULT_SETTINGS, type ModelSettings, TIERS, effectiveTier, loadModelSettings, saveModelSettings, settingsDiff, settingsView, validateChatTuning, validateSettings } from "./modelsettings.ts";
import { HEARTBEAT_FILE, HEARTBEAT_TEMPLATE, type HeartbeatSettings, type RoutineInput, createRoutine, deleteRoutine, getHeartbeat, listRoutines, rememberTimeZone, runRoutineNow, setHeartbeat, setRoutinePaused } from "./routines.ts";
import { type TriggerInput, createTrigger, deleteTrigger, deliver, deliveryResponse, getTrigger, listTriggers, rotateTrigger, triggerEvents, updateTrigger } from "./triggers.ts";
import { teamBox } from "./team.ts";
import { audit, auditCsv, auditRows } from "./audit.ts";
import { clearNextcloud, connectOffice, officeStatus, setNextcloud } from "./officeconnect.ts";
import { integrityCall, reviewTasks } from "./integrity.ts";
import { listRolePrompts, resetRolePrompt, saveRolePrompt } from "./roleprompts.ts";
import { FACT_KINDS, FACT_SCOPES, forgetFact, listFacts, writeFact } from "./facts.ts";
import { chooseIndexEmbedding, indexStatus, refreshIndex } from "./fileindex.ts";
import { editorCallback, editorView, listQueue, listSessions as listEditorSessions, openEditor, serveFile, setEditorSettings } from "./coedit.ts";
import { addCustomModel, deleteCustomModel, listCustomModels, setTeamModels, teamModels, testCustomModel } from "./custommodels.ts";
import { isHalted, notHalted, resumeAll, stopAll } from "./queue.ts";
import { configureTelegram, disableTelegram, telegramStatus, unpairTelegram, webhook as telegramWebhook } from "./telegram.ts";

type Handler = (args: { req: Request; ctx: Ctx; params: Record<string, string>; url: URL; auth: Auth | null }) => Promise<Response>;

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

// ---- Forge Office: the Nextcloud account (sealed in the vault) and the teams' "office" connection (officeconnect.ts) ----
route("GET", "/settings/office", async ({ ctx }) => json(await officeStatus(ctx)));
route("PUT", "/settings/office/nextcloud", async ({ req, ctx }) => json(await setNextcloud(ctx, await readJson<{ url?: string; user?: string; appPassword?: string; root?: string }>(req))));
route("DELETE", "/settings/office/nextcloud", async ({ ctx }) => json(await clearNextcloud(ctx)));
route("POST", "/settings/office/connect", async ({ req, ctx }) => json(await connectOffice(ctx, await readJson<{ chatId?: string | null; botIds?: string[] | null }>(req))));

// ---- Custom models: any OpenAI- or Anthropic-compatible endpoint, its key in the vault, assigned per team (custommodels.ts) ----
route("GET", "/settings/models/custom", async ({ ctx }) => json(await listCustomModels(ctx)));
route("POST", "/settings/models/custom", async ({ req, ctx }) => {
  const m = await addCustomModel(ctx, await readJson(req));
  await audit(ctx.db, { actor: "app", action: "model.custom.add", target: m.id, detail: { host: hostOf(m.baseUrl), kind: m.kind, model: m.model } });
  return json(m, 201);
});
route("DELETE", "/settings/models/custom/:id", async ({ ctx, params }) => {
  await deleteCustomModel(ctx, params.id);
  await audit(ctx.db, { actor: "app", action: "model.custom.remove", target: params.id });
  return json({ ok: true });
});
route("POST", "/settings/models/custom/:id/test", async ({ ctx, params }) => json(await testCustomModel(ctx, params.id)));
route("GET", "/chats/:id/models", async ({ ctx, params }) => json(await teamModels(ctx, params.id)));
route("PUT", "/chats/:id/models", async ({ req, ctx, params }) => {
  if (!(await getChat(ctx.db, params.id))) notFound("no such chat");
  const out = await setTeamModels(ctx, params.id, await readJson(req));
  await audit(ctx.db, { actor: "app", action: "model.team", target: params.id, detail: out });
  return json(out);
});

// ---- Role prompts: Lead, worker, verifier, integrity reviewer (versioned; the safety core is always appended) ----
// ---- Live co-editing through ONLYOFFICE Docs (coedit.ts) ----
route("GET", "/settings/office/editor", async ({ ctx }) => json(editorView(ctx.env)));
route("PUT", "/settings/office/editor", async ({ req, ctx }) => {
  const v = setEditorSettings(ctx.env, await readJson(req));
  await audit(ctx.db, { actor: "app", action: "coedit.settings", target: "onlyoffice", detail: { url: v.url, callbackUrl: v.callbackUrl, hasSecret: v.hasSecret } });
  return json(v);
});
route("POST", "/coedit/open", async ({ req, ctx }) => {
  const b = await readJson<{ path?: string; botId?: string; mode?: "edit" | "view" }>(req);
  const bot = b.botId ? (await getBot(ctx.db, b.botId))?.bot : undefined;
  if (b.botId && !bot) notFound("no such bot");
  return json(await openEditor(ctx, { path: String(b.path ?? ""), botId: bot?.id, botName: bot?.name, mode: b.mode, person: { id: "owner", name: "Owner" } }));
});
route("GET", "/coedit/sessions", async ({ ctx, url }) => json({ sessions: await listEditorSessions(ctx, url.searchParams.get("path") || undefined) }));
route("GET", "/coedit/queue", async ({ ctx, url }) => json({ queue: await listQueue(ctx, url.searchParams.get("path") || undefined) }));
// public: ONLYOFFICE Docs calls these; each carries the session's HMAC, and the callback its JWT (coedit.ts)
route("GET", "/coedit/file/:sid", async ({ req, ctx, params, url }) => serveFile(ctx, params.sid, url.searchParams.get("t"), req), { public: true });
route("POST", "/coedit/callback/:sid", async ({ req, ctx, params, url }) => editorCallback(ctx, params.sid, url.searchParams.get("t"), req), { public: true });

// ---- Typed durable memory and the file index (facts.ts, fileindex.ts): the owner sees and edits every fact ----
route("GET", "/memory/facts", async ({ ctx, url }) => {
  const q = url.searchParams;
  return json({ facts: await listFacts(ctx, null, { kind: q.get("kind") || undefined, scope: q.get("scope") || undefined, owner: q.get("owner") || undefined }), kinds: FACT_KINDS, scopes: FACT_SCOPES });
});
route("POST", "/memory/facts", async ({ req, ctx }) => json(await writeFact(ctx, null, await readJson(req), "user"), 201));
route("PATCH", "/memory/facts/:id", async ({ req, ctx, params }) => json(await writeFact(ctx, null, { ...(await readJson<Record<string, unknown>>(req)), id: params.id }, "user")));
route("DELETE", "/memory/facts/:id", async ({ ctx, params }) => json(await forgetFact(ctx, null, params.id, "user")));
route("GET", "/memory/index", async ({ ctx }) => json(await indexStatus(ctx)));
route("POST", "/memory/index/refresh", async ({ ctx }) => json(await refreshIndex(ctx)));
route("PUT", "/memory/index/embedding", async ({ req, ctx }) => json(await chooseIndexEmbedding(ctx, (await readJson<{ modelId?: string | null }>(req)).modelId || null)));

route("GET", "/settings/prompts", async ({ ctx }) => json(listRolePrompts(ctx.env)));
route("PUT", "/settings/prompts/:role", async ({ req, ctx, params }) => {
  const p = saveRolePrompt(ctx.env, params.role, (await readJson<{ text?: string }>(req)).text ?? "");
  await audit(ctx.db, { actor: "app", action: "prompt.edit", target: p.role, detail: { version: p.version } });
  return json(p);
});
route("DELETE", "/settings/prompts/:role", async ({ ctx, params }) => {
  const p = resetRolePrompt(ctx.env, params.role);
  await audit(ctx.db, { actor: "app", action: "prompt.reset", target: p.role });
  return json(p);
});

// ---- Document integrity: the Desk's /api/v1/integrity through Forge, which adds its key and names the person (integrity.ts) ----
{
  const body = async (req: Request) => (req.method === "POST" ? await readJson<unknown>(req) : undefined);
  const fwd = (method: string, path: string, to: (p: Record<string, string>) => string) =>
    route(method, path, async ({ req, ctx, params, url }) => integrityCall(ctx, method, to(params), url.search, await body(req)));
  fwd("GET", "/integrity/packs", () => "/packs");
  fwd("POST", "/integrity/packs", () => "/packs");
  fwd("POST", "/integrity/packs/draft", () => "/packs/draft");
  fwd("GET", "/integrity/packs/:pid", (p) => `/packs/${p.pid}`);
  fwd("POST", "/integrity/packs/:pid/approve", (p) => `/packs/${p.pid}/approve`);
  fwd("GET", "/integrity/cases", () => "/cases");
  fwd("POST", "/integrity/cases", () => "/cases");
  fwd("GET", "/integrity/cases/:cid", (p) => `/cases/${p.cid}`);
  for (const step of ["documents", "check", "exceptions", "resolve", "approve"]) fwd("POST", `/integrity/cases/:cid/${step}`, (p) => `/cases/${p.cid}/${step}`);
  for (const view of ["fields", "review", "annotated"]) fwd("GET", `/integrity/cases/:cid/${view}`, (p) => `/cases/${p.cid}/${view}`);
  fwd("GET", "/integrity/cases/:cid/report/:fmt", (p) => `/cases/${p.cid}/report.${p.fmt}`);
  route("POST", "/chats/:id/integrity/:cid/review-tasks", async ({ ctx, params }) => {
    if (!(await getChat(ctx.db, params.id))) notFound("no such chat");
    return json(await reviewTasks(ctx, params.id, params.cid));
  });
}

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
  await clearPlanLimit(ctx);
  await audit(ctx.db, { actor: "app", action: "settings.subscription.set" });
  return json(providerView(ctx));
});
route("DELETE", "/settings/subscription", async ({ ctx }) => {
  saveEnvValue(configFile(ctx), "CLAUDE_CODE_OAUTH_TOKEN", "");
  ctx.env.CLAUDE_CODE_OAUTH_TOKEN = undefined;
  await audit(ctx.db, { actor: "app", action: "settings.subscription.remove" });
  return json(providerView(ctx));
});

/** Plan first, then the API key: what background runs use now, and until when the plan is out of usage. */
route("GET", "/settings/plan", async ({ ctx }) => json(await planStatus(ctx)));
route("GET", "/settings/websearch", async ({ ctx }) => json(await webStatus(ctx.env)));
/** Try the plan again before its reset time (say, after upgrading it). */
route("DELETE", "/settings/plan/limit", async ({ ctx }) => {
  await clearPlanLimit(ctx);
  await audit(ctx.db, { actor: "app", action: "plan.retry" });
  return json(await planStatus(ctx));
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
  if (await isDeleted(ctx, "bot", bot.id)) throw new HttpError(410, "this bot was deleted");
  return json(await upsertBot(ctx, bot));
});
route("PUT", "/chats/:id", async ({ req, ctx, params }) => {
  const chat = await readJson<ChatRecord>(req);
  if (chat.id !== params.id) bad("id mismatch");
  if (await isDeleted(ctx, "chat", chat.id)) throw new HttpError(410, "this chat was deleted");
  if (chat.layout !== undefined) chat.layout = normalizeLayout(chat.layout as unknown as Record<string, unknown>);
  if (chat.wake !== undefined) chat.wake = !!chat.wake;
  if (chat.talk !== undefined) chat.talk = chat.talk === "lead" ? "lead" : "all";
  if (chat.yolo !== undefined) {
    chat.yolo = chat.yolo === true;
    if (chat.yolo !== (await chatYolo(ctx.db, chat.id))) await audit(ctx.db, { actor: "app", action: chat.yolo ? "chat.yolo_on" : "chat.yolo_off", target: chat.id });
  }
  return json(await upsertChat(ctx, chat));
});

// ---- cloud runs (agent sessions on the team machine) ----
route("POST", "/runs", async ({ req, ctx }) => {
  needAgentAuth(ctx);
  await notHalted(ctx);
  return json(await startRun(ctx, await readJson<StartRunInput>(req)));
});
route("GET", "/runs/:id/stream", async ({ req, ctx, params }) => streamRun(ctx, params.id, req.signal));
route("GET", "/runs/:id/brief", async ({ ctx, params }) => json(await runBrief(ctx, params.id)));
route("POST", "/runs/:id/reply", async ({ req, ctx, params }) => {
  const { text, mode, from } = await readJson<{ text: string; mode?: string; from?: string }>(req);
  if (params.id.startsWith("loop_")) return json(await steerLoop(ctx, params.id, text ?? "")); // a reply to a loop is a steer
  if (mode !== undefined && mode !== "queue" && mode !== "interrupt" && mode !== "steer") bad('mode must be "queue", "interrupt" or "steer"');
  // `from`: a chat bot steering a run it started (the background_tasks tool), named so the run knows who is speaking
  return json({ ok: true, ...(await replyToRun(ctx, params.id, text ?? "", mode, typeof from === "string" ? from.slice(0, 60) : undefined)) });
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

// ---- a team's own daily compute budget (meter.ts), on top of the global caps ----
async function budgetView(ctx: Ctx, chatId: string) {
  if (!(await ctx.db.prepare("SELECT 1 FROM chats WHERE id = ?").bind(chatId).first())) notFound("no such chat");
  return { dailyUsd: await ctx.meter.teamLimit(chatId), dayUsd: Math.round((await ctx.meter.teamDay(chatId)) * 10000) / 10000, blocked: await ctx.meter.teamBlocked(chatId) };
}
route("GET", "/chats/:id/budget", async ({ ctx, params }) => json(await budgetView(ctx, params.id)));
route("PUT", "/chats/:id/budget", async ({ req, ctx, params }) => {
  const { dailyUsd } = await readJson<{ dailyUsd?: number | null }>(req);
  if (dailyUsd !== null && (typeof dailyUsd !== "number" || !Number.isFinite(dailyUsd) || dailyUsd < 0)) bad("dailyUsd must be a number ≥ 0, or null for no limit");
  await budgetView(ctx, params.id); // 404 for an unknown team
  await ctx.meter.setTeamLimit(params.id, dailyUsd);
  const view = await budgetView(ctx, params.id);
  await audit(ctx.db, { actor: "app", action: "chat.budget", target: params.id, detail: { dailyUsd: view.dailyUsd } });
  return json(view);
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
route("GET", "/skills", async ({ ctx }) => json(await skillsView(ctx)));
route("GET", "/skills/:name", async ({ ctx, params, url }) => {
  const skill = findSkill(ctx.brain, params.name);
  if (!skill) notFound("skill not found");
  const file = url.searchParams.get("file") || undefined;
  const content = readSkillFile(ctx.brain, skill, file);
  if (content === null) notFound(file ? `no file ${file} in ${skill.name}` : "skill not found");
  const files = readSkillFiles(ctx.brain, skill.dir);
  return json({ name: skill.name, content, versionId: files ? skillVersion(files) : "unknown", files: skill.files, origin: skill.origin });
});
route("DELETE", "/skills/:name", async ({ ctx, params }) => {
  const skill = findSkill(ctx.brain, params.name);
  if (!skill) notFound("skill not found");
  if (skill.origin !== "learned") bad("that skill came with a pack: remove the pack, or leave the skill out of it");
  await removeSkill(ctx, skill.name);
  await audit(ctx.db, { actor: "app", action: "skill.remove", target: skill.name });
  return json({ ok: true });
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

// ---- your rules (rules.ts): commands and tools that are always blocked, or that always ask you first ----
route("GET", "/rules", async ({ ctx }) => json(await listRules(ctx.db)));
route("POST", "/rules", async ({ req, ctx }) => {
  const rule = await addRule(ctx.db, await readJson<{ kind?: string; pattern?: string; action?: string; botId?: string | null; note?: string }>(req));
  await audit(ctx.db, { actor: "app", action: "rule.add", target: `${rule.action} ${rule.kind} ${rule.pattern}`.slice(0, 300) });
  return json(rule, 201);
});
route("DELETE", "/rules/:id", async ({ ctx, params }) => {
  if (!(await deleteRule(ctx.db, params.id))) notFound("no such rule");
  await audit(ctx.db, { actor: "app", action: "rule.delete", target: params.id });
  return json({ ok: true });
});

// ---- Auto review (reviewer.ts): a second opinion before you are asked to approve a flagged action ----
route("GET", "/settings/review", async ({ ctx }) => json(await getReview(ctx.db)));
route("PUT", "/settings/review", async ({ req, ctx }) => json(await setReview(ctx.db, await readJson<{ mode?: "off" | "on" }>(req))));

// ---- YOLO mode for one chat: nothing waits for your approval there, and the bots don't stop to ask ----
route("POST", "/chats/:id/yolo", async ({ req, ctx, params }) => {
  const row = await getChat(ctx.db, params.id);
  if (!row) notFound("no such chat");
  const on = (await readJson<{ on?: boolean }>(req)).on === true;
  if (on !== (row.chat.yolo === true)) {
    await upsertChat(ctx, { ...row.chat, yolo: on });
    await audit(ctx.db, { actor: "app", action: on ? "chat.yolo_on" : "chat.yolo_off", target: params.id });
  }
  return json({ yolo: on });
});

// ---- a chat's open work (todos.ts): what was asked for and has not been delivered yet ----
route("GET", "/chats/:id/todos", async ({ ctx, params, url }) => {
  if (!(await getChat(ctx.db, params.id))) notFound("no such chat");
  return json(await listTodos(ctx, params.id, { closed: url.searchParams.get("all") ? 30 : 0 }));
});
route("POST", "/chats/:id/todos", async ({ req, ctx, params }) => {
  if (!(await getChat(ctx.db, params.id))) notFound("no such chat");
  const b = await readJson<{ title: string }>(req);
  return json(await addTodo(ctx, params.id, { title: b.title, by: "user" }), 201);
});
route("PATCH", "/chats/:id/todos/:n", async ({ req, ctx, params }) => {
  const b = await readJson<{ status?: TodoStatus; note?: string; title?: string }>(req);
  return json(await updateTodo(ctx, params.id, Number(params.n), { status: b.status, note: b.note, title: b.title, by: "app" }));
});

// ---- the team's task board (taskboard.ts): the open work with stages, bodies and workers ----
route("GET", "/tasks", async ({ ctx }) => json(await allOpenTasks(ctx)));
route("GET", "/chats/:id/tasks", async ({ ctx, params, url }) => {
  if (!(await getChat(ctx.db, params.id))) notFound("no such chat");
  return json(await listBoardTasks(ctx, params.id, { closed: Math.min(100, Number(url.searchParams.get("closed") ?? 20) || 0) }));
});
route("POST", "/chats/:id/tasks", async ({ req, ctx, params }) => {
  if (!(await getChat(ctx.db, params.id))) notFound("no such chat");
  const b = await readJson<{ title: string; goal?: string; body?: string; followUp?: boolean; force?: boolean }>(req);
  const r = await createTask(ctx, params.id, { title: String(b.title ?? ""), goal: b.goal, body: b.body, by: "user", followUp: b.followUp, force: b.force });
  await audit(ctx.db, { actor: "app", action: r.created ? "task.create" : "task.covered", target: `${params.id}#${r.task.n}` });
  return json(r, r.created ? 201 : 200);
});
route("PATCH", "/chats/:id/tasks/:n", async ({ req, ctx, params }) => {
  const b = await readJson<{ stage?: TaskStage; body?: string; statusLine?: string; note?: string; wake?: string | null; question?: TaskQuestion | null; title?: string }>(req);
  const t = await updateTask(ctx, params.id, Number(params.n), { stage: b.stage, body: b.body, statusLine: b.statusLine, note: b.note, wake: b.wake, question: b.question, title: b.title }, "human", "app");
  await audit(ctx.db, { actor: "app", action: "task.update", target: `${params.id}#${params.n}`, detail: { stage: t.stage } });
  return json(t);
});
/** A verifier run checks a task's result against its success criteria before it is done (taskboard.ts verifyBrief). */
route("POST", "/chats/:id/tasks/:n/verify", async ({ ctx, params }) => {
  needAgentAuth(ctx);
  await notHalted(ctx);
  const row = await getChat(ctx.db, params.id);
  if (!row) notFound("no such chat");
  const t = (await listBoardTasks(ctx, params.id, { closed: 0 })).find((x) => x.n === Number(params.n));
  if (!t) notFound("no such open task");
  const r = await startRun(ctx, { chatId: params.id, prompt: verifyBrief(t), startedBy: row.chat.leadId ?? row.chat.botIds[0] });
  await audit(ctx.db, { actor: "app", action: "task.verify", target: `${params.id}#${params.n}`, detail: { runId: r.runId } });
  return json({ runId: r.runId }, 202);
});
route("POST", "/chats/:id/tasks/:n/start", async ({ ctx, params }) => {
  needAgentAuth(ctx);
  await notHalted(ctx);
  const row = await getChat(ctx.db, params.id);
  if (!row) notFound("no such chat");
  const lead = row.chat.leadId ?? row.chat.botIds[0];
  const r = await startWorker(ctx, params.id, Number(params.n), (prompt) => startRun(ctx, { chatId: params.id, prompt, startedBy: lead }), "app");
  await audit(ctx.db, { actor: "app", action: "task.start", target: `${params.id}#${params.n}`, detail: { runId: r.runId ?? null, why: r.why ?? null } });
  return json(r);
});

// ---- a team's memory: what it shares, what each bot keeps, what the user prefers (memoryview.ts) ----
route("GET", "/chats/:id/memory", async ({ ctx, params }) => json(await memoryView(ctx, params.id)));
route("GET", "/chats/:id/memory/file", async ({ ctx, params, url }) =>
  json(await readMemoryFile(ctx, params.id, (url.searchParams.get("scope") ?? "") as ViewScope, url.searchParams.get("bot") ?? undefined, url.searchParams.get("path") ?? "")),
);
route("PUT", "/chats/:id/memory/file", async ({ req, ctx, params }) => json(await writeMemoryFile(ctx, params.id, await readJson<{ scope: ViewScope; botId?: string; path: string; content: string }>(req))));
route("DELETE", "/chats/:id/memory/file", async ({ ctx, params, url }) => {
  await deleteMemoryFile(ctx, params.id, (url.searchParams.get("scope") ?? "") as ViewScope, url.searchParams.get("bot") ?? undefined, url.searchParams.get("path") ?? "");
  return json({ ok: true });
});

// ---- skill packs: skills installed from a repository ----
route("GET", "/packs", async ({ ctx }) => json(await listPacks(ctx)));
route("POST", "/packs/preview", async ({ req, ctx }) => json(await previewPack(ctx, (await readJson<{ url: string }>(req)).url)));
route("POST", "/packs", async ({ req, ctx }) => json(await installPack(ctx, await readJson<PackInput>(req)), 201));
route("POST", "/packs/:id/update", async ({ ctx, params }) => json(await updatePack(ctx, params.id)));
route("DELETE", "/packs/:id", async ({ ctx, params }) => {
  await removePack(ctx, params.id);
  return json({ ok: true });
});

// ---- how the team improves itself: problems bots reported, the nightly review, a practice session now ----
// Failed model calls, newest first: status, host, model, which chat/bot/run (ids only), request size and the
// host's reason. Nothing of the conversation (modelerrors.ts). Kept in memory: a restart starts it empty.
route("GET", "/logs/model-errors", async () => json({ errors: recentModelErrors() }));

// Whether anything is working right now, as counts only (no chat titles or text): for picking a moment to update.
route("GET", "/status/busy", async ({ ctx }) => {
  const runs = await ctx.db.prepare("SELECT COUNT(*) AS n FROM runs WHERE status IN ('queued', 'running', 'waiting')").first<{ n: number }>();
  return json({ busyChats: busyChats(ctx), activeRuns: runs?.n ?? 0 });
});

route("GET", "/problems", async ({ ctx, url }) => json(await listProblems(ctx, url.searchParams.get("status") ?? undefined)));
route("POST", "/problems/:id", async ({ req, ctx, params }) => {
  await setProblemStatus(ctx, params.id, (await readJson<{ status: Problem["status"] }>(req)).status);
  return json({ ok: true });
});
route("GET", "/improve", async ({ ctx }) => json(await getImprove(ctx)));
route("PUT", "/improve", async ({ req, ctx }) => json(await setImprove(ctx, await readJson<Partial<ImproveSettings>>(req))));
route("POST", "/chats/:id/practice", async ({ ctx, params }) => {
  needAgentAuth(ctx);
  await notHalted(ctx);
  return json(await practice(ctx, params.id, { manual: true }));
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
  const { policy: own, name } = await botPolicy(ctx, body.botId);
  const yolo = await chatYolo(ctx.db, params.id);
  // (your rules come after: a block still blocks and an ask-first rule still asks, YOLO or not)
  const decision = await withRules(ctx.db, decideCommand(effectivePolicy(own, yolo), command), "command", command, body.botId);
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
            { chatId: params.id, botId: body.botId, botName: name, tool: "bash", command, reason: decision.reason, always: decision.always },
            (id) => send({ type: "approval", id, command, reason: decision.reason }),
            abort.signal,
          );
          send({ type: "approval_result", allow: allowed });
          if (!allowed) {
            send({ type: "denied", reason: "the user did not approve this command" });
            return;
          }
        }
        await audit(ctx.db, { actor: `bot:${name}`, action: "exec", target: command.slice(0, 2000), detail: { chat: params.id, decision: decision.action, ...(yolo ? { yolo: true } : {}) } });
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
  const { policy: own, name } = await botPolicy(ctx, body.botId);
  if (own === "off") bad("machine access is off for this bot");
  const policy = effectivePolicy(own, await chatYolo(ctx.db, params.id));
  const target = hostPath(box, String(body.path ?? ""), mounts);
  if (params.op === "read") return json(readText(target.full, body.offset, body.limit));
  if (params.op === "list") return json({ entries: listDir(target.full) });
  if (params.op !== "write" && params.op !== "edit") notFound("unknown file op");
  const virtual = String(body.path).startsWith("/") ? String(body.path) : `/workspace/${body.path}`;
  const decision = target.memoryStore?.endsWith(":ro") ? { action: "deny" as const, reason: "the skills library is read-only" } : decideWrite(policy, virtual);
  if (decision.action === "deny") bad(decision.reason);
  if (decision.action === "ask") {
    const ok = await ctx.approvals.request({ chatId: params.id, botId: body.botId, botName: name, tool: params.op === "write" ? "write_file" : "edit_file", command: virtual, reason: decision.reason, always: decision.always }, undefined, req.signal);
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
  return json({ url: `${ctx.env.PREVIEW_HOST ? `https://${ctx.env.PREVIEW_HOST}` : publicBase(ctx, req, url)}/preview/${token}/` });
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
// ---- model settings: each tier's model, thinking, context window, reply limit and compaction; run defaults (modelsettings.ts) ----
// Owner-only like every settings route: the app token or a signed-in web session (bots never hold either).
async function modelSettingsView(ctx: Ctx, s?: ModelSettings) {
  const settings = s ?? (await loadModelSettings(ctx.db));
  return settingsView(settings, ctx.env, { budgetUsd: budgetUsd(ctx.env, null, settings), maxTurns: runMaxTurns(ctx.env, settings) });
}
route("GET", "/settings/models", async ({ ctx }) => json(await modelSettingsView(ctx)));
/** A patch: `{tiers?: {fast?: {...}, ...}, run?: {budgetUsd?, maxTurns?}}`. Checked whole; nothing is saved if any part is wrong. */
route("PUT", "/settings/models", async ({ req, ctx }) => {
  const before = await loadModelSettings(ctx.db);
  const next = validateSettings(await readJson<unknown>(req), before);
  const saved = await saveModelSettings(ctx.db, next);
  await audit(ctx.db, { actor: "app", action: "settings.models", detail: { changed: settingsDiff(before, saved) } });
  return json(await modelSettingsView(ctx, saved));
});
/** Back to the defaults: one tier (`{tier: "deep"}`), the run defaults (`{run: true}`), or everything (`{}`). */
route("POST", "/settings/models/reset", async ({ req, ctx }) => {
  const b = await readJson<{ tier?: string; run?: boolean }>(req).catch(() => ({}) as { tier?: string; run?: boolean });
  if (b.tier !== undefined && !TIERS.includes(b.tier as Mode)) bad(`unknown tier ${String(b.tier)}`);
  const before = await loadModelSettings(ctx.db);
  const next: ModelSettings = JSON.parse(JSON.stringify(before));
  if (b.tier) next.tiers[b.tier as Mode] = { ...DEFAULT_SETTINGS.tiers[b.tier as Mode] };
  if (b.run) next.run = { ...DEFAULT_SETTINGS.run };
  const all = !b.tier && !b.run;
  const saved = await saveModelSettings(ctx.db, all ? JSON.parse(JSON.stringify(DEFAULT_SETTINGS)) : next);
  await audit(ctx.db, { actor: "app", action: "settings.models.reset", target: b.tier ?? (b.run ? "run" : "all"), detail: { changed: settingsDiff(before, saved) } });
  return json(await modelSettingsView(ctx, saved));
});
/** One chat's override of its tiers' effort, thinking and reply limit (null or {} clears it). */
route("GET", "/chats/:id/tuning", async ({ ctx, params }) => {
  const row = await getChat(ctx.db, params.id);
  if (!row) notFound("chat not found");
  const s = await loadModelSettings(ctx.db);
  const tuning = row.chat.tuning ?? {};
  return json({ tuning, effective: Object.fromEntries(TIERS.map((t) => [t, effectiveTier(s, t, tuning)])) });
});
route("PUT", "/chats/:id/tuning", async ({ req, ctx, params }) => {
  const row = await getChat(ctx.db, params.id);
  if (!row) notFound("chat not found");
  const s = await loadModelSettings(ctx.db);
  const tuning = validateChatTuning(await readJson<unknown>(req), s);
  const chat = { ...row.chat, tuning: Object.keys(tuning).length ? tuning : undefined };
  if (!chat.tuning) delete chat.tuning;
  await ctx.db.prepare("UPDATE chats SET json = ?, updated_at = ? WHERE id = ?").bind(JSON.stringify(chat), nowIso(), params.id).run();
  await audit(ctx.db, { actor: "app", action: "chat.tuning", target: params.id, detail: { before: row.chat.tuning ?? null, after: chat.tuning ?? null } });
  return json({ tuning: chat.tuning ?? {}, effective: Object.fromEntries(TIERS.map((t) => [t, effectiveTier(s, t, chat.tuning)])) });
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
route("GET", "/approvals/stream", async ({ req, ctx }) =>
  sseResponse(req.signal, (send) => {
    const on = (row: unknown) => send(row);
    ctx.bus.on("approval", on);
    return () => ctx.bus.off("approval", on);
  }),
);

// ---- the web app: sign-in, static files ----
route("POST", "/auth/session", async ({ req, ctx }) => login(ctx, req), { public: true });
route("POST", "/auth/logout", async ({ ctx, auth }) => logout(ctx, auth!));
route("GET", "/auth/me", async ({ auth }) => json({ kind: auth!.kind }));
route("GET", "/auth/sessions", async ({ ctx, auth }) => json(await listSessions(ctx, auth!)));
route("DELETE", "/auth/sessions/:id", async ({ ctx, params }) => {
  await revokeSession(ctx, params.id);
  return json({ ok: true });
});
for (const method of ["GET", "HEAD"]) {
  route(method, "/", async () => new Response(null, { status: 302, headers: { location: "/app/" } }), { public: true });
  route(method, "/app", async ({ req, ctx, url }) => serveWeb(ctx, req, url.pathname), { public: true });
  route(method, "/app/:rest*", async ({ req, ctx, url }) => serveWeb(ctx, req, url.pathname), { public: true });
}

// ---- Forge Office: /office/api/* is forwarded to the Desk API, which signs people in itself (office.ts) ----
// public (Forge's token and cookie grant nothing here); no :param, so nothing is decoded before office.ts checks the raw path
// ---- delegated office work (delegate.ts): the Tasks view ----
route("GET", "/office/tasks", async ({ ctx }) => json({ tasks: await listTasks(ctx), folders: listFolders(ctx) }));
route("POST", "/office/tasks", async ({ req, ctx }) => json(await delegate(ctx, await readJson(req)), 202));
route("GET", "/office/tasks/:id", async ({ ctx, params }) => json(await getTask(ctx, params.id)));
route("POST", "/office/tasks/:id/undo", async ({ ctx, params }) => json(await undoTask(ctx, params.id)));
for (const method of OFFICE_METHODS) route(method, "/office/api/.+", async ({ req, ctx, url }) => proxyOffice(ctx, req, url), { public: true });

// ---- bots and chats as the server knows them (the web app and Telegram) ----
async function isDeleted(ctx: Ctx, kind: "bot" | "chat", id: string): Promise<boolean> {
  return !!(await ctx.db.prepare("SELECT 1 FROM deleted WHERE kind = ? AND id = ?").bind(kind, id).first());
}
async function tombstone(ctx: Ctx, kind: "bot" | "chat", id: string): Promise<void> {
  await ctx.db.prepare("INSERT OR REPLACE INTO deleted (kind, id, at) VALUES (?, ?, ?)").bind(kind, id, nowIso()).run();
}

route("GET", "/bots", async ({ ctx }) => {
  const rows = (await ctx.db.prepare("SELECT json, updated_at FROM bots ORDER BY updated_at").all<{ json: string; updated_at: string }>()).results;
  return json(rows.map((r) => ({ ...(JSON.parse(r.json) as BotRecord), updatedAt: r.updated_at })));
});
route("DELETE", "/bots/:id", async ({ ctx, params }) => {
  if (!(await getBot(ctx.db, params.id))) notFound("no such bot");
  const chats = (await ctx.db.prepare("SELECT json FROM chats").all<{ json: string }>()).results.map((r) => JSON.parse(r.json) as ChatRecord);
  const using = chats.filter((c) => c.botIds.includes(params.id));
  if (using.length) throw new HttpError(409, `remove it from ${using.map((c) => `"${c.title}"`).join(", ")} first`);
  await ctx.db.prepare("DELETE FROM bots WHERE id = ?").bind(params.id).run();
  await tombstone(ctx, "bot", params.id);
  await audit(ctx.db, { actor: "app", action: "bot.delete", target: params.id });
  return json({ ok: true });
});

route("GET", "/chats", async ({ ctx }) => {
  const rows = (await ctx.db.prepare("SELECT json, updated_at FROM chats ORDER BY updated_at DESC").all<{ json: string; updated_at: string }>()).results;
  const linked = new Set((await ctx.db.prepare("SELECT DISTINCT chat_id FROM tg_links").all<{ chat_id: string }>()).results.map((r) => r.chat_id));
  const out = [];
  for (const r of rows) {
    const chat = JSON.parse(r.json) as ChatRecord;
    const last = await ctx.db.prepare("SELECT json FROM lane_entries WHERE chat_id = ? AND cut_at IS NULL AND json NOT LIKE '%\"kind\":\"handoff\"%' AND json NOT LIKE '%\"silent\":true%' ORDER BY seq DESC LIMIT 1").bind(chat.id).first<{ json: string }>();
    const lastEntry = last ? (JSON.parse(last.json) as LaneEntry) : null;
    const st = laneStatus(ctx, chat.id);
    out.push({ ...chat, updatedAt: r.updated_at, last: lastEntry ? { text: lastEntry.text.slice(0, 200), at: lastEntry.at, botId: lastEntry.botId ?? null } : null, telegram: linked.has(chat.id), busy: !!st.running || st.queued.length > 0 });
  }
  return json(out);
});
route("GET", "/chats/:id", async ({ ctx, params }) => {
  const row = await ctx.db.prepare("SELECT json, updated_at FROM chats WHERE id = ?").bind(params.id).first<{ json: string; updated_at: string }>();
  if (!row) notFound("no such chat");
  return json({ ...(JSON.parse(row.json) as ChatRecord), updatedAt: row.updated_at, status: laneStatus(ctx, params.id) });
});
route("DELETE", "/chats/:id", async ({ ctx, params }) => {
  if (!(await ctx.db.prepare("SELECT 1 FROM chats WHERE id = ?").bind(params.id).first())) notFound("no such chat");
  abortTurn(ctx, params.id, { dropQueued: true });
  await exclusive(ctx, params.id, async () => {
    for (const sql of ["DELETE FROM chats WHERE id = ?", "DELETE FROM lane_entries WHERE chat_id = ?", "DELETE FROM pages WHERE chat_id = ?", "DELETE FROM tg_links WHERE chat_id = ?", "DELETE FROM routines WHERE chat_id = ?", "DELETE FROM triggers WHERE chat_id = ?", "UPDATE goals SET status = 'archived' WHERE chat_id = ?"]) {
      await ctx.db.prepare(sql).bind(params.id).run().catch((e) => console.warn("delete chat:", sql, e));
    }
  });
  await tombstone(ctx, "chat", params.id);
  publish(ctx, params.id, { type: "deleted" });
  dropChat(ctx, params.id);
  await audit(ctx.db, { actor: "app", action: "chat.delete", target: params.id });
  return json({ ok: true });
});

// ---- team builder: describe the need and the goal, get a team (builder.ts) ----
route("POST", "/builder/plan", async ({ req, ctx }) => {
  needKey(ctx);
  return json(await planTeam(ctx, await readJson<{ need: string; goal?: string }>(req)));
});
route("POST", "/builder/apply", async ({ req, ctx }) => json(await applyTeam(ctx, await readJson(req))));
// the team architect (architect.ts): a conversation that ends in a team layout; nothing is saved until it is applied
route("POST", "/architect", async ({ req, ctx }) => {
  if (!ctx.env.ANTHROPIC_API_KEY) throw new HttpError(409, "No model API key on your server yet. Add one in Settings → Model provider.");
  return json(await architect(ctx, await readJson<ArchitectInput>(req, 400_000)));
});
// ready-made designs (no model call): shown in the builder, applied with /architect/apply like any design
route("GET", "/architect/presets", async () => json(presets()));
route("POST", "/architect/apply", async ({ req, ctx }) => json(await applyDesign(ctx, await readJson<ApplyInput>(req, 400_000)), 201));

// ---- a chat's conversation (the same thread Telegram uses), live ----
route("GET", "/chats/:id/thread", async ({ ctx, params, url }) => {
  const limit = Math.max(1, Math.min(Number(url.searchParams.get("limit")) || 50, 200));
  const before = Number(url.searchParams.get("before")) || Number.MAX_SAFE_INTEGER;
  const rows = (await ctx.db.prepare("SELECT seq, json FROM lane_entries WHERE chat_id = ? AND seq < ? AND cut_at IS NULL ORDER BY seq DESC LIMIT ?").bind(params.id, before, limit + 1).all<{ seq: number; json: string }>()).results;
  const hasMore = rows.length > limit;
  // (a wake a bot had nothing to add to is in the thread for the bot's sake only)
  const entries: PublicEntry[] = rows.slice(0, limit).reverse().map((r) => publicEntry(JSON.parse(r.json) as LaneEntry, r.seq)).filter((e) => !e.silent);
  return json({ entries, hasMore, status: laneStatus(ctx, params.id) });
});

interface IncomingAttachment {
  kind: "image" | "pdf" | "text";
  mediaType?: string;
  name?: string;
  data: string;
}
const IMAGE_TYPES = new Set(["image/png", "image/jpeg", "image/webp", "image/gif"]);
const B64 = /^[A-Za-z0-9+/]*={0,2}$/;
function attachmentBlocks(list: IncomingAttachment[] | undefined): unknown[] {
  if (!list) return [];
  if (!Array.isArray(list) || list.length > 5) bad("at most 5 attachments");
  return list.map((a) => {
    const data = String(a?.data ?? "");
    const name = String(a?.name ?? "file").replace(/[<>"\n\r]/g, "_").slice(0, 120);
    if (a?.kind === "image") {
      if (!IMAGE_TYPES.has(String(a.mediaType))) bad("images must be PNG, JPEG, WebP or GIF");
      if (!B64.test(data)) bad("attachment data must be base64");
      if (data.length > 7_000_000) throw new HttpError(413, "an image is too big (max 5 MB)");
      return { type: "image", source: { type: "base64", media_type: a.mediaType, data } };
    }
    if (a?.kind === "pdf") {
      if (!B64.test(data)) bad("attachment data must be base64");
      if (data.length > 14_000_000) throw new HttpError(413, "a PDF is too big (max 10 MB)");
      return { type: "document", source: { type: "base64", media_type: "application/pdf", data }, title: name };
    }
    if (a?.kind === "text") {
      if (!B64.test(data)) bad("attachment data must be base64");
      if (data.length > 400_000) throw new HttpError(413, "a text file is too big (max 300 KB)");
      const text = Buffer.from(data, "base64").toString("utf8");
      if (text.includes("\u0000")) bad(`${name} isn't a text file`);
      return { type: "text", text: `<file name="${name}">\n${text}\n</file>` };
    }
    bad("attachment kind must be image, pdf or text");
  });
}

route("POST", "/chats/:id/messages", async ({ req, ctx, params }) => {
  const b = await readJson<{ clientId?: string; text?: string; attachments?: IncomingAttachment[] }>(req, 16_000_000);
  const clientId = String(b.clientId ?? "");
  if (!/^[\w-]{6,64}$/.test(clientId)) bad("clientId: 6-64 letters, digits, - or _");
  const text = String(b.text ?? "").slice(0, 100_000);
  const attachments = attachmentBlocks(b.attachments);
  if (!text.trim() && !attachments.length) bad("write something");
  if (!(await ctx.db.prepare("SELECT 1 FROM chats WHERE id = ?").bind(params.id).first())) notFound("no such chat");
  const entryId = `web-${clientId}`;
  if (await ctx.db.prepare("SELECT 1 FROM lane_entries WHERE chat_id = ? AND id = ?").bind(params.id, entryId).first()) return json({ entryId, duplicate: true }, 202);
  const user: LaneEntry = { id: entryId, kind: "user", text, attachments: attachments.length ? attachments : undefined, at: nowIso() };
  const r = submit(ctx, params.id, user, { surface: "web" });
  return json({ turnId: r.turnId, entryId, position: r.position, duplicate: r.duplicate }, 202);
});
/**
 * Retry or edit from a point in the thread. On a user message: with `text`, replace it (edit and resend);
 * without, answer it again. On a bot reply or a note: answer the user message before it again. Everything after
 * that point is taken out of the thread (kept for the record); side effects are not undone.
 */
// ---- connections: remote MCP servers (mcphub.ts) ----
route("GET", "/connections", async ({ ctx }) => json(await listConnections(ctx)));
route("POST", "/connections", async ({ req, ctx }) => {
  const b = await readJson<NewConnection>(req);
  return json(await addConnection(ctx, b), 201);
});
route("PATCH", "/connections/:id", async ({ req, ctx, params }) => json(await updateConnection(ctx, params.id, await readJson<ConnectionPatch>(req))));
route("POST", "/connections/:id/refresh", async ({ ctx, params }) => json({ ...(await refreshConnection(ctx, params.id)), connection: await getConnection(ctx, params.id) }));
route("POST", "/connections/:id/approve", async ({ ctx, params }) => json(await approveTools(ctx, params.id)));
route("DELETE", "/connections/:id", async ({ ctx, params }) => {
  await removeConnection(ctx, params.id);
  return json({ ok: true });
});
// the authorization server sends the browser back here (a cross-site redirect carries no session cookie): the
// one-time state proves which sign-in it is
route(
  "GET",
  "/oauth/callback",
  async ({ ctx, url }) => {
    const page = (title: string, text: string, status = 200) =>
      new Response(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>${title}</title><body style="font:16px system-ui;max-width:32rem;margin:15vh auto;padding:0 1rem"><h1 style="font-size:1.4rem">${title}</h1><p>${text}</p></body>`, {
        status,
        headers: { "content-type": "text/html; charset=utf-8", "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'", "cache-control": "no-store", "referrer-policy": "no-referrer" },
      });
    const esc = (t: string) => t.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
    const err = url.searchParams.get("error");
    if (err) return page("Not connected", esc(`The service said: ${url.searchParams.get("error_description") ?? err}`), 400);
    try {
      const c = await finishOAuth(ctx, String(url.searchParams.get("state") ?? ""), String(url.searchParams.get("code") ?? ""));
      return page(c.status === "connected" ? "Connected" : "Signed in", c.status === "connected" ? esc(`${c.name} is connected with ${c.tools.length} tools. You can close this tab.`) : esc(`Signed in to ${c.name}, but connecting failed: ${c.lastError ?? c.status}. Try Refresh in Settings.`));
    } catch (e) {
      return page("Not connected", esc((e as Error).message), 400);
    }
  },
  { public: true },
);

route("POST", "/chats/:id/entries/:eid/redo", async ({ req, ctx, params }) => {
  const b = await readJson<{ clientId?: string; text?: string; attachments?: IncomingAttachment[]; keepAttachments?: boolean }>(req, 16_000_000).catch(() => ({}) as { clientId?: string; text?: string; attachments?: IncomingAttachment[]; keepAttachments?: boolean });
  const at = await entrySeq(ctx, params.id, params.eid);
  if (!at) notFound("that message is no longer in this chat");
  const edit = typeof b.text === "string";
  let fromSeq: number;
  let user: LaneEntry;
  if (at.entry.kind === "user" && edit) {
    const clientId = String(b.clientId ?? "");
    if (!/^[\w-]{6,64}$/.test(clientId)) bad("clientId: 6-64 letters, digits, - or _");
    const text = String(b.text).slice(0, 100_000);
    const fresh = attachmentBlocks(b.attachments);
    const attachments = [...(b.keepAttachments === false ? [] : (at.entry.attachments ?? [])), ...fresh].slice(0, 5);
    if (!text.trim() && !attachments.length) bad("write something");
    fromSeq = at.seq;
    user = { id: `web-${clientId}`, kind: "user", text, attachments: attachments.length ? attachments : undefined, at: nowIso() };
  } else {
    if (edit) bad("only your own messages can be edited");
    let userAt = at.entry.kind === "user" ? at : null;
    if (!userAt) {
      const rows = (await ctx.db.prepare("SELECT seq, json FROM lane_entries WHERE chat_id = ? AND seq < ? AND cut_at IS NULL ORDER BY seq DESC LIMIT 200").bind(params.id, at.seq).all<{ seq: number; json: string }>()).results;
      for (const r of rows) {
        const e = JSON.parse(r.json) as LaneEntry;
        if (e.kind === "user") {
          userAt = { seq: r.seq, entry: e };
          break;
        }
      }
    }
    if (!userAt) bad("there is no message of yours before this one to answer again");
    fromSeq = userAt.seq + 1;
    user = userAt.entry;
  }
  const r = redo(ctx, params.id, { fromSeq, user, appendUser: edit, origin: { surface: "web" } });
  if (!r) throw new HttpError(409, "Wait for the current reply to finish (or stop it) first.");
  await audit(ctx.db, { actor: "app", action: edit ? "chat.edit" : "chat.retry", target: params.id, detail: { from: params.eid } });
  return json({ turnId: r.turnId, entryId: user.id }, 202);
});
route("POST", "/chats/:id/stop", async ({ req, ctx, params }) => {
  const b = await readJson<{ turnId?: string; dropQueued?: boolean }>(req).catch(() => ({}) as { turnId?: string; dropQueued?: boolean });
  return json({ stopped: abortTurn(ctx, params.id, { turnId: b.turnId, dropQueued: !!b.dropQueued }) });
});
route("POST", "/chats/:id/clear", async ({ ctx, params }) => {
  await exclusive(ctx, params.id, () => clearThread(ctx, params.id));
  publish(ctx, params.id, { type: "cleared" });
  await audit(ctx.db, { actor: "app", action: "chat.clear", target: params.id });
  return json({ ok: true });
});

function eventStream(ctx: Ctx, req: Request, url: URL, key: string): Response {
  const after = req.headers.get("last-event-id") ?? url.searchParams.get("after") ?? undefined;
  return sseResponse(req.signal, (send) => {
    // the all-chats stream says which chat each event is about
    const out = (env: Envelope) => send(key === "*" ? { ...env.ev, chatId: env.chatId } : env.ev, { id: env.id });
    const sub = subscribe(ctx, key, after || undefined, out);
    send({ type: "hello", epoch: sub.epoch, status: key === "*" ? undefined : laneStatus(ctx, key) });
    if (sub.replay === "gap") send({ type: "resync" });
    else for (const env of sub.replay) out(env);
    return sub.off;
  });
}
route("GET", "/chats/:id/events", async ({ req, ctx, params, url }) => eventStream(ctx, req, url, params.id));
route("GET", "/events", async ({ req, ctx, url }) => eventStream(ctx, req, url, "*"));

route("GET", "/chats/:id/entries/:eid/attachments/:n", async ({ ctx, params }) => {
  const row = await ctx.db.prepare("SELECT json FROM lane_entries WHERE chat_id = ? AND id = ?").bind(params.id, params.eid).first<{ json: string }>();
  const block = row ? ((JSON.parse(row.json) as LaneEntry).attachments?.[Number(params.n)] as any) : undefined;
  if (!block) notFound("no such attachment");
  const safe = { "content-security-policy": "sandbox; default-src 'none'", "x-content-type-options": "nosniff", "cache-control": "private, max-age=86400" };
  if (block.type === "image") return new Response(Buffer.from(String(block.source?.data ?? ""), "base64"), { headers: { ...safe, "content-type": IMAGE_TYPES.has(block.source?.media_type) ? block.source.media_type : "application/octet-stream", "content-disposition": "inline" } });
  if (block.type === "document") return new Response(Buffer.from(String(block.source?.data ?? ""), "base64"), { headers: { ...safe, "content-type": "application/pdf", "content-disposition": `attachment; filename="${String(block.title ?? "document.pdf").replace(/[^\w. -]/g, "_")}"` } });
  const text = String(block.text ?? "").replace(/^<file name="[^"]*">\n/, "").replace(/\n<\/file>$/, "");
  return new Response(text, { headers: { ...safe, "content-type": "text/plain; charset=utf-8", "content-disposition": "attachment" } });
});

route("GET", "/chats/:id/pages", async ({ ctx, params }) => json(await listPages(ctx, params.id)));
route("GET", "/chats/:id/pages/:title", async ({ ctx, params }) => {
  const page = await getPage(ctx, params.id, params.title);
  if (!page) notFound("no such page");
  return json(page);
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
  for (const [k, v] of upstream.headers) if (!["content-encoding", "content-length", "transfer-encoding", "connection", "set-cookie", "service-worker-allowed", "clear-site-data"].includes(k)) out.set(k, v);
  // A preview runs code from the team machine. On the app's own address it gets an opaque origin, so it
  // can't use the signed-in session (a separate preview address, FORGE_PREVIEW_HOST, avoids this).
  if (!ctx.env.PREVIEW_HOST) out.set("content-security-policy", "sandbox allow-scripts allow-forms allow-popups allow-modals allow-downloads");
  const loc = upstream.headers.get("location");
  if (loc?.startsWith("/")) out.set("location", `/preview/${token}${loc}`);
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

export async function handle(req: Request, ctx: Ctx): Promise<Response> {
  const url = new URL(req.url);
  // Previews run code from the team machine: they get their own address, which serves nothing else.
  const previewHost = ctx.env.PREVIEW_HOST?.toLowerCase();
  if (previewHost) {
    const onPreview = url.hostname.toLowerCase() === previewHost || url.host.toLowerCase() === previewHost;
    const previewPath = url.pathname.startsWith("/preview/");
    if (onPreview !== previewPath) return new Response("not found", { status: 404, headers: { "content-type": "text/plain" } });
  }
  try {
    for (const r of routes) {
      if (r.method !== req.method) continue;
      const m = r.pattern.exec(url.pathname);
      if (!m) continue;
      let auth: Auth | null = null;
      if (!r.public) {
        auth = await authOf(ctx, req);
        if (!auth) return json({ error: "unauthorized" }, 401);
        if (!csrfOk(ctx, req, auth)) return json({ error: "forbidden: requests from the web app need its header and origin" }, 403);
      }
      const params: Record<string, string> = {};
      r.keys.forEach((k, i) => (params[k] = decodeURIComponent(m[i + 1] ?? "")));
      return await r.handler({ req, ctx, params, url, auth });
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
