import { lookup } from "node:dns/promises";
import { isIP } from "node:net";
import { privateAddress } from "./addresses.ts";
import type { Env } from "./env.ts";
import { MODES, type Mode } from "./models.ts";
import { IMAGE_TOKENS, anthropicError, estimateTokens, fromChatResponse, fromChatStream, hasStrictParts, jsonOnly, relaxedChatRequest, schemaNote, toChatRequest } from "./openai.ts";

/**
 * Every model call goes through here: the app's chat (proxy.ts), the server's own calls (Loop Master, Coach,
 * reviews; ctx.client's fetch) and Claude Code on the team machines (runproxy.ts). Callers always speak the
 * Anthropic Messages API and name models by tier (the Claude model ids in models.ts).
 *
 * The provider is any endpoint that speaks
 *   - the Anthropic Messages API ("anthropic": Anthropic itself, or a compatible gateway), or
 *   - the OpenAI Chat Completions API ("openai": translated in openai.ts),
 * with the user's model name for each tier (Fast / Build / Deep).
 */

export type ProviderKind = "anthropic" | "openai";

export interface Provider {
  kind: ProviderKind;
  baseUrl: string;
  apiKey: string;
  models: Record<Mode, string>;
}

export const ANTHROPIC_URL = "https://api.anthropic.com";

export function providerOf(env: Env): Provider {
  const kind: ProviderKind = env.MODEL_PROVIDER === "openai" ? "openai" : "anthropic";
  const fallback = (m: Mode) => (kind === "anthropic" ? MODES[m].model : "");
  return {
    kind,
    baseUrl: (env.ANTHROPIC_BASE_URL || ANTHROPIC_URL).replace(/\/+$/, ""),
    apiKey: env.ANTHROPIC_API_KEY,
    models: { fast: env.MODEL_FAST || fallback("fast"), build: env.MODEL_BUILD || fallback("build"), deep: env.MODEL_DEEP || fallback("deep") },
  };
}

export function isAnthropicHost(baseUrl: string): boolean {
  try {
    return new URL(baseUrl).hostname === "api.anthropic.com";
  } catch {
    return false;
  }
}

/** The tier a model name a caller sends stands for (a tier id, or any Claude model name). */
export function tierOf(model: string): Mode {
  for (const m of ["fast", "build", "deep"] as Mode[]) if (MODES[m].model === model) return m;
  if (/haiku/i.test(model)) return "fast";
  if (/opus|fable/i.test(model)) return "deep";
  return "build";
}

/** Tier id (or any Claude model name a caller sends) -> the provider's model name. */
export function mapModel(p: Provider, model: string): string {
  return p.models[tierOf(model)] || model;
}

function isOpenAIHost(baseUrl: string): boolean {
  try {
    return new URL(baseUrl).hostname === "api.openai.com";
  } catch {
    return false;
  }
}

/** OpenAI's own reasoning models want max_completion_tokens; most compatible servers want max_tokens. */
function maxTokensField(p: Provider): "max_tokens" | "max_completion_tokens" {
  return isOpenAIHost(p.baseUrl) ? "max_completion_tokens" : "max_tokens";
}

function openaiUrl(p: Provider, path: string): string {
  // accept https://host, https://host/v1 or https://host/api/v1 ...
  return /\/v\d+[a-z]*$/.test(p.baseUrl) ? `${p.baseUrl}${path}` : `${p.baseUrl}/v1${path}`;
}

/** Claude's own models (no lookup needed), assumed only when the provider is Anthropic itself. */
const KNOWN_WINDOWS: Record<string, number> = { "claude-haiku-5-5": 1_000_000, "claude-sonnet-5-5": 1_000_000, "claude-opus-5-5": 1_000_000, "claude-fable-5-2": 1_000_000 };
const modelLists = new Map<string, { windows: Map<string, number>; at: number }>();

const positive = (v: string | undefined): number | null => {
  const n = Math.floor(Number(v));
  return Number.isFinite(n) && n > 0 ? n : null;
};

