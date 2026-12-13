import type { Ctx } from "./context.ts";
import { type Db, newId } from "./db.ts";
import type { Env } from "./env.ts";
import { bad, nowIso } from "./http.ts";
import { nextcloudPassword } from "./officedesk.ts";
import { vaultOf } from "./vault.ts";

/**
 * Secrets: credentials the team machines use without ever holding them. The egress proxy (egress.ts) adds the
 * header to HTTPS requests for the secret's hosts. Values are write-only: no route returns them.
 */

export type Scheme = "bearer" | "basic" | "header";

export interface SecretView {
  id: string;
  name: string;
  hosts: string[];
  scheme: Scheme;
  header: string | null;
  chatId: string | null;
  createdAt: string;
  lastUsed: string | null;
}

interface SecretRow {
  id: string;
  name: string;
  hosts: string;
  scheme: Scheme;
  header: string | null;
  value_enc: string;
  chat_id: string | null;
  created_at: string;
  last_used: string | null;
}

/** Exact host names, or *.example.com for every subdomain. */
export function validHost(h: string): boolean {
  return h.length <= 253 && /^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}$/.test(h);
}

export function normalizeHosts(raw: unknown): string[] {
  const list = (Array.isArray(raw) ? raw : String(raw ?? "").split(/[\s,]+/)).map((h) => String(h).trim().toLowerCase().replace(/\.$/, "")).filter(Boolean);
  for (const h of list) if (!validHost(h)) bad(`not a host name: ${h} (use api.example.com or *.example.com)`);
  return [...new Set(list)].slice(0, 50);
}

export function hostMatches(pattern: string, host: string): boolean {
  const h = host.toLowerCase().replace(/\.$/, "");
  if (pattern.startsWith("*.")) return h.endsWith(pattern.slice(1)) && h.length > pattern.length - 1;
  return h === pattern;
}

const view = (r: SecretRow): SecretView => ({ id: r.id, name: r.name, hosts: JSON.parse(r.hosts), scheme: r.scheme, header: r.header, chatId: r.chat_id, createdAt: r.created_at, lastUsed: r.last_used });

export async function listSecrets(db: Db, chatId?: string): Promise<SecretView[]> {
  const rows = chatId
    ? await db.prepare("SELECT * FROM secrets WHERE chat_id IS NULL OR chat_id = ? ORDER BY created_at").bind(chatId).all<SecretRow>()
    : await db.prepare("SELECT * FROM secrets ORDER BY created_at").all<SecretRow>();
  return rows.results.map(view);
}

export interface NewSecret {
  name?: string;
  hosts?: unknown;
  scheme?: string;
  header?: string;
  value?: string;
  chatId?: string | null;
  /** "github": hosts and scheme filled in for a GitHub token. */
  preset?: string;
}

