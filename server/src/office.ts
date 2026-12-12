import type { Ctx } from "./context.ts";
import { json } from "./http.ts";
import { clientIp } from "./websession.ts";

/**
 * Forge Office gateway (docs/office/PLAN.md, revision 4, F12). The Office area of the web app calls
 * `/office/api/*`; Forge forwards it to the Desk API's `/api/*` (FORGE_DESK_URL) and does nothing else.
 *
 * - The route is public: the Desk API signs people in with its own cookie (`__Host-office_session`) and checks
 *   `x-forge-csrf` plus Origin itself. Forge neither reads nor adds credentials.
 * - Forge's operator credentials never cross: `Authorization` and every cookie except the Office one are
 *   dropped on the way in, and every Set-Cookie except the Office one on the way out. So the operator token
 *   grants nothing on /office/api/*, and the Office cookie grants nothing on Forge's own routes (websession.ts
 *   only knows `__Host-forge_session` and the bearer token).
 * - Both directions stream. Request bodies are counted as they pass and cut off at OFFICE_MAX_UPLOAD_MB
 *   (default 100) with a 413; the Desk API never receives more than the cap. Responses are passed through as
 *   they arrive, so server-sent events reach the browser event by event.
 * - Headers are copied from fixed allowlists (below), never wholesale.
 * - The path must stay under the Desk API's /api/: plain segments only, no dot segments, no percent-encoding.
 * - The Desk API down, refusing or silent gives a plain 502 or 504 that says nothing about where it lives.
 */

export const OFFICE_COOKIE = "__Host-office_session";

/** Methods forwarded (same origin, so no OPTIONS preflight reaches the gateway). */
export const OFFICE_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"] as const;

/**
 * Request headers copied from the browser. Also sent, set by Forge itself and never taken from the client:
 * `cookie` (the Office cookie only), `content-length` (when declared and within the cap),
 * `accept-encoding: identity` (so a stream is never held back to be compressed), and `x-forwarded-for`,
 * `x-forwarded-proto`, `x-forwarded-host` (the client address as Forge determined it, websession.clientIp,
 * and this server's public origin, websession.appOrigin), so the Desk API can rate-limit sign-in per address
 * and check Origin. Not sent: authorization, host, connection and other hop-by-hop headers, accept-encoding
 * from the browser, x-forge-remote, any client-supplied x-forwarded-*, referer, range.
 */
export const REQUEST_HEADERS = ["accept", "accept-language", "cache-control", "content-type", "if-match", "if-none-match", "last-event-id", "origin", "user-agent", "x-forge-csrf"] as const;

/**
 * Response headers copied from the Desk API. Also sent: `set-cookie` (the Office cookie only),
 * `content-length` (unless the body arrived encoded and was decoded on the way), `location` (only a path under
 * /api/, rewritten to /office/api/; any other target is dropped). Always set by Forge:
 * `x-content-type-options: nosniff`, a `content-security-policy` that lets nothing on this origin run from an
 * API response (`default-src 'none'; frame-ancestors 'none'; sandbox`), `cache-control: no-store` when the Desk
 * API set none, and `x-accel-buffering: no` on event streams. Not sent: content-encoding, transfer-encoding,
 * connection, clear-site-data (it would wipe Forge's own storage on the shared origin), service-worker-allowed,
 * access-control-*, strict-transport-security, server, and anything else not listed.
 */
export const RESPONSE_HEADERS = ["cache-control", "content-disposition", "content-language", "content-type", "etag", "expires", "last-modified", "retry-after", "vary"] as const;

/**
 * `headersMs`: how long the Desk API may take to start answering once the request (and its body) has been
 * sent; a response already streaming has no time limit (an event stream stays open). `lingerMs`: how long the
 * rest of an oversized upload is read and discarded so its 413 arrives. Mutable for tests.
 */
export const OFFICE_TIMEOUTS = { headersMs: 60_000, lingerMs: 30_000 };

