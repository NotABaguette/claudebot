import { createHash, randomBytes } from "node:crypto";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { type OAuthClientProvider, UnauthorizedError, auth } from "@modelcontextprotocol/sdk/client/auth.js";
import { SSEClientTransport } from "@modelcontextprotocol/sdk/client/sse.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import type { OAuthClientInformationMixed, OAuthClientMetadata, OAuthTokens } from "@modelcontextprotocol/sdk/shared/auth.js";
import { checkPublicUrl } from "./addresses.ts";
import { audit } from "./audit.ts";
import type { Ctx } from "./context.ts";
import { newId } from "./db.ts";
import { HttpError, bad, notFound, nowIso } from "./http.ts";
import { forgetSecretValues } from "./secrets.ts";
import { vaultOf } from "./vault.ts";

/**
 * MCP connections: remote MCP servers the user adds (a URL, plus a key or an OAuth sign-in). Credentials stay
 * in the vault on this server:
 *  - chat bots reach the tools through two fixed tools, find_tools and call_tool, so connecting a server never
 *    changes a chat's tool list (the prompt cache and earlier reasoning stay valid);
 *  - background runs reach them through the internal listener (/mcp/:id with the run's token), which adds the
 *    credential on the way out, so no token enters a team machine.
 * Each tool must be approved: a tool that is new or whose description changed upstream stays off until the
 * user approves it, because tool descriptions are read by the model. Every call is audited.
 */

export type ToolMode = "allow" | "ask" | "off";
export type AuthKind = "none" | "bearer" | "oauth";

export interface McpTool {
  name: string;
  description?: string;
  inputSchema?: unknown;
  annotations?: { readOnlyHint?: boolean; destructiveHint?: boolean; title?: string };
}

interface Row {
  id: string;
  name: string;
  url: string;
  auth: AuthKind;
  chat_id: string | null;
  secret_enc: string | null;
  status: string;
  last_error: string | null;
  created_at: string;
  updated_at: string;
  kind: string;
  origin: string;
  enabled: number;
  bot_ids: string | null;
  tools_json: string | null;
  approved_json: string | null;
  modes_json: string | null;
}

export interface ConnectionView {
  id: string;
  name: string;
  url: string;
  auth: AuthKind;
  chatId: string | null;
  botIds: string[] | null;
  enabled: boolean;
  status: string;
  lastError: string | null;
  origin: string;
  tools: { name: string; description: string; mode: ToolMode; approved: boolean; readOnly: boolean }[];
  /** Tools that are new or changed upstream since the user approved them. */
  needsReview: number;
  createdAt: string;
}

const NAME = /^[a-z][a-z0-9_]{0,30}$/;
const MAX_RESULT = 40_000;

/** Tests reach fake servers on 127.0.0.1. */
let allowPrivate = false;
export function setMcpTestOptions(o: { allowPrivate?: boolean } | null): void {
  allowPrivate = !!o?.allowPrivate;
  for (const c of clients.values()) void c.client.close().catch(() => undefined);
  clients.clear();
}

const parse = <T>(s: string | null, fallback: T): T => {
  if (!s) return fallback;
  try {
    return JSON.parse(s) as T;
  } catch {
    return fallback;
  }
};

const toolHash = (t: McpTool) => createHash("sha256").update(JSON.stringify([t.name, t.description ?? "", t.inputSchema ?? null])).digest("hex").slice(0, 16);

export const fullToolName = (conn: string, tool: string) => `mcp__${conn}__${tool}`;

function view(r: Row): ConnectionView {
  const tools = parse<McpTool[]>(r.tools_json, []);
  const approved = parse<Record<string, string>>(r.approved_json, {});
  const modes = parse<Record<string, ToolMode>>(r.modes_json, {});
  const list = tools.map((t) => {
    const ok = approved[t.name] === toolHash(t);
    return { name: t.name, description: (t.description ?? "").slice(0, 400), mode: modes[t.name] ?? defaultMode(t), approved: ok, readOnly: !!t.annotations?.readOnlyHint };
  });
  return {
    id: r.id,
    name: r.name,
    url: r.url,
    auth: r.auth,
    chatId: r.chat_id,
    botIds: parse<string[] | null>(r.bot_ids, null),
    enabled: !!r.enabled,
    status: r.status,
    lastError: r.last_error,
    origin: r.origin,
    tools: list,
    needsReview: list.filter((t) => !t.approved).length,
    createdAt: r.created_at,
  };
}

