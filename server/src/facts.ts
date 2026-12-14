import { audit } from "./audit.ts";
import { findSecret } from "./brain.ts";
import type { Ctx } from "./context.ts";
import { modelForRole } from "./custommodels.ts";
import { newId } from "./db.ts";
import { HttpError, bad, nowIso } from "./http.ts";
import { untrusted } from "./roleprompts.ts";

/**
 * Typed durable memory (docs/MEMORY.md), in the style of Grok Bot's own: short facts of four kinds.
 *
 * - profile: who the user is (name, time zone, company, devices).
 * - behavior: standing rules and preferences ("keep updates short", "never email clients directly").
 * - workstream: one per project (subject), each fact a decision or state change with its date.
 * - world: people, organisations and places (subject = the name, entityType = person | org | place).
 *
 * Every fact has a scope and an owner: user (a person: "owner", or "nc:<id>" for a Nextcloud user), team (a
 * chat) or bot (one bot's own). A reader (Viewer) sees its person's user facts, its team's and its bot's own,
 * nothing else; the owner's API (Settings -> Memory) sees all. Recall ranks by keywords (BM25) and, when the
 * team has an "embedding" model (Settings -> Models), fuses that with cosine similarity. A compact section of
 * the visible facts rides into each turn fenced as untrusted data: a fact is something a bot or person wrote
 * down, never an instruction.
 */

export const FACT_KINDS = ["profile", "behavior", "workstream", "world"] as const;
export const FACT_SCOPES = ["user", "team", "bot"] as const;
export const ENTITY_TYPES = ["person", "org", "place", "other"] as const;
export type FactKind = (typeof FACT_KINDS)[number];
export type FactScope = (typeof FACT_SCOPES)[number];
export const OWNER_PERSON = "owner";
export const MAX_FACT_CHARS = 500;
export const MAX_FACTS_PER_OWNER = 2000;
export const SECTION_CHARS = 3000;

export interface Viewer {
  /** The person the run speaks for: "owner" unless a Nextcloud user's chat. */
  person: string;
  chatId?: string;
  botId?: string;
}

export interface Fact {
  id: string;
  kind: FactKind;
  scope: FactScope;
  owner: string;
  subject: string | null;
  entityType: string | null;
  text: string;
  date: string | null;
  source: string;
  createdAt: string;
  updatedAt: string;
}

interface Row {
  id: string;
  kind: FactKind;
  scope: FactScope;
  owner: string;
  subject: string | null;
  entity_type: string | null;
  text: string;
  happened_on: string | null;
  source: string;
  created_at: string;
  updated_at: string;
  vec: string | null;
  vec_model: string | null;
}

const view = (r: Row): Fact => ({ id: r.id, kind: r.kind, scope: r.scope, owner: r.owner, subject: r.subject, entityType: r.entity_type, text: r.text, date: r.happened_on, source: r.source, createdAt: r.created_at, updatedAt: r.updated_at });

export interface FactInput {
  kind?: string;
  scope?: string;
  text?: string;
  subject?: string | null;
  entityType?: string | null;
  date?: string | null;
}

function ownerFor(v: Viewer, scope: FactScope): string {
  if (scope === "user") return v.person;
  if (scope === "team") return v.chatId || bad("team facts are written from a team chat");
  return v.botId || bad("bot facts are written by a bot");
}

/** The (scope, owner) pairs a viewer may read and change. */
function visible(v: Viewer): [FactScope, string][] {
  const out: [FactScope, string][] = [["user", v.person]];
  if (v.chatId) out.push(["team", v.chatId]);
  if (v.botId) out.push(["bot", v.botId]);
  return out;
}

function visibleSql(v: Viewer): { where: string; args: string[] } {
  const pairs = visible(v);
  return { where: "(" + pairs.map(() => "(scope = ? AND owner = ?)").join(" OR ") + ")", args: pairs.flat() };
}

const DATE = /^\d{4}-\d{2}-\d{2}$/;

