import { createHash, createHmac, timingSafeEqual } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { audit } from "./audit.ts";
import type { Ctx } from "./context.ts";
import { addFeed, newId } from "./db.ts";
import type { Env } from "./env.ts";
import { HttpError, bad, json, nowIso } from "./http.ts";
import { deskKey } from "./integrity.ts";
import { deskHeaders, officeDir } from "./officedesk.ts";
import { createTask } from "./taskboard.ts";
import { vaultOf } from "./vault.ts";

/**
 * Live co-editing through ONLYOFFICE Docs (docs/office/COEDIT.md). Collabora would sit behind the same
 * EditorAdapter; only ONLYOFFICE is implemented.
 *
 * - Forge opens a session per file: one document key, so every person (and agent) who opens the file joins
 *   the same live session. The editor config is signed with the JWT secret kept sealed in Forge's vault
 *   (DATA_DIR/office/onlyoffice.json) and points ONLYOFFICE at Forge for the file and the save callback, both
 *   with a per-session HMAC in the URL.
 * - Saves come back as callbacks (status 2 when everyone has left, 6 on force-save). Forge checks the JWT and
 *   the document key, downloads the result from ONLYOFFICE only (its configured origins), and writes it into
 *   Nextcloud through the Desk as a new version guarded by If-Match on the ETag the session started from. If the
 *   file changed outside the session meanwhile, nothing is overwritten: the editor's result is saved as a
 *   conflict copy next to it and the session says so.
 * - Agents never write over a live session. The approach chosen is the queue: while a file is open, the Desk's
 *   Office tools refuse to change it (file_locked) and a bot's change goes to office_queue_edit. When the last
 *   editor leaves and the save lands, the queue is applied in order; each edit is checked against the ETag it
 *   was based on and, for workbook cells, against the values the bot saw. An edit whose cells a person changed
 *   becomes a conflict with a review task, never a silent overwrite.
 * - When an agent itself opens the editor (POST /coedit/open with botId), its config turns on track changes
 *   and names the agent ("Ada (AI)") as the author, so its edits arrive as suggestions people accept or reject.
 */

export interface EditorAdapter {
  name: "onlyoffice" | "collabora";
  documentType(path: string): string | null;
}

export const ONLYOFFICE: EditorAdapter = {
  name: "onlyoffice",
  documentType(path) {
    const ext = extOf(path);
    if (["docx", "doc", "odt", "rtf", "txt"].includes(ext)) return "word";
    if (["xlsx", "xls", "ods", "csv"].includes(ext)) return "cell";
    if (["pptx", "ppt", "odp"].includes(ext)) return "slide";
    if (ext === "pdf") return "pdf";
    return null;
  },
};

const extOf = (p: string) => (p.split(".").pop() ?? "").toLowerCase();
export const COEDIT_LIMITS = { saveBytes: 100 * 1024 * 1024, queuePerFile: 200 };

// ---------- settings: URLs (env defaults) and the JWT secret (vault) ----------

interface Stored {
  url?: string;
  internalUrl?: string;
  callbackUrl?: string;
  secret_enc?: string;
  updatedAt: string;
}
const settingsFile = (env: Env) => join(officeDir(env), "onlyoffice.json");

function readStored(env: Env): Stored | null {
  try {
    return JSON.parse(readFileSync(settingsFile(env), "utf8")) as Stored;
  } catch {
    return null;
  }
}

export interface EditorSettings {
  url: string | null;
  internalUrl: string | null;
  callbackUrl: string | null;
  secret: string | null;
}

export function editorSettings(env: Env): EditorSettings {
  const s = readStored(env);
  let secret: string | null = null;
  try {
    secret = s?.secret_enc ? vaultOf(env).open(s.secret_enc) : null;
  } catch {
    secret = null;
  }
  const url = (s?.url || env.ONLYOFFICE_URL || "").replace(/\/+$/, "") || null;
  return {
    url,
    internalUrl: (s?.internalUrl || env.ONLYOFFICE_INTERNAL_URL || url || "").replace(/\/+$/, "") || null,
    callbackUrl: (s?.callbackUrl || env.COEDIT_CALLBACK_URL || "").replace(/\/+$/, "") || null,
    secret,
  };
}