/** Tools that say they only read run without asking; anything else asks first until the user says otherwise. */
const defaultMode = (t: McpTool): ToolMode => (t.annotations?.readOnlyHint ? "allow" : "ask");

async function row(ctx: Ctx, id: string): Promise<Row> {
  const r = await ctx.db.prepare("SELECT * FROM connections WHERE id = ?").bind(id).first<Row>();
  if (!r) notFound("no such connection");
  return r;
}

export async function listConnections(ctx: Ctx): Promise<ConnectionView[]> {
  return (await ctx.db.prepare("SELECT * FROM connections ORDER BY name").all<Row>()).results.map(view);
}

export async function getConnection(ctx: Ctx, id: string): Promise<ConnectionView> {
  return view(await row(ctx, id));
}

async function checkUrl(raw: string): Promise<URL> {
  try {
    return await checkPublicUrl(raw, { allowPrivate });
  } catch (e) {
    bad(`url: ${(e as Error).message}`);
  }
}

export interface NewConnection {
  name: string;
  url: string;
  auth?: AuthKind;
  token?: string;
  chatId?: string | null;
  botIds?: string[] | null;
}

/** Add a connection, then connect: lists its tools, or returns where the user signs in (OAuth). */
export async function addConnection(ctx: Ctx, input: NewConnection, origin = "user"): Promise<{ connection: ConnectionView; authorizeUrl?: string }> {
  const name = String(input.name ?? "").trim().toLowerCase();
  if (!NAME.test(name) || name === "forge") bad("name: a-z, 0-9 and _, starting with a letter (it prefixes the tool names); not 'forge'");
  const url = await checkUrl(String(input.url ?? ""));
  const kind: AuthKind = input.auth ?? (input.token ? "bearer" : "none");
  if (!["none", "bearer", "oauth"].includes(kind)) bad("auth: none, bearer or oauth");
  if (kind === "bearer" && !input.token?.trim()) bad("a key is needed for auth: bearer");
  if (await ctx.db.prepare("SELECT 1 FROM connections WHERE name = ?").bind(name).first()) throw new HttpError(409, `a connection named ${name} already exists`);
  const id = newId("conn");
  const now = nowIso();
  const secret = kind === "bearer" ? vaultOf(ctx.env).seal(input.token!.trim()) : kind === "oauth" ? vaultOf(ctx.env).seal("{}") : null;
  await ctx.db
    .prepare("INSERT INTO connections (id, name, url, auth, chat_id, secret_enc, status, created_at, updated_at, origin, bot_ids) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)")
    .bind(id, name, url.href, kind, input.chatId ?? null, secret, now, now, origin, input.botIds?.length ? JSON.stringify(input.botIds) : null)
    .run();
  forgetSecretValues(ctx.env);
  await audit(ctx.db, { actor: "app", action: "connection.add", target: name, detail: { url: url.origin, auth: kind } });
  const r = await refreshConnection(ctx, id, { approveAll: true });
  return { connection: await getConnection(ctx, id), authorizeUrl: r.authorizeUrl };
}

export interface ConnectionPatch {
  enabled?: boolean;
  chatId?: string | null;
  botIds?: string[] | null;
  modes?: Record<string, ToolMode>;
  token?: string;
}

export async function updateConnection(ctx: Ctx, id: string, p: ConnectionPatch): Promise<ConnectionView> {
  const r = await row(ctx, id);
  const sets: string[] = [];
  const vals: unknown[] = [];
  if (p.enabled !== undefined) (sets.push("enabled = ?"), vals.push(p.enabled ? 1 : 0));
  if (p.chatId !== undefined) (sets.push("chat_id = ?"), vals.push(p.chatId));
  if (p.botIds !== undefined) (sets.push("bot_ids = ?"), vals.push(p.botIds?.length ? JSON.stringify(p.botIds) : null));
  if (p.modes) {
    const modes = { ...parse<Record<string, ToolMode>>(r.modes_json, {}) };
    for (const [k, v] of Object.entries(p.modes)) {
      if (!["allow", "ask", "off"].includes(v)) bad("modes: allow, ask or off");
      modes[k] = v;
    }
    sets.push("modes_json = ?");
    vals.push(JSON.stringify(modes));
  }
  if (p.token !== undefined) {
    if (r.auth !== "bearer") bad("only a key connection takes a new key");
    if (!p.token.trim()) bad("the key is empty");
    sets.push("secret_enc = ?");
    vals.push(vaultOf(ctx.env).seal(p.token.trim()));
  }
  if (!sets.length) return view(r);
  await ctx.db.prepare(`UPDATE connections SET ${sets.join(", ")}, updated_at = ? WHERE id = ?`).bind(...vals, nowIso(), id).run();
  drop(id);
  if (p.token !== undefined) {
    forgetSecretValues(ctx.env);
    await refreshConnection(ctx, id);
  }
  await audit(ctx.db, { actor: "app", action: "connection.update", target: r.name, detail: { ...p, token: p.token !== undefined ? "(replaced)" : undefined } });
  return getConnection(ctx, id);
}