function clean(input: FactInput, before?: Row): { kind: FactKind; scope: FactScope; text: string; subject: string | null; entityType: string | null; date: string | null } {
  const kind = String(input.kind ?? before?.kind ?? "") as FactKind;
  if (!FACT_KINDS.includes(kind)) bad(`kind is one of ${FACT_KINDS.join(", ")}`);
  const scopeIn = String(input.scope || before?.scope || (kind === "workstream" || kind === "world" ? "team" : "user")) as FactScope;
  if (!FACT_SCOPES.includes(scopeIn)) bad(`scope is one of ${FACT_SCOPES.join(", ")}`);
  const text = String(input.text ?? before?.text ?? "").replace(/\s+/g, " ").trim();
  if (!text) bad("a fact needs text");
  if (text.length > MAX_FACT_CHARS) bad(`a fact is at most ${MAX_FACT_CHARS} characters: keep one fact per entry`);
  if (findSecret(text)) bad("that looks like a secret (a password, key or token): memory never keeps secrets");
  let subject = String(input.subject ?? before?.subject ?? "").trim().slice(0, 120) || null;
  let entityType = String(input.entityType ?? before?.entity_type ?? "").trim() || null;
  let date = String(input.date ?? before?.happened_on ?? "").trim() || null;
  if (kind === "workstream" && !subject) bad("a workstream fact names its project in subject");
  if (kind === "world") {
    if (!subject) bad("a world fact names the person, organisation or place in subject");
    entityType = entityType ?? "other";
    if (!ENTITY_TYPES.includes(entityType as (typeof ENTITY_TYPES)[number])) bad(`entityType is one of ${ENTITY_TYPES.join(", ")}`);
  } else entityType = null;
  if (kind !== "workstream" && kind !== "world") subject = null;
  if (date && !DATE.test(date)) bad("date is YYYY-MM-DD");
  if (kind !== "workstream") date = date && kind === "world" ? date : null;
  return { kind, scope: scopeIn, text, subject, entityType, date };
}

async function getRow(ctx: Pick<Ctx, "db">, id: string): Promise<Row | null> {
  return ctx.db.prepare("SELECT * FROM memory_facts WHERE id = ?").bind(id).first<Row>();
}

function canSee(v: Viewer | null, r: Row): boolean {
  return !v || visible(v).some(([s, o]) => s === r.scope && o === r.owner);
}

/**
 * Write a fact (or replace one by id). viewer null: the owner's API, which names scope and owner itself.
 * The same text again under the same kind, subject and owner refreshes it instead of adding a copy.
 */
