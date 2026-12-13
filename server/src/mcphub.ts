import { randomBytes } from "node:crypto";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { type OAuthClientProvider, UnauthorizedError, auth } from "@modelcontextprotocol/sdk/client/auth.js";
import { SSEClientTransport } from "@modelcontextprotocol/sdk/client/sse.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import type { OAuthClientInformationMixed, OAuthClientMetadata, OAuthTokens } from "@modelcontextprotocol/sdk/shared/auth.js";
import { ReadBuffer, serializeMessage } from "@modelcontextprotocol/sdk/shared/stdio.js";
import type { Transport } from "@modelcontextprotocol/sdk/shared/transport.js";
import type { JSONRPCMessage } from "@modelcontextprotocol/sdk/types.js";
import type { ChildProcess } from "node:child_process";
import { type Resolver, checkPublicUrl, lanAllowed, privateAnyForm } from "./addresses.ts";
import { pinnedFetch } from "./pinnedfetch.ts";
import { audit } from "./audit.ts";
import type { Ctx } from "./context.ts";
import { newId } from "./db.ts";
import { HttpError, bad, notFound, nowIso } from "./http.ts";
import { findSecret } from "./brain.ts";
import { forgetSecretValues } from "./secrets.ts";
import { deskHeaders, isDeskUrl } from "./officedesk.ts";
import { type SkillTool, type StdioCommand, toolHash } from "./skillserver.ts";
import { teamBox } from "./team.ts";
import type { TeamBox } from "./machine.ts";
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
 *
 * A connection can also be a server that runs on the team machine (kind "stdio"): one the user adds by its
 * command, or the tool server of a skill (skillserver.ts). It starts inside the team's own container, once per
 * chat, and talks over stdin/stdout; it gets no credentials.
 */

export type ToolMode = "allow" | "ask" | "off";
export type AuthKind = "none" | "bearer" | "oauth";

export type McpTool = SkillTool;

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
  command_json: string | null;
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
  /** remote: a server at a URL. stdio: a command that runs on the team machine. */
  kind: "remote" | "stdio";
  command?: string;
  tools: { name: string; description: string; mode: ToolMode; approved: boolean; readOnly: boolean }[];
  /** Tools that are new or changed upstream since the user approved them. */
  needsReview: number;
  createdAt: string;
}

const NAME = /^[a-z][a-z0-9_]{0,30}$/;
const MAX_RESULT = 40_000;

/** Tests reach fake servers on 127.0.0.1. */
let allowPrivate = false;
/** Tests stand in for DNS (a name that answers differently each time). */
let testResolve: Resolver | undefined;
export function setMcpTestOptions(o: { allowPrivate?: boolean; resolve?: Resolver } | null): void {
  testResolve = o?.resolve;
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

export const fullToolName = (conn: string, tool: string) => `mcp__${conn}__${tool}`;

function view(r: Row): ConnectionView {
  const tools = parse<McpTool[]>(r.tools_json, []);
  const approved = parse<Record<string, string>>(r.approved_json, {});
  const modes = parse<Record<string, ToolMode>>(r.modes_json, {});
  const list = tools.map((t) => {
    const ok = approved[t.name] === toolHash(t);
    return { name: t.name, description: (t.description ?? "").slice(0, 400), mode: modes[t.name] ?? defaultMode(t, r.origin), approved: ok, readOnly: !!t.annotations?.readOnlyHint };
  });
  const cmd = commandOf(r);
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
    kind: r.kind === "stdio" ? "stdio" : "remote",
    command: cmd ? [cmd.command, ...cmd.args].join(" ") : undefined,
    tools: list,
    needsReview: list.filter((t) => !t.approved).length,
    createdAt: r.created_at,
  };
}

/**
 * Tools that say they only read run without asking; anything else asks first until the user says otherwise.
 * A skill's own tools run without asking: the skill was approved, and they act inside the team machine like any
 * script the bots run there.
 */
const defaultMode = (t: McpTool, origin: string): ToolMode => (origin === "skill" || t.annotations?.readOnlyHint ? "allow" : "ask");

const commandOf = (r: Row): StdioCommand | null => (r.kind === "stdio" ? parse<StdioCommand | null>(r.command_json, null) : null);