/**
 * The window the config gives for a model (a tier id or the provider's name for it): the tier's own setting
 * (MODEL_CONTEXT_WINDOW_FAST / _BUILD / _DEEP), else MODEL_CONTEXT_WINDOW. When one provider model serves several
 * tiers, the smallest of their settings. Null when nothing is set.
 */
export function configuredWindow(env: Env, model: string): number | null {
  const p = providerOf(env);
  const tiers = (["fast", "build", "deep"] as Mode[]).filter((m) => MODES[m].model === model || p.models[m] === model);
  const perTier: Record<Mode, string | undefined> = { fast: env.MODEL_CONTEXT_WINDOW_FAST, build: env.MODEL_CONTEXT_WINDOW_BUILD, deep: env.MODEL_CONTEXT_WINDOW_DEEP };
  const set = tiers.map((m) => positive(perTier[m])).filter((n): n is number => n !== null);
  return set.length ? Math.min(...set) : positive(env.MODEL_CONTEXT_WINDOW);
}

/**
 * A model's context window in tokens: the configured one (configuredWindow), else as its provider lists it:
 * Anthropic's Models API (max_input_tokens), or an OpenAI-style /models list (OpenRouter's context_length, vLLM's
 * max_model_len), which an Anthropic-compatible gateway is asked for too. Claude's own windows are assumed only
 * for Anthropic itself: a gateway may serve the Claude tier ids with a much smaller model. Cached for 6 hours
 * (10 minutes when the list couldn't be read). Null when nobody says.
 */
export async function listedWindow(env: Env, model: string): Promise<number | null> {
  const configured = configuredWindow(env, model);
  if (configured) return configured;
  const p = providerOf(env);
  const official = p.kind === "anthropic" && isAnthropicHost(p.baseUrl);
  if (official && KNOWN_WINDOWS[model]) return KNOWN_WINDOWS[model];
  if (!p.apiKey) return null;
  // (an OpenAI-style host lists every model at once; Anthropic's is asked per model)
  const key = official ? `${p.baseUrl}#${model}` : p.baseUrl;
  const cached = modelLists.get(key);
  if (cached && Date.now() - cached.at < (cached.windows.size ? 6 * 3_600_000 : 600_000)) return cached.windows.get(model) ?? null;
  const windows = new Map<string, number>();
  try {
    if (!official) {
      const headers: Record<string, string> = { authorization: `Bearer ${p.apiKey}` };
      if (p.kind === "anthropic") headers["x-api-key"] = p.apiKey; // compatible gateways differ in which header they read
      const r = await fetch(openaiUrl(p, "/models"), { headers, signal: AbortSignal.timeout(15_000), redirect: "error" });
      if (r.ok) {
        const list = ((await r.json()) as { data?: Record<string, unknown>[] }).data ?? [];
        for (const m of list) {
          const v = Number(m.context_length ?? m.max_model_len ?? m.context_window ?? m.max_context_length);
          if (typeof m.id === "string" && v > 0) windows.set(m.id, v);
        }
      }
    } else {
      const r = await fetch(`${p.baseUrl}/v1/models/${encodeURIComponent(model)}`, { headers: { "x-api-key": p.apiKey, "anthropic-version": "2023-06-01" }, signal: AbortSignal.timeout(15_000), redirect: "error" });
      const v = r.ok ? Number(((await r.json()) as { max_input_tokens?: unknown }).max_input_tokens) : 0;
      if (v > 0) windows.set(model, v);
    }
  } catch {
    // unreachable: try again later
  }
  modelLists.set(key, { windows, at: Date.now() });
  return windows.get(model) ?? null;
}

/** Tests. */
export function forgetModelLists(): void {
  modelLists.clear();
  tokenizers.clear();
}

/** The tiers whose model reads images (MODEL_VISION_TIERS, e.g. "build,deep"). */
export function visionTiers(env: Env): Set<Mode> {
  const names = (env.MODEL_VISION_TIERS ?? "").toLowerCase().split(/[\s,]+/);
  return new Set((["fast", "build", "deep"] as Mode[]).filter((m) => names.includes(m)));
}

// ---------- counting tokens ----------

