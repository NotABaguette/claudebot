import { createPrivateKey, sign } from "node:crypto";
import { connect } from "node:http2";
import type { Db } from "./db.ts";
import type { Env } from "./env.ts";

/** Token-based Apple Push Notification service over HTTP/2 (ES256 JWT, cached ~50 min). */

let cached: { jwt: string; at: number; keyId: string } | null = null;

const b64url = (b: Buffer | string) => Buffer.from(b).toString("base64url");

export function apnsConfigured(env: Env): boolean {
  return !!(env.APNS_KEY_P8 && env.APNS_KEY_ID && env.APNS_TEAM_ID && env.APNS_BUNDLE_ID);
}

function providerToken(env: Env): string {
  const now = Math.floor(Date.now() / 1000);
  if (cached && cached.keyId === env.APNS_KEY_ID && now - cached.at < 50 * 60) return cached.jwt;
  const header = b64url(JSON.stringify({ alg: "ES256", kid: env.APNS_KEY_ID }));
  const claims = b64url(JSON.stringify({ iss: env.APNS_TEAM_ID, iat: now }));
  const key = createPrivateKey(env.APNS_KEY_P8!);
  const sig = sign("sha256", Buffer.from(`${header}.${claims}`), { key, dsaEncoding: "ieee-p1363" });
  const jwt = `${header}.${claims}.${b64url(sig)}`;
  cached = { jwt, at: now, keyId: env.APNS_KEY_ID! };
  return jwt;
}

export interface Push {
  title: string;
  body: string;
  chatId?: string;
  runId?: string;
  approvalId?: string;
}

/** Overridable in tests. */
export let sendToApple = async (host: string, token: string, headers: Record<string, string>, payload: string): Promise<number> =>
  new Promise((resolve) => {
    const session = connect(host);
    session.on("error", () => resolve(0));
    const req = session.request({ ":method": "POST", ":path": `/3/device/${token}`, ...headers });
    req.setEncoding("utf8");
    req.on("response", (h) => {
      const status = Number(h[":status"] ?? 0);
      req.on("data", () => {});
      req.on("end", () => {
        session.close();
        resolve(status);
      });
    });
    req.on("error", () => {
      session.close();
      resolve(0);
    });
    req.end(payload);
  });

export function setPushTransport(fn: typeof sendToApple): void {
  sendToApple = fn;
}

/** Send to every registered device; drops tokens Apple says are gone. */
export async function pushAll(env: Env, db: Db, push: Push): Promise<number> {
  if (!apnsConfigured(env)) return 0;
  const tokens = (await db.prepare("SELECT token FROM devices").all<{ token: string }>()).results;
  if (!tokens.length) return 0;
  const host = env.APNS_SANDBOX === "true" ? "https://api.sandbox.push.apple.com" : "https://api.push.apple.com";
  const jwt = providerToken(env);
  const payload = JSON.stringify({
    aps: {
      alert: { title: push.title.slice(0, 100), body: push.body.slice(0, 240) },
      sound: "default",
      "thread-id": push.chatId ?? "forge",
      ...(push.approvalId ? { category: "FORGE_APPROVAL" } : {}),
    },
    chatId: push.chatId,
    runId: push.runId,
    approvalId: push.approvalId,
  });
  let sent = 0;
  for (const { token } of tokens) {
    const status = await sendToApple(host, token, { authorization: `bearer ${jwt}`, "apns-topic": env.APNS_BUNDLE_ID!, "apns-push-type": "alert", "apns-priority": "10", "content-type": "application/json" }, payload);
    if (status === 200) sent++;
    else if (status === 410 || status === 400) await db.prepare("DELETE FROM devices WHERE token = ?").bind(token).run();
  }
  return sent;
}
