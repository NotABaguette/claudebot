import Anthropic from "@anthropic-ai/sdk";
import { buildDigest, ensureStore, normPath, parseSkill, readFile } from "./brain";
import { BotRecord, ChatRecord } from "./db";
import type { Env } from "./env";
import { HttpError, bad, isAuthorized, json, notFound, nowIso, readJson } from "./http";
import {
  FeedbackInput,
  approve,
  applyOp,
  consolidateAll,
  forget,
  listLearning,
  recordFeedback,
  recordSkillUses,
  reject_,
  runRetro,
  undo,
} from "./learning";
import {
  StartRunInput,
  RoutineInput,
  confirmTool,
  createRoutine,
  deleteRoutine,
  listRoutines,
  replyToRun,
  runRoutineNow,
  setRoutinePaused,
  startRun,
  stopRun,
  streamRun,
  upsertBotAgent,
  upsertChat,
} from "./managed";
import { proxyMessages } from "./proxy";
import { handleWebhook } from "./webhook";

export interface Deps {
  client: Anthropic;
}

/** Overridable in tests. */
export function makeClient(env: Env): Anthropic {
  return new Anthropic({ apiKey: env.ANTHROPIC_API_KEY });
}

type Handler = (args: { req: Request; env: Env; client: Anthropic; params: Record<string, string>; url: URL; waitUntil: (p: Promise<unknown>) => void }) => Promise<Response>;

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
  const pattern = new RegExp("^" + path.replace(/:([a-z_]+)/gi, (_, k) => (keys.push(k), "([^/]+)")) + "$");
  routes.push({ method, pattern, keys, handler, public: opts.public });
}

// ---- health / pairing ----
route("GET", "/health", async ({ env }) => json({ ok: true, apiKey: !!env.ANTHROPIC_API_KEY, webhooks: !!env.ANTHROPIC_WEBHOOK_SIGNING_KEY, push: !!env.APNS_KEY_P8 }));

// ---- fast lane ----
route("POST", "/v1/messages", async ({ req, client }) => proxyMessages(client, await readJson(req), req.signal));

// ---- bots & chats ----
route("PUT", "/bots/:id", async ({ req, env, client, params }) => {
  const bot = await readJson<BotRecord>(req);
  if (bot.id !== params.id) bad("id mismatch");
  return json(await upsertBotAgent({ client, db: env.DB, env }, bot));
});
route("PUT", "/chats/:id", async ({ req, env, client, params }) => {
  const chat = await readJson<ChatRecord>(req);
  if (chat.id !== params.id) bad("id mismatch");
  return json(await upsertChat({ client, db: env.DB, env }, chat));
});

// ---- cloud runs ----
route("POST", "/runs", async ({ req, env, client }) => json(await startRun({ client, db: env.DB, env }, await readJson<StartRunInput>(req))));
route("GET", "/runs/:id/stream", async ({ req, env, client, params }) => streamRun({ client, db: env.DB, env }, params.id, req.signal));
route("POST", "/runs/:id/reply", async ({ req, env, client, params }) => {
  const { text } = await readJson<{ text: string }>(req);
  await replyToRun({ client, db: env.DB, env }, params.id, text);
  return json({ ok: true });
});
route("POST", "/runs/:id/confirm", async ({ req, env, client, params }) => {
  const { toolUseId, allow } = await readJson<{ toolUseId: string; allow: boolean }>(req);
  if (!toolUseId) bad("toolUseId required");
  await confirmTool({ client, db: env.DB, env }, params.id, toolUseId, !!allow);
  return json({ ok: true });
});
route("POST", "/runs/:id/stop", async ({ env, client, params }) => {
  await stopRun({ client, db: env.DB, env }, params.id);
  return json({ ok: true });
});
route("GET", "/runs", async ({ env, url }) => {
  const chat = url.searchParams.get("chat");
  const q = chat
    ? env.DB.prepare("SELECT * FROM runs WHERE chat_id = ? ORDER BY created_at DESC LIMIT 50").bind(chat)
    : env.DB.prepare("SELECT * FROM runs ORDER BY created_at DESC LIMIT 50");
  return json((await q.all()).results);
});

// ---- routines ----
route("GET", "/routines", async ({ env, client }) => json(await listRoutines({ client, db: env.DB, env })));
route("POST", "/routines", async ({ req, env, client }) => json(await createRoutine({ client, db: env.DB, env }, await readJson<RoutineInput>(req))));
route("PATCH", "/routines/:id", async ({ req, env, client, params }) => {
  const { paused } = await readJson<{ paused: boolean }>(req);
  await setRoutinePaused({ client, db: env.DB, env }, params.id, !!paused);
  return json({ ok: true });
});
route("POST", "/routines/:id/run", async ({ env, client, params }) => {
  await runRoutineNow({ client, db: env.DB, env }, params.id);
  return json({ ok: true });
});
route("DELETE", "/routines/:id", async ({ env, client, params }) => {
  await deleteRoutine({ client, db: env.DB, env }, params.id);
  return json({ ok: true });
});

