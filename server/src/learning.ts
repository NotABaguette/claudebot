import type Anthropic from "@anthropic-ai/sdk";
import { tagHeaders } from "./meter.ts";
import type { Brain } from "./brain.ts";
import {
  MAX_MEMORY_BYTES,
  MAX_SKILL_BYTES,
  buildDigest,
  deleteFile,
  ensureStore,
  getVersion,
  findSecret,
  forgetMemory,
  listFiles,
  normPath,
  parseSkill,
  readFile,
  rebuildSkillIndex,
  renderSkill,
  skillPath,
  skillSlug,
  storeIdByName,
  syncStore,
  validateLearnedText,
  writeFile,
} from "./brain.ts";
import { type BotRecord, type Db, addFeed, getBot, getChat, newId } from "./db.ts";
import { bad, notFound, nowIso, slug } from "./http.ts";
import { COACH_MODEL } from "./models.ts";
import { COACH_SYSTEM, CONSOLIDATE_SYSTEM } from "./prompts.ts";

export interface Ctx {
  client: Anthropic;
  db: Db;
  brain: Brain;
}

export type Source = "bot" | "coach" | "cloud" | "consolidate" | "rollback" | "edit" | "outcome" | "dream";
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
}

const DEFAULT_POLICY = { memory: "auto" as Policy, skills: "ask" as Policy };

