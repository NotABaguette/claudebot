import { audit } from "./audit.ts";
import type { Ctx } from "./context.ts";
import { HttpError, bad } from "./http.ts";
import { ACTOR_HEADER, isDeskUrl } from "./officedesk.ts";
import { createTask, listTasks, updateTask } from "./taskboard.ts";
import { vaultOf } from "./vault.ts";

/**
 * The document-integrity desk (office/desk/desk/integrity, docs/office/INTEGRITY.md) seen from Forge.
 *
 * The app reaches the Desk's /api/v1/integrity endpoints through Forge, which adds the "office" connection's
 * bearer key (opened from the vault, never sent to the browser) and names the person: every app call carries
 * x-forge-user, so the human-only steps (accept an exception, resolve a reading, approve a case or a pack)
 * work from the app and from nowhere else. Bots use the Desk's MCP tools, which have no such steps.
 *
 * Each open blocker of a case becomes a for_review task on a chat's board with a decision card (the Desk's
 * question, options and recommended choice); nothing is decided for the human.
 */

export const USER_HEADER = "x-forge-user";
/** Who the app speaks for until per-user sign-in names each person. */
export const APP_PERSON = "app:owner";

const ID = "[A-Za-z0-9._-]{1,80}";
/** The only Desk paths Forge forwards, by method. */
export const INTEGRITY_ROUTES: [string, RegExp][] = [
  ["GET", /^\/packs$/],
  ["POST", /^\/packs$/],
  ["POST", /^\/packs\/draft$/],
  ["GET", new RegExp(`^/packs/${ID}$`)],
  ["POST", new RegExp(`^/packs/${ID}/approve$`)],
  ["GET", /^\/cases$/],
  ["POST", /^\/cases$/],
  ["GET", new RegExp(`^/cases/${ID}$`)],
  ["POST", new RegExp(`^/cases/${ID}/(documents|check|exceptions|resolve|approve)$`)],
  ["GET", new RegExp(`^/cases/${ID}/(fields|review|report\\.pdf|report\\.xlsx|annotated)$`)],
];

export function allowedPath(method: string, path: string): boolean {
  return INTEGRITY_ROUTES.some(([m, re]) => m === method && re.test(path));
}

export async function deskKey(ctx: Ctx): Promise<string> {
  const r = await ctx.db.prepare("SELECT url, secret_enc FROM connections WHERE name = 'office'").first<{ url: string; secret_enc: string | null }>();
  if (!r?.secret_enc || !isDeskUrl(ctx.env, r.url)) throw new HttpError(409, "Office isn't connected yet: connect it in Settings -> Office first");
  return vaultOf(ctx.env).open(r.secret_enc);
}

/** Forward one call to the Desk's integrity API. person null: a server-side call that names nobody. */
export async function deskIntegrity(ctx: Ctx, method: string, path: string, o: { search?: string; body?: unknown; person?: string | null; actor?: string } = {}): Promise<Response> {
  if (!allowedPath(method, path)) bad("not an integrity endpoint");
  if (!ctx.env.DESK_URL) throw new HttpError(409, "Office is not set up on this server: set FORGE_DESK_URL");
  const url = new URL(`/api/v1/integrity${path}${o.search ?? ""}`, ctx.env.DESK_URL);
  const headers: Record<string, string> = { authorization: `Bearer ${await deskKey(ctx)}`, [ACTOR_HEADER]: (o.actor ?? "app").slice(0, 300), accept: "application/json, application/pdf, */*" };
  const person = o.person === undefined ? APP_PERSON : o.person;
  if (person) headers[USER_HEADER] = person;
  if (o.body !== undefined) headers["content-type"] = "application/json";
  const r = await fetch(url, { method, headers, body: o.body === undefined ? undefined : JSON.stringify(o.body), redirect: "manual", signal: AbortSignal.timeout(180_000) }).catch(() => null);
  if (!r) throw new HttpError(502, "the Desk didn't answer; is the desk-api service running?");
  const out = new Headers();
  for (const h of ["content-type", "content-disposition"]) {
    const v = r.headers.get(h);
    if (v) out.set(h, v);
  }
  return new Response(r.body, { status: r.status, headers: out });
}

/** Human steps the app may take, recorded in Forge's audit log as well as the Desk's ledger. */
export const HUMAN_STEPS = /\/(approve|exceptions|resolve)$/;

export async function integrityCall(ctx: Ctx, method: string, path: string, search: string, body: unknown): Promise<Response> {
  const r = await deskIntegrity(ctx, method, path, { search, body });
  if (method === "POST" && r.ok && HUMAN_STEPS.test(path)) await audit(ctx.db, { actor: "app", action: "integrity.human", target: path.slice(0, 200), detail: { person: APP_PERSON } });
  return r;
}

interface ReviewItem {
  check: string;
  title: string;
  why: string;
  values?: unknown;
  question: string;
  options: string[];
  recommended: number;
}

/**
 * One for_review task per open blocker of a case, with its decision card. A blocker that already has an open
 * task is left alone, so calling this again after a re-check only adds what is new.
 */
export async function reviewTasks(ctx: Ctx, chatId: string, caseId: string): Promise<{ created: number[]; existing: number[] }> {
  if (!new RegExp(`^${ID}$`).test(caseId)) bad("bad case id");
  const r = await deskIntegrity(ctx, "GET", `/cases/${caseId}/review`, { person: null, actor: `chat:${chatId} integrity` });
  if (!r.ok) throw new HttpError(r.status === 400 ? 404 : 502, `the Desk answered ${r.status} for that case`);
  const items = (await r.json()) as ReviewItem[];
  const open = await listTasks(ctx, chatId);
  const created: number[] = [];
  const existing: number[] = [];
  for (const it of items.slice(0, 50)) {
    const marker = `integrity:${caseId}:${it.check}`;
    const had = open.find((t) => (t.body ?? "").includes(marker) && t.stage !== "done" && t.stage !== "canceled");
    if (had) {
      existing.push(had.n);
      continue;
    }
    const options = it.options.slice(0, 4).map((s) => s.slice(0, 120));
    if (options.length < 2) continue;
    const recommended = Math.min(Math.max(0, it.recommended), options.length - 1);
    const body = [
      `Waiting on your decision: ${it.title.slice(0, 120)}`,
      "",
      `Case ${caseId}, check ${it.check} (${marker}).`,
      `Why: ${it.why.slice(0, 600)}`,
      it.values ? `Values: ${JSON.stringify(it.values).slice(0, 1500)}` : "",
      "",
      "Accepting an exception or approving the case needs a named person and a reason, in the app (Integrity).",
    ].join("\n");
    const c = await createTask(ctx, chatId, { title: `Decide: ${it.title}`.slice(0, 160), body, by: "auto", force: true });
    await updateTask(ctx, chatId, c.task.n, { stage: "for_review", question: { question: it.question.slice(0, 400), options, recommended } }, "server", "integrity");
    created.push(c.task.n);
  }
  await audit(ctx.db, { actor: "app", action: "integrity.review_tasks", target: `${chatId}:${caseId}`, detail: { created: created.length, existing: existing.length } });
  return { created, existing };
}
