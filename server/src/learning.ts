import type Anthropic from "@anthropic-ai/sdk";
import { tagHeaders } from "./meter.ts";
import type { Brain } from "./brain.ts";
import {
  MAX_MEMORY_BYTES,
  SKILL_FILE,
  SKILL_LOG,
  SKILL_SERVER,
  type SkillFiles,
  buildDigest,
  deleteFile,
  ensureStore,
  findSecret,
  findSkill,
  forgetMemory,
  getSnapshot,
  isForgeSkill,
  listFiles,
  listSkills,
  memoryId as memIdOf,
  normPath,
  parseLog,
  parseSkill,
  readSkillFiles,
  rebuildSkillIndex,
  removeSkillFolder,
  renderLog,
  renderSkill,
  saveSnapshot,
  skillPath,
  skillSlug,
  skillVersion,
  storeIdByName,
  syncStore,
  validateLearnedText,
  validateSkillFiles,
  writeFile,
  writeSkillFolder,
} from "./brain.ts";
import { type SkillTool, syncSkillServer } from "./skillserver.ts";
import { type BotRecord, type Db, addFeed, getBot, getChat, newId } from "./db.ts";
import { bad, notFound, nowIso, slug } from "./http.ts";
import { COACH_TIER } from "./models.ts";
import { loadCallParams } from "./modelsettings.ts";
import { COACH_SYSTEM, CONSOLIDATE_SYSTEM } from "./prompts.ts";

export interface Ctx {
  client: Anthropic;
  db: Db;
  brain: Brain;
}

export type Source = "bot" | "coach" | "cloud" | "consolidate" | "rollback" | "edit" | "outcome" | "dream" | "practice" | "user" | "builder";

/** Changes that aren't a bot learning something: the user's own edits, a team's setup, maintenance. They apply whatever the bot's setting. */
const DIRECT: Source[] = ["consolidate", "rollback", "user", "builder"];
export type Policy = "auto" | "ask" | "off";

export interface MemoryOp {
  kind: "memory";
  store: "you" | "team" | "bot";
  botId?: string;
  chatId?: string;
  path: string;
  content?: string;
  action: "upsert" | "delete";
  reason: string;
}

export interface SkillOp {
  kind: "skill";
  name: string;
  description: string;
  whenToUse: string;
  body: string;
  changelog?: string;
  action: "create" | "update";
  reason: string;
  botId?: string;
  chatId?: string;
  /** A whole folder a bot built and published (SKILL.md included); description and body are then read from it. */
  folder?: SkillFiles;
  /** What the publish check found. */
  meta?: SkillMeta;
}

export interface SkillMeta {
  /** The tools the skill's server offers (it was started and asked). */
  tools?: SkillTool[];
  /** What the skill's own check printed. */
  check?: string;
  runId?: string;
}

export type LearningOp = MemoryOp | SkillOp;

export interface LearningRow {
  id: string;
  bot_id: string | null;
  chat_id: string | null;
  source: Source;
  kind: "memory" | "skill";
  action: "upsert" | "delete";
  store: string;
  path: string;
  content: string | null;
  prev_content: string | null;
  memory_id: string | null;
  version_id: string | null;
  reason: string | null;
  status: "pending" | "applied" | "undone" | "rejected" | "forgotten";
  created_at: string;
  /** A skill change: the whole folder (JSON, path -> content). */
  files_json?: string | null;
  /** A skill change: the folder version it replaced. */
  prev_version_id?: string | null;
  meta_json?: string | null;
}

const DEFAULT_POLICY = { memory: "auto" as Policy, skills: "ask" as Policy };

async function policyFor(db: Db, botId: string | undefined, kind: "memory" | "skill"): Promise<Policy> {
  const bot: BotRecord | undefined = botId ? (await getBot(db, botId))?.bot : undefined;
  const l = bot?.learning ?? {};
  if (kind === "memory") return l.memory ?? DEFAULT_POLICY.memory;
  // a bot with its own skills setting keeps it; the others follow the user's choice under Skills ("autoSkills")
  return l.skills ?? ((await improveFlag(db, "autoSkills")) ? "auto" : DEFAULT_POLICY.skills);
}

async function resolveStore(ctx: Ctx, op: MemoryOp): Promise<{ id: string; name: string }> {
  if (op.store === "you") return ensureStore(ctx.brain, "you");
  if (op.store === "team") {
    if (!op.chatId) bad("team memory needs chatId");
    return ensureStore(ctx.brain, "team", op.chatId);
  }
  if (!op.botId) bad("bot memory needs botId");
  return ensureStore(ctx.brain, "bot", op.botId);
}

