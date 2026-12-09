import { audit } from "./audit.ts";
import type { Env } from "./env.ts";
import { knownSecretValues } from "./secrets.ts";

/**
 * Keep credentials out of what the model provider sees. Every model call the server makes or forwards
 * (meter.ts) passes through here: stored secret values and common key formats are replaced with [redacted]
 * in system prompts, messages and tool inputs and results. Thinking blocks are left alone (they are signed).
 */

export const REDACTED = "[redacted]";

/** Key formats worth catching even when they were never stored in Forge. */
const PATTERNS: RegExp[] = [
  /\bsk-ant-[A-Za-z0-9_-]{20,}/g, // Anthropic
  /\bsk-(proj-)?[A-Za-z0-9_-]{32,}/g, // OpenAI-style
  /\bgh[pousr]_[A-Za-z0-9]{30,}/g, // GitHub tokens
  /\bgithub_pat_[A-Za-z0-9_]{40,}/g,
  /\bglpat-[A-Za-z0-9_-]{20,}/g, // GitLab
  /\bxox[abprs]-[A-Za-z0-9-]{10,}/g, // Slack
  /\bAKIA[0-9A-Z]{16}\b/g, // AWS access key id
  /\bAIza[0-9A-Za-z_-]{35}\b/g, // Google API key
  /\b\d{8,10}:AA[A-Za-z0-9_-]{30,}/g, // Telegram bot token
  /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----/g,
];

/** Replace secrets in one string. */
export function redactText(text: string, values: string[]): { text: string; count: number } {
  let count = 0;
  let out = text;
  for (const v of values) {
    if (!out.includes(v)) continue;
    const parts = out.split(v);
    count += parts.length - 1;
    out = parts.join(REDACTED);
  }
  for (const re of PATTERNS) {
    out = out.replace(re, () => {
      count++;
      return REDACTED;
    });
  }
  return { text: out, count };
}

const SKIP_BLOCKS = new Set(["thinking", "redacted_thinking", "image", "document"]);

function walk(node: unknown, values: string[], tally: { n: number }): unknown {
  if (typeof node === "string") {
    const r = redactText(node, values);
    tally.n += r.count;
    return r.text;
  }
  if (Array.isArray(node)) return node.map((x) => walk(x, values, tally));
  if (node && typeof node === "object") {
    const o = node as Record<string, unknown>;
    if (typeof o.type === "string" && SKIP_BLOCKS.has(o.type)) return o;
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(o)) out[k] = k === "signature" || k === "data" ? v : walk(v, values, tally);
    return out;
  }
  return node;
}

/** A quick check before parsing: does the raw body contain anything to redact? */
function mightContain(raw: string, values: string[]): boolean {
  if (values.some((v) => raw.includes(v) || raw.includes(JSON.stringify(v).slice(1, -1)))) return true;
  return PATTERNS.some((re) => {
    re.lastIndex = 0;
    const hit = re.test(raw);
    re.lastIndex = 0;
    return hit;
  });
}

/** Redact a Messages API request body (JSON text). Only system, messages and tools are touched. */
export function redactRequest(raw: string, values: string[]): { body: string; count: number } {
  if (!mightContain(raw, values)) return { body: raw, count: 0 };
  let parsed: Record<string, unknown>;
  try {
    parsed = JSON.parse(raw) as Record<string, unknown>;
  } catch {
    return { body: raw, count: 0 };
  }
  const tally = { n: 0 };
  for (const k of ["system", "messages"]) if (parsed[k] !== undefined) parsed[k] = walk(parsed[k], values, tally);
  if (!tally.n) return { body: raw, count: 0 };
  return { body: JSON.stringify(parsed), count: tally.n };
}

const lastLogged = new Map<string, number>();

/** Redact a model request; log it to the audit trail (at most once per run or source every 10 minutes). */
export async function redactModelBody(env: Env, raw: string, tag: { source: string; runId?: string; chatId?: string }): Promise<string> {
  const values = await knownSecretValues(env);
  const { body, count } = redactRequest(raw, values);
  if (count) {
    const key = tag.runId ?? tag.source;
    if (Date.now() - (lastLogged.get(key) ?? 0) > 10 * 60_000) {
      lastLogged.set(key, Date.now());
      if (lastLogged.size > 5000) lastLogged.clear();
      await audit(env.DB, { actor: "gateway", action: "redact", target: tag.source, detail: { count, chat: tag.chatId }, runId: tag.runId });
    }
  }
  return body;
}
