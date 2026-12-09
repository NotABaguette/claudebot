import { createHash, randomBytes } from "node:crypto";
import { audit } from "./audit.ts";
import type { Ctx } from "./context.ts";
import { HttpError, isAuthorized, json, nowIso, readJson, safeEqual } from "./http.ts";

/**
 * Browser sign-in for the web app. The app token is pasted once and exchanged for a session cookie:
 * HttpOnly (page scripts can't read it, so a script injected into the page can't steal it), Secure,
 * SameSite=Strict, and host-only (`__Host-`), so it is never sent to the preview address.
 * Only a SHA-256 of the cookie value is stored. A new APP_TOKEN ends every session.
 * The iPhone app, Telegram and the in-process API keep using the bearer token.
 */

export const COOKIE = "__Host-forge_session";
const SLIDING_MS = 30 * 24 * 3600_000;
const HARD_MS = 90 * 24 * 3600_000;
const TOUCH_EVERY_MS = 60_000;

export type Auth = { kind: "bearer" } | { kind: "session"; id: string };

const sha = (s: string) => createHash("sha256").update(s).digest("hex");
const fingerprint = (token: string) => sha(`forge-session:${token}`).slice(0, 16);

function cookieValue(req: Request): string | null {
  const header = req.headers.get("cookie");
  if (!header) return null;
  for (const part of header.split(";")) {
    const i = part.indexOf("=");
    if (i > 0 && part.slice(0, i).trim() === COOKIE) return part.slice(i + 1).trim();
  }
  return null;
}

/** The address the request came from. X-Forwarded-For is trusted only from the local proxy (Caddy). */
export function clientIp(req: Request): string {
  const remote = req.headers.get("x-forge-remote") ?? "";
  if (/^(127\.0\.0\.1|::1|::ffff:127\.0\.0\.1)$/.test(remote)) {
    const xff = req.headers.get("x-forwarded-for");
    if (xff) return xff.split(",").at(-1)!.trim();
  }
  return remote || "unknown";
}

/** This server's own origin, as browsers see it. */
export function appOrigin(ctx: Ctx, req: Request): string {
  if (ctx.env.PUBLIC_URL) {
    try {
      return new URL(ctx.env.PUBLIC_URL).origin;
    } catch {
      // fall through
    }
  }
  const url = new URL(req.url);
  const proto = req.headers.get("x-forwarded-proto") ?? url.protocol.replace(":", "");
  return `${proto}://${req.headers.get("x-forwarded-host") ?? url.host}`;
}

export function sameOrigin(ctx: Ctx, req: Request): boolean {
  const origin = req.headers.get("origin");
  return !!origin && origin === appOrigin(ctx, req);
}

/** Who is calling: the bearer token (app, Telegram, scripts) or a browser session. */
export async function authOf(ctx: Ctx, req: Request): Promise<Auth | null> {
  if (isAuthorized(req, ctx.env.APP_TOKEN)) return { kind: "bearer" };
  const raw = cookieValue(req);
  if (!raw || raw.length > 200 || !ctx.env.APP_TOKEN || ctx.env.APP_TOKEN.length < 24) return null;
  const id = sha(raw);
  const row = await ctx.db.prepare("SELECT * FROM web_sessions WHERE id_hash = ?").bind(id).first<{ token_fp: string; expires_at: string; hard_expires_at: string; last_seen: string }>();
  if (!row) return null;
  const now = Date.now();
  if (!safeEqual(row.token_fp, fingerprint(ctx.env.APP_TOKEN)) || Date.parse(row.expires_at) <= now || Date.parse(row.hard_expires_at) <= now) {
    await ctx.db.prepare("DELETE FROM web_sessions WHERE id_hash = ?").bind(id).run();
    return null;
  }
  if (now - Date.parse(row.last_seen) > TOUCH_EVERY_MS) {
    const expires = new Date(Math.min(now + SLIDING_MS, Date.parse(row.hard_expires_at))).toISOString();
    await ctx.db.prepare("UPDATE web_sessions SET last_seen = ?, expires_at = ? WHERE id_hash = ?").bind(nowIso(), expires, id).run();
  }
  return { kind: "session", id };
}

/**
 * A browser request that changes something must come from this app: our own custom header (which a
 * plain cross-site form or image can't send) plus an Origin equal to ours. Bearer calls are exempt.
 */
export function csrfOk(ctx: Ctx, req: Request, auth: Auth): boolean {
  if (auth.kind === "bearer" || req.method === "GET" || req.method === "HEAD") return true;
  return req.headers.get("x-forge-csrf") === "1" && sameOrigin(ctx, req);
}

// ---------- login, with a limit on wrong tokens ----------

