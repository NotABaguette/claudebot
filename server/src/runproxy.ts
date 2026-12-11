import { randomBytes } from "node:crypto";
import type { Env } from "./env.ts";
import { SESSION_HEADER } from "./gateway.ts";
import { safeEqual } from "./http.ts";
import { type Meter, meteredCall } from "./meter.ts";

/**
 * Team machines never hold the API key. An agent run gets a short-lived token instead and talks to
 * this server's internal model endpoint (ANTHROPIC_BASE_URL inside the machine), which swaps the
 * token for the real key and forwards to the model provider (gateway.ts). A leaked token dies with the run.
 */

export interface RunGrant {
  runId: string;
  chatId: string;
  expires: number;
}

export class RunTokens {
  private grants = new Map<string, RunGrant>();
  issue(runId: string, chatId: string, ttlMs = 6 * 60 * 60 * 1000): string {
    const token = "forge-run-" + randomBytes(24).toString("hex");
    this.grants.set(token, { runId, chatId, expires: Date.now() + ttlMs });
    return token;
  }
  revoke(token: string): void {
    this.grants.delete(token);
  }
  check(token: string | null): RunGrant | null {
    if (!token) return null;
    for (const [t, g] of this.grants) {
      if (g.expires < Date.now()) {
        this.grants.delete(t);
        continue;
      }
      if (safeEqual(t, token)) return g;
    }
    return null;
  }
}

const ALLOWED = [/^\/v1\/messages$/, /^\/v1\/messages\/count_tokens$/, /^\/v1\/models(\/[^/]+)?$/];
const PASS_HEADERS = ["content-type", "anthropic-version", "anthropic-beta", "accept", "x-stainless-helper-method"];

/** Handle a request on the internal listener: /v1/* with a run token. */
export async function forwardModelCall(env: Env, tokens: RunTokens, req: Request, meter?: Meter): Promise<Response> {
  const url = new URL(req.url);
  const token = req.headers.get("x-api-key") ?? /^Bearer\s+(.+)$/i.exec(req.headers.get("authorization") ?? "")?.[1] ?? null;
  const grant = tokens.check(token);
  if (!grant) return Response.json({ type: "error", error: { type: "authentication_error", message: "invalid or expired run token" } }, { status: 401, headers: { "x-should-retry": "false" } });
  if (!ALLOWED.some((re) => re.test(url.pathname))) return Response.json({ type: "error", error: { type: "permission_error", message: "endpoint not available to team machines" } }, { status: 403 });
  const headers = new Headers();
  for (const h of PASS_HEADERS) {
    const v = req.headers.get(h);
    if (v) headers.set(h, v);
  }
  // one run, one conversation: a gateway keeps it on one replica (set here, never taken from the machine)
  headers.set(SESSION_HEADER, grant.runId);
  const upstream = await meteredCall(env, meter, { source: grant.runId.startsWith("loop_") ? "loop" : "run", runId: grant.runId, chatId: grant.chatId }, url.pathname + url.search, {
    method: req.method,
    headers,
    body: req.method === "GET" || req.method === "HEAD" ? undefined : await req.text(),
    signal: req.signal,
  });
  const out = new Headers();
  for (const [k, v] of upstream.headers) if (!["content-encoding", "content-length", "transfer-encoding", "connection"].includes(k)) out.set(k, v);
  return new Response(upstream.body, { status: upstream.status, headers: out });
}