export async function removeConnection(ctx: Ctx, id: string): Promise<void> {
  const r = await row(ctx, id);
  drop(id);
  await ctx.db.prepare("DELETE FROM connections WHERE id = ?").bind(id).run();
  await ctx.db.prepare("DELETE FROM oauth_states WHERE connection_id = ?").bind(id).run();
  forgetSecretValues(ctx.env);
  await audit(ctx.db, { actor: "app", action: "connection.remove", target: r.name });
}

/** The user approves the tools as the server describes them now. */
export async function approveTools(ctx: Ctx, id: string): Promise<ConnectionView> {
  const r = await row(ctx, id);
  const tools = parse<McpTool[]>(r.tools_json, []);
  await ctx.db.prepare("UPDATE connections SET approved_json = ?, updated_at = ? WHERE id = ?").bind(JSON.stringify(Object.fromEntries(tools.map((t) => [t.name, toolHash(t)]))), nowIso(), id).run();
  await audit(ctx.db, { actor: "app", action: "connection.approve", target: r.name, detail: { tools: tools.map((t) => t.name) } });
  return getConnection(ctx, id);
}

// ---------- OAuth: the server signs in on the user's behalf and keeps the tokens ----------

interface OAuthState {
  client?: OAuthClientInformationMixed;
  tokens?: OAuthTokens;
  verifier?: string;
}

class StoredOAuth implements OAuthClientProvider {
  authorizeUrl?: string;
  private ctx: Ctx;
  private id: string;
  private s: OAuthState;
  constructor(ctx: Ctx, id: string, s: OAuthState) {
    this.ctx = ctx;
    this.id = id;
    this.s = s;
  }
  get redirectUrl(): string {
    return `${(this.ctx.env.PUBLIC_URL ?? "http://localhost").replace(/\/+$/, "")}/oauth/callback`;
  }
  get clientMetadata(): OAuthClientMetadata {
    return { client_name: "Forge", redirect_uris: [this.redirectUrl], grant_types: ["authorization_code", "refresh_token"], response_types: ["code"], token_endpoint_auth_method: "none" };
  }
  async state(): Promise<string> {
    const state = randomBytes(24).toString("base64url");
    await this.ctx.db.prepare("DELETE FROM oauth_states WHERE created_at < ?").bind(new Date(Date.now() - 30 * 60_000).toISOString()).run();
    await this.ctx.db.prepare("INSERT INTO oauth_states (state, connection_id, created_at) VALUES (?, ?, ?)").bind(state, this.id, nowIso()).run();
    return state;
  }
  clientInformation() {
    return this.s.client;
  }
  async saveClientInformation(c: OAuthClientInformationMixed) {
    this.s.client = c;
    await this.save();
  }
  tokens() {
    return this.s.tokens;
  }
  async saveTokens(t: OAuthTokens) {
    this.s.tokens = t;
    await this.save();
    forgetSecretValues(this.ctx.env);
  }
  redirectToAuthorization(url: URL) {
    this.authorizeUrl = url.href;
  }
  async saveCodeVerifier(v: string) {
    this.s.verifier = v;
    await this.save();
  }
  codeVerifier() {
    if (!this.s.verifier) throw new Error("no sign-in in progress");
    return this.s.verifier;
  }
  private async save() {
    await this.ctx.db.prepare("UPDATE connections SET secret_enc = ?, updated_at = ? WHERE id = ?").bind(vaultOf(this.ctx.env).seal(JSON.stringify(this.s)), nowIso(), this.id).run();
  }
}

function oauthOf(ctx: Ctx, r: Row): StoredOAuth {
  return new StoredOAuth(ctx, r.id, r.secret_enc ? parse<OAuthState>(vaultOf(ctx.env).open(r.secret_enc), {}) : {});
}