export function editorView(env: Env) {
  const s = editorSettings(env);
  return { adapter: "onlyoffice", url: s.url, internalUrl: s.internalUrl, callbackUrl: s.callbackUrl, hasSecret: !!s.secret, ready: !!(s.url && s.callbackUrl && s.secret) };
}

const httpUrl = (v: unknown, what: string): string | undefined => {
  const t = String(v ?? "").trim();
  if (!t) return undefined;
  try {
    const u = new URL(t);
    if (u.protocol !== "http:" && u.protocol !== "https:") throw new Error();
    if (u.username || u.password) bad(`${what}: no credentials in the URL`);
    return u.href.replace(/\/+$/, "");
  } catch (e) {
    if (e instanceof HttpError) throw e;
    return bad(`${what} must be an http(s) URL`);
  }
};

export function setEditorSettings(env: Env, b: { url?: string; internalUrl?: string; callbackUrl?: string; jwtSecret?: string }) {
  const before = readStored(env);
  const secret = String(b.jwtSecret ?? "").trim();
  if (secret && (secret.length < 32 || /\s/.test(secret))) bad("the JWT secret is at least 32 characters, no spaces (the same as ONLYOFFICE's JWT_SECRET)");
  const next: Stored = {
    url: httpUrl(b.url, "url") ?? before?.url,
    internalUrl: httpUrl(b.internalUrl, "internalUrl") ?? before?.internalUrl,
    callbackUrl: httpUrl(b.callbackUrl, "callbackUrl") ?? before?.callbackUrl,
    secret_enc: secret ? vaultOf(env).seal(secret) : before?.secret_enc,
    updatedAt: nowIso(),
  };
  mkdirSync(officeDir(env), { recursive: true, mode: 0o711 });
  const tmp = settingsFile(env) + ".tmp";
  writeFileSync(tmp, JSON.stringify(next), { mode: 0o600 });
  renameSync(tmp, settingsFile(env));
  return editorView(env);
}

// ---------- JWT (HS256), as ONLYOFFICE Docs uses it ----------

const b64u = (b: Buffer | string) => Buffer.from(b).toString("base64url");

