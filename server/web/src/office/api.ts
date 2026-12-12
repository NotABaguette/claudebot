// Every call from the Office area to the Desk API. The browser reaches it as /office/api/v1/... on the app's own
// origin; Forge forwards those requests to the Desk API without reading or adding credentials (plan R4.3, F12).
// The Office session is the HttpOnly cookie __Host-office_session set by POST /auth/login: this code never sees
// it. Every write carries x-forge-csrf (the contract refuses a write without it). Forge's operator token is
// never used here: Office calls go only through officeApi.
import type { OperationId, Reason } from "./contract.gen.ts";
import { operations } from "./contract.gen.ts";

/** Where Forge mounts the Desk API on the app's origin: the Desk API's /api/v1/x is the browser's /office/api/v1/x. */
export const OFFICE_PREFIX = "/office";

/** Fired when the Desk API answers 401 to a signed-in call: the session ended (expired, revoked, signed out elsewhere). */
export const OFFICE_UNAUTHORIZED = "office:unauthorized";

/** Error body of every non-2xx Desk API response (ApiError in office/contracts/openapi.yaml). */
export interface ApiErrorBody {
  code: string;
  message: string;
  reasons?: Reason[];
  request_id?: string | null;
}

export class OfficeApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly reasons: Reason[];
  /** Seconds to wait before trying again (from Retry-After on 429 and 503), when the server said. */
  readonly retryAfter: number | null;
  constructor(status: number, body: Partial<ApiErrorBody>, retryAfter: number | null) {
    super(body.message || `HTTP ${status}`);
    this.status = status;
    this.code = body.code || "http_error";
    this.reasons = body.reasons ?? [];
    this.retryAfter = retryAfter;
  }
  /** True when a reason (or the error code) is this machine code, e.g. rate_limited or authentication_failed. */
  has(code: string): boolean {
    return this.code === code || this.reasons.some((r) => r.code === code);
  }
}

/** Retry-After as seconds: either delta-seconds or an HTTP date. */
export function parseRetryAfter(v: string | null, now = Date.now()): number | null {
  if (!v) return null;
  const t = v.trim();
  if (/^\d+$/.test(t)) return Number(t);
  const at = Date.parse(t);
  return Number.isNaN(at) ? null : Math.max(0, Math.ceil((at - now) / 1000));
}

/**
 * The browser URL of a Desk API path (/api/v1/...) on this origin. Only a plain absolute path is accepted (no scheme, host,
 * protocol-relative `//` or backslash), so no caller can send a request, or the session cookie, anywhere else.
 */
export function officeUrl(path: string): string {
  if (!/^\/api\/v1(\/|$|\?)/.test(path) || path.includes("\\") || /[\u0000-\u001f]/.test(path)) throw new Error(`not a Desk API path: ${path}`);
  return OFFICE_PREFIX + path;
}

/** Fill `{name}` placeholders of an operation's path; each value is URL-encoded. */
export function opPath(id: OperationId, params: Record<string, string | number> = {}, query?: Record<string, string | number | undefined | null>): string {
  const path = operations[id].path.replace(/\{([a-z_]+)\}/g, (_, k: string) => {
    if (!(k in params)) throw new Error(`${id}: missing path parameter ${k}`);
    return encodeURIComponent(String(params[k]));
  });
  const qs = query ? new URLSearchParams(Object.entries(query).filter((e): e is [string, string | number] => e[1] != null).map(([k, v]) => [k, String(v)])).toString() : "";
  return qs ? `${path}?${qs}` : path;
}

const WRITE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export interface CallOptions {
  signal?: AbortSignal;
  headers?: Record<string, string>;
  /** Do not announce a 401 as a lost session (sign-in itself, and the first "who am I"). */
  quiet401?: boolean;
}

export async function officeApi<T = unknown>(method: string, path: string, body?: unknown, opts: CallOptions = {}): Promise<T> {
  const m = method.toUpperCase();
  const headers: Record<string, string> = { accept: "application/json", ...opts.headers };
  if (WRITE.has(m)) headers["x-forge-csrf"] = "1";
  if (body !== undefined) headers["content-type"] = "application/json";
  const res = await fetch(officeUrl(path), {
    method: m,
    credentials: "same-origin",
    redirect: "error",
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: opts.signal,
  });
  if (res.status === 401 && !opts.quiet401) window.dispatchEvent(new Event(OFFICE_UNAUTHORIZED));
  if (res.status === 204) return undefined as T;
  const type = res.headers.get("content-type") ?? "";
  const data: unknown = type.includes("json") ? await res.json().catch(() => ({})) : await res.text();
  if (!res.ok) throw new OfficeApiError(res.status, typeof data === "object" && data ? (data as Partial<ApiErrorBody>) : {}, parseRetryAfter(res.headers.get("retry-after")));
  return data as T;
}

/** Call an operation of the contract by its operationId. */
export function call<T = unknown>(id: OperationId, params?: Record<string, string | number>, body?: unknown, opts?: CallOptions & { query?: Record<string, string | number | undefined | null> }): Promise<T> {
  return officeApi<T>(operations[id].method, opPath(id, params, opts?.query), body, opts);
}