interface Limits {
  perIp: Map<string, number[]>;
  global: number[];
}
const limits = new WeakMap<Ctx, Limits>();
const WINDOW_MS = 15 * 60_000;
const PER_IP = 10;
const GLOBAL = 50;
export const FAIL_DELAY_MS = { value: 300 };

function recent(list: number[], now: number): number[] {
  return list.filter((t) => now - t < WINDOW_MS);
}

function sessionCookie(value: string, maxAgeS: number): string {
  return `${COOKIE}=${value}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=${maxAgeS}`;
}

export async function login(ctx: Ctx, req: Request): Promise<Response> {
  if (!sameOrigin(ctx, req) || req.headers.get("x-forge-csrf") !== "1") return json({ error: "forbidden" }, 403);
  const ip = clientIp(req);
  let l = limits.get(ctx);
  if (!l) limits.set(ctx, (l = { perIp: new Map(), global: [] }));
  const now = Date.now();
  const mine = recent(l.perIp.get(ip) ?? [], now);
  l.global = recent(l.global, now);
  if (mine.length >= PER_IP || l.global.length >= GLOBAL) return json({ error: "too many attempts; try again in 15 minutes" }, 429);
  const { token } = await readJson<{ token?: string }>(req, 10_000);
  const ok = typeof token === "string" && !!ctx.env.APP_TOKEN && ctx.env.APP_TOKEN.length >= 24 && safeEqual(token.trim(), ctx.env.APP_TOKEN);
  if (!ok) {
    mine.push(now);
    l.perIp.set(ip, mine);
    l.global.push(now);
    await audit(ctx.db, { actor: "web", action: "auth.fail", target: ip });
    await new Promise((r) => setTimeout(r, FAIL_DELAY_MS.value));
    return json({ error: "That isn't this server's app token." }, 401);
  }
  const raw = randomBytes(32).toString("base64url");
  const expires = new Date(now + SLIDING_MS).toISOString();
  await ctx.db
    .prepare("INSERT INTO web_sessions (id_hash, token_fp, created_at, last_seen, expires_at, hard_expires_at, ua, ip) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
    .bind(sha(raw), fingerprint(ctx.env.APP_TOKEN), nowIso(), nowIso(), expires, new Date(now + HARD_MS).toISOString(), (req.headers.get("user-agent") ?? "").slice(0, 300), ip)
    .run();
  await ctx.db.prepare("DELETE FROM web_sessions WHERE hard_expires_at < ? OR expires_at < ?").bind(nowIso(), nowIso()).run();
  await audit(ctx.db, { actor: "web", action: "auth.login", target: ip });
  return json({ ok: true, expiresAt: expires }, 200, { "set-cookie": sessionCookie(raw, HARD_MS / 1000) });
}

export async function logout(ctx: Ctx, auth: Auth): Promise<Response> {
  if (auth.kind === "session") await ctx.db.prepare("DELETE FROM web_sessions WHERE id_hash = ?").bind(auth.id).run();
  await audit(ctx.db, { actor: "web", action: "auth.logout" });
  return json({ ok: true }, 200, { "set-cookie": sessionCookie("", 0), "clear-site-data": '"cache", "storage"' });
}

export async function listSessions(ctx: Ctx, auth: Auth) {
  const rows = (await ctx.db.prepare("SELECT id_hash, created_at, last_seen, expires_at, ua, ip FROM web_sessions ORDER BY last_seen DESC").all<{ id_hash: string; created_at: string; last_seen: string; expires_at: string; ua: string | null; ip: string | null }>()).results;
  // the public id is a second hash, so the list never exposes what is stored
  return rows.map((r) => ({ id: sha(`public:${r.id_hash}`).slice(0, 16), createdAt: r.created_at, lastSeen: r.last_seen, expiresAt: r.expires_at, userAgent: r.ua, ip: r.ip, current: auth.kind === "session" && auth.id === r.id_hash }));
}

export async function revokeSession(ctx: Ctx, publicId: string): Promise<void> {
  const rows = (await ctx.db.prepare("SELECT id_hash FROM web_sessions").all<{ id_hash: string }>()).results;
  const hit = rows.find((r) => sha(`public:${r.id_hash}`).slice(0, 16) === publicId);
  if (!hit) throw new HttpError(404, "no such session");
  await ctx.db.prepare("DELETE FROM web_sessions WHERE id_hash = ?").bind(hit.id_hash).run();
  await audit(ctx.db, { actor: "web", action: "auth.revoke" });
}

/** The terminal WebSocket: bearer, or a session cookie from a page on this server. */
export async function authorizeUpgrade(ctx: Ctx, req: Request): Promise<boolean> {
  const auth = await authOf(ctx, req);
  if (!auth) return false;
  return auth.kind === "bearer" || sameOrigin(ctx, req);
}