/** The authorization server sent the user back: trade the code for tokens, then connect. */
export async function finishOAuth(ctx: Ctx, state: string, code: string): Promise<ConnectionView> {
  const s = await ctx.db.prepare("SELECT connection_id, created_at FROM oauth_states WHERE state = ?").bind(state).first<{ connection_id: string; created_at: string }>();
  if (!s || Date.now() - Date.parse(s.created_at) > 30 * 60_000) bad("this sign-in link expired; start again from Settings");
  await ctx.db.prepare("DELETE FROM oauth_states WHERE state = ?").bind(state).run();
  const r = await row(ctx, s.connection_id);
  await checkUrl(r.url);
  const provider = oauthOf(ctx, r);
  await auth(provider, { serverUrl: r.url, authorizationCode: code });
  await audit(ctx.db, { actor: "app", action: "connection.signed_in", target: r.name });
  await refreshConnection(ctx, r.id, { approveAll: !r.approved_json });
  return getConnection(ctx, r.id);
}

// ---------- talking to the servers ----------

interface Live {
  client: Client;
  used: number;
}
const clients = new Map<string, Live>();
let sweeper: NodeJS.Timeout | undefined;

function drop(id: string): void {
  const c = clients.get(id);
  clients.delete(id);
  if (c) void c.client.close().catch(() => undefined);
}

function sweep(): void {
  for (const [id, c] of clients) if (Date.now() - c.used > 5 * 60_000) drop(id);
  if (!clients.size && sweeper) {
    clearInterval(sweeper);
    sweeper = undefined;
  }
}

async function headersOf(ctx: Ctx, r: Row): Promise<Record<string, string>> {
  return r.auth === "bearer" && r.secret_enc ? { authorization: `Bearer ${vaultOf(ctx.env).open(r.secret_enc)}` } : {};
}

class NeedsSignIn extends Error {
  authorizeUrl?: string;
  constructor(authorizeUrl?: string) {
    super("needs sign-in");
    this.authorizeUrl = authorizeUrl;
  }
}

async function open(ctx: Ctx, r: Row): Promise<Client> {
  const live = clients.get(r.id);
  if (live) {
    live.used = Date.now();
    return live.client;
  }
  const url = await checkUrl(r.url);
  const provider = r.auth === "oauth" ? oauthOf(ctx, r) : undefined;
  const requestInit = { headers: await headersOf(ctx, r) };
  const client = new Client({ name: "forge", version: "1.0.0" });
  try {
    // servers that only speak the older SSE transport usually live at .../sse
    const transport = url.pathname.replace(/\/+$/, "").endsWith("/sse") ? new SSEClientTransport(url, { requestInit, authProvider: provider }) : new StreamableHTTPClientTransport(url, { requestInit, authProvider: provider });
    await client.connect(transport, { timeout: 30_000 });
  } catch (e) {
    if (e instanceof UnauthorizedError || /\b401\b|unauthorized/i.test(String((e as Error).message))) throw new NeedsSignIn(provider?.authorizeUrl);
    throw e;
  }
  clients.set(r.id, { client, used: Date.now() });
  sweeper ??= setInterval(sweep, 60_000);
  sweeper.unref?.();
  return client;
}

/** Connect and list the tools. New or changed tools need approval (approveAll: on first connect). */
export async function refreshConnection(ctx: Ctx, id: string, o: { approveAll?: boolean } = {}): Promise<{ status: string; authorizeUrl?: string }> {
  const r = await row(ctx, id);
  drop(id);
  const set = (status: string, err: string | null) => ctx.db.prepare("UPDATE connections SET status = ?, last_error = ?, updated_at = ? WHERE id = ?").bind(status, err, nowIso(), id).run();
  try {
    const client = await open(ctx, r);
    const tools: McpTool[] = [];
    let cursor: string | undefined;
    for (let page = 0; page < 10; page++) {
      const res = await client.listTools(cursor ? { cursor } : undefined, { timeout: 30_000 });
      for (const t of res.tools) tools.push({ name: t.name, description: t.description, inputSchema: t.inputSchema, annotations: t.annotations as McpTool["annotations"] });
      cursor = res.nextCursor;
      if (!cursor) break;
    }
    const approved = o.approveAll ? Object.fromEntries(tools.map((t) => [t.name, toolHash(t)])) : parse<Record<string, string>>(r.approved_json, {});
    await ctx.db.prepare("UPDATE connections SET tools_json = ?, approved_json = ?, status = 'connected', last_error = NULL, updated_at = ? WHERE id = ?").bind(JSON.stringify(tools.slice(0, 200)), JSON.stringify(approved), nowIso(), id).run();
    return { status: "connected" };
  } catch (e) {
    if (e instanceof NeedsSignIn) {
      await set("needs_auth", null);
      return { status: "needs_auth", authorizeUrl: e.authorizeUrl };
    }
    const msg = (e as Error).message ?? String(e);
    await set("error", msg.slice(0, 500));
    return { status: "error" };
  }
}