/**
 * Token-count endpoints a model server may have, at its root (not under /v1): vLLM's /tokenize (applies the chat
 * template, so tools and roles count) and LiteLLM's /utils/token_counter. Which one a host has is remembered
 * for an hour; so is having none.
 */
const TOKENIZE_PATHS = ["/tokenize", "/utils/token_counter"];
const tokenizers = new Map<string, { path: string | null; at: number }>();

/**
 * Input tokens of an Anthropic request, by the provider's own tokenizer when it has an endpoint for that,
 * otherwise estimated (estimateTokens: by script, so Persian and Arabic aren't undercounted).
 */
export async function countTokens(env: Env, body: Record<string, unknown>, signal?: AbortSignal): Promise<number> {
  const p = providerOf(env);
  const root = p.baseUrl.replace(/\/v\d+[a-z]*$/, "");
  const known = tokenizers.get(root);
  const fresh = known && Date.now() - known.at < 3_600_000;
  if (fresh && known.path === null) return estimateTokens(body);
  const model = mapModel(p, typeof body.model === "string" ? body.model : "");
  // the images are counted here: a tokenizer would be sent every picture's bytes just to count them
  let images = 0;
  const chat = toChatRequest(body, model);
  const messages = (chat.messages as Record<string, unknown>[]).map((m) => {
    if (!Array.isArray(m.content)) return m;
    const parts = (m.content as { type?: string }[]).filter((c) => (c.type === "image_url" ? (images++, false) : true));
    return { ...m, content: parts };
  });
  const req = JSON.stringify({ model, messages, ...(chat.tools ? { tools: chat.tools } : {}), add_generation_prompt: true });
  const headers = { authorization: `Bearer ${p.apiKey}`, "x-api-key": p.apiKey, "content-type": "application/json" };
  for (const path of fresh && known.path ? [known.path] : TOKENIZE_PATHS) {
    try {
      const r = await fetch(root + path, { method: "POST", headers, body: req, signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(10_000)]) : AbortSignal.timeout(10_000), redirect: "error" });
      if ([404, 405, 501].includes(r.status)) {
        await r.body?.cancel();
        continue;
      }
      if (!r.ok) {
        await r.body?.cancel();
        return estimateTokens(body); // there, but not answering now
      }
      const j = (await r.json()) as { count?: unknown; total_tokens?: unknown; tokens?: unknown };
      const n = Number(j.count ?? j.total_tokens ?? (Array.isArray(j.tokens) ? j.tokens.length : Number.NaN));
      if (!(n >= 0)) continue;
      tokenizers.set(root, { path, at: Date.now() });
      return n + images * IMAGE_TOKENS;
    } catch {
      return estimateTokens(body);
    }
  }
  tokenizers.set(root, { path: null, at: Date.now() });
  return estimateTokens(body);
}

const jsonResponse = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const noRetry = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", "x-should-retry": "false" } });

/**
 * The conversation a model call belongs to (a run id, or the chat id for the chat lane), sent to any provider but
 * Anthropic and OpenAI themselves, so a gateway in front of several model replicas can keep one conversation on
 * one replica and reuse its prompt cache. Callers set it on callProvider's headers.
 */
export const SESSION_HEADER = "x-forge-session";

/**
 * An Anthropic-compatible server that isn't Anthropic refused a request (callProvider): what can be done about
 * two things such servers often lack.
 *   - Structured output (output_config.format): asked again without it, the schema written into the system
 *     prompt instead, and the JSON taken out of the reply (jsonOnly), as on the OpenAI path.
 *   - count_tokens: answered by countTokens (the server's tokenizer, or an estimate).
 * Anything else, and a retry that fails too, returns the server's first answer.
 */