export function signJwt(payload: object, secret: string): string {
  const head = b64u(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const body = b64u(JSON.stringify(payload));
  return `${head}.${body}.${b64u(createHmac("sha256", secret).update(`${head}.${body}`).digest())}`;
}

export function verifyJwt(token: string, secret: string): Record<string, any> {
  const [head, body, sig] = String(token ?? "").split(".");
  if (!head || !body || !sig) throw new HttpError(403, "bad token");
  let alg: unknown;
  try {
    alg = JSON.parse(Buffer.from(head, "base64url").toString()).alg;
  } catch {
    throw new HttpError(403, "bad token");
  }
  if (alg !== "HS256") throw new HttpError(403, "bad token");
  const want = createHmac("sha256", secret).update(`${head}.${body}`).digest();
  const got = Buffer.from(sig, "base64url");
  if (got.length !== want.length || !timingSafeEqual(got, want)) throw new HttpError(403, "bad token");
  const p = JSON.parse(Buffer.from(body, "base64url").toString()) as Record<string, any>;
  if (typeof p.exp === "number" && p.exp * 1000 < Date.now()) throw new HttpError(403, "token expired");
  return p;
}

const urlSig = (secret: string, sid: string) => createHmac("sha256", secret).update(`coedit:${sid}`).digest("base64url").slice(0, 32);

function checkSig(secret: string, sid: string, t: string | null): boolean {
  const want = Buffer.from(urlSig(secret, sid));
  const got = Buffer.from(String(t ?? ""));
  return got.length === want.length && timingSafeEqual(got, want);
}

// ---------- the Desk (raw files, sessions, queued edits) ----------

async function desk(ctx: Ctx, method: string, path: string, o: { query?: Record<string, string>; body?: unknown; bytes?: Uint8Array; ifMatch?: string; actor?: string } = {}): Promise<Response> {
  if (!ctx.env.DESK_URL) throw new HttpError(409, "Office is not set up on this server: set FORGE_DESK_URL");
  const url = new URL(path, ctx.env.DESK_URL);
  for (const [k, v] of Object.entries(o.query ?? {})) url.searchParams.set(k, v);
  const headers: Record<string, string> = { authorization: `Bearer ${await deskKey(ctx)}`, ...deskHeaders(ctx.env, url, o.actor ?? "forge:coedit") };
  if (o.body !== undefined) headers["content-type"] = "application/json";
  if (o.bytes) headers["content-type"] = "application/octet-stream";
  if (o.ifMatch) headers["if-match"] = o.ifMatch;
  const r = await fetch(url, { method, headers, body: o.bytes ? Buffer.from(o.bytes) : o.body === undefined ? undefined : JSON.stringify(o.body), redirect: "manual", signal: AbortSignal.timeout(180_000) }).catch(() => null);
  if (!r) throw new HttpError(502, "the Desk didn't answer; is the desk-api service running?");
  return r;
}

async function deskJson(ctx: Ctx, method: string, path: string, o: Parameters<typeof desk>[3] = {}): Promise<any> {
  const r = await desk(ctx, method, path, o);
  const j = (await r.json().catch(() => ({}))) as Record<string, unknown>;
  if (!r.ok) throw new HttpError(r.status === 401 ? 502 : r.status, String(j.error ?? `the Desk answered ${r.status}`));
  return j;
}

const unq = (e: string) => String(e ?? "").replace(/^W\//, "").replace(/"/g, "");

async function statOf(ctx: Ctx, path: string): Promise<{ etag: string; path: string }> {
  const s = await deskJson(ctx, "GET", "/api/v1/files/stat", { query: { path } });
  return { etag: unq(s.etag), path: s.path };
}

// ---------- sessions ----------

interface SessionRow {
  id: string;
  path: string;
  doc_key: string;
  base_etag: string;
  status: "open" | "closed" | "conflict";
  users: string;
  names: string;
  opened_at: string;
  updated_at: string;
  closed_at: string | null;
  note: string | null;
  versions: number;
}

export interface SessionView {
  id: string;
  path: string;
  status: string;
  editors: { id: string; name: string }[];
  openedAt: string;
  updatedAt: string;
  closedAt: string | null;
  note: string | null;
  versions: number;
  queued: number;
}

async function sessionView(ctx: Ctx, r: SessionRow): Promise<SessionView> {
  const names = JSON.parse(r.names) as Record<string, string>;
  const users = JSON.parse(r.users) as string[];
  const q = await ctx.db.prepare("SELECT COUNT(*) AS n FROM coedit_queue WHERE path = ? AND status = 'queued'").bind(r.path).first<{ n: number }>();
  return { id: r.id, path: r.path, status: r.status, editors: users.map((id) => ({ id, name: names[id] ?? id })), openedAt: r.opened_at, updatedAt: r.updated_at, closedAt: r.closed_at, note: r.note, versions: r.versions, queued: q?.n ?? 0 };
}

const openSession = (ctx: Ctx, path: string) => ctx.db.prepare("SELECT * FROM coedit_sessions WHERE path = ? AND status = 'open' ORDER BY opened_at DESC LIMIT 1").bind(path).first<SessionRow>();

export async function listSessions(ctx: Ctx, path?: string): Promise<SessionView[]> {
  const rows = path
    ? (await ctx.db.prepare("SELECT * FROM coedit_sessions WHERE path = ? ORDER BY opened_at DESC LIMIT 20").bind(path).all<SessionRow>()).results
    : (await ctx.db.prepare("SELECT * FROM coedit_sessions WHERE status = 'open' OR updated_at > ? ORDER BY opened_at DESC LIMIT 100").bind(new Date(Date.now() - 7 * 86_400_000).toISOString()).all<SessionRow>()).results;
  return Promise.all(rows.map((r) => sessionView(ctx, r)));
}

function checkPath(path: string): string {
  const p = String(path ?? "").trim();
  if (!p.startsWith("/") || p.includes("\\") || p.split("/").some((s) => s === ".." || s === ".") || p.length > 1000) bad("path is a file path from the shared folder, like /Finance/budget.xlsx");
  return p.replace(/\/+/g, "/");
}

async function deskSession(ctx: Ctx, path: string, open: boolean, by: string): Promise<void> {
  await deskJson(ctx, "PUT", "/api/v1/coedit/sessions", { body: { path, open, by: by.slice(0, 200) } });
}

export interface OpenInput {
  path: string;
  person?: { id: string; name: string };
  botId?: string;
  botName?: string;
  mode?: "edit" | "view";
}

/** The ONLYOFFICE config for one person or agent, joining the file's open session or starting one. */
export async function openEditor(ctx: Ctx, input: OpenInput) {
  const s = editorSettings(ctx.env);
  if (!s.url || !s.callbackUrl || !s.secret) throw new HttpError(409, "Live editing isn't set up: add ONLYOFFICE's URL, Forge's callback URL and the JWT secret in Settings -> Office");
  const path = checkPath(input.path);
  const documentType = ONLYOFFICE.documentType(path);
  if (!documentType) bad("ONLYOFFICE opens documents, workbooks, presentations and PDFs");
  const st = await statOf(ctx, path);
  let row = await openSession(ctx, path);
  // a session nobody is in, whose file changed outside it, is stale: start a new one on the current version
  if (row && row.base_etag !== st.etag && (JSON.parse(row.users) as string[]).length === 0) {
    await ctx.db.prepare("UPDATE coedit_sessions SET status = 'closed', closed_at = ?, updated_at = ?, note = 'replaced: the file changed outside the editor' WHERE id = ?").bind(nowIso(), nowIso(), row.id).run();
    row = null;
  }
  const agent = !!input.botId;
  const user = agent ? { id: `agent:${input.botId}`, name: `${(input.botName || input.botId)!.slice(0, 60)} (AI)` } : { id: (input.person?.id ?? "owner").slice(0, 80), name: (input.person?.name ?? "Owner").slice(0, 80) };
  const now = nowIso();
  if (!row) {
    const id = newId("ced");
    const key = createHash("sha256").update(`${path}\n${st.etag}\n${id}`).digest("hex").slice(0, 40);
    await ctx.db
      .prepare("INSERT INTO coedit_sessions (id, path, doc_key, base_etag, status, users, names, opened_at, updated_at, versions) VALUES (?, ?, ?, ?, 'open', '[]', ?, ?, ?, 0)")
      .bind(id, path, key, st.etag, JSON.stringify({ [user.id]: user.name }), now, now)
      .run();
    row = (await ctx.db.prepare("SELECT * FROM coedit_sessions WHERE id = ?").bind(id).first<SessionRow>())!;
    await audit(ctx.db, { actor: agent ? `bot:${input.botId}` : "app", action: "coedit.open", target: path, detail: { session: id } });
  } else {
    const names = { ...(JSON.parse(row.names) as Record<string, string>), [user.id]: user.name };
    await ctx.db.prepare("UPDATE coedit_sessions SET names = ?, updated_at = ? WHERE id = ?").bind(JSON.stringify(names), now, row.id).run();
  }
  await deskSession(ctx, path, true, user.name);
  const sig = urlSig(s.secret, row.id);
  const title = path.split("/").pop() ?? path;
  const mode = input.mode === "view" ? "view" : "edit";
  const config: Record<string, any> = {
    documentType,
    document: {
      fileType: extOf(path),
      key: row.doc_key,
      title,
      url: `${s.callbackUrl}/coedit/file/${row.id}?t=${sig}`,
      permissions: { edit: mode === "edit", review: true, comment: true, download: true, print: true },
    },
    editorConfig: {
      mode,
      callbackUrl: `${s.callbackUrl}/coedit/callback/${row.id}?t=${sig}`,
      user,
      lang: "en",
      coEditing: { mode: "fast", change: true },
      customization: { autosave: true, forcesave: true, review: { trackChanges: agent, reviewDisplay: "markup" } },
    },
  };
  config.token = signJwt(config, s.secret);
  return { adapter: ONLYOFFICE.name, documentServerUrl: s.url, apiJs: `${s.url}/web-apps/apps/api/documents/api.js`, sessionId: row.id, config };
}

/** ONLYOFFICE fetching the file: the session's HMAC in the URL, and its JWT when it sends one. */
export async function serveFile(ctx: Ctx, sid: string, t: string | null, req: Request): Promise<Response> {
  const s = editorSettings(ctx.env);
  if (!s.secret || !checkSig(s.secret, sid, t)) return new Response("forbidden", { status: 403 });
  const auth = req.headers.get("authorization");
  if (auth?.startsWith("Bearer ")) {
    try {
      verifyJwt(auth.slice(7), s.secret);
    } catch {
      return new Response("forbidden", { status: 403 });
    }
  }
  const row = await ctx.db.prepare("SELECT * FROM coedit_sessions WHERE id = ?").bind(sid).first<SessionRow>();
  if (!row || row.status !== "open") return new Response("not found", { status: 404 });
  const r = await desk(ctx, "GET", "/api/v1/files/raw", { query: { path: row.path } });
  if (!r.ok) return new Response("unavailable", { status: 502 });
  return new Response(r.body, { status: 200, headers: { "content-type": "application/octet-stream", "cache-control": "no-store" } });
}

const conflictName = (path: string) => {
  const i = path.lastIndexOf(".");
  const stamp = nowIso().slice(0, 16).replace("T", " ").replace(":", "");
  return i > path.lastIndexOf("/") ? `${path.slice(0, i)} (edited ${stamp}).${path.slice(i + 1)}` : `${path} (edited ${stamp})`;
};

async function download(s: EditorSettings, url: string): Promise<Uint8Array> {
  const allowed = new Set([s.internalUrl, s.url].filter(Boolean).map((u) => new URL(u!).origin));
  // ONLYOFFICE names the file by its public address; Forge fetches it on the internal one when it has one
  if (s.url && s.internalUrl && s.internalUrl !== s.url && url.startsWith(s.url + "/")) url = s.internalUrl + url.slice(s.url.length);
  let u: URL;
  try {
    u = new URL(url);
  } catch {
    throw new HttpError(400, "bad file url");
  }
  if (!allowed.has(u.origin)) throw new HttpError(400, "the saved file must come from ONLYOFFICE Docs");
  const r = await fetch(u, { redirect: "error", signal: AbortSignal.timeout(120_000) });
  if (!r.ok) throw new HttpError(502, `ONLYOFFICE answered ${r.status} for the saved file`);
  const len = Number(r.headers.get("content-length") ?? 0);
  if (len > COEDIT_LIMITS.saveBytes) throw new HttpError(413, "the saved file is too large");
  const buf = new Uint8Array(await r.arrayBuffer());
  if (buf.byteLength > COEDIT_LIMITS.saveBytes) throw new HttpError(413, "the saved file is too large");
  return buf;
}

/**
 * ONLYOFFICE's callback. Answers {"error": 0} when handled (ONLYOFFICE retries otherwise). Status 1: who is
 * in the document; 2: everyone left, save; 4: everyone left, no changes; 6: force-save, still open; 3 and 7:
 * ONLYOFFICE failed to save.
 */
export async function editorCallback(ctx: Ctx, sid: string, t: string | null, req: Request): Promise<Response> {
  const s = editorSettings(ctx.env);
  if (!s.secret || !checkSig(s.secret, sid, t)) return json({ error: 1 }, 403);
  let body: Record<string, any>;
  try {
    body = (await req.json()) as Record<string, any>;
  } catch {
    return json({ error: 1 }, 400);
  }
  let p: Record<string, any>;
  try {
    const auth = req.headers.get("authorization");
    if (body.token) p = verifyJwt(String(body.token), s.secret);
    else if (auth?.startsWith("Bearer ")) p = (verifyJwt(auth.slice(7), s.secret).payload ?? {}) as Record<string, any>;
    else return json({ error: 1 }, 403);
  } catch {
    return json({ error: 1 }, 403);
  }
  const row = await ctx.db.prepare("SELECT * FROM coedit_sessions WHERE id = ?").bind(sid).first<SessionRow>();
  if (!row || p.key !== row.doc_key) return json({ error: 1 }, 404);
  const status = Number(p.status);
  const users = Array.isArray(p.users) ? p.users.map(String).slice(0, 100) : [];
  const now = nowIso();
  const names = JSON.parse(row.names) as Record<string, string>;
  const who = (ids: string[]) => ids.map((i) => names[i] ?? i).join(", ") || "editor";
  try {
    if (status === 1) {
      await ctx.db.prepare("UPDATE coedit_sessions SET users = ?, updated_at = ? WHERE id = ?").bind(JSON.stringify(users), now, sid).run();
      if (row.status === "open") await deskSession(ctx, row.path, true, who(users));
      await addFeed(ctx.db, null, "coedit.presence", { path: row.path, session: sid, editors: users.map((id) => ({ id, name: names[id] ?? id })) });
      return json({ error: 0 });
    }
    if (status === 2 || status === 6) {
      const bytes = await download(s, String(p.url ?? ""));
      const actor = `editor:${who(users.length ? users : Object.keys(names))}`;
      const r = await desk(ctx, "PUT", "/api/v1/files/raw", { query: { path: row.path }, bytes, ifMatch: `"${row.base_etag}"`, actor });
      if (r.ok) {
        const out = (await r.json()) as { etag: string };
        await ctx.db.prepare("UPDATE coedit_sessions SET base_etag = ?, versions = versions + 1, updated_at = ? WHERE id = ?").bind(unq(out.etag), now, sid).run();
        await audit(ctx.db, { actor, action: "coedit.save", target: row.path, detail: { session: sid, status } });
      } else if (r.status === 412) {
        // the file changed outside this session: keep both, overwrite nothing
        const copy = conflictName(row.path);
        await deskJson(ctx, "PUT", "/api/v1/files/raw", { query: { path: copy, new: "1" }, bytes, actor });
        const note = `The file changed outside the editor while it was open; the editor's version was saved as ${copy}.`;
        await ctx.db.prepare("UPDATE coedit_sessions SET status = 'conflict', note = ?, closed_at = ?, updated_at = ? WHERE id = ?").bind(note, now, now, sid).run();
        await deskSession(ctx, row.path, false, "editor");
        await audit(ctx.db, { actor, action: "coedit.conflict", target: row.path, detail: { session: sid, copy } });
        await addFeed(ctx.db, null, "coedit.conflict", { path: row.path, copy });
        return json({ error: 0 });
      } else {
        return json({ error: 1 }, 502);
      }
      if (status === 2) await closeSession(ctx, { ...row, status: "open" }, "saved");
      return json({ error: 0 });
    }
    if (status === 4) {
      await closeSession(ctx, row, "closed without changes");
      return json({ error: 0 });
    }
    if (status === 3 || status === 7) {
      await ctx.db.prepare("UPDATE coedit_sessions SET note = ?, updated_at = ? WHERE id = ?").bind(`ONLYOFFICE could not save (status ${status}); the last saved version stands.`, now, sid).run();
      return json({ error: 0 });
    }
    return json({ error: 0 });
  } catch (e) {
    await ctx.db.prepare("UPDATE coedit_sessions SET note = ?, updated_at = ? WHERE id = ?").bind(String((e as Error).message).slice(0, 300), now, sid).run();
    return json({ error: 1 }, e instanceof HttpError ? e.status : 500);
  }
}

async function closeSession(ctx: Ctx, row: SessionRow, why: string): Promise<void> {
  const now = nowIso();
  await ctx.db.prepare("UPDATE coedit_sessions SET status = 'closed', users = '[]', closed_at = ?, updated_at = ?, note = COALESCE(note, ?) WHERE id = ? AND status = 'open'").bind(now, now, why, row.id).run();
  await deskSession(ctx, row.path, false, "editor");
  await applyQueue(ctx, row.path);
}

// ---------- the agents' edit queue ----------

export type QueuedOp = { op: "xlsx_edit"; edits: { sheet: string; cell: string; value: unknown; prior?: unknown }[] } | { op: "write_text"; content: string };

export interface QueueInput {
  path: string;
  chatId?: string;
  botId?: string;
  author: string;
  edit: QueuedOp;
  /** The ETag the bot read the file at (office_read): what conflict detection compares with. */
  baseEtag?: string;
}

function checkOp(e: QueuedOp): QueuedOp {
  if (e?.op === "write_text") {
    if (typeof e.content !== "string" || e.content.length > 2_000_000) bad("write_text needs content (at most 2 MB)");
    return { op: "write_text", content: e.content };
  }
  if (e?.op === "xlsx_edit") {
    if (!Array.isArray(e.edits) || !e.edits.length || e.edits.length > 500) bad("xlsx_edit needs 1 to 500 edits");
    for (const x of e.edits) if (!x || typeof x.sheet !== "string" || !/^[A-Za-z]{1,3}[0-9]{1,7}$/.test(String(x.cell))) bad("each edit has a sheet and a cell like B7");
    return { op: "xlsx_edit", edits: e.edits.map((x) => ({ sheet: x.sheet, cell: String(x.cell).toUpperCase(), value: x.value ?? null, ...(x.prior !== undefined ? { prior: x.prior } : {}) })) };
  }
  return bad('op is "xlsx_edit" or "write_text"');
}

/**
 * A bot's change to a file. Open in the editor: queued, applied when the session closes. Not open: applied
 * now, with the same checks.
 */
export async function queueEdit(ctx: Ctx, q: QueueInput): Promise<{ queued: boolean; id: string; status: string; note?: string; sessionId?: string }> {
  const path = checkPath(q.path);
  const edit = checkOp(q.edit);
  const open = await openSession(ctx, path);
  const n = (await ctx.db.prepare("SELECT COUNT(*) AS n FROM coedit_queue WHERE path = ? AND status = 'queued'").bind(path).first<{ n: number }>())?.n ?? 0;
  if (n >= COEDIT_LIMITS.queuePerFile) bad("too many queued edits for this file: wait for the editors to close it");
  const id = newId("ceq");
  await ctx.db
    .prepare("INSERT INTO coedit_queue (id, session_id, path, chat_id, bot_id, author, op, payload, base_etag, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?)")
    .bind(id, open?.id ?? null, path, q.chatId ?? null, q.botId ?? null, q.author.slice(0, 120), edit.op, JSON.stringify(edit), q.baseEtag ? unq(q.baseEtag) : null, nowIso())
    .run();
  await audit(ctx.db, { actor: q.author, action: "coedit.queue", target: path, detail: { id, op: edit.op, live: !!open } });
  if (open) return { queued: true, id, status: "queued", sessionId: open.id };
  const r = await applyOne(ctx, id);
  return { queued: false, id, status: r.status, note: r.note };
}

interface QueueRow {
  id: string;
  path: string;
  chat_id: string | null;
  bot_id: string | null;
  author: string;
  op: string;
  payload: string;
  base_etag: string | null;
  status: string;
}

const same = (a: unknown, b: unknown) => String(a ?? "") === String(b ?? "") || (a !== null && b !== null && a !== "" && b !== "" && Number(a) === Number(b));

async function applyOne(ctx: Ctx, id: string): Promise<{ status: string; note?: string }> {
  const q = await ctx.db.prepare("SELECT * FROM coedit_queue WHERE id = ?").bind(id).first<QueueRow>();
  if (!q || q.status !== "queued") return { status: q?.status ?? "missing" };
  const edit = JSON.parse(q.payload) as QueuedOp;
  const finish = async (status: "applied" | "conflict" | "failed", note?: string) => {
    await ctx.db.prepare("UPDATE coedit_queue SET status = ?, note = ?, applied_at = ? WHERE id = ?").bind(status, note ?? null, nowIso(), id).run();
    await audit(ctx.db, { actor: q.author, action: `coedit.${status}`, target: q.path, detail: { id, note } });
    if (status === "conflict" && q.chat_id) {
      await createTask(ctx, q.chat_id, { title: `Review: ${q.author}'s change to ${q.path.split("/").pop()}`.slice(0, 160), body: `${note}\n\nThe queued change was not applied, so nothing a person wrote was overwritten. Re-read the file and redo the change if it still makes sense.\n\nChange: ${q.payload.slice(0, 1500)}`, by: "auto", force: true }).catch(() => null);
    }
    return { status, note };
  };
  try {
    const st = await statOf(ctx, q.path);
    const changed = !!q.base_etag && q.base_etag !== st.etag;
    const actor = q.author;
    if (edit.op === "write_text") {
      if (changed) return finish("conflict", "The file changed after the bot read it; a whole-file text change can't be merged.");
      await deskJson(ctx, "POST", "/api/v1/files/op", { body: { op: "write_text", path: q.path, content: edit.content, expected_etag: st.etag }, actor });
      return finish("applied");
    }
    if (changed) {
      // a person changed the workbook: apply only if every target cell still holds what the bot saw
      const bySheet = new Map<string, string[]>();
      for (const e of edit.edits) bySheet.set(e.sheet, [...(bySheet.get(e.sheet) ?? []), e.cell]);
      const now = new Map<string, unknown>();
      for (const [sheet, cells] of bySheet) {
        const r = await deskJson(ctx, "POST", "/api/v1/files/op", { body: { op: "read", path: q.path, sheet }, actor });
        for (const c of (r.cells ?? []) as { cell: string; value: unknown }[]) if (cells.includes(c.cell)) now.set(`${sheet}!${c.cell}`, c.value);
      }
      const clash = edit.edits.filter((e) => e.prior === undefined || !same(now.get(`${e.sheet}!${e.cell}`) ?? null, e.prior));
      if (clash.length) return finish("conflict", `Changed by someone else since the bot read it: ${clash.slice(0, 10).map((e) => `${e.sheet}!${e.cell}`).join(", ")}.`);
    }
    await deskJson(ctx, "POST", "/api/v1/files/op", { body: { op: "xlsx_edit", path: q.path, edits: edit.edits.map(({ sheet, cell, value }) => ({ sheet, cell, value })), expected_etag: st.etag }, actor });
    return finish("applied");
  } catch (e) {
    if (e instanceof HttpError && e.status === 423) return { status: "queued", note: "still open in the editor" };
    return finish("failed", String((e as Error).message).slice(0, 300));
  }
}

/** Apply a file's queued edits in order (after its editors closed it). */
export async function applyQueue(ctx: Ctx, path: string): Promise<{ id: string; status: string; note?: string }[]> {
  const rows = (await ctx.db.prepare("SELECT id FROM coedit_queue WHERE path = ? AND status = 'queued' ORDER BY created_at, id").bind(path).all<{ id: string }>()).results;
  const out: { id: string; status: string; note?: string }[] = [];
  for (const r of rows) {
    const res = await applyOne(ctx, r.id);
    out.push({ id: r.id, ...res });
    if (res.status === "queued") break; // reopened meanwhile
  }
  return out;
}

export async function listQueue(ctx: Ctx, path?: string) {
  const rows = path
    ? (await ctx.db.prepare("SELECT id, path, author, op, status, note, created_at, applied_at FROM coedit_queue WHERE path = ? ORDER BY created_at DESC LIMIT 100").bind(path).all()).results
    : (await ctx.db.prepare("SELECT id, path, author, op, status, note, created_at, applied_at FROM coedit_queue ORDER BY created_at DESC LIMIT 100").all()).results;
  return rows;
}

export const COEDIT_TOOL_DOC =
  "Change a Nextcloud file that may be open in the live editor (ONLYOFFICE) without overwriting the people editing it. If the file is open, the change is queued and applied when the editors close it, checked against what you read: a cell someone else changed meanwhile is not overwritten and becomes a review task. If it isn't open, the change is applied now with the same checks. Use it when an office tool answers file_locked. xlsx_edit: cells with the value you write and prior (the value you read). write_text: the whole new text.";

export async function runQueueTool(ctx: Ctx, who: { chatId: string; botId?: string; author: string }, input: Record<string, any>): Promise<{ text: string; isError?: boolean }> {
  try {
    const op = String(input.op ?? "");
    const edit: QueuedOp = op === "write_text" ? { op: "write_text", content: String(input.content ?? "") } : { op: "xlsx_edit", edits: Array.isArray(input.edits) ? input.edits : [] };
    const r = await queueEdit(ctx, { path: String(input.path ?? ""), chatId: who.chatId, botId: who.botId, author: who.author, edit, baseEtag: String(input.base_etag ?? "") || undefined });
    if (r.queued) return { text: `Queued (${r.id}): the file is open in the live editor. It is applied when the editors close it; a conflict becomes a review task.` };
    return { text: r.status === "applied" ? `Applied now (${r.id}): the file was not open in the editor.` : `Not applied (${r.status}): ${r.note ?? ""}`, isError: r.status !== "applied" };
  } catch (e) {
    return { text: e instanceof HttpError ? e.message : `Failed: ${String((e as Error)?.message ?? e)}`, isError: true };
  }
}

export const editorIsSetUp = (env: Env) => existsSync(settingsFile(env)) || !!env.ONLYOFFICE_URL;

/** What the co-editing socket answers: ONLYOFFICE fetching a file and posting its callbacks, nothing else. */
export function coeditOnly(pathname: string, method: string): boolean {
  return (method === "GET" && /^\/coedit\/file\/ced_[0-9a-z]+$/i.test(pathname)) || (method === "POST" && /^\/coedit\/callback\/ced_[0-9a-z]+$/i.test(pathname));
}
