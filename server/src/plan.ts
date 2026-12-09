import { audit } from "./audit.ts";
import type { Ctx } from "./context.ts";
import { addFeed, kvGet, kvSet, newId } from "./db.ts";
import { nowIso } from "./http.ts";

/**
 * Plan first, then the API. Background work (runs, loops, schedules, heartbeats, triggers) runs Claude Code on
 * the user's Claude plan while it has usage left. When the plan says no, the run carries on with the API key
 * from where it stopped, and later runs go straight to the API key until the plan resets.
 *
 * Chat replies and the team builder call the Messages API from the server, which a plan token can't do, so they
 * always use the API key.
 */

const KEY = "plan.limited_until";
/** When the plan doesn't say when it resets, look again after this long. */
const DEFAULT_PAUSE_MS = 60 * 60 * 1000;

export interface PlanStatus {
  subscription: boolean;
  hasKey: boolean;
  /** ISO time the plan's usage limit resets, while it is in force. */
  limitedUntil: string | null;
  /** What background runs use right now. */
  using: "plan" | "api" | "none";
}

const hasKey = (ctx: Ctx) => !!ctx.env.ANTHROPIC_API_KEY;

async function limitedUntil(ctx: Ctx): Promise<number> {
  const v = Number(await kvGet(ctx.db, KEY));
  return Number.isFinite(v) && v > Date.now() ? v : 0;
}

export async function planStatus(ctx: Ctx): Promise<PlanStatus> {
  const sub = !!ctx.env.CLAUDE_CODE_OAUTH_TOKEN;
  const until = sub ? await limitedUntil(ctx) : 0;
  const using = sub && (!until || !hasKey(ctx)) ? "plan" : hasKey(ctx) ? "api" : "none";
  return { subscription: sub, hasKey: hasKey(ctx), limitedUntil: until ? new Date(until).toISOString() : null, using };
}

/** The plan token to run with now, or undefined to use the API key through the gateway. */
export async function planToken(ctx: Ctx): Promise<string | undefined> {
  const token = ctx.env.CLAUDE_CODE_OAUTH_TOKEN;
  if (!token) return undefined;
  if (!hasKey(ctx)) return token; // nothing to fall back to: the plan's own error is the honest answer
  return (await limitedUntil(ctx)) ? undefined : token;
}

/** The plan ran out. Remember until when, and tell the user once. */
export async function markPlanLimited(ctx: Ctx, resetsAt: number | undefined, detail: string): Promise<void> {
  const until = resetsAt && resetsAt > Date.now() ? resetsAt : Date.now() + DEFAULT_PAUSE_MS;
  const was = await limitedUntil(ctx);
  await kvSet(ctx.db, KEY, String(until));
  if (was) return;
  await audit(ctx.db, { actor: "system", action: "plan.limited", target: "subscription", detail: { until: new Date(until).toISOString(), why: detail.slice(0, 200) } });
  const when = new Date(until).toUTCString().replace(":00 GMT", " UTC");
  const text = hasKey(ctx)
    ? `Your Claude plan's usage limit was reached. Background work continues on your API key until it resets (${when}).`
    : `Your Claude plan's usage limit was reached. Background work pauses until it resets (${when}); add an API key in Settings to keep going.`;
  await addFeed(ctx.db, null, "notice", { id: newId("plan"), text, at: nowIso() });
}

export async function clearPlanLimit(ctx: Ctx): Promise<void> {
  await kvSet(ctx.db, KEY, "");
}

/** Reset times from Claude Code arrive in seconds; accept milliseconds too. */
export function resetMs(v: unknown): number | undefined {
  const n = Number(v);
  if (!Number.isFinite(n) || n <= 0) return undefined;
  return n < 1e12 ? n * 1000 : n;
}

/** A plan usage limit, as Claude Code words it in a result or error. */
export function isPlanLimitText(text: string): { resetsAt?: number } | null {
  const piped = /usage limit reached\|(\d{9,13})/i.exec(text);
  if (piped) return { resetsAt: resetMs(piped[1]) };
  if (/(usage limit|hit your limit|limit reached|out of (extra )?usage|5-hour limit|weekly limit)/i.test(text)) return {};
  return null;
}
