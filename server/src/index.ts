import Anthropic from "@anthropic-ai/sdk";
import { createHmac } from "node:crypto";
import { type StartRunInput, confirmTool, replyToRun, startRun, stopRun, streamRun, upsertBot, upsertChat } from "./agents.ts";
import { buildDigest, ensureStore, normPath, parseSkill, readFile } from "./brain.ts";
import type { Ctx } from "./context.ts";
import { saveEnvValue } from "./env.ts";
import type { BotRecord, ChatRecord } from "./db.ts";
import { getBot } from "./db.ts";
import { HttpError, bad, isAuthorized, json, notFound, nowIso, readJson, safeEqual } from "./http.ts";
import { type FeedbackInput, approve, applyOp, forget, listLearning, recordFeedback, recordSkillUses, reject_, runRetro, undo } from "./learning.ts";
import { editText, hostPath, listDir, readText, writeText } from "./machine.ts";
import { decideCommand, decideWrite } from "./policy.ts";
import { type StartLoopInput, loopView, pauseLoop, resumeLoop, startLoop, steerLoop, stopLoop } from "./loops.ts";
import { proxyMessages } from "./proxy.ts";
import { type RoutineInput, createRoutine, deleteRoutine, listRoutines, runRoutineNow, setRoutinePaused } from "./routines.ts";
import { teamBox } from "./team.ts";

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
route("GET", "/health", async ({ ctx }) =>
  json({ ok: true, apiKey: !!ctx.env.ANTHROPIC_API_KEY, push: !!ctx.env.APNS_KEY_P8, selfHosted: true, machine: await ctx.runtime.status() }),
);

// ---- fast lane ----
/** Save the Claude API key from the app: checked against the API, kept only in the server's config file. */
route("PUT", "/settings/api-key", async ({ req, ctx }) => {
  const { key } = await readJson<{ key?: string }>(req);
  const k = String(key ?? "").trim();
  if (!/^sk-ant-[A-Za-z0-9_-]{20,300}$/.test(k)) bad("that doesn't look like an Anthropic API key (sk-ant-…)");
  const check = await fetch(`${ctx.env.ANTHROPIC_BASE_URL.replace(/\/+$/, "")}/v1/models?limit=1`, {
    headers: { "x-api-key": k, "anthropic-version": "2023-06-01" },
    signal: AbortSignal.timeout(15_000),
  }).catch(() => null);
  if (!check) throw new HttpError(502, "the server couldn't reach the Claude API to check the key");
  if (check.status === 401 || check.status === 403) bad("Claude rejected that key");
  if (!check.ok) throw new HttpError(502, `the Claude API answered ${check.status} while checking the key`);
  saveEnvValue(ctx.env.ENV_FILE ?? `${ctx.env.DATA_DIR}/forge.env`, "ANTHROPIC_API_KEY", k);
  ctx.env.ANTHROPIC_API_KEY = k;
  ctx.client = new Anthropic({ apiKey: k, baseURL: ctx.env.ANTHROPIC_BASE_URL });
  return json({ ok: true, apiKey: true });
});

/** Claude calls need the server's API key: say so plainly instead of letting Anthropic reject a placeholder. */
function needKey(ctx: Ctx): void {
  if (!ctx.env.ANTHROPIC_API_KEY) throw new HttpError(409, "No Claude API key on your server yet. Add it in the app: Settings → Claude API key.");
}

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
  needKey(ctx);
  return json(await startRun(ctx, await readJson<StartRunInput>(req)));
});
route("GET", "/runs/:id/stream", async ({ req, ctx, params }) => streamRun(ctx, params.id, req.signal));
route("POST", "/runs/:id/reply", async ({ req, ctx, params }) => {
  const { text } = await readJson<{ text: string }>(req);
  if (params.id.startsWith("loop_")) return json(await steerLoop(ctx, params.id, text ?? "")); // a reply to a loop is a steer
  await replyToRun(ctx, params.id, text ?? "");
  return json({ ok: true });
});
route("POST", "/runs/:id/confirm", async ({ req, ctx, params }) => {
  const { toolUseId, allow } = await readJson<{ toolUseId: string; allow: boolean }>(req);
  if (!toolUseId) bad("toolUseId required");
  await confirmTool(ctx, params.id, toolUseId, !!allow);
  return json({ ok: true });
});
route("POST", "/runs/:id/stop", async ({ ctx, params }) => {
  if (params.id.startsWith("loop_")) await stopLoop(ctx, params.id);
  else await stopRun(ctx, params.id);
  return json({ ok: true });
});

// ---- loop mode: a Master drives the workers in loops until the goal is met ----
route("POST", "/loops", async ({ req, ctx }) => {
  needKey(ctx);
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
route("GET", "/routines", async ({ ctx }) => json(await listRoutines(ctx)));
route("POST", "/routines", async ({ req, ctx }) => json(await createRoutine(ctx, await readJson<RoutineInput>(req))));
route("PATCH", "/routines/:id", async ({ req, ctx, params }) => {
  const { paused } = await readJson<{ paused: boolean }>(req);
  await setRoutinePaused(ctx, params.id, !!paused);
  return json({ ok: true });
});
route("POST", "/routines/:id/run", async ({ ctx, params }) => {
  needKey(ctx);
  return json(await runRoutineNow(ctx, params.id));
});
route("DELETE", "/routines/:id", async ({ ctx, params }) => {
  await deleteRoutine(ctx, params.id);
  return json({ ok: true });
});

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
  const base = (ctx.env.PUBLIC_URL ?? `${req.headers.get("x-forwarded-proto") ?? url.protocol.replace(":", "")}://${req.headers.get("x-forwarded-host") ?? url.host}`).replace(/\/+$/, "");
  return json({ url: `${base}/preview/${token}/` });
});

// ---- approvals ----
route("GET", "/approvals", async ({ ctx, url }) => json(await ctx.approvals.list(url.searchParams.get("status") ?? undefined)));
route("POST", "/approvals/:id", async ({ req, ctx, params }) => {
  const { allow } = await readJson<{ allow: boolean }>(req);
  return json(await ctx.approvals.decide(params.id, !!allow));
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