export async function addSecret(ctx: Ctx, s: NewSecret): Promise<SecretView> {
  let { name, hosts, scheme, header, value } = s;
  value = String(value ?? "").trim();
  if (s.preset === "github") {
    name ||= "GitHub";
    hosts = ["github.com", "api.github.com", "uploads.github.com"];
    scheme = "basic";
    if (value && !value.includes(":")) value = `x-access-token:${value}`; // git and the REST API both take this
  }
  if (!value) bad("value required");
  if (value.length > 8000 || /[\r\n]/.test(value)) bad("the value must be one line under 8000 characters");
  if (!["bearer", "basic", "header"].includes(String(scheme))) bad("scheme must be bearer, basic or header");
  if (scheme === "basic" && !value.includes(":")) bad("basic needs user:password");
  if (scheme === "header" && !/^[A-Za-z0-9-]{1,64}$/.test(String(header ?? ""))) bad("header name required (letters, digits, dashes)");
  if (scheme === "header" && /^(host|content-length|transfer-encoding|connection|proxy-.*)$/i.test(String(header))) bad("that header can't carry a secret");
  const list = normalizeHosts(hosts);
  if (!list.length) bad("at least one host required");
  const row: SecretRow = {
    id: newId("sec"),
    name: String(name ?? "").trim().slice(0, 80) || list[0],
    hosts: JSON.stringify(list),
    scheme: scheme as Scheme,
    header: scheme === "header" ? String(header) : null,
    value_enc: vaultOf(ctx.env).seal(value),
    chat_id: s.chatId || null,
    created_at: nowIso(),
    last_used: null,
  };
  await ctx.db
    .prepare("INSERT INTO secrets (id, name, hosts, scheme, header, value_enc, chat_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
    .bind(row.id, row.name, row.hosts, row.scheme, row.header, row.value_enc, row.chat_id, row.created_at)
    .run();
  forgetSecretValues(ctx.env);
  return view(row);
}

export async function deleteSecret(ctx: Ctx, id: string): Promise<boolean> {
  const r = await ctx.db.prepare("DELETE FROM secrets WHERE id = ?").bind(id).run();
  forgetSecretValues(ctx.env);
  return r.meta.changes > 0;
}

/** The header to add for a request to `host` from a chat's machine: the chat's own secret first, then a global one. */
export async function secretFor(env: Env, chatId: string, host: string): Promise<{ id: string; name: string; header: string; value: string } | null> {
  const rows = (await env.DB.prepare("SELECT * FROM secrets WHERE chat_id IS NULL OR chat_id = ? ORDER BY (chat_id IS NULL), created_at DESC").bind(chatId).all<SecretRow>()).results;
  const r = rows.find((x) => (JSON.parse(x.hosts) as string[]).some((p) => hostMatches(p, host)));
  if (!r) return null;
  const value = vaultOf(env).open(r.value_enc);
  if (r.scheme === "bearer") return { id: r.id, name: r.name, header: "authorization", value: `Bearer ${value}` };
  if (r.scheme === "basic") return { id: r.id, name: r.name, header: "authorization", value: `Basic ${Buffer.from(value).toString("base64")}` };
  return { id: r.id, name: r.name, header: String(r.header).toLowerCase(), value };
}

/** Does any secret name this host (for a chat)? Cheap: no decryption. */
export async function secretHosts(env: Env, chatId: string): Promise<string[]> {
  const rows = (await env.DB.prepare("SELECT hosts FROM secrets WHERE chat_id IS NULL OR chat_id = ?").bind(chatId).all<{ hosts: string }>()).results;
  return rows.flatMap((r) => JSON.parse(r.hosts) as string[]);
}

export async function markSecretUsed(env: Env, id: string): Promise<void> {
  await env.DB.prepare("UPDATE secrets SET last_used = ? WHERE id = ?").bind(nowIso(), id).run();
}

// ---- every stored credential value, for redaction (redact.ts) ----

const cache = new WeakMap<Env, { at: number; values: string[] }>();

export function forgetSecretValues(env: Env): void {
  cache.delete(env);
}

/** Values stored in the vault (secrets and connection keys), plus the server's own keys. Cached for a minute. */
export async function knownSecretValues(env: Env): Promise<string[]> {
  const hit = cache.get(env);
  if (hit && Date.now() - hit.at < 60_000) return hit.values;
  const values = new Set<string>();
  const add = (v: string | undefined | null) => {
    const t = v?.trim();
    if (t && t.length >= 8) values.add(t);
  };
  const vault = vaultOf(env);
  try {
    for (const r of (await env.DB.prepare("SELECT value_enc FROM secrets").all<{ value_enc: string }>()).results) {
      const v = vault.open(r.value_enc);
      add(v);
      if (v.includes(":")) add(v.slice(v.indexOf(":") + 1)); // the password part of user:password
    }
    for (const r of (await env.DB.prepare("SELECT auth, secret_enc FROM connections WHERE secret_enc IS NOT NULL").all<{ auth: string; secret_enc: string }>()).results) {
      const v = vault.open(r.secret_enc);
      if (r.auth === "bearer") add(v);
      else {
        try {
          const o = JSON.parse(v) as { tokens?: { access_token?: string; refresh_token?: string }; client?: { client_secret?: string } };
          add(o.tokens?.access_token);
          add(o.tokens?.refresh_token);
          add(o.client?.client_secret);
        } catch {
          // not JSON
        }
      }
    }
  } catch (e) {
    console.warn("couldn't read stored secrets for redaction:", (e as Error).message);
  }
  add(env.ANTHROPIC_API_KEY);
  add(env.APP_TOKEN);
  add(env.GITHUB_TOKEN);
  add(env.TELEGRAM_BOT_TOKEN);
  add(env.CLAUDE_CODE_OAUTH_TOKEN);
  add(nextcloudPassword(env)); // Forge Office's Nextcloud app password (officedesk.ts)
  const list = [...values].sort((a, b) => b.length - a.length);
  cache.set(env, { at: Date.now(), values: list });
  return list;
}
