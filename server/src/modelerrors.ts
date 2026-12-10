import { redactText } from "./redact.ts";

/**
 * Failed model calls. A router (OpenRouter and the like) answers a request its model host rejected with its own
 * wrapper, "Provider returned error", and puts the host's reason in a side field the SDK never shows. Here the
 * reason is pulled out and put into the error's message, so the chat's ⚠️ line says what went wrong; the failure
 * is logged on one line and the newest are kept for GET /logs/model-errors.
 *
 * Nothing of the conversation is kept: only which call failed, how big its request was, and what the host said
 * (cut short, secrets removed, and never the "flagged input" a moderation refusal echoes back).
 */

export interface ModelErrorLog {
  at: string;
  status: number;
  /** chat, run, loop, server ... */
  source: string;
  chatId?: string;
  botId?: string;
  runId?: string;
  /** The model name the provider was asked for. */
  model: string;
  /** The provider's host name. */
  host: string;
  /** The model host behind a router, when the router names it. */
  upstream?: string;
  reason: string;
  /** Size of the request sent, in characters (about 4 per token). */
  requestChars: number;
  messages: number;
}

const KEEP = 50;
export const REASON_CHARS = 300;
const kept: ModelErrorLog[] = [];

/** Newest first. */
export function recentModelErrors(): ModelErrorLog[] {
  return [...kept].reverse();
}

/** Tests. */
export function clearModelErrors(): void {
  kept.length = 0;
}

const flat = (s: string) => s.replace(/\s+/g, " ").trim();
const str = (v: unknown): string => (typeof v === "string" ? v : "");

function messageOf(j: unknown): string {
  if (!j || typeof j !== "object") return typeof j === "string" ? j : "";
  const o = j as Record<string, unknown>;
  const e = o.error;
  if (typeof e === "string") return e;
  if (e && typeof e === "object") return str((e as Record<string, unknown>).message);
  return str(o.message) || str(o.detail);
}

/** What a host said, from an error body: its message, the host behind a router, and that host's own words. */
export function errorReason(body: string): { message: string; upstream?: string; detail?: string } {
  let j: unknown;
  try {
    j = JSON.parse(body);
  } catch {
    return { message: flat(body.replace(/<[^>]*>/g, " ")).slice(0, REASON_CHARS) || "(no error text)" };
  }
  const message = flat(messageOf(j)) || "(no error text)";
  const err = (j as { error?: unknown } | null)?.error;
  const meta = (err && typeof err === "object" ? (err as { metadata?: unknown }).metadata : undefined) as Record<string, unknown> | undefined;
  if (!meta || typeof meta !== "object") return { message };
  const upstream = flat(str(meta.provider_name)) || undefined;
  let detail = "";
  if (typeof meta.raw === "string") {
    try {
      detail = messageOf(JSON.parse(meta.raw)) || meta.raw;
    } catch {
      detail = meta.raw;
    }
  } else if (meta.raw && typeof meta.raw === "object") {
    detail = messageOf(meta.raw) || JSON.stringify(meta.raw);
  }
  // a moderation refusal: its reasons, never the flagged input it quotes back
  if (!detail && Array.isArray(meta.reasons)) detail = `refused by moderation (${meta.reasons.filter((r) => typeof r === "string").join(", ")})`;
  detail = flat(detail);
  return { message, ...(upstream ? { upstream } : {}), ...(detail && detail !== message ? { detail } : {}) };
}

/** The line shown in the chat: the host's words after a router's wrapper. */
export function shownReason(r: { message: string; upstream?: string; detail?: string }): string {
  if (!r.detail) return (r.upstream ? `${r.message} (from ${r.upstream})` : r.message).slice(0, REASON_CHARS);
  const lead = /[.!?]$/.test(r.message) ? r.message : `${r.message}.`;
  return `${lead} ${r.upstream ?? "The model host"} says: ${r.detail}`.slice(0, REASON_CHARS);
}

const errorType = (status: number) =>
  status === 401 ? "authentication_error" : status === 403 ? "permission_error" : status === 404 ? "not_found_error" : status === 429 ? "rate_limit_error" : status >= 500 ? "api_error" : "invalid_request_error";

