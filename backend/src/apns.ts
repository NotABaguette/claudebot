import type { Env } from "./env";

/** Token-based Apple Push Notification service (ES256 JWT, cached ~50 min). */

let cached: { jwt: string; at: number; keyId: string } | null = null;

function b64url(data: ArrayBuffer | Uint8Array | string): string {
  const bytes = typeof data === "string" ? new TextEncoder().encode(data) : new Uint8Array(data);
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function pemToPkcs8(pem: string): ArrayBuffer {
  const body = pem.replace(/-----[^-]+-----/g, "").replace(/\s+/g, "");
  const raw = atob(body);
  const buf = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) buf[i] = raw.charCodeAt(i);
  return buf.buffer;
}

export function apnsConfigured(env: Env): boolean {
  return !!(env.APNS_KEY_P8 && env.APNS_KEY_ID && env.APNS_TEAM_ID && env.APNS_BUNDLE_ID);
}

async function providerToken(env: Env): Promise<string> {
  const now = Math.floor(Date.now() / 1000);
  if (cached && cached.keyId === env.APNS_KEY_ID && now - cached.at < 50 * 60) return cached.jwt;
  const header = b64url(JSON.stringify({ alg: "ES256", kid: env.APNS_KEY_ID }));
  const claims = b64url(JSON.stringify({ iss: env.APNS_TEAM_ID, iat: now }));
  const key = await crypto.subtle.importKey("pkcs8", pemToPkcs8(env.APNS_KEY_P8!), { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
  const sig = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key, new TextEncoder().encode(`${header}.${claims}`));
  const jwt = `${header}.${claims}.${b64url(sig)}`;
  cached = { jwt, at: now, keyId: env.APNS_KEY_ID! };
  return jwt;
}

export interface Push {
  title: string;
  body: string;
  chatId?: string;
  runId?: string;
}

/** Send to every registered device; drops tokens Apple says are gone. */
export async function pushAll(env: Env, db: D1Database, push: Push): Promise<number> {
  if (!apnsConfigured(env)) return 0;
  const tokens = (await db.prepare("SELECT token FROM devices").all<{ token: string }>()).results;
  if (!tokens.length) return 0;
  const host = env.APNS_SANDBOX === "true" ? "https://api.sandbox.push.apple.com" : "https://api.push.apple.com";
  const jwt = await providerToken(env);
  const payload = JSON.stringify({
    aps: { alert: { title: push.title.slice(0, 100), body: push.body.slice(0, 240) }, sound: "default", "thread-id": push.chatId ?? "forge" },
    chatId: push.chatId,
    runId: push.runId,
  });
  let sent = 0;
  for (const { token } of tokens) {
    const res = await fetch(`${host}/3/device/${token}`, {
      method: "POST",
      headers: {
        authorization: `bearer ${jwt}`,
        "apns-topic": env.APNS_BUNDLE_ID!,
        "apns-push-type": "alert",
        "apns-priority": "10",
        "content-type": "application/json",
      },
      body: payload,
    });
    if (res.ok) sent++;
    else if (res.status === 410 || res.status === 400) await db.prepare("DELETE FROM devices WHERE token = ?").bind(token).run();
  }
  return sent;
}
