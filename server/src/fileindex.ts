import type { Ctx } from "./context.ts";
import { indexEmbedding, setIndexEmbedding } from "./custommodels.ts";
import { HttpError } from "./http.ts";
import { deskKey } from "./integrity.ts";
import { deskHeaders } from "./officedesk.ts";

/**
 * The Nextcloud file index (docs/MEMORY.md) seen from Forge. The index itself lives in the Desk
 * (office/desk/desk/index): Forge drives it. Every FORGE_INDEX_INTERVAL_MIN minutes (default 15, 0 = off) it
 * asks the Desk to refresh, with the Nextcloud account and, when one is chosen, the embedding model in the
 * call's headers (deskHeaders: opened from the vault per call, never stored by the Desk). A refresh re-reads
 * only files whose ETag or mtime changed, at most INDEX_BATCH per call; Forge repeats while files are pending.
 * Bots query it through the Desk's office_search tool (content hits with citations).
 */

export const INDEX_BATCH = 200;
export const INDEX_ROUNDS = 10;

async function desk(ctx: Ctx, method: "GET" | "POST", path: string, body?: unknown): Promise<any> {
  if (!ctx.env.DESK_URL) throw new HttpError(409, "Office is not set up on this server: set FORGE_DESK_URL");
  const url = new URL(path, ctx.env.DESK_URL);
  const headers: Record<string, string> = { authorization: `Bearer ${await deskKey(ctx)}`, accept: "application/json", ...deskHeaders(ctx.env, url, "forge:indexer") };
  if (body !== undefined) headers["content-type"] = "application/json";
  const r = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), redirect: "manual", signal: AbortSignal.timeout(600_000) }).catch(() => null);
  if (!r) throw new HttpError(502, "the Desk didn't answer; is the desk-api service running?");
  const j = (await r.json().catch(() => ({}))) as Record<string, unknown>;
  if (!r.ok) throw new HttpError(r.status === 401 ? 502 : r.status, String(j.error ?? `the Desk answered ${r.status}`));
  return j;
}

export interface IndexView {
  configured: boolean;
  intervalMin: number;
  embeddingModel: string | null;
  status: Record<string, unknown> | null;
  error?: string;
}

export const intervalMin = (ctx: Ctx): number => {
  const n = Number(ctx.env.INDEX_INTERVAL_MIN ?? 15);
  return Number.isFinite(n) && n >= 0 ? n : 15;
};

export async function indexStatus(ctx: Ctx): Promise<IndexView> {
  const base = { configured: !!ctx.env.DESK_URL, intervalMin: intervalMin(ctx), embeddingModel: indexEmbedding(ctx.env)?.model ?? null };
  if (!ctx.env.DESK_URL) return { ...base, status: null };
  try {
    return { ...base, status: await desk(ctx, "GET", "/api/v1/index/status") };
  } catch (e) {
    return { ...base, status: null, error: (e as Error).message };
  }
}

let running: Promise<unknown> | null = null;

/** Refresh until nothing is pending (or INDEX_ROUNDS calls); one refresh at a time. */
export async function refreshIndex(ctx: Ctx, rounds = INDEX_ROUNDS): Promise<Record<string, unknown>> {
  if (running) return { busy: true };
  const work = (async () => {
    const total: Record<string, number> = { indexed: 0, removed: 0, errors: 0, embedded: 0 };
    let last: Record<string, unknown> = {};
    for (let i = 0; i < rounds; i++) {
      last = await desk(ctx, "POST", "/api/v1/index/refresh", { max_files: INDEX_BATCH });
      for (const k of Object.keys(total)) total[k] += Number(last[k] ?? 0);
      if (last.busy || last.complete || !Number(last.pending)) break;
    }
    return { ...last, ...total };
  })();
  running = work;
  try {
    return await work;
  } finally {
    running = null;
  }
}

export async function chooseIndexEmbedding(ctx: Ctx, modelId: string | null): Promise<IndexView> {
  await setIndexEmbedding(ctx, modelId);
  return indexStatus(ctx);
}

/** The background indexer; returns its stop function. */
export function startFileIndexer(ctx: Ctx): () => void {
  const every = intervalMin(ctx);
  if (!ctx.env.DESK_URL || !every) return () => {};
  const tick = () => void refreshIndex(ctx).catch(() => {});
  const first = setTimeout(tick, 60_000);
  const t = setInterval(tick, every * 60_000);
  first.unref?.();
  t.unref?.();
  return () => {
    clearTimeout(first);
    clearInterval(t);
  };
}
