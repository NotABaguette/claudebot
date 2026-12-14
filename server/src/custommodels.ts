import type { Ctx } from "./context.ts";
import type { Env } from "./env.ts";
import { type Provider, checkProviderUrl, tierOf } from "./gateway.ts";
import { HttpError, bad, nowIso } from "./http.ts";
import type { Mode } from "./models.ts";
import { vaultOf } from "./vault.ts";
import { kvGet, kvSet } from "./db.ts";

/**
 * Custom models: any OpenAI- or Anthropic-compatible endpoint (base URL, model id, key sealed in the vault), tested
 * from Settings, and assigned per team to roles. fast, build and deep route that team's model calls (meter.ts ->
 * gateway.ts callProvider with this provider); verifier and embedding are read by what needs them (the verify
 * run, the Desk's index). A team with no assignment uses the server's provider as before.
 */

export const MODEL_ROLES = ["fast", "build", "deep", "verifier", "embedding"] as const;
export type ModelRole = (typeof MODEL_ROLES)[number];

export interface CustomModelView {
  id: string;
  name: string;
  kind: "openai" | "anthropic";
  baseUrl: string;
  model: string;
  hasKey: boolean;
  createdAt: string;
  test: { at: string; ok: boolean; note: string } | null;
}
interface Row {
  id: string;
  name: string;
  kind: "openai" | "anthropic";
  base_url: string;
  model: string;
  key_enc: string | null;
  created_at: string;
  tested_at: string | null;
  test_ok: number | null;
  test_note: string | null;
}

const view = (r: Row): CustomModelView => ({
  id: r.id,
  name: r.name,
  kind: r.kind,
  baseUrl: r.base_url,
  model: r.model,
  hasKey: !!r.key_enc,
  createdAt: r.created_at,
  test: r.tested_at ? { at: r.tested_at, ok: !!r.test_ok, note: r.test_note ?? "" } : null,
});

// The routing table, kept in memory so a model call never waits on the database (refreshed on every change).
let rows = new Map<string, Row>();
let routes = new Map<string, string>(); // chatId:role -> model id
let indexModelId: string | null = null; // the file index's embedding model (kv INDEX_KEY)
const INDEX_KEY = "index.embedding_model";

export async function loadCustomModels(ctx: Pick<Ctx, "db">): Promise<void> {
  const r = (await ctx.db.prepare("SELECT * FROM custom_models").all<Row>()).results;
  const t = (await ctx.db.prepare("SELECT chat_id, role, model_id FROM team_models").all<{ chat_id: string; role: string; model_id: string }>()).results;
  rows = new Map(r.map((x) => [x.id, x]));
  routes = new Map(t.map((x) => [`${x.chat_id}:${x.role}`, x.model_id]));
  indexModelId = await kvGet(ctx.db, INDEX_KEY);
}

export async function listCustomModels(ctx: Ctx): Promise<CustomModelView[]> {
  await loadCustomModels(ctx);
  return [...rows.values()].sort((a, b) => a.created_at.localeCompare(b.created_at)).map(view);
}

const ID_RE = /^[a-z0-9][a-z0-9-]{1,40}$/;

