import type { EventEmitter } from "node:events";
import { audit } from "./audit.ts";
import { routeFor } from "./custommodels.ts";
import { type Db, kvGet, kvSet } from "./db.ts";
import type { Env } from "./env.ts";
import { callProvider, mapModel, providerOf } from "./gateway.ts";
import { nowIso } from "./http.ts";
import { MODES } from "./models.ts";
import { type FailedCall, type ModelErrorLog, explainFailure, isAccessBlock, noteUnreachable } from "./modelerrors.ts";
import { redactModelBody } from "./redact.ts";
import { knownSecretValues } from "./secrets.ts";

/**
 * The spend ledger and its caps (the "LLM gateway" part of governance): every model call the server makes or
 * forwards is priced and recorded, and once the last hour or last 24 hours go over the cap, model calls are
 * refused and running work is stopped (queue.ts listens for "spend-cap").
 *
 * Prices are Claude's list prices for the tier models; with another provider they are an estimate.
 */

/** USD per million tokens. */
export const PRICES: Record<string, { input: number; output: number; cacheRead: number; cacheWrite: number }> = {
  "claude-haiku-5-5": { input: 0.1, output: 0.5, cacheRead: 0.01, cacheWrite: 0.125 },
  "claude-sonnet-5-5": { input: 2, output: 10, cacheRead: 0.1, cacheWrite: 2.5 },
  "claude-opus-5-5": { input: 4, output: 20, cacheRead: 0.2, cacheWrite: 5 },
  // a tier can be moved onto Fable 5.2 (modelsettings.ts)
  "claude-fable-5-2": { input: 8, output: 40, cacheRead: 0.2, cacheWrite: 10 },
};

export interface Usage {
  input_tokens?: number | null;
  output_tokens?: number | null;
  cache_read_input_tokens?: number | null;
  cache_creation_input_tokens?: number | null;
}

export function priceOf(model: string, u: Usage): number {
  const p = PRICES[model] ?? (/haiku/i.test(model) ? PRICES["claude-haiku-5-5"] : /fable/i.test(model) ? PRICES["claude-fable-5-2"] : /opus/i.test(model) ? PRICES["claude-opus-5-5"] : PRICES[MODES.build.model] ?? PRICES["claude-sonnet-5-5"]);
  return ((u.input_tokens ?? 0) * p.input + (u.output_tokens ?? 0) * p.output + (u.cache_read_input_tokens ?? 0) * p.cacheRead + (u.cache_creation_input_tokens ?? 0) * p.cacheWrite) / 1_000_000;
}

export interface SpendTag {
  source: string;
  runId?: string;
  chatId?: string;
  /** Not in the ledger: names the bot when a call fails (modelerrors.ts). */
  botId?: string;
}

export interface Limits {
  /** Max USD of model calls in any 24 hours. 0 = no cap. */
  dailyUsd: number;
  /** Max USD in any 60 minutes. 0 = no cap. */
  hourlyUsd: number;
  /** Background runs and loops at once; more wait in the queue. */
  maxConcurrentRuns: number;
}

const num = (v: unknown, fallback: number) => {
  const n = Number(v);
  return Number.isFinite(n) && n >= 0 ? n : fallback;
};

export class Meter {
  private lastCapEvent = 0;
  private db: Db;
  private bus: EventEmitter;
  private env: Env;
  constructor(db: Db, bus: EventEmitter, env: Env) {
    this.db = db;
    this.bus = bus;
    this.env = env;
  }

  defaults(): Limits {
    return {
      dailyUsd: num(this.env.DAILY_SPEND_USD, 20),
      hourlyUsd: num(this.env.HOURLY_SPEND_USD, 5),
      maxConcurrentRuns: Math.max(1, Math.floor(num(this.env.MAX_CONCURRENT_RUNS, 3))),
    };
  }

  async limits(): Promise<Limits> {
    const saved = await kvGet(this.db, "limits");
    const d = this.defaults();
    if (!saved) return d;
    const s = JSON.parse(saved) as Partial<Limits>;
    return { dailyUsd: num(s.dailyUsd, d.dailyUsd), hourlyUsd: num(s.hourlyUsd, d.hourlyUsd), maxConcurrentRuns: Math.max(1, Math.floor(num(s.maxConcurrentRuns, d.maxConcurrentRuns))) };
  }