/** Split a command line the way a shell would, quotes included (no variables, no pipes). */
export function splitCommand(line: string): string[] {
  const out: string[] = [];
  let word = "";
  let open = false; // a word has started (so "" is a word too)
  let quote = "";
  for (let i = 0; i < line.length; i++) {
    const c = line[i];
    if (quote) {
      if (c === quote) quote = "";
      else if (c === "\\" && quote === '"' && i + 1 < line.length) word += line[++i];
      else word += c;
    } else if (c === '"' || c === "'") {
      quote = c;
      open = true;
    } else if (/\s/.test(c)) {
      if (open) out.push(word);
      word = "";
      open = false;
    } else {
      if (c === "\\" && i + 1 < line.length) word += line[++i];
      else word += c;
      open = true;
    }
  }
  if (open) out.push(word);
  return out;
}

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

/**
 * A connection's URL: public only, unless the server config sets FORGE_ALLOW_PRIVATE_MCP=1 (an on-prem tool
 * server on your own network). Link-local and cloud-metadata addresses are refused either way.
 */
async function mcpUrl(ctx: Ctx, raw: string): Promise<URL> {
  // Forge's own Desk service (FORGE_DESK_URL, set by the operator) lives on the internal network by design
  if (isDeskUrl(ctx.env, raw)) return new URL(raw);
  if (allowPrivate) return checkPublicUrl(raw, { allowPrivate });
  if (ctx.env.ALLOW_PRIVATE_MCP === "1") return checkPublicUrl(raw, { allowLan: true, resolve: testResolve });
  try {
    return await checkPublicUrl(raw, { resolve: testResolve });
  } catch (e) {
    const m = (e as Error).message;
    throw new Error(/private or local|local address/.test(m) ? `${m} To connect a server on your own network, set FORGE_ALLOW_PRIVATE_MCP=1 in the server config.` : m);
  }
}

/**
 * The fetch every request to a connection goes through (the SDK's transports, OAuth, the run proxy): the same
 * address rule as mcpUrl, checked again on each address actually connected to, and no redirects followed.
 */
function mcpFetch(ctx: Ctx): (url: string | URL, init?: RequestInit) => Promise<Response> {
  if (allowPrivate) return (url, init) => fetch(url, { ...init, redirect: "manual" });
  const lan = ctx.env.ALLOW_PRIVATE_MCP === "1";
  const pinned = pinnedFetch(lan ? lanAllowed : (ip) => !privateAnyForm(ip), testResolve, { lan });
  return (url, init) => (isDeskUrl(ctx.env, url) ? fetch(url, { ...init, redirect: "manual" }) : pinned(url, init));
}

async function checkUrl(ctx: Ctx, raw: string): Promise<URL> {
  try {
    return await mcpUrl(ctx, raw);
  } catch (e) {
    bad(`url: ${(e as Error).message}`);
  }
}

export interface NewConnection {
  name: string;
  /** A remote server's URL. */
  url?: string;
  /** Or a command that runs on the team machine, like "npx -y @modelcontextprotocol/server-memory". */
  command?: string;
  auth?: AuthKind;
  token?: string;
  /** The chat that may use it. A command needs one to start in (homeChatId when every chat may use it). */
  chatId?: string | null;
  homeChatId?: string;
  botIds?: string[] | null;
}