export async function addCustomModel(ctx: Ctx, b: { id?: string; name?: string; kind?: string; baseUrl?: string; model?: string; apiKey?: string }): Promise<CustomModelView> {
  const kind = b.kind === "anthropic" ? "anthropic" : b.kind === "openai" ? "openai" : bad('kind is "openai" or "anthropic"');
  const name = String(b.name ?? "").trim().slice(0, 80) || bad("give it a name");
  const id = String(b.id ?? name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "")).slice(0, 41);
  if (!ID_RE.test(id)) bad("id: lowercase letters, digits and dashes");
  const model = String(b.model ?? "").trim();
  if (!model || model.length > 200 || /[\s"'\\]/.test(model)) bad("the endpoint's model id, like gpt-5.2 or qwen3-72b");
  const baseUrl = await checkProviderUrl(String(b.baseUrl ?? ""), ctx.env.ALLOW_PRIVATE_PROVIDER === "1").catch((e: Error) => bad(e.message));
  const key = String(b.apiKey ?? "").trim();
  if (/\s/.test(key) || key.length > 500) bad("invalid API key");
  if ((await ctx.db.prepare("SELECT 1 AS x FROM custom_models WHERE id = ?").bind(id).first()) !== null) bad(`a model called ${id} already exists`);
  await ctx.db
    .prepare("INSERT INTO custom_models (id, name, kind, base_url, model, key_enc, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)")
    .bind(id, name, kind, baseUrl, model, key ? vaultOf(ctx.env).seal(key) : null, nowIso())
    .run();
  await loadCustomModels(ctx);
  return view(rows.get(id)!);
}

export async function deleteCustomModel(ctx: Ctx, id: string): Promise<void> {
  await ctx.db.prepare("DELETE FROM team_models WHERE model_id = ?").bind(id).run();
  const r = await ctx.db.prepare("DELETE FROM custom_models WHERE id = ?").bind(id).run();
  if (!r.meta?.changes) throw new HttpError(404, "no such model");
  await loadCustomModels(ctx);
}

/** The gateway provider for one custom model: every tier name maps to its model id. */
export function providerFor(env: Env, r: Row): Provider {
  return { kind: r.kind, baseUrl: r.base_url, apiKey: r.key_enc ? vaultOf(env).open(r.key_enc) : "", models: { fast: r.model, build: r.model, deep: r.model } };
}

/** Connect and ask for one token; the result is kept on the model and shown in Settings. */
export async function testCustomModel(ctx: Ctx, id: string): Promise<CustomModelView> {
  await loadCustomModels(ctx);
  const r = rows.get(id) ?? (() => {
    throw new HttpError(404, "no such model");
  })();
  const p = providerFor(ctx.env, r);
  let ok = false;
  let note = "";
  try {
    const url = p.kind === "anthropic" ? `${p.baseUrl}/v1/messages` : /\/v\d+[a-z]*$/.test(p.baseUrl) ? `${p.baseUrl}/chat/completions` : `${p.baseUrl}/v1/chat/completions`;
    const headers: Record<string, string> = { "content-type": "application/json", authorization: `Bearer ${p.apiKey}` };
    if (p.kind === "anthropic") Object.assign(headers, { "x-api-key": p.apiKey, "anthropic-version": "2023-06-01" });
    const body = p.kind === "anthropic" ? { model: r.model, max_tokens: 8, messages: [{ role: "user", content: "Reply with OK." }] } : { model: r.model, max_tokens: 8, messages: [{ role: "user", content: "Reply with OK." }] };
    const res = await fetch(url, { method: "POST", headers, body: JSON.stringify(body), signal: AbortSignal.timeout(30_000), redirect: "error" });
    ok = res.ok;
    const text = (await res.text()).slice(0, 2000);
    note = res.ok ? "Connected: the model answered." : `The endpoint answered ${res.status}: ${plain(text)}`;
  } catch (e) {
    note = `Couldn't reach ${new URL(p.baseUrl).host}: ${String((e as Error).message).slice(0, 200)}`;
  }
  // never echo the key, whatever the endpoint put in its error
  if (p.apiKey) note = note.split(p.apiKey).join("[key]");
  await ctx.db.prepare("UPDATE custom_models SET tested_at = ?, test_ok = ?, test_note = ? WHERE id = ?").bind(nowIso(), ok ? 1 : 0, note.slice(0, 400), id).run();
  await loadCustomModels(ctx);
  return view(rows.get(id)!);
}

function plain(text: string): string {
  try {
    const j = JSON.parse(text) as { error?: { message?: string } | string; message?: string };
    const m = typeof j.error === "string" ? j.error : (j.error?.message ?? j.message);
    if (m) return String(m).slice(0, 200);
  } catch {
    // not JSON
  }
  return text.replace(/\s+/g, " ").slice(0, 200) || "no details";
}

export async function teamModels(ctx: Ctx, chatId: string): Promise<Partial<Record<ModelRole, string>>> {
  await loadCustomModels(ctx);
  const out: Partial<Record<ModelRole, string>> = {};
  for (const role of MODEL_ROLES) {
    const id = routes.get(`${chatId}:${role}`);
    if (id) out[role] = id;
  }
  return out;
}

/** Set a team's assignments: a role to a model id, or null to go back to the server's provider. */
export async function setTeamModels(ctx: Ctx, chatId: string, patch: Partial<Record<string, string | null>>): Promise<Partial<Record<ModelRole, string>>> {
  await loadCustomModels(ctx);
  // all or nothing: every entry is checked before any is saved
  for (const [role, id] of Object.entries(patch ?? {})) {
    if (!MODEL_ROLES.includes(role as ModelRole)) bad(`role is one of ${MODEL_ROLES.join(", ")}`);
    if (id !== null && id !== "" && !rows.has(String(id))) bad(`no model called ${id}`);
  }
  for (const [role, id] of Object.entries(patch ?? {})) {
    if (!MODEL_ROLES.includes(role as ModelRole)) bad(`role is one of ${MODEL_ROLES.join(", ")}`);
    if (id === null || id === "") {
      await ctx.db.prepare("DELETE FROM team_models WHERE chat_id = ? AND role = ?").bind(chatId, role).run();
      continue;
    }
    const r = rows.get(String(id)) ?? bad(`no model called ${id}`);
    await ctx.db.prepare("INSERT INTO team_models (chat_id, role, model_id) VALUES (?, ?, ?) ON CONFLICT(chat_id, role) DO UPDATE SET model_id = excluded.model_id").bind(chatId, role, r.id).run();
  }
  return teamModels(ctx, chatId);
}

/** The provider a team's call for this model (a tier id or a Claude model name) goes to, or null for the default. */
export function routeFor(env: Env, chatId: string | undefined, model: string): Provider | null {
  if (!chatId || !model || !routes.size) return null;
  const id = routes.get(`${chatId}:${tierOf(model) as Mode}`);
  const r = id ? rows.get(id) : undefined;
  return r ? providerFor(env, r) : null;
}

/** For things that read a role's model directly (the verify run, the Desk's embedding index). */
export function modelForRole(env: Env, chatId: string, role: ModelRole): (Provider & { model: string }) | null {
  const id = routes.get(`${chatId}:${role}`);
  const r = id ? rows.get(id) : undefined;
  return r ? { ...providerFor(env, r), model: r.model } : null;
}

/**
 * The shared file index's embedding model (fileindex.ts, sent to the Desk per call): the one chosen in
 * Settings -> Memory, else the first team "embedding" assignment. Only OpenAI-compatible endpoints embed.
 */
export function indexEmbedding(env: Env): { url: string; model: string; key: string } | null {
  let id = indexModelId && rows.has(indexModelId) ? indexModelId : null;
  if (!id) id = [...routes.entries()].filter(([k]) => k.endsWith(":embedding")).map(([, v]) => v).sort()[0] ?? null;
  const r = id ? rows.get(id) : undefined;
  if (!r || r.kind !== "openai") return null;
  try {
    return { url: r.base_url, model: r.model, key: r.key_enc ? vaultOf(env).open(r.key_enc) : "" };
  } catch {
    return null; // a key the vault can't open: the index stays keyword-only
  }
}

export async function setIndexEmbedding(ctx: Pick<Ctx, "db">, id: string | null): Promise<void> {
  await loadCustomModels(ctx);
  if (id && !rows.has(id)) bad(`no model called ${id}`);
  await kvSet(ctx.db, INDEX_KEY, id ?? "");
  await loadCustomModels(ctx);
}