  async setLimits(patch: Partial<Limits>): Promise<Limits> {
    const cur = await this.limits();
    const next: Limits = {
      dailyUsd: patch.dailyUsd === undefined ? cur.dailyUsd : Math.min(num(patch.dailyUsd, cur.dailyUsd), 100_000),
      hourlyUsd: patch.hourlyUsd === undefined ? cur.hourlyUsd : Math.min(num(patch.hourlyUsd, cur.hourlyUsd), 100_000),
      maxConcurrentRuns: patch.maxConcurrentRuns === undefined ? cur.maxConcurrentRuns : Math.max(1, Math.min(Math.floor(num(patch.maxConcurrentRuns, cur.maxConcurrentRuns)), 20)),
    };
    await kvSet(this.db, "limits", JSON.stringify(next));
    return next;
  }

  /** Real (not notional) spend since an ISO time. */
  async spentSince(iso: string): Promise<number> {
    const r = await this.db.prepare("SELECT COALESCE(SUM(usd), 0) AS s FROM spend WHERE notional = 0 AND at >= ?").bind(iso).first<{ s: number }>();
    return r?.s ?? 0;
  }

  async totals(now = Date.now()): Promise<{ hourUsd: number; dayUsd: number; notionalDayUsd: number }> {
    const day = new Date(now - 24 * 3600_000).toISOString();
    const n = await this.db.prepare("SELECT COALESCE(SUM(usd), 0) AS s FROM spend WHERE notional = 1 AND at >= ?").bind(day).first<{ s: number }>();
    return { hourUsd: await this.spentSince(new Date(now - 3600_000).toISOString()), dayUsd: await this.spentSince(day), notionalDayUsd: n?.s ?? 0 };
  }

  /** Why model calls are refused right now, or null. */
  async blocked(): Promise<string | null> {
    const l = await this.limits();
    if (!l.dailyUsd && !l.hourlyUsd) return null;
    const t = await this.totals();
    if (l.hourlyUsd && t.hourUsd >= l.hourlyUsd) return `The hourly spend cap ($${l.hourlyUsd}) is reached. Work resumes when the last hour's spend drops, or raise the cap in Settings → Safety.`;
    if (l.dailyUsd && t.dayUsd >= l.dailyUsd) return `The daily spend cap ($${l.dailyUsd}) is reached. Work resumes when the last 24 hours' spend drops, or raise the cap in Settings → Safety.`;
    return null;
  }

  // ---------- a team's own daily budget (on top of the global caps) ----------

  /** The team's daily limit in USD, or null for none. */
  async teamLimit(chatId: string): Promise<number | null> {
    const r = await this.db.prepare("SELECT daily_usd FROM chats WHERE id = ?").bind(chatId).first<{ daily_usd: number | null }>();
    return r?.daily_usd && r.daily_usd > 0 ? r.daily_usd : null;
  }

  /** Set (or with 0/null, clear) a team's daily limit. */
  async setTeamLimit(chatId: string, usd: number | null): Promise<void> {
    await this.db.prepare("UPDATE chats SET daily_usd = ? WHERE id = ?").bind(usd && usd > 0 ? Math.min(usd, 100_000) : null, chatId).run();
  }

  /** The team's real (not notional) spend in the last 24 hours. */
  async teamDay(chatId: string, now = Date.now()): Promise<number> {
    const r = await this.db
      .prepare("SELECT COALESCE(SUM(usd), 0) AS s FROM spend WHERE notional = 0 AND chat_id = ? AND at >= ?")
      .bind(chatId, new Date(now - 24 * 3600_000).toISOString())
      .first<{ s: number }>();
    return r?.s ?? 0;
  }

  /** Why this team may not start work or call a model right now (its own budget only), or null. */
  async teamBlocked(chatId: string): Promise<string | null> {
    const limit = await this.teamLimit(chatId);
    if (!limit) return null;
    const spent = await this.teamDay(chatId);
    if (spent < limit) return null;
    return `This team's daily budget ($${limit}) is reached: $${spent.toFixed(2)} spent in the last 24 hours. Its work resumes when that drops, or raise the budget in Team settings.`;
  }

  /** The global caps, then the team's own budget. */
  async blockedFor(chatId?: string): Promise<string | null> {
    return (await this.blocked()) ?? (chatId ? await this.teamBlocked(chatId) : null);
  }

