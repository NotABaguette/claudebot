import { createHash, randomBytes } from "node:crypto";
import { chmodSync, existsSync, mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import type { Env } from "./env.ts";
import { bad } from "./http.ts";
import { vaultOf } from "./vault.ts";
import { indexEmbedding } from "./custommodels.ts";

/**
 * Forge Office's Nextcloud account and the Desk's access token (docs/office/PLAN.md, NC1 and F12).
 *
 * - The Nextcloud app password is sealed with Forge's vault (AES-256-GCM, secret.key) in
 *   DATA_DIR/office/nextcloud.json (mode 600) and never returned by a route. Forge opens it per call to the
 *   Desk and sends it in the x-forge-nextcloud header on the internal network; the Desk keeps it in memory for
 *   that call. Team machines never see it: their MCP calls go through Forge's run proxy, which adds it.
 * - The Desk's MCP endpoint takes a bearer token. Forge keeps the token sealed as the "office" connection's key
 *   (mcphub.ts) and writes only its SHA-256 to DATA_DIR/office/desk-token.sha256, which the Desk reads.
 * - Calls to the Desk (FORGE_DESK_URL, set by the operator) skip the private-address guard every other
 *   connection gets: it is Forge's own service on the internal network, not a URL a person typed in.
 */

export const NEXTCLOUD_HEADER = "x-forge-nextcloud";
export const ACTOR_HEADER = "x-forge-actor";
export const EMBEDDING_HEADER = "x-forge-embedding";

interface Stored {
  url: string;
  user: string;
  root: string;
  password_enc: string;
  updatedAt: string;
}

export interface NextcloudView {
  url: string;
  user: string;
  root: string;
  hasPassword: boolean;
  updatedAt: string;
}

export const officeDir = (env: Env): string => join(env.DATA_DIR, "office");
const ncFile = (env: Env): string => join(officeDir(env), "nextcloud.json");
/** In its own folder, which the Desk container mounts read-only (it never sees nextcloud.json). */
export const deskTokenHashFile = (env: Env): string => join(officeDir(env), "desk-access", "token.sha256");

function writeAtomic(path: string, body: string, mode: number, dirMode = 0o700): void {
  mkdirSync(dirname(path), { recursive: true, mode: dirMode });
  const tmp = path + "." + randomBytes(6).toString("hex") + ".tmp";
  writeFileSync(tmp, body, { mode });
  chmodSync(tmp, mode);
  renameSync(tmp, path);
}

function readStored(env: Env): Stored | null {
  const f = ncFile(env);
  if (!existsSync(f)) return null;
  try {
    const s = JSON.parse(readFileSync(f, "utf8")) as Stored;
    return s.url && s.user && s.password_enc ? s : null;
  } catch {
    return null;
  }
}

export function nextcloudView(env: Env): NextcloudView | null {
  const s = readStored(env);
  return s ? { url: s.url, user: s.user, root: s.root, hasPassword: !!s.password_enc, updatedAt: s.updatedAt } : null;
}

/** The plain Nextcloud URL (http/https, no credentials, query or fragment), without a trailing slash. */
export function checkNextcloudUrl(raw: string): string {
  let u: URL;
  try {
    u = new URL(raw.trim());
  } catch {
    bad("url: not a URL");
  }
  if (u.protocol !== "http:" && u.protocol !== "https:") bad("url: http or https only");
  if (u.username || u.password) bad("url: no user name or password in the URL; use the fields");
  if (u.search || u.hash) bad("url: no query or fragment");
  return u.href.replace(/\/+$/, "");
}

/** The shared folder every Office tool is confined to ("/" is the whole account). */
export function checkRoot(raw: string | undefined): string {
  const r = (raw ?? "/").trim().normalize("NFC") || "/";
  if (!r.startsWith("/")) bad("root: an absolute folder path, like /AI Workspace");
  const segs = r.split("/").filter(Boolean);
  if (segs.some((s) => s === "." || s === ".." || /[\\\u0000-\u001f\u007f]/.test(s))) bad("root: no '.', '..', backslashes or control characters");
  return "/" + segs.join("/");
}

export function saveNextcloud(env: Env, input: { url?: string; user?: string; appPassword?: string; root?: string }): NextcloudView {
  const old = readStored(env);
  const url = checkNextcloudUrl(String(input.url ?? old?.url ?? ""));
  const user = String(input.user ?? old?.user ?? "").trim();
  if (!user || user.includes("/") || user.length > 200) bad("user: the Nextcloud account's login name");
  const pw = input.appPassword?.trim();
  if (!pw && !old?.password_enc) bad("appPassword: create one in Nextcloud (Settings -> Security -> Devices & sessions)");
  if (pw && pw.length > 500) bad("appPassword: too long");
  const stored: Stored = {
    url,
    user,
    root: checkRoot(input.root ?? old?.root),
    password_enc: pw ? vaultOf(env).seal(pw) : old!.password_enc,
    updatedAt: new Date().toISOString(),
  };
  writeAtomic(ncFile(env), JSON.stringify(stored, null, 2), 0o600);
  return nextcloudView(env)!;
}

export function deleteNextcloud(env: Env): boolean {
  if (!existsSync(ncFile(env))) return false;
  rmSync(ncFile(env), { force: true });
  return true;
}

/** The app password, for redaction only (secrets.ts). */
export function nextcloudPassword(env: Env): string | null {
  const s = readStored(env);
  if (!s) return null;
  try {
    return vaultOf(env).open(s.password_enc);
  } catch {
    return null;
  }
}

function deskOrigin(env: Env): string | null {
  if (!env.DESK_URL) return null;
  try {
    const u = new URL(env.DESK_URL);
    return u.protocol === "http:" || u.protocol === "https:" ? u.origin : null;
  } catch {
    return null;
  }
}

/** Whether a URL is the operator's Desk service (FORGE_DESK_URL's origin). */
export function isDeskUrl(env: Env, url: string | URL): boolean {
  const o = deskOrigin(env);
  if (!o) return false;
  try {
    return new URL(String(url)).origin === o;
  } catch {
    return false;
  }
}

/** The Desk's MCP endpoint, or null when FORGE_DESK_URL is unset. */
export function deskMcpUrl(env: Env): string | null {
  return deskOrigin(env) ? new URL("/mcp", env.DESK_URL).href : null;
}

/**
 * Headers Forge adds to a call to the Desk: the Nextcloud account (opened from the vault) and who is calling.
 * Nothing for any other URL, so no other connection ever receives them.
 */
export function deskHeaders(env: Env, url: string | URL, actor: string): Record<string, string> {
  if (!isDeskUrl(env, url)) return {};
  const h: Record<string, string> = { [ACTOR_HEADER]: actor.replace(/[^\x20-\x7e]/g, "?").slice(0, 300) };
  const s = readStored(env);
  if (s) {
    try {
      const password = vaultOf(env).open(s.password_enc);
      h[NEXTCLOUD_HEADER] = Buffer.from(JSON.stringify({ url: s.url, user: s.user, password, root: s.root })).toString("base64");
    } catch {
      // a key change leaves the Desk without an account; its tools then say Nextcloud is not set up
    }
  }
  // the file index's embedding model, for this call only (office/desk/desk/index/embed.py); keyword-only without it
  try {
    const e = indexEmbedding(env);
    if (e) h[EMBEDDING_HEADER] = Buffer.from(JSON.stringify(e)).toString("base64");
  } catch {
    // a key the vault can't open: the index stays keyword-only
  }
  return h;
}

/** A new Desk token: only its SHA-256 is written for the Desk (mode 644: a hash, not a secret). */
export function newDeskToken(env: Env): string {
  const token = randomBytes(32).toString("base64url");
  mkdirSync(officeDir(env), { recursive: true, mode: 0o711 });
  writeAtomic(deskTokenHashFile(env), createHash("sha256").update(token).digest("hex") + "\n", 0o644, 0o755);
  return token;
}