// ---- feed & devices ----
route("GET", "/feed", async ({ env, url }) => {
  const since = Number(url.searchParams.get("since") ?? "0") || 0;
  const rows = (
    await env.DB.prepare("SELECT seq, chat_id, kind, json, created_at FROM feed WHERE seq > ? ORDER BY seq LIMIT 500").bind(since).all<{ seq: number; chat_id: string | null; kind: string; json: string; created_at: string }>()
  ).results;
  return json(rows.map((r) => ({ seq: r.seq, chatId: r.chat_id, kind: r.kind, data: JSON.parse(r.json), at: r.created_at })));
});
route("POST", "/devices", async ({ req, env }) => {
  const { token } = await readJson<{ token: string }>(req);
  if (!token || !/^[0-9a-fA-F]{32,200}$/.test(token)) bad("invalid device token");
  await env.DB.prepare("INSERT OR IGNORE INTO devices (token, created_at) VALUES (?, ?)").bind(token, nowIso()).run();
  return json({ ok: true });
});

// ---- brain (shared memory & skills) ----
route("GET", "/brain/digest", async ({ env, client, url }) =>
  json(await buildDigest(client, env.DB, url.searchParams.get("bot") ?? undefined, url.searchParams.get("chat") ?? undefined)),
);
route("GET", "/skills/:name", async ({ env, client, params }) => {
  const skills = await ensureStore(client, env.DB, "skills");
  const file = await readFile(client, skills.id, normPath(`/${params.name.replace(/\.md$/, "")}.md`));
  if (!file || !parseSkill(file.content)) notFound("skill not found");
  return json({ name: params.name, content: file.content, versionId: file.versionId });
});
route("POST", "/brain/ops", async ({ req, env, client }) => {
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
  const ctx = { client, db: env.DB };
  if (body.op === "remember") {
    if (!body.note?.trim()) bad("note required");
    const store = body.store ?? "bot";
    const path = body.path?.trim() || (store === "you" ? "/preferences.md" : "/notes.md");
    // append to the file so a remember never clobbers what's there
    const target = store === "you" ? await ensureStore(client, env.DB, "you") : store === "team" ? await ensureStore(client, env.DB, "team", body.chatId) : await ensureStore(client, env.DB, "bot", body.botId);
    const existing = await readFile(client, target.id, normPath(path));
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
route("POST", "/skill-uses", async ({ req, env }) => {
  const { messageId, uses } = await readJson<{ messageId: string; uses: { skill: string; versionId: string }[] }>(req);
  if (!messageId || !Array.isArray(uses)) bad("messageId and uses required");
  await recordSkillUses(env.DB, messageId, uses);
  return json({ ok: true });
});
route("POST", "/feedback", async ({ req, env, client }) => {
  const f = await readJson<FeedbackInput>(req);
  if (!f.messageId || ![1, -1, 0].includes(f.rating)) bad("messageId and rating (1, -1, 0) required");
  return json(await recordFeedback({ client, db: env.DB }, f));
});
route("POST", "/retro", async ({ req, env, client, waitUntil }) => {
  const body = await readJson<{ chatId: string; transcript: string; signals?: string }>(req);
  if (!body.chatId || !body.transcript?.trim()) bad("chatId and transcript required");
  // the Coach can take a while; answer now, results arrive in the learning feed
  waitUntil(runRetro({ client, db: env.DB }, body).catch((e) => console.error("retro failed", e)));
  return json({ ok: true, queued: true }, 202);
});
route("GET", "/learning", async ({ env, url }) => json(await listLearning(env.DB, 200, url.searchParams.get("status") ?? undefined)));
route("POST", "/learning/:id/:action", async ({ env, client, params }) => {
  const ctx = { client, db: env.DB };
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

// ---- Anthropic webhooks (signature-verified, no app token) ----
route("POST", "/webhook", async ({ req, env, client, waitUntil }) => handleWebhook({ client, db: env.DB, env }, req, waitUntil), { public: true });

export async function handle(req: Request, env: Env, waitUntil: (p: Promise<unknown>) => void, client = makeClient(env)): Promise<Response> {
  const url = new URL(req.url);
  try {
    for (const r of routes) {
      if (r.method !== req.method) continue;
      const m = r.pattern.exec(url.pathname);
      if (!m) continue;
      if (!r.public && !isAuthorized(req, env.APP_TOKEN)) return json({ error: "unauthorized" }, 401);
      const params: Record<string, string> = {};
      r.keys.forEach((k, i) => (params[k] = decodeURIComponent(m[i + 1])));
      return await r.handler({ req, env, client, params, url, waitUntil });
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

export default {
  async fetch(req: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    return handle(req, env, (p) => ctx.waitUntil(p));
  },
  /** Nightly: the Coach tidies the team's memory stores. */
  async scheduled(_event: ScheduledController, env: Env, ctx: ExecutionContext): Promise<void> {
    ctx.waitUntil(consolidateAll({ client: makeClient(env), db: env.DB }).then((n) => console.log(`consolidated ${n} memory changes`)));
  },
} satisfies ExportedHandler<Env>;