const API_RESPONSE_CSP = "default-src 'none'; frame-ancestors 'none'; sandbox";
const PREFIX = "/office/api/";
// unreserved characters and a few sub-delimiters; no '%', '\', ';' or empty segments
const SEGMENT = /^[A-Za-z0-9._~:@!$&'()*+,=-]+$/;
const MAX_PATH = 2048;
const MAX_QUERY = 8192;

class TooLarge extends Error {}

/** The Desk API path for a gateway path, or null when it is not a plain path under /office/api/. */
export function upstreamPath(pathname: string): string | null {
  if (!pathname.startsWith(PREFIX) || pathname.length > MAX_PATH) return null;
  const rest = pathname.slice(PREFIX.length);
  if (!rest) return null;
  for (const seg of rest.split("/")) {
    if (!SEGMENT.test(seg) || /^\.+$/.test(seg)) return null;
  }
  return `/api/${rest}`;
}

/** The upload cap in bytes (OFFICE_MAX_UPLOAD_MB, default 100). */
export function maxUploadBytes(ctx: Ctx): number {
  const mb = Number(ctx.env.OFFICE_MAX_UPLOAD_MB ?? "");
  return Math.floor((Number.isFinite(mb) && mb > 0 ? mb : 100) * 1024 * 1024);
}

function deskBase(ctx: Ctx): URL | null {
  if (!ctx.env.DESK_URL) return null;
  try {
    const u = new URL(ctx.env.DESK_URL);
    if ((u.protocol !== "http:" && u.protocol !== "https:") || u.username || u.password || u.search || u.hash) return null;
    return u;
  } catch {
    return null;
  }
}

/** FORGE_PUBLIC_URL as an http(s) origin, or null (Office is then refused). */
function publicOrigin(ctx: Ctx): URL | null {
  if (!ctx.env.PUBLIC_URL) return null;
  try {
    const u = new URL(ctx.env.PUBLIC_URL);
    return u.protocol === "http:" || u.protocol === "https:" ? new URL(u.origin) : null;
  } catch {
    return null;
  }
}

/** Only the Office cookie, from however many Cookie headers the browser sent. */
function officeCookie(header: string | null): string | null {
  if (!header) return null;
  for (const part of header.split(";")) {
    const i = part.indexOf("=");
    if (i > 0 && part.slice(0, i).trim() === OFFICE_COOKIE) {
      const value = part.slice(i + 1).trim();
      // cookie-octets only (RFC 6265), so nothing else can ride along
      return /^[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]{1,4096}$/.test(value) ? `${OFFICE_COOKIE}=${value}` : null;
    }
  }
  return null;
}

function setCookieName(line: string): string {
  const i = line.indexOf("=");
  return i > 0 ? line.slice(0, i).trim() : "";
}

/**
 * After an upload goes over the cap, the rest of the browser's body is read and thrown away for a while
 * ("lingering close", as nginx does), so the 413 reaches the browser: closing a connection the client is still
 * writing to resets it, and the reset can overtake the answer. Bounded by time and by bytes (the cap again);
 * past either, the connection is dropped.
 */
function discardRest(reader: ReadableStreamDefaultReader<Uint8Array>, maxBytes: number): void {
  const until = Date.now() + OFFICE_TIMEOUTS.lingerMs;
  let left = maxBytes;
  const stop = setTimeout(() => void reader.cancel().catch(() => undefined), OFFICE_TIMEOUTS.lingerMs);
  void (async () => {
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        left -= value.byteLength;
        if (left < 0 || Date.now() > until) {
          await reader.cancel();
          break;
        }
      }
    } catch {
      // the client went away, or the cancel above
    } finally {
      clearTimeout(stop);
    }
  })();
}

/**
 * The request body, counted as it passes. Over the cap the stream errors before the chunk that crosses it is
 * handed on, so the Desk API never receives more than the cap; the rest of the browser's body is discarded
 * (discardRest).
 */
function cappedBody(body: ReadableStream<Uint8Array>, max: number, state: { tooLarge: boolean }, onEnd: () => void): ReadableStream<Uint8Array> {
  const reader = body.getReader();
  let size = 0;
  return new ReadableStream<Uint8Array>(
    {
      async pull(controller) {
        let next: Awaited<ReturnType<typeof reader.read>>;
        try {
          next = await reader.read();
        } catch (e) {
          controller.error(e);
          return;
        }
        if (next.done) {
          onEnd();
          controller.close();
          return;
        }
        size += next.value.byteLength;
        if (size > max) {
          state.tooLarge = true;
          controller.error(new TooLarge("upload too large"));
          discardRest(reader, max);
          return;
        }
        controller.enqueue(next.value);
      },
      cancel(reason) {
        reader.cancel(reason).catch(() => undefined);
      },
    },
    { highWaterMark: 0 },
  );
}

function rewriteLocation(loc: string, base: URL, basePath: string): string | null {
  let target: URL;
  try {
    target = new URL(loc, base);
  } catch {
    return null;
  }
  if (target.origin !== base.origin) return null;
  const path = basePath && target.pathname.startsWith(basePath) ? target.pathname.slice(basePath.length) : target.pathname;
  if (!path.startsWith("/api/")) return null;
  const mapped = `/office${path}`;
  return upstreamPath(mapped) ? `${mapped}${target.search}` : null;
}