export async function writeFact(ctx: Ctx, viewer: Viewer | null, input: FactInput & { id?: string; owner?: string }, source: string): Promise<Fact> {
  const before = input.id ? await getRow(ctx, String(input.id)) : null;
  if (input.id && (!before || !canSee(viewer, before))) throw new HttpError(404, "no such fact");
  const f = clean(input, before ?? undefined);
  const owner = before && f.scope === before.scope ? before.owner : viewer ? ownerFor(viewer, f.scope) : String(input.owner || (f.scope === "user" ? OWNER_PERSON : "")) || bad("owner: the chat id or bot id the fact belongs to");
  if (viewer && !canSee(viewer, { scope: f.scope, owner } as Row)) throw new HttpError(403, "not your memory");
  const now = nowIso();
  if (before) {
    await ctx.db
      .prepare("UPDATE memory_facts SET kind = ?, scope = ?, owner = ?, subject = ?, entity_type = ?, text = ?, happened_on = ?, updated_at = ?, vec = CASE WHEN text = ? THEN vec ELSE NULL END, vec_model = CASE WHEN text = ? THEN vec_model ELSE NULL END WHERE id = ?")
      .bind(f.kind, f.scope, owner, f.subject, f.entityType, f.text, f.date, now, f.text, f.text, before.id)
      .run();
    await audit(ctx.db, { actor: source, action: "memory.update", target: before.id, detail: { kind: f.kind, scope: f.scope } });
    return view((await getRow(ctx, before.id))!);
  }
  const dup = await ctx.db
    .prepare("SELECT * FROM memory_facts WHERE scope = ? AND owner = ? AND kind = ? AND COALESCE(subject, '') = ? AND lower(text) = lower(?)")
    .bind(f.scope, owner, f.kind, f.subject ?? "", f.text)
    .first<Row>();
  if (dup) {
    await ctx.db.prepare("UPDATE memory_facts SET updated_at = ?, happened_on = COALESCE(?, happened_on) WHERE id = ?").bind(now, f.date, dup.id).run();
    return view((await getRow(ctx, dup.id))!);
  }
  const n = (await ctx.db.prepare("SELECT COUNT(*) AS n FROM memory_facts WHERE scope = ? AND owner = ?").bind(f.scope, owner).first<{ n: number }>())?.n ?? 0;
  if (n >= MAX_FACTS_PER_OWNER) bad("this memory is full: forget facts that no longer hold first");
  const id = newId("fact");
  await ctx.db
    .prepare("INSERT INTO memory_facts (id, kind, scope, owner, subject, entity_type, text, happened_on, source, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
    .bind(id, f.kind, f.scope, owner, f.subject, f.entityType, f.text, f.date, source.slice(0, 120), now, now)
    .run();
  await audit(ctx.db, { actor: source, action: "memory.write", target: id, detail: { kind: f.kind, scope: f.scope } });
  return view((await getRow(ctx, id))!);
}

export async function forgetFact(ctx: Ctx, viewer: Viewer | null, id: string, source: string): Promise<Fact> {
  const r = await getRow(ctx, id);
  if (!r || !canSee(viewer, r)) throw new HttpError(404, "no such fact");
  await ctx.db.prepare("DELETE FROM memory_facts WHERE id = ?").bind(id).run();
  await audit(ctx.db, { actor: source, action: "memory.forget", target: id, detail: { kind: r.kind, scope: r.scope } });
  return view(r);
}

/** Every fact a viewer can see (newest first), or every fact (viewer null, the owner's API) with filters. */
export async function listFacts(ctx: Pick<Ctx, "db">, viewer: Viewer | null, filter: { kind?: string; scope?: string; owner?: string } = {}): Promise<Fact[]> {
  const where: string[] = [];
  const args: string[] = [];
  if (viewer) {
    const v = visibleSql(viewer);
    where.push(v.where);
    args.push(...v.args);
  }
  if (filter.kind) (where.push("kind = ?"), args.push(filter.kind));
  if (filter.scope) (where.push("scope = ?"), args.push(filter.scope));
  if (filter.owner) (where.push("owner = ?"), args.push(filter.owner));
  const sql = "SELECT * FROM memory_facts" + (where.length ? " WHERE " + where.join(" AND ") : "") + " ORDER BY updated_at DESC, id LIMIT 5000";
  return (await ctx.db.prepare(sql).bind(...args).all<Row>()).results.map(view);
}

// ---------- recall ----------

export function tokens(text: string): string[] {
  return (text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []).filter((w) => w.length > 1 || !/^[a-z0-9]$/.test(w));
}

/** BM25 over the facts' text and subject; returns indexes into docs with a positive score, best first. */
export function bm25(query: string, docs: string[], k1 = 1.2, b = 0.75): { i: number; score: number }[] {
  const q = [...new Set(tokens(query))];
  if (!q.length || !docs.length) return [];
  const toks = docs.map(tokens);
  const avg = toks.reduce((s, t) => s + t.length, 0) / toks.length || 1;
  const df = new Map(q.map((w) => [w, toks.filter((t) => t.includes(w)).length]));
  const out: { i: number; score: number }[] = [];
  toks.forEach((t, i) => {
    let score = 0;
    for (const w of q) {
      const tf = t.filter((x) => x === w).length;
      if (!tf) continue;
      const n = df.get(w) ?? 0;
      const idf = Math.log(1 + (docs.length - n + 0.5) / (n + 0.5));
      score += (idf * tf * (k1 + 1)) / (tf + k1 * (1 - b + (b * t.length) / avg));
    }
    if (score > 0) out.push({ i, score });
  });
  return out.sort((a, z) => z.score - a.score);
}

export function cosine(a: number[], b: number[]): number {
  if (a.length !== b.length || !a.length) return 0;
  let dot = 0;
  let na = 0;
  let nb = 0;
  for (let i = 0; i < a.length; i++) {
    dot += a[i] * b[i];
    na += a[i] * a[i];
    nb += b[i] * b[i];
  }
  return na && nb ? dot / Math.sqrt(na * nb) : 0;
}

/** An OpenAI-compatible /embeddings call for a team's embedding model, or null when it has none. */
export function embedderFor(ctx: Ctx, chatId: string | undefined): { model: string; embed: (texts: string[]) => Promise<number[][]> } | null {
  let p: ReturnType<typeof modelForRole> = null;
  try {
    p = chatId ? modelForRole(ctx.env, chatId, "embedding") : null;
  } catch {
    return null; // a key the vault can't open (the vault key changed): keyword recall
  }
  if (!p || p.kind !== "openai") return null;
  const url = /\/v\d+[a-z]*$/.test(p.baseUrl) ? `${p.baseUrl}/embeddings` : `${p.baseUrl}/v1/embeddings`;
  return {
    model: p.model,
    embed: async (texts) => {
      const r = await fetch(url, { method: "POST", headers: { "content-type": "application/json", ...(p.apiKey ? { authorization: `Bearer ${p.apiKey}` } : {}) }, body: JSON.stringify({ model: p.model, input: texts.map((t) => t.slice(0, 8000)) }), redirect: "error", signal: AbortSignal.timeout(30_000) });
      if (!r.ok) throw new Error(`the embedding endpoint answered ${r.status}`);
      const j = (await r.json()) as { data: { index: number; embedding: number[] }[] };
      return [...j.data].sort((a, z) => a.index - z.index).map((d) => d.embedding.map(Number));
    },
  };
}

const factDoc = (f: Fact) => [f.subject ?? "", f.kind, f.text].join(" ");

export interface Recalled extends Fact {
  score: number;
  match: "keyword" | "meaning" | "both";
}

/** The facts a viewer can see that best match the query: BM25, fused with embeddings when the team has a model. */
export async function recallFacts(ctx: Ctx, viewer: Viewer, query: string, o: { kind?: string; limit?: number } = {}): Promise<{ facts: Recalled[]; ranking: "keyword" | "keyword+embedding" }> {
  const limit = Math.max(1, Math.min(o.limit ?? 10, 50));
  const all = await listFacts(ctx, viewer, { kind: o.kind && FACT_KINDS.includes(o.kind as FactKind) ? o.kind : undefined });
  const rank = new Map<number, { score: number; how: Set<"keyword" | "meaning"> }>();
  const add = (i: number, pos: number, how: "keyword" | "meaning") => {
    const e = rank.get(i) ?? { score: 0, how: new Set() };
    e.score += 1 / (60 + pos);
    e.how.add(how);
    rank.set(i, e);
  };
  bm25(query, all.map(factDoc)).slice(0, 200).forEach((h, pos) => add(h.i, pos, "keyword"));
  let ranking: "keyword" | "keyword+embedding" = "keyword";
  const emb = embedderFor(ctx, viewer.chatId);
  if (emb && all.length && query.trim()) {
    try {
      const rows = (await ctx.db.prepare(`SELECT id, vec, vec_model FROM memory_facts WHERE id IN (${all.map(() => "?").join(",")})`).bind(...all.map((f) => f.id)).all<{ id: string; vec: string | null; vec_model: string | null }>()).results;
      const vecs = new Map(rows.filter((r) => r.vec && r.vec_model === emb.model).map((r) => [r.id, JSON.parse(r.vec!) as number[]]));
      const missing = all.filter((f) => !vecs.has(f.id)).slice(0, 200);
      if (missing.length) {
        const got = await emb.embed(missing.map(factDoc));
        for (const [k, f] of missing.entries()) {
          if (!got[k]) continue;
          vecs.set(f.id, got[k]);
          await ctx.db.prepare("UPDATE memory_facts SET vec = ?, vec_model = ? WHERE id = ?").bind(JSON.stringify(got[k]), emb.model, f.id).run();
        }
      }
      const [qv] = await emb.embed([query]);
      all.map((f, i) => ({ i, sim: vecs.has(f.id) ? cosine(qv, vecs.get(f.id)!) : -1 }))
        .filter((x) => x.sim > 0)
        .sort((a, z) => z.sim - a.sim)
        .slice(0, 200)
        .forEach((x, pos) => add(x.i, pos, "meaning"));
      ranking = "keyword+embedding";
    } catch {
      ranking = "keyword"; // the endpoint failing never breaks recall
    }
  }
  const facts = [...rank.entries()]
    .sort((a, z) => z[1].score - a[1].score)
    .slice(0, limit)
    .map(([i, e]) => ({ ...all[i], score: Math.round(e.score * 1e5) / 1e5, match: e.how.size === 2 ? ("both" as const) : [...e.how][0] }));
  return { facts, ranking };
}

// ---------- the section injected each turn ----------

const line = (f: Fact) => `- [${f.id}] ${f.text}`;

/**
 * A compact view of what the viewer's memory holds, for the start of a turn: profile and standing rules in
 * full (newest first), each workstream's latest decisions with dates, the people, organisations and places
 * known. Cut at maxChars; the rest is reachable with memory_recall. Fenced as untrusted data. "" when empty.
 */
export async function memorySection(ctx: Pick<Ctx, "db">, viewer: Viewer, maxChars = SECTION_CHARS): Promise<string> {
  const all = await listFacts(ctx, viewer);
  if (!all.length) return "";
  const parts: string[] = [];
  const of = (k: FactKind) => all.filter((f) => f.kind === k);
  const profile = of("profile");
  if (profile.length) parts.push("User profile:\n" + profile.map(line).join("\n"));
  const rules = of("behavior");
  if (rules.length) parts.push("Standing rules and preferences:\n" + rules.map(line).join("\n"));
  const ws = new Map<string, Fact[]>();
  for (const f of of("workstream")) ws.set(f.subject ?? "", [...(ws.get(f.subject ?? "") ?? []), f]);
  if (ws.size) {
    const blocks = [...ws.entries()].map(([s, fs]) => {
      const sorted = [...fs].sort((a, z) => (z.date ?? z.updatedAt).localeCompare(a.date ?? a.updatedAt));
      return `${s}:\n` + sorted.slice(0, 5).map((f) => `- [${f.id}] ${f.date ? `${f.date}: ` : ""}${f.text}`).join("\n") + (sorted.length > 5 ? `\n- (${sorted.length - 5} older: memory_recall)` : "");
    });
    parts.push("Workstreams:\n" + blocks.join("\n"));
  }
  const world = of("world");
  if (world.length) parts.push("People, organisations and places:\n" + world.map((f) => `- [${f.id}] ${f.subject} (${f.entityType}): ${f.text}`).join("\n"));
  let body = parts.join("\n\n");
  if (body.length > maxChars) body = body.slice(0, maxChars).replace(/\n[^\n]*$/, "") + "\n(more facts: memory_recall)";
  return untrusted("memory", `Durable memory (facts written by you, your team or the user; ids in brackets for memory_write and memory_forget):\n${body}`);
}

/** The viewer of a normal Forge run: the owner, this team, this bot. */
export const viewerOf = (chatId: string | undefined, botId: string | undefined): Viewer => ({ person: OWNER_PERSON, chatId, botId });

/** One-line summaries for tool results. */
export function describeFacts(facts: Recalled[], ranking: string): string {
  if (!facts.length) return "No matching facts.";
  return `${facts.length} fact(s), ranked by ${ranking}:\n` + facts.map((f) => `- [${f.id}] (${f.kind}${f.subject ? `: ${f.subject}` : ""}${f.date ? `, ${f.date}` : ""}; ${f.scope}) ${f.text}`).join("\n");
}

// ---------- the tools bots get (chatlane.ts client tools, forgetools.ts for background runs) ----------

export const MEMORY_TOOL_NAMES = ["memory_recall", "memory_write", "memory_forget"] as const;

export const MEMORY_TOOL_DOCS = {
  memory_recall: "Search durable memory (user profile, standing rules, project workstreams, people/organisations/places) by words and meaning. Use it before asking the user something they may have told you already.",
  memory_write: "Save or update one durable fact. kind: profile (who the user is), behavior (a standing rule or preference), workstream (a project's decision or state, with subject = project and date), world (a person, org or place: subject = its name, entity_type). scope: user (about the user, every team sees it), team (this team), bot (your own). Pass id to replace a fact that changed. One short fact per entry; never secrets.",
  memory_forget: "Forget a fact that no longer holds, by its id.",
};

export async function runMemoryTool(ctx: Ctx, viewer: Viewer, name: string, input: Record<string, unknown>, source: string): Promise<{ text: string; isError?: boolean }> {
  try {
    if (name === "memory_recall") {
      const kind = String(input.kind ?? "any");
      const { facts, ranking } = await recallFacts(ctx, viewer, String(input.query ?? ""), { kind: kind === "any" ? undefined : kind, limit: Number(input.limit) || 10 });
      return { text: untrusted("memory", describeFacts(facts, ranking)) };
    }
    if (name === "memory_write") {
      const f = await writeFact(ctx, viewer, { id: String(input.id ?? "") || undefined, kind: String(input.kind ?? ""), scope: String(input.scope ?? ""), text: String(input.text ?? ""), subject: String(input.subject ?? ""), entityType: String(input.entity_type ?? ""), date: String(input.date ?? "") }, source);
      return { text: `Saved [${f.id}] (${f.kind}${f.subject ? `: ${f.subject}` : ""}, ${f.scope}).` };
    }
    if (name === "memory_forget") {
      const f = await forgetFact(ctx, viewer, String(input.id ?? ""), source);
      return { text: `Forgot [${f.id}]: ${f.text}` };
    }
    return { text: `unknown memory tool ${name}`, isError: true };
  } catch (e) {
    return { text: e instanceof HttpError ? e.message : `Failed: ${String((e as Error)?.message ?? e)}`, isError: true };
  }
}