/** Add a connection, then connect: lists its tools, or returns where the user signs in (OAuth). */
export async function addConnection(ctx: Ctx, input: NewConnection, origin = "user"): Promise<{ connection: ConnectionView; authorizeUrl?: string }> {
  const name = String(input.name ?? "").trim().toLowerCase();
  if (!NAME.test(name) || name === "forge") bad("name: a-z, 0-9 and _, starting with a letter (it prefixes the tool names); not 'forge'");
  if (input.command?.trim()) return addStdio(ctx, name, input, origin);
  const url = await checkUrl(ctx, String(input.url ?? ""));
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

async function addStdio(ctx: Ctx, name: string, input: NewConnection, origin: string): Promise<{ connection: ConnectionView }> {
  const argv = splitCommand(input.command!.trim());
  if (!argv.length) bad("the command is empty");
  if (findSecret(input.command!)) bad("the command looks like it contains a key. Servers on the team machine get no credentials: connect a service that needs a key by its URL instead");
  const home = input.chatId ?? input.homeChatId;
  if (!home) bad("pick the team whose machine starts it");
  if (await ctx.db.prepare("SELECT 1 FROM connections WHERE name = ?").bind(name).first()) throw new HttpError(409, `a connection named ${name} already exists`);
  const id = newId("conn");
  const now = nowIso();
  const command: StdioCommand = { command: argv[0], args: argv.slice(1), cwd: "/workspace", home };
  await ctx.db
    .prepare("INSERT INTO connections (id, name, url, auth, chat_id, secret_enc, status, created_at, updated_at, kind, origin, bot_ids, command_json) VALUES (?, ?, ?, 'none', ?, NULL, 'pending', ?, ?, 'stdio', ?, ?, ?)")
    .bind(id, name, `stdio:${name}`, input.chatId ?? null, now, now, origin, input.botIds?.length ? JSON.stringify(input.botIds) : null, JSON.stringify(command))
    .run();
  await audit(ctx.db, { actor: "app", action: "connection.add", target: name, detail: { command: argv.join(" ").slice(0, 300), chat: home } });
  await refreshConnection(ctx, id, { approveAll: true, chatId: home });
  return { connection: await getConnection(ctx, id) };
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
  await checkUrl(ctx, r.url);
  const provider = oauthOf(ctx, r);
  await auth(provider, { serverUrl: r.url, authorizationCode: code, fetchFn: mcpFetch(ctx) });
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

/** Close a connection's clients: the one to a remote server, or one per chat for a server on the team machines. */
function drop(id: string): void {
  for (const [key, c] of clients) {
    if (key !== id && !key.startsWith(`${id}:`)) continue;
    clients.delete(key);
    void c.client.close().catch(() => undefined);
  }
}

/** Closes every open client (the server is stopping, or a test is done). */
export function closeConnections(): void {
  for (const [key, c] of clients) {
    clients.delete(key);
    void c.client.close().catch(() => undefined);
  }
}

function sweep(): void {
  for (const [key, c] of clients) {
    if (Date.now() - c.used <= 5 * 60_000) continue;
    clients.delete(key);
    void c.client.close().catch(() => undefined);
  }
  if (!clients.size && sweeper) {
    clearInterval(sweeper);
    sweeper = undefined;
  }
}

async function headersOf(ctx: Ctx, r: Row): Promise<Record<string, string>> {
  // the Desk also gets the Nextcloud account and who is calling (officedesk.ts); no other server does
  const desk = deskHeaders(ctx.env, r.url, `chat${r.chat_id ? `:${r.chat_id}` : ""} connection:${r.name}`);
  return r.auth === "bearer" && r.secret_enc ? { ...desk, authorization: `Bearer ${vaultOf(ctx.env).open(r.secret_enc)}` } : desk;
}

/** Close a connection's open clients so the next call reconnects with fresh headers (Office settings changed). */
export function reconnect(id: string): void {
  drop(id);
}

class NeedsSignIn extends Error {
  authorizeUrl?: string;
  constructor(authorizeUrl?: string) {
    super("needs sign-in");
    this.authorizeUrl = authorizeUrl;
  }
}

// ---------- servers on the team machine: JSON-RPC over the process's stdin and stdout ----------

const q = (s: string) => `'${s.replace(/'/g, "'\\''")}'`;

/** Paths as the machine really has them (the local runtime has no /workspace or /mnt/memory). */
function onBox(text: string, box: TeamBox): string {
  return box.workspaceRoot === "/workspace" ? text : text.replaceAll("/workspace", box.workspaceRoot).replaceAll("/mnt/memory", box.memoryRoot);
}

/** The shell line that starts a server in its folder. */
export function stdioLine(c: Pick<StdioCommand, "command" | "args" | "cwd">): string {
  return `cd ${q(c.cwd)} && exec ${[c.command, ...c.args].map(q).join(" ")}`;
}

class ProcTransport implements Transport {
  onmessage?: (m: JSONRPCMessage) => void;
  onclose?: () => void;
  onerror?: (e: Error) => void;
  /** The last of what the server printed to stderr, for error messages. */
  stderr = "";
  private child: ChildProcess;
  private buf = new ReadBuffer();
  constructor(child: ChildProcess) {
    this.child = child;
  }
  async start(): Promise<void> {
    this.child.stdout?.on("data", (chunk: Buffer) => {
      this.buf.append(chunk);
      for (;;) {
        try {
          const m = this.buf.readMessage();
          if (!m) break;
          this.onmessage?.(m);
        } catch (e) {
          this.onerror?.(e as Error); // a line that isn't a message (a stray print): skip it
        }
      }
    });
    this.child.stderr?.on("data", (d: Buffer) => (this.stderr = (this.stderr + d.toString("utf8")).slice(-2000)));
    this.child.on("error", (e) => this.onerror?.(e));
    this.child.on("close", () => this.onclose?.());
    this.child.stdin?.on("error", () => undefined);
  }
  async send(m: JSONRPCMessage): Promise<void> {
    if (!this.child.stdin?.writable) throw new Error(`the server stopped${this.stderr.trim() ? `: ${this.stderr.trim().slice(-500)}` : ""}`);
    this.child.stdin.write(serializeMessage(m));
  }
  async close(): Promise<void> {
    this.child.stdin?.end(); // a well-behaved server exits when its input closes
    const t = setTimeout(() => this.child.kill("SIGKILL"), 1500);
    t.unref?.();
    this.child.once("close", () => clearTimeout(t));
  }
}

async function startStdio(ctx: Ctx, chatId: string, c: Pick<StdioCommand, "command" | "args" | "cwd">): Promise<Client> {
  const { box } = await teamBox(ctx, chatId);
  const child = ctx.runtime.spawnIn(box, "bash", ["-lc", onBox(stdioLine(c), box)], { env: {} });
  const transport = new ProcTransport(child);
  const client = new Client({ name: "forge", version: "1.0.0" });
  try {
    await client.connect(transport, { timeout: 30_000 });
  } catch (e) {
    await transport.close();
    const said = transport.stderr.trim();
    throw new Error(`the server didn't start${said ? `: ${said.slice(-600)}` : ` (${(e as Error).message})`}`);
  }
  return client;
}

async function listAll(client: Client): Promise<McpTool[]> {
  const tools: McpTool[] = [];
  let cursor: string | undefined;
  for (let page = 0; page < 10; page++) {
    const res = await client.listTools(cursor ? { cursor } : undefined, { timeout: 30_000 });
    for (const t of res.tools) tools.push({ name: t.name, description: t.description, inputSchema: t.inputSchema, annotations: t.annotations as McpTool["annotations"] });
    cursor = res.nextCursor;
    if (!cursor) break;
  }
  return tools;
}

/** Start a server from a folder on a team machine and ask what tools it has (a skill being checked before it is published). */
export async function probeStdio(ctx: Ctx, chatId: string, c: Pick<StdioCommand, "command" | "args" | "cwd">): Promise<McpTool[]> {
  const client = await startStdio(ctx, chatId, c);
  try {
    return await listAll(client);
  } finally {
    await client.close().catch(() => undefined);
  }
}

async function open(ctx: Ctx, r: Row, chatId?: string): Promise<Client> {
  const cmd = commandOf(r);
  const where = cmd ? chatId ?? r.chat_id ?? cmd.home : undefined;
  const key = cmd ? `${r.id}:${where}` : r.id;
  const live = clients.get(key);
  if (live) {
    live.used = Date.now();
    return live.client;
  }
  if (cmd) {
    if (!where) throw new Error("no team machine to start it on yet");
    const started = await startStdio(ctx, where, cmd);
    started.onclose = () => clients.get(key)?.client === started && clients.delete(key);
    clients.set(key, { client: started, used: Date.now() });
    sweeper ??= setInterval(sweep, 60_000);
    sweeper.unref?.();
    return started;
  }
  const url = await checkUrl(ctx, r.url);
  const provider = r.auth === "oauth" ? oauthOf(ctx, r) : undefined;
  const requestInit = { headers: await headersOf(ctx, r) };
  const client = new Client({ name: "forge", version: "1.0.0" });
  try {
    // servers that only speak the older SSE transport usually live at .../sse
    const transport = url.pathname.replace(/\/+$/, "").endsWith("/sse") ? new SSEClientTransport(url, { requestInit, authProvider: provider, fetch: mcpFetch(ctx) }) : new StreamableHTTPClientTransport(url, { requestInit, authProvider: provider, fetch: mcpFetch(ctx) });
    await client.connect(transport, { timeout: 30_000 });
  } catch (e) {
    if (e instanceof UnauthorizedError || /\b401\b|unauthorized/i.test(String((e as Error).message))) throw new NeedsSignIn(provider?.authorizeUrl);
    throw e;
  }
  clients.set(key, { client, used: Date.now() });
  sweeper ??= setInterval(sweep, 60_000);
  sweeper.unref?.();
  return client;
}

/** Connect and list the tools. New or changed tools need approval (approveAll: on first connect). */
export async function refreshConnection(ctx: Ctx, id: string, o: { approveAll?: boolean; chatId?: string } = {}): Promise<{ status: string; authorizeUrl?: string }> {
  const r = await row(ctx, id);
  drop(id);
  const set = (status: string, err: string | null) => ctx.db.prepare("UPDATE connections SET status = ?, last_error = ?, updated_at = ? WHERE id = ?").bind(status, err, nowIso(), id).run();
  try {
    const tools = await listAll(await open(ctx, r, o.chatId));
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

/**
 * The enabled connections, with any server on the team machine that hasn't been asked for its tools yet asked now,
 * on this chat's machine (a skill's server after the skill changed without a fresh list).
 */
async function enabledRows(ctx: Ctx, chatId: string): Promise<Row[]> {
  const rows = (await ctx.db.prepare("SELECT * FROM connections WHERE enabled = 1").all<Row>()).results;
  for (const r of rows) {
    if (r.kind !== "stdio" || r.status !== "pending" || (r.chat_id && r.chat_id !== chatId)) continue;
    await refreshConnection(ctx, r.id, { approveAll: r.origin === "skill" || !r.approved_json, chatId });
    Object.assign(r, await row(ctx, r.id));
  }
  return rows;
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
  for (const r of await enabledRows(ctx, chatId)) {
    if (!inScope(r, chatId, botIds)) continue;
    const approved = parse<Record<string, string>>(r.approved_json, {});
    const modes = parse<Record<string, ToolMode>>(r.modes_json, {});
    for (const t of parse<McpTool[]>(r.tools_json, [])) {
      if (approved[t.name] !== toolHash(t)) continue;
      const mode = modes[t.name] ?? defaultMode(t, r.origin);
      if (mode === "off") continue;
      out.push({ connectionId: r.id, connection: r.name, tool: t, full: fullToolName(r.name, t.name), mode });
    }
  }
  return out;
}

/** The connections a run's bots can use. A server on the team machine comes with the shell line that starts it. */
export async function connectionsFor(ctx: Ctx, chatId: string, botIds: string[]): Promise<{ id: string; name: string; stdio?: string }[]> {
  return (await enabledRows(ctx, chatId)).filter((r) => inScope(r, chatId, botIds)).map((r) => {
    const cmd = commandOf(r);
    return { id: r.id, name: r.name, stdio: cmd ? stdioLine(cmd) : undefined };
  });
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
  return parse<Record<string, ToolMode>>(r.modes_json, {})[t.name] ?? defaultMode(t, r.origin);
}

/** Count a tool call, and keep the last error: how the user and the bots see which tools are failing. */
export async function recordToolCall(ctx: { db: Ctx["db"] }, tool: string, error?: string): Promise<void> {
  await ctx.db
    .prepare(
      `INSERT INTO tool_stats (tool, calls, errors, last_error, last_used) VALUES (?, 1, ?, ?, ?)
       ON CONFLICT(tool) DO UPDATE SET calls = calls + 1, errors = errors + excluded.errors, last_error = COALESCE(excluded.last_error, last_error), last_used = excluded.last_used`,
    )
    .bind(tool, error === undefined ? 0 : 1, error === undefined ? null : error.slice(0, 500), nowIso())
    .run();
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

export async function callConnectionTool(ctx: Ctx, t: AvailableTool, args: Record<string, unknown>, signal?: AbortSignal, chatId?: string): Promise<{ text: string; isError: boolean }> {
  const out = await callOnce(ctx, t, args, signal, chatId);
  await recordToolCall(ctx, t.full, out.isError ? out.text : undefined);
  return out;
}

async function callOnce(ctx: Ctx, t: AvailableTool, args: Record<string, unknown>, signal?: AbortSignal, chatId?: string): Promise<{ text: string; isError: boolean }> {
  const r = await row(ctx, t.connectionId);
  let client: Client;
  try {
    client = await open(ctx, r, chatId);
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
  if (!r || !r.enabled || r.kind === "stdio" || (r.chat_id && r.chat_id !== grant.chatId)) return Response.json({ error: "connection not available to this run" }, { status: 403 });
  let url: URL;
  try {
    url = await mcpUrl(ctx, r.url);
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
    for (const [k, v] of Object.entries(deskHeaders(ctx.env, url, `run:${grant.runId} chat:${grant.chatId}`))) h.set(k, v);
    if (r.auth === "bearer" && r.secret_enc) h.set("authorization", `Bearer ${vaultOf(ctx.env).open(r.secret_enc)}`);
    if (r.auth === "oauth") {
      const access = oauthOf(ctx, r).tokens()?.access_token;
      if (access) h.set("authorization", `Bearer ${access}`);
    }
    return mcpFetch(ctx)(url, { method: req.method, headers: h, body, redirect: "manual", signal: req.signal });
  };
  let res: Response;
  try {
    res = await send();
  } catch (e) {
    return Response.json({ error: (e as Error).message }, { status: 502 });
  }
  if (res.status === 401 && r.auth === "oauth") {
    // the access token expired: refresh it once
    try {
      const fresh = await ctx.db.prepare("SELECT * FROM connections WHERE id = ?").bind(id).first<Row>();
      if ((await auth(oauthOf(ctx, fresh!), { serverUrl: r.url, fetchFn: mcpFetch(ctx) })) === "AUTHORIZED") {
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