/** `close`: for a declared length over the cap, where nothing of the body is read (so nothing is drained either). */
const tooLargeResponse = (max: number, close = false) => json({ error: `upload too large (at most ${Math.round(max / (1024 * 1024))} MB)` }, 413, close ? { connection: "close" } : {});
const unreachable = () => json({ error: "the Office service is not answering" }, 502);
const tooSlow = () => json({ error: "the Office service took too long to answer" }, 504);

export async function proxyOffice(ctx: Ctx, req: Request, url: URL): Promise<Response> {
  const base = deskBase(ctx);
  if (!base) return json({ error: "Office is not set up on this server" }, 503);
  const path = upstreamPath(url.pathname);
  if (!path || url.search.length > MAX_QUERY) return json({ error: "invalid path" }, 400);
  const basePath = base.pathname.replace(/\/+$/, "");
  const target = new URL(`${base.origin}${basePath}${path}${url.search}`);
  // belt and braces: nothing in the path may have been reinterpreted on the way into a URL
  if (target.origin !== base.origin || target.pathname !== `${basePath}${path}`) return json({ error: "invalid path" }, 400);

  const max = maxUploadBytes(ctx);
  const headers = new Headers();
  for (const h of REQUEST_HEADERS) {
    const v = req.headers.get(h);
    if (v !== null) headers.set(h, v);
  }
  const cookie = officeCookie(req.headers.get("cookie"));
  if (cookie) headers.set("cookie", cookie);
  headers.set("accept-encoding", "identity");
  headers.set("x-forwarded-for", clientIp(req));
  // The public origin comes only from FORGE_PUBLIC_URL: without it, appOrigin would trust a client's
  // X-Forwarded-Host, and the Desk API checks Origin against what we send here. Office fails closed.
  const origin = publicOrigin(ctx);
  if (!origin) return json({ error: "the Office service is not configured" }, 503);
  headers.set("x-forwarded-proto", origin.protocol.replace(":", ""));
  headers.set("x-forwarded-host", origin.host);

  const hasBody = req.method !== "GET" && req.method !== "HEAD" && req.body !== null;
  const declared = req.headers.get("content-length");
  if (declared !== null && hasBody) {
    if (!/^\d{1,15}$/.test(declared)) return json({ error: "invalid content-length" }, 400);
    if (Number(declared) > max) return tooLargeResponse(max, true);
    headers.set("content-length", declared);
  }

  const timeout = new AbortController();
  let timer: NodeJS.Timeout | undefined;
  let timedOut = false;
  let answered = false; // a body that ends after the Desk API has answered must not start the clock on its stream
  const startClock = () => {
    if (timer || answered) return;
    timer = setTimeout(() => {
      timedOut = true;
      timeout.abort();
    }, OFFICE_TIMEOUTS.headersMs);
  };
  const state = { tooLarge: false };
  const body = hasBody ? cappedBody(req.body!, max, state, startClock) : undefined;
  if (!body) startClock();

  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: req.method,
      headers,
      body,
      redirect: "manual",
      signal: AbortSignal.any([req.signal, timeout.signal]),
      duplex: "half",
    } as RequestInit);
  } catch {
    if (state.tooLarge) return tooLargeResponse(max);
    if (timedOut) return tooSlow();
    return unreachable();
  } finally {
    answered = true;
    clearTimeout(timer);
  }
  // the upload went over the cap after the Desk API had already answered: its answer stands, the rest is not sent

  const out = new Headers();
  for (const h of RESPONSE_HEADERS) {
    const v = upstream.headers.get(h);
    if (v !== null) out.set(h, v);
  }
  // fetch decodes a compressed body, so its length no longer holds; identity bodies keep theirs
  const length = upstream.headers.get("content-length");
  if (!upstream.headers.get("content-encoding") && length && /^\d{1,15}$/.test(length)) out.set("content-length", length);
  const loc = upstream.headers.get("location");
  if (loc) {
    const mapped = rewriteLocation(loc, base, basePath);
    if (mapped) out.set("location", mapped);
  }
  for (const line of upstream.headers.getSetCookie()) if (setCookieName(line) === OFFICE_COOKIE) out.append("set-cookie", line);
  if (!out.has("cache-control")) out.set("cache-control", "no-store");
  out.set("x-content-type-options", "nosniff");
  out.set("content-security-policy", API_RESPONSE_CSP);
  if ((out.get("content-type") ?? "").toLowerCase().startsWith("text/event-stream")) out.set("x-accel-buffering", "no");

  const noBody = req.method === "HEAD" || [204, 205, 304].includes(upstream.status);
  if (noBody) await upstream.body?.cancel().catch(() => undefined);
  return new Response(noBody ? null : upstream.body, { status: upstream.status, statusText: upstream.statusText, headers: out });
}