async function compatibleFallback(env: Env, path: string, init: { method: string; signal?: AbortSignal }, headers: Headers, body: Record<string, unknown>, requested: string, res: Response, provider?: Provider): Promise<Response> {
  const p = provider ?? providerOf(env);
  const route = path.split("?")[0];
  const config = body.output_config as { format?: { schema?: unknown } } | undefined;
  if (route === "/v1/messages" && init.method === "POST" && config?.format && [400, 404, 422].includes(res.status)) {
    const { format, ...rest } = config;
    const plain: Record<string, unknown> = { ...body };
    if (Object.keys(rest).length) plain.output_config = rest;
    else delete plain.output_config;
    const note = schemaNote(format.schema);
    plain.system = Array.isArray(body.system) ? [...body.system, { type: "text", text: note }] : `${typeof body.system === "string" ? body.system : ""}\n\n${note}`.trim();
    const again = await fetch(p.baseUrl + path, { method: "POST", headers, body: JSON.stringify(plain), signal: init.signal, redirect: "error" });
    if (!again.ok) {
      await again.body?.cancel();
      return res;
    }
    await res.body?.cancel();
    // a streamed reply goes as it comes: callers that want JSON ask without streaming
    if (body.stream || !(again.headers.get("content-type") ?? "").includes("json")) return again;
    const message = (await again.json()) as { content?: { type: string; text?: string }[] };
    for (const b of message.content ?? []) if (b.type === "text" && b.text) b.text = jsonOnly(b.text);
    return jsonResponse(200, message);
  }
  if (route === "/v1/messages/count_tokens" && [404, 405].includes(res.status)) {
    await res.body?.cancel();
    // (the tier name, not the provider's: countTokens maps it itself)
    return jsonResponse(200, { input_tokens: await countTokens(env, { ...body, model: requested }, init.signal) });
  }
  return res;
}

/**
 * One Anthropic-format request (path like /v1/messages) -> the provider. Returns an Anthropic-format response.
 * `headers` are the caller's anthropic-version / anthropic-beta / accept headers.
 */
export async function callProvider(env: Env, path: string, init: { method: string; headers?: Headers; body?: string; signal?: AbortSignal }, provider?: Provider): Promise<Response> {
  // provider: a team's custom model for this tier (custommodels.ts), else the server's own
  const p = provider ?? providerOf(env);
  // no-retry: Claude Code would otherwise retry an auth error for minutes before failing the run
  if (!p.apiKey) return noRetry(401, { type: "error", error: { type: "authentication_error", message: "No model API key on the server yet. Add it in the app: Settings → Model provider." } });
  const route = path.split("?")[0];
  const body = init.body ? (JSON.parse(init.body) as Record<string, unknown>) : undefined;
  const requested = typeof body?.model === "string" ? body.model : "";

  if (p.kind === "anthropic") {
    const headers = new Headers({ "content-type": "application/json", "anthropic-version": init.headers?.get("anthropic-version") ?? "2023-06-01", "x-api-key": p.apiKey });
    const official = isAnthropicHost(p.baseUrl);
    if (official) {
      for (const h of ["anthropic-beta", "accept", "x-stainless-helper-method"]) {
        const v = init.headers?.get(h);
        if (v) headers.set(h, v);
      }
    } else {
      headers.set("authorization", `Bearer ${p.apiKey}`); // compatible gateways differ in which header they read
      const session = init.headers?.get(SESSION_HEADER);
      if (session) headers.set(SESSION_HEADER, session);
    }
    let out = init.body;
    if (body) {
      if (requested) body.model = mapModel(p, requested);
      if (!official) {
        // Anthropic-only extensions (their beta headers aren't forwarded to other gateways)
        delete body.fallbacks;
        const t = body.thinking as { block_binding?: unknown } | undefined;
        if (t && typeof t === "object") delete t.block_binding;
      }
      out = JSON.stringify(body);
    }
    const res = await fetch(p.baseUrl + path, { method: init.method, headers, body: out, signal: init.signal, redirect: "error" });
    if (official || !body || res.ok) return res;
    return compatibleFallback(env, path, init, headers, body, requested, res, p);
  }

  // ---- OpenAI-compatible ----
  const auth: Record<string, string> = { authorization: `Bearer ${p.apiKey}`, "content-type": "application/json" };
  const session = init.headers?.get(SESSION_HEADER);
  if (session && !isOpenAIHost(p.baseUrl)) auth[SESSION_HEADER] = session;
  if (route === "/v1/messages" && init.method === "POST" && body) {
    const model = mapModel(p, requested);
    const chat = toChatRequest(body, model, { maxTokensField: maxTokensField(p), hoistToolImages: visionTiers(env).has(tierOf(requested)) });
    const send = (b: Record<string, unknown>) => fetch(openaiUrl(p, "/chat/completions"), { method: "POST", headers: auth, body: JSON.stringify(b), signal: init.signal, redirect: "error" });
    let upstream = await send(chat);
    if (!upstream.ok && hasStrictParts(chat) && [400, 404, 422].includes(upstream.status)) {
      // a server without structured output or strict tools refuses the request; the schema is in the system
      // prompt too, so ask again without them
      const again = await send(relaxedChatRequest(chat));
      if (again.ok) upstream = again;
    }
    if (!upstream.ok) return jsonResponse(upstream.status, anthropicError(upstream.status, await upstream.text()));
    if (body.stream && upstream.body) return new Response(fromChatStream(upstream.body, requested), { status: 200, headers: { "content-type": "text/event-stream", "cache-control": "no-cache" } });
    const message = fromChatResponse((await upstream.json()) as Record<string, unknown>, requested);
    if (chat.response_format || (body.output_config as { format?: unknown } | undefined)?.format) {
      for (const b of (message.content ?? []) as { type: string; text?: string }[]) if (b.type === "text" && b.text) b.text = jsonOnly(b.text);
    }
    return jsonResponse(200, message);
  }
  if (route === "/v1/messages/count_tokens" && body) {
    // no standard endpoint: the server's tokenizer if it has one, else an estimate (countTokens)
    return jsonResponse(200, { input_tokens: await countTokens(env, body, init.signal) });
  }
  if (route.startsWith("/v1/models")) {
    const data = (["fast", "build", "deep"] as Mode[]).map((m) => ({ type: "model", id: MODES[m].model, display_name: `${p.models[m]} (${m})`, created_at: "2026-01-01T00:00:00Z" }));
    return jsonResponse(200, { data, has_more: false, first_id: data[0].id, last_id: data[2].id });
  }
  return jsonResponse(404, { type: "error", error: { type: "not_found_error", message: `${route} is not available with an OpenAI-compatible provider` } });
}