async function policyFor(db: Db, botId: string | undefined, kind: "memory" | "skill"): Promise<Policy> {
  const bot: BotRecord | undefined = botId ? (await getBot(db, botId))?.bot : undefined;
  const l = bot?.learning ?? {};
  return kind === "memory" ? l.memory ?? DEFAULT_POLICY.memory : l.skills ?? DEFAULT_POLICY.skills;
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
      `INSERT INTO learning (id, bot_id, chat_id, source, kind, action, store, path, content, prev_content, memory_id, version_id, reason, status, created_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    )
    .bind(r.id, r.bot_id, r.chat_id, r.source, r.kind, r.action, r.store, r.path, r.content, r.prev_content, r.memory_id, r.version_id, r.reason, r.status, r.created_at)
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

/** Build the final skill file text for a skill op, carrying the changelog forward. */
async function renderSkillOp(ctx: Ctx, op: SkillOp): Promise<{ path: string; content: string; existing: string | null }> {
  const skills = await ensureStore(ctx.brain, "skills");
  const path = skillPath(op.name);
  const existing = await readFile(ctx.brain, skills.id, path);
  const prev = existing ? parseSkill(existing.content) : null;
  const changelog = prev?.changelog ?? [];
  const v = changelog.length + 1;
  changelog.push(`v${v}: ${op.changelog?.trim() || (prev ? "updated" : "created")} (${op.reason.slice(0, 160)})`);
  const content = renderSkill(
    { name: skillSlug(op.name), description: op.description, whenToUse: op.whenToUse, body: op.body },
    changelog,
  );
  return { path, content, existing: existing?.content ?? null };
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
    if (policy === "off" && source !== "consolidate" && source !== "rollback") return reject(ctx, row, "learning is off for this bot");
    if (policy === "ask" && source !== "consolidate" && source !== "rollback") {
      await insertRow(ctx.db, row);
      await notify(ctx, row);
      return row;
    }
    return commit(ctx, row);
  }

  // skill
  const skills = await ensureStore(ctx.brain, "skills");
  const { path, content, existing } = await renderSkillOp(ctx, op);
  const row: LearningRow = { ...base, action: "upsert", store: skills.name, path, content, prev_content: existing, status: "pending" };
  const problem = validateLearnedText(content, MAX_SKILL_BYTES);
  if (problem) return reject(ctx, row, problem);
  if (policy === "off" && source !== "rollback") return reject(ctx, row, "learning is off for this bot");
  if (policy === "ask" && source !== "rollback") {
    await insertRow(ctx.db, row);
    await notify(ctx, row);
    return row;
  }
  return commit(ctx, row);
}

async function reject(ctx: Ctx, row: LearningRow, why: string): Promise<LearningRow> {
  const r = { ...row, status: "rejected" as const, reason: `${row.reason ?? ""} [rejected: ${why}]`.trim(), content: findSecret(row.content ?? "") ? null : row.content };
  await insertRow(ctx.db, r);
  return r;
}

async function notify(ctx: Ctx, row: LearningRow): Promise<void> {
  await addFeed(ctx.db, row.chat_id, "learning", { id: row.id, status: row.status, kind: row.kind, store: row.store, path: row.path, source: row.source, botId: row.bot_id, reason: row.reason });
}

/** Write the change to the store and record it as applied. */
async function commit(ctx: Ctx, row: LearningRow, existingRow = false): Promise<LearningRow> {
  const storeId = await storeIdByName(ctx.db, row.store);
  if (!storeId) bad(`unknown store ${row.store}`);
  let applied: LearningRow;
  if (row.action === "delete") {
    const { prevContent, memoryId } = await deleteFile(ctx.brain, storeId, row.path);
    applied = { ...row, prev_content: prevContent, memory_id: memoryId, status: "applied" };
  } else {
    const { file, prevContent } = await writeFile(ctx.brain, storeId, row.path, row.content ?? "");
    applied = { ...row, prev_content: row.kind === "skill" ? row.prev_content ?? prevContent : prevContent, memory_id: file.id, version_id: file.versionId, status: "applied" };
    if (row.kind === "skill") await afterSkillWrite(ctx, storeId, row.path, file.versionId);
  }
  if (existingRow) await updateRow(ctx.db, row.id, { status: applied.status, prev_content: applied.prev_content, memory_id: applied.memory_id, version_id: applied.version_id });
  else await insertRow(ctx.db, applied);
  await notify(ctx, applied);
  return applied;
}

async function afterSkillWrite(ctx: Ctx, skillsStoreId: string, path: string, versionId: string): Promise<void> {
  await rebuildSkillIndex(ctx.brain, skillsStoreId);
  const name = path.replace(/^\//, "").replace(/\.md$/, "");
  const prev = await ctx.db
    .prepare("SELECT version_id FROM skill_stats WHERE skill = ? ORDER BY created_at DESC, rowid DESC LIMIT 1")
    .bind(name)
    .first<{ version_id: string }>();
  await ctx.db
    .prepare("INSERT OR IGNORE INTO skill_stats (skill, version_id, prev_version_id, created_at) VALUES (?, ?, ?, ?)")
    .bind(name, versionId, prev?.version_id ?? null, nowIso())
    .run();
}

// ---------- learning feed actions ----------

export async function approve(ctx: Ctx, id: string): Promise<LearningRow> {
  const row = await getRow(ctx.db, id);
  if (row.status !== "pending") bad(`entry is ${row.status}, not pending`);
  if (row.kind === "skill") {
    // re-render against the current file so a concurrent change isn't lost
    const storeId = await storeIdByName(ctx.db, row.store);
    const current = storeId ? await readFile(ctx.brain, storeId, row.path) : null;
    row.prev_content = current?.content ?? null;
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
  if (row.prev_content === null) await deleteFile(ctx.brain, storeId, row.path);
  else await writeFile(ctx.brain, storeId, row.path, row.prev_content);
  if (row.kind === "skill") await rebuildSkillIndex(ctx.brain, storeId);
  await updateRow(ctx.db, id, { status: "undone" });
  return { ...row, status: "undone" };
}

/** Delete the memory and redact all of its stored versions. */
export async function forget(ctx: Ctx, id: string): Promise<LearningRow> {
  const row = await getRow(ctx.db, id);
  const storeId = await storeIdByName(ctx.db, row.store);
  if (!storeId) bad(`unknown store ${row.store}`);
  const memoryId = row.memory_id ?? (await readFile(ctx.brain, storeId, row.path))?.id;
  if (memoryId) await forgetMemory(ctx.brain, storeId, memoryId);
  if (row.kind === "skill") await rebuildSkillIndex(ctx.brain, storeId);
  await updateRow(ctx.db, id, { status: "forgotten", content: null, prev_content: null });
  return { ...row, status: "forgotten", content: null, prev_content: null };
}

export async function listLearning(db: Db, limit = 100, status?: string): Promise<LearningRow[]> {
  const q = status
    ? db.prepare("SELECT * FROM learning WHERE status = ? ORDER BY created_at DESC, rowid DESC LIMIT ?").bind(status, limit)
    : db.prepare("SELECT * FROM learning ORDER BY created_at DESC, rowid DESC LIMIT ?").bind(limit);
  return (await q.all<LearningRow>()).results;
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

  const skills = await ensureStore(ctx.brain, "skills");
  const path = `/${skill}.md`;
  const current = await readFile(ctx.brain, skills.id, path);
  if (!current || current.versionId !== versionId) return false; // already changed since
  const old = await getVersion(ctx.brain, cur.prev_version_id);
  if (!old?.content) return false;
  const parsed = parseSkill(old.content);
  const reason = `v${(parseSkill(current.content)?.changelog.length ?? 0)} success ${(successRate(cur) * 100).toFixed(0)}% over ${cur.uses} uses vs ${(successRate(prev) * 100).toFixed(0)}% before; restored previous version`;
  const content = parsed ? renderSkill(parsed, [...parsed.changelog, `rollback: ${reason}`]) : old.content;
  const { file } = await writeFile(ctx.brain, skills.id, path, content);
  await rebuildSkillIndex(ctx.brain, skills.id);
  // the restored text starts a fresh stats row, linked to the version it replaced
  await ctx.db
    .prepare("INSERT OR IGNORE INTO skill_stats (skill, version_id, prev_version_id, created_at) VALUES (?, ?, ?, ?)")
    .bind(skill, file.versionId, null, nowIso())
    .run();
  const row: LearningRow = {
    id: newId("lrn"),
    bot_id: null,
    chat_id: null,
    source: "rollback",
    kind: "skill",
    action: "upsert",
    store: skills.name,
    path,
    content,
    prev_content: current.content,
    memory_id: file.id,
    version_id: file.versionId,
    reason,
    status: "applied",
    created_at: nowIso(),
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
    const files = await listFiles(ctx.brain, store.id, "/");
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

  const res = await ctx.client.messages.create({
    model: COACH_MODEL,
    max_tokens: 16000,
    system: COACH_SYSTEM,
    output_config: { effort: "medium", format: { type: "json_schema", schema: COACH_SCHEMA as unknown as Record<string, unknown> } },
    messages: [{ role: "user", content: prompt }],
  }, { headers: tagHeaders({ source: "coach" }) });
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
    const files = (await listFiles(ctx.brain, s.id, "/")).filter((f) => !f.path.startsWith("/skill-drafts/"));
    const size = files.reduce((n, f) => n + f.content.length, 0);
    if (files.length < 3 && size < 3000) continue;
    const res = await ctx.client.messages.create({
      model: COACH_MODEL,
      max_tokens: 16000,
      system: CONSOLIDATE_SYSTEM,
      output_config: { effort: "low", format: { type: "json_schema", schema: CONSOLIDATE_SCHEMA as unknown as Record<string, unknown> } },
      messages: [{ role: "user", content: `<store name="${s.name}">\n${files.map((f) => `#### ${f.path}\n${f.content}`).join("\n\n")}\n</store>` }],
    }, { headers: tagHeaders({ source: "coach" }) });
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