async function insertRow(db: Db, r: LearningRow): Promise<void> {
  await db
    .prepare(
      `INSERT INTO learning (id, bot_id, chat_id, source, kind, action, store, path, content, prev_content, memory_id, version_id, reason, status, created_at, files_json, prev_version_id, meta_json)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    )
    .bind(r.id, r.bot_id, r.chat_id, r.source, r.kind, r.action, r.store, r.path, r.content, r.prev_content, r.memory_id, r.version_id, r.reason, r.status, r.created_at, r.files_json ?? null, r.prev_version_id ?? null, r.meta_json ?? null)
    .run();
}

async function updateRow(db: Db, id: string, patch: Partial<LearningRow>): Promise<void> {
  const keys = Object.keys(patch);
  if (!keys.length) return;
  await db
    .prepare(`UPDATE learning SET ${keys.map((k) => `${k} = ?`).join(", ")} WHERE id = ?`)
    .bind(...keys.map((k) => (patch as Record<string, unknown>)[k] ?? null), id)
    .run();
}

export async function getRow(db: Db, id: string): Promise<LearningRow> {
  const r = await db.prepare("SELECT * FROM learning WHERE id = ?").bind(id).first<LearningRow>();
  if (!r) notFound("learning entry not found");
  return r;
}

const isCode = (path: string, content: string) => path === SKILL_SERVER || /\.(py|sh|js|mjs|cjs|ts|rb|pl|php)$/.test(path) || content.startsWith("#!");

/** Whether a change touches anything that runs: a script or the tool server added, edited or swapped. */
export function codeChanged(prev: SkillFiles | null, next: SkillFiles): boolean {
  return Object.entries(next).some(([path, content]) => isCode(path, content) && prev?.[path] !== content);
}

/** One of the user's switches under Skills → Getting better (improve.ts keeps them). */
async function improveFlag(db: Db, flag: "autoSkills" | "autoTools"): Promise<boolean> {
  const raw = await db.prepare("SELECT value FROM kv WHERE key = 'improve'").first<{ value: string }>();
  try {
    return !!(raw && (JSON.parse(raw.value) as Record<string, unknown>)[flag]);
  } catch {
    return false;
  }
}

/** The skill a learning row is about (rows from before skills were folders say /<name>.md). */
export function skillOfPath(path: string): string {
  return path.replace(/^\//, "").replace(/\/SKILL\.md$/, "").replace(/\.md$/, "");
}

function rowFiles(row: LearningRow): SkillFiles {
  if (row.files_json) return JSON.parse(row.files_json) as SkillFiles;
  const doc = row.content ? parseSkill(row.content) : null;
  if (!doc) return { [SKILL_FILE]: row.content ?? "" };
  return { [SKILL_FILE]: renderSkill(doc), ...(doc.changelog.length ? { [SKILL_LOG]: renderLog(doc.changelog) } : {}) };
}

/** The folder a learned skill has now. */
function learnedFiles(ctx: Ctx, name: string): SkillFiles | null {
  const s = findSkill(ctx.brain, name);
  return s?.origin === "learned" ? readSkillFiles(ctx.brain, s.dir) : null;
}

/** The folder a skill op would leave behind, with the changelog carried forward. */
async function skillChange(ctx: Ctx, op: SkillOp): Promise<{ name: string; files: SkillFiles; prev: SkillFiles | null; prevVersion: string | null; problem: string | null }> {
  const name = skillSlug(op.name);
  const prev = learnedFiles(ctx, name);
  const installed = !prev && findSkill(ctx.brain, name)?.origin === "pack";
  const log = parseLog(prev?.[SKILL_LOG]);
  log.push(`v${log.length + 1}: ${op.changelog?.trim() || (prev ? "updated" : "created")} (${op.reason.slice(0, 160)})`.replace(/\s+/g, " "));
  let files: SkillFiles;
  if (op.folder) {
    files = { ...op.folder };
    delete files[SKILL_LOG];
  } else {
    // a change to the instructions keeps the scripts and files the skill already has
    files = { ...(prev ?? {}), [SKILL_FILE]: renderSkill({ name, description: op.description, whenToUse: op.whenToUse, body: op.body }) };
  }
  files[SKILL_LOG] = renderLog(log);
  const problem = isForgeSkill(ctx.brain, name)
    ? `${name} is one of Forge's built-in, read-only skills: it can't be edited or replaced. Record the lesson as a memory, or publish your own skill under another name`
    : installed && !op.folder
      ? `${name} is an installed skill and can't be edited. Record the lesson as a memory, or publish your own skill under another name`
      : validateSkillFiles(name, files);
  return { name, files, prev, prevVersion: prev ? await saveSnapshot(ctx.brain, name, prev) : null, problem };
}

/**
 * The single entry point for every change to memories or skills.
 * Validates (secrets, size, rule overrides), applies according to the bot's learning policy,
 * and records a learning-feed entry that can be approved, undone or forgotten.
 */
export async function applyOp(ctx: Ctx, op: LearningOp, source: Source): Promise<LearningRow> {
  const policy = await policyFor(ctx.db, op.botId, op.kind);
  const base = {
    id: newId("lrn"),
    bot_id: op.botId ?? null,
    chat_id: op.chatId ?? null,
    source,
    kind: op.kind,
    memory_id: null,
    version_id: null,
    reason: op.reason ?? null,
    prev_content: null,
    created_at: nowIso(),
  } as const;

  if (op.kind === "memory") {
    const store = await resolveStore(ctx, op);
    const path = normPath(op.path);
    const row: LearningRow = { ...base, action: op.action, store: store.name, path, content: op.content ?? null, status: "pending" };
    if (op.action === "upsert") {
      const problem = validateLearnedText(op.content ?? "", MAX_MEMORY_BYTES);
      if (problem) return reject(ctx, row, problem);
    }
    if (policy === "off" && !DIRECT.includes(source)) return reject(ctx, row, "learning is off for this bot");
    if (policy === "ask" && !DIRECT.includes(source)) {
      await insertRow(ctx.db, row);
      await notify(ctx, row);
      return row;
    }
    return commit(ctx, row);
  }

  // skill
  const skills = await ensureStore(ctx.brain, "skills");
  const { name, files, prev, prevVersion, problem } = await skillChange(ctx, op);
  const row: LearningRow = {
    ...base,
    action: "upsert",
    store: skills.name,
    path: skillPath(name),
    content: files[SKILL_FILE] ?? null,
    prev_content: prev?.[SKILL_FILE] ?? null,
    files_json: JSON.stringify(files),
    prev_version_id: prevVersion,
    meta_json: op.meta ? JSON.stringify(op.meta) : null,
    status: "pending",
  };
  if (problem) return reject(ctx, row, problem);
  if (policy === "off" && source !== "rollback") return reject(ctx, row, "learning is off for this bot");
  // Code is different from advice: a script or a tool server in the shared library later runs on every team's
  // machine. So a change to a skill's code waits for the user even when the bot may learn on its own, unless
  // they said bots may publish code unreviewed (Settings, "autoTools").
  const review = policy === "ask" || (codeChanged(prev, files) && !(await improveFlag(ctx.db, "autoTools")));
  if (review && source !== "rollback") {
    await insertRow(ctx.db, row);
    await notify(ctx, row);
    return row;
  }
  return commit(ctx, row);
}

async function reject(ctx: Ctx, row: LearningRow, why: string): Promise<LearningRow> {
  const leaks = !!findSecret(`${row.content ?? ""}${row.files_json ?? ""}`);
  const r = { ...row, status: "rejected" as const, reason: `${row.reason ?? ""} [rejected: ${why}]`.trim(), content: leaks ? null : row.content, files_json: leaks ? null : row.files_json };
  await insertRow(ctx.db, r);
  return r;
}

async function notify(ctx: Ctx, row: LearningRow): Promise<void> {
  const extras = row.kind === "skill" && row.files_json ? Object.keys(JSON.parse(row.files_json) as SkillFiles).filter((f) => f !== SKILL_FILE && f !== SKILL_LOG) : [];
  await addFeed(ctx.db, row.chat_id, "learning", { id: row.id, status: row.status, kind: row.kind, store: row.store, path: row.path, source: row.source, botId: row.bot_id, reason: row.reason, ...(extras.length ? { files: extras } : {}) });
}

/** Write the change to the store and record it as applied. */
async function commit(ctx: Ctx, row: LearningRow, existingRow = false): Promise<LearningRow> {
  const storeId = await storeIdByName(ctx.db, row.store);
  if (!storeId) bad(`unknown store ${row.store}`);
  let applied: LearningRow;
  if (row.kind === "skill") {
    const name = skillOfPath(row.path);
    const files = rowFiles(row);
    writeSkillFolder(ctx.brain, name, files);
    const version = await saveSnapshot(ctx.brain, name, files);
    applied = { ...row, version_id: version, status: "applied" };
    await afterSkillWrite(ctx, name, version, row.prev_version_id ?? null, files, row.meta_json ? (JSON.parse(row.meta_json) as SkillMeta) : undefined);
  } else if (row.action === "delete") {
    const { prevContent, memoryId } = await deleteFile(ctx.brain, storeId, row.path);
    applied = { ...row, prev_content: prevContent, memory_id: memoryId, status: "applied" };
  } else {
    const { file, prevContent } = await writeFile(ctx.brain, storeId, row.path, row.content ?? "");
    applied = { ...row, prev_content: prevContent, memory_id: file.id, version_id: file.versionId, status: "applied" };
  }
  if (existingRow) await updateRow(ctx.db, row.id, { status: applied.status, prev_content: applied.prev_content, memory_id: applied.memory_id, version_id: applied.version_id, prev_version_id: applied.prev_version_id ?? null });
  else await insertRow(ctx.db, applied);
  await notify(ctx, applied);
  return applied;
}

/** A skill's folder changed: refresh the index, start this version's record, and line its tool server up with it. */
async function afterSkillWrite(ctx: Ctx, name: string, version: string | null, prevVersion: string | null, files: SkillFiles | null, meta?: SkillMeta): Promise<void> {
  await rebuildSkillIndex(ctx.brain);
  if (version) {
    await ctx.db
      .prepare("INSERT OR IGNORE INTO skill_stats (skill, version_id, prev_version_id, created_at) VALUES (?, ?, ?, ?)")
      .bind(name, version, prevVersion && prevVersion !== version ? prevVersion : null, nowIso())
      .run();
  }
  await syncSkillServer(ctx.db, name, files, meta?.tools);
}

// ---------- learning feed actions ----------

export async function approve(ctx: Ctx, id: string): Promise<LearningRow> {
  const row = await getRow(ctx.db, id);
  if (row.status !== "pending") bad(`entry is ${row.status}, not pending`);
  if (row.kind === "skill") {
    // what undo goes back to is the skill as it is now, not as it was when this was proposed
    const name = skillOfPath(row.path);
    const current = learnedFiles(ctx, name);
    row.prev_content = current?.[SKILL_FILE] ?? null;
    row.prev_version_id = current ? await saveSnapshot(ctx.brain, name, current) : null;
  }
  return commit(ctx, row, true);
}

export async function reject_(ctx: Ctx, id: string): Promise<LearningRow> {
  const row = await getRow(ctx.db, id);
  if (row.status !== "pending") bad(`entry is ${row.status}, not pending`);
  await updateRow(ctx.db, id, { status: "rejected" });
  return { ...row, status: "rejected" };
}

/** Put the file back the way it was before this change. */
export async function undo(ctx: Ctx, id: string): Promise<LearningRow> {
  const row = await getRow(ctx.db, id);
  if (row.status !== "applied") bad(`entry is ${row.status}, not applied`);
  const storeId = await storeIdByName(ctx.db, row.store);
  if (!storeId) bad(`unknown store ${row.store}`);
  if (row.kind === "skill") {
    const name = skillOfPath(row.path);
    const before = row.prev_version_id ? await getSnapshot(ctx.brain, row.prev_version_id) : row.prev_content ? rowFiles({ ...row, files_json: null, content: row.prev_content }) : null;
    if (before) writeSkillFolder(ctx.brain, name, before);
    else removeSkillFolder(ctx.brain, name);
    await afterSkillWrite(ctx, name, before ? await saveSnapshot(ctx.brain, name, before) : null, null, before);
  } else if (row.prev_content === null) await deleteFile(ctx.brain, storeId, row.path);
  else await writeFile(ctx.brain, storeId, row.path, row.prev_content);
  await updateRow(ctx.db, id, { status: "undone" });
  return { ...row, status: "undone" };
}

/** Delete the memory and redact all of its stored versions. */
export async function forget(ctx: Ctx, id: string): Promise<LearningRow> {
  const row = await getRow(ctx.db, id);
  const storeId = await storeIdByName(ctx.db, row.store);
  if (!storeId) bad(`unknown store ${row.store}`);
  if (row.kind === "skill") {
    const name = skillOfPath(row.path);
    await removeSkill(ctx, name);
    await updateRow(ctx.db, id, { status: "forgotten", content: null, prev_content: null, files_json: null });
    return { ...row, status: "forgotten", content: null, prev_content: null, files_json: null };
  }
  const memoryId = row.memory_id ?? memIdOf(storeId, row.path);
  if (memoryId) await forgetMemory(ctx.brain, storeId, memoryId);
  await updateRow(ctx.db, id, { status: "forgotten", content: null, prev_content: null });
  return { ...row, status: "forgotten", content: null, prev_content: null };
}

/** Delete a learned skill for good: its folder, its kept versions and its tool server. */
export async function removeSkill(ctx: Ctx, name: string): Promise<void> {
  const n = skillSlug(name);
  removeSkillFolder(ctx.brain, n);
  await ctx.db.prepare("DELETE FROM skill_snapshots WHERE skill = ?").bind(n).run();
  await afterSkillWrite(ctx, n, null, null, null);
}

export async function listLearning(db: Db, limit = 100, status?: string): Promise<(LearningRow & { files?: string[] })[]> {
  const q = status
    ? db.prepare("SELECT * FROM learning WHERE status = ? ORDER BY created_at DESC, rowid DESC LIMIT ?").bind(status, limit)
    : db.prepare("SELECT * FROM learning ORDER BY created_at DESC, rowid DESC LIMIT ?").bind(limit);
  // a skill's whole folder rides along only while it is waiting for a decision; afterwards the file names do
  return (await q.all<LearningRow>()).results.map((r) => {
    if (!r.files_json) return r;
    const files = Object.keys(JSON.parse(r.files_json) as SkillFiles).filter((f) => f !== SKILL_FILE && f !== SKILL_LOG);
    return { ...r, files, files_json: r.status === "pending" ? r.files_json : null };
  });
}

// ---------- the library, as the user sees it ----------

export interface SkillView {
  name: string;
  description: string;
  whenToUse: string;
  origin: "learned" | "pack";
  packId?: string;
  files: string[];
  hasScripts: boolean;
  hasServer: boolean;
  /** Still exactly as Forge ships it. */
  builtIn: boolean;
  versions: number;
  /** Across every version. */
  uses: number;
  ups: number;
  downs: number;
}

export async function skillsView(ctx: Ctx): Promise<SkillView[]> {
  const stats = (await ctx.db.prepare("SELECT skill, COUNT(*) AS versions, SUM(uses) AS uses, SUM(ups) AS ups, SUM(downs) AS downs FROM skill_stats GROUP BY skill").all<{ skill: string; versions: number; uses: number; ups: number; downs: number }>()).results;
  const by = new Map(stats.map((r) => [r.skill, r]));
  const shipped = new Map((await ctx.db.prepare("SELECT key, value FROM kv WHERE key LIKE 'seed:%'").all<{ key: string; value: string }>()).results.map((r) => [r.key.slice(5), r.value]));
  return listSkills(ctx.brain).map((s) => {
    const r = by.get(s.name);
    const files = s.origin === "learned" && shipped.has(s.name) ? readSkillFiles(ctx.brain, s.dir) : null;
    const builtIn = !!files && skillVersion(files) === shipped.get(s.name);
    return { name: s.name, description: s.description, whenToUse: s.whenToUse, origin: s.origin, packId: s.packId, files: s.files, hasScripts: s.hasScripts, hasServer: s.hasServer, builtIn, versions: r?.versions ?? 0, uses: r?.uses ?? 0, ups: r?.ups ?? 0, downs: r?.downs ?? 0 };
  });
}

// ---------- skill usage, feedback and keep-only-what-helps ----------

export const ROLLBACK_MIN_USES = 5;
export const ROLLBACK_MARGIN = 0.15;

export async function recordSkillUses(db: Db, messageId: string, uses: { skill: string; versionId: string }[]): Promise<void> {
  for (const u of uses) {
    const r = await db
      .prepare("INSERT OR IGNORE INTO skill_uses (message_id, skill, version_id) VALUES (?, ?, ?)")
      .bind(messageId, u.skill, u.versionId)
      .run();
    if (r.meta.changes) {
      await db
        .prepare("INSERT OR IGNORE INTO skill_stats (skill, version_id, created_at) VALUES (?, ?, ?)")
        .bind(u.skill, u.versionId, nowIso())
        .run();
      await db.prepare("UPDATE skill_stats SET uses = uses + 1 WHERE skill = ? AND version_id = ?").bind(u.skill, u.versionId).run();
    }
  }
}

export interface FeedbackInput {
  messageId: string;
  chatId?: string;
  botId?: string;
  rating: 1 | -1 | 0;
  correction?: string;
}

export async function recordFeedback(ctx: Ctx, f: FeedbackInput): Promise<{ rolledBack: string[] }> {
  const prev = await ctx.db.prepare("SELECT rating FROM feedback WHERE message_id = ?").bind(f.messageId).first<{ rating: number }>();
  await ctx.db
    .prepare(
      `INSERT INTO feedback (message_id, chat_id, bot_id, rating, correction, created_at) VALUES (?, ?, ?, ?, ?, ?)
       ON CONFLICT(message_id) DO UPDATE SET rating = excluded.rating, correction = excluded.correction`,
    )
    .bind(f.messageId, f.chatId ?? null, f.botId ?? null, f.rating, f.correction ?? null, nowIso())
    .run();
  const uses = (await ctx.db.prepare("SELECT skill, version_id FROM skill_uses WHERE message_id = ?").bind(f.messageId).all<{ skill: string; version_id: string }>()).results;
  const rolledBack: string[] = [];
  for (const u of uses) {
    // undo the previous rating's effect, then apply the new one
    const dUp = (f.rating === 1 ? 1 : 0) - (prev?.rating === 1 ? 1 : 0);
    const dDown = (f.rating === -1 ? 1 : 0) - (prev?.rating === -1 ? 1 : 0);
    await ctx.db
      .prepare("UPDATE skill_stats SET ups = ups + ?, downs = downs + ? WHERE skill = ? AND version_id = ?")
      .bind(dUp, dDown, u.skill, u.version_id)
      .run();
    if (await maybeRollback(ctx, u.skill, u.version_id)) rolledBack.push(u.skill);
  }
  return { rolledBack };
}

interface StatRow {
  skill: string;
  version_id: string;
  prev_version_id: string | null;
  uses: number;
  ups: number;
  downs: number;
}

export function successRate(s: { uses: number; downs: number }): number {
  return s.uses ? 1 - s.downs / s.uses : 1;
}

/** If a revision is doing clearly worse than the version it replaced, restore the old one. */
export async function maybeRollback(ctx: Ctx, skill: string, versionId: string): Promise<boolean> {
  const cur = await ctx.db.prepare("SELECT * FROM skill_stats WHERE skill = ? AND version_id = ?").bind(skill, versionId).first<StatRow>();
  if (!cur?.prev_version_id || cur.uses < ROLLBACK_MIN_USES) return false;
  const prev = await ctx.db.prepare("SELECT * FROM skill_stats WHERE skill = ? AND version_id = ?").bind(skill, cur.prev_version_id).first<StatRow>();
  if (!prev || prev.uses < 3) return false;
  if (successRate(cur) + ROLLBACK_MARGIN >= successRate(prev)) return false;

  if (isForgeSkill(ctx.brain, skill)) return false; // built-in skills are never rolled back or rewritten
  const files = learnedFiles(ctx, skill);
  if (!files || skillVersion(files) !== versionId) return false; // already changed since
  const old = await getSnapshot(ctx.brain, cur.prev_version_id);
  if (!old) return false;
  const log = parseLog(files[SKILL_LOG]);
  const reason = `v${log.length} success ${(successRate(cur) * 100).toFixed(0)}% over ${cur.uses} uses vs ${(successRate(prev) * 100).toFixed(0)}% before; restored previous version`;
  log.push(`rollback: ${reason}`);
  const restored: SkillFiles = { ...old, [SKILL_LOG]: renderLog(log) };
  writeSkillFolder(ctx.brain, skill, restored);
  // the restored content picks its own record back up
  const version = await saveSnapshot(ctx.brain, skill, restored);
  await afterSkillWrite(ctx, skill, version, null, restored);
  const row: LearningRow = {
    id: newId("lrn"),
    bot_id: null,
    chat_id: null,
    source: "rollback",
    kind: "skill",
    action: "upsert",
    store: "skills",
    path: skillPath(skill),
    content: restored[SKILL_FILE],
    prev_content: files[SKILL_FILE],
    memory_id: null,
    version_id: version,
    reason,
    status: "applied",
    created_at: nowIso(),
    files_json: JSON.stringify(restored),
    prev_version_id: versionId,
  };
  await insertRow(ctx.db, row);
  await notify(ctx, row);
  return true;
}

// ---------- the Coach: retro after a task ----------

const COACH_SCHEMA = {
  type: "object",
  additionalProperties: false,
  required: ["memory_ops", "skill_ops"],
  properties: {
    memory_ops: {
      type: "array",
      items: {
        type: "object",
        additionalProperties: false,
        required: ["store", "bot", "path", "content", "action", "reason"],
        properties: {
          store: { type: "string", enum: ["you", "team", "bot"] },
          bot: { type: "string", description: "bot name for store=bot, else empty" },
          path: { type: "string" },
          content: { type: "string", description: "full new file content (empty for delete)" },
          action: { type: "string", enum: ["upsert", "delete"] },
          reason: { type: "string" },
        },
      },
    },
    skill_ops: {
      type: "array",
      items: {
        type: "object",
        additionalProperties: false,
        required: ["name", "description", "when_to_use", "body", "changelog", "action", "reason"],
        properties: {
          name: { type: "string" },
          description: { type: "string" },
          when_to_use: { type: "string" },
          body: { type: "string", description: "markdown: steps and checks" },
          changelog: { type: "string" },
          action: { type: "string", enum: ["create", "update"] },
          reason: { type: "string" },
        },
      },
    },
  },
} as const;

export interface RetroInput {
  chatId: string;
  transcript: string;
  signals?: string;
  /** Who is asking, for the learning log: the Coach after a task, a user's edit, an outcome, or the nightly dream. */
  source?: Source;
}

interface CoachOutput {
  memory_ops: { store: "you" | "team" | "bot"; bot: string; path: string; content: string; action: "upsert" | "delete"; reason: string }[];
  skill_ops: { name: string; description: string; when_to_use: string; body: string; changelog: string; action: "create" | "update"; reason: string }[];
}

const TRANSCRIPT_LIMIT = 80_000;

/** Ask the Coach what the team should remember from this task, then apply it. */
export async function runRetro(ctx: Ctx, input: RetroInput): Promise<LearningRow[]> {
  const chat = (await getChat(ctx.db, input.chatId))?.chat;
  const bots: BotRecord[] = [];
  for (const id of chat?.botIds ?? []) {
    const b = await getBot(ctx.db, id);
    if (b) bots.push(b.bot);
  }
  const digest = await buildDigest(ctx.brain, undefined, input.chatId);
  const botMem: string[] = [];
  for (const b of bots) {
    const store = await ensureStore(ctx.brain, "bot", b.id);
    const files = (await listFiles(ctx.brain, store.id, "/")).filter((f) => !f.path.startsWith("/log/")); // the work log is the server's record, not a memory to rewrite
    botMem.push(`### ${b.name} (${b.role})\n` + (files.filter((f) => !f.path.startsWith("/skill-drafts/")).map((f) => `#### ${f.path}\n${f.content}`).join("\n") || "(empty)"));
  }
  let transcript = input.transcript;
  if (transcript.length > TRANSCRIPT_LIMIT) transcript = "[earlier part truncated]\n" + transcript.slice(-TRANSCRIPT_LIMIT);

  const prompt = [
    `<team>\n${bots.map((b) => `- ${b.name}: ${b.role}`).join("\n") || "(unknown)"}\n</team>`,
    `<skills_index>\n${digest.skillsIndex}\n</skills_index>`,
    `<memories>\n${digest.memories.map((m) => `#### ${m.store}${m.path}\n${m.content}`).join("\n") || "(empty)"}\n</memories>`,
    `<bot_memories>\n${botMem.join("\n\n")}\n</bot_memories>`,
    `<signals>\n${input.signals || "(none)"}\n</signals>`,
    `<transcript>\n${transcript}\n</transcript>`,
    "Propose the memory_ops and skill_ops that will make the next task better. Use existing paths and skill names when updating.",
  ].join("\n\n");
  const source = input.source ?? "coach";

  const p = await loadCallParams(ctx.db, { tier: COACH_TIER, maxTokens: 16000, effort: "medium" });
  const res = (await ctx.client.messages.create({
    ...p,
    system: COACH_SYSTEM,
    output_config: { ...p.output_config, format: { type: "json_schema", schema: COACH_SCHEMA as unknown as Record<string, unknown> } },
    messages: [{ role: "user", content: prompt }],
  } as never, { headers: tagHeaders({ source: "coach" }) })) as unknown as Anthropic.Message;
  if (res.stop_reason === "refusal" || res.stop_reason === "max_tokens") return [];
  const text = res.content.flatMap((b) => (b.type === "text" ? [b.text] : [])).join("");
  let out: CoachOutput;
  try {
    out = JSON.parse(text) as CoachOutput;
  } catch {
    return [];
  }

  const byName = new Map(bots.map((b) => [b.name.toLowerCase(), b.id]));
  const rows: LearningRow[] = [];
  for (const m of out.memory_ops ?? []) {
    const botId = m.store === "bot" ? byName.get(m.bot.toLowerCase()) : undefined;
    if (m.store === "bot" && !botId) continue;
    try {
      rows.push(await applyOp(ctx, { kind: "memory", store: m.store, botId, chatId: input.chatId, path: m.path, content: m.content, action: m.action, reason: m.reason }, source));
    } catch (e) {
      console.warn("coach memory op skipped", e);
    }
  }
  for (const s of out.skill_ops ?? []) {
    try {
      rows.push(
        await applyOp(
          ctx,
          { kind: "skill", name: s.name, description: s.description, whenToUse: s.when_to_use, body: s.body, changelog: s.changelog, action: s.action, reason: s.reason, chatId: input.chatId, botId: chat?.leadId },
          source,
        ),
      );
    } catch (e) {
      console.warn("coach skill op skipped", e);
    }
  }
  return rows;
}

// ---------- learning from the user's edits ----------

export interface EditInput {
  chatId: string;
  botId: string;
  before: string;
  after: string;
}

export const EDIT_SIGNALS = (bot: string) =>
  `The user rewrote ${bot}'s reply (before and after are in the transcript). Work out what the edit says about how they want ${bot} to answer: tone, length, format, wording, facts. ` +
  `If it shows a lasting preference, record it in ${bot}'s memory (store "bot", bot "${bot}") at /style.md, merging with what is already there; a fact correction goes in the file it belongs to. ` +
  "If the edit was a one-off fix with no lasting lesson, propose nothing. Never copy the whole reply into memory.";

/** The user corrected a bot's reply: let the Coach turn the difference into a lasting preference. */
export async function learnFromEdit(ctx: Ctx, e: EditInput): Promise<LearningRow[]> {
  const bot = (await getBot(ctx.db, e.botId))?.bot;
  if (!bot) return [];
  const transcript = `[${bot.name}] (original reply):\n${e.before.slice(0, 20_000)}\n\n[user] (what it should have said):\n${e.after.slice(0, 20_000)}`;
  return runRetro(ctx, { chatId: e.chatId, transcript, signals: EDIT_SIGNALS(bot.name), source: "edit" });
}

// ---------- nightly consolidation ----------

const CONSOLIDATE_SCHEMA = {
  type: "object",
  additionalProperties: false,
  required: ["ops"],
  properties: {
    ops: {
      type: "array",
      items: {
        type: "object",
        additionalProperties: false,
        required: ["action", "path", "content", "reason"],
        properties: {
          action: { type: "string", enum: ["upsert", "delete"] },
          path: { type: "string" },
          content: { type: "string" },
          reason: { type: "string" },
        },
      },
    },
  },
} as const;

/** Tidy every memory store that has grown: merge duplicates, drop stale facts. */
export async function consolidateAll(ctx: Ctx, maxStores = 10): Promise<number> {
  const stores = (await ctx.db.prepare("SELECT key, value FROM kv WHERE key LIKE 'store:%'").all<{ key: string; value: string }>()).results
    .map((r) => ({ name: r.key.slice(6), id: r.value }))
    .filter((s) => s.name !== "skills");
  let changed = 0;
  for (const s of stores.slice(0, maxStores)) {
    const files = (await listFiles(ctx.brain, s.id, "/")).filter((f) => !f.path.startsWith("/skill-drafts/") && !f.path.startsWith("/log/"));
    const size = files.reduce((n, f) => n + f.content.length, 0);
    if (files.length < 3 && size < 3000) continue;
    const p = await loadCallParams(ctx.db, { tier: COACH_TIER, maxTokens: 16000, effort: "low" });
    const res = (await ctx.client.messages.create({
      ...p,
      system: CONSOLIDATE_SYSTEM,
      output_config: { ...p.output_config, format: { type: "json_schema", schema: CONSOLIDATE_SCHEMA as unknown as Record<string, unknown> } },
      messages: [{ role: "user", content: `<store name="${s.name}">\n${files.map((f) => `#### ${f.path}\n${f.content}`).join("\n\n")}\n</store>` }],
    } as never, { headers: tagHeaders({ source: "coach" }) })) as unknown as Anthropic.Message;
    if (res.stop_reason !== "end_turn") continue;
    const text = res.content.flatMap((b) => (b.type === "text" ? [b.text] : [])).join("");
    let ops: { action: "upsert" | "delete"; path: string; content: string; reason: string }[] = [];
    try {
      ops = (JSON.parse(text) as { ops: typeof ops }).ops ?? [];
    } catch {
      continue;
    }
    const target = storeTarget(s.name);
    if (!target) continue;
    for (const op of ops) {
      try {
        await applyOp(ctx, { kind: "memory", ...target, path: op.path, content: op.content, action: op.action, reason: op.reason }, "consolidate");
        changed++;
      } catch (e) {
        console.warn("consolidate op skipped", e);
      }
    }
  }
  return changed;
}

/** Map a store name back to (store kind, owner) using the ids we created it with. */
function storeTarget(name: string): { store: "you" | "team" | "bot"; botId?: string; chatId?: string } | null {
  if (name === "you") return { store: "you" };
  // team-/bot- stores are named from slug(id); the kv lookup in applyOp re-derives the same name
  if (name.startsWith("team-")) return { store: "team", chatId: name.slice(5) };
  if (name.startsWith("bot-")) return { store: "bot", botId: name.slice(4) };
  return null;
}

// ---------- cloud runs: pick up what the bots learned on the machine ----------

/**
 * After a cloud run: record every memory file the bots wrote under /mnt/memory (so it shows in the
 * Learning feed and can be undone), forget anything that looks like a secret, and turn skill
 * drafts into skill proposals.
 */
export async function ingestCloudLearning(ctx: Ctx, args: { chatId: string; storeNames: string[]; botIds: string[] }): Promise<number> {
  let n = 0;
  for (const name of args.storeNames) {
    if (name === "skills") continue;
    const storeId = await storeIdByName(ctx.db, name);
    if (!storeId) continue;
    const ownerBot = name.startsWith("bot-") ? args.botIds.find((id) => `bot-${slug(id)}` === name) : undefined;
    for (const c of await syncStore(ctx.brain, storeId)) {
      if (c.path.startsWith("/skill-drafts/")) continue;
      if (c.content && findSecret(c.content)) {
        await forgetMemory(ctx.brain, storeId, c.memoryId);
        await insertRow(ctx.db, { id: newId("lrn"), bot_id: ownerBot ?? null, chat_id: args.chatId, source: "cloud", kind: "memory", action: "upsert", store: name, path: c.path, content: null, prev_content: null, memory_id: c.memoryId, version_id: c.versionId, reason: "removed: looked like a secret", status: "forgotten", created_at: nowIso() });
        continue;
      }
      const row: LearningRow = {
        id: newId("lrn"),
        bot_id: ownerBot ?? null,
        chat_id: args.chatId,
        source: "cloud",
        kind: "memory",
        action: c.operation === "deleted" ? "delete" : "upsert",
        store: name,
        path: c.path,
        content: c.content,
        prev_content: c.prevContent,
        memory_id: c.memoryId,
        version_id: c.versionId,
        reason: "written during a cloud run",
        status: "applied",
        created_at: nowIso(),
      };
      await insertRow(ctx.db, row);
      await notify(ctx, row);
      n++;
    }
  }
  // skill drafts -> proposals (policy decides auto vs ask)
  for (const botId of args.botIds) {
    const store = await ensureStore(ctx.brain, "bot", botId);
    for (const f of await listFiles(ctx.brain, store.id, "/skill-drafts/")) {
      const s = parseSkill(f.content);
      if (s) {
        await applyOp(ctx, { kind: "skill", name: s.name, description: s.description, whenToUse: s.whenToUse, body: s.body, changelog: "drafted during a cloud run", action: "create", reason: `drafted by bot in chat ${args.chatId}`, botId, chatId: args.chatId }, "cloud");
        n++;
      }
      await deleteFile(ctx.brain, store.id, f.path);
    }
  }
  return n;
}