  async record(tag: SpendTag, model: string, usd: number, notional = false): Promise<void> {
    if (!(usd > 0)) return;
    await this.db
      .prepare("INSERT INTO spend (at, source, run_id, chat_id, model, usd, notional) VALUES (?, ?, ?, ?, ?, ?, ?)")
      .bind(nowIso(), tag.source.slice(0, 40), tag.runId ?? null, tag.chatId ?? null, model.slice(0, 100), usd, notional ? 1 : 0)
      .run();
    if (notional) return;
    const why = await this.blocked();
    if (why && Date.now() - this.lastCapEvent > 60_000) {
      this.lastCapEvent = Date.now();
      this.bus.emit("spend-cap", why);
    }
  }

  /** Record the usage of a Messages API response (JSON or SSE) without delaying it. */
  watch(res: Response, tag: SpendTag, model: string): Response {
    if (!res.ok || !res.body) return res;
    const type = res.headers.get("content-type") ?? "";
    if (type.includes("text/event-stream")) {
      const [out, mine] = res.body.tee();
      void this.readStream(mine, tag, model);
      return new Response(out, { status: res.status, statusText: res.statusText, headers: res.headers });
    }
    void res
      .clone()
      .json()
      .then((j) => this.record(tag, model, priceOf(model, (j as { usage?: Usage }).usage ?? {})))
      .catch(() => {});
    return res;
  }

  private async readStream(body: ReadableStream<Uint8Array>, tag: SpendTag, model: string): Promise<void> {
    const usage: Usage = {};
    const take = (u: Usage | undefined) => {
      if (!u) return;
      for (const k of ["input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"] as const) {
        const v = u[k];
        if (typeof v === "number" && v > (usage[k] ?? 0)) usage[k] = v;
      }
    };
    const dec = new TextDecoder();
    let buf = "";
    try {
      const reader = body.getReader();
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let nl: number;
        while ((nl = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, nl).trim();
          buf = buf.slice(nl + 1);
          if (!line.startsWith("data:")) continue;
          try {
            const e = JSON.parse(line.slice(5)) as { type?: string; message?: { usage?: Usage }; usage?: Usage };
            if (e.type === "message_start") take(e.message?.usage);
            else if (e.type === "message_delta") take(e.usage);
          } catch {
            // not JSON
          }
        }
      }
    } catch {
      // the client went away; count what we saw
    }
    await this.record(tag, model, priceOf(model, usage)).catch(() => {});
  }
}

const capError = (message: string) =>
  new Response(JSON.stringify({ type: "error", error: { type: "rate_limit_error", message } }), {
    status: 429,
    headers: { "content-type": "application/json", "x-should-retry": "false" },
  });

/** callProvider with the caps in front and the ledger behind. */
export async function meteredCall(env: Env, meter: Meter | undefined, tag: SpendTag, path: string, init: Parameters<typeof callProvider>[2]): Promise<Response> {
  const isMessages = path.split("?")[0] === "/v1/messages" && init.method === "POST";
  // credentials never reach the provider, whoever made the call (redact.ts)
  if (isMessages && init.body) init = { ...init, body: await redactModelBody(env, init.body, tag) };
  if (!isMessages) return callProvider(env, path, init);
  if (meter) {
    const why = await meter.blockedFor(tag.chatId);
    if (why) return capError(why);
  }
  let model = "";
  try {
    model = String((JSON.parse(init.body ?? "{}") as { model?: string }).model ?? "");
  } catch {
    // callProvider reports the bad body
  }
  // a failure keeps the host's own reason, and is logged without anything of the conversation (modelerrors.ts)
  const failed = async (): Promise<FailedCall> => {
    const p = providerOf(env);
    let host = p.baseUrl;
    try {
      host = new URL(p.baseUrl).hostname;
    } catch {
      // keep it as configured
    }
    return { tag, model: model && mapModel(p, model), host, body: init.body, secrets: [env.ANTHROPIC_API_KEY, ...(await knownSecretValues(env).catch(() => []))] };
  };
  // a host that shut this team out of a model isn't asked again for a while: every refusal may count against it
  const providerModel = model && mapModel(providerOf(env), model);
  if (tag.chatId && providerModel) {
    const block = await modelBlock(env, tag.chatId, providerModel);
    if (block) return blockedResponse(block, providerModel);
  }
  let res: Response;
  try {
    res = await callProvider(env, path, init, routeFor(env, tag.chatId, model) ?? undefined);
  } catch (e) {
    noteUnreachable(e, await failed());
    throw e;
  }
  if (!res.ok) {
    const { response, logged } = await explainFailure(res, await failed());
    res = response;
    if (tag.chatId && providerModel && isAccessBlock(logged.status, logged.reason)) await setModelBlock(env, tag.chatId, providerModel, logged);
  }
  return meter ? meter.watch(res, tag, model) : res;
}