/** A fetch for the Anthropic SDK (ctx.client): its requests go through callProvider with the live config. */
export function gatewayFetch(getEnv: () => Env): typeof fetch {
  return (async (input: string | URL | Request, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url);
    const headers = new Headers(init?.headers);
    const body = typeof init?.body === "string" ? init.body : init?.body ? await new Response(init.body).text() : undefined;
    return callProvider(getEnv(), url.pathname + url.search, { method: init?.method ?? "GET", headers, body, signal: init?.signal ?? undefined });
  }) as typeof fetch;
}

// ---------- configuring a provider from the app ----------


/**
 * A provider URL from the app must be public https: the server would otherwise call its own internal services
 * (the updater, cloud metadata). Local model servers (Ollama, vLLM on your LAN) need FORGE_ALLOW_PRIVATE_PROVIDER=1.
 */
export async function checkProviderUrl(raw: string, allowPrivate: boolean): Promise<string> {
  let u: URL;
  try {
    u = new URL(raw.trim());
  } catch {
    throw new Error("That isn't a valid URL.");
  }
  if (u.username || u.password || u.hash) throw new Error("Leave credentials out of the URL; put the key in the API key field.");
  if (allowPrivate) {
    if (u.protocol !== "https:" && u.protocol !== "http:") throw new Error("Use an http(s) URL.");
  } else {
    if (u.protocol !== "https:") throw new Error("Use an https URL.");
    const host = u.hostname.replace(/^\[|\]$/g, "");
    const addrs = isIP(host) ? [host] : (await lookup(host, { all: true }).catch(() => [])).map((a) => a.address);
    if (!addrs.length) throw new Error(`Can't resolve ${host}.`);
    if (addrs.some(privateAddress)) throw new Error("That address is private or local. To use a model server on your own network, set FORGE_ALLOW_PRIVATE_PROVIDER=1 in the server config.");
  }
  return u.href.replace(/\/+$/, "");
}