export interface FailedCall {
  tag: { source: string; chatId?: string; botId?: string; runId?: string };
  model: string;
  host: string;
  /** The request as sent. Only its size is kept. */
  body?: string;
  /** Values that must never be logged (the API key and the other secrets the server knows). */
  secrets: string[];
}

function keep(entry: ModelErrorLog): void {
  kept.push(entry);
  if (kept.length > KEEP) kept.shift();
  const t = entry;
  console.warn(
    `model call failed: ${t.status || "no answer"} from ${t.host}${t.upstream ? ` (${t.upstream})` : ""}, model ${t.model || "?"}, ${t.source}` +
      `${t.chatId ? ` chat ${t.chatId}` : ""}${t.botId ? ` bot ${t.botId}` : ""}${t.runId ? ` run ${t.runId}` : ""}` +
      `, request ${t.requestChars} chars (~${Math.round(t.requestChars / 4)} tokens) in ${t.messages} messages: ${t.reason}`,
  );
}

function entryOf(status: number, reason: string, call: FailedCall, upstream?: string): ModelErrorLog {
  let messages = 0;
  try {
    const b = JSON.parse(call.body ?? "{}") as { messages?: unknown };
    if (Array.isArray(b.messages)) messages = b.messages.length;
  } catch {
    // not JSON: the size is still telling
  }
  const ids = Object.fromEntries((["chatId", "botId", "runId"] as const).filter((k) => call.tag[k]).map((k) => [k, call.tag[k]]));
  return { at: new Date().toISOString(), status, source: call.tag.source, ...ids, model: call.model, host: call.host, ...(upstream ? { upstream } : {}), reason, requestChars: call.body?.length ?? 0, messages };
}

const clean = (s: string, secrets: string[]) => redactText(s, secrets.filter((v) => v && v.length >= 8)).text;

/** A failed provider response -> the same failure with the host's reason in its message. It is logged and kept. */
export async function explainFailure(res: Response, call: FailedCall): Promise<{ response: Response; logged: ModelErrorLog }> {
  const text = await res.text().catch(() => "");
  const r = errorReason(text);
  const reason = clean(shownReason(r), call.secrets);
  const logged = entryOf(res.status, reason, call, r.upstream ? clean(r.upstream, call.secrets) : undefined);
  keep(logged);
  let out: string;
  try {
    const j = JSON.parse(text) as { error?: unknown };
    if (j && typeof j.error === "object" && j.error) {
      (j.error as Record<string, unknown>).message = reason;
      out = JSON.stringify(j);
    } else out = JSON.stringify({ type: "error", error: { type: errorType(res.status), message: reason } });
  } catch {
    out = JSON.stringify({ type: "error", error: { type: errorType(res.status), message: reason } });
  }
  out = clean(out, call.secrets);
  const headers = new Headers(res.headers);
  // the body was read (and decoded): what is sent on is plain JSON of a new length
  for (const h of ["content-length", "content-encoding", "transfer-encoding"]) headers.delete(h);
  headers.set("content-type", "application/json");
  return { response: new Response(out, { status: res.status, statusText: res.statusText, headers }), logged };
}

/**
 * A host shutting this traffic out (an account or its requests restricted for policy reasons), as opposed to
 * refusing one request: sending more only adds to the count against it.
 */
export function isAccessBlock(status: number, reason: string): boolean {
  return status === 403 && /access (has been |was |is )?(restricted|revoked|suspended|disabled|blocked)|repeated (policy )?violations|account (has been |was |is )?(suspended|banned|disabled|blocked|restricted)/i.test(reason);
}

/** A call that got no answer at all (the host unreachable, a timeout). Stops by the user aren't failures. */
export function noteUnreachable(e: unknown, call: FailedCall): void {
  const err = e as { name?: string; message?: string; cause?: { code?: string; message?: string } };
  if (err?.name === "AbortError") return;
  const why = flat([err?.message, err?.cause?.code ?? err?.cause?.message].filter(Boolean).join(": ")) || "no answer";
  keep(entryOf(0, clean(why, call.secrets).slice(0, REASON_CHARS), call));
}