// ---------- a model a host has shut a team out of ----------

/** How long a team's calls to a model stay stopped after its host shut them out (or until the model is changed). */
export const BLOCK_HOURS = 6;

interface ModelBlock {
  reason: string;
  host: string;
  upstream?: string;
  until: string;
}

const blockKey = (chatId: string, model: string) => `model-block:${chatId}:${model}`;

export async function modelBlock(env: Env, chatId: string, model: string): Promise<ModelBlock | null> {
  const raw = await kvGet(env.DB, blockKey(chatId, model));
  if (!raw) return null;
  try {
    const b = JSON.parse(raw) as ModelBlock;
    return Date.parse(b.until) > Date.now() ? b : null;
  } catch {
    return null;
  }
}

async function setModelBlock(env: Env, chatId: string, model: string, logged: ModelErrorLog): Promise<void> {
  const block: ModelBlock = { reason: logged.reason, host: logged.host, ...(logged.upstream ? { upstream: logged.upstream } : {}), until: new Date(Date.now() + BLOCK_HOURS * 3_600_000).toISOString() };
  await kvSet(env.DB, blockKey(chatId, model), JSON.stringify(block));
  await audit(env.DB, { actor: "gateway", action: "model.blocked", target: model, detail: { chat: chatId, reason: logged.reason, until: block.until } }).catch(() => {});
  console.warn(`calls to ${model} stopped for chat ${chatId} until ${block.until}: ${logged.reason}`);
}

function blockedResponse(b: ModelBlock, model: string): Response {
  const who = b.upstream ?? b.host;
  const message = `Not sent: ${who} shut this team out of ${model} ("${b.reason}"). Pick another model in Settings → Model provider; Forge tries this one again after ${b.until.slice(11, 16)} UTC.`;
  return new Response(JSON.stringify({ type: "error", error: { type: "permission_error", message } }), {
    status: 403,
    headers: { "content-type": "application/json", "x-should-retry": "false" },
  });
}

/** Headers callers set on ctx.client requests to tag their spend; stripped before the provider sees them. */
export const TAG_HEADERS = { source: "x-forge-source", runId: "x-forge-run", chatId: "x-forge-chat", botId: "x-forge-bot" } as const;

export function tagHeaders(tag: SpendTag): Record<string, string> {
  const h: Record<string, string> = { [TAG_HEADERS.source]: tag.source };
  if (tag.runId) h[TAG_HEADERS.runId] = tag.runId;
  if (tag.chatId) h[TAG_HEADERS.chatId] = tag.chatId;
  if (tag.botId) h[TAG_HEADERS.botId] = tag.botId;
  return h;
}

/** A fetch for the Anthropic SDK (ctx.client): through the gateway, with caps and the ledger. */
export function meteredFetch(getEnv: () => Env, meter: Meter): typeof fetch {
  return (async (input: string | URL | Request, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url);
    const headers = new Headers(init?.headers);
    const tag: SpendTag = { source: headers.get(TAG_HEADERS.source) ?? "server", runId: headers.get(TAG_HEADERS.runId) ?? undefined, chatId: headers.get(TAG_HEADERS.chatId) ?? undefined, botId: headers.get(TAG_HEADERS.botId) ?? undefined };
    for (const h of Object.values(TAG_HEADERS)) headers.delete(h);
    const body = typeof init?.body === "string" ? init.body : init?.body ? await new Response(init.body).text() : undefined;
    return meteredCall(getEnv(), meter, tag, url.pathname + url.search, { method: init?.method ?? "GET", headers, body, signal: init?.signal ?? undefined });
  }) as typeof fetch;
}