// ---------- tools for bots ----------

export interface AvailableTool {
  connectionId: string;
  connection: string;
  tool: McpTool;
  full: string;
  mode: ToolMode;
}

function inScope(r: Row, chatId: string, botIds: string[]): boolean {
  if (!r.enabled || r.status !== "connected") return false;
  if (r.chat_id && r.chat_id !== chatId) return false;
  const bots = parse<string[] | null>(r.bot_ids, null);
  return !bots || botIds.some((b) => bots.includes(b));
}

/** The approved, enabled tools a bot can use in a chat. */
export async function availableTools(ctx: Ctx, chatId: string, botIds: string[]): Promise<AvailableTool[]> {
  const out: AvailableTool[] = [];
  for (const r of (await ctx.db.prepare("SELECT * FROM connections WHERE enabled = 1").all<Row>()).results) {
    if (!inScope(r, chatId, botIds)) continue;
    const approved = parse<Record<string, string>>(r.approved_json, {});
    const modes = parse<Record<string, ToolMode>>(r.modes_json, {});
    for (const t of parse<McpTool[]>(r.tools_json, [])) {
      if (approved[t.name] !== toolHash(t)) continue;
      const mode = modes[t.name] ?? defaultMode(t);
      if (mode === "off") continue;
      out.push({ connectionId: r.id, connection: r.name, tool: t, full: fullToolName(r.name, t.name), mode });
    }
  }
  return out;
}

/** The connections a run's bots can use, by id. */
export async function connectionsFor(ctx: Ctx, chatId: string, botIds: string[]): Promise<{ id: string; name: string }[]> {
  return (await ctx.db.prepare("SELECT * FROM connections WHERE enabled = 1").all<Row>()).results.filter((r) => inScope(r, chatId, botIds)).map((r) => ({ id: r.id, name: r.name }));
}

/** How a run may use `mcp__<conn>__<tool>`: null when it isn't a connection's tool. */
export async function toolModeFor(ctx: Ctx, fullName: string, chatId: string, botIds: string[]): Promise<ToolMode | null> {
  const m = /^mcp__([a-z][a-z0-9_]*)__(.+)$/.exec(fullName);
  if (!m || m[1] === "forge") return null;
  const r = await ctx.db.prepare("SELECT * FROM connections WHERE name = ?").bind(m[1]).first<Row>();
  if (!r) return null;
  if (!inScope(r, chatId, botIds)) return "off";
  const t = parse<McpTool[]>(r.tools_json, []).find((x) => x.name === m[2]);
  if (!t || parse<Record<string, string>>(r.approved_json, {})[t.name] !== toolHash(t)) return "off";
  return parse<Record<string, ToolMode>>(r.modes_json, {})[t.name] ?? defaultMode(t);
}

/** One line per connection, for the bots' notes: what is connected and how to reach it. */
export async function catalogNote(ctx: Ctx, chatId: string, botIds: string[]): Promise<string> {
  const tools = await availableTools(ctx, chatId, botIds);
  if (!tools.length) return "";
  const by = new Map<string, string[]>();
  for (const t of tools) by.set(t.connection, [...(by.get(t.connection) ?? []), t.tool.name]);
  const lines = [...by].map(([c, names]) => `- ${c}: ${names.length} tool${names.length === 1 ? "" : "s"} (${names.slice(0, 12).join(", ")}${names.length > 12 ? ", …" : ""})`);
  return `<connected_tools>\nServices the user connected. Use find_tools to see a tool's inputs, then call_tool.\n${lines.join("\n")}\n</connected_tools>`;
}

export async function callConnectionTool(ctx: Ctx, t: AvailableTool, args: Record<string, unknown>, signal?: AbortSignal): Promise<{ text: string; isError: boolean }> {
  const r = await row(ctx, t.connectionId);
  let client: Client;
  try {
    client = await open(ctx, r);
  } catch (e) {
    if (e instanceof NeedsSignIn) {
      await ctx.db.prepare("UPDATE connections SET status = 'needs_auth', updated_at = ? WHERE id = ?").bind(nowIso(), r.id).run();
      return { text: `${r.name} needs the user to sign in again (Settings → Connections).`, isError: true };
    }
    return { text: `Couldn't reach ${r.name}: ${(e as Error).message}`, isError: true };
  }
  try {
    const res = await client.callTool({ name: t.tool.name, arguments: args }, undefined, { signal, timeout: 120_000 });
    return { text: resultText(res), isError: !!res.isError };
  } catch (e) {
    drop(r.id);
    return { text: `${t.full} failed: ${(e as Error).message}`, isError: true };
  }
}

