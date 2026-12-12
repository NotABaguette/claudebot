import { existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { audit } from "./audit.ts";
import {
  type Brain,
  FORGE_PACK,
  MAX_SKILL_FILES,
  MAX_SKILL_FILE_BYTES,
  SKILL_FILE,
  SKILL_SERVER,
  type SkillFiles,
  findSkill,
  listSkills,
  parseSkillServer,
  readSkillFiles,
  rebuildSkillIndex,
  saveSnapshot,
  serverName,
  skillSlug,
  skillVersion,
  validateSkillFiles,
  writeForgeSkill,
  writeSkillFolder,
} from "./brain.ts";
import type { Ctx } from "./context.ts";
import { type ChatRecord, addFeed, getBot, getChat, kvGet, kvSet, newId } from "./db.ts";
import { bad, nowIso } from "./http.ts";
import { type LearningRow, type SkillMeta, type Source, applyOp } from "./learning.ts";
import { probeStdio } from "./mcphub.ts";
import { teamBox } from "./team.ts";

/**
 * How the team improves itself.
 *
 * - While they work, bots build skills (a folder: instructions, scripts, maybe a tool server) in the workspace
 *   and publish them: publishSkill checks the folder for real (it starts the server, runs the skill's own
 *   check) and hands it to the learning feed, where the user's setting decides whether it goes live at once.
 * - Bots report what is broken around them (reportProblem) instead of working around it silently.
 * - A practice session is an ordinary run whose task is the team itself: it gets the evidence of the last day
 *   as files (runs, conversations, ratings and corrections, reported problems, how each skill and tool is
 *   doing) and changes skills, tools and memory through the same checks. Its own guide is a skill too
 *   (improve-the-team), so the way the team improves is itself open to improvement.
 */

// ---------- publishing a skill built on the machine ----------

export const DRAFTS = ".forge/skills";
const SKIP_DIRS = new Set(["node_modules", "__pycache__", ".git", ".venv", "venv"]);

/** Read a draft folder from the workspace. Returns the files, or what is wrong with it. */
export function readDraft(hostDir: string): { files: SkillFiles } | { problem: string } {
  if (!existsSync(hostDir)) return { problem: "there is no folder for it yet" };
  const files: SkillFiles = {};
  const walk = (sub: string): string | null => {
    for (const name of readdirSync(join(hostDir, sub)).sort()) {
      const rel = sub ? `${sub}/${name}` : name;
      const st = lstatSync(join(hostDir, rel));
      if (st.isSymbolicLink() || name.startsWith(".")) continue;
      if (st.isDirectory()) {
        if (SKIP_DIRS.has(name)) continue;
        const p = walk(rel);
        if (p) return p;
        continue;
      }
      if (!st.isFile()) continue;
      if (st.size > MAX_SKILL_FILE_BYTES) return `${rel} is ${st.size} bytes; a skill file can be ${MAX_SKILL_FILE_BYTES} at most. Keep large files in /workspace and point to them`;
      const buf = readFileSync(join(hostDir, rel));
      if (buf.includes(0)) return `${rel} is a binary file; a skill holds text files. Keep it in /workspace and point to it`;
      files[rel] = buf.toString("utf8");
      if (Object.keys(files).length > MAX_SKILL_FILES) return `too many files (at most ${MAX_SKILL_FILES})`;
    }
    return null;
  };
  const problem = walk("");
  return problem ? { problem } : { files };
}

export interface PublishInput {
  chatId: string;
  name: string;
  reason: string;
  botId?: string;
  runId?: string;
  source?: Source;
}

/**
 * Check a skill a bot built in /workspace/.forge/skills/<name>/ and hand it to the learning feed. Every refusal
 * says what to fix, so the bot can fix it and publish again.
 */
export async function publishSkill(ctx: Ctx, input: PublishInput): Promise<{ ok: boolean; text: string; row?: LearningRow }> {
  const name = skillSlug(input.name);
  if (!input.reason?.trim()) return { ok: false, text: "Say in `reason` what this skill is for and what showed it is needed." };
  const { box } = await teamBox(ctx, input.chatId);
  const draft = readDraft(join(box.hostDir, DRAFTS, name));
  const where = `/workspace/${DRAFTS}/${name}`;
  if ("problem" in draft) return { ok: false, text: `Not published: ${draft.problem} (${where}).` };
  const problem = validateSkillFiles(name, draft.files);
  if (problem) return { ok: false, text: `Not published: ${problem}.` };

  const meta: SkillMeta = { runId: input.runId };
  const server = parseSkillServer(draft.files[SKILL_SERVER]);
  if (server && typeof server !== "string") {
    try {
      meta.tools = await probeStdio(ctx, input.chatId, { ...server, cwd: where });
    } catch (e) {
      return { ok: false, text: `Not published: its tool server failed to start from ${where}. ${(e as Error).message}` };
    }
    if (!meta.tools.length) return { ok: false, text: "Not published: the tool server started but offers no tools." };
  }
  if (draft.files["check.sh"]) {
    let out = "";
    const r = await ctx.runtime.shell(box, `cd ${JSON.stringify(`${box.workspaceRoot}/${DRAFTS}/${name}`)} && bash check.sh`, { timeoutS: 120, onOutput: (_s, d) => (out = (out + d).slice(-4000)) });
    if (r.code !== 0) return { ok: false, text: `Not published: check.sh ${r.timedOut ? "timed out after 120 s" : `exited ${r.code}`}.\n${out.trim().slice(-2000) || "(no output)"}` };
    meta.check = out.trim().slice(-500) || "passed";
  }

  const existed = findSkill(ctx.brain, name)?.origin === "learned";
  const row = await applyOp(
    ctx,
    { kind: "skill", name, description: "", whenToUse: "", body: "", folder: draft.files, action: existed ? "update" : "create", changelog: input.reason.trim().slice(0, 200), reason: input.reason.trim(), botId: input.botId, chatId: input.chatId, meta },
    input.source ?? "bot",
  );
  await audit(ctx.db, { actor: "bot", action: "skill.publish", target: name, detail: { status: row.status, chat: input.chatId, tools: meta.tools?.map((t) => t.name) }, runId: input.runId });
  const tools = meta.tools?.length ? ` Its tools (${meta.tools.map((t) => `mcp__${serverName(name)}__${t.name}`).join(", ")}) are available from the next run, and in chat through find_tools.` : "";
  if (row.status === "applied") return { ok: true, row, text: `Published ${name}: it is in the skills library now.${tools}` };
  if (row.status === "pending") return { ok: true, row, text: `Submitted ${name}. The user reviews it before it goes live, so it is waiting in their Learning list; your part is done. Mention it in your report.` };
  return { ok: false, row, text: `Not published: ${row.reason ?? "refused by the guardrails"}.` };
}

// ---------- problems bots report ----------

export interface Problem {
  id: string;
  chat_id: string | null;
  run_id: string | null;
  bot: string | null;
  what: string;
  details: string | null;
  status: "open" | "reviewed" | "dismissed";
  created_at: string;
}

export const PROBLEMS_PER_RUN = 8;

export async function reportProblem(ctx: Ctx, p: { chatId: string; runId?: string; bot?: string; what: string; details?: string }): Promise<string> {
  const what = p.what.trim().replace(/\s+/g, " ").slice(0, 300);
  if (!what) return "Say what is wrong in `what`.";
  if (p.runId) {
    const n = await ctx.db.prepare("SELECT COUNT(*) AS n FROM problems WHERE run_id = ?").bind(p.runId).first<{ n: number }>();
    if ((n?.n ?? 0) >= PROBLEMS_PER_RUN) return "Noted already: this run has reported enough problems. Put the rest in your report.";
  }
  const id = newId("prob");
  await ctx.db
    .prepare("INSERT INTO problems (id, chat_id, run_id, bot, what, details, status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'open', ?)")
    .bind(id, p.chatId, p.runId ?? null, p.bot ?? null, what, p.details?.trim().slice(0, 4000) || null, nowIso())
    .run();
  await addFeed(ctx.db, p.chatId, "problem", { id, runId: p.runId, bot: p.bot, what });
  return "Noted. The user and the team's next practice session will see it. Carry on as best you can.";
}

export async function listProblems(ctx: Ctx, status?: string): Promise<Problem[]> {
  const q = status ? ctx.db.prepare("SELECT * FROM problems WHERE status = ? ORDER BY created_at DESC LIMIT 200").bind(status) : ctx.db.prepare("SELECT * FROM problems ORDER BY created_at DESC LIMIT 200");
  return (await q.all<Problem>()).results;
}

export async function setProblemStatus(ctx: Ctx, id: string, status: Problem["status"]): Promise<void> {
  if (!["open", "reviewed", "dismissed"].includes(status)) bad("status: open, reviewed or dismissed");
  await ctx.db.prepare("UPDATE problems SET status = ? WHERE id = ?").bind(status, id).run();
}

// ---------- settings ----------

export type ImproveMode = "off" | "coach" | "practice";
export interface ImproveSettings {
  /** off: nothing overnight. coach: one review call per team. practice: a practice session on the team machine. */
  mode: ImproveMode;
  /** The most one practice session may spend. */
  budgetUsd: number;
  /**
   * Whether bots may change skill instructions without the user's review (bots with their own skills setting
   * keep it). Off by default: changes wait in Learning.
   */
  autoSkills: boolean;
  /**
   * Whether a bot that may learn on its own can also publish code (scripts, tool servers) without the user's
   * review. Off by default: published code runs on every team's machine.
   */
  autoTools: boolean;
}

export const IMPROVE_DEFAULT: ImproveSettings = { mode: "practice", budgetUsd: 1, autoSkills: false, autoTools: false };

export async function getImprove(ctx: { db: Ctx["db"] }): Promise<ImproveSettings> {
  const raw = await kvGet(ctx.db, "improve");
  try {
    const s = raw ? (JSON.parse(raw) as Partial<ImproveSettings>) : {};
    return { mode: s.mode && ["off", "coach", "practice"].includes(s.mode) ? s.mode : IMPROVE_DEFAULT.mode, budgetUsd: Number.isFinite(s.budgetUsd) && s.budgetUsd! > 0 ? Math.min(s.budgetUsd!, 20) : IMPROVE_DEFAULT.budgetUsd, autoSkills: !!s.autoSkills, autoTools: !!s.autoTools };
  } catch {
    return IMPROVE_DEFAULT;
  }
}

export async function setImprove(ctx: Ctx, patch: Partial<ImproveSettings>): Promise<ImproveSettings> {
  const cur = await getImprove(ctx);
  if (patch.mode !== undefined && !["off", "coach", "practice"].includes(patch.mode)) bad("mode: off, coach or practice");
  if (patch.budgetUsd !== undefined && !(Number.isFinite(patch.budgetUsd) && patch.budgetUsd > 0 && patch.budgetUsd <= 20)) bad("budgetUsd: between 0 and 20");
  const next: ImproveSettings = {
    mode: patch.mode ?? cur.mode,
    budgetUsd: patch.budgetUsd ?? cur.budgetUsd,
    autoSkills: patch.autoSkills === undefined ? cur.autoSkills : !!patch.autoSkills,
    autoTools: patch.autoTools === undefined ? cur.autoTools : !!patch.autoTools,
  };
  await kvSet(ctx.db, "improve", JSON.stringify(next));
  await audit(ctx.db, { actor: "app", action: "improve.set", target: "improve", detail: next });
  return next;
}

// ---------- evidence: what happened, as files the practice session reads ----------

function parseOutcome(raw: string | null): { result: string; note?: string; source?: string } | null {
  if (!raw) return null;
  try {
    return JSON.parse(raw) as { result: string; note?: string; source?: string };
  } catch {
    return null;
  }
}

const RUN_ROOM = 24_000;
const CHAT_ROOM = 60_000;

function clip(s: string, room: number): string {
  if (s.length <= room) return s;
  const head = Math.floor(room / 3);
  return `${s.slice(0, head)}\n\n[… ${s.length - room} characters left out …]\n\n${s.slice(s.length - (room - head))}`;
}

interface RunItem {
  kind: string;
  bot?: string;
  to?: string;
  text?: string;
  status?: string;
}

function runPage(run: { id: string; title: string | null; status: string; outcome: string | null; cost_usd: number; kind: string; created_at: string; finished_at: string | null }, items: RunItem[]): string {
  const o = parseOutcome(run.outcome);
  const lines = [
    `# ${run.title ?? run.id}`,
    "",
    `- run: ${run.id} (${run.kind})`,
    `- ended: ${run.status}${run.finished_at ? ` at ${run.finished_at}` : ""}, cost $${run.cost_usd.toFixed(2)}`,
    `- the user's verdict: ${o ? `${o.result}${o.note ? ` ("${o.note}")` : ""}${o.source === "github" ? " (from GitHub)" : ""}` : "none given"}`,
    "",
    "## What happened, in order",
    "",
  ];
  for (const i of items) {
    if (i.kind === "message") lines.push(`[${i.bot ?? "?"}]: ${i.text ?? ""}`, "");
    else if (i.kind === "handoff") lines.push(`[${i.bot ?? "?"} -> ${i.to ?? "?"}]: ${i.text ?? ""}`, "");
    else if (i.kind === "activity") lines.push(`  ${i.status === "error" ? "✗" : "·"} ${i.bot ?? ""}: ${i.text ?? ""}`);
    else if (i.kind === "approval") lines.push(`  ? waited for the user's approval: ${i.text ?? ""}`);
    else if (i.kind === "status" && i.text) lines.push(`  (${i.status}: ${i.text})`);
  }
  return clip(lines.join("\n"), RUN_ROOM) + "\n";
}

interface EntryJson {
  id: string;
  kind: string;
  botId?: string;
  text: string;
  at: string;
  turn?: { messages: { role: string; content: unknown }[] };
}

function toolsOf(e: EntryJson): string {
  const counts = new Map<string, number>();
  let errors = 0;
  for (const m of e.turn?.messages ?? []) {
    if (!Array.isArray(m.content)) continue;
    for (const b of m.content as { type: string; name?: string; input?: { name?: string; tool?: string }; is_error?: boolean }[]) {
      if (b.type === "tool_use" && b.name) {
        const label = b.name === "load_skill" ? `load_skill(${b.input?.name ?? ""})` : b.name === "call_tool" ? `call_tool(${b.input?.tool ?? ""})` : b.name;
        counts.set(label, (counts.get(label) ?? 0) + 1);
      }
      if (b.type === "tool_result" && b.is_error) errors++;
    }
  }
  if (!counts.size) return "";
  return `  tools: ${[...counts].map(([n, c]) => (c > 1 ? `${n}×${c}` : n)).join(", ")}${errors ? ` (${errors} failed)` : ""}`;
}

export interface Evidence {
  dir: string;
  since: string;
  runs: number;
  replies: number;
  signals: number;
  problems: number;
}

/** Write what happened in a chat since `since` into the team's workspace. Counts say whether there is anything to learn from. */
export async function collectEvidence(ctx: Ctx, chat: ChatRecord, since: string, hostDir: string, stamp: string): Promise<Evidence> {
  const rel = `.forge/improve/${stamp}`;
  const dir = join(hostDir, rel);
  rmSync(dir, { recursive: true, force: true });
  mkdirSync(join(dir, "runs"), { recursive: true });
  const write = (name: string, text: string) => {
    mkdirSync(dirname(join(dir, name)), { recursive: true });
    writeFileSync(join(dir, name), text, "utf8");
  };
  const names = new Map<string, string>();
  for (const id of chat.botIds) names.set(id, (await getBot(ctx.db, id))?.bot.name ?? "Bot");

  // runs
  const runs = (
    await ctx.db
      .prepare("SELECT id, title, status, outcome, cost_usd, kind, created_at, finished_at FROM runs WHERE chat_id = ? AND finished_at IS NOT NULL AND finished_at > ? AND kind != 'improve' AND status != 'stopped' ORDER BY finished_at DESC LIMIT 20")
      .bind(chat.id, since)
      .all<{ id: string; title: string | null; status: string; outcome: string | null; cost_usd: number; kind: string; created_at: string; finished_at: string | null }>()
  ).results;
  const runIndex: string[] = [];
  let runCount = 0;
  for (const r of runs) {
    const items = (await ctx.db.prepare("SELECT json FROM run_events WHERE run_id = ? ORDER BY seq").bind(r.id).all<{ json: string }>()).results.map((x) => JSON.parse(x.json) as RunItem);
    if (items.some((i) => i.kind === "message" && i.text?.trim() === "HEARTBEAT_OK")) continue; // a quiet check-in teaches nothing
    write(`runs/${r.id}.md`, runPage(r, items));
    const o = parseOutcome(r.outcome);
    runIndex.push(`- runs/${r.id}.md: "${(r.title ?? "").slice(0, 80)}" ended ${r.status}${o ? `, the user said ${o.result}` : ""}, ${items.filter((i) => i.status === "error").length} failed steps`);
    runCount++;
  }

  // the conversation, with what the user thought of each answer
  const rows = (await ctx.db.prepare("SELECT json, cut_at FROM lane_entries WHERE chat_id = ? ORDER BY seq DESC LIMIT 400").bind(chat.id).all<{ json: string; cut_at: string | null }>()).results.reverse();
  const fresh = rows.map((r) => ({ e: JSON.parse(r.json) as EntryJson, cut: !!r.cut_at })).filter((x) => x.e.at > since);
  const ratings = new Map<string, { rating: number; correction: string | null }>();
  for (const x of fresh) {
    const f = await ctx.db.prepare("SELECT rating, correction FROM feedback WHERE message_id = ?").bind(x.e.id).first<{ rating: number; correction: string | null }>();
    if (f) ratings.set(x.e.id, f);
  }
  let replies = 0;
  let signals = 0;
  const talk: string[] = [];
  for (const { e, cut } of fresh) {
    if ((e as { silent?: boolean }).silent) continue;
    if (e.kind === "user") talk.push(`[You]: ${e.text}${cut ? "  (the user rewrote or re-sent this message)" : ""}`, "");
    else if (e.kind === "bot") {
      replies++;
      const f = ratings.get(e.id);
      const marks = [f?.rating === 1 ? "the user rated this 👍" : "", f?.rating === -1 ? "the user rated this 👎" : "", f?.correction ? `the user's correction: ${f.correction}` : "", cut ? "the user threw this answer away and asked again" : ""].filter(Boolean);
      if (f?.rating === -1 || f?.correction || cut) signals++;
      talk.push(`[${names.get(e.botId ?? "") ?? "Bot"}]: ${e.text}`);
      const t = toolsOf(e);
      if (t) talk.push(t);
      if (marks.length) talk.push(`  >> ${marks.join("; ")}`);
      talk.push("");
    } else if (e.kind === "handoff") talk.push(`[${names.get(e.botId ?? "") ?? "Bot"} handed off]: ${e.text}`, "");
    else if (e.kind === "note") talk.push(`[Note]: ${e.text}`, "");
  }
  const edits = (await ctx.db.prepare("SELECT reason, path, created_at FROM learning WHERE chat_id = ? AND source = 'edit' AND created_at > ? ORDER BY created_at").bind(chat.id, since).all<{ reason: string | null; path: string; created_at: string }>()).results;
  signals += edits.length;
  if (talk.length) write("chat.md", `# The conversation since ${since}\n\nLines starting with >> are what the user thought of the answer above them.\n\n${clip(talk.join("\n"), CHAT_ROOM)}\n`);

  // problems bots reported
  const problems = (await ctx.db.prepare("SELECT * FROM problems WHERE status = 'open' AND (chat_id = ? OR chat_id IS NULL) ORDER BY created_at").bind(chat.id).all<Problem>()).results;
  if (problems.length) write("problems.md", `# Problems bots reported\n\n${problems.map((p) => `## ${p.what}\n- by ${p.bot ?? "a bot"}${p.run_id ? ` in run ${p.run_id}` : ""} at ${p.created_at}\n${p.details ? `\n${p.details}\n` : ""}`).join("\n")}`);

  // how each skill and tool is doing
  const skillLines: string[] = [];
  for (const s of listSkills(ctx.brain)) {
    const files = readSkillFiles(ctx.brain, s.dir);
    const version = files ? skillVersion(files) : "";
    const all = (await ctx.db.prepare("SELECT version_id, prev_version_id, uses, ups, downs, created_at FROM skill_stats WHERE skill = ? ORDER BY created_at, rowid").bind(s.name).all<{ version_id: string; prev_version_id: string | null; uses: number; ups: number; downs: number; created_at: string }>()).results;
    const cur = all.find((r) => r.version_id === version);
    const before = cur?.prev_version_id ? all.find((r) => r.version_id === cur.prev_version_id) : undefined;
    const total = all.reduce((n, r) => n + r.uses, 0);
    skillLines.push(
      `- ${s.name} (${s.origin === "pack" ? "installed, read-only" : "learned"}; ${all.length || 1} version${all.length > 1 ? "s" : ""}): opened ${total} time${total === 1 ? "" : "s"} in all` +
        (cur ? `; this version ${cur.uses} uses, ${cur.ups} 👍, ${cur.downs} 👎` : "; this version not used yet") +
        (before ? `; the one before ${before.uses} uses, ${before.ups} 👍, ${before.downs} 👎` : ""),
    );
  }
  const toolRows = (await ctx.db.prepare("SELECT tool, calls, errors, last_error, last_used FROM tool_stats ORDER BY tool").all<{ tool: string; calls: number; errors: number; last_error: string | null; last_used: string | null }>()).results;
  write(
    "skills.md",
    `# How the skills and tools are doing\n\nThe library is at /mnt/memory/skills/ (INDEX.md lists it).\n\n## Skills\n${skillLines.join("\n") || "(none yet)"}\n\n## Tools\n${
      toolRows.map((t) => `- ${t.tool}: ${t.calls} calls, ${t.errors} failed${t.last_error ? `; last error: ${t.last_error.replace(/\s+/g, " ").slice(0, 200)}` : ""}`).join("\n") || "(no tool has been called yet)"
    }\n`,
  );

  // what was already tried, so a refused change isn't proposed again
  const past = (await ctx.db.prepare("SELECT kind, path, source, status, reason, created_at FROM learning WHERE (chat_id = ? OR chat_id IS NULL) AND created_at > ? ORDER BY created_at DESC LIMIT 40").bind(chat.id, new Date(Date.parse(since) - 6 * 86_400_000).toISOString()).all<{ kind: string; path: string; source: string; status: string; reason: string | null; created_at: string }>()).results;
  if (past.length) write("learning.md", `# Recent changes to memory and skills\n\nrejected and undone ones were turned down by the user or the guardrails: don't propose them again as they were.\n\n${past.map((l) => `- ${l.created_at.slice(0, 10)} ${l.status}: ${l.kind} ${l.path} (from ${l.source})${l.reason ? `: ${l.reason.replace(/\s+/g, " ").slice(0, 200)}` : ""}`).join("\n")}\n`);

  write(
    "README.md",
    [
      `# Evidence since ${since}`,
      "",
      `Team: ${chat.title} (${[...names.values()].join(", ")}).`,
      "",
      runCount ? `## Runs (${runCount})\n${runIndex.join("\n")}` : "## Runs\nNone finished in this period.",
      "",
      talk.length ? `## chat.md\nThe conversation: ${replies} bot repl${replies === 1 ? "y" : "ies"}, ${signals} the user rated down, corrected, edited or threw away.` : "## Conversation\nNothing was said in chat in this period.",
      edits.length ? `\nThe user rewrote ${edits.length} repl${edits.length === 1 ? "y" : "ies"} (already turned into preferences: see learning.md).` : "",
      "",
      problems.length ? `## problems.md\n${problems.length} open problem report${problems.length === 1 ? "" : "s"} from bots.` : "## Problems\nNo open problem reports.",
      "",
      "## skills.md\nHow often each skill and tool was used and how it went.",
      past.length ? "\n## learning.md\nWhat was changed lately, and what the user turned down." : "",
      "",
    ].join("\n"),
  );
  return { dir: `/workspace/${rel}`, since, runs: runCount, replies, signals, problems: problems.length };
}

// ---------- the practice session ----------

export function practicePrompt(e: Evidence, budgetUsd: number): string {
  return [
    `Practice session. Nobody is waiting on this: the aim is to make this team better at the work it really does, using what happened since ${e.since}.`,
    `The evidence is in ${e.dir}/ (start with README.md): the runs and the conversation since then, what the user rated down, corrected or asked to redo, problems bots reported, and how each skill and tool has been doing.`,
    'The skill "improve-the-team" in the skills library says which changes are worth making and how to publish them.',
    `You are done when each change you made traces back to something in the evidence, anything with code in it was run and worked, and your last message tells the user in a few lines what you changed and why. Changing nothing is a fine result when the evidence doesn't call for it. This session has about $${budgetUsd.toFixed(2)} to spend.`,
  ].join("\n\n");
}

const lastKey = (chatId: string) => `improve:last:${chatId}`;

/**
 * Start a practice session for one chat, if there is anything to learn from since the last one.
 * `start` queues the run (agents.startRun, passed in so this module doesn't import the run engine).
 */
export async function startPractice(
  ctx: Ctx,
  chatId: string,
  start: (input: { chatId: string; botId: string; prompt: string; budgetUsd: number }) => Promise<{ runId: string }>,
  o: { manual?: boolean; now?: Date } = {},
): Promise<{ runId?: string; skipped?: string; evidence?: Evidence }> {
  const chat = (await getChat(ctx.db, chatId))?.chat;
  if (!chat) bad("no such chat");
  const busy = await ctx.db.prepare("SELECT 1 FROM runs WHERE chat_id = ? AND kind = 'improve' AND status IN ('queued', 'running', 'waiting')").bind(chatId).first();
  if (busy) return { skipped: "a practice session is already running for this team" };
  const now = o.now ?? new Date();
  const last = await kvGet(ctx.db, lastKey(chatId));
  const floor = new Date(now.getTime() - (o.manual ? 7 : 1) * 86_400_000).toISOString();
  const since = last && last > floor ? last : floor;
  const settings = await getImprove(ctx);
  const { box } = await teamBox(ctx, chatId);
  const stamp = now.toISOString().slice(0, 16).replace(/[:T]/g, "-");
  const evidence = await collectEvidence(ctx, chat, since, box.hostDir, stamp);
  if (!evidence.runs && !evidence.replies && !evidence.problems) {
    rmSync(join(box.hostDir, ".forge", "improve", stamp), { recursive: true, force: true });
    return { skipped: "nothing happened since the last session", evidence };
  }
  // the Lead, or failing that a teammate who can use the machine: a session that can't write can't improve anything
  const order = [...(chat.leadId ? [chat.leadId] : []), ...chat.botIds.filter((id) => id !== chat.leadId)];
  let botId: string | undefined;
  for (const id of order) {
    if (((await getBot(ctx.db, id))?.bot.machine ?? "askRisky") !== "off") {
      botId = id;
      break;
    }
  }
  if (!botId) {
    rmSync(join(box.hostDir, ".forge", "improve", stamp), { recursive: true, force: true });
    return { skipped: "no bot on this team may use the machine, and a practice session needs one that can", evidence };
  }
  const { runId } = await start({ chatId, botId, prompt: practicePrompt(evidence, settings.budgetUsd), budgetUsd: settings.budgetUsd });
  await kvSet(ctx.db, lastKey(chatId), now.toISOString());
  await audit(ctx.db, { actor: o.manual ? "app" : "scheduler", action: "improve.start", target: chatId, detail: { runs: evidence.runs, replies: evidence.replies, signals: evidence.signals, problems: evidence.problems }, runId });
  return { runId, evidence };
}

/** The chats that did something since yesterday: the ones worth a practice session tonight. */
export async function activeChats(ctx: Ctx, now = new Date()): Promise<string[]> {
  const since = new Date(now.getTime() - 86_400_000).toISOString();
  const ids = new Set<string>();
  for (const r of (await ctx.db.prepare("SELECT DISTINCT chat_id FROM runs WHERE finished_at > ? AND kind != 'improve'").bind(since).all<{ chat_id: string }>()).results) ids.add(r.chat_id);
  for (const r of (await ctx.db.prepare("SELECT DISTINCT chat_id FROM problems WHERE status = 'open' AND chat_id IS NOT NULL").all<{ chat_id: string }>()).results) ids.add(r.chat_id);
  // a chat's newest entries carry their time inside the JSON
  for (const r of (await ctx.db.prepare("SELECT chat_id, MAX(seq) AS seq FROM lane_entries GROUP BY chat_id").all<{ chat_id: string; seq: number }>()).results) {
    const e = await ctx.db.prepare("SELECT json FROM lane_entries WHERE chat_id = ? AND seq = ?").bind(r.chat_id, r.seq).first<{ json: string }>();
    if (e && (JSON.parse(e.json) as { at?: string }).at! > since) ids.add(r.chat_id);
  }
  const out: string[] = [];
  for (const id of ids) if (await getChat(ctx.db, id)) out.push(id);
  return out;
}

/** After a practice session ends: the problems it had in front of it are reviewed. */
export async function practiceEnded(ctx: Ctx, chatId: string, startedAt: string): Promise<void> {
  await ctx.db.prepare("UPDATE problems SET status = 'reviewed' WHERE status = 'open' AND (chat_id = ? OR chat_id IS NULL) AND created_at <= ?").bind(chatId, startedAt).run();
}

// ---------- the skills Forge ships with ----------

const SEED_DIR = new URL("../src/seed/", import.meta.url).pathname;

function seedFiles(name: string): SkillFiles {
  const base = join(SEED_DIR, name);
  const files: SkillFiles = {};
  const walk = (sub: string) => {
    for (const n of readdirSync(join(base, sub))) {
      if (n === "__pycache__") continue; // left by running a seed's Python in place (tests); never shipped
      const rel = sub ? `${sub}/${n}` : n;
      if (lstatSync(join(base, rel)).isDirectory()) walk(rel);
      else files[rel] = readFileSync(join(base, rel), "utf8");
    }
  };
  walk("");
  return files;
}

/**
 * Starter skills the team uses but cannot change, by seed folder: the skill name they are installed under.
 * They sit with the installed packs (skills/.packs/forge/), always as shipped.
 */
const READ_ONLY_SEEDS: Record<string, string> = { "desk-files": "desk" };

/**
 * Put Forge's starter skills in the library. A skill the team has since changed is left alone; one that is
 * still as shipped follows the shipped version. Read-only ones always follow it.
 */
export async function seedSkills(brain: Brain): Promise<string[]> {
  const done: string[] = [];
  let names: string[];
  try {
    names = readdirSync(SEED_DIR)
      .filter((n) => lstatSync(join(SEED_DIR, n)).isDirectory())
      .sort();
  } catch {
    return done;
  }
  for (const name of names) {
    if (Object.hasOwn(READ_ONLY_SEEDS, name)) {
      if (await seedReadOnly(brain, name, READ_ONLY_SEEDS[name])) done.push(READ_ONLY_SEEDS[name]);
      continue;
    }
    const files = seedFiles(name);
    if (!files[SKILL_FILE] || validateSkillFiles(name, files)) continue;
    const version = skillVersion(files);
    const key = `seed:${name}`;
    const shipped = await kvGet(brain.db, key);
    const current = findSkill(brain, name);
    const now = current?.origin === "learned" ? readSkillFiles(brain, current.dir) : null;
    if (now && skillVersion(now) === version) {
      if (shipped !== version) await kvSet(brain.db, key, version);
      continue;
    }
    if (now && skillVersion(now) !== shipped) continue; // the team's own version by now
    writeSkillFolder(brain, name, files);
    await saveSnapshot(brain, name, files);
    await brain.db.prepare("INSERT OR IGNORE INTO skill_stats (skill, version_id, prev_version_id, created_at) VALUES (?, ?, NULL, ?)").bind(name, version, nowIso()).run();
    await kvSet(brain.db, key, version);
    done.push(name);
  }
  if (done.length) await rebuildSkillIndex(brain);
  return done;
}

/** Install or refresh one read-only starter skill; true when its files were (re)written. */
async function seedReadOnly(brain: Brain, dir: string, name: string): Promise<boolean> {
  const files = seedFiles(dir);
  if (!files[SKILL_FILE] || validateSkillFiles(name, files)) return false;
  const version = skillVersion(files);
  const key = `seed:${name}`;
  const installed = listSkills(brain).find((s) => s.packId === FORGE_PACK && s.name === name);
  const now = installed ? readSkillFiles(brain, installed.dir) : null;
  if (now && skillVersion(now) === version && (await kvGet(brain.db, key)) === version) return false;
  writeForgeSkill(brain, name, files);
  await brain.db.prepare("INSERT OR IGNORE INTO skill_stats (skill, version_id, prev_version_id, created_at) VALUES (?, ?, NULL, ?)").bind(name, version, nowIso()).run();
  await kvSet(brain.db, key, version);
  return true;
}