function resultText(res: { content?: unknown; structuredContent?: unknown; toolResult?: unknown }): string {
  const parts: string[] = [];
  for (const c of (Array.isArray(res.content) ? res.content : []) as { type: string; text?: string; mimeType?: string; resource?: { uri?: string; text?: string } }[]) {
    if (c.type === "text") parts.push(c.text ?? "");
    else if (c.type === "resource") parts.push(c.resource?.text ?? `[resource ${c.resource?.uri ?? ""}]`);
    else parts.push(`[${c.type}${c.mimeType ? ` ${c.mimeType}` : ""} omitted]`);
  }
  if (!parts.length && res.structuredContent !== undefined) parts.push(JSON.stringify(res.structuredContent));
  if (!parts.length && res.toolResult !== undefined) parts.push(JSON.stringify(res.toolResult));
  const text = parts.join("\n").trim() || "(no output)";
  return text.length > MAX_RESULT ? `${text.slice(0, MAX_RESULT)}\n[… ${text.length - MAX_RESULT} more characters cut]` : text;
}

// ---------- the run proxy: team machines reach connections through this server ----------

const PASS = ["content-type", "accept", "mcp-session-id", "mcp-protocol-version", "last-event-id"];

/**
 * /mcp/:id on the internal listener. The run's token proves who is asking; the connection must be one this
 * run's chat may use; the credential is added here and never leaves the server.
 */
export async function proxyMcp(ctx: Ctx, req: Request, id: string): Promise<Response> {
  const token = /^Bearer\s+(.+)$/i.exec(req.headers.get("authorization") ?? "")?.[1] ?? null;
  const grant = ctx.runTokens.check(token);
  if (!grant) return Response.json({ error: "invalid or expired run token" }, { status: 401 });
  const r = await ctx.db.prepare("SELECT * FROM connections WHERE id = ?").bind(id).first<Row>();
  if (!r || !r.enabled || (r.chat_id && r.chat_id !== grant.chatId)) return Response.json({ error: "connection not available to this run" }, { status: 403 });
  let url: URL;
  try {
    url = await checkPublicUrl(r.url, { allowPrivate });
  } catch (e) {
    return Response.json({ error: (e as Error).message }, { status: 502 });
  }
  const body = req.method === "GET" || req.method === "HEAD" ? undefined : new Uint8Array(await req.arrayBuffer());
  const send = async () => {
    const h = new Headers();
    for (const k of PASS) {
      const v = req.headers.get(k);
      if (v) h.set(k, v);
    }
    if (r.auth === "bearer" && r.secret_enc) h.set("authorization", `Bearer ${vaultOf(ctx.env).open(r.secret_enc)}`);
    if (r.auth === "oauth") {
      const access = oauthOf(ctx, r).tokens()?.access_token;
      if (access) h.set("authorization", `Bearer ${access}`);
    }
    return fetch(url, { method: req.method, headers: h, body, redirect: "manual", signal: req.signal });
  };
  let res = await send();
  if (res.status === 401 && r.auth === "oauth") {
    // the access token expired: refresh it once
    try {
      const fresh = await ctx.db.prepare("SELECT * FROM connections WHERE id = ?").bind(id).first<Row>();
      if ((await auth(oauthOf(ctx, fresh!), { serverUrl: r.url })) === "AUTHORIZED") {
        Object.assign(r, await ctx.db.prepare("SELECT * FROM connections WHERE id = ?").bind(id).first<Row>());
        res = await send();
      }
    } catch {
      // stays 401
    }
    if (res.status === 401) await ctx.db.prepare("UPDATE connections SET status = 'needs_auth', updated_at = ? WHERE id = ?").bind(nowIso(), id).run();
  }
  const out = new Headers();
  for (const k of ["content-type", "mcp-session-id", "mcp-protocol-version", "cache-control"]) {
    const v = res.headers.get(k);
    if (v) out.set(k, v);
  }
  return new Response(res.body, { status: res.status, headers: out });
}
